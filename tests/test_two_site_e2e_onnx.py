"""End-to-end 500-document real ONNX two-site verification: 500 unique 384-dim vectors, offline strict, delayed load cancel."""

from __future__ import annotations

import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import PROJECT_ROOT, settings
from backend.app.engines.compute_engine import compute_engine
from backend.app.models import Chunk, DocumentResult, Node, Site, utcnow
from backend.app.ws_hub import ws_hub
from endpoint_agent.worker import LocalEmbeddingWorker, OfflineModelMissingError

MODEL_CACHE = PROJECT_ROOT / "models_cache"


def test_offline_strict_cold_start_and_delayed_model_load_cancellation(tmp_path: Path) -> None:
    # 1. Empty cache under offline_strict=True MUST raise OfflineModelMissingError cleanly
    empty_worker = LocalEmbeddingWorker(cache_dir=tmp_path / "empty_cache", offline_strict=True, preload=False)
    with pytest.raises(OfflineModelMissingError):
        empty_worker.ensure_loaded()

    # 2. Pre-cached models_cache/ under offline_strict=True succeeds cleanly and separates load vs inference time
    if not (MODEL_CACHE.exists() and any(MODEL_CACHE.rglob("*.onnx"))):
        # Warm cache once on fresh CI runners where gitignored models_cache/ does not yet exist
        LocalEmbeddingWorker(cache_dir=MODEL_CACHE, threads=2, offline_strict=False, preload=False).ensure_loaded()
    strict_worker = LocalEmbeddingWorker(cache_dir=MODEL_CACHE, threads=2, offline_strict=True, preload=False)
    docs = compute_engine.get_chunk_documents(0, 2)
    res1 = strict_worker.embed_chunk(docs)
    assert res1.completed is True
    assert res1.cold_start is True
    assert res1.embedding_dim == 384
    assert len(res1.doc_outputs) == 2

    res2 = strict_worker.embed_chunk(docs)
    assert res2.completed is True
    assert res2.cold_start is False
    assert res2.model_load_ms == 0.0

    # 3. Delayed model load is cancellable in <1s when user returns during startup!
    slow_worker = LocalEmbeddingWorker(
        cache_dir=MODEL_CACHE,
        threads=2,
        offline_strict=True,
        preload=False,
        model_load_delay_sec=2.0,
    )
    cancel_ev = threading.Event()
    trig: list[float] = []

    def _cancel_early() -> None:
        time.sleep(0.08)
        trig.append(time.monotonic())
        cancel_ev.set()

    t = threading.Thread(target=_cancel_early, daemon=True)
    t.start()
    cancelled_res = slow_worker.embed_chunk(docs, cancel_event=cancel_ev, cancel_triggered_at_ref=trig)
    t.join(timeout=2.0)

    assert cancelled_res.preempted is True
    assert cancelled_res.completed is False
    assert cancelled_res.docs_processed == 0
    assert cancelled_res.preemption_latency_ms < 500.0


@pytest.mark.asyncio
async def test_500_doc_two_site_real_onnx_commits_500_unique_vectors_zero_unauthorized_nodes(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run a full 500-document Hebrew ONNX job (34 chunks @ 15 docs) across two-site eligible donors only."""
    monkeypatch.setattr(settings, "deployment_topology", "two_site_demo")
    await compute_engine.seed_lab_nodes(db_session, force_reset=True)

    now = utcnow()
    for sid in ("SITE-A", "SITE-B"):
        s = await db_session.get(Site, sid)
        if s:
            s.gateway_connected = True
            s.gateway_last_seen_at = now
            s.status = "connected"
    nodes = list((await db_session.execute(select(Node))).scalars().all())
    for n in nodes:
        n.connected = True
        n.connection_state = "connected"
        n.last_heartbeat_at = now
        if n.policy_group == "compute_only" and n.hardware_class == "capable" and n.presence_state == "idle":
            n.offer_active = True
            n.offer_expires_at = now + timedelta(seconds=120)
            n.offered_cpu_cores = n.enforceable_cpu_cores
            n.offered_ram_gb = 1.5
    await db_session.commit()

    worker = LocalEmbeddingWorker(cache_dir=MODEL_CACHE, threads=2, offline_strict=True, preload=True)

    job, verdict = await compute_engine.create_job(
        db_session,
        title="בדיקת 500 מסמכים דו-אתרית מלאה",
        goal_text_he="עבד 500 מסמכים בעברית",
        doc_count=500,
        deadline_sec=180,
        chunk_size=15,
    )
    assert job is not None and verdict["approved"] is True
    assert job.total_chunks == 34  # ceil(500 / 15)

    forbidden_nodes = {"WS-05", "WS-06", "WS-07", "WS-08", "WS-09"}
    seen_executing_nodes: set[str] = set()

    # Drive all 34 chunks through real ONNX worker across eligible compute_only nodes
    for _ in range(60):
        # Keep heartbeats & offers fresh across iterations
        fresh_now = utcnow()
        fresh_until = fresh_now + timedelta(seconds=120)
        for sid in ("SITE-A", "SITE-B"):
            s = await db_session.get(Site, sid)
            if s:
                s.gateway_last_seen_at = fresh_now
        for n in (await db_session.execute(select(Node).where(Node.policy_group == "compute_only"))).scalars().all():
            n.last_heartbeat_at = fresh_now
            if n.presence_state == "idle":
                n.offer_active = True
                n.offer_expires_at = fresh_until
        await db_session.commit()

        active_chunks = list(
            (await db_session.execute(select(Chunk).where(Chunk.job_id == job.id, Chunk.status == "assigned")))
            .scalars()
            .all()
        )
        for ch in active_chunks:
            assert ch.assigned_node_id is not None
            assert ch.assigned_node_id not in forbidden_nodes
            seen_executing_nodes.add(ch.assigned_node_id)

            docs = compute_engine.get_chunk_documents(ch.doc_start_idx, ch.doc_end_idx)
            res = worker.embed_chunk(docs)
            assert res.completed is True and res.embedding_dim == 384
            comp = await compute_engine.complete_chunk(
                db_session,
                job.id,
                ch.id,
                node_id=ch.assigned_node_id,
                attempt_id=ch.current_attempt_id,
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

        await db_session.refresh(job)
        if job.status == "completed":
            break
        await compute_engine.dispatch_pending_chunks(db_session)

    await db_session.refresh(job)
    assert job.status == "completed"
    assert job.completed_docs == 500
    assert job.completed_chunks == 34
    assert seen_executing_nodes.isdisjoint(forbidden_nodes)
    assert len(seen_executing_nodes) >= 2  # Distributed across multiple capable nodes

    # Verify ALL 500 unique 384-dim vectors were durably persisted on disk and in DB
    rows = list(
        (await db_session.execute(select(DocumentResult).where(DocumentResult.job_id == job.id))).scalars().all()
    )
    assert len(rows) == 500
    assert len({r.doc_id for r in rows}) == 500
    assert all(r.embedding_dim == 384 and Path(r.storage_path).exists() for r in rows)
    await ws_hub.clear_pending_commands()
