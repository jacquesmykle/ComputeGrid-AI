"""Policy-gated tools exposed to the AI Orchestrator (ZERO remote power tools, ZERO hardcoded node IDs)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import settings
from backend.app.engines.benchmark_engine import compute_latency_distribution
from backend.app.engines.compute_engine import compute_engine, serialize_job, serialize_node, serialize_site
from backend.app.engines.energy_engine import energy_engine
from backend.app.engines.policy_engine import policy_engine
from backend.app.engines.scheduler import effective_allocatable_cores, select_and_rank_targets
from backend.app.models import (
    AgentLog,
    ChunkAttempt,
    DocumentResult,
    Job,
    Node,
    PolicyAudit,
    ScenarioSnapshot,
    Site,
    utcnow,
)
from backend.app.schemas import FinalEfficiencyReport, FinancialSimulationRequestV2
from backend.app.ws_hub import ws_hub

# Strictly constrained toolset: NO set_node_power_state / remote sleep / wake / shutdown!
OLLAMA_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_cluster_state",
            "description": "Retrieve live site gateway status, eligible compute_only offers, efficiency (docs/Wh), power caps, and active jobs.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "estimate_plan",
            "description": "Estimate completion time (sec), cluster power draw (W), energy (Wh), and policy/power-cap compliance using the shared deterministic scheduler.",
            "parameters": {
                "type": "object",
                "properties": {
                    "doc_count": {"type": "integer", "description": "Number of documents to embed."},
                    "node_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional candidate eligible node IDs from get_cluster_state.",
                    },
                    "allowed_sites": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional site locality allowlist (e.g., ['SITE-A']).",
                    },
                    "deadline_sec": {"type": "integer", "description": "Target deadline in seconds."},
                    "power_cap_watts": {"type": "number", "description": "Optional power cap constraint."},
                },
                "required": ["doc_count", "deadline_sec"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "start_compute_job",
            "description": "Start a policy-gated distributed ONNX embedding job through the shared deterministic scheduler.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Concise Hebrew title for the compute job."},
                    "doc_count": {"type": "integer", "description": "Total synthetic documents to process."},
                    "node_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional eligible compute_only node IDs; omit to let the scheduler select automatically.",
                    },
                    "allowed_sites": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional allowed site IDs.",
                    },
                    "deadline_sec": {"type": "integer", "description": "Target deadline in seconds."},
                    "priority": {
                        "type": "string",
                        "enum": ["low", "normal", "high", "critical"],
                        "description": "Job scheduling priority.",
                    },
                },
                "required": ["title", "doc_count", "deadline_sec"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "reallocate_job",
            "description": "Reallocate a running job to an updated list of eligible compute_only nodes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string", "description": "Running job ID."},
                    "node_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Updated list of eligible compute_only node IDs.",
                    },
                    "reason": {"type": "string", "description": "Concise Hebrew justification."},
                },
                "required": ["job_id", "node_ids", "reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_efficiency_report",
            "description": "Compile the Hebrew executive efficiency report for a completed job.",
            "parameters": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string", "description": "Completed job ID."},
                },
                "required": ["job_id"],
            },
        },
    },
]


def topology_disclosure_text(topology: str) -> str:
    if topology == "esxi_two_site":
        return (
            "טופולוגיית שני אתרים מופרדים (ESXi Three-VM: Master + Site A + Site B): כל אתר מתחבר דרך שער WSS מאומת; "
            "כל עמדת קצה מנהלת מקומית נוכחות, הצעות עיבוד וכיבוי בהדמיה [סימולציה]. 0 כרטיסי GPU מאומתים."
        )
    if topology == "two_site_demo":
        return (
            "הדגמת שני אתרים מקומית (Master + שערי Site A ו־Site B ברשתות מבודדות): מדגימה פרוטוקול שערים אמיתי, "
            "תזמון מבוסס הצעות, עיבוד ONNX אמיתי (CPU בלבד, 0 GPU מאומתים) וכיבוי בהדמיה [סימולציה] על מארח משותף."
        )
    if topology == "esxi_multi_vm":
        return "סביבת מכונות וירטואליות נפרדות (VMware ESXi Multi-VM): כל עמדה פועלת כ-VM עצמאי ברשת המעבדה."
    if topology == "esxi_docker_single_host":
        return (
            "לתשומת לב: הרצת מכולות Docker על מארח פיזי יחיד מדגימה תזמון מבוזר אמיתי, הפסקה מתחת לשנייה "
            "ותזמור אוטונומי — ואינה מכפילה את ליבות ה-CPU הפיזיות של המארח (0 GPU מאומתים)."
        )
    return (
        "לתשומת לב: הרצת תהליכי סוכנים מקומיים על מחשב יחיד מדגימה תזמון מבוזר אמיתי, עיבוד ONNX אמיתי "
        "והפסקה מתחת לשנייה — ואינה מכפילה את ליבות ה-CPU הפיזיות של המחשב (0 GPU מאומתים)."
    )


async def tool_get_cluster_state(session: AsyncSession) -> dict[str, Any]:
    nodes = list((await session.execute(select(Node).order_by(Node.node_id.asc()))).scalars().all())
    sites = list((await session.execute(select(Site).order_by(Site.site_id.asc()))).scalars().all())
    active_jobs = list(
        (
            await session.execute(
                select(Job).where(Job.status.in_(["running", "queued"])).order_by(Job.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    policy = await policy_engine.get_state(session)
    power_summary = energy_engine.compute_cluster_power_summary(nodes)

    return {
        "power_summary": power_summary,
        "sites": [serialize_site(s) for s in sites],
        "policy": {
            "kill_switch_active": policy.kill_switch_active,
            "max_cpu_percent": policy.max_cpu_percent,
            "max_cluster_power_watts": policy.max_cluster_power_watts,
            "tariff_ils_per_kwh": policy.tariff_ils_per_kwh,
        },
        "nodes": [serialize_node(n) for n in nodes],
        "active_jobs": [serialize_job(j) for j in active_jobs],
    }


async def tool_estimate_plan(
    session: AsyncSession,
    *,
    doc_count: int,
    node_ids: list[str] | None = None,
    allowed_sites: list[str] | None = None,
    deadline_sec: int = 90,
    power_cap_watts: float | None = None,
) -> dict[str, Any]:
    all_nodes = list((await session.execute(select(Node))).scalars().all())
    sites_by_id = {s.site_id: s for s in (await session.execute(select(Site))).scalars().all()}
    policy = await policy_engine.get_state(session)

    plan = select_and_rank_targets(
        all_nodes=all_nodes,
        sites_by_id=sites_by_id,
        policy=policy,
        task_type="rag_embeddings",
        allowed_sites=allowed_sites,
        candidate_node_ids=node_ids if node_ids else None,
        job_power_cap_watts=power_cap_watts,
    )
    selected = plan.selected_nodes
    if not selected:
        return {
            "feasible": False,
            "cap_shortfall": plan.cap_shortfall,
            "waiting_reason_code": plan.waiting_reason_code,
            "reason_he": plan.waiting_reason_he or "לא נמצאו עמדות כשירות להערכת התכנית.",
            "estimated_time_sec": 9999.0,
            "projected_cluster_watts": plan.unavoidable_baseline_watts,
            "within_power_cap": not plan.cap_shortfall,
            "meets_deadline": False,
            "node_ids": [],
            "selected_sites": [],
        }

    parallel_scale = 0.80 if len(selected) > 2 else 1.0
    combined_dps = sum((n.measured_docs_per_sec or n.estimated_docs_per_sec) for n in selected) * parallel_scale
    est_time_sec = round(doc_count / max(combined_dps, 0.5), 1)

    selected_set = {n.node_id for n in selected}
    projected_watts = 0.0
    compute_inc_watts = 0.0
    for n in all_nodes:
        if n.status in {"offline", "error"} or n.connection_state == "offline":
            continue
        if n.node_id in selected_set:
            w = n.idle_watts + (n.load_watts - n.idle_watts) * 0.78
            projected_watts += w
            compute_inc_watts += max(0.0, w - n.idle_watts)
        else:
            projected_watts += n.estimated_watts

    est_energy_wh = round(compute_inc_watts * (est_time_sec / 3600.0), 4)
    est_cost_ils = round((est_energy_wh / 1000.0) * policy.tariff_ils_per_kwh, 5)
    avg_eff = round(sum(n.efficiency_docs_per_wh for n in selected) / len(selected), 1)
    meets_deadline = est_time_sec <= deadline_sec
    within_cap = plan.effective_power_cap_watts is None or projected_watts <= plan.effective_power_cap_watts + 1e-6

    return {
        "node_ids": [n.node_id for n in selected],
        "selected_sites": plan.selected_sites,
        "doc_count": doc_count,
        "deadline_sec": deadline_sec,
        "estimated_time_sec": est_time_sec,
        "combined_docs_per_sec": round(combined_dps, 2),
        "projected_cluster_watts": round(projected_watts, 1),
        "projected_incremental_compute_watts": round(compute_inc_watts, 1),
        "estimated_energy_wh": est_energy_wh,
        "estimated_cost_ils": est_cost_ils,
        "avg_efficiency_docs_per_wh": avg_eff,
        "meets_deadline": meets_deadline,
        "within_power_cap": within_cap,
        "feasible": meets_deadline and within_cap,
    }


async def tool_start_compute_job(
    session: AsyncSession,
    *,
    title: str,
    doc_count: int,
    node_ids: list[str] | None = None,
    allowed_sites: list[str] | None = None,
    deadline_sec: int = 90,
    priority: str = "normal",
    goal_text_he: str = "",
    power_cap_watts: float | None = None,
    planner_mode: str = "deterministic_fallback",
    allow_queue_when_waiting: bool = True,
) -> dict[str, Any]:
    job, verdict = await compute_engine.create_job(
        session,
        title=title,
        goal_text_he=goal_text_he or title,
        task_type="rag_embeddings",
        doc_count=doc_count,
        node_ids=node_ids if node_ids else None,
        allowed_sites=allowed_sites,
        deadline_sec=deadline_sec,
        priority=priority,
        power_cap_watts=power_cap_watts,
        planner_mode=planner_mode,
        actor="ai_orchestrator",
        allow_queue_when_waiting=allow_queue_when_waiting,
    )
    if job is None:
        return {"ok": False, **verdict}
    return {"ok": True, "job": serialize_job(job), **verdict}


async def tool_reallocate_job(
    session: AsyncSession,
    *,
    job_id: str,
    node_ids: list[str],
    reason: str,
) -> dict[str, Any]:
    return await compute_engine.reallocate_job(
        session,
        job_id=job_id,
        node_ids=node_ids,
        reason=reason,
        actor="ai_orchestrator",
    )


async def tool_generate_efficiency_report(
    session: AsyncSession,
    *,
    job_id: str | None = None,
    site_scope: str = "ALL",
    broadcast: bool = False,
) -> FinalEfficiencyReport:
    """Compile an honest, strictly scoped report.

    CRITICAL INVARIANT: Reading an existing report (`broadcast=False`) MUST NEVER broadcast
    a new `final_report` completion event to connected browsers!
    """
    if job_id:
        job = await session.get(Job, job_id)
    else:
        # Prefer latest rag_embeddings job for legacy document report compatibility, falling back to latest job
        res = await session.execute(
            select(Job).where(Job.task_type == "rag_embeddings").order_by(Job.created_at.desc()).limit(1)
        )
        job = res.scalar_one_or_none()
        if job is None:
            res = await session.execute(select(Job).order_by(Job.created_at.desc()).limit(1))
            job = res.scalar_one_or_none()

    nodes_query = select(Node).order_by(Node.node_id.asc())
    if site_scope != "ALL":
        nodes_query = nodes_query.where(Node.site_id == site_scope)
    nodes = list((await session.execute(nodes_query)).scalars().all())
    policy = await policy_engine.get_state(session)
    fleet_totals = await energy_engine.get_persisted_totals(session, site_id=site_scope)

    protected_nodes = [n.node_id for n in nodes if n.policy_group == "protected" or n.is_critical]
    sim_off_nodes = [
        n.node_id for n in nodes if n.power_state in {"simulated_off", "confirmed_off"} or n.status == "sleep"
    ]

    weak_cnt = sum(1 for n in nodes if n.policy_group == "energy_only")
    prot_cnt = len(protected_nodes)
    strong_cnt = sum(1 for n in nodes if n.policy_group == "compute_only")
    unclass_cnt = max(0, len(nodes) - weak_cnt - prot_cnt - strong_cnt)

    # Lab-scoped honest v2 projection (never extrapolating 10 containers' throughput to 20,000 PCs!)
    default_sim_req = FinancialSimulationRequestV2(
        scenario_preset="lab_scoped_snapshot",
        is_hypothetical=False,
        total_workstations=len(nodes),
        eligible_weak_count=weak_cnt,
        protected_count=prot_cnt,
        eligible_strong_count=strong_cnt,
        unclassified_count=unclass_cnt,
        added_infrastructure_kwh=0.0,
        tariff_ils_per_kwh=policy.tariff_ils_per_kwh,
    )
    org_proj = energy_engine.simulate_v2(default_sim_req)

    # Audit outcome summary
    audit_rows = list((await session.execute(select(PolicyAudit.verdict))).scalars().all())
    policy_outcomes = {
        "approved": sum(1 for v in audit_rows if v == "approved"),
        "blocked": sum(1 for v in audit_rows if v == "blocked"),
    }

    if job is None:
        return FinalEfficiencyReport(
            job_id="N/A",
            title="דוח מצב מערכת נוכחי",
            goal_text_he="טרם הורצה משימת עיבוד במחזור הנוכחי.",
            generated_at=utcnow(),
            status="idle",
            site_scope=site_scope,
            planner_mode="deterministic_fallback",
            planner_label_he="מצב תכנון מקומי גיבוי",
            deployment_topology=settings.deployment_topology,
            topology_disclosure_he=topology_disclosure_text(settings.deployment_topology),
            sleep_simulation_disclosure_he='כל פעולות הכיבוי במעבדה מבוצעות ע"י SimulatedPowerProvider ומסומנות [סימולציה].',
            total_docs=0,
            completed_docs=0,
            unique_committed_docs=0,
            duration_sec=0.0,
            throughput_docs_per_sec=0.0,
            nodes_used=[],
            sites_used=[],
            nodes_slept_after_job=sim_off_nodes,
            nodes_simulated_off=sim_off_nodes,
            critical_nodes_protected=protected_nodes,
            protected_nodes_count=len(protected_nodes),
            disruptions_handled=0,
            preemptions_count=0,
            last_preemption_ms=None,
            human_interventions=0,
            energy_consumed_wh=0.0,
            baseline_energy_wh=0.0,
            energy_saved_wh=0.0,
            energy_savings_pct=0.0,
            cost_ils=0.0,
            savings_ils=0.0,
            fleet_shutdown_saved_kwh=fleet_totals["shutdown_saved_kwh"],
            fleet_net_electricity_ils=fleet_totals["net_electricity_ils"],
            accounting_coverage_pct=fleet_totals["avg_coverage_pct"],
            tariff_ils_per_kwh=policy.tariff_ils_per_kwh,
            scenario_snapshot_id=f"SNAP-IDLE-{site_scope}",
            enterprise_projection=org_proj,
            policy_outcomes=policy_outcomes,
            executive_summary_he="המערכת פעילה ומוכנה להרצת משימת עיבוד מבוזרת מבוססת הצעות.",
            key_events=[],
        )

    started = job.started_at or job.created_at
    ended = job.completed_at or utcnow()
    if started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    if ended.tzinfo is None:
        ended = ended.replace(tzinfo=UTC)
    duration_sec = round(max(0.1, (ended - started).total_seconds()), 2)

    # Tie participating nodes, sites, and latencies STRICTLY to THIS job's ChunkAttempt & DocumentResult history!
    attempts_query = select(ChunkAttempt).where(ChunkAttempt.job_id == job.id)
    if site_scope != "ALL":
        attempts_query = attempts_query.where(ChunkAttempt.site_id == site_scope)
    job_attempts = list((await session.execute(attempts_query)).scalars().all())

    doc_res_query = select(func.count(DocumentResult.id)).where(DocumentResult.job_id == job.id)
    if site_scope != "ALL":
        doc_res_query = doc_res_query.where(DocumentResult.site_id == site_scope)
    unique_committed_docs = int((await session.execute(doc_res_query)).scalar_one())

    nodes_used = sorted({a.node_id for a in job_attempts})
    if not nodes_used:
        try:
            nodes_used = sorted(set(json.loads(job.assigned_node_ids_json or "[]")))
        except Exception:
            nodes_used = []
    sites_used = sorted({a.site_id for a in job_attempts}) or sorted(set(json.loads(job.selected_sites_json or "[]")))

    worker_lat = compute_latency_distribution(
        [a.stop_latency_ms for a in job_attempts if a.stop_latency_ms is not None],
        source="measured_worker_local",
    )
    e2e_lat = compute_latency_distribution(
        [a.end_to_end_stop_ms for a in job_attempts if a.end_to_end_stop_ms is not None],
        source="measured_end_to_end",
    )

    # Immutable scenario snapshot linked to this job
    snap_id = None
    if job.scenario_snapshot_json:
        try:
            snap_data = json.loads(job.scenario_snapshot_json)
            snap_id = snap_data.get("id")
        except Exception:
            snap_id = None
    if snap_id is None and broadcast:
        snap_id = f"SNAP-{uuid.uuid4().hex[:10].upper()}"
        snap_row = ScenarioSnapshot(
            id=snap_id,
            schema_version="v2",
            job_id=job.id,
            site_scope=site_scope,
            inputs_json=json.dumps(default_sim_req.model_dump(), ensure_ascii=False),
            outputs_json=json.dumps(org_proj.model_dump(), ensure_ascii=False),
        )
        session.add(snap_row)
        job.scenario_snapshot_json = json.dumps({"id": snap_id, "site_scope": site_scope})
        await session.commit()

    savings_pct = (
        round((job.energy_saved_wh / job.baseline_energy_wh) * 100.0, 1) if job.baseline_energy_wh > 0 else 0.0
    )

    logs_res = await session.execute(
        select(AgentLog).where(AgentLog.job_id == job.id).order_by(AgentLog.timestamp.asc()).limit(25)
    )
    key_events = [
        {
            "timestamp": log.timestamp.isoformat(),
            "event_type": log.event_type,
            "site_id": log.site_id,
            "node_id": log.node_id,
            "reason_code": log.reason_code,
            "decision_he": log.decision_he,
            "policy_verdict": log.policy_verdict,
            "plan_changed": log.plan_changed,
        }
        for log in logs_res.scalars().all()
    ]

    planner_label = (
        f"Ollama מקומי ({settings.ollama_model})" if job.planner_mode == "ollama" else "מצב תכנון מקומי גיבוי"
    )
    exec_summary = (
        f"עיבוד ONNX אמיתי ({job.completed_docs}/{job.total_docs} מסמכים; {unique_committed_docs} שמורים ייחודית, "
        f"{job.repeated_docs_count} כפולים/חוזרים) על {len(nodes_used)} עמדות ב-{len(sites_used)} אתרים "
        f"תוך {duration_sec:.1f} שניות ({job.throughput_docs_per_sec:.1f} docs/s). "
        f"צריכת המשימה הממודלת: {job.energy_consumed_wh:.3f} Wh (עלות ₪{job.cost_ils:.5f}); "
        f"הגנה מלאה על {len(protected_nodes)} עמדות מוגנות ({', '.join(protected_nodes)})."
    )

    report = FinalEfficiencyReport(
        job_id=job.id,
        title=job.title,
        goal_text_he=job.goal_text_he,
        generated_at=utcnow(),
        status=job.status,
        site_scope=site_scope,
        accounting_version=job.accounting_version,
        evidence_quality="observed_execution_modeled_power",
        planner_mode=job.planner_mode,
        planner_label_he=planner_label,
        deployment_topology=settings.deployment_topology,
        topology_disclosure_he=topology_disclosure_text(settings.deployment_topology),
        sleep_simulation_disclosure_he=(
            "כיבוי מקומי לעמדות חלשות פועל דרך SimulatedPowerProvider [סימולציה] בלבד; "
            "עמדות עיבוד אינן מכובות או מוערות מרחוק."
        ),
        total_docs=job.total_docs,
        completed_docs=job.completed_docs,
        unique_committed_docs=unique_committed_docs,
        repeated_docs=job.repeated_docs_count,
        retry_count=job.retry_count,
        transfer_count=job.transfer_count,
        duration_sec=duration_sec,
        throughput_docs_per_sec=round(job.throughput_docs_per_sec, 2),
        nodes_used=nodes_used,
        sites_used=sites_used,
        nodes_slept_after_job=sim_off_nodes,
        nodes_simulated_off=sim_off_nodes,
        critical_nodes_protected=protected_nodes,
        protected_nodes_count=len(protected_nodes),
        disruptions_handled=job.disruptions_handled,
        preemptions_count=job.preemptions_count,
        last_preemption_ms=round(job.last_preemption_ms, 1) if job.last_preemption_ms is not None else None,
        worker_stop_latency=worker_lat,
        end_to_end_stop_latency=e2e_lat,
        human_interventions=job.human_interventions,
        energy_consumed_wh=round(job.energy_consumed_wh, 4),
        baseline_energy_wh=round(job.baseline_energy_wh, 4),
        energy_saved_wh=round(job.energy_saved_wh, 4),
        energy_savings_pct=savings_pct,
        cost_ils=round(job.cost_ils, 5),
        savings_ils=round(job.savings_ils, 5),
        fleet_shutdown_saved_kwh=fleet_totals["shutdown_saved_kwh"],
        fleet_net_electricity_ils=fleet_totals["net_electricity_ils"],
        accounting_coverage_pct=fleet_totals["avg_coverage_pct"],
        tariff_ils_per_kwh=policy.tariff_ils_per_kwh,
        scenario_snapshot_id=snap_id,
        enterprise_projection=org_proj,
        policy_outcomes=policy_outcomes,
        executive_summary_he=exec_summary,
        key_events=key_events,
    )

    if broadcast:
        await ws_hub.broadcast_dashboard("final_report", report.model_dump(mode="json"))
    return report


async def tool_get_cluster_state_compact(session: AsyncSession) -> dict[str, Any]:
    """Compact ~220-token cluster view optimized for fast CPU-only local Ollama tool calling."""
    nodes = list((await session.execute(select(Node).order_by(Node.efficiency_docs_per_wh.desc()))).scalars().all())
    sites = list((await session.execute(select(Site).order_by(Site.site_id.asc()))).scalars().all())
    active_jobs = list(
        (await session.execute(select(Job).where(Job.status.in_(["running", "queued"])))).scalars().all()
    )
    policy = await policy_engine.get_state(session)
    power_summary = energy_engine.compute_cluster_power_summary(nodes)
    return {
        "watts": round(power_summary["actual_watts"]),
        "cap_w": policy.max_cluster_power_watts,
        "sites": [
            {
                "id": s.site_id,
                "up": s.gateway_connected and not s.lab_partitioned,
                "cap_w": s.max_power_watts,
            }
            for s in sites
        ],
        "eligible_compute_nodes": [
            {
                "id": n.node_id,
                "site": n.site_id,
                "tier": n.performance_tier,
                "offer": n.offer_active,
                "docs_wh": round(n.efficiency_docs_per_wh),
                "alloc_c": effective_allocatable_cores(n),
            }
            for n in nodes
            if n.policy_group == "compute_only"
            and not n.is_critical
            and not n.protection_reason
            and n.health_status != "unhealthy"
            and n.active_faults_count == 0
        ],
        "running_jobs": [
            {
                "id": j.id,
                "done": j.completed_docs,
                "total": j.total_docs,
                "sites": json.loads(j.selected_sites_json or "[]"),
            }
            for j in active_jobs
        ],
    }


async def dispatch_tool_call(
    session: AsyncSession,
    tool_name: str,
    arguments: dict[str, Any],
    *,
    goal_text_he: str = "",
    planner_mode: str = "ollama",
    allowed_sites: list[str] | None = None,
) -> dict[str, Any]:
    """Execute ONLY permitted non-power planning tools through the deterministic scheduler."""
    if tool_name == "set_node_power_state":
        return {
            "ok": False,
            "verdict": "blocked",
            "rule_name": "REMOTE_POWER_TOOL_REMOVED",
            "reason_he": "לסוכן התכנון אין הרשאה לכבות, להרדים או להעיר עמדות — העמדות מנהלות חשמל מקומית בלבד.",
        }
    if tool_name == "get_cluster_state":
        return await tool_get_cluster_state_compact(session)
    if tool_name == "estimate_plan":
        return await tool_estimate_plan(
            session,
            doc_count=int(arguments.get("doc_count", 500)),
            node_ids=list(arguments.get("node_ids", [])) or None,
            allowed_sites=allowed_sites or arguments.get("allowed_sites"),
            deadline_sec=int(arguments.get("deadline_sec", 90)),
            power_cap_watts=arguments.get("power_cap_watts"),
        )
    if tool_name == "start_compute_job":
        return await tool_start_compute_job(
            session,
            title=str(arguments.get("title", "עיבוד מסמכים מבוזר")),
            doc_count=int(arguments.get("doc_count", 500)),
            node_ids=list(arguments.get("node_ids", [])) or None,
            allowed_sites=allowed_sites or arguments.get("allowed_sites"),
            deadline_sec=int(arguments.get("deadline_sec", 90)),
            priority=str(arguments.get("priority", "normal")),
            goal_text_he=goal_text_he,
            planner_mode=planner_mode,
        )
    if tool_name == "reallocate_job":
        return await tool_reallocate_job(
            session,
            job_id=str(arguments["job_id"]),
            node_ids=list(arguments.get("node_ids", [])),
            reason=str(arguments.get("reason", "תכנון מחדש אוטונומי")),
        )
    if tool_name == "generate_efficiency_report":
        report = await tool_generate_efficiency_report(session, job_id=arguments.get("job_id"), broadcast=False)
        return report.model_dump(mode="json")
    return {"ok": False, "error": f"Unknown or disallowed tool: {tool_name}"}
