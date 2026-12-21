"""Tests for real local ONNX embeddings (fastembed), durable per-doc storage, <1s preemption, and offline recovery."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import PROJECT_ROOT, settings
from backend.app.engines.compute_engine import compute_engine
from backend.app.models import Chunk, DocumentResult, Job
from backend.app.ws_hub import ws_hub
from endpoint_agent.worker import LocalEmbeddingWorker

MODEL_CACHE = PROJECT_ROOT / "models_cache"


def test_real_onnx_hebrew_embeddings_and_subsecond_preemption() -> None:
    """Verify real 384-dim per-doc Hebrew embeddings, load vs inference separation, and <1s cooperative preemption."""
    worker = LocalEmbeddingWorker(
        cache_dir=MODEL_CACHE,
        threads=2,
        pacing_delay_ms=15,
        fixture_pacing_enabled=True,
        preload=True,
    )
    docs = compute_engine.get_chunk_documents(0, 6)
    assert len(docs) == 6

    res = worker.embed_chunk(docs)
    assert res.completed is True
    assert res.preempted is False
    assert res.docs_processed == 6
    assert res.embedding_dim == 384
    assert 0.9 <= res.avg_vector_norm <= 1.1
    assert len(res.vector_checksum) == 16
    assert len(res.doc_outputs) == 6
    assert all(len(d.vector) == 384 for d in res.doc_outputs)
    assert res.inference_ms >= 0.0

    # Mid-flight cooperative preemption test (< 1,000 ms)
    long_docs = compute_engine.get_chunk_documents(0, 30)
    cancel_ev = threading.Event()
    triggered_at: list[float] = []

    def _trigger_user_return() -> None:
        time.sleep(0.08)
        triggered_at.append(time.monotonic())
        cancel_ev.set()

    t = threading.Thread(target=_trigger_user_return, daemon=True)
    t.start()
    preempt_res = worker.embed_chunk(long_docs, cancel_event=cancel_ev, cancel_triggered_at_ref=triggered_at)
    t.join(timeout=2.0)

    assert preempt_res.preempted is True
    assert preempt_res.completed is False
    assert preempt_res.preemption_latency_ms < 1000.0


@pytest.mark.asyncio
async def test_end_to_end_distributed_execution_with_preemption_and_offline_recovery(
    db_session: AsyncSession,
) -> None:
    """Run real ONNX chunks across multiple workers with USER_RETURNED (<1s) + NODE_OFFLINE and durable vectors."""
    worker = LocalEmbeddingWorker(cache_dir=MODEL_CACHE, threads=2, preload=True)

    job, verdict = await compute_engine.create_job(
        db_session,
        title="בדיקת עיבוד מבוזר אמיתי עם הפסקה והתאוששות",
        goal_text_he="עבד 36 מסמכים בעברית עם התאוששות מתקלות",
        doc_count=36,
        node_ids=["WS-01", "WS-02", "WS-03"],
        deadline_sec=60,
        chunk_size=6,
    )
    assert job is not None and verdict["approved"] is True
    assert job.total_chunks == 6

    ws03_cmds = await ws_hub.drain_pending_commands("WS-03")
    ws02_cmds = await ws_hub.drain_pending_commands("WS-02")
    ws01_cmds = await ws_hub.drain_pending_commands("WS-01")
    assert any(c["command"] == "ASSIGN_CHUNK" for c in ws03_cmds)
    assert any(c["command"] == "ASSIGN_CHUNK" for c in ws02_cmds)
    assert any(c["command"] == "ASSIGN_CHUNK" for c in ws01_cmds)

    user_ret = await compute_engine.handle_user_return(db_session, "WS-03")
    assert user_ret["ok"] is True
    assert user_ret["status"] == "user_active"
    assert user_ret["requeued"] is True
    assert user_ret["preemption_latency_ms"] < 1000.0

    offline_res = await compute_engine.handle_node_offline(db_session, "WS-02", reason="test_crash")
    assert offline_res["ok"] is True
    assert offline_res["status"] == "offline"
    assert offline_res["requeued"] is True

    initial_ws01_chunk = next(c for c in ws01_cmds if c["command"] == "ASSIGN_CHUNK")
    pending_queue = [initial_ws01_chunk]

    for _ in range(15):
        while pending_queue:
            cmd = pending_queue.pop(0)
            res = worker.embed_chunk(cmd["documents"])
            assert res.completed is True and res.embedding_dim == 384
            comp = await compute_engine.complete_chunk(
                db_session,
                cmd["job_id"],
                cmd["chunk_id"],
                node_id="WS-01",
                attempt_id=cmd.get("attempt_id"),
                docs_processed=res.docs_processed,
                embedding_dim=res.embedding_dim,
                avg_vector_norm=res.avg_vector_norm,
                processing_time_ms=res.processing_time_ms,
                model_load_ms=res.model_load_ms,
                inference_ms=res.inference_ms,
                cold_start=res.cold_start,
                vector_checksum=res.vector_checksum,
                doc_outputs=[d.to_dict() for d in res.doc_outputs],
            )
            assert comp["accepted"] is True

        refreshed = await db_session.get(Job, job.id)
        assert refreshed is not None
        if refreshed.status == "completed":
            break
        await compute_engine.dispatch_pending_chunks(db_session)
        next_cmds = await ws_hub.drain_pending_commands("WS-01")
        pending_queue.extend(c for c in next_cmds if c["command"] == "ASSIGN_CHUNK")

    final_job = await db_session.get(Job, job.id)
    assert final_job is not None
    assert final_job.status == "completed"
    assert final_job.completed_docs == 36
    assert final_job.completed_chunks == 6
    assert final_job.preemptions_count == 1
    assert final_job.disruptions_handled == 2

    all_chunks = list((await db_session.execute(select(Chunk).where(Chunk.job_id == job.id))).scalars().all())
    assert all(c.status == "completed" and c.embedding_dim == 384 for c in all_chunks)

    # Verify all 36 unique vectors were durably persisted to DB and disk!
    doc_rows = list(
        (await db_session.execute(select(DocumentResult).where(DocumentResult.job_id == job.id))).scalars().all()
    )
    assert len(doc_rows) == 36
    assert all(Path(r.storage_path).exists() for r in doc_rows)
    assert Path(settings.embeddings_output_dir, job.id).exists()
