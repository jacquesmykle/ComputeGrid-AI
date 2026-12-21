"""Tests for two-site gateway membership, offer-gated scheduling, failover, partial resume, power caps & emergency stop."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.config import PROJECT_ROOT, settings
from backend.app.engines.compute_engine import compute_engine
from backend.app.engines.policy_engine import policy_engine
from backend.app.models import Chunk, ChunkAttempt, DocumentResult, Node, Site, utcnow
from site_gateway.config import GatewaySettings
from site_gateway.gateway import SiteGatewayService


async def _seed_two_site(session: AsyncSession) -> None:
    await compute_engine.seed_lab_nodes(session, force_reset=True)
    # Mark both gateways connected and give compute_only capable idle nodes fresh offers
    now = utcnow()
    for sid in ("SITE-A", "SITE-B"):
        site = await session.get(Site, sid)
        if site:
            site.gateway_connected = True
            site.gateway_last_seen_at = now
            site.status = "connected"
    nodes = list((await session.execute(select(Node))).scalars().all())
    for n in nodes:
        n.connected = True
        n.connection_state = "connected"
        n.last_heartbeat_at = now
        if n.active_faults_count == 0 and n.health_status != "unhealthy":
            n.health_status = "healthy"
        if (
            n.policy_group == "compute_only"
            and n.hardware_class == "capable"
            and n.presence_state == "idle"
            and n.health_status == "healthy"
        ):
            n.offer_active = True
            n.offer_expires_at = now + timedelta(seconds=60)
            n.offered_cpu_cores = n.enforceable_cpu_cores
            n.offered_ram_gb = 1.5
    await session.commit()


@pytest.mark.asyncio
async def test_gateway_enforces_site_membership_and_never_invents_assignments() -> None:
    cfg = GatewaySettings(
        site_id="SITE-A",
        site_display_name_he="אתר א׳",
        master_url="http://127.0.0.1:8000",
        site_inventory_path=str(PROJECT_ROOT / "config" / "two_site_inventory.json"),
    )
    gw = SiteGatewayService(cfg)
    assert gw.verify_site_membership("WS-01", "SITE-A") is True
    assert gw.verify_site_membership("WS-03", "SITE-A") is False  # Belongs to SITE-B!
    assert gw.verify_site_membership("WS-01", "SITE-B") is False  # Mismatched site header!

    # Spoofed site_id command from Master must be dropped cleanly without relaying to any agent
    await gw._validate_and_relay_master_command(
        {"type": "ASSIGN_CHUNK", "site_id": "SITE-B", "node_id": "WS-03", "payload": {"chunk_id": "C1"}}
    )
    assert "WS-03" not in gw._pending_agent_commands


@pytest.mark.asyncio
async def test_offer_gated_dispatch_site_disconnect_failover_and_site_locality(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "deployment_topology", "two_site_demo")
    await _seed_two_site(db_session)

    # Expire ALL offers -> Master MUST NOT dispatch any chunk!
    nodes = list((await db_session.execute(select(Node))).scalars().all())
    for n in nodes:
        n.offer_active = False
        n.offer_expires_at = None
    await db_session.commit()

    job_wait, verdict = await compute_engine.create_job(
        db_session,
        title="ממתין להצעות",
        goal_text_he="עבד 30 מסמכים באתר א׳ בלבד",
        doc_count=30,
        allowed_sites=["SITE-A"],
        deadline_sec=60,
        chunk_size=15,
    )
    assert job_wait is not None and verdict["approved"] is True
    assert job_wait.status == "queued"
    assert job_wait.waiting_reason_code == "WAITING_FOR_FRESH_OFFERS"
    chunks = list((await db_session.execute(select(Chunk).where(Chunk.job_id == job_wait.id))).scalars().all())
    assert all(c.status == "pending" for c in chunks)

    # Restore offers on SITE-A and SITE-B -> site-restricted job runs ONLY on SITE-A compute_only nodes
    await _seed_two_site(db_session)
    dispatched = await compute_engine.dispatch_pending_chunks(db_session)
    assert dispatched >= 1
    chunks = list((await db_session.execute(select(Chunk).where(Chunk.job_id == job_wait.id))).scalars().all())
    assigned_nodes = {c.assigned_node_id for c in chunks if c.assigned_node_id}
    assert assigned_nodes.issubset({"WS-01", "WS-02", "WS-11", "WS-12", "WS-13", "WS-14"})

    # Now create a multi-site job, disconnect SITE-A -> failover moves pending work to SITE-B and counts outage once!
    job_multi, _ = await compute_engine.create_job(
        db_session,
        title="משימה דו-אתרית",
        goal_text_he="עבד 60 מסמכים",
        doc_count=60,
        deadline_sec=60,
        chunk_size=15,
    )
    assert job_multi is not None

    disc1 = await compute_engine.handle_site_disconnected(db_session, "SITE-A", reason="WAN down")
    assert disc1["ok"] is True
    site_a = await db_session.get(Site, "SITE-A")
    assert site_a is not None and site_a.outage_count == 1
    # Duplicate disconnect event while already disconnected MUST NOT increment outage_count twice!
    await compute_engine.handle_site_disconnected(db_session, "SITE-A", reason="duplicate")
    await db_session.refresh(site_a)
    assert site_a.outage_count == 1

    # Verify site-restricted job_wait stays queued instead of crossing to SITE-B!
    await db_session.refresh(job_wait)
    assert job_wait.waiting_reason_code in {"ALLOWED_SITE_OFFLINE", "WAITING_FOR_FRESH_OFFERS"}
    wait_chunks = list((await db_session.execute(select(Chunk).where(Chunk.job_id == job_wait.id))).scalars().all())
    assert all(c.assigned_site_id != "SITE-B" for c in wait_chunks)


@pytest.mark.asyncio
async def test_partial_chunk_commit_resume_duplicate_idempotency_and_latency_preservation(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "deployment_topology", "two_site_demo")
    await _seed_two_site(db_session)

    job, _ = await compute_engine.create_job(
        db_session,
        title="בדיקת התאוששות חלקית",
        goal_text_he="עבד 15 מסמכים",
        doc_count=15,
        node_ids=["WS-01"],
        deadline_sec=60,
        chunk_size=15,
    )
    assert job is not None
    chunk = (await db_session.execute(select(Chunk).where(Chunk.job_id == job.id))).scalar_one()
    attempt1_id = chunk.current_attempt_id
    node1 = chunk.assigned_node_id
    assert attempt1_id is not None and node1 is not None

    # Worker commits 4 of 15 docs before local user reclaim ("אני חוזר לעבוד")
    docs = compute_engine.get_chunk_documents(chunk.doc_start_idx, chunk.doc_end_idx)
    first_four = [
        {
            "doc_id": d["doc_id"],
            "embedding_dim": 384,
            "vector_norm": 1.0,
            "vector_checksum": f"chk-{i}",
            "vector": [0.05] * 384,
        }
        for i, d in enumerate(docs[:4])
    ]
    preempt = await compute_engine.acknowledge_chunk_preemption(
        db_session,
        job.id,
        chunk.id,
        node_id=node1,
        attempt_id=attempt1_id,
        preemption_latency_ms=42.5,
        docs_completed_before_preempt=4,
        reason="LOCAL_USER_RECLAIM",
        doc_outputs=first_four,
    )
    assert preempt["ok"] is True
    assert preempt["committed_partial_docs"] == 4

    await db_session.refresh(chunk)
    await db_session.refresh(job)
    assert chunk.completed_docs_in_chunk == 4
    assert chunk.preemption_latency_ms == 42.5
    assert job.completed_docs == 4

    # Re-dispatch (triggered automatically on preemption) MUST send ONLY the remaining 11 uncommitted doc_ids to another node!
    if chunk.status == "pending":
        await compute_engine.dispatch_pending_chunks(db_session)
        await db_session.refresh(chunk)
    assert chunk.assigned_node_id is not None and chunk.assigned_node_id != node1
    attempt2_id = chunk.current_attempt_id
    assert attempt2_id is not None and attempt2_id != attempt1_id
    node2 = chunk.assigned_node_id

    # Simulate a second failure (NODE_OFFLINE) on attempt 2 -> must NOT lose the 4 committed docs
    # AND must NOT overwrite first attempt's 42.5ms preemption latency!
    await compute_engine.handle_node_offline(db_session, node2, reason="crash_attempt2")
    await db_session.refresh(chunk)
    await db_session.refresh(job)
    assert chunk.completed_docs_in_chunk == 4
    assert chunk.preemption_latency_ms == 42.5
    assert job.completed_docs == 4

    # Late duplicate completion from stale attempt1 with overlapping 4 docs -> rejected/counted as repeated!
    dup = await compute_engine.complete_chunk(
        db_session,
        job.id,
        chunk.id,
        node_id=node1,
        attempt_id=attempt1_id,
        docs_processed=4,
        embedding_dim=384,
        avg_vector_norm=1.0,
        processing_time_ms=100.0,
        doc_outputs=first_four,
    )
    assert dup["accepted"] is False
    await db_session.refresh(job)
    assert job.repeated_docs_count == 4

    # Dispatch attempt 3 (may already be dispatched after node2 offline) and complete remaining 11 docs!
    await db_session.refresh(chunk)
    if chunk.status == "pending":
        await compute_engine.dispatch_pending_chunks(db_session)
        await db_session.refresh(chunk)
    node3 = chunk.assigned_node_id
    attempt3_id = chunk.current_attempt_id
    assert node3 is not None and node3 not in {node1, node2}
    remaining_eleven = [
        {
            "doc_id": d["doc_id"],
            "embedding_dim": 384,
            "vector_norm": 1.0,
            "vector_checksum": f"chk-rem-{i}",
            "vector": [0.05] * 384,
        }
        for i, d in enumerate(docs[4:])
    ]
    comp = await compute_engine.complete_chunk(
        db_session,
        job.id,
        chunk.id,
        node_id=node3,
        attempt_id=attempt3_id,
        docs_processed=11,
        embedding_dim=384,
        avg_vector_norm=1.0,
        processing_time_ms=120.0,
        doc_outputs=remaining_eleven,
    )
    assert comp["accepted"] is True
    await db_session.refresh(job)
    assert job.status == "completed"
    assert job.completed_docs == 15

    # Exactly 15 unique DocumentResult rows + attempt history preserved
    doc_rows = list(
        (await db_session.execute(select(DocumentResult).where(DocumentResult.job_id == job.id))).scalars().all()
    )
    assert len(doc_rows) == 15
    assert all(Path(r.storage_path).exists() for r in doc_rows)
    attempts = list(
        (await db_session.execute(select(ChunkAttempt).where(ChunkAttempt.chunk_id == chunk.id))).scalars().all()
    )
    assert len(attempts) == 3


@pytest.mark.asyncio
async def test_impossible_power_cap_pauses_compute_without_sleeping_and_lease_ack_expiry(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "deployment_topology", "two_site_demo")
    await _seed_two_site(db_session)

    # Set impossible 50 W cluster power cap -> compute MUST pause with BASELINE_EXCEEDS_POWER_CAP, ZERO PCs slept!
    await policy_engine.update_settings(db_session, max_cluster_power_watts=50.0)
    job, _ = await compute_engine.create_job(
        db_session,
        title="מגבלת הספק בלתי אפשרית",
        goal_text_he="עבד 15 מסמכים",
        doc_count=15,
        deadline_sec=60,
        chunk_size=15,
    )
    assert job is not None
    assert job.status == "queued"
    assert job.waiting_reason_code == "BASELINE_EXCEEDS_POWER_CAP"
    all_nodes = list((await db_session.execute(select(Node))).scalars().all())
    assert all(n.status != "sleep" and n.power_state != "simulated_off" for n in all_nodes)

    # Clear cap -> chunk dispatches; then simulate expired ACK & verify sweep marks attempt expired and requeues!
    await policy_engine.update_settings(db_session, clear_power_cap=True)
    dispatched = await compute_engine.dispatch_pending_chunks(db_session)
    assert dispatched >= 1
    chunk = (await db_session.execute(select(Chunk).where(Chunk.job_id == job.id))).scalar_one()
    att = await db_session.get(ChunkAttempt, chunk.current_attempt_id or "")
    assert att is not None
    att.ack_deadline_at = utcnow() - timedelta(seconds=5)
    # Pause offers temporarily so we can observe the requeued pending state before immediate re-dispatch
    for n in (await db_session.execute(select(Node))).scalars().all():
        n.offer_active = False
    await db_session.commit()

    await compute_engine.check_heartbeats(db_session)
    await db_session.refresh(att)
    await db_session.refresh(chunk)
    assert att.status == "expired"
    assert att.cancel_reason == "ACK_TIMEOUT"
    assert chunk.status == "pending"


@pytest.mark.asyncio
async def test_emergency_stop_tracks_disconnected_site_and_startup_reconciliation(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "deployment_topology", "two_site_demo")
    async with db_session_factory() as session:
        await _seed_two_site(session)
        # Disconnect SITE-B before Emergency Stop
        await compute_engine.handle_site_disconnected(session, "SITE-B", reason="partition")
        acks = await compute_engine.broadcast_emergency_stop(session, active=True, reason="test_stop")
        await policy_engine.set_kill_switch(session, active=True, reason="test_stop", site_acks=acks)
        pol = await policy_engine.get_state(session)
        ack_map = json.loads(pol.emergency_stop_acks_json)
        assert ack_map["SITE-B"]["status"] == "unconfirmed_unreachable"

        # Startup reconciliation preserves latched kill_switch!
        recon = await compute_engine.reconcile_on_startup(session)
        assert recon["kill_switch_latched"] is True
        pol2 = await policy_engine.get_state(session)
        assert pol2.kill_switch_active is True
