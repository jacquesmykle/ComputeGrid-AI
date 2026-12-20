"""End-to-end FastAPI router integration tests covering all Dashboard & Demo Control Bar endpoints."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app import database
from backend.app.agent_orchestrator.llm_client import OllamaClient
from backend.app.agent_orchestrator.orchestrator import orchestrator
from backend.app.engines.compute_engine import compute_engine
from backend.app.engines.energy_engine import energy_engine
from backend.app.engines.policy_engine import policy_engine
from backend.app.main import app
from backend.app.ws_hub import ws_hub


@pytest_asyncio.fixture
async def api_client(tmp_path: Path) -> AsyncGenerator[httpx.AsyncClient, None]:
    db_file = tmp_path / "api_integration.db"
    eng = database.create_engine_for_url(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    await database.init_db(eng)
    factory = async_sessionmaker(eng, expire_on_commit=False, class_=AsyncSession)

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with factory() as session:
            yield session

    orig_factory = orchestrator._session_factory
    orig_llm = orchestrator.llm
    orchestrator._session_factory = factory
    orchestrator.llm = OllamaClient(base_url="http://127.0.0.1:19999", model="qwen2.5:7b", timeout_sec=1.0)
    compute_engine.set_orchestrator_callback(orchestrator.handle_event)
    energy_engine.reset_counters()
    await ws_hub.clear_pending_commands()

    async with factory() as session:
        await policy_engine.get_state(session)
        await compute_engine.seed_lab_nodes(session, force_reset=True)
        await energy_engine.record_snapshot(session)

    app.dependency_overrides[database.get_db] = _override_get_db
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client

    app.dependency_overrides.clear()
    orchestrator._session_factory = orig_factory
    orchestrator.llm = orig_llm
    compute_engine.set_orchestrator_callback(None)
    await eng.dispose()


@pytest.mark.asyncio
async def test_health_state_and_rtl_spa_root(api_client: httpx.AsyncClient) -> None:
    health = await api_client.get("/api/health")
    assert health.status_code == 200
    hdata = health.json()
    assert hdata["status"] == "ok"
    assert "planner" in hdata

    state = await api_client.get("/api/state")
    assert state.status_code == 200
    sdata = state.json()
    nodes = sdata["nodes"]
    assert len(nodes) == 10
    assert sum(1 for n in nodes if n["status"] == "available") == 6
    assert sum(1 for n in nodes if n["status"] == "user_active") == 3
    assert sum(1 for n in nodes if n["status"] == "sleep") == 1

    root = await api_client.get("/")
    assert root.status_code == 200
    assert 'lang="he"' in root.text and 'dir="rtl"' in root.text


@pytest.mark.asyncio
async def test_demo_bar_actions_ws07_block_power_cap_kill_switch_and_reset(
    api_client: httpx.AsyncClient,
) -> None:
    # 1. Critical node WS-07 sleep MUST be blocked via API
    block_resp = await api_client.post(
        "/api/nodes/WS-07/power",
        json={"target_state": "sleep", "reason": "בדיקת חסימת מדיניות"},
    )
    assert block_resp.status_code == 200
    bdata = block_resp.json()
    assert bdata["ok"] is False
    assert bdata["verdict"] == "blocked"
    assert bdata["rule_name"] == "CRITICAL_NODE_PROTECTED"

    # 2. Submit Hebrew Goal -> starts job on efficient nodes & sleeps WS-06
    goal_resp = await api_client.post(
        "/api/agent/goal",
        json={"goal_text_he": "עבד 150 מסמכים תוך 90 שניות וחסוך בחשמל"},
    )
    assert goal_resp.status_code == 200
    gdata = goal_resp.json()
    assert gdata["ok"] is True
    job_id = gdata["job"]["id"]

    # 3. Inject USER_RETURNED on WS-03 and NODE_OFFLINE on WS-04
    ur_resp = await api_client.post("/api/nodes/WS-03/simulate/user-return")
    assert ur_resp.status_code == 200
    assert ur_resp.json()["preemption_latency_ms"] < 1000.0

    off_resp = await api_client.post("/api/nodes/WS-04/simulate/offline")
    assert off_resp.status_code == 200
    assert off_resp.json()["status"] == "offline"
    await asyncio.sleep(0.25)

    # 4. Trigger sudden 320W Power Cap via Policy Settings
    cap_resp = await api_client.put(
        "/api/policy/settings",
        json={"max_cluster_power_watts": 320.0},
    )
    assert cap_resp.status_code == 200
    assert cap_resp.json()["max_cluster_power_watts"] == 320.0
    await asyncio.sleep(0.25)

    # 5. Toggle Global Kill Switch ON -> cancels running job & blocks new goals
    ks_on = await api_client.post("/api/policy/kill-switch", json={"active": True, "reason": "בדיקה"})
    assert ks_on.status_code == 200
    assert ks_on.json()["kill_switch_active"] is True
    assert ks_on.json()["cancelled_jobs"] >= 1

    blocked_goal = await api_client.post(
        "/api/agent/goal",
        json={"goal_text_he": "עבד 100 מסמכים"},
    )
    assert blocked_goal.status_code == 200
    assert blocked_goal.json()["ok"] is False
    assert blocked_goal.json()["blocked"] is True

    # 6. 3-Mode Benchmark, Enterprise Scale Simulator, and Report endpoints
    bench = await api_client.post("/api/jobs/benchmark", json={"doc_count": 500, "deadline_sec": 90})
    assert bench.status_code == 200
    assert len(bench.json()["modes"]) == 3

    sim = await api_client.post("/api/energy/simulate", json={})
    assert sim.status_code == 200
    assert sim.json()["monthly_core_hours_millions"] == 14.4

    rep = await api_client.get(f"/api/agent/report?job_id={job_id}")
    assert rep.status_code == 200
    assert rep.json()["job_id"] == job_id

    # 7. Reset Lab to Baseline -> restores 6/3/1 cleanly & releases Kill Switch
    reset_resp = await api_client.post("/api/nodes/reset-lab")
    assert reset_resp.status_code == 200
    nodes_after = reset_resp.json()["nodes"]
    assert sum(1 for n in nodes_after if n["status"] == "available") == 6
    assert sum(1 for n in nodes_after if n["status"] == "user_active") == 3
    assert sum(1 for n in nodes_after if n["status"] == "sleep") == 1

    pol_after = await api_client.get("/api/policy/settings")
    assert pol_after.json()["kill_switch_active"] is False
    assert pol_after.json()["max_cluster_power_watts"] is None


@pytest.mark.asyncio
async def test_cors_blocks_untrusted_origin_and_allows_lab_origin(api_client: httpx.AsyncClient) -> None:
    untrusted_get = await api_client.get("/api/health", headers={"Origin": "https://evil.example.com"})
    assert untrusted_get.status_code == 200
    assert "access-control-allow-origin" not in untrusted_get.headers
    assert untrusted_get.headers.get("access-control-allow-credentials") != "true"

    untrusted_preflight = await api_client.options(
        "/api/agent/goal",
        headers={
            "Origin": "https://evil.example.com",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert untrusted_preflight.status_code == 400
    assert "access-control-allow-origin" not in untrusted_preflight.headers

    trusted_get = await api_client.get("/api/health", headers={"Origin": "https://192-168-2-210.sslip.io"})
    assert trusted_get.status_code == 200
    assert trusted_get.headers.get("access-control-allow-origin") == "https://192-168-2-210.sslip.io"
    assert "access-control-allow-credentials" not in trusted_get.headers
