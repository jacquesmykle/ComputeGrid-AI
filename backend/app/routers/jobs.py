"""Jobs, Chunks (ACK/Complete/Preempt) & Honest 3-Mode Benchmark router."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.auth import AuthPrincipal, require_endpoint_or_gateway, require_operator, require_viewer
from backend.app.database import get_db
from backend.app.engines.benchmark_engine import benchmark_engine
from backend.app.engines.compute_engine import compute_engine, serialize_job
from backend.app.models import Chunk, ChunkAttempt, Job
from backend.app.schemas import (
    BenchmarkRequest,
    BenchmarkResponse,
    ChunkAckRequest,
    ChunkCompleteRequest,
    ChunkOut,
    ChunkPreemptedRequest,
    JobCreateRequest,
    JobPriorityUpdateRequest,
)
from backend.app.ws_hub import ws_hub

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


@router.get("")
async def list_jobs(
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    res = await db.execute(select(Job).order_by(Job.created_at.desc()).limit(30))
    return [serialize_job(j) for j in res.scalars().all()]


@router.post("")
async def create_job(
    req: JobCreateRequest,
    principal: AuthPrincipal = Depends(require_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    job, verdict = await compute_engine.create_job(
        db,
        title=req.title,
        goal_text_he=req.goal_text_he or req.title,
        task_type=req.task_type,
        doc_count=req.doc_count,
        node_ids=req.node_ids,
        allowed_sites=req.allowed_sites,
        deadline_sec=req.deadline_sec,
        priority=req.priority,
        power_cap_watts=req.power_cap_watts,
        data_label=req.data_label,
        required_cpu_cores=req.required_cpu_cores,
        required_ram_gb=req.required_ram_gb,
        required_gpu_count=req.required_gpu_count,
        required_scratch_gb=req.required_scratch_gb,
        required_bandwidth_mbps=req.required_bandwidth_mbps,
        retention_policy=req.retention_policy,
        custom_items=req.items,
        actor=principal.username,
        actor_role=principal.role,
        allow_queue_when_waiting=True,
    )
    if job is None:
        return {"ok": False, "job": None, **verdict}
    return {"ok": True, "job": serialize_job(job), **verdict}


@router.post("/benchmark", response_model=BenchmarkResponse)
async def run_benchmark(
    req: BenchmarkRequest,
    _principal: AuthPrincipal = Depends(require_operator),
    db: AsyncSession = Depends(get_db),
) -> BenchmarkResponse:
    return await benchmark_engine.run_benchmark(db, doc_count=req.doc_count, deadline_sec=req.deadline_sec)


@router.get("/benchmark/latest", response_model=BenchmarkResponse)
async def get_latest_benchmark(
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> BenchmarkResponse:
    latest = await benchmark_engine.get_latest(db)
    if latest is None:
        return await benchmark_engine.run_benchmark(db, doc_count=500, deadline_sec=90)
    return latest


@router.get("/{job_id}")
async def get_job_detail(
    job_id: str,
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    job = await db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="המשימה לא נמצאה")
    chunks_res = await db.execute(select(Chunk).where(Chunk.job_id == job_id).order_by(Chunk.chunk_index.asc()))
    chunks = [ChunkOut.model_validate(c).model_dump(mode="json") for c in chunks_res.scalars().all()]
    att_res = await db.execute(
        select(ChunkAttempt).where(ChunkAttempt.job_id == job_id).order_by(ChunkAttempt.started_at.desc()).limit(50)
    )
    attempts = [
        {
            "attempt_id": a.attempt_id,
            "chunk_id": a.chunk_id,
            "site_id": a.site_id,
            "node_id": a.node_id,
            "status": a.status,
            "docs_assigned": a.docs_assigned,
            "docs_committed": a.docs_committed,
            "docs_repeated": a.docs_repeated,
            "stop_latency_ms": a.stop_latency_ms,
            "end_to_end_stop_ms": a.end_to_end_stop_ms,
            "cancel_reason": a.cancel_reason,
            "energy_wh": a.energy_wh,
        }
        for a in att_res.scalars().all()
    ]
    return {"job": serialize_job(job), "chunks": chunks, "attempts": attempts}


@router.patch("/{job_id}/priority")
async def update_job_priority(
    job_id: str,
    req: JobPriorityUpdateRequest,
    _principal: AuthPrincipal = Depends(require_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    job = await db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="המשימה לא נמצאה")
    job.priority = req.priority
    await db.commit()
    await db.refresh(job)
    data = serialize_job(job)
    await ws_hub.broadcast_dashboard("job_updated", data)
    return {"ok": True, "job": data}


@router.post("/{job_id}/chunks/{chunk_id}/ack")
async def chunk_ack(
    job_id: str,
    chunk_id: str,
    req: ChunkAckRequest,
    _principal: AuthPrincipal = Depends(require_endpoint_or_gateway),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await compute_engine.acknowledge_assignment(
        db,
        job_id,
        chunk_id,
        node_id=req.node_id,
        attempt_id=req.attempt_id,
        lease_id=req.lease_id,
        accepted=req.accepted,
        reason_code=req.reason_code,
        reason_he=req.reason_he,
    )


@router.post("/{job_id}/chunks/{chunk_id}/complete")
async def complete_chunk(
    job_id: str,
    chunk_id: str,
    req: ChunkCompleteRequest,
    _principal: AuthPrincipal = Depends(require_endpoint_or_gateway),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await compute_engine.complete_chunk(
        db,
        job_id,
        chunk_id,
        node_id=req.node_id,
        attempt_id=req.attempt_id,
        lease_id=req.lease_id,
        task_type=req.task_type,
        executor_version=req.executor_version,
        docs_processed=req.docs_processed,
        embedding_dim=req.embedding_dim,
        avg_vector_norm=req.avg_vector_norm,
        processing_time_ms=req.processing_time_ms,
        model_load_ms=req.model_load_ms,
        inference_ms=req.inference_ms,
        cold_start=req.cold_start,
        vector_checksum=req.vector_checksum,
        doc_outputs=[d.model_dump() for d in req.doc_outputs],
        item_outputs=req.item_outputs,
    )


@router.post("/{job_id}/chunks/{chunk_id}/preempted")
async def chunk_preempted(
    job_id: str,
    chunk_id: str,
    req: ChunkPreemptedRequest,
    _principal: AuthPrincipal = Depends(require_endpoint_or_gateway),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await compute_engine.acknowledge_chunk_preemption(
        db,
        job_id,
        chunk_id,
        node_id=req.node_id,
        attempt_id=req.attempt_id,
        task_type=req.task_type,
        executor_version=req.executor_version,
        preemption_latency_ms=req.preemption_latency_ms,
        docs_completed_before_preempt=req.docs_completed_before_preempt,
        model_load_ms=req.model_load_ms,
        inference_ms=req.inference_ms,
        cold_start=req.cold_start,
        reason=req.reason,
        doc_outputs=[d.model_dump() for d in req.doc_outputs],
        item_outputs=req.item_outputs,
    )
