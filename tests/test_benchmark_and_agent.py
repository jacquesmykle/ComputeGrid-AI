"""Tests for 3-Mode Benchmark, Org Scale Simulator, and AI Orchestrator (Fallback + Mocked Ollama)."""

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
from backend.app.schemas import GoalSubmitRequest, OrgScaleSimulationRequest


@pytest.mark.asyncio
async def test_three_mode_benchmark_and_org_scale_simulator(db_session: AsyncSession) -> None:
    bench = await benchmark_engine.run_benchmark(db_session, doc_count=500, deadline_sec=90)
    assert len(bench.modes) == 3

    by_mode = {m.mode: m for m in bench.modes}
    unmanaged = by_mode["unmanaged"]
    rule_based = by_mode["rule_based"]
    ai = by_mode["autonomous_ai"]

    # Autonomous AI must beat unmanaged and rule_based on energy, response latency, and human interventions
    assert ai.completion_time_sec < unmanaged.completion_time_sec
    assert ai.energy_per_job_wh < rule_based.energy_per_job_wh < unmanaged.energy_per_job_wh
    assert ai.user_return_response_ms < 1000.0
    assert ai.human_interventions == 0
    assert ai.net_energy_savings_pct > rule_based.net_energy_savings_pct

    # Enterprise Scale Simulator exact math check (20,000 -> 14.4M core-hours/month)
    sim = energy_engine.simulate_enterprise_scale(OrgScaleSimulationRequest())
    assert sim.available_workstations == 12000
    assert sim.total_free_cores == 48000
    assert sim.daily_core_hours == 480000.0
    assert sim.monthly_core_hours == 14400000.0
    assert sim.monthly_core_hours_millions == 14.4
    assert sim.annual_savings_ils > 0
    assert "תיאורטית" in sim.disclaimer_he


@pytest.mark.asyncio
async def test_ai_orchestrator_fallback_planning_replanning_and_completion(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    # Force unreachable Ollama URL so resilient deterministic Hebrew fallback executes immediately
    llm = OllamaClient(base_url="http://127.0.0.1:19999", model="qwen2.5:7b", timeout_sec=1.0)
    orch = AIOrchestrator(session_factory=db_session_factory, llm_client=llm)

    async with db_session_factory() as session:
        # 1. Submit Demo Step 2 Hebrew Goal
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

        # Must pick high-efficiency subset and NOT pick legacy WS-06 or critical WS-07 or user_active WS-08/09
        assert "WS-02" in assigned
        assert "WS-03" in assigned
        assert "WS-06" not in assigned
        assert "WS-07" not in assigned
        assert "WS-08" not in assigned

        # Legacy WS-06 should have been put to sleep [סימולציה] proactively
        ws06 = await session.get(Node, "WS-06")
        assert ws06 is not None and ws06.status == "sleep"

    # 2. Simulate USER_RETURNED on WS-03 -> Orchestrator must autonomously replan and wake high-efficiency WS-10!
    async with db_session_factory() as session:
        ws03 = await session.get(Node, "WS-03")
        assert ws03 is not None
        ws03.status = "user_active"
        ws03.active_chunk_id = None
        await session.commit()

    await orch.handle_event("USER_RETURNED", {"node_id": "WS-03", "job_id": job_id, "controller_latency_ms": 140.0})

    async with db_session_factory() as session:
        ws10 = await session.get(Node, "WS-10")
        assert ws10 is not None
        # WS-10 (491.7 docs/Wh) should have been woken from sleep to compensate!
        assert ws10.status in {"available", "processing"}

        job = await session.get(Job, job_id)
        assert job is not None
        reallocated = json.loads(job.assigned_node_ids_json)
        assert "WS-10" in reallocated
        assert "WS-03" not in reallocated

        replan_logs = list(
            (await session.execute(select(AgentLog).where(AgentLog.plan_changed == True))).scalars().all()  # noqa: E712
        )
        assert len(replan_logs) >= 1

    # 3. Simulate sudden power cap -> Orchestrator must shed nodes to stay under cap
    async with db_session_factory() as session:
        await policy_engine.update_settings(session, max_cluster_power_watts=300.0)
    await orch.handle_event("POWER_CAP_CHANGED", {"max_cluster_power_watts": 300.0})

    # 4. Simulate JOB_COMPLETED -> idle non-critical nodes sleep, WS-07 stays protected, Final Report builds
    async with db_session_factory() as session:
        job = await session.get(Job, job_id)
        assert job is not None
        job.status = "completed"
        job.completed_docs = 500
        job.completed_chunks = job.total_chunks
        # Release processing nodes to available as happens on final chunk completion
        for n in (await session.execute(select(Node).where(Node.status == "processing"))).scalars().all():
            n.status = "available"
            n.active_chunk_id = None
            n.active_job_id = None
        await session.commit()

    await orch.handle_event("JOB_COMPLETED", {"job_id": job_id})

    async with db_session_factory() as session:
        ws07 = await session.get(Node, "WS-07")
        ws02 = await session.get(Node, "WS-02")
        assert ws07 is not None and ws07.status == "user_active"  # Protected!
        assert ws02 is not None and ws02.status == "sleep"  # Slept after completion!

        report = await orch.get_final_report(session, job_id=job_id)
        assert report.completed_docs == 500
        assert report.human_interventions == 0
        assert "WS-07" in report.critical_nodes_protected
        assert report.enterprise_projection.monthly_core_hours_millions == 14.4


@pytest.mark.asyncio
async def test_ollama_mocked_tool_calling_loop(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Verify multi-turn Ollama /api/chat tool-calling integration end-to-end via httpx MockTransport."""
    turn = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == "qwen2.5:7b"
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
                            },
                            {
                                "function": {
                                    "name": "set_node_power_state",
                                    "arguments": {
                                        "node_id": "WS-06",
                                        "target_state": "sleep",
                                        "reason": "עמדה מיושנת בעלת יעילות נמוכה",
                                    },
                                }
                            },
                        ],
                    }
                },
            )
        return httpx.Response(
            200,
            json={
                "message": {
                    "role": "assistant",
                    "content": "המשימה הופעלה על WS-02 ו-WS-03 באישור מנוע המדיניות, ו-WS-06 הועברה לשינה [סימולציה].",
                }
            },
        )

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        llm = OllamaClient(base_url="http://127.0.0.1:11434", model="qwen2.5:7b", http_client=mock_client)
        orch = AIOrchestrator(session_factory=db_session_factory, llm_client=llm)

        async with db_session_factory() as session:
            res = await orch.submit_goal(
                session,
                GoalSubmitRequest(goal_text_he="עבד 120 מסמכים ב-60 שניות וחסוך בחשמל"),
            )
            assert res["ok"] is True
            assert res["planner_mode"] == "ollama"
            assert res["job"]["assigned_node_ids"] == ["WS-02", "WS-03"]

            ws06 = await session.get(Node, "WS-06")
            assert ws06 is not None and ws06.status == "sleep"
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
