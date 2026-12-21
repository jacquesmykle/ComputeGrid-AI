"""End-to-end FastAPI router integration tests with AUTH_MODE=enforced, RBAC, latched Emergency Stop & CORS."""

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
from backend.app.config import settings
from backend.app.engines.compute_engine import compute_engine
from backend.app.engines.energy_engine import energy_engine
from backend.app.engines.policy_engine import policy_engine
from backend.app.main import app
from backend.app.ws_hub import ws_hub


@pytest_asyncio.fixture
async def api_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[httpx.AsyncClient, None]:
    db_file = tmp_path / "api_integration.db"
    monkeypatch.setattr(settings, "auth_mode", "enforced")
    monkeypatch.setattr(settings, "viewer_password", "test-viewer-pw")
    monkeypatch.setattr(settings, "operator_password", "test-operator-pw")
    monkeypatch.setattr(settings, "admin_password", "test-admin-pw")
    monkeypatch.setattr(settings, "lab_injectors_enabled", True)
    monkeypatch.setattr(settings, "deployment_topology", "local_native")
    monkeypatch.setattr(settings, "embeddings_output_dir", str(tmp_path / "embeddings"))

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


async def _login_headers(client: httpx.AsyncClient, username: str, password: str) -> dict[str, str]:
    resp = await client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_health_auth_enforced_state_and_rtl_spa_root(api_client: httpx.AsyncClient) -> None:
    health = await api_client.get("/api/health")
    assert health.status_code == 200
    hdata = health.json()
    assert hdata["status"] == "ok"
    assert hdata["auth_mode"] == "enforced"

    # Unauthenticated /api/state MUST return 401 when AUTH_MODE=enforced
    unauth = await api_client.get("/api/state")
    assert unauth.status_code == 401

    headers = await _login_headers(api_client, "admin", "test-admin-pw")
    state = await api_client.get("/api/state", headers=headers)
    assert state.status_code == 200
    sdata = state.json()
    assert len(sdata["nodes"]) == 10
    assert len(sdata["sites"]) >= 1

    root = await api_client.get("/")
    assert root.status_code == 200
    assert 'lang="he"' in root.text and 'dir="rtl"' in root.text


@pytest.mark.asyncio
async def test_demo_bar_actions_ws07_block_power_cap_latched_kill_switch_and_reauth_release(
    api_client: httpx.AsyncClient,
) -> None:
    admin_hdrs = await _login_headers(api_client, "admin", "test-admin-pw")

    # 1. Critical node WS-07 sleep MUST be blocked
    block_resp = await api_client.post(
        "/api/nodes/WS-07/power",
        json={"target_state": "sleep", "reason": "בדיקת חסימת מדיניות"},
        headers=admin_hdrs,
    )
    assert block_resp.status_code == 200
    bdata = block_resp.json()
    assert bdata["ok"] is False
    assert bdata["verdict"] == "blocked"
    assert bdata["rule_name"] == "CRITICAL_NODE_PROTECTED"

    # 2. Submit Hebrew Goal -> starts job on compute_only capable nodes
    goal_resp = await api_client.post(
        "/api/agent/goal",
        json={"goal_text_he": "עבד 120 מסמכים תוך 60 שניות וחסוך בחשמל"},
        headers=admin_hdrs,
    )
    assert goal_resp.status_code == 200
    gdata = goal_resp.json()
    assert gdata["ok"] is True
    assert gdata["job"]["total_docs"] == 120
    assert gdata["job"]["deadline_sec"] == 60
    job_id = gdata["job"]["id"]

    # 3. Inject USER_RETURNED on WS-03 and NODE_OFFLINE on WS-04
    ur_resp = await api_client.post("/api/nodes/WS-03/simulate/user-return", headers=admin_hdrs)
    assert ur_resp.status_code == 200
    assert ur_resp.json()["preemption_latency_ms"] < 1000.0

    off_resp = await api_client.post("/api/nodes/WS-04/simulate/offline", headers=admin_hdrs)
    assert off_resp.status_code == 200
    assert off_resp.json()["status"] == "offline"
    await asyncio.sleep(0.15)

    # 4. Trigger 320W Power Cap
    cap_resp = await api_client.put(
        "/api/policy/settings",
        json={"max_cluster_power_watts": 320.0},
        headers=admin_hdrs,
    )
    assert cap_resp.status_code == 200
    assert cap_resp.json()["max_cluster_power_watts"] == 320.0
    await asyncio.sleep(0.15)

    # 5. Latch Emergency Stop ON -> cancels running job & blocks new goals
    ks_on = await api_client.post(
        "/api/policy/kill-switch",
        json={"active": True, "reason": "בדיקה"},
        headers=admin_hdrs,
    )
    assert ks_on.status_code == 200
    assert ks_on.json()["kill_switch_active"] is True
    assert ks_on.json()["cancelled_jobs"] >= 1

    blocked_goal = await api_client.post(
        "/api/agent/goal",
        json={"goal_text_he": "עבד 100 מסמכים"},
        headers=admin_hdrs,
    )
    assert blocked_goal.status_code == 200
    assert blocked_goal.json()["ok"] is False

    # 6. Reset Lab MUST REFUSE (HTTP 409 Conflict) to clear a latched Emergency Stop!
    reset_blocked = await api_client.post("/api/nodes/reset-lab", headers=admin_hdrs)
    assert reset_blocked.status_code == 409

    # 7. Releasing Emergency Stop WITHOUT fresh admin credentials MUST return 403!
    ks_no_reauth = await api_client.post(
        "/api/policy/kill-switch",
        json={"active": False, "reason": "ניסיון ללא אימות מחדש"},
        headers=admin_hdrs,
    )
    assert ks_no_reauth.status_code == 403

    # 8. Releasing WITH fresh admin credentials succeeds, then reset-lab works cleanly
    ks_off = await api_client.post(
        "/api/policy/kill-switch",
        json={
            "active": False,
            "reason": "שחרור מאומת",
            "admin_username": "admin",
            "admin_password": "test-admin-pw",
        },
        headers=admin_hdrs,
    )
    assert ks_off.status_code == 200
    assert ks_off.json()["kill_switch_active"] is False

    reset_ok = await api_client.post("/api/nodes/reset-lab", headers=admin_hdrs)
    assert reset_ok.status_code == 200
    assert reset_ok.json()["ok"] is True

    # 9. Benchmark, v2 Simulator & Read-only Report
    bench = await api_client.post(
        "/api/jobs/benchmark", json={"doc_count": 500, "deadline_sec": 90}, headers=admin_hdrs
    )
    assert bench.status_code == 200
    assert len(bench.json()["modes"]) == 3

    sim = await api_client.post("/api/energy/simulate", json={}, headers=admin_hdrs)
    assert sim.status_code == 200
    assert sim.json()["schema_version"] == "v2"
    assert sim.json()["monthly"]["net_electricity_ils"] == 99.2

    rep = await api_client.get(f"/api/agent/report?job_id={job_id}", headers=admin_hdrs)
    assert rep.status_code == 200
    assert rep.json()["job_id"] == job_id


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
