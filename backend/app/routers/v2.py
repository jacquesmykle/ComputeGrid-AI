"""V2 Control Plane API — 20-PC Fleet Health, Maintenance Incidents, Multi-Workload Demands, Placement Compare & 20k Sim."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.auth import AuthPrincipal, require_lab_operator, require_operator, require_viewer
from backend.app.config import settings
from backend.app.database import get_db
from backend.app.engines.compute_engine import compute_engine, serialize_job, serialize_node, serialize_site
from backend.app.engines.energy_engine import energy_engine
from backend.app.engines.health_engine import health_engine, serialize_incident
from backend.app.engines.policy_engine import policy_engine, serialize_policy_state
from backend.app.engines.scheduler import effective_allocatable_cores
from backend.app.models import (
    Chunk,
    ComputeOffer,
    Job,
    LabCommandRequest,
    MaintenanceIncident,
    Node,
    PolicyAudit,
    ServerAgentHeartbeat,
    Site,
    WorkloadDemand,
    WorkloadOutput,
    utcnow,
)
from backend.app.routers.lab import dispatch_confirmed_lab_command
from backend.app.schemas import (
    Enterprise20kSimulationRequest,
    IncidentAcknowledgeRequest,
    LabFaultRequest,
    PlacementComparisonRequest,
    ProtectedSessionRequest,
)
from backend.app.ws_hub import ws_hub
from endpoint_agent.executors import EXECUTOR_CATALOG

router = APIRouter(prefix="/api/v2", tags=["v2-control-plane"])


def _serialize_demand(dem: WorkloadDemand, job: Job | None = None) -> dict[str, Any]:
    try:
        psites = json.loads(dem.permitted_sites_json or "[]")
    except Exception:
        psites = []
    return {
        "demand_id": dem.demand_id,
        "idempotency_key": dem.idempotency_key,
        "source_agent_id": dem.source_agent_id,
        "source_app_id": dem.source_app_id,
        "external_job_id": dem.external_job_id,
        "job_id": dem.job_id,
        "task_type": dem.task_type,
        "executor_version": dem.executor_version,
        "input_version": dem.input_version,
        "input_digest": dem.input_digest,
        "item_count": dem.item_count,
        "unit_label": dem.unit_label,
        "data_label": dem.data_label,
        "permitted_sites": psites,
        "required_cpu_cores": dem.required_cpu_cores,
        "required_ram_gb": dem.required_ram_gb,
        "required_gpu_count": dem.required_gpu_count,
        "required_scratch_gb": dem.required_scratch_gb,
        "required_bandwidth_mbps": dem.required_bandwidth_mbps,
        "retention_policy": dem.retention_policy,
        "status": dem.status,
        "rejection_reason_code": dem.rejection_reason_code,
        "rejection_reason_he": dem.rejection_reason_he,
        "result_digest": dem.result_digest,
        "delivered_at": dem.delivered_at.isoformat() if dem.delivered_at else None,
        "acknowledged_at": dem.acknowledged_at.isoformat() if dem.acknowledged_at else None,
        "created_at": dem.created_at.isoformat() if dem.created_at else None,
        "updated_at": dem.updated_at.isoformat() if dem.updated_at else None,
        "job": serialize_job(job) if job is not None else None,
    }


@router.get("/fleet")
async def get_fleet_v2(
    site_id: str = Query(default="ALL"),
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Authoritative 20-PC fleet summary: disjoint cohorts, operational states, potential & live nodes."""
    summary = await health_engine.get_fleet_summary(db, site_id=site_id)
    sites_rows = list((await db.execute(select(Site).order_by(Site.site_id.asc()))).scalars().all())
    nodes_q = select(Node).order_by(Node.node_id.asc())
    if site_id != "ALL":
        nodes_q = nodes_q.where(Node.site_id == site_id)
    nodes = list((await db.execute(nodes_q)).scalars().all())
    policy = await policy_engine.get_state(db)
    accounting = await energy_engine.get_persisted_totals(db, site_id=site_id)
    return {
        "deployment_topology": settings.deployment_topology,
        "lab_epoch": compute_engine.lab_epoch,
        "registered_executors": {
            k: {
                "executor_version": v.executor_version,
                "source_server_family": v.source_server_family,
                "unit_label": v.unit_label,
                "uses_onnx": v.uses_onnx,
                "min_cpu_cores": v.min_cpu_cores,
                "min_ram_gb": v.min_ram_gb,
                "description_he": v.description_he,
            }
            for k, v in sorted(EXECUTOR_CATALOG.items())
        },
        "policy": serialize_policy_state(policy),
        "sites": [serialize_site(s) for s in sites_rows],
        "summary": summary,
        "energy_accounting": accounting,
        "nodes": [serialize_node(n) for n in nodes],
    }


