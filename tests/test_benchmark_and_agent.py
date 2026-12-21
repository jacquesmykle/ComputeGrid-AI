"""Tests for Honest 3-Mode Benchmark, Repaired v2/Legacy Simulator, and AI Orchestrator."""

from __future__ import annotations

import json

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.agent_orchestrator.llm_client import OllamaClient
from backend.app.agent_orchestrator.orchestrator import AIOrchestrator
from backend.app.engines.benchmark_engine import benchmark_engine
from backend.app.engines.energy_engine import energy_engine
from backend.app.engines.policy_engine import policy_engine
from backend.app.models import AgentLog, Job, Node
from backend.app.schemas import (
    FinancialSimulationRequestV2,
    GoalSubmitRequest,
    LegacyOrgScaleSimulationRequest,
)


@pytest.mark.asyncio
async def test_honest_three_mode_benchmark_and_v2_simulator(db_session: AsyncSession) -> None:
    bench = await benchmark_engine.run_benchmark(db_session, doc_count=500, deadline_sec=90)
    assert len(bench.modes) == 3
    assert bench.is_modeled is True
    # No unmeasured latency fabrication!
    assert bench.measured_worker_stop_latency.sample_count == 0
    assert bench.measured_worker_stop_latency.p50_ms is None

    by_mode = {m.mode: m for m in bench.modes}
    unmanaged = by_mode["unmanaged"]
    ai = by_mode["autonomous_ai"]
    assert ai.completion_time_sec < unmanaged.completion_time_sec
    assert ai.user_return_response_ms is None  # unmeasured when no preemption has occurred yet
    assert ai.human_interventions == 0

    # V2 100-PC acceptance math
    sim_v2 = energy_engine.simulate_v2(FinancialSimulationRequestV2())
    assert sim_v2.monthly is not None
    assert sim_v2.monthly.gross_saved_kwh == 250.8
    assert sim_v2.monthly.offered_core_hours == 10560.0
    assert sim_v2.monthly.useful_core_hours == 4752.0
    assert sim_v2.monthly.extra_compute_kwh == 79.2
    assert sim_v2.monthly.net_saved_kwh == 160.0
    assert sim_v2.monthly.net_electricity_ils == 99.2

    # Legacy v1 exact math check (20,000 * 60% * 4 * 10 * 30 = 14.4M)
    sim_legacy = energy_engine.simulate_legacy_v1(LegacyOrgScaleSimulationRequest())
    assert sim_legacy.available_workstations == 12000
    assert sim_legacy.total_free_cores == 48000
    assert sim_legacy.monthly_core_hours == 14400000.0
    assert sim_legacy.monthly_core_hours_millions == 14.4


