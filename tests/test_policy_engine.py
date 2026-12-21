"""Tests for the Deterministic Policy Engine — protected nodes, user priority, caps, kill switch, task whitelist."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import settings
from backend.app.engines.compute_engine import compute_engine
from backend.app.engines.policy_engine import policy_engine
from backend.app.models import Job, Node, PolicyAudit


@pytest.mark.asyncio
async def test_critical_node_ws07_blocks_sleep_and_compute(db_session: AsyncSession) -> None:
    ws07 = await db_session.get(Node, "WS-07")
    assert ws07 is not None
    assert ws07.is_critical is True
    assert ws07.policy_group == "protected"

    # Even if WS-07 were marked available, protected/critical node guard MUST block sleep and compute
    ws07.status = "available"
    ws07.presence_state = "idle"
    await db_session.commit()

    sleep_verdict = await policy_engine.evaluate(
        db_session, action="sleep_node", target_node_id="WS-07", actor="ai_orchestrator"
    )
    assert sleep_verdict.approved is False
    assert sleep_verdict.rule_name == "CRITICAL_NODE_PROTECTED"

    compute_verdict = await policy_engine.evaluate(
        db_session,
        action="dispatch_chunk",
        target_node_id="WS-07",
        context={"task_type": "rag_embeddings"},
        actor="ai_orchestrator",
    )
    assert compute_verdict.approved is False
    assert compute_verdict.rule_name == "CRITICAL_NODE_PROTECTED"

    audits = list(
        (await db_session.execute(select(PolicyAudit).where(PolicyAudit.target_node_id == "WS-07"))).scalars().all()
    )
    assert len(audits) >= 2
    assert all(a.verdict == "blocked" for a in audits)


@pytest.mark.asyncio
async def test_user_active_node_rejected_for_compute_and_sleep(db_session: AsyncSession) -> None:
    # WS-09 starts in user_active baseline state
    verdict_compute = await policy_engine.evaluate(
        db_session,
        action="start_job",
        context={"task_type": "rag_embeddings", "node_ids": ["WS-02", "WS-09"]},
        actor="ai_orchestrator",
    )
    assert verdict_compute.approved is False
    assert verdict_compute.rule_name in {"USER_PRIORITY_PROTECTED", "ENERGY_ONLY_NODE_NO_COMPUTE"}

    verdict_sleep = await policy_engine.evaluate(
        db_session, action="sleep_node", target_node_id="WS-09", actor="ai_orchestrator"
    )
    assert verdict_sleep.approved is False
    assert verdict_sleep.rule_name == "USER_PRIORITY_PROTECTED"


@pytest.mark.asyncio
async def test_whitelisted_and_implemented_task_types_enforced(db_session: AsyncSession) -> None:
    bad_verdict = await policy_engine.evaluate(
        db_session,
        action="start_job",
        context={"task_type": "arbitrary_shell_cmd", "node_ids": ["WS-02"]},
        actor="ai_orchestrator",
    )
    assert bad_verdict.approved is False
    assert bad_verdict.rule_name == "WHITELISTED_TASK_TYPE"

    # Unimplemented doc_classification MUST also be rejected cleanly
    unimpl_verdict = await policy_engine.evaluate(
        db_session,
        action="start_job",
        context={"task_type": "doc_classification", "node_ids": ["WS-02"]},
        actor="ai_orchestrator",
    )
    assert unimpl_verdict.approved is False
    assert unimpl_verdict.rule_name == "NO_REGISTERED_EXECUTOR"

    good_verdict = await policy_engine.evaluate(
        db_session,
        action="start_job",
        context={"task_type": "rag_embeddings", "node_ids": ["WS-02"]},
        actor="ai_orchestrator",
    )
    assert good_verdict.approved is True


@pytest.mark.asyncio
async def test_cluster_power_cap_enforced_without_sleeping_nodes(db_session: AsyncSession) -> None:
    await policy_engine.update_settings(db_session, max_cluster_power_watts=260.0)

    verdict = await policy_engine.evaluate(
        db_session,
        action="start_job",
        context={"task_type": "rag_embeddings", "node_ids": ["WS-01", "WS-02", "WS-03", "WS-04"]},
        actor="ai_orchestrator",
    )
    assert verdict.approved is False
    assert verdict.rule_name == "CLUSTER_POWER_CAP_EXCEEDED"


@pytest.mark.asyncio
async def test_remote_power_blocked_in_two_site_gateway_mode(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "deployment_topology", "two_site_demo")
    verdict = await policy_engine.evaluate(
        db_session, action="sleep_node", target_node_id="WS-05", actor="ai_orchestrator"
    )
    assert verdict.approved is False
    assert verdict.rule_name == "REMOTE_POWER_CONTROL_DISABLED"


@pytest.mark.asyncio
async def test_global_kill_switch_cancels_jobs_and_blocks_actions(db_session: AsyncSession) -> None:
    job, start_verdict = await compute_engine.create_job(
        db_session,
        title="בדיקת Kill Switch",
        goal_text_he="בדיקה",
        doc_count=60,
        node_ids=["WS-02", "WS-03"],
        deadline_sec=60,
        chunk_size=15,
    )
    assert job is not None
    assert start_verdict["approved"] is True

    await policy_engine.set_kill_switch(db_session, active=True, reason="בדיקת עצירת חירום")
    cancelled = await compute_engine.cancel_all_active_jobs(db_session, reason="EMERGENCY_STOP")
    assert cancelled == 1

    refreshed_job = await db_session.get(Job, job.id)
    assert refreshed_job is not None and refreshed_job.status == "cancelled"

    ws02 = await db_session.get(Node, "WS-02")
    assert ws02 is not None and ws02.status == "available" and ws02.active_chunk_id is None

    blocked_job, blocked_verdict = await compute_engine.create_job(
        db_session,
        title="לא אמור לרוץ",
        goal_text_he="לא אמור לרוץ",
        doc_count=30,
        node_ids=["WS-02"],
        deadline_sec=60,
    )
    assert blocked_job is None
    assert blocked_verdict["rule_name"] == "KILL_SWITCH_ACTIVE"