@router.get("/nodes/{node_id}/health")
async def get_node_health_v2(
    node_id: str,
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    detail = await health_engine.get_node_health_detail(db, node_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"העמדה {node_id} לא נמצאה")
    return detail


@router.get("/maintenance/incidents")
async def list_maintenance_incidents(
    status: str | None = Query(default=None),
    site_id: str | None = Query(default=None),
    node_id: str | None = Query(default=None),
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    q = select(MaintenanceIncident).order_by(
        MaintenanceIncident.priority_score.desc(), MaintenanceIncident.last_observed_at.desc()
    )
    if status:
        q = q.where(MaintenanceIncident.status == status)
    if site_id and site_id != "ALL":
        q = q.where(MaintenanceIncident.site_id == site_id)
    if node_id:
        q = q.where(MaintenanceIncident.node_id == node_id)
    rows = list((await db.execute(q)).scalars().all())
    summary = await health_engine.get_fleet_summary(db, site_id=site_id or "ALL")
    return {
        "count": len(rows),
        "potential": summary["potential"],
        "incidents": [serialize_incident(r) for r in rows],
    }


@router.post("/maintenance/incidents/{incident_id}/acknowledge")
async def acknowledge_maintenance_incident(
    incident_id: str,
    req: IncidentAcknowledgeRequest,
    principal: AuthPrincipal = Depends(require_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Auditable technician acknowledgement — NEVER forces health to pass or releases compute offers."""
    updated = await health_engine.acknowledge_incident(
        db,
        incident_id=incident_id,
        actor=principal.username,
        actor_role=principal.role,
        note_he=req.note_he,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail=f"תקלה {incident_id} לא נמצאה")
    return {"ok": True, "incident": updated}


@router.post("/nodes/{node_id}/retest")
async def trigger_node_health_retest(
    node_id: str,
    principal: AuthPrincipal = Depends(require_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Request explicit non-invasive agent health retest and wait briefly for confirmed agent result."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(status_code=404, detail=f"העמדה {node_id} לא נמצאה")
    if node.policy_group == "protected" or node.is_critical:
        raise HTTPException(status_code=403, detail="עמדה מוגנת חסומה לבדיקת החזרה לעיבוד.")

    inc_ids = await health_engine.mark_node_retesting(
        db,
        node_id=node_id,
        actor=principal.username,
        actor_role=principal.role,
    )
    now = utcnow()
    req_id = f"RETEST-{uuid.uuid4().hex[:10].upper()}"
    cmd = {"command": "RUN_HEALTH_RETEST", "request_id": req_id, "node_id": node_id}
    row = LabCommandRequest(
        request_id=req_id,
        site_id=node.site_id,
        target_node_id=node_id,
        command_kind="RUN_HEALTH_RETEST",
        payload_json=json.dumps(cmd, ensure_ascii=False),
        status="requested",
        actor=principal.username,
        expires_at=now + timedelta(seconds=15),
    )
    db.add(row)
    await db.commit()

    sent = await ws_hub.send_agent_command(
        node_id,
        cmd,
        site_id=node.site_id,
        prefer_gateway=settings.is_gateway_topology,
    )
    final_status = "requested" if sent else "rejected"
    if sent:
        for _ in range(20):
            await asyncio.sleep(0.25)
            db.expire_all()
            cur = await db.get(LabCommandRequest, req_id)
            if cur and cur.status in {"applied", "rejected", "timed_out"}:
                final_status = cur.status
                break

    detail = await health_engine.get_node_health_detail(db, node_id)
    return {
        "ok": final_status in {"applied", "requested"},
        "request_id": req_id,
        "command_status": final_status,
        "agent_confirmed": final_status == "applied",
        "retesting_incident_ids": inc_ids,
        "node_health": detail,
    }


@router.post("/lab/nodes/{node_id}/fault")
async def lab_node_fault_control(
    node_id: str,
    req: LabFaultRequest,
    principal: AuthPrincipal = Depends(require_lab_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Lab-only fault injection or simulated repair (clear NEVER forces pass without retest!)."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(status_code=404, detail=f"העמדה {node_id} לא נמצאה")
    if node.policy_group == "protected" or node.is_critical:
        raise HTTPException(status_code=403, detail="לא ניתן להזריק או לשנות תקלות בעמדה מוגנת.")
    node_site_id = node.site_id

    if req.action == "inject":
        if not req.check_name:
            raise HTTPException(status_code=422, detail="check_name נדרש להזרקת תקלה.")
        fault_spec: dict[str, Any] = {
            "check_name": req.check_name,
            "reason_code": req.reason_code,
            "reason_he": req.reason_he,
            "severity": req.severity,
        }
        if req.safe_remediation_he:
            fault_spec["safe_remediation_he"] = req.safe_remediation_he
        if req.temperature_c is not None:
            fault_spec["temperature_c"] = req.temperature_c
        if req.scratch_free_gb is not None:
            fault_spec["scratch_free_gb"] = req.scratch_free_gb
        res = await dispatch_confirmed_lab_command(
            db,
            node=node,
            kind="inject_fault",
            cmd_payload={"fault": fault_spec},
            actor=principal.username,
        )
    else:
        res = await dispatch_confirmed_lab_command(
            db,
            node=node,
            kind="clear_fault",
            cmd_payload={"check_name": req.check_name, "auto_retest": req.auto_retest},
            actor=principal.username,
        )

    await policy_engine._record_audit(
        db,
        actor=principal.username,
        actor_role=principal.role,
        site_id=node_site_id,
        action=f"lab_fault_{req.action}",
        target_node_id=node_id,
        approved=True,
        rule_name=f"LAB_FAULT_{req.action.upper()}",
        reason_he=f"בוצעה פעולת מעבדה '{req.action}' לתקלה בעמדה {node_id} (סטטוס סוכן: {res['status']}).",
        context={"check_name": req.check_name, "request_id": res["request_id"], "status": res["status"]},
    )
    await db.commit()
    detail = await health_engine.get_node_health_detail(db, node_id)
    return {"ok": res["status"] in {"applied", "requested"}, **res, "node_health": detail}


@router.post("/lab/nodes/{node_id}/protected-session")
async def lab_toggle_protected_session(
    node_id: str,
    req: ProtectedSessionRequest,
    principal: AuthPrincipal = Depends(require_lab_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Attach or detach a temporary protected user session on a non-protected lab workstation."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(status_code=404, detail=f"העמדה {node_id} לא נמצאה")
    if node.initial_cohort == "protected" or node.is_critical:
        raise HTTPException(status_code=403, detail="עמדה זו מוגנת קבוע וחסומה להזרקות.")
    node_site_id = node.site_id

    res = await dispatch_confirmed_lab_command(
        db,
        node=node,
        kind="set_protected_session",
        cmd_payload={"active": req.active},
        actor=principal.username,
    )
    await policy_engine._record_audit(
        db,
        actor=principal.username,
        actor_role=principal.role,
        site_id=node_site_id,
        action="lab_protected_session",
        target_node_id=node_id,
        approved=True,
        rule_name="LAB_PROTECTED_SESSION_TOGGLED",
        reason_he=f"סשן משתמש מוגן בעמדה {node_id} עודכן ל-{req.active} (סטטוס סוכן: {res['status']}).",
        context={"active": req.active, "request_id": res["request_id"]},
    )
    await db.commit()
    await db.refresh(node)
    return {"ok": res["status"] in {"applied", "requested"}, **res, "node": serialize_node(node)}


@router.get("/lab/commands/{request_id}")
async def get_lab_command_status(
    request_id: str,
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    row = await db.get(LabCommandRequest, request_id)
    if row is None:
        raise HTTPException(status_code=404, detail="בקשת המעבדה לא נמצאה")
    try:
        resp_obj = json.loads(row.response_json) if row.response_json else None
    except Exception:
        resp_obj = None
    return {
        "request_id": row.request_id,
        "site_id": row.site_id,
        "target_node_id": row.target_node_id,
        "command_kind": row.command_kind,
        "status": row.status,
        "actor": row.actor,
        "reason_he": row.reason_he,
        "response": resp_obj,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
    }


@router.get("/offers")
async def list_offers_v2(
    site_id: str = Query(default="ALL"),
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    q = (
        select(ComputeOffer)
        .where(ComputeOffer.status.in_(["active", "reserved"]))
        .order_by(ComputeOffer.created_at.desc())
    )
    if site_id != "ALL":
        q = q.where(ComputeOffer.site_id == site_id)
    offers = list((await db.execute(q)).scalars().all())
    nodes_map = {n.node_id: n for n in (await db.execute(select(Node))).scalars().all()}
    items: list[dict[str, Any]] = []
    for o in offers:
        n = nodes_map.get(o.node_id)
        items.append(
            {
                "offer_id": o.offer_id,
                "site_id": o.site_id,
                "node_id": o.node_id,
                "policy_version": o.policy_version,
                "cpu_cores": o.cpu_cores,
                "ram_gb": o.ram_gb,
                "allocatable_cpu_cores": effective_allocatable_cores(n) if n else 0.0,
                "verified_gpu_count": o.verified_gpu_count,
                "status": o.status,
                "reserved_by_attempt_id": o.reserved_by_attempt_id,
                "expires_at": o.expires_at.isoformat() if o.expires_at else None,
                "performance_tier": n.performance_tier if n else "unknown",
                "operational_state": n.operational_state if n else "unknown",
                "health_status": n.health_status if n else "unknown",
            }
        )
    return {"site_scope": site_id, "count": len(items), "offers": items}


@router.get("/demands")
async def list_demands_v2(
    status: str | None = Query(default=None),
    task_type: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    q = select(WorkloadDemand).order_by(WorkloadDemand.created_at.desc()).limit(limit)
    if status:
        q = q.where(WorkloadDemand.status == status)
    if task_type:
        q = q.where(WorkloadDemand.task_type == task_type)
    rows = list((await db.execute(q)).scalars().all())
    job_ids = [r.job_id for r in rows if r.job_id]
    jobs_map: dict[str, Job] = {}
    if job_ids:
        jobs_map = {j.id: j for j in (await db.execute(select(Job).where(Job.id.in_(job_ids)))).scalars().all()}
    return {
        "count": len(rows),
        "demands": [_serialize_demand(r, jobs_map.get(r.job_id or "")) for r in rows],
    }


@router.get("/demands/{demand_id}")
async def get_demand_detail_v2(
    demand_id: str,
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    dem = await db.get(WorkloadDemand, demand_id)
    if dem is None:
        raise HTTPException(status_code=404, detail=f"דרישה {demand_id} לא נמצאה")
    job = await db.get(Job, dem.job_id) if dem.job_id else None
    chunks: list[dict[str, Any]] = []
    if job is not None:
        ch_rows = list(
            (await db.execute(select(Chunk).where(Chunk.job_id == job.id).order_by(Chunk.chunk_index.asc())))
            .scalars()
            .all()
        )
        chunks = [
            {
                "id": c.id,
                "chunk_index": c.chunk_index,
                "doc_count": c.doc_count,
                "completed_docs_in_chunk": c.completed_docs_in_chunk,
                "status": c.status,
                "assigned_site_id": c.assigned_site_id,
                "assigned_node_id": c.assigned_node_id,
                "attempts": c.attempts,
                "input_released_at": c.input_released_at.isoformat() if c.input_released_at else None,
            }
            for c in ch_rows
        ]
    return {**_serialize_demand(dem, job), "chunks": chunks}


@router.get("/demands/{demand_id}/outputs")
async def get_demand_outputs_v2(
    demand_id: str,
    limit: int = Query(default=200, ge=1, le=2000),
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    dem = await db.get(WorkloadDemand, demand_id)
    if dem is None or not dem.job_id:
        raise HTTPException(status_code=404, detail=f"פלטים עבור {demand_id} לא נמצאו")
    rows = list(
        (
            await db.execute(
                select(WorkloadOutput)
                .where(WorkloadOutput.job_id == dem.job_id)
                .order_by(WorkloadOutput.item_id.asc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return {
        "demand_id": demand_id,
        "job_id": dem.job_id,
        "task_type": dem.task_type,
        "result_digest": dem.result_digest,
        "count": len(rows),
        "outputs": [
            {
                "item_id": r.item_id,
                "task_type": r.task_type,
                "executor_version": r.executor_version,
                "site_id": r.site_id,
                "node_id": r.node_id,
                "output_digest": r.output_digest,
                "output": json.loads(r.output_json),
            }
            for r in rows
        ],
    }


@router.get("/jobs/{job_id}/outputs")
async def get_job_outputs_v2(
    job_id: str,
    limit: int = Query(default=200, ge=1, le=2000),
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    job = await db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"משימה {job_id} לא נמצאה")
    rows = list(
        (
            await db.execute(
                select(WorkloadOutput)
                .where(WorkloadOutput.job_id == job_id)
                .order_by(WorkloadOutput.item_id.asc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return {
        "job_id": job.id,
        "task_type": job.task_type,
        "executor_version": job.executor_version,
        "result_digest": job.result_digest,
        "count": len(rows),
        "outputs": [
            {
                "item_id": r.item_id,
                "site_id": r.site_id,
                "node_id": r.node_id,
                "output_digest": r.output_digest,
                "output": json.loads(r.output_json),
            }
            for r in rows
        ],
    }


@router.get("/server-agents")
async def list_server_agents_v2(
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rows = list(
        (await db.execute(select(ServerAgentHeartbeat).order_by(ServerAgentHeartbeat.agent_id.asc()))).scalars().all()
    )
    return {
        "count": len(rows),
        "server_agents": [
            {
                "agent_id": r.agent_id,
                "source_app_id": r.source_app_id,
                "status": r.status,
                "source_cpu_percent": r.source_cpu_percent,
                "source_ram_percent": r.source_ram_percent,
                "verified_gpu_count": r.verified_gpu_count,
                "queue_depth": r.queue_depth,
                "oldest_wait_sec": r.oldest_wait_sec,
                "last_seen_at": r.last_seen_at.isoformat() if r.last_seen_at else None,
                "meta": json.loads(r.meta_json) if r.meta_json else {},
            }
            for r in rows
        ],
    }


@router.post("/energy/compare")
async def compare_placements_v2(
    req: PlacementComparisonRequest,
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Compare on-prem server vs endpoint offload vs cloud using explicit assumptions (no fabricated guarantees!)."""
    nodes = list((await db.execute(select(Node))).scalars().all())
    return energy_engine.compare_placements(
        task_type=req.task_type,
        item_count=req.item_count,
        useful_core_hours=req.useful_core_hours,
        tariff_ils_per_kwh=req.tariff_ils_per_kwh,
        on_prem_server_w_per_core=req.on_prem_server_w_per_core,
        on_prem_pue=req.on_prem_pue,
        on_prem_idle_overhead_w=req.on_prem_idle_overhead_w,
        endpoint_delta_w_per_core=req.endpoint_delta_w_per_core,
        endpoint_infra_overhead_kwh=req.endpoint_infra_overhead_kwh,
        cloud_rate_ils_per_core_hour=req.cloud_rate_ils_per_core_hour,
        cloud_egress_gb=req.cloud_egress_gb,
        cloud_egress_ils_per_gb=req.cloud_egress_ils_per_gb,
        data_transfer_allowed_to_cloud=req.data_transfer_allowed_to_cloud,
        nodes=nodes,
    )


@router.post("/simulations/enterprise-20k")
async def simulate_enterprise_20k_v2(
    req: Enterprise20kSimulationRequest,
    _principal: AuthPrincipal = Depends(require_viewer),
) -> dict[str, Any]:
    """Illustrative 20,000-PC enterprise model strictly separated from live 20-PC lab telemetry."""
    return energy_engine.simulate_20k_illustrative(
        total_workstations=req.total_workstations,
        healthy_strong_count=req.healthy_strong_count,
        healthy_medium_count=req.healthy_medium_count,
        weak_count=req.weak_count,
        protected_count=req.protected_count,
        faulty_repairable_count=req.faulty_repairable_count,
        days_per_month=req.days_per_month,
        tariff_ils_per_kwh=req.tariff_ils_per_kwh,
        strong_offered_cores=req.strong_offered_cores,
        medium_offered_cores=req.medium_offered_cores,
        repair_recovery_fraction=req.repair_recovery_fraction,
        successful_off_fraction=req.successful_off_fraction,
        hours_off_per_day=req.hours_off_per_day,
        available_fraction=req.available_fraction,
        idle_window_hours=req.idle_window_hours,
        utilized_fraction=req.utilized_fraction,
        useful_fraction=req.useful_fraction,
        added_infrastructure_kwh_month=req.added_infrastructure_kwh_month,
        displaced_server_kwh_month=req.displaced_server_kwh_month,
    )


@router.get("/audit")
async def list_policy_audits_v2(
    action: str | None = Query(default=None),
    verdict: str | None = Query(default=None),
    site_id: str | None = Query(default=None),
    node_id: str | None = Query(default=None),
    limit: int = Query(default=80, ge=1, le=500),
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    q = select(PolicyAudit).order_by(PolicyAudit.id.desc()).limit(limit)
    if action:
        q = q.where(PolicyAudit.action == action)
    if verdict:
        q = q.where(PolicyAudit.verdict == verdict)
    if site_id and site_id != "ALL":
        q = q.where(PolicyAudit.site_id == site_id)
    if node_id:
        q = q.where(PolicyAudit.target_node_id == node_id)
    rows = list((await db.execute(q)).scalars().all())
    return {
        "count": len(rows),
        "audits": [
            {
                "id": a.id,
                "timestamp": a.timestamp.isoformat() if a.timestamp else None,
                "actor": a.actor,
                "actor_role": a.actor_role,
                "site_id": a.site_id,
                "job_id": a.job_id,
                "action": a.action,
                "target_node_id": a.target_node_id,
                "verdict": a.verdict,
                "rule_name": a.rule_name,
                "reason_he": a.reason_he,
                "context": json.loads(a.context_json) if a.context_json else {},
            }
            for a in rows
        ],
    }


@router.get("/reports/fleet")
async def fleet_executive_report_v2(
    site_id: str = Query(default="ALL"),
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Consolidated read-only fleet health, potential, workload, Server Agent & energy report."""
    summary = await health_engine.get_fleet_summary(db, site_id=site_id)
    accounting = await energy_engine.get_persisted_totals(db, site_id=site_id)
    sites_rows = list((await db.execute(select(Site).order_by(Site.site_id.asc()))).scalars().all())
    demands = list(
        (await db.execute(select(WorkloadDemand).order_by(WorkloadDemand.created_at.desc()).limit(25))).scalars().all()
    )
    sa_rows = list((await db.execute(select(ServerAgentHeartbeat))).scalars().all())
    policy = await policy_engine.get_state(db)
    return {
        "generated_at": utcnow().isoformat(),
        "site_scope": site_id,
        "deployment_topology": settings.deployment_topology,
        "evidence_separation": {
            "real_execution": "Distributed workload chunks, health probes, Server Agent handoffs & SQLite/PostgreSQL persistence.",
            "synthetic_inputs": "Synthetic lab inventory, run-nonce generated workloads & simulated thermal/scratch/clock hooks.",
            "modeled_estimates": "Endpoint wattage profiles, electricity tariffs & 20,000-PC enterprise projections.",
        },
        "policy": serialize_policy_state(policy),
        "sites": [serialize_site(s) for s in sites_rows],
        "fleet": summary,
        "energy_accounting": accounting,
        "server_agents_online": len(sa_rows),
        "recent_demands_count": len(demands),
        "recent_demands": [_serialize_demand(d) for d in demands[:10]],
    }