@pytest.mark.asyncio
async def test_ai_orchestrator_fallback_planning_replanning_and_completion_without_forced_sleep(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    llm = OllamaClient(base_url="http://127.0.0.1:19999", model="qwen2.5:7b", timeout_sec=1.0)
    orch = AIOrchestrator(session_factory=db_session_factory, llm_client=llm)

    async with db_session_factory() as session:
        goal_res = await orch.submit_goal(
            session,
            GoalSubmitRequest(
                goal_text_he="עבד 500 מסמכים, צור עבורם Embeddings, סיים את המשימה בזמן שהוגדר וצמצם ככל האפשר את צריכת החשמל, ללא פגיעה בעבודת המשתמשים."
            ),
        )
        assert goal_res["ok"] is True
        assert goal_res["planner_mode"] == "deterministic_fallback"
        job_id = goal_res["job"]["id"]
        assigned = goal_res["job"]["assigned_node_ids"]

        # Must only pick compute_only capable nodes — NEVER weak energy_only or protected nodes!
        assert "WS-01" in assigned or "WS-02" in assigned
        assert "WS-05" not in assigned
        assert "WS-06" not in assigned
        assert "WS-07" not in assigned
        assert "WS-08" not in assigned
        assert "WS-09" not in assigned

        # Master NEVER remotely forces WS-06 to sleep!
        ws06 = await session.get(Node, "WS-06")
        assert ws06 is not None and ws06.status != "sleep"

    # Simulate USER_RETURNED on an assigned node -> orchestrator replans using remaining eligible donors
    async with db_session_factory() as session:
        ws03 = await session.get(Node, "WS-03")
        assert ws03 is not None
        ws03.status = "user_active"
        ws03.presence_state = "active"
        ws03.offer_active = False
        ws03.active_chunk_id = None
        await session.commit()

    await orch.handle_event("USER_RETURNED", {"node_id": "WS-03", "job_id": job_id, "controller_latency_ms": 140.0})

    async with db_session_factory() as session:
        job = await session.get(Job, job_id)
        assert job is not None
        reallocated = json.loads(job.assigned_node_ids_json)
        assert "WS-03" not in reallocated

        replan_logs = list(
            (await session.execute(select(AgentLog).where(AgentLog.plan_changed == True))).scalars().all()  # noqa: E712
        )
        assert len(replan_logs) >= 1

    # Sudden tight power cap -> sheds/pauses compute without sleeping PCs
    async with db_session_factory() as session:
        await policy_engine.update_settings(session, max_cluster_power_watts=300.0)
    await orch.handle_event("POWER_CAP_CHANGED", {"max_cluster_power_watts": 300.0})

    # Complete job -> Master logs completion & builds report without forcing remote sleep on WS-02/WS-07
    async with db_session_factory() as session:
        job = await session.get(Job, job_id)
        assert job is not None
        job.status = "completed"
        job.completed_docs = 500
        job.completed_chunks = job.total_chunks
        for n in (await session.execute(select(Node).where(Node.status == "processing"))).scalars().all():
            n.status = "available"
            n.active_chunk_id = None
            n.active_job_id = None
        await session.commit()

    await orch.handle_event("JOB_COMPLETED", {"job_id": job_id})

    async with db_session_factory() as session:
        ws07 = await session.get(Node, "WS-07")
        ws02 = await session.get(Node, "WS-02")
        assert ws07 is not None and ws07.status == "user_active"
        assert ws02 is not None and ws02.status == "available"  # Never remotely slept!

        report = await orch.get_final_report(session, job_id=job_id)
        assert report.completed_docs == 500
        assert report.human_interventions == 0
        assert "WS-07" in report.critical_nodes_protected


@pytest.mark.asyncio
async def test_ollama_mocked_tool_calling_loop_no_power_tool_and_no_duplicate_on_timeout(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Verify multi-turn Ollama /api/chat tool-calling and ensure no remote power tool is exposed."""
    turn = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        body = json.loads(request.content.decode("utf-8"))
        tool_names = [t["function"]["name"] for t in body.get("tools", [])]
        assert "set_node_power_state" not in tool_names
        turn["count"] += 1
        if turn["count"] == 1:
            return httpx.Response(
                200,
                json={
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{"function": {"name": "get_cluster_state", "arguments": {}}}],
                    }
                },
            )
        if turn["count"] == 2:
            return httpx.Response(
                200,
                json={
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "start_compute_job",
                                    "arguments": {
                                        "title": "משימת Ollama מקומית",
                                        "doc_count": 120,
                                        "node_ids": ["WS-02", "WS-03"],
                                        "deadline_sec": 60,
                                        "priority": "normal",
                                    },
                                }
                            }
                        ],
                    }
                },
            )
        # Simulate timeout on turn 3 AFTER job was already created -> MUST NOT create a duplicate fallback job!
        raise httpx.ReadTimeout("simulated post-creation timeout")

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        llm = OllamaClient(base_url="http://127.0.0.1:11434", model="qwen2.5:7b", http_client=mock_client)
        orch = AIOrchestrator(session_factory=db_session_factory, llm_client=llm)

        async with db_session_factory() as session:
            res = await orch.submit_goal(
                session,
                GoalSubmitRequest(goal_text_he="עבד 120 מסמכים ב-60 שניות"),
            )
            assert res["ok"] is True
            assert res["job"]["total_docs"] == 120
            all_jobs = list((await session.execute(select(Job))).scalars().all())
            assert len(all_jobs) == 1  # Zero duplicate jobs on post-creation timeout!
    finally:
        await mock_client.aclose()


@pytest.mark.asyncio
async def test_ollama_warmup_uses_keep_alive_and_handles_failure_gracefully() -> None:
    captured: list[dict[str, object]] = []

    def ok_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/generate":
            captured.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={"done": True})
        return httpx.Response(404)

    ok_client = httpx.AsyncClient(transport=httpx.MockTransport(ok_handler))
    try:
        llm = OllamaClient(
            base_url="http://127.0.0.1:11434",
            model="qwen2.5:7b",
            keep_alive="24h",
            http_client=ok_client,
        )
        assert await llm.warmup() is True
        assert len(captured) == 1
        assert captured[0] == {"model": "qwen2.5:7b", "prompt": "", "stream": False, "keep_alive": "24h"}
    finally:
        await ok_client.aclose()

    def fail_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    fail_client = httpx.AsyncClient(transport=httpx.MockTransport(fail_handler))
    try:
        llm_fail = OllamaClient(base_url="http://127.0.0.1:11434", model="qwen2.5:7b", http_client=fail_client)
        assert await llm_fail.warmup() is False
    finally:
        await fail_client.aclose()
