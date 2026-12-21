"""Authenticated Application-Side Server Agent Router — strictly scoped to `require_server_agent` machine identity."""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.auth import AuthPrincipal, require_server_agent
from backend.app.database import get_db
from backend.app.engines.compute_engine import compute_engine
from backend.app.engines.policy_engine import policy_engine
from backend.app.metrics import SERVER_AGENT_QUEUE_DEPTH
from backend.app.models import Job, ServerAgentHeartbeat, WorkloadDemand, WorkloadInput, WorkloadOutput, utcnow
from backend.app.schemas import (
    ServerAgentAckRequest,
    ServerAgentDemandCreateRequest,
    ServerAgentHeartbeatRequest,
    ServerAgentInputsUploadRequest,
)
from endpoint_agent.executors import EXECUTOR_CATALOG

router = APIRouter(prefix="/api/v2/server-agent", tags=["server-agent"])


@router.post("/heartbeat")
async def server_agent_heartbeat(
    req: ServerAgentHeartbeatRequest,
    principal: AuthPrincipal = Depends(require_server_agent),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    now = utcnow()
    agent_id = principal.username if principal.username not in {"server-agent", "lab_demo"} else req.agent_id
    row = await db.get(ServerAgentHeartbeat, agent_id)
    if row is None:
        row = ServerAgentHeartbeat(
            agent_id=agent_id,
            source_app_id=req.source_app_id,
            status=req.status,
            source_cpu_percent=req.source_cpu_percent,
            source_ram_percent=req.source_ram_percent,
            verified_gpu_count=req.verified_gpu_count,
            queue_depth=req.queue_depth,
            oldest_wait_sec=req.oldest_wait_sec,
            last_seen_at=now,
            meta_json=json.dumps(req.meta, ensure_ascii=False),
        )
        db.add(row)
    else:
        row.source_app_id = req.source_app_id
        row.status = req.status
        row.source_cpu_percent = req.source_cpu_percent
        row.source_ram_percent = req.source_ram_percent
        row.verified_gpu_count = req.verified_gpu_count
        row.queue_depth = req.queue_depth
        row.oldest_wait_sec = req.oldest_wait_sec
        row.last_seen_at = now
        row.meta_json = json.dumps(req.meta, ensure_ascii=False)
    await db.commit()
    SERVER_AGENT_QUEUE_DEPTH.labels(scope=agent_id).set(req.queue_depth)
    return {"ok": True, "agent_id": agent_id, "server_time_utc": now.isoformat()}


@router.post("/demands")
async def submit_server_agent_demand(
    req: ServerAgentDemandCreateRequest,
    principal: AuthPrincipal = Depends(require_server_agent),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Idempotently register a versioned compute demand from an authorized Server Agent."""
    existing = (
        await db.execute(select(WorkloadDemand).where(WorkloadDemand.idempotency_key == req.idempotency_key))
    ).scalar_one_or_none()
    if existing is not None:
        return {
            "ok": existing.status != "rejected",
            "idempotent_replay": True,
            "demand_id": existing.demand_id,
            "job_id": existing.job_id,
            "status": existing.status,
            "rule_name": existing.rejection_reason_code,
            "reason_he": existing.rejection_reason_he,
        }

    # Verify versioned executor compatibility
    spec = EXECUTOR_CATALOG.get(req.task_type)
    if spec is not None and req.executor_version and req.executor_version != spec.executor_version:
        return {
            "ok": False,
            "rule_name": "EXECUTOR_VERSION_MISMATCH",
            "reason_he": f"גרסת מנוע הביצוע המבוקשת ({req.executor_version}) אינה תואמת לגרסה הרשומה ({spec.executor_version}).",
        }

    demand_id = f"DEM-{uuid.uuid4().hex[:10].upper()}"
    agent_id = principal.username

    job, verdict = await compute_engine.create_job(
        db,
        title=req.title,
        goal_text_he=f"דרישת Server Agent ({agent_id}): {req.title}",
        task_type=req.task_type,
        doc_count=req.item_count,
        allowed_sites=req.permitted_sites,
        deadline_sec=req.deadline_sec,
        priority=req.priority,
        planner_mode="server_agent_offload",
        actor=agent_id,
        actor_role="server_agent",
        allow_queue_when_waiting=True,
        data_label=req.data_label,
        required_cpu_cores=req.required_cpu_cores,
        required_ram_gb=req.required_ram_gb,
        required_gpu_count=req.required_gpu_count,
        required_scratch_gb=req.required_scratch_gb,
        required_bandwidth_mbps=req.required_bandwidth_mbps,
        retention_policy=req.retention_policy,
        demand_id=demand_id,
        source_agent_id=agent_id,
        external_job_id=req.external_job_id,
        input_digest=req.input_digest,
        defer_dispatch=True,
    )

    if job is None:
        dem = WorkloadDemand(
            demand_id=demand_id,
            idempotency_key=req.idempotency_key,
            source_agent_id=agent_id,
            source_app_id=req.source_app_id,
            external_job_id=req.external_job_id,
            job_id=None,
            task_type=req.task_type,
            executor_version=req.executor_version,
            input_version=req.input_version,
            input_digest=req.input_digest,
            item_count=req.item_count,
            unit_label=req.unit_label,
            data_label=req.data_label,
            permitted_sites_json=json.dumps(req.permitted_sites or []),
            required_cpu_cores=req.required_cpu_cores,
            required_ram_gb=req.required_ram_gb,
            required_gpu_count=req.required_gpu_count,
            required_scratch_gb=req.required_scratch_gb,
            required_bandwidth_mbps=req.required_bandwidth_mbps,
            retention_policy=req.retention_policy,
            status="rejected",
            rejection_reason_code=str(verdict.get("rule_name", "POLICY_DENIED")),
            rejection_reason_he=str(verdict.get("reason_he", "הדרישה נדחתה.")),
        )
        db.add(dem)
        await db.commit()
        return {"ok": False, "demand_id": demand_id, **verdict}

    dem = WorkloadDemand(
        demand_id=demand_id,
        idempotency_key=req.idempotency_key,
        source_agent_id=agent_id,
        source_app_id=req.source_app_id,
        external_job_id=req.external_job_id,
        job_id=job.id,
        task_type=req.task_type,
        executor_version=job.executor_version,
        input_version=req.input_version,
        input_digest=req.input_digest,
        item_count=req.item_count,
        unit_label=job.unit_label,
        data_label=req.data_label,
        permitted_sites_json=json.dumps(req.permitted_sites or []),
        required_cpu_cores=job.required_cpu_cores,
        required_ram_gb=job.required_ram_gb,
        required_gpu_count=job.required_gpu_count,
        required_scratch_gb=job.required_scratch_gb,
        required_bandwidth_mbps=job.required_bandwidth_mbps,
        retention_policy=req.retention_policy,
        status="submitted",
    )
    db.add(dem)
    await db.commit()
    return {
        "ok": True,
        "demand_id": demand_id,
        "job_id": job.id,
        "status": dem.status,
        **verdict,
    }


@router.post("/demands/{demand_id}/inputs")
async def upload_demand_inputs(
    demand_id: str,
    req: ServerAgentInputsUploadRequest,
    principal: AuthPrincipal = Depends(require_server_agent),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    dem = await db.get(WorkloadDemand, demand_id)
    if dem is None or not dem.job_id:
        raise HTTPException(status_code=404, detail="הדרישה לא נמצאה")
    if principal.auth_method != "lab_demo" and dem.source_agent_id != principal.username:
        raise HTTPException(status_code=403, detail="אין הרשאה להעלות קלט לדרישה של סוכן אחר")
    job = await db.get(Job, dem.job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="המשימה המקושרת לא נמצאה")

    res = await compute_engine.add_job_inputs(
        db,
        job=job,
        demand_id=demand_id,
        items=req.items,
        start_index=req.start_index,
        input_version=req.input_version,
        finalize=req.finalize,
    )
    if not res.get("ok"):
        raise HTTPException(status_code=422, detail=res.get("error", "Invalid workload inputs"))
    return res


@router.get("/demands/{demand_id}")
async def get_server_agent_demand_status(
    demand_id: str,
    principal: AuthPrincipal = Depends(require_server_agent),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    dem = await db.get(WorkloadDemand, demand_id)
    if dem is None:
        raise HTTPException(status_code=404, detail="הדרישה לא נמצאה")
    if principal.auth_method != "lab_demo" and dem.source_agent_id != principal.username:
        raise HTTPException(status_code=403, detail="אין הרשאה לצפות בדרישה של סוכן אחר")
    job = await db.get(Job, dem.job_id) if dem.job_id else None
    return {
        "demand_id": dem.demand_id,
        "job_id": dem.job_id,
        "status": dem.status,
        "task_type": dem.task_type,
        "item_count": dem.item_count,
        "completed_items": job.completed_docs if job else 0,
        "result_digest": dem.result_digest or (job.result_digest if job else None),
        "waiting_reason_code": job.waiting_reason_code if job else None,
    }


@router.get("/demands/{demand_id}/results")
async def fetch_server_agent_demand_results(
    demand_id: str,
    principal: AuthPrincipal = Depends(require_server_agent),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    dem = await db.get(WorkloadDemand, demand_id)
    if dem is None or not dem.job_id:
        raise HTTPException(status_code=404, detail="הדרישה לא נמצאה")
    if principal.auth_method != "lab_demo" and dem.source_agent_id != principal.username:
        raise HTTPException(status_code=403, detail="אין הרשאה לשלוף תוצאות לדרישה של סוכן אחר")
    if dem.status not in {"completed", "delivered", "acknowledged"}:
        raise HTTPException(status_code=409, detail=f"הדרישה טרם הושלמה (סטטוס נוכחי: {dem.status})")

    rows = list(
        (
            await db.execute(
                select(WorkloadOutput).where(WorkloadOutput.job_id == dem.job_id).order_by(WorkloadOutput.item_id.asc())
            )
        )
        .scalars()
        .all()
    )
    now = utcnow()
    if dem.status == "completed":
        dem.status = "delivered"
        dem.delivered_at = now
        dem.updated_at = now
        await db.commit()

    return {
        "demand_id": dem.demand_id,
        "job_id": dem.job_id,
        "task_type": dem.task_type,
        "executor_version": dem.executor_version,
        "result_digest": dem.result_digest,
        "item_count": len(rows),
        "outputs": [
            {
                "item_id": r.item_id,
                "site_id": r.site_id,
                "node_id": r.node_id,
                "output_digest": r.output_digest,
                "payload": json.loads(r.output_json),
            }
            for r in rows
        ],
    }


@router.post("/demands/{demand_id}/ack")
async def acknowledge_server_agent_delivery(
    demand_id: str,
    req: ServerAgentAckRequest,
    principal: AuthPrincipal = Depends(require_server_agent),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Confirm durable source integration and apply approved data-retention cleanup of transient inputs."""
    dem = await db.get(WorkloadDemand, demand_id)
    if dem is None:
        raise HTTPException(status_code=404, detail="הדרישה לא נמצאה")
    if principal.auth_method != "lab_demo" and dem.source_agent_id != principal.username:
        raise HTTPException(status_code=403, detail="אין הרשאה לאשר דרישה של סוכן אחר")

    now = utcnow()
    dem.status = "acknowledged"
    dem.acknowledged_at = dem.acknowledged_at or now
    dem.updated_at = now

    purged_inputs = 0
    if dem.retention_policy == "delete_after_ack" and dem.job_id:
        res = await db.execute(delete(WorkloadInput).where(WorkloadInput.job_id == dem.job_id))
        purged_inputs = int(res.rowcount or 0)

    await policy_engine._record_audit(
        db,
        actor=principal.username,
        actor_role="server_agent",
        job_id=dem.job_id,
        action="server_agent_delivery_ack",
        target_node_id=None,
        approved=True,
        rule_name="SERVER_AGENT_RESULT_ACKNOWLEDGED",
        reason_he=(
            f"ה-Server Agent ({principal.username}) אישר קליטה חד-פעמית של תוצאות דרישה {demand_id} "
            f"(נוקו {purged_inputs} פריטי קלט זמניים לפי מדיניות שמירה)."
        ),
        context={
            "demand_id": demand_id,
            "delivery_idempotency_key": req.delivery_idempotency_key,
            "verified_at_source": req.verified_at_source,
            "purged_inputs": purged_inputs,
        },
    )
    await db.commit()
    return {
        "ok": True,
        "demand_id": demand_id,
        "status": dem.status,
        "purged_inputs": purged_inputs,
        "acknowledged_at": dem.acknowledged_at.isoformat() if dem.acknowledged_at else None,
    }
