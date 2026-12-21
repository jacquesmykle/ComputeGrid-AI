"""Deterministic Compute Engine — two-site lease scheduler, durable per-doc results & partial resume."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import settings
from backend.app.engines.energy_engine import energy_engine
from backend.app.engines.policy_engine import policy_engine, serialize_policy_state
from backend.app.engines.scheduler import (
    is_task_type_executable,
    select_and_rank_targets,
)
from backend.app.metrics import (
    ACTIVE_OFFERS,
    AGENTS_CONNECTED,
    CHUNK_RETRIES_TOTAL,
    DOCS_COMMITTED_TOTAL,
    DOCS_REPEATED_TOTAL,
    QUEUE_DEPTH_CHUNKS,
    SITE_FRESHNESS_SECONDS,
    SITE_GATEWAY_UP,
    STOP_LATENCY_MS,
    WORKLOAD_ITEMS_COMMITTED_TOTAL,
)
from backend.app.models import (
    Chunk,
    ChunkAttempt,
    ComputeOffer,
    DocumentResult,
    Job,
    LabCommandRequest,
    MaintenanceIncident,
    Node,
    NodeHealthCheck,
    Site,
    WorkloadDemand,
    WorkloadInput,
    WorkloadOutput,
    utcnow,
)
from backend.app.outbox import outbox_dispatcher
from backend.app.ws_hub import ws_hub
from endpoint_agent.executors import (
    EXECUTOR_CATALOG,
    validate_task_input_item,
    validate_task_output_item,
)
from endpoint_agent.policy_provider import classify_performance_tier

logger = logging.getLogger("computegrid.compute")

OrchestratorEventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]
PRIORITY_RANK = {"critical": 0, "high": 1, "normal": 2, "low": 3}


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def serialize_site(site: Site) -> dict[str, Any]:
    try:
        gw_metrics = json.loads(site.gateway_metrics_json) if site.gateway_metrics_json else None
    except Exception:
        gw_metrics = None
    return {
        "site_id": site.site_id,
        "display_name_he": site.display_name_he,
        "timezone": site.timezone,
        "gateway_connected": site.gateway_connected,
        "gateway_last_seen_at": site.gateway_last_seen_at.isoformat() if site.gateway_last_seen_at else None,
        "gateway_protocol_version": site.gateway_protocol_version,
        "max_power_watts": site.max_power_watts,
        "max_bandwidth_mbps": site.max_bandwidth_mbps,
        "link_cost_score": site.link_cost_score,
        "status": site.status,
        "outage_count": site.outage_count,
        "reconnect_count": site.reconnect_count,
        "lab_partitioned": bool(site.lab_partitioned),
        "gateway_metrics": gw_metrics,
        "updated_at": site.updated_at.isoformat() if site.updated_at else utcnow().isoformat(),
    }


def serialize_node(node: Node) -> dict[str, Any]:
    try:
        fw = json.loads(node.forecast_window_json) if node.forecast_window_json else None
    except Exception:
        fw = None
    try:
        sup_execs = json.loads(node.supported_executors_json or '["rag_embeddings"]')
        if not isinstance(sup_execs, list):
            sup_execs = ["rag_embeddings"]
    except Exception:
        sup_execs = ["rag_embeddings"]
    return {
        "node_id": node.node_id,
        "site_id": node.site_id,
        "display_name_he": node.display_name_he,
        "status": node.status,
        "initial_state": node.initial_state,
        "policy_group": node.policy_group,
        "org_role": node.org_role,
        "hardware_class": node.hardware_class,
        "performance_tier": node.performance_tier,
        "initial_cohort": node.initial_cohort,
        "operational_state": node.operational_state,
        "energy_saving_substate": node.energy_saving_substate,
        "health_status": node.health_status,
        "active_faults_count": node.active_faults_count,
        "data_clearance": node.data_clearance,
        "scratch_free_gb": round(node.scratch_free_gb, 2),
        "network_speed_mbps": round(node.network_speed_mbps, 1),
        "supported_executors": sup_execs,
        "last_retest_at": node.last_retest_at.isoformat() if node.last_retest_at else None,
        "presence_state": node.presence_state,
        "connection_state": node.connection_state,
        "power_state": node.power_state,
        "execution_state": node.execution_state,
        "protection_reason": node.protection_reason,
        "policy_version": node.policy_version,
        "cpu_cores": node.cpu_cores,
        "ram_gb": node.ram_gb,
        "enforceable_cpu_cores": round(node.enforceable_cpu_cores, 2),
        "enforceable_ram_gb": round(node.enforceable_ram_gb, 2),
        "gpu_profile": node.gpu_profile,
        "modeled_gpu_label": node.modeled_gpu_label,
        "verified_gpu_count": node.verified_gpu_count,
        "telemetry_source": node.telemetry_source,
        "offer_active": node.offer_active,
        "offer_id": node.offer_id,
        "offer_expires_at": node.offer_expires_at.isoformat() if node.offer_expires_at else None,
        "offered_cpu_cores": round(node.offered_cpu_cores, 2),
        "offered_ram_gb": round(node.offered_ram_gb, 2),
        "schedule_confidence_band": node.schedule_confidence_band,
        "forecast_window": fw,
        "local_override_state": node.local_override_state,
        "last_decision_code": node.last_decision_code,
        "last_decision_reason_he": node.last_decision_reason_he,
        "shutdown_warning_he": node.shutdown_warning_he,
        "idle_watts": node.idle_watts,
        "load_watts": node.load_watts,
        "sleep_watts": node.sleep_watts,
        "off_watts": node.off_watts,
        "efficiency_tier": node.efficiency_tier,
        "estimated_docs_per_sec": node.estimated_docs_per_sec,
        "efficiency_docs_per_wh": node.efficiency_docs_per_wh,
        "is_critical": node.is_critical,
        "power_mode_simulated": node.power_mode_simulated,
        "cpu_percent": round(node.cpu_percent, 1),
        "ram_percent": round(node.ram_percent, 1),
        "estimated_watts": round(node.estimated_watts, 1),
        "temperature_c": round(node.temperature_c, 1),
        "active_chunk_id": node.active_chunk_id,
        "active_job_id": node.active_job_id,
        "total_docs_processed": node.total_docs_processed,
        "total_energy_wh": round(node.total_energy_wh, 4),
        "measured_docs_per_sec": round(node.measured_docs_per_sec, 2) if node.measured_docs_per_sec else None,
        "connected": node.connected,
        "last_heartbeat_at": node.last_heartbeat_at.isoformat() if node.last_heartbeat_at else None,
        "updated_at": node.updated_at.isoformat() if node.updated_at else utcnow().isoformat(),
    }


def serialize_job(job: Job) -> dict[str, Any]:
    def _jlist(raw: str | None) -> list[str]:
        try:
            v = json.loads(raw or "[]")
            return [str(x) for x in v] if isinstance(v, list) else []
        except Exception:
            return []

    assigned_ids = _jlist(job.assigned_node_ids_json)
    allowed_sites = _jlist(job.allowed_sites_json)
    selected_sites = _jlist(job.selected_sites_json)
    progress = round((job.completed_docs / job.total_docs) * 100.0, 1) if job.total_docs > 0 else 0.0
    remaining_docs = max(0, job.total_docs - job.completed_docs)
    eta_sec: float | None = None
    if job.status == "running":
        if job.throughput_docs_per_sec > 0.1:
            eta_sec = round(remaining_docs / job.throughput_docs_per_sec, 1)
        else:
            eta_sec = float(job.deadline_sec)
    elif job.status == "completed":
        eta_sec = 0.0

    return {
        "id": job.id,
        "title": job.title,
        "goal_text_he": job.goal_text_he,
        "task_type": job.task_type,
        "executor_version": job.executor_version,
        "status": job.status,
        "priority": job.priority,
        "total_docs": job.total_docs,
        "completed_docs": job.completed_docs,
        "total_chunks": job.total_chunks,
        "completed_chunks": job.completed_chunks,
        "deadline_sec": job.deadline_sec,
        "power_cap_watts": job.power_cap_watts,
        "assigned_node_ids": assigned_ids,
        "allowed_sites": allowed_sites,
        "selected_sites": selected_sites,
        "data_label": job.data_label,
        "unit_label": job.unit_label,
        "demand_id": job.demand_id,
        "source_agent_id": job.source_agent_id,
        "external_job_id": job.external_job_id,
        "input_digest": job.input_digest,
        "result_digest": job.result_digest,
        "waiting_reason_code": job.waiting_reason_code,
        "waiting_reason_he": job.waiting_reason_he,
        "retry_count": job.retry_count,
        "repeated_docs_count": job.repeated_docs_count,
        "transfer_count": job.transfer_count,
        "accounting_version": job.accounting_version,
        "progress_percent": progress,
        "eta_sec": eta_sec,
        "disruptions_handled": job.disruptions_handled,
        "preemptions_count": job.preemptions_count,
        "last_preemption_ms": round(job.last_preemption_ms, 1) if job.last_preemption_ms is not None else None,
        "human_interventions": job.human_interventions,
        "energy_consumed_wh": round(job.energy_consumed_wh, 4),
        "baseline_energy_wh": round(job.baseline_energy_wh, 4),
        "energy_saved_wh": round(job.energy_saved_wh, 4),
        "cost_ils": round(job.cost_ils, 5),
        "savings_ils": round(job.savings_ils, 5),
        "throughput_docs_per_sec": round(job.throughput_docs_per_sec, 2),
        "planner_mode": job.planner_mode,
        "created_at": job.created_at.isoformat() if job.created_at else utcnow().isoformat(),
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
    }


class ComputeEngine:
    def __init__(self) -> None:
        self._event_callback: OrchestratorEventCallback | None = None
        self._preempt_started_mono: dict[str, float] = {}
        self._dispatch_lock = asyncio.Lock()
        self._dataset_cache: list[dict[str, Any]] | None = None
        self.lab_epoch: int = 1

    def set_orchestrator_callback(self, callback: OrchestratorEventCallback | None) -> None:
        self._event_callback = callback

    def load_dataset(self) -> list[dict[str, Any]]:
        if self._dataset_cache is not None:
            return self._dataset_cache
        path = settings.resolve_path(settings.dataset_path)
        if not path.exists():
            from data.generate_dataset import generate_documents

            docs = generate_documents(count=500, seed=42)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(docs, ensure_ascii=False, indent=2), encoding="utf-8")
            self._dataset_cache = docs
            return docs
        self._dataset_cache = json.loads(path.read_text(encoding="utf-8"))
        return self._dataset_cache

    def get_chunk_documents(
        self, doc_start_idx: int, doc_end_idx: int, *, exclude_doc_ids: set[str] | None = None
    ) -> list[dict[str, Any]]:
        docs = self.load_dataset()
        if not docs:
            return []
        excluded = exclude_doc_ids or set()
        selected: list[dict[str, Any]] = []
        n = len(docs)
        for idx in range(doc_start_idx, doc_end_idx):
            doc_id = f"DOC-{idx + 1:04d}"
            if doc_id in excluded:
                continue
            src = docs[idx % n]
            selected.append(
                {
                    "doc_id": doc_id,
                    "title": src["title"],
                    "content": src["content"],
                }
            )
        return selected

    def _result_store_path(self, job_id: str, doc_id: str) -> Path:
        base = settings.resolve_path(settings.embeddings_output_dir) / job_id
        base.mkdir(parents=True, exist_ok=True)
        return base / f"{doc_id}.json"

    async def seed_lab_nodes(
        self,
        session: AsyncSession,
        force_reset: bool = False,
        *,
        inventory_path: Path | None = None,
    ) -> list[Node]:
        """Seed sites and nodes from two_site_inventory.json (default in two-site mode) or legacy lab_nodes.json."""
        cfg_path = inventory_path or settings.active_inventory_path
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        policy_state = await policy_engine.get_state(session)
        self.lab_epoch = policy_state.lab_epoch

        if isinstance(raw, dict):
            site_defs = list(raw.get("sites", []))
            profiles = list(raw.get("nodes", []))
            policy_ver = str(raw.get("policy_version", "2026.12.v2"))
            tier_thresholds = (
                raw.get("classification_thresholds") if isinstance(raw.get("classification_thresholds"), dict) else None
            )
        else:
            site_defs = [
                {
                    "site_id": "SITE-LOCAL",
                    "display_name_he": "מעבדה מקומית",
                    "timezone": "Asia/Jerusalem",
                    "max_power_watts": None,
                    "max_bandwidth_mbps": 1000.0,
                    "link_cost_score": 1.0,
                }
            ]
            profiles = list(raw)
            policy_ver = "legacy-lab-v1"
            tier_thresholds = None

        # Seed Sites (safely upgrading legacy 5-PC 450W cap to 10-PC 800W cap without losing history!)
        for sdef in site_defs:
            sid = str(sdef["site_id"])
            existing_site = await session.get(Site, sid)
            target_cap = sdef.get("max_power_watts")
            if existing_site is None:
                session.add(
                    Site(
                        site_id=sid,
                        display_name_he=str(sdef.get("display_name_he", sid)),
                        timezone=str(sdef.get("timezone", "Asia/Jerusalem")),
                        gateway_connected=not settings.is_gateway_topology,
                        gateway_last_seen_at=utcnow() if not settings.is_gateway_topology else None,
                        gateway_protocol_version="2.0",
                        max_power_watts=target_cap,
                        max_bandwidth_mbps=float(sdef.get("max_bandwidth_mbps", 200.0)),
                        link_cost_score=float(sdef.get("link_cost_score", 1.0)),
                        status="connected" if not settings.is_gateway_topology else "disconnected",
                        lab_partitioned=False,
                    )
                )
            elif force_reset:
                existing_site.display_name_he = str(sdef.get("display_name_he", sid))
                existing_site.max_power_watts = target_cap
                existing_site.max_bandwidth_mbps = float(
                    sdef.get("max_bandwidth_mbps", existing_site.max_bandwidth_mbps)
                )
                existing_site.lab_partitioned = False
                existing_site.lab_partition_until = None
                existing_site.lab_partition_reason = None
                existing_site.updated_at = utcnow()
            else:
                if existing_site.max_power_watts == 450.0 and target_cap is not None and float(target_cap) > 450.0:
                    existing_site.max_power_watts = float(target_cap)
                    existing_site.updated_at = utcnow()

        nodes: list[Node] = []
        all_executors = sorted(EXECUTOR_CATALOG.keys())
        for prof in profiles:
            nid = str(prof["node_id"])
            sid = str(prof.get("site_id", site_defs[0]["site_id"]))
            is_crit = bool(prof.get("is_critical", False))
            cores = int(prof["cpu_cores"])
            ram = int(prof["ram_gb"])
            perf_tier = str(
                prof.get("performance_tier") or classify_performance_tier(cores, float(ram), tier_thresholds)
            )
            hw_class = (
                "capable" if perf_tier in {"strong", "medium"} else ("weak" if perf_tier == "weak" else "unknown")
            )
            default_group = (
                "protected"
                if is_crit
                else (
                    "compute_only"
                    if hw_class == "capable"
                    else ("energy_only" if hw_class == "weak" else "unclassified")
                )
            )
            p_group = str(prof.get("policy_group", default_group))
            prot_reason = prof.get("protection_reason") or ("CRITICAL_OPERATIONS" if is_crit else None)
            org_role = str(prof.get("org_role", "critical_operations" if is_crit else "standard"))
            init_fault = prof.get("initial_fault") if isinstance(prof.get("initial_fault"), dict) else None
            has_init_fault = init_fault is not None and p_group != "protected"
            init_cohort = str(
                prof.get("initial_cohort")
                or (
                    "protected"
                    if p_group == "protected"
                    else (
                        "faulty"
                        if has_init_fault
                        else (
                            "weak"
                            if p_group == "energy_only"
                            else ("healthy_strong" if perf_tier == "strong" else "healthy_medium")
                        )
                    )
                )
            )
            data_clearance = str(prof.get("data_clearance", "restricted" if p_group == "protected" else "internal"))
            sup_execs = list(prof.get("allowed_workloads") or all_executors) if p_group == "compute_only" else []
            dir_ctx_json = (
                json.dumps(prof["directory_principal"], ensure_ascii=False)
                if isinstance(prof.get("directory_principal"), dict)
                else None
            )
            init_state = str(prof.get("initial_state", "user_active" if p_group == "protected" else "available"))
            init_pres = str(
                prof.get(
                    "initial_presence",
                    "active" if init_state == "user_active" else ("idle" if init_state == "available" else "idle"),
                )
            )
            init_power = "simulated_off" if init_state == "sleep" else "on"
            eff_score = energy_engine.calculate_efficiency_docs_per_wh(
                float(prof.get("estimated_docs_per_sec", 8.0)), float(prof["load_watts"])
            )
            init_cpu = 28.0 if init_state == "user_active" else (0.0 if init_state == "sleep" else 7.0)
            init_ram = 46.0 if init_state == "user_active" else (12.0 if init_state == "sleep" else 22.0)
            off_w = float(prof.get("off_watts", 2.0))
            init_watts = energy_engine.calculate_node_watts(
                init_state,
                float(prof["idle_watts"]),
                float(prof["load_watts"]),
                float(prof["sleep_watts"]),
                init_cpu,
                power_state=init_power,
                off_watts=off_w,
            )
            init_temp = (
                float(init_fault["temperature_c"])
                if (has_init_fault and init_fault and "temperature_c" in init_fault)
                else (44.0 if init_state == "user_active" else (28.0 if init_state == "sleep" else 36.0))
            )
            init_scratch = (
                float(init_fault["scratch_free_gb"])
                if (has_init_fault and init_fault and "scratch_free_gb" in init_fault)
                else float(prof.get("scratch_free_gb", 24.0))
            )
            # In gateway mode, NO dispatch before fresh offers arrive from connected agents!
            # Faulty nodes NEVER offer before repair & retest!
            init_offer_active = (
                (not settings.is_gateway_topology)
                and (p_group == "compute_only")
                and (init_state == "available")
                and (not has_init_fault)
            )
            init_health = (
                "unhealthy" if has_init_fault else ("healthy" if not settings.is_gateway_topology else "unknown")
            )
            init_op_state = (
                "protected"
                if p_group == "protected"
                else (
                    "unhealthy"
                    if has_init_fault
                    else (
                        "energy_saving"
                        if p_group == "energy_only"
                        else (
                            "compute_ready"
                            if init_offer_active
                            else ("temporarily_busy" if init_pres == "active" else "unknown")
                        )
                    )
                )
            )
            init_energy_sub = (
                ("off" if init_power == "simulated_off" else "eligible") if init_op_state == "energy_saving" else "none"
            )

            existing = await session.get(Node, nid)
            if existing is None:
                node = Node(
                    node_id=nid,
                    site_id=sid,
                    display_name_he=str(prof["display_name_he"]),
                    status=init_state,
                    initial_state=init_state,
                    policy_group=p_group,
                    org_role=org_role,
                    hardware_class=hw_class,
                    performance_tier=perf_tier,
                    initial_cohort=init_cohort,
                    operational_state=init_op_state,
                    energy_saving_substate=init_energy_sub,
                    health_status=init_health,
                    active_faults_count=1 if has_init_fault else 0,
                    data_clearance=data_clearance,
                    scratch_free_gb=init_scratch,
                    network_speed_mbps=float(prof.get("network_speed_mbps", 100.0)),
                    supported_executors_json=json.dumps(sup_execs),
                    directory_context_json=dir_ctx_json,
                    presence_state=init_pres,
                    connection_state="disconnected",
                    power_state=init_power,
                    execution_state="offering" if init_offer_active else "idle",
                    protection_reason=prot_reason,
                    policy_version=policy_ver,
                    cpu_cores=cores,
                    ram_gb=ram,
                    enforceable_cpu_cores=float(prof.get("enforceable_cpu_cores", prof.get("onnx_threads", 2))),
                    enforceable_ram_gb=float(prof.get("enforceable_ram_gb", min(float(ram), 2.0))),
                    gpu_profile=None,  # CPU-only lab reports 0 verified GPUs
                    modeled_gpu_label=prof.get("modeled_gpu_label") or prof.get("gpu_profile"),
                    verified_gpu_count=0,
                    telemetry_source="protected_minimal" if p_group == "protected" else "fixture_modeled",
                    offer_active=init_offer_active,
                    offer_expires_at=(utcnow() + timedelta(seconds=3600)) if init_offer_active else None,
                    offered_cpu_cores=float(prof.get("onnx_threads", 2)) if init_offer_active else 0.0,
                    offered_ram_gb=1.5 if init_offer_active else 0.0,
                    idle_watts=float(prof["idle_watts"]),
                    load_watts=float(prof["load_watts"]),
                    sleep_watts=float(prof["sleep_watts"]),
                    off_watts=off_w,
                    efficiency_tier=str(prof.get("efficiency_tier", "Standard")),
                    estimated_docs_per_sec=float(prof.get("estimated_docs_per_sec", 8.0)),
                    efficiency_docs_per_wh=eff_score,
                    is_critical=is_crit,
                    power_mode_simulated=True,
                    cpu_percent=init_cpu,
                    ram_percent=init_ram,
                    estimated_watts=init_watts,
                    temperature_c=init_temp,
                    connected=False,
                )
                session.add(node)
                nodes.append(node)
            else:
                if force_reset:
                    existing.site_id = sid
                    existing.display_name_he = str(prof["display_name_he"])
                    existing.status = init_state
                    existing.initial_state = init_state
                    existing.policy_group = p_group
                    existing.org_role = org_role
                    existing.hardware_class = hw_class
                    existing.performance_tier = perf_tier
                    existing.initial_cohort = init_cohort
                    existing.operational_state = init_op_state
                    existing.energy_saving_substate = init_energy_sub
                    existing.health_status = init_health
                    existing.active_faults_count = 1 if has_init_fault else 0
                    existing.data_clearance = data_clearance
                    existing.scratch_free_gb = init_scratch
                    existing.network_speed_mbps = float(prof.get("network_speed_mbps", 100.0))
                    existing.supported_executors_json = json.dumps(sup_execs)
                    existing.directory_context_json = dir_ctx_json
                    existing.presence_state = init_pres
                    existing.power_state = init_power
                    existing.execution_state = "offering" if init_offer_active else "idle"
                    existing.protection_reason = prot_reason
                    existing.policy_version = policy_ver
                    existing.gpu_profile = None
                    existing.verified_gpu_count = 0
                    existing.offer_active = init_offer_active
                    existing.offer_expires_at = (utcnow() + timedelta(seconds=3600)) if init_offer_active else None
                    existing.offered_cpu_cores = float(prof.get("onnx_threads", 2)) if init_offer_active else 0.0
                    existing.offered_ram_gb = 1.5 if init_offer_active else 0.0
                    existing.cooldown_until = None
                    existing.shutdown_warning_he = None
                    existing.local_override_state = None
                    existing.cpu_percent = init_cpu
                    existing.ram_percent = init_ram
                    existing.estimated_watts = init_watts
                    existing.temperature_c = init_temp
                    existing.active_chunk_id = None
                    existing.active_job_id = None
                    existing.total_docs_processed = 0
                    existing.total_energy_wh = 0.0
                    existing.measured_docs_per_sec = None
                    existing.efficiency_docs_per_wh = eff_score
                    existing.updated_at = utcnow()
                else:
                    # Non-destructive backfill of v2 metadata onto upgraded existing rows
                    if existing.performance_tier == "unknown":
                        existing.performance_tier = perf_tier
                    if existing.initial_cohort == "unclassified":
                        existing.initial_cohort = init_cohort
                    if existing.supported_executors_json == '["rag_embeddings"]' and sup_execs:
                        existing.supported_executors_json = json.dumps(sup_execs)
                    if existing.directory_context_json is None and dir_ctx_json is not None:
                        existing.directory_context_json = dir_ctx_json
                    if existing.operational_state == "unknown":
                        existing.operational_state = init_op_state
                    existing.policy_version = policy_ver
                nodes.append(existing)

        await session.commit()
        return nodes

    async def reconcile_on_startup(self, session: AsyncSession) -> dict[str, Any]:
        """Reconcile in-flight leases, attempts, and lab_epoch from durable DB after Master restart."""
        policy = await policy_engine.get_state(session)
        self.lab_epoch = policy.lab_epoch
        now = utcnow()

        # Requeue any chunks whose leases or partial reconcile windows expired while Master was down
        chunks_res = await session.execute(select(Chunk).where(Chunk.status.in_(["assigned", "reconciling"])))
        requeued = 0
        for ch in chunks_res.scalars().all():
            exp = _ensure_utc(ch.lease_expires_at if ch.status == "assigned" else ch.reconcile_until)
            if exp is None or now >= exp:
                if ch.current_attempt_id:
                    att = await session.get(ChunkAttempt, ch.current_attempt_id)
                    if att and att.status in {"dispatched", "acked", "running"}:
                        att.status = "expired"
                        att.cancel_reason = "MASTER_RESTART_RECONCILE"
                        att.ended_at = now
                ch.status = "pending"
                ch.assigned_node_id = None
                ch.assigned_site_id = None
                ch.current_attempt_id = None
                ch.lease_id = None
                ch.lease_expires_at = None
                ch.reconcile_until = None
                ch.input_released_at = None
                requeued += 1

        # Expire stale offers from prior Master process
        offers_res = await session.execute(select(ComputeOffer).where(ComputeOffer.status.in_(["active", "reserved"])))
        expired_offers = 0
        for ofr in offers_res.scalars().all():
            ofr_exp = _ensure_utc(ofr.expires_at)
            if ofr_exp is None or now >= ofr_exp:
                ofr.status = "expired"
                expired_offers += 1

        # Clear stale node active_chunk pointers for requeued chunks
        nodes_res = await session.execute(select(Node).where(Node.active_chunk_id.is_not(None)))
        for n in nodes_res.scalars().all():
            if n.active_chunk_id:
                ch = await session.get(Chunk, n.active_chunk_id)
                if ch is None or ch.status != "assigned":
                    n.active_chunk_id = None
                    n.active_job_id = None
                    if n.status == "processing":
                        n.status = "available"
                    if n.execution_state in {"executing", "stopping"}:
                        n.execution_state = "idle"

        await session.commit()
        logger.info(
            "Master startup reconciliation complete (requeued_chunks=%d, expired_offers=%d)", requeued, expired_offers
        )
        return {
            "requeued_chunks": requeued,
            "expired_offers": expired_offers,
            "kill_switch_latched": policy.kill_switch_active,
        }

    def _default_chunk_size_for_task(self, task_type: str) -> int:
        if task_type == "rag_embeddings":
            return settings.chunk_size_docs
        if task_type == "ci_packaged_test":
            return 2
        if task_type in {"media_transcode", "numerical_simulation"}:
            return 4
        return 10

    async def _load_chunk_items(
        self,
        session: AsyncSession,
        job: Job,
        chunk: Chunk,
        *,
        exclude_item_ids: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Load uncommitted job-scoped items from WorkloadInput (preferred) or legacy synthetic docs."""
        excluded = exclude_item_ids or set()
        try:
            chunk_item_ids = json.loads(chunk.item_ids_json or "[]")
        except Exception:
            chunk_item_ids = []

        if chunk_item_ids:
            needed = [iid for iid in chunk_item_ids if str(iid) not in excluded]
            if not needed:
                return []
            rows = list(
                (
                    await session.execute(
                        select(WorkloadInput)
                        .where(WorkloadInput.job_id == job.id, WorkloadInput.item_id.in_(needed))
                        .order_by(WorkloadInput.item_index.asc())
                    )
                )
                .scalars()
                .all()
            )
            items: list[dict[str, Any]] = []
            for r in rows:
                try:
                    data = json.loads(r.payload_json)
                    if isinstance(data, dict):
                        data.setdefault("item_id", r.item_id)
                        if job.task_type == "rag_embeddings":
                            data.setdefault("doc_id", r.item_id)
                        items.append(data)
                except Exception as exc:
                    logger.debug("Skipping malformed WorkloadInput row %s: %s", r.item_id, exc)
                    continue
            return items

        # Legacy rag_embeddings dataset path
        docs = self.get_chunk_documents(chunk.doc_start_idx, chunk.doc_end_idx, exclude_doc_ids=excluded)
        for d in docs:
            d.setdefault("item_id", d["doc_id"])
        return docs

    async def create_job(
        self,
        session: AsyncSession,
        *,
        title: str,
        goal_text_he: str,
        task_type: str = "rag_embeddings",
        doc_count: int = 500,
        node_ids: list[str] | None = None,
        allowed_sites: list[str] | None = None,
        deadline_sec: int = 90,
        priority: str = "normal",
        power_cap_watts: float | None = None,
        planner_mode: str = "deterministic_fallback",
        actor: str = "ai_orchestrator",
        actor_role: str = "system",
        chunk_size: int | None = None,
        allow_queue_when_waiting: bool = False,
        data_label: str = "internal",
        required_cpu_cores: float = 0.5,
        required_ram_gb: float = 0.5,
        required_gpu_count: int = 0,
        required_scratch_gb: float = 0.1,
        required_bandwidth_mbps: float = 1.0,
        retention_policy: str = "delete_after_ack",
        demand_id: str | None = None,
        source_agent_id: str | None = None,
        external_job_id: str | None = None,
        input_digest: str | None = None,
        custom_items: list[dict[str, Any]] | None = None,
        defer_dispatch: bool = False,
    ) -> tuple[Job | None, dict[str, Any]]:
        """Validate via shared Policy/Eligibility gate, persist Job + Inputs + Chunks, and dispatch or queue."""
        ok_task, task_code, task_he = is_task_type_executable(task_type)
        if not ok_task:
            verdict = await policy_engine.evaluate(
                session,
                action="start_job",
                context={"task_type": task_type, "doc_count": doc_count, "data_label": data_label},
                actor=actor,
                actor_role=actor_role,
            )
            return None, verdict.to_dict()

        if allowed_sites is not None and len(allowed_sites) == 0:
            verdict = await policy_engine.evaluate(
                session,
                action="start_job",
                context={"task_type": task_type, "allowed_sites": [], "data_label": data_label},
                actor=actor,
                actor_role=actor_role,
            )
            return None, verdict.to_dict()

        if data_label == "restricted":
            verdict = await policy_engine.evaluate(
                session,
                action="start_job",
                context={"task_type": task_type, "data_label": data_label},
                actor=actor,
                actor_role=actor_role,
            )
            return None, verdict.to_dict()

        # Validate any inline custom items BEFORE persisting anything!
        if custom_items is not None:
            if not custom_items:
                return None, {
                    "approved": False,
                    "verdict": "blocked",
                    "rule_name": "EMPTY_WORKLOAD_INPUTS",
                    "reason_he": "רשימת פריטי הקלט ריקה.",
                }
            for item in custom_items:
                ok_item, err = validate_task_input_item(task_type, item)
                if not ok_item:
                    return None, {
                        "approved": False,
                        "verdict": "blocked",
                        "rule_name": "INVALID_WORKLOAD_INPUT",
                        "reason_he": f"קלט לא תקין או לא מאושר למשימה ({err}).",
                    }
            doc_count = len(custom_items)

        spec = EXECUTOR_CATALOG[task_type]
        eff_req_cpu = max(required_cpu_cores, spec.min_cpu_cores)
        eff_req_ram = max(required_ram_gb, spec.min_ram_gb)

        policy = await policy_engine.get_state(session)
        all_nodes = list((await session.execute(select(Node))).scalars().all())
        sites_by_id = {s.site_id: s for s in (await session.execute(select(Site))).scalars().all()}

        if policy.kill_switch_active:
            verdict = await policy_engine.evaluate(
                session,
                action="start_job",
                context={"task_type": task_type, "node_ids": node_ids or [], "data_label": data_label},
                actor=actor,
                actor_role=actor_role,
            )
            return None, verdict.to_dict()

        eval_ctx = {
            "task_type": task_type,
            "allowed_sites": allowed_sites,
            "data_label": data_label,
            "required_cpu_cores": eff_req_cpu,
            "required_ram_gb": eff_req_ram,
            "required_gpu_count": required_gpu_count,
            "required_scratch_gb": required_scratch_gb,
            "required_bandwidth_mbps": required_bandwidth_mbps,
            "doc_count": doc_count,
            "deadline_sec": deadline_sec,
            "power_cap_watts": power_cap_watts,
        }

        # If caller explicitly passed node_ids, validate every requested node via PolicyEngine
        if node_ids:
            verdict = await policy_engine.evaluate(
                session,
                action="start_job",
                target_node_id=None,
                context={**eval_ctx, "node_ids": node_ids},
                actor=actor,
                actor_role=actor_role,
            )
            if not verdict.approved:
                return None, verdict.to_dict()
            selected_ids = list(node_ids)
            selected_sites = sorted({n.site_id for n in all_nodes if n.node_id in set(selected_ids)})
            waiting_code = "AWAITING_INPUT_UPLOAD" if defer_dispatch else None
            waiting_he = "ממתין להעלאת פריטי קלט מה-Server Agent." if defer_dispatch else None
            initial_job_status = "queued" if defer_dispatch else "running"
        else:
            plan = select_and_rank_targets(
                all_nodes=all_nodes,
                sites_by_id=sites_by_id,
                policy=policy,
                task_type=task_type,
                allowed_sites=allowed_sites,
                data_label=data_label,
                required_cpu_cores=eff_req_cpu,
                required_ram_gb=eff_req_ram,
                required_gpu_count=required_gpu_count,
                required_scratch_gb=required_scratch_gb,
                required_bandwidth_mbps=required_bandwidth_mbps,
                job_power_cap_watts=power_cap_watts,
            )
            selected_ids = [n.node_id for n in plan.selected_nodes]
            selected_sites = list(plan.selected_sites)
            waiting_code = "AWAITING_INPUT_UPLOAD" if defer_dispatch else plan.waiting_reason_code
            waiting_he = "ממתין להעלאת פריטי קלט מה-Server Agent." if defer_dispatch else plan.waiting_reason_he

            # Immediately reject impossible GPU/clearance demands rather than silently queuing forever
            if not selected_ids and plan.waiting_reason_code in {"NO_VERIFIED_GPU", "DATA_CLEARANCE_DENIED"}:
                verdict = await policy_engine.evaluate(
                    session,
                    action="start_job",
                    context={**eval_ctx, "node_ids": []},
                    actor=actor,
                    actor_role=actor_role,
                )
                return None, {
                    "approved": False,
                    "verdict": "blocked",
                    "rule_name": plan.waiting_reason_code,
                    "reason_he": plan.waiting_reason_he or "אין עמדות תואמות לדרישות המשימה.",
                }

            if not selected_ids or defer_dispatch:
                if (
                    not defer_dispatch
                    and not allow_queue_when_waiting
                    and not settings.is_gateway_topology
                    and not allowed_sites
                ):
                    return None, {
                        "approved": False,
                        "verdict": "blocked",
                        "rule_name": waiting_code or "NO_ELIGIBLE_NODES",
                        "reason_he": waiting_he or "אין עמדות זמינות לביצוע המשימה בהתאם למדיניות הארגון.",
                    }
                initial_job_status = "queued"
                verdict = await policy_engine.evaluate(
                    session,
                    action="start_job",
                    context={**eval_ctx, "node_ids": [], "queued": True},
                    actor=actor,
                    actor_role=actor_role,
                )
                if not verdict.approved:
                    return None, verdict.to_dict()
            else:
                initial_job_status = "running"
                verdict = await policy_engine.evaluate(
                    session,
                    action="start_job",
                    context={**eval_ctx, "node_ids": selected_ids},
                    actor=actor,
                    actor_role=actor_role,
                )
                if not verdict.approved:
                    return None, verdict.to_dict()

        job_id = f"JOB-{uuid.uuid4().hex[:8].upper()}"
        effective_chunk_size = chunk_size or self._default_chunk_size_for_task(task_type)
        total_chunks = 0 if defer_dispatch else max(1, math.ceil(doc_count / effective_chunk_size))

        job = Job(
            id=job_id,
            title=title,
            goal_text_he=goal_text_he,
            task_type=task_type,
            executor_version=spec.executor_version,
            status=initial_job_status,
            priority=priority,
            total_docs=doc_count,
            completed_docs=0,
            total_chunks=total_chunks,
            completed_chunks=0,
            deadline_sec=deadline_sec,
            power_cap_watts=power_cap_watts,
            assigned_node_ids_json=json.dumps(selected_ids),
            explicit_node_ids_json=json.dumps(node_ids or []),
            allowed_sites_json=json.dumps(allowed_sites or []),
            selected_sites_json=json.dumps(selected_sites),
            data_locality_mode="site_restricted" if allowed_sites is not None else "any_eligible_site",
            data_label=data_label,
            source_agent_id=source_agent_id,
            external_job_id=external_job_id,
            demand_id=demand_id,
            required_cpu_cores=eff_req_cpu,
            required_ram_gb=eff_req_ram,
            required_gpu_count=required_gpu_count,
            required_scratch_gb=required_scratch_gb,
            required_bandwidth_mbps=required_bandwidth_mbps,
            unit_label=spec.unit_label,
            input_digest=input_digest,
            retention_policy=retention_policy,
            waiting_reason_code=waiting_code,
            waiting_reason_he=waiting_he,
            accounting_version="v2",
            planner_mode=planner_mode,
            started_at=utcnow() if initial_job_status == "running" else None,
        )
        session.add(job)
        await session.flush()

        if custom_items is not None:
            for idx, item in enumerate(custom_items):
                iid = str(item.get("item_id") or item.get("doc_id") or f"ITEM-{idx + 1:04d}")
                item_copy = {**item, "item_id": iid}
                if task_type == "rag_embeddings":
                    item_copy.setdefault("doc_id", iid)
                p_json = json.dumps(item_copy, ensure_ascii=False, sort_keys=True)
                session.add(
                    WorkloadInput(
                        job_id=job_id,
                        demand_id=demand_id,
                        item_index=idx,
                        item_id=iid,
                        payload_json=p_json,
                        input_digest=hashlib.sha256(p_json.encode("utf-8")).hexdigest()[:16],
                        input_version="v2",
                    )
                )
            if not defer_dispatch:
                for cidx in range(total_chunks):
                    start_i = cidx * effective_chunk_size
                    end_i = min(doc_count, start_i + effective_chunk_size)
                    batch_ids = [
                        str(custom_items[k].get("item_id") or custom_items[k].get("doc_id") or f"ITEM-{k + 1:04d}")
                        for k in range(start_i, end_i)
                    ]
                    session.add(
                        Chunk(
                            id=f"{job_id}-C{cidx + 1:03d}",
                            job_id=job_id,
                            chunk_index=cidx,
                            doc_start_idx=start_i,
                            doc_end_idx=end_i,
                            doc_count=len(batch_ids),
                            item_ids_json=json.dumps(batch_ids),
                            status="pending",
                            input_version="v2",
                        )
                    )
        elif not defer_dispatch:
            for idx in range(total_chunks):
                start_i = idx * effective_chunk_size
                end_i = min(doc_count, start_i + effective_chunk_size)
                session.add(
                    Chunk(
                        id=f"{job_id}-C{idx + 1:03d}",
                        job_id=job_id,
                        chunk_index=idx,
                        doc_start_idx=start_i,
                        doc_end_idx=end_i,
                        doc_count=end_i - start_i,
                        status="pending",
                        input_version="v2",
                    )
                )

        await session.commit()
        await session.refresh(job)
        await ws_hub.broadcast_dashboard("job_updated", serialize_job(job))

        if initial_job_status == "running" and not defer_dispatch:
            await self.dispatch_pending_chunks(session)
            await session.refresh(job)
        return job, verdict.to_dict()

    async def add_job_inputs(
        self,
        session: AsyncSession,
        *,
        job: Job,
        demand_id: str | None,
        items: list[dict[str, Any]],
        start_index: int = 0,
        input_version: str = "v1",
        finalize: bool = False,
    ) -> dict[str, Any]:
        """Validate & upload bounded job-scoped input items and materialize chunks upon finalize."""
        for item in items:
            ok_item, err = validate_task_input_item(job.task_type, item)
            if not ok_item:
                return {"ok": False, "error": f"INVALID_WORKLOAD_INPUT: {err}"}

        inserted = 0
        for offset, item in enumerate(items):
            idx = start_index + offset
            iid = str(item.get("item_id") or item.get("doc_id") or f"ITEM-{idx + 1:04d}")
            item_copy = {**item, "item_id": iid}
            if job.task_type == "rag_embeddings":
                item_copy.setdefault("doc_id", iid)
            existing = (
                await session.execute(
                    select(WorkloadInput).where(WorkloadInput.job_id == job.id, WorkloadInput.item_id == iid)
                )
            ).scalar_one_or_none()
            if existing is None:
                p_json = json.dumps(item_copy, ensure_ascii=False, sort_keys=True)
                session.add(
                    WorkloadInput(
                        job_id=job.id,
                        demand_id=demand_id,
                        item_index=idx,
                        item_id=iid,
                        payload_json=p_json,
                        input_digest=hashlib.sha256(p_json.encode("utf-8")).hexdigest()[:16],
                        input_version=input_version,
                    )
                )
                inserted += 1

        await session.flush()
        total_chunks = job.total_chunks
        if finalize:
            all_inputs = list(
                (
                    await session.execute(
                        select(WorkloadInput)
                        .where(WorkloadInput.job_id == job.id)
                        .order_by(WorkloadInput.item_index.asc())
                    )
                )
                .scalars()
                .all()
            )
            existing_chunks = list((await session.execute(select(Chunk).where(Chunk.job_id == job.id))).scalars().all())
            if not existing_chunks and all_inputs:
                csize = self._default_chunk_size_for_task(job.task_type)
                total_chunks = max(1, math.ceil(len(all_inputs) / csize))
                for cidx in range(total_chunks):
                    sub = all_inputs[cidx * csize : (cidx + 1) * csize]
                    session.add(
                        Chunk(
                            id=f"{job.id}-C{cidx + 1:03d}",
                            job_id=job.id,
                            chunk_index=cidx,
                            doc_start_idx=cidx * csize,
                            doc_end_idx=cidx * csize + len(sub),
                            doc_count=len(sub),
                            item_ids_json=json.dumps([r.item_id for r in sub]),
                            status="pending",
                            input_version=input_version,
                        )
                    )
                job.total_docs = len(all_inputs)
                job.total_chunks = total_chunks
                job.waiting_reason_code = None
                job.waiting_reason_he = None
                if demand_id:
                    dem = await session.get(WorkloadDemand, demand_id)
                    if dem and dem.status == "submitted":
                        dem.status = "queued"

        await session.commit()
        if finalize:
            await self.dispatch_pending_chunks(session)
        return {"ok": True, "inserted": inserted, "finalized": finalize, "total_chunks": total_chunks}

    async def dispatch_pending_chunks(self, session: AsyncSession) -> int:
        """Atomically reserve offers, create leases/attempts + outbox events, and dispatch pending chunks."""
        async with self._dispatch_lock:
            policy = await policy_engine.get_state(session)
            if policy.kill_switch_active:
                return 0

            jobs_res = await session.execute(select(Job).where(Job.status.in_(["running", "queued"])))
            active_jobs = list(jobs_res.scalars().all())
            if not active_jobs:
                return 0
            # Priority + FIFO aging prevents starvation
            active_jobs.sort(key=lambda j: (PRIORITY_RANK.get(j.priority, 2), j.created_at))

            all_nodes = list((await session.execute(select(Node))).scalars().all())
            sites_by_id = {s.site_id: s for s in (await session.execute(select(Site))).scalars().all()}

            dispatched = 0
            now = utcnow()

            for job in active_jobs:
                try:
                    allowed_sites_raw = json.loads(job.allowed_sites_json or "[]")
                except Exception:
                    allowed_sites_raw = []
                effective_allowed_sites: list[str] | None = (
                    allowed_sites_raw if job.data_locality_mode == "site_restricted" else (allowed_sites_raw or None)
                )
                try:
                    explicit_ids = json.loads(job.assigned_node_ids_json or "[]")
                except Exception:
                    explicit_ids = []
                try:
                    pinned_ids = json.loads(job.explicit_node_ids_json or "[]")
                except Exception:
                    pinned_ids = []

                chunks_res = await session.execute(
                    select(Chunk)
                    .where(Chunk.job_id == job.id, Chunk.status == "pending")
                    .order_by(Chunk.chunk_index.asc())
                )
                pending_chunks = list(chunks_res.scalars().all())
                if not pending_chunks:
                    continue

                # Use shared scheduler to rank currently eligible nodes.
                # Prefer explicit pinned node_ids when eligible; automatically fail over to other eligible donors
                # within allowed_sites if pinned targets are unavailable (e.g. preempted by local user reclaim).
                cand_filter = (
                    pinned_ids
                    if pinned_ids
                    else (explicit_ids if (explicit_ids and not settings.is_gateway_topology) else None)
                )
                plan = select_and_rank_targets(
                    all_nodes=all_nodes,
                    sites_by_id=sites_by_id,
                    policy=policy,
                    task_type=job.task_type,
                    allowed_sites=effective_allowed_sites,
                    candidate_node_ids=cand_filter,
                    data_label=job.data_label,
                    required_cpu_cores=job.required_cpu_cores,
                    required_ram_gb=job.required_ram_gb,
                    required_gpu_count=job.required_gpu_count,
                    required_scratch_gb=job.required_scratch_gb,
                    required_bandwidth_mbps=job.required_bandwidth_mbps,
                    job_power_cap_watts=job.power_cap_watts,
                    now_utc=now,
                )
                if not plan.selected_nodes and pinned_ids and settings.is_gateway_topology and not plan.cap_shortfall:
                    plan = select_and_rank_targets(
                        all_nodes=all_nodes,
                        sites_by_id=sites_by_id,
                        policy=policy,
                        task_type=job.task_type,
                        allowed_sites=effective_allowed_sites,
                        candidate_node_ids=None,
                        data_label=job.data_label,
                        required_cpu_cores=job.required_cpu_cores,
                        required_ram_gb=job.required_ram_gb,
                        required_gpu_count=job.required_gpu_count,
                        required_scratch_gb=job.required_scratch_gb,
                        required_bandwidth_mbps=job.required_bandwidth_mbps,
                        job_power_cap_watts=job.power_cap_watts,
                        now_utc=now,
                    )

                if not plan.selected_nodes:
                    # Update explicit waiting reason transparently (never hide cap shortfall or site offline!)
                    if job.waiting_reason_code != plan.waiting_reason_code:
                        job.waiting_reason_code = plan.waiting_reason_code
                        job.waiting_reason_he = plan.waiting_reason_he
                        if job.status == "running" and plan.cap_shortfall:
                            job.status = "queued"
                        await session.commit()
                        await ws_hub.broadcast_dashboard("job_updated", serialize_job(job))
                    continue

                # Clear waiting reason & transition queued -> running
                if job.status == "queued" or job.waiting_reason_code is not None:
                    job.status = "running"
                    job.started_at = job.started_at or now
                    job.waiting_reason_code = None
                    job.waiting_reason_he = None
                    if job.demand_id:
                        dem = await session.get(WorkloadDemand, job.demand_id)
                        if dem and dem.status in {"submitted", "queued"}:
                            dem.status = "running"

                selected_sites_set = set(json.loads(job.selected_sites_json or "[]"))
                assigned_nodes_set = set(explicit_ids)

                for node, chunk in zip(plan.selected_nodes, pending_chunks, strict=False):
                    verdict = await policy_engine.evaluate(
                        session,
                        action="dispatch_chunk",
                        target_node_id=node.node_id,
                        context={
                            "job_id": job.id,
                            "chunk_id": chunk.id,
                            "task_type": job.task_type,
                            "allowed_sites": effective_allowed_sites,
                            "data_label": job.data_label,
                            "required_cpu_cores": job.required_cpu_cores,
                            "required_ram_gb": job.required_ram_gb,
                            "required_gpu_count": job.required_gpu_count,
                            "required_scratch_gb": job.required_scratch_gb,
                            "required_bandwidth_mbps": job.required_bandwidth_mbps,
                            "power_cap_watts": job.power_cap_watts,
                        },
                        actor="system",
                    )
                    if not verdict.approved:
                        continue

                    attempt_id = f"ATT-{uuid.uuid4().hex[:10].upper()}"
                    lease_id = f"LSE-{uuid.uuid4().hex[:10].upper()}"
                    lease_exp = now + timedelta(seconds=settings.chunk_lease_ttl_sec)
                    ack_dead = now + timedelta(seconds=settings.chunk_ack_timeout_sec)

                    # Only dispatch uncommitted items (resume from committed micro-batches!)
                    try:
                        committed_ids = set(json.loads(chunk.committed_doc_ids_json or "[]"))
                    except Exception:
                        committed_ids = set()
                    items = await self._load_chunk_items(session, job, chunk, exclude_item_ids=committed_ids)
                    if not items:
                        chunk.status = "completed"
                        chunk.completed_docs_in_chunk = chunk.doc_count
                        chunk.completed_at = now
                        await session.commit()
                        continue

                    # Track cross-site transfer if chunk previously ran on a different site
                    if chunk.assigned_site_id and chunk.assigned_site_id != node.site_id:
                        job.transfer_count += 1
                    if chunk.attempts > 0:
                        job.retry_count += 1
                        CHUNK_RETRIES_TOTAL.labels(site_id=node.site_id).inc()

                    # Atomic reservation of offer + chunk + attempt + outbox in one DB transaction
                    if node.offer_id:
                        ofr = await session.get(ComputeOffer, node.offer_id)
                        if ofr and ofr.status == "active":
                            ofr.status = "reserved"
                            ofr.reserved_by_attempt_id = attempt_id

                    attempt = ChunkAttempt(
                        attempt_id=attempt_id,
                        job_id=job.id,
                        chunk_id=chunk.id,
                        site_id=node.site_id,
                        node_id=node.node_id,
                        lease_id=lease_id,
                        offer_id=node.offer_id,
                        status="dispatched",
                        docs_assigned=len(items),
                        lease_expires_at=lease_exp,
                        ack_deadline_at=ack_dead,
                        started_at=now,
                    )
                    session.add(attempt)

                    use_two_phase = settings.is_gateway_topology
                    chunk.status = "assigned"
                    chunk.assigned_node_id = node.node_id
                    chunk.assigned_site_id = node.site_id
                    chunk.current_attempt_id = attempt_id
                    chunk.lease_id = lease_id
                    chunk.lease_expires_at = lease_exp
                    chunk.reconcile_until = None
                    chunk.input_released_at = None if use_two_phase else now
                    chunk.assigned_at = now
                    chunk.attempts += 1

                    node.status = "processing"
                    node.execution_state = "executing"
                    node.operational_state = "computing"
                    node.active_chunk_id = chunk.id
                    node.active_job_id = job.id
                    node.cpu_percent = min(policy.max_cpu_percent, 74.0)
                    node.estimated_watts = energy_engine.calculate_node_watts(
                        "processing",
                        node.idle_watts,
                        node.load_watts,
                        node.sleep_watts,
                        node.cpu_percent,
                        power_state=node.power_state,
                        off_watts=node.off_watts,
                    )
                    node.temperature_c = round(42.0 + node.cpu_percent * 0.32, 1)
                    node.updated_at = now

                    selected_sites_set.add(node.site_id)
                    assigned_nodes_set.add(node.node_id)
                    job.selected_sites_json = json.dumps(sorted(selected_sites_set))
                    job.assigned_node_ids_json = json.dumps(sorted(assigned_nodes_set))

                    if use_two_phase:
                        # Phase 1: OFFER_ASSIGNMENT (metadata only — input payload withheld until verified ACK!)
                        cmd_payload: dict[str, Any] = {
                            "command": "OFFER_ASSIGNMENT",
                            "payload_mode": "two_phase",
                            "job_id": job.id,
                            "chunk_id": chunk.id,
                            "attempt_id": attempt_id,
                            "lease_id": lease_id,
                            "offer_id": node.offer_id,
                            "policy_version": node.policy_version,
                            "lease_ttl_sec": settings.chunk_lease_ttl_sec,
                            "input_version": chunk.input_version,
                            "site_id": node.site_id,
                            "node_id": node.node_id,
                            "task_type": job.task_type,
                            "executor_version": job.executor_version,
                            "data_label": job.data_label,
                            "item_count": len(items),
                            "doc_start_idx": chunk.doc_start_idx,
                            "doc_end_idx": chunk.doc_end_idx,
                        }
                        topic = "OFFER_ASSIGNMENT"
                    else:
                        cmd_payload = {
                            "command": "ASSIGN_CHUNK",
                            "payload_mode": "inline",
                            "job_id": job.id,
                            "chunk_id": chunk.id,
                            "attempt_id": attempt_id,
                            "lease_id": lease_id,
                            "offer_id": node.offer_id,
                            "policy_version": node.policy_version,
                            "lease_ttl_sec": settings.chunk_lease_ttl_sec,
                            "input_version": chunk.input_version,
                            "site_id": node.site_id,
                            "node_id": node.node_id,
                            "task_type": job.task_type,
                            "executor_version": job.executor_version,
                            "data_label": job.data_label,
                            "doc_start_idx": chunk.doc_start_idx,
                            "doc_end_idx": chunk.doc_end_idx,
                            "documents": items if job.task_type == "rag_embeddings" else [],
                            "items": items,
                        }
                        topic = "ASSIGN_CHUNK"

                    outbox_ev = await outbox_dispatcher.enqueue(
                        session,
                        topic=topic,
                        site_id=node.site_id,
                        node_id=node.node_id,
                        payload=cmd_payload,
                    )
                    await session.commit()
                    await outbox_dispatcher.notify_stream(outbox_ev)
                    dispatched += 1

                    sent = await ws_hub.send_agent_command(
                        node.node_id,
                        cmd_payload,
                        site_id=node.site_id,
                        prefer_gateway=settings.is_gateway_topology,
                    )
                    if sent:
                        await outbox_dispatcher.mark_dispatched(session, outbox_ev.id)
                    await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))
                    await ws_hub.broadcast_dashboard("job_updated", serialize_job(job))

            # Update queue depth metric
            q_cnt = (await session.execute(select(func.count(Chunk.id)).where(Chunk.status == "pending"))).scalar_one()
            QUEUE_DEPTH_CHUNKS.labels(site_id="ALL").set(int(q_cnt))
            return dispatched

    async def acknowledge_assignment(
        self,
        session: AsyncSession,
        job_id: str,
        chunk_id: str,
        *,
        node_id: str,
        attempt_id: str | None = None,
        lease_id: str | None = None,
        accepted: bool = True,
        reason_code: str | None = None,
        reason_he: str | None = None,
    ) -> dict[str, Any]:
        """Handle explicit worker/gateway assignment ACK or REJECT, releasing payload only after verified ACK."""
        now = utcnow()
        chunk = await session.get(Chunk, chunk_id)
        job = await session.get(Job, job_id)
        node = await session.get(Node, node_id)
        attempt = await session.get(ChunkAttempt, attempt_id) if attempt_id else None

        if chunk is None or job is None or (attempt_id and chunk.current_attempt_id != attempt_id):
            return {"ok": False, "reason": "stale_attempt"}
        if lease_id and chunk.lease_id and chunk.lease_id != lease_id:
            return {"ok": False, "reason": "lease_mismatch"}

        if accepted:
            policy = await policy_engine.get_state(session)
            if (
                policy.kill_switch_active
                or node is None
                or node.status == "user_active"
                or node.health_status == "unhealthy"
                or node.policy_group != "compute_only"
            ):
                accepted = False
                reason_code = "POST_OFFER_INELIGIBLE"
                reason_he = "תנאי העמדה או עצירת החירום השתנו לפני שחרור הקלט."

        if accepted:
            if attempt:
                attempt.status = "acked"
                attempt.acked_at = now
                started = _ensure_utc(attempt.started_at) or now
                attempt.ack_latency_ms = round(max(0.1, (now - started).total_seconds() * 1000.0), 2)

            payload_delivered = False
            if chunk.input_released_at is None and node is not None:
                # Phase 2: verified acceptance received -> release bounded input payload!
                try:
                    committed_ids = set(json.loads(chunk.committed_doc_ids_json or "[]"))
                except Exception:
                    committed_ids = set()
                items = await self._load_chunk_items(session, job, chunk, exclude_item_ids=committed_ids)
                chunk.input_released_at = now
                await session.commit()
                deliver_cmd = {
                    "command": "DELIVER_PAYLOAD",
                    "job_id": job.id,
                    "chunk_id": chunk.id,
                    "attempt_id": attempt_id or chunk.current_attempt_id,
                    "lease_id": lease_id or chunk.lease_id,
                    "site_id": node.site_id,
                    "node_id": node.node_id,
                    "task_type": job.task_type,
                    "executor_version": job.executor_version,
                    "input_version": chunk.input_version,
                    "documents": items if job.task_type == "rag_embeddings" else [],
                    "items": items,
                }
                payload_delivered = await ws_hub.send_agent_command(
                    node.node_id,
                    deliver_cmd,
                    site_id=node.site_id,
                    prefer_gateway=settings.is_gateway_topology,
                )
            else:
                await session.commit()
            return {"ok": True, "accepted": True, "payload_delivered": payload_delivered}

        # Assignment rejected by endpoint or gateway -> immediately release & requeue cleanly without leaking input!
        if attempt:
            attempt.status = "cancelled"
            attempt.cancel_reason = reason_code or "ASSIGNMENT_REJECTED"
            attempt.ended_at = now
            if attempt.offer_id:
                ofr = await session.get(ComputeOffer, attempt.offer_id)
                if ofr:
                    ofr.status = "withdrawn"
                    ofr.withdrawal_reason = reason_code
        chunk.status = "pending"
        chunk.assigned_node_id = None
        chunk.current_attempt_id = None
        chunk.lease_id = None
        chunk.lease_expires_at = None
        chunk.input_released_at = None
        chunk.error_message = reason_he or reason_code

        if node and node.active_chunk_id == chunk_id:
            node.active_chunk_id = None
            node.active_job_id = None
            node.offer_active = False
            if node.status == "processing":
                node.status = "available"
            node.execution_state = "idle"
            if node.operational_state == "computing":
                node.operational_state = "temporarily_busy"

        await session.commit()
        if node:
            await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))
        await self.dispatch_pending_chunks(session)
        return {"ok": True, "accepted": False, "requeued": True}

    async def _commit_workload_outputs(
        self,
        session: AsyncSession,
        *,
        job: Job,
        chunk: Chunk,
        node: Node,
        attempt_id: str | None,
        doc_outputs: list[dict[str, Any]],
        item_outputs: list[dict[str, Any]],
        embedding_dim: int,
        avg_vector_norm: float,
    ) -> tuple[int, int, int]:
        """Validate & durably persist real per-item outputs BEFORE crediting any work (ZERO placeholder fallback!).

        Returns (newly_committed_count, repeated_duplicate_count, rejected_invalid_count).
        """
        committed_new = 0
        repeated = 0
        rejected_invalid = 0

        try:
            explicit_item_ids = set(json.loads(chunk.item_ids_json or "[]"))
        except Exception:
            explicit_item_ids = set()
        valid_ids = explicit_item_ids or {f"DOC-{i + 1:04d}" for i in range(chunk.doc_start_idx, chunk.doc_end_idx)}

        if job.task_type == "rag_embeddings":
            # Normalize either doc_outputs or item_outputs into validated 384-dim vectors
            candidates: list[dict[str, Any]] = []
            if doc_outputs:
                candidates = list(doc_outputs)
            elif item_outputs:
                for io in item_outputs:
                    out = (
                        io.get("payload")
                        if isinstance(io.get("payload"), dict)
                        else (io.get("output") if isinstance(io.get("output"), dict) else io)
                    )
                    candidates.append(
                        {
                            "doc_id": io.get("item_id") or out.get("doc_id"),
                            "embedding_dim": out.get("embedding_dim", len(out.get("vector") or [])),
                            "vector_norm": out.get("vector_norm", avg_vector_norm),
                            "vector_checksum": out.get("vector_checksum") or io.get("output_digest") or "",
                            "vector": out.get("vector") or [],
                        }
                    )

            for item in candidates:
                doc_id = str(item.get("doc_id", ""))
                vec = item.get("vector") or []
                dim = int(item.get("embedding_dim", len(vec)))
                if doc_id not in valid_ids or dim != 384 or len(vec) != 384:
                    rejected_invalid += 1
                    continue
                result_key = f"{job.id}:{doc_id}"
                existing_res = (
                    await session.execute(select(DocumentResult).where(DocumentResult.result_key == result_key))
                ).scalar_one_or_none()
                if existing_res is not None:
                    repeated += 1
                    continue

                out_path = self._result_store_path(job.id, doc_id)
                vec_bytes = json.dumps(vec).encode("utf-8")
                checksum = str(item.get("vector_checksum") or hashlib.sha256(vec_bytes).hexdigest()[:16])
                out_payload = {
                    "job_id": job.id,
                    "chunk_id": chunk.id,
                    "doc_id": doc_id,
                    "attempt_id": attempt_id,
                    "site_id": node.site_id,
                    "node_id": node.node_id,
                    "embedding_dim": dim,
                    "vector_norm": float(item.get("vector_norm", avg_vector_norm)),
                    "vector_checksum": checksum,
                    "vector": vec,
                }
                out_path.write_text(json.dumps(out_payload), encoding="utf-8")
                try:
                    async with session.begin_nested():
                        session.add(
                            DocumentResult(
                                result_key=result_key,
                                job_id=job.id,
                                chunk_id=chunk.id,
                                doc_id=doc_id,
                                attempt_id=attempt_id,
                                site_id=node.site_id,
                                node_id=node.node_id,
                                embedding_dim=dim,
                                vector_norm=float(item.get("vector_norm", avg_vector_norm)),
                                vector_checksum=checksum,
                                storage_path=str(out_path),
                            )
                        )
                        session.add(
                            WorkloadOutput(
                                result_key=result_key,
                                job_id=job.id,
                                chunk_id=chunk.id,
                                item_id=doc_id,
                                task_type=job.task_type,
                                executor_version=job.executor_version,
                                attempt_id=attempt_id,
                                site_id=node.site_id,
                                node_id=node.node_id,
                                output_digest=checksum,
                                output_json=json.dumps(
                                    {
                                        "doc_id": doc_id,
                                        "embedding_dim": dim,
                                        "vector_norm": float(item.get("vector_norm", avg_vector_norm)),
                                        "vector_checksum": checksum,
                                        "storage_path": str(out_path),
                                    },
                                    ensure_ascii=False,
                                ),
                                storage_path=str(out_path),
                            )
                        )
                        await session.flush()
                    committed_new += 1
                except IntegrityError:
                    repeated += 1

            doc_rows = list(
                (await session.execute(select(DocumentResult.doc_id).where(DocumentResult.chunk_id == chunk.id)))
                .scalars()
                .all()
            )
            chunk.committed_doc_ids_json = json.dumps(sorted(set(doc_rows)))
            chunk.completed_docs_in_chunk = len(set(doc_rows))
        else:
            # All 6 non-embedding typed workload families -> validate EVERY output before crediting!
            for raw_out in item_outputs:
                if not isinstance(raw_out, dict):
                    rejected_invalid += 1
                    continue
                iid = str(raw_out.get("item_id", ""))
                out_obj = (
                    raw_out.get("payload")
                    if isinstance(raw_out.get("payload"), dict)
                    else (raw_out.get("output") if isinstance(raw_out.get("output"), dict) else raw_out)
                )
                ok_v, _err = validate_task_output_item(job.task_type, out_obj)
                if not ok_v or (valid_ids and iid not in valid_ids):
                    rejected_invalid += 1
                    continue
                result_key = f"{job.id}:{iid}"
                existing_wo = (
                    await session.execute(select(WorkloadOutput).where(WorkloadOutput.result_key == result_key))
                ).scalar_one_or_none()
                if existing_wo is not None:
                    repeated += 1
                    continue
                out_json = json.dumps(out_obj, ensure_ascii=False, sort_keys=True)
                digest = str(raw_out.get("output_digest") or hashlib.sha256(out_json.encode("utf-8")).hexdigest()[:16])
                try:
                    async with session.begin_nested():
                        session.add(
                            WorkloadOutput(
                                result_key=result_key,
                                job_id=job.id,
                                chunk_id=chunk.id,
                                item_id=iid,
                                task_type=job.task_type,
                                executor_version=job.executor_version,
                                attempt_id=attempt_id,
                                site_id=node.site_id,
                                node_id=node.node_id,
                                output_digest=digest,
                                output_json=out_json,
                                storage_path=None,
                            )
                        )
                        await session.flush()
                    committed_new += 1
                except IntegrityError:
                    repeated += 1

            wo_rows = list(
                (await session.execute(select(WorkloadOutput.item_id).where(WorkloadOutput.chunk_id == chunk.id)))
                .scalars()
                .all()
            )
            chunk.committed_doc_ids_json = json.dumps(sorted(set(wo_rows)))
            chunk.completed_docs_in_chunk = len(set(wo_rows))

        if committed_new > 0:
            WORKLOAD_ITEMS_COMMITTED_TOTAL.labels(site_id=node.site_id, task_type=job.task_type).inc(committed_new)
            if job.task_type == "rag_embeddings":
                DOCS_COMMITTED_TOTAL.labels(site_id=node.site_id).inc(committed_new)
        if repeated > 0:
            job.repeated_docs_count += repeated
            DOCS_REPEATED_TOTAL.labels(site_id=node.site_id).inc(repeated)

        return committed_new, repeated, rejected_invalid

    async def _finalize_completed_job(self, session: AsyncSession, job: Job, now: datetime) -> None:
        """Close all remaining open ChunkAttempts, compute canonical result_digest, and update WorkloadDemand."""
        job.status = "completed"
        job.completed_at = now
        job.waiting_reason_code = None
        job.waiting_reason_he = None

        # Close ANY lingering open attempts (Section 8.4 fix: never leave open attempts on completed jobs!)
        open_atts = list(
            (
                await session.execute(
                    select(ChunkAttempt).where(
                        ChunkAttempt.job_id == job.id,
                        ChunkAttempt.status.in_(["dispatched", "acked", "running"]),
                    )
                )
            )
            .scalars()
            .all()
        )
        for att in open_atts:
            att.status = "superseded"
            att.cancel_reason = "JOB_COMPLETED"
            att.ended_at = now

        # Compute deterministic result digest across all committed outputs
        out_rows = list(
            (
                await session.execute(
                    select(WorkloadOutput.item_id, WorkloadOutput.output_digest)
                    .where(WorkloadOutput.job_id == job.id)
                    .order_by(WorkloadOutput.item_id.asc())
                )
            ).all()
        )
        if out_rows:
            dig_src = "|".join(f"{r[0]}:{r[1]}" for r in out_rows)
            job.result_digest = hashlib.sha256(dig_src.encode("utf-8")).hexdigest()[:32]

        if job.demand_id:
            dem = await session.get(WorkloadDemand, job.demand_id)
            if dem is not None:
                dem.status = "completed"
                dem.result_digest = job.result_digest
                dem.updated_at = now

    async def complete_chunk(
        self,
        session: AsyncSession,
        job_id: str,
        chunk_id: str,
        *,
        node_id: str,
        docs_processed: int,
        embedding_dim: int,
        avg_vector_norm: float,
        processing_time_ms: float,
        attempt_id: str | None = None,
        lease_id: str | None = None,
        task_type: str | None = None,
        executor_version: str | None = None,
        model_load_ms: float = 0.0,
        inference_ms: float = 0.0,
        cold_start: bool = False,
        vector_checksum: str | None = None,
        doc_outputs: list[dict[str, Any]] | None = None,
        item_outputs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Idempotently validate & commit real per-item outputs before crediting chunk/job progress."""
        chunk = await session.get(Chunk, chunk_id)
        job = await session.get(Job, job_id)
        node = await session.get(Node, node_id)
        if chunk is None or job is None or node is None:
            return {"accepted": False, "reason": "not_found"}

        if job.task_type == "rag_embeddings" and embedding_dim != 384:
            return {"accepted": False, "reason": "invalid_embedding_dim"}

        # Idempotent handling of duplicate/late results: never double-credit, track repeated work separately
        if chunk.status == "completed":
            dup_cnt = len(doc_outputs or item_outputs or []) or max(0, docs_processed)
            if dup_cnt > 0:
                job.repeated_docs_count += dup_cnt
                DOCS_REPEATED_TOTAL.labels(site_id=node.site_id).inc(dup_cnt)
                await session.commit()
            return {"accepted": True, "duplicate": True, "reason": "already_committed"}

        if (
            chunk.status != "assigned"
            or chunk.assigned_node_id != node_id
            or job.status != "running"
            or (attempt_id and chunk.current_attempt_id and chunk.current_attempt_id != attempt_id)
            or (lease_id and chunk.lease_id and chunk.lease_id != lease_id)
        ):
            if node.active_chunk_id == chunk_id:
                node.active_chunk_id = None
                node.active_job_id = None
                if node.status == "processing":
                    node.status = "available"
                if node.execution_state in {"executing", "stopping"}:
                    node.execution_state = "idle"
            if docs_processed > 0:
                job.repeated_docs_count += docs_processed
                DOCS_REPEATED_TOTAL.labels(site_id=node.site_id).inc(docs_processed)
            await session.commit()
            return {"accepted": False, "reason": "stale_or_preempted"}

        now = utcnow()
        newly_committed, repeated, rejected_invalid = await self._commit_workload_outputs(
            session,
            job=job,
            chunk=chunk,
            node=node,
            attempt_id=attempt_id or chunk.current_attempt_id,
            doc_outputs=doc_outputs or [],
            item_outputs=item_outputs or [],
            embedding_dim=embedding_dim,
            avg_vector_norm=avg_vector_norm,
        )

        # Reject completely empty/unvalidated completion payloads (ZERO summary_compat placeholder credit!)
        if newly_committed == 0 and repeated == 0 and chunk.completed_docs_in_chunk < chunk.doc_count:
            return {
                "accepted": False,
                "reason": "invalid_or_missing_item_outputs",
                "rejected_invalid": rejected_invalid,
            }

        # Compute incremental compute energy honestly for this attempt
        elapsed_hours = max(processing_time_ms, 20.0) / 3_600_000.0
        chunk_watts = energy_engine.calculate_node_watts(
            "processing",
            node.idle_watts,
            node.load_watts,
            node.sleep_watts,
            max(node.cpu_percent, 70.0),
            power_state=node.power_state,
            off_watts=node.off_watts,
        )
        inc_watts = max(0.0, chunk_watts - node.idle_watts)
        chunk_wh = round(chunk_watts * elapsed_hours, 6)
        inc_wh = round(inc_watts * elapsed_hours, 6)

        att = await session.get(ChunkAttempt, attempt_id or chunk.current_attempt_id or "")
        if att:
            att.status = "completed"
            att.docs_committed = newly_committed
            att.docs_repeated = repeated
            att.model_load_ms = round(model_load_ms, 2)
            att.inference_ms = round(inference_ms or processing_time_ms, 2)
            att.cold_start = cold_start
            att.energy_wh = chunk_wh
            att.ended_at = now
            if att.offer_id:
                ofr = await session.get(ComputeOffer, att.offer_id)
                if ofr and ofr.status == "reserved":
                    ofr.status = "active"
                    ofr.reserved_by_attempt_id = None

        chunk_done = chunk.completed_docs_in_chunk >= chunk.doc_count
        if chunk_done:
            chunk.status = "completed"
            chunk.completed_at = now
        else:
            # Partial result — keep chunk pending for remaining uncommitted items!
            chunk.status = "pending"
            chunk.assigned_node_id = None
            chunk.input_released_at = None
        chunk.current_attempt_id = None
        chunk.lease_id = None
        chunk.lease_expires_at = None
        chunk.reconcile_until = None
        chunk.embedding_dim = embedding_dim if job.task_type == "rag_embeddings" else 0
        chunk.avg_vector_norm = round(avg_vector_norm, 4) if job.task_type == "rag_embeddings" else None
        chunk.processing_time_ms = round(processing_time_ms, 2)
        chunk.energy_wh = round(chunk.energy_wh + chunk_wh, 6)

        # Release node cleanly
        node.active_chunk_id = None
        node.active_job_id = None
        node.total_docs_processed += newly_committed
        node.total_energy_wh = round(node.total_energy_wh + chunk_wh, 6)
        eff_docs = max(1, newly_committed or docs_processed)
        eff_inf_s = max((inference_ms or processing_time_ms) / 1000.0, 0.02)
        if job.task_type == "rag_embeddings":
            chunk_dps = eff_docs / eff_inf_s
            node.measured_docs_per_sec = (
                round(chunk_dps, 2)
                if node.measured_docs_per_sec is None
                else round(node.measured_docs_per_sec * 0.6 + chunk_dps * 0.4, 2)
            )
            node.efficiency_docs_per_wh = energy_engine.calculate_efficiency_docs_per_wh(
                node.measured_docs_per_sec, node.load_watts
            )
        if node.status == "processing":
            node.status = "available"
            node.execution_state = "offering" if node.offer_active else "idle"
            node.operational_state = "compute_ready" if node.offer_active else "temporarily_busy"
            node.cpu_percent = 8.0
            node.estimated_watts = energy_engine.calculate_node_watts(
                "available", node.idle_watts, node.load_watts, node.sleep_watts, node.cpu_percent
            )
            node.temperature_c = 37.0
        node.updated_at = now

        # Recompute authoritative job progress directly from unique persisted outputs (zero double-counting!)
        if job.task_type == "rag_embeddings":
            unique_items = int(
                (
                    await session.execute(select(func.count(DocumentResult.id)).where(DocumentResult.job_id == job_id))
                ).scalar_one()
            )
        else:
            unique_items = int(
                (
                    await session.execute(select(func.count(WorkloadOutput.id)).where(WorkloadOutput.job_id == job_id))
                ).scalar_one()
            )
        all_chunks = list((await session.execute(select(Chunk).where(Chunk.job_id == job_id))).scalars().all())
        completed_chunks_count = sum(1 for c in all_chunks if c.status == "completed")
        job.completed_chunks = completed_chunks_count
        job.completed_docs = min(job.total_docs, unique_items)

        # Honest job energy accounting from ALL attempts (including retried/failed attempts, NO artificial 1.15x floor!)
        attempts_res = await session.execute(select(ChunkAttempt).where(ChunkAttempt.job_id == job_id))
        all_attempts = list(attempts_res.scalars().all())
        total_attempts_wh = (
            sum(a.energy_wh for a in all_attempts) if all_attempts else sum(c.energy_wh for c in all_chunks)
        )

        started_ts = _ensure_utc(job.started_at) or now
        elapsed_sec = max(0.1, (now - started_ts).total_seconds())
        job.throughput_docs_per_sec = round(job.completed_docs / elapsed_sec, 2)

        policy = await policy_engine.get_state(session)
        ref_dps = node.measured_docs_per_sec or node.estimated_docs_per_sec or 8.0
        unmanaged_duration_sec = job.completed_docs / max(ref_dps, 1.0)
        unmanaged_wh = round(node.load_watts * (unmanaged_duration_sec / 3600.0), 5)

        job.energy_consumed_wh = round(total_attempts_wh if total_attempts_wh > 0 else inc_wh, 5)
        job.baseline_energy_wh = unmanaged_wh
        job.energy_saved_wh = round(job.baseline_energy_wh - job.energy_consumed_wh, 5)
        job.cost_ils = round((job.energy_consumed_wh / 1000.0) * policy.tariff_ils_per_kwh, 5)
        job.savings_ils = round((job.energy_saved_wh / 1000.0) * policy.tariff_ils_per_kwh, 5)

        job_finished = (
            job.completed_chunks >= job.total_chunks and job.total_chunks > 0 and job.completed_docs >= job.total_docs
        )
        if job_finished:
            await self._finalize_completed_job(session, job, now)

        await session.commit()
        await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))
        await ws_hub.broadcast_dashboard("job_updated", serialize_job(job))

        if job_finished:
            await self._emit_orchestrator_event("JOB_COMPLETED", {"job_id": job.id})
        else:
            await self.dispatch_pending_chunks(session)

        return {
            "accepted": True,
            "newly_committed": newly_committed,
            "repeated": repeated,
            "rejected_invalid": rejected_invalid,
            "job_completed": job_finished,
        }

    async def handle_user_return(
        self,
        session: AsyncSession,
        node_id: str,
        *,
        reason_code: str = "LOCAL_USER_RECLAIM",
    ) -> dict[str, Any]:
        """Sub-second preemption & offer revocation with unified cooldown and gateway-safe partial reconciliation."""
        t0 = time.monotonic()
        node = await session.get(Node, node_id)
        if node is None:
            return {"ok": False, "error": "node_not_found"}

        preempted_chunk_id = node.active_chunk_id
        preempted_job_id = node.active_job_id
        preempted_attempt_id = None
        now = utcnow()

        # Revoke active offer immediately
        if node.offer_id:
            ofr = await session.get(ComputeOffer, node.offer_id)
            if ofr:
                ofr.status = "withdrawn"
                ofr.withdrawal_reason = reason_code
        node.offer_active = False
        node.offer_id = None
        node.offered_cpu_cores = 0.0
        node.offered_ram_gb = 0.0

        node.status = "user_active"
        node.presence_state = "active"
        node.execution_state = "cooldown"
        node.operational_state = "temporarily_busy"
        node.cooldown_until = now + timedelta(seconds=settings.reclaim_cooldown_sec)
        node.active_chunk_id = None
        node.active_job_id = None
        node.cpu_percent = 28.0
        node.ram_percent = max(node.ram_percent, 42.0)
        node.estimated_watts = energy_engine.calculate_node_watts(
            "user_active", node.idle_watts, node.load_watts, node.sleep_watts, node.cpu_percent
        )
        node.temperature_c = 44.0
        node.last_decision_code = reason_code
        node.last_decision_reason_he = "המשתמש חזר לעמדה — ההצעה בוטלה והעיבוד הופסק מיד."
        node.updated_at = now

        requeued = False
        reconciling = False
        if preempted_chunk_id:
            self._preempt_started_mono[preempted_chunk_id] = t0
            chunk = await session.get(Chunk, preempted_chunk_id)
            if chunk and chunk.status == "assigned":
                preempted_attempt_id = chunk.current_attempt_id
                if settings.is_gateway_topology and ws_hub.is_gateway_connected(node.site_id):
                    # Brief reconciliation grace window so worker's partial completed items commit BEFORE redispatch!
                    chunk.status = "reconciling"
                    chunk.reconcile_until = now + timedelta(seconds=settings.partial_reconcile_grace_sec)
                    chunk.preemption_latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
                    reconciling = True
                    requeued = True
                else:
                    if preempted_attempt_id:
                        att = await session.get(ChunkAttempt, preempted_attempt_id)
                        if att:
                            att.status = "cancelled"
                            att.cancel_reason = reason_code
                            att.end_to_end_stop_ms = round((time.monotonic() - t0) * 1000.0, 2)
                            att.ended_at = now
                    chunk.status = "pending"
                    chunk.assigned_node_id = None
                    chunk.current_attempt_id = None
                    chunk.lease_id = None
                    chunk.lease_expires_at = None
                    chunk.input_released_at = None
                    chunk.assigned_at = None
                    chunk.preemption_latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
                    requeued = True

            if preempted_job_id:
                job = await session.get(Job, preempted_job_id)
                if job:
                    job.preemptions_count += 1
                    job.disruptions_handled += 1
                    if job.last_preemption_ms is None:
                        job.last_preemption_ms = round((time.monotonic() - t0) * 1000.0, 2)
                    try:
                        nids = json.loads(job.assigned_node_ids_json or "[]")
                    except Exception:
                        nids = []
                    if node_id in nids:
                        job.assigned_node_ids_json = json.dumps([x for x in nids if x != node_id])

        await session.commit()

        await ws_hub.send_agent_command(
            node_id,
            {
                "command": "PREEMPT_CHUNK",
                "chunk_id": preempted_chunk_id,
                "attempt_id": preempted_attempt_id,
                "reason": reason_code,
                "new_status": "user_active",
            },
            site_id=node.site_id,
            prefer_gateway=settings.is_gateway_topology,
        )
        await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))

        controller_latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
        if requeued and not reconciling:
            await self.dispatch_pending_chunks(session)

        if preempted_job_id:
            job = await session.get(Job, preempted_job_id)
            if job:
                await ws_hub.broadcast_dashboard("job_updated", serialize_job(job))

        await self._emit_orchestrator_event(
            "USER_RETURNED",
            {
                "node_id": node_id,
                "site_id": node.site_id,
                "job_id": preempted_job_id,
                "chunk_id": preempted_chunk_id,
                "requeued": requeued,
                "reconciling": reconciling,
                "reason_code": reason_code,
                "controller_latency_ms": controller_latency_ms,
            },
        )
        return {
            "ok": True,
            "node_id": node_id,
            "site_id": node.site_id,
            "status": "user_active",
            "preempted_chunk_id": preempted_chunk_id,
            "requeued": requeued,
            "reconciling": reconciling,
            "reason_code": reason_code,
            "cooldown_sec": settings.reclaim_cooldown_sec,
            "preemption_latency_ms": controller_latency_ms,
        }

    async def acknowledge_chunk_preemption(
        self,
        session: AsyncSession,
        job_id: str,
        chunk_id: str,
        *,
        node_id: str,
        preemption_latency_ms: float,
        docs_completed_before_preempt: int = 0,
        attempt_id: str | None = None,
        task_type: str | None = None,
        executor_version: str | None = None,
        reason: str = "LOCAL_STOP",
        model_load_ms: float = 0.0,
        inference_ms: float = 0.0,
        cold_start: bool = False,
        doc_outputs: list[dict[str, Any]] | None = None,
        item_outputs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Commit partial completed micro-batches AND record worker-local vs end-to-end stop timing separately.

        NEVER overwrites an earlier user-return latency measurement with a subsequent failure ACK!
        """
        t0 = self._preempt_started_mono.pop(chunk_id, None)
        e2e_ms = round((time.monotonic() - t0) * 1000.0, 2) if t0 is not None else round(preemption_latency_ms, 2)
        worker_ms = round(max(0.5, preemption_latency_ms), 2)
        now = utcnow()

        STOP_LATENCY_MS.labels(scope="worker_local").observe(worker_ms)
        STOP_LATENCY_MS.labels(scope="end_to_end").observe(e2e_ms)

        chunk = await session.get(Chunk, chunk_id)
        job = await session.get(Job, job_id)
        node = await session.get(Node, node_id)

        committed_partial = 0
        if chunk and job and node and (doc_outputs or item_outputs):
            committed_partial, _, _ = await self._commit_workload_outputs(
                session,
                job=job,
                chunk=chunk,
                node=node,
                attempt_id=attempt_id,
                doc_outputs=doc_outputs or [],
                item_outputs=item_outputs or [],
                embedding_dim=384,
                avg_vector_norm=1.0,
            )
            if job.task_type == "rag_embeddings":
                unique_items = int(
                    (
                        await session.execute(
                            select(func.count(DocumentResult.id)).where(DocumentResult.job_id == job_id)
                        )
                    ).scalar_one()
                )
            else:
                unique_items = int(
                    (
                        await session.execute(
                            select(func.count(WorkloadOutput.id)).where(WorkloadOutput.job_id == job_id)
                        )
                    ).scalar_one()
                )
            job.completed_docs = min(job.total_docs, unique_items)

        # Record per-attempt timing without clobbering earlier preemption event latencies
        att = await session.get(ChunkAttempt, attempt_id or (chunk.current_attempt_id if chunk else "") or "")
        if att:
            att.status = "partial" if committed_partial > 0 else "cancelled"
            att.docs_committed = max(att.docs_committed, committed_partial)
            att.stop_latency_ms = worker_ms
            att.end_to_end_stop_ms = e2e_ms
            att.model_load_ms = round(model_load_ms, 2)
            att.inference_ms = round(inference_ms, 2)
            att.cold_start = cold_start
            att.cancel_reason = reason
            att.ended_at = att.ended_at or now

        job_finished = False
        if chunk:
            if chunk.preemption_latency_ms is None or reason in {"USER_RETURNED", "LOCAL_USER_RECLAIM"}:
                chunk.preemption_latency_ms = worker_ms
            # Reconcile chunk after partial commit: mark completed if all items done, else requeue remaining!
            if chunk.status in {"assigned", "reconciling"} and (
                chunk.assigned_node_id == node_id or chunk.status == "reconciling"
            ):
                if chunk.completed_docs_in_chunk >= chunk.doc_count:
                    chunk.status = "completed"
                    chunk.completed_at = now
                else:
                    chunk.status = "pending"
                    chunk.assigned_node_id = None
                    chunk.input_released_at = None
                chunk.current_attempt_id = None
                chunk.lease_id = None
                chunk.lease_expires_at = None
                chunk.reconcile_until = None
                if node and node.active_chunk_id == chunk_id:
                    node.active_chunk_id = None
                    node.active_job_id = None
                if node and reason in {"USER_RETURNED", "LOCAL_USER_RECLAIM"}:
                    node.status = "user_active"
                    node.presence_state = "active"
                    node.execution_state = "cooldown"
                    node.operational_state = "temporarily_busy"
                    node.offer_active = False
                    node.offered_cpu_cores = 0.0
                    node.offered_ram_gb = 0.0
                    node.cooldown_until = now + timedelta(seconds=settings.reclaim_cooldown_sec)

        if job:
            all_chunks = list((await session.execute(select(Chunk).where(Chunk.job_id == job_id))).scalars().all())
            job.completed_chunks = sum(1 for c in all_chunks if c.status == "completed")
            if job.last_preemption_ms is None or reason in {"USER_RETURNED", "LOCAL_USER_RECLAIM"}:
                job.last_preemption_ms = worker_ms
            if (
                job.completed_chunks >= job.total_chunks
                and job.total_chunks > 0
                and job.completed_docs >= job.total_docs
            ):
                job_finished = True
                await self._finalize_completed_job(session, job, now)
            await session.commit()
            await ws_hub.broadcast_dashboard("job_updated", serialize_job(job))
        else:
            await session.commit()

        if job_finished and job:
            await self._emit_orchestrator_event("JOB_COMPLETED", {"job_id": job.id})
        else:
            await self.dispatch_pending_chunks(session)
        return {
            "ok": True,
            "worker_stop_latency_ms": worker_ms,
            "end_to_end_stop_ms": e2e_ms,
            "committed_partial_docs": committed_partial,
            "job_completed": job_finished,
            "reason": reason,
        }

    async def handle_node_offline(
        self,
        session: AsyncSession,
        node_id: str,
        *,
        notify_agent_crash: bool = False,
        reason: str = "איבוד פעימת לב / ניתוק עמדה",
    ) -> dict[str, Any]:
        """Transition node to offline (unknown connectivity), revoke offers, requeue uncommitted chunks."""
        node = await session.get(Node, node_id)
        if node is None:
            return {"ok": False, "error": "node_not_found"}

        now = utcnow()
        lost_chunk_id = node.active_chunk_id
        lost_job_id = node.active_job_id

        if node.offer_id:
            ofr = await session.get(ComputeOffer, node.offer_id)
            if ofr:
                ofr.status = "expired"
                ofr.withdrawal_reason = "NODE_OFFLINE"

        node.status = "offline"
        node.connection_state = "offline"
        node.power_state = "unknown"  # Missing heartbeat == unknown connectivity, NEVER confirmed off!
        node.execution_state = "idle"
        node.offer_active = False
        node.offer_id = None
        node.offered_cpu_cores = 0.0
        node.offered_ram_gb = 0.0
        node.connected = False
        node.active_chunk_id = None
        node.active_job_id = None
        node.cpu_percent = 0.0
        node.estimated_watts = 0.0
        node.temperature_c = 25.0
        node.updated_at = now

        requeued = False
        affected_jobs: set[str] = set()
        if lost_job_id:
            affected_jobs.add(lost_job_id)

        stale_res = await session.execute(
            select(Chunk).where(Chunk.assigned_node_id == node_id, Chunk.status == "assigned")
        )
        for c in stale_res.scalars().all():
            if c.current_attempt_id:
                att = await session.get(ChunkAttempt, c.current_attempt_id)
                if att and att.status in {"dispatched", "acked", "running"}:
                    att.status = "failed"
                    att.cancel_reason = "NODE_OFFLINE"
                    att.ended_at = now
            c.status = "pending"
            c.assigned_node_id = None
            c.current_attempt_id = None
            c.lease_id = None
            c.lease_expires_at = None
            c.assigned_at = None
            requeued = True
            affected_jobs.add(c.job_id)

        for jid in affected_jobs:
            job = await session.get(Job, jid)
            if job:
                job.disruptions_handled += 1
                try:
                    nids = json.loads(job.assigned_node_ids_json or "[]")
                except Exception:
                    nids = []
                if node_id in nids:
                    job.assigned_node_ids_json = json.dumps([x for x in nids if x != node_id])

        await session.commit()

        if notify_agent_crash:
            await ws_hub.send_agent_command(
                node_id,
                {"command": "SIMULATE_CRASH", "reason": reason},
                site_id=node.site_id,
                prefer_gateway=settings.is_gateway_topology,
            )

        await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))

        if requeued:
            await self.dispatch_pending_chunks(session)

        for jid in affected_jobs:
            job = await session.get(Job, jid)
            if job:
                await ws_hub.broadcast_dashboard("job_updated", serialize_job(job))

        await self._emit_orchestrator_event(
            "NODE_OFFLINE",
            {
                "node_id": node_id,
                "site_id": node.site_id,
                "job_id": lost_job_id or (next(iter(affected_jobs), None)),
                "chunk_id": lost_chunk_id,
                "requeued": requeued,
                "reason": reason,
            },
        )
        return {"ok": True, "node_id": node_id, "site_id": node.site_id, "status": "offline", "requeued": requeued}

    async def handle_site_disconnected(
        self,
        session: AsyncSession,
        site_id: str,
        *,
        reason: str = "ניתוק שער אתר",
        lab_partition: bool = False,
        partition_ttl_sec: float = 120.0,
    ) -> dict[str, Any]:
        """Handle site outage or sustained lab partition: count outage once, revoke site offers, requeue ALL jobs."""
        site = await session.get(Site, site_id)
        if site is None:
            return {"ok": False, "error": "site_not_found"}

        now = utcnow()
        was_connected = site.gateway_connected
        site.gateway_connected = False
        site.status = "disconnected"
        if was_connected:
            site.outage_count += 1  # Count site outage ONCE!
        if lab_partition:
            eff_ttl = max(5.0, min(float(settings.lab_partition_max_sec), float(partition_ttl_sec)))
            site.lab_partitioned = True
            site.lab_partition_until = now + timedelta(seconds=eff_ttl)
            site.lab_partition_reason = reason
        site.updated_at = now
        SITE_GATEWAY_UP.labels(site_id=site_id).set(0)

        # Revoke all active offers at this site
        offers_res = await session.execute(
            select(ComputeOffer).where(ComputeOffer.site_id == site_id, ComputeOffer.status.in_(["active", "reserved"]))
        )
        for ofr in offers_res.scalars().all():
            ofr.status = "expired"
            ofr.withdrawal_reason = "SITE_OUTAGE"

        # Mark site nodes disconnected & retain per-attempt evidence while requeuing uncommitted chunks across ALL jobs
        nodes_res = await session.execute(select(Node).where(Node.site_id == site_id))
        site_nodes = list(nodes_res.scalars().all())
        site_node_ids = {n.node_id for n in site_nodes}
        for n in site_nodes:
            n.connected = False
            n.connection_state = "offline"
            n.status = "offline"
            n.power_state = "unknown"
            n.operational_state = "protected" if (n.policy_group == "protected" or n.is_critical) else "unknown"
            n.offer_active = False
            n.offer_id = None
            n.offered_cpu_cores = 0.0
            n.offered_ram_gb = 0.0
            n.active_chunk_id = None
            n.active_job_id = None
            n.estimated_watts = 0.0
            n.updated_at = now

        affected_jobs: set[str] = set()
        requeued_chunks = 0
        if site_node_ids:
            ch_res = await session.execute(
                select(Chunk).where(
                    Chunk.assigned_node_id.in_(site_node_ids), Chunk.status.in_(["assigned", "reconciling"])
                )
            )
            for c in ch_res.scalars().all():
                if c.current_attempt_id:
                    att = await session.get(ChunkAttempt, c.current_attempt_id)
                    if att and att.status in {"dispatched", "acked", "running"}:
                        att.status = "failed"
                        att.cancel_reason = "SITE_GATEWAY_LOST"
                        att.ended_at = now
                c.status = "pending"
                c.assigned_node_id = None
                c.current_attempt_id = None
                c.lease_id = None
                c.lease_expires_at = None
                c.reconcile_until = None
                c.input_released_at = None
                c.assigned_at = None
                requeued_chunks += 1
                affected_jobs.add(c.job_id)

        for jid in affected_jobs:
            job = await session.get(Job, jid)
            if job:
                job.disruptions_handled += 1

        await session.commit()

        if lab_partition and ws_hub.is_gateway_connected(site_id):
            await ws_hub.send_gateway_frame(
                site_id,
                {
                    "protocol_version": "2.0",
                    "type": "LAB_PARTITION",
                    "site_id": site_id,
                    "priority": "high",
                    "timestamp_utc": now.isoformat(),
                    "payload": {
                        "command": "LAB_PARTITION",
                        "active": True,
                        "ttl_sec": max(5.0, min(float(settings.lab_partition_max_sec), float(partition_ttl_sec))),
                        "reason": reason,
                    },
                },
            )

        await ws_hub.broadcast_dashboard("site_updated", serialize_site(site))
        for n in site_nodes:
            await ws_hub.broadcast_dashboard("node_updated", serialize_node(n))

        await self.dispatch_pending_chunks(session)

        for jid in affected_jobs:
            job = await session.get(Job, jid)
            if job:
                await ws_hub.broadcast_dashboard("job_updated", serialize_job(job))

        await self._emit_orchestrator_event(
            "SITE_OFFLINE",
            {
                "site_id": site_id,
                "requeued_chunks": requeued_chunks,
                "affected_jobs": sorted(affected_jobs),
                "lab_partition": lab_partition,
                "reason": reason,
            },
        )
        return {
            "ok": True,
            "site_id": site_id,
            "lab_partitioned": site.lab_partitioned,
            "requeued_chunks": requeued_chunks,
            "affected_jobs": sorted(affected_jobs),
        }

    async def check_heartbeats(self, session: AsyncSession) -> list[str]:
        """Monitor node heartbeat timeouts, gateway freshness, ACK deadlines, and lease expirations."""
        now = utcnow()
        hb_cutoff = now - timedelta(seconds=settings.heartbeat_timeout_sec)

        # 1. Site gateway timeout & safety lab-partition auto-expiry check
        if settings.is_gateway_topology:
            gw_cutoff = now - timedelta(seconds=settings.gateway_timeout_sec)
            sites_res = await session.execute(select(Site))
            for site in sites_res.scalars().all():
                if site.lab_partitioned and site.lab_partition_until:
                    p_until = _ensure_utc(site.lab_partition_until)
                    if p_until and now >= p_until:
                        site.lab_partitioned = False
                        site.lab_partition_until = None
                        site.lab_partition_reason = None
                        if ws_hub.is_gateway_connected(site.site_id):
                            await ws_hub.send_gateway_frame(
                                site.site_id,
                                {
                                    "protocol_version": "2.0",
                                    "type": "LAB_PARTITION",
                                    "site_id": site.site_id,
                                    "priority": "high",
                                    "timestamp_utc": now.isoformat(),
                                    "payload": {"command": "LAB_PARTITION", "active": False},
                                },
                            )
                seen = _ensure_utc(site.gateway_last_seen_at)
                if seen is not None:
                    SITE_FRESHNESS_SECONDS.labels(site_id=site.site_id).set(max(0.0, (now - seen).total_seconds()))
                SITE_GATEWAY_UP.labels(site_id=site.site_id).set(
                    1 if (site.gateway_connected and not site.lab_partitioned) else 0
                )
                if (
                    site.gateway_connected
                    and not site.lab_partitioned
                    and (
                        (not ws_hub.is_gateway_connected(site.site_id) and seen and seen < gw_cutoff)
                        or (seen and seen < gw_cutoff)
                    )
                ):
                    await self.handle_site_disconnected(session, site.site_id, reason="פג תוקף אות החיים של שער האתר")

        # 2. Node heartbeat timeouts
        res = await session.execute(select(Node).where(Node.connected == True, Node.status != "offline"))  # noqa: E712
        timed_out: list[str] = []
        for node in res.scalars().all():
            hb = _ensure_utc(node.last_heartbeat_at)
            if hb is not None and hb < hb_cutoff:
                timed_out.append(node.node_id)

        for nid in timed_out:
            await self.handle_node_offline(
                session,
                nid,
                notify_agent_crash=False,
                reason=f"לא התקבלה פעימת לב מעל {settings.heartbeat_timeout_sec:.0f} שניות",
            )

        # 3. Expire stale offers
        exp_offers = list(
            (await session.execute(select(Node).where(Node.offer_active == True))).scalars().all()  # noqa: E712
        )
        for node in exp_offers:
            exp = _ensure_utc(node.offer_expires_at)
            if exp is not None and now > exp:
                node.offer_active = False
                node.offered_cpu_cores = 0.0
                node.offered_ram_gb = 0.0
                if node.offer_id:
                    ofr = await session.get(ComputeOffer, node.offer_id)
                    if ofr and ofr.status == "active":
                        ofr.status = "expired"
                node.offer_id = None

        # 4. Expired assignment ACKs, leases & partial-preemption reconcile grace windows
        requeue_needed = False
        rec_res = await session.execute(select(Chunk).where(Chunk.status == "reconciling"))
        for rch in rec_res.scalars().all():
            rec_until = _ensure_utc(rch.reconcile_until)
            if rec_until is None or now >= rec_until:
                if rch.current_attempt_id:
                    att = await session.get(ChunkAttempt, rch.current_attempt_id)
                    if att and att.status in {"dispatched", "acked", "running"}:
                        att.status = "cancelled"
                        att.cancel_reason = "PREEMPT_RECONCILE_TIMEOUT"
                        att.ended_at = now
                rch.status = "pending"
                rch.assigned_node_id = None
                rch.current_attempt_id = None
                rch.lease_id = None
                rch.lease_expires_at = None
                rch.reconcile_until = None
                rch.input_released_at = None
                requeue_needed = True

        att_res = await session.execute(select(ChunkAttempt).where(ChunkAttempt.status.in_(["dispatched", "acked"])))
        for att in att_res.scalars().all():
            ack_dead = _ensure_utc(att.ack_deadline_at)
            lease_exp = _ensure_utc(att.lease_expires_at)
            ack_missed = att.status == "dispatched" and ack_dead is not None and now > ack_dead
            lease_missed = lease_exp is not None and now > lease_exp
            if ack_missed or lease_missed:
                att.status = "expired"
                att.cancel_reason = "ACK_TIMEOUT" if ack_missed else "LEASE_EXPIRED"
                att.ended_at = now
                ch = await session.get(Chunk, att.chunk_id)
                if ch and ch.current_attempt_id == att.attempt_id and ch.status == "assigned":
                    ch.status = "pending"
                    ch.assigned_node_id = None
                    ch.current_attempt_id = None
                    ch.lease_id = None
                    ch.lease_expires_at = None
                    ch.input_released_at = None
                    requeue_needed = True
                nd = await session.get(Node, att.node_id)
                if nd and nd.active_chunk_id == att.chunk_id:
                    nd.active_chunk_id = None
                    nd.active_job_id = None
                    if nd.status == "processing":
                        nd.status = "available"
                    if nd.execution_state == "executing":
                        nd.execution_state = "idle"

        # 5. Expire timed-out agent-confirmed LabCommandRequest rows
        lab_reqs = list(
            (
                await session.execute(
                    select(LabCommandRequest).where(LabCommandRequest.status.in_(["requested", "accepted"]))
                )
            )
            .scalars()
            .all()
        )
        for lr in lab_reqs:
            exp_lr = _ensure_utc(lr.expires_at)
            if exp_lr is not None and now >= exp_lr:
                lr.status = "timed_out"
                lr.updated_at = now

        await session.commit()
        if requeue_needed:
            await self.dispatch_pending_chunks(session)

        # Update Prometheus per-site gauges
        all_nodes = list((await session.execute(select(Node))).scalars().all())
        by_site_group: dict[tuple[str, str], int] = {}
        offers_by_site: dict[str, int] = {}
        for n in all_nodes:
            if n.connected:
                by_site_group[(n.site_id, n.policy_group)] = by_site_group.get((n.site_id, n.policy_group), 0) + 1
            if n.offer_active:
                offers_by_site[n.site_id] = offers_by_site.get(n.site_id, 0) + 1
        for (sid, grp), cnt in by_site_group.items():
            AGENTS_CONNECTED.labels(site_id=sid, policy_group=grp).set(cnt)
        for sid, cnt in offers_by_site.items():
            ACTIVE_OFFERS.labels(site_id=sid).set(cnt)

        return timed_out

    async def set_node_power_state(
        self,
        session: AsyncSession,
        node_id: str,
        target_state: str,
        reason: str = "",
        actor: str = "ai_orchestrator",
        actor_role: str = "system",
    ) -> dict[str, Any]:
        """Legacy compatibility power transition (blocked in gateway/two-site mode where endpoints own power)."""
        action = "sleep_node" if target_state == "sleep" else "wake_node"
        verdict = await policy_engine.evaluate(
            session,
            action=action,
            target_node_id=node_id,
            context={"target_state": target_state, "reason": reason},
            actor=actor,
            actor_role=actor_role,
        )
        if not verdict.approved:
            return {"ok": False, **verdict.to_dict()}

        node = await session.get(Node, node_id)
        if node is None:
            return {"ok": False, "reason_he": f"העמדה {node_id} לא נמצאה."}

        requeued_chunk_id = None
        if target_state == "sleep" and node.active_chunk_id:
            requeued_chunk_id = node.active_chunk_id
            chunk = await session.get(Chunk, requeued_chunk_id)
            if chunk and chunk.status == "assigned":
                chunk.status = "pending"
                chunk.assigned_node_id = None
                chunk.current_attempt_id = None
                chunk.lease_id = None
                chunk.assigned_at = None
            node.active_chunk_id = None
            node.active_job_id = None
            await ws_hub.send_agent_command(
                node_id,
                {"command": "PREEMPT_CHUNK", "chunk_id": requeued_chunk_id, "reason": "POWER_SAVE"},
            )

        new_status = "sleep" if target_state == "sleep" else "available"
        node.status = new_status
        node.power_state = "simulated_off" if new_status == "sleep" else "on"
        node.power_mode_simulated = True  # Hard-enforced simulation in lab/Docker/CI
        node.cpu_percent = 0.0 if new_status == "sleep" else 7.0
        node.estimated_watts = energy_engine.calculate_node_watts(
            new_status,
            node.idle_watts,
            node.load_watts,
            node.sleep_watts,
            node.cpu_percent,
            power_state=node.power_state,
            off_watts=node.off_watts,
        )
        node.temperature_c = 28.0 if new_status == "sleep" else 36.0
        node.updated_at = utcnow()
        await session.commit()

        await ws_hub.send_agent_command(
            node_id,
            {"command": "SET_POWER_STATE", "target_state": new_status, "allow_real_os_sleep": False, "reason": reason},
        )
        await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))

        if requeued_chunk_id or new_status == "available":
            await self.dispatch_pending_chunks(session)

        return {
            "ok": True,
            "node_id": node_id,
            "status": new_status,
            "power_mode_simulated": True,
            **verdict.to_dict(),
        }

    async def reallocate_job(
        self,
        session: AsyncSession,
        job_id: str,
        node_ids: list[str],
        reason: str = "",
        actor: str = "ai_orchestrator",
        actor_role: str = "system",
    ) -> dict[str, Any]:
        """Update target worker set for a running job through the shared deterministic policy gate."""
        job = await session.get(Job, job_id)
        if job is None or job.status not in {"running", "queued"}:
            return {"ok": False, "verdict": "blocked", "reason_he": "המשימה אינה פעילה."}

        try:
            allowed_sites = json.loads(job.allowed_sites_json or "[]")
        except Exception:
            allowed_sites = []

        verdict = await policy_engine.evaluate(
            session,
            action="reallocate_job",
            target_node_id=None,
            context={"job_id": job_id, "node_ids": node_ids, "allowed_sites": allowed_sites or None, "reason": reason},
            actor=actor,
            actor_role=actor_role,
        )
        if not verdict.approved:
            return {"ok": False, **verdict.to_dict()}

        try:
            old_ids = set(json.loads(job.assigned_node_ids_json or "[]"))
        except Exception:
            old_ids = set()
        new_ids = set(node_ids)
        removed = old_ids - new_ids

        for nid in removed:
            node = await session.get(Node, nid)
            if node and node.active_job_id == job_id and node.active_chunk_id:
                chunk_id = node.active_chunk_id
                chunk = await session.get(Chunk, chunk_id)
                if chunk and chunk.status == "assigned":
                    chunk.status = "pending"
                    chunk.assigned_node_id = None
                    chunk.current_attempt_id = None
                    chunk.lease_id = None
                    chunk.assigned_at = None
                node.active_chunk_id = None
                node.active_job_id = None
                if node.status == "processing":
                    node.status = "available"
                    node.execution_state = "offering" if node.offer_active else "idle"
                    node.cpu_percent = 7.0
                    node.estimated_watts = energy_engine.calculate_node_watts(
                        "available", node.idle_watts, node.load_watts, node.sleep_watts, node.cpu_percent
                    )
                await ws_hub.send_agent_command(
                    nid,
                    {"command": "PREEMPT_CHUNK", "chunk_id": chunk_id, "reason": "REALLOCATED"},
                    site_id=node.site_id,
                    prefer_gateway=settings.is_gateway_topology,
                )
                await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))

        job.assigned_node_ids_json = json.dumps(node_ids)
        await session.commit()
        await ws_hub.broadcast_dashboard("job_updated", serialize_job(job))
        await self.dispatch_pending_chunks(session)
        return {"ok": True, "job_id": job_id, "assigned_node_ids": node_ids, **verdict.to_dict()}

    async def cancel_all_active_jobs(self, session: AsyncSession, reason: str = "EMERGENCY_STOP") -> int:
        """Immediately abort all running/queued jobs, revoke active offers, and send priority stops."""
        jobs_res = await session.execute(select(Job).where(Job.status.in_(["running", "queued"])))
        jobs = list(jobs_res.scalars().all())
        now = utcnow()
        for job in jobs:
            job.status = "cancelled"
            job.completed_at = now
            if job.demand_id:
                dem = await session.get(WorkloadDemand, job.demand_id)
                if dem and dem.status not in {"completed", "delivered", "acknowledged"}:
                    dem.status = "cancelled"
                    dem.updated_at = now

        chunks_res = await session.execute(
            select(Chunk).where(Chunk.status.in_(["pending", "assigned", "reconciling"]))
        )
        for chunk in chunks_res.scalars().all():
            if chunk.current_attempt_id:
                att = await session.get(ChunkAttempt, chunk.current_attempt_id)
                if att and att.status in {"dispatched", "acked", "running"}:
                    att.status = "cancelled"
                    att.cancel_reason = reason
                    att.ended_at = now
            chunk.status = "preempted"
            chunk.current_attempt_id = None
            chunk.lease_id = None
            chunk.error_message = reason

        # Revoke all active offers
        offers_res = await session.execute(select(ComputeOffer).where(ComputeOffer.status.in_(["active", "reserved"])))
        for ofr in offers_res.scalars().all():
            ofr.status = "withdrawn"
            ofr.withdrawal_reason = reason

        all_nodes = list((await session.execute(select(Node))).scalars().all())
        for node in all_nodes:
            had_chunk = node.active_chunk_id
            node.offer_active = False
            node.offer_id = None
            node.offered_cpu_cores = 0.0
            node.offered_ram_gb = 0.0
            if node.status == "processing" or had_chunk:
                node.status = "available"
                node.execution_state = "emergency_stopped" if reason == "EMERGENCY_STOP" else "idle"
                node.active_chunk_id = None
                node.active_job_id = None
                node.cpu_percent = 7.0
                node.estimated_watts = energy_engine.calculate_node_watts(
                    "available", node.idle_watts, node.load_watts, node.sleep_watts, node.cpu_percent
                )
                node.temperature_c = 36.0
                node.updated_at = now
                await ws_hub.send_agent_command(
                    node.node_id,
                    {"command": "PREEMPT_CHUNK", "chunk_id": had_chunk, "reason": reason},
                    site_id=node.site_id,
                    prefer_gateway=settings.is_gateway_topology,
                )
                await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))

        await session.commit()
        for job in jobs:
            await ws_hub.broadcast_dashboard("job_updated", serialize_job(job))
        return len(jobs)

    async def broadcast_emergency_stop(self, session: AsyncSession, *, active: bool, reason: str) -> dict[str, Any]:
        """Deliver latched emergency stop to all gateways/agents and mark unreachable sites unconfirmed."""
        sites = list((await session.execute(select(Site))).scalars().all())
        frame = {
            "protocol_version": "2.0",
            "type": "EMERGENCY_STOP",
            "priority": "high",
            "timestamp_utc": utcnow().isoformat(),
            "payload": {"command": "EMERGENCY_STOP", "active": active, "reason": reason},
        }
        acks: dict[str, Any] = {}
        for site in sites:
            if ws_hub.is_gateway_connected(site.site_id):
                sent = await ws_hub.send_gateway_frame(site.site_id, {**frame, "site_id": site.site_id})
                acks[site.site_id] = {
                    "status": "stop_requested" if sent else "unconfirmed_unreachable",
                    "at_utc": utcnow().isoformat(),
                }
            else:
                acks[site.site_id] = {
                    "status": "unconfirmed_unreachable" if settings.is_gateway_topology else "local_delivered",
                    "at_utc": utcnow().isoformat(),
                }
        return acks

    async def reset_lab_to_baseline(self, session: AsyncSession) -> tuple[bool, list[Node], str]:
        """Restore lab nodes/jobs/outbox to baseline.

        CRITICAL SAFETY INVARIANT: A routine lab reset MUST NEVER clear a latched Emergency Stop!
        """
        policy = await policy_engine.get_state(session)
        if policy.kill_switch_active:
            all_nodes = list((await session.execute(select(Node).order_by(Node.node_id.asc()))).scalars().all())
            return (
                False,
                all_nodes,
                "איפוס המעבדה אינו משחרר עצירת חירום ננעלת! נדרש שחרור מפורש עם אימות מנהל מחדש.",
            )

        await self.cancel_all_active_jobs(session, reason="LAB_RESET")
        await ws_hub.clear_pending_commands()
        await outbox_dispatcher.drop_pending_for_reset(session)

        # Clear any active lab partitions and stale health checks; mark prior open incidents superseded on reset
        now = utcnow()
        for site in (await session.execute(select(Site))).scalars().all():
            if site.lab_partitioned:
                site.lab_partitioned = False
                site.lab_partition_until = None
                site.lab_partition_reason = None
                if ws_hub.is_gateway_connected(site.site_id):
                    await ws_hub.send_gateway_frame(
                        site.site_id,
                        {
                            "protocol_version": "2.0",
                            "type": "LAB_PARTITION",
                            "site_id": site.site_id,
                            "priority": "high",
                            "timestamp_utc": now.isoformat(),
                            "payload": {"command": "LAB_PARTITION", "active": False},
                        },
                    )
        for inc in (
            (
                await session.execute(
                    select(MaintenanceIncident).where(
                        MaintenanceIncident.status.in_(["open", "acknowledged", "retesting"])
                    )
                )
            )
            .scalars()
            .all()
        ):
            inc.status = "resolved"
            inc.resolved_at = now
            inc.resolution_note_he = "אופס לבסיס המעבדה — התקלות יאומתו מחדש מדוחות הסוכנים."
        for chk in (await session.execute(select(NodeHealthCheck))).scalars().all():
            await session.delete(chk)

        policy.max_cluster_power_watts = None
        policy.lab_epoch += 1
        self.lab_epoch = policy.lab_epoch
        policy.updated_at = now
        await session.commit()

        nodes = await self.seed_lab_nodes(session, force_reset=True)
        energy_engine.reset_counters()

        if settings.is_gateway_topology:
            await ws_hub.broadcast_all_gateways(
                {
                    "protocol_version": "2.0",
                    "type": "RESET_STATE",
                    "timestamp_utc": utcnow().isoformat(),
                    "payload": {"command": "RESET_STATE", "lab_epoch": self.lab_epoch},
                }
            )
        for node in nodes:
            if not settings.is_gateway_topology:
                await ws_hub.send_agent_command(
                    node.node_id,
                    {"command": "RESET_STATE", "status": node.initial_state, "lab_epoch": self.lab_epoch},
                )
            await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))

        await ws_hub.broadcast_dashboard("policy_updated", serialize_policy_state(policy))
        msg = (
            "מעבדת שני האתרים אופסה לבסיס הדטרמיניסטי (SITE-A / SITE-B)."
            if settings.is_gateway_topology
            else "המעבדה אופסה לבסיס המוגדר."
        )
        return True, nodes, msg

    async def _emit_orchestrator_event(self, event_type: str, payload: dict[str, Any]) -> None:
        if self._event_callback is not None:
            asyncio.create_task(self._safe_callback(event_type, payload))

    async def _safe_callback(self, event_type: str, payload: dict[str, Any]) -> None:
        try:
            if self._event_callback is None:
                return
            await self._event_callback(event_type, payload)
        except Exception as exc:
            logger.exception("Orchestrator event callback failed (%s): %s", event_type, exc)


compute_engine = ComputeEngine()
