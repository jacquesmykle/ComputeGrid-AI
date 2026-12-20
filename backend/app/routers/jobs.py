"""Jobs & 3-Mode Benchmark router."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.database import get_db
from backend.app.engines.benchmark_engine import benchmark_engine
from backend.app.engines.compute_engine import compute_engine, serialize_job
from backend.app.models import Chunk, Job
from backend.app.schemas import (
    BenchmarkRequest,
    BenchmarkResponse,
    ChunkCompleteRequest,
    ChunkOut,
    ChunkPreemptedRequest,
    JobCreateRequest,
    JobPriorityUpdateRequest,
)
from backend.app.ws_hub import ws_hub

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


@router.get("")
async def list_jobs(db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    res = await db.execute(select(Job).order_by(Job.created_at.desc()).limit(30))
    return [serialize_job(j) for j in res.scalars().all()]


@router.post("")
async def create_job(req: JobCreateRequest, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    job, verdict = await compute_engine.create_job(
        db,
        title=req.title,
        goal_text_he=req.goal_text_he or req.title,
        task_type=req.task_type,
        doc_count=req.doc_count,
        node_ids=req.node_ids,
        deadline_sec=req.deadline_sec,
        priority=req.priority,
        power_cap_watts=req.power_cap_watts,
        actor="api_user",
    )
    if job is None:
        return {"ok": False, "job": None, **verdict}
    return {"ok": True, "job": serialize_job(job), **verdict}


@router.post("/benchmark", response_model=BenchmarkResponse)
async def run_benchmark(
    req: BenchmarkRequest,
    db: AsyncSession = Depends(get_db),
) -> BenchmarkResponse:
    return await benchmark_engine.run_benchmark(
        db,
        doc_count=req.doc_count,
        deadline_sec=req.deadline_sec,
    )


@router.get("/benchmark/latest", response_model=BenchmarkResponse)
async def get_latest_benchmark(db: AsyncSession = Depends(get_db)) -> BenchmarkResponse:
    latest = await benchmark_engine.get_latest(db)
    if latest is None:
        return await benchmark_engine.run_benchmark(db, doc_count=500, deadline_sec=90)
    return latest


@router.get("/{job_id}")
async def get_job_detail(job_id: str, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    job = await db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="המשימה לא נמצאה")
    chunks_res = await db.execute(
        select(Chunk).where(Chunk.job_id == job_id).order_by(Chunk.chunk_index.asc())
    )
    chunks = [ChunkOut.model_validate(c).model_dump(mode="json") for c in chunks_res.scalars().all()]
    return {"job": serialize_job(job), "chunks": chunks}


@router.patch("/{job_id}/priority")
async def update_job_priority(
    job_id: str,
    req: JobPriorityUpdateRequest,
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


@router.post("/{job_id}/chunks/{chunk_id}/complete")
async def complete_chunk(
    job_id: str,
    chunk_id: str,
    req: ChunkCompleteRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await compute_engine.complete_chunk(
        db,
        job_id,
        chunk_id,
        node_id=req.node_id,
        docs_processed=req.docs_processed,
        embedding_dim=req.embedding_dim,
        avg_vector_norm=req.avg_vector_norm,
        processing_time_ms=req.processing_time_ms,
    )


@router.post("/{job_id}/chunks/{chunk_id}/preempted")
async def chunk_preempted(
    job_id: str,
    chunk_id: str,
    req: ChunkPreemptedRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await compute_engine.acknowledge_chunk_preemption(
        db,
        job_id,
        chunk_id,
        node_id=req.node_id,
        preemption_latency_ms=req.preemption_latency_ms,
    )
