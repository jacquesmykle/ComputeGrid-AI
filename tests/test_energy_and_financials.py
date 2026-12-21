"""Tests for repaired financial simulator (v2 + legacy_v1), strict 422 validation, persistent accounting & read-only report."""

from __future__ import annotations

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
from backend.app.models import Node
from backend.app.schemas import FinancialSimulationRequestV2, LegacyOrgScaleSimulationRequest
from backend.app.ws_hub import ws_hub


@pytest_asyncio.fixture
async def finance_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[tuple[httpx.AsyncClient, async_sessionmaker[AsyncSession]], None]:
    monkeypatch.setattr(settings, "auth_mode", "lab_demo")
    monkeypatch.setattr(settings, "deployment_topology", "two_site_demo")
    db_file = tmp_path / "finance.db"
    eng = database.create_engine_for_url(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    await database.init_db(eng)
    factory = async_sessionmaker(eng, expire_on_commit=False, class_=AsyncSession)

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with factory() as s:
            yield s

    orig_f, orig_l = orchestrator._session_factory, orchestrator.llm
    orchestrator._session_factory = factory
    orchestrator.llm = OllamaClient(base_url="http://127.0.0.1:19999", model="qwen2.5:7b", timeout_sec=1.0)
    energy_engine.reset_counters()

    async with factory() as s:
        await policy_engine.get_state(s)
        await compute_engine.seed_lab_nodes(s, force_reset=True)

    app.dependency_overrides[database.get_db] = _override
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
        yield client, factory

    app.dependency_overrides.clear()
    orchestrator._session_factory = orig_f
    orchestrator.llm = orig_l
    await eng.dispose()


@pytest.mark.asyncio
async def test_legacy_v1_exact_math_and_strict_422_alias_rejection(
    finance_client: tuple[httpx.AsyncClient, async_sessionmaker[AsyncSession]],
) -> None:
    client, _ = finance_client

    # Exact §5 legacy check: 20,000 * 25% * 2 * 10 * 30 = 3,000,000 core-hours/month
    sim_leg = energy_engine.simulate_legacy_v1(
        LegacyOrgScaleSimulationRequest(
            workstations=20000,
            idle_percent=25.0,
            free_cores_per_machine=2,
            idle_hours_per_day=10.0,
            days_per_month=30,
        )
    )
    assert sim_leg.monthly_core_hours == 3000000.0
    assert sim_leg.monthly_core_hours_millions == 3.0

    # UI typo aliases MUST be rejected with HTTP 422 (never silently ignored!)
    for bad_payload in (
        {"idle_ratio_pct": 25},
        {"free_cores_per_node": 2},
        {"idle_watts_per_node": 35},
        {"sleep_watts_per_node": 4},
        {"unknown_field": 123},
        {"workstations": 100, "eligible_weak_count": 60},  # conflicting legacy + v2
    ):
        resp = await client.post("/api/energy/simulate", json=bad_payload)
        assert resp.status_code == 422, f"Expected 422 for {bad_payload}, got {resp.status_code}"


@pytest.mark.asyncio
async def test_v2_100_pc_acceptance_fixture_and_zero_shutdown_negative_net(
    finance_client: tuple[httpx.AsyncClient, async_sessionmaker[AsyncSession]],
) -> None:
    client, _ = finance_client

    # Default 100-PC fixture: 60 weak, 10 protected, 30 strong, 22 days, tariff 0.62
    resp = await client.post("/api/energy/simulate", json={"schema_version": "v2"})
    assert resp.status_code == 200
    data = resp.json()
    m = data["monthly"]
    assert m["gross_saved_kwh"] == 250.8
    assert m["offered_core_hours"] == 10560.0
    assert m["useful_core_hours"] == 4752.0
    assert m["extra_compute_kwh"] == 79.2
    assert m["added_infrastructure_kwh"] == 11.6
    assert m["net_saved_kwh"] == 160.0
    assert m["net_electricity_ils"] == 99.2
    assert m["avoided_compute_ils"] == 0.0
    assert data["negative_net_explanation_he"] is None

    # Zero weak-PC shutdowns -> net electricity MUST be negative (-90.8 kWh, -₪56.30) with explanation!
    neg_req = FinancialSimulationRequestV2(successful_off_fraction=0.0).model_dump()
    neg_resp = await client.post("/api/energy/simulate", json=neg_req)
    assert neg_resp.status_code == 200
    ndata = neg_resp.json()
    nm = ndata["monthly"]
    assert nm["gross_saved_kwh"] == 0.0
    assert nm["net_saved_kwh"] == -90.8
    assert nm["net_electricity_ils"] == -56.3
    assert ndata["negative_net_explanation_he"] is not None


@pytest.mark.asyncio
async def test_persistent_interval_accounting_tariff_locking_and_outage_coverage(
    finance_client: tuple[httpx.AsyncClient, async_sessionmaker[AsyncSession]],
) -> None:
    _, factory = finance_client

    async with factory() as session:
        # Freshly seeded disconnected nodes MUST report 0% coverage (never invent 100% coverage without telemetry!)
        snap_init = await energy_engine.record_snapshot(session, interval_sec=60.0)
        assert snap_init.coverage_pct == 0.0

        # Mark fleet connected and put WS-05 into simulated_off so interval records genuine shutdown savings at ₪0.62
        from sqlalchemy import select

        for n in (await session.execute(select(Node))).scalars().all():
            n.connected = True
            n.connection_state = "connected"
        ws05 = await session.get(Node, "WS-05")
        assert ws05 is not None
        ws05.power_state = "simulated_off"
        ws05.status = "sleep"
        ws05.estimated_watts = ws05.off_watts
        await session.commit()

        await energy_engine.record_snapshot(session, interval_sec=3600.0)
        totals_before = await energy_engine.get_persisted_totals(session, site_id="ALL")
        assert totals_before["gross_shutdown_saved_kwh"] > 0.0
        ils_before = totals_before["net_electricity_ils"]

        # Change tariff to ₪1.50/kWh -> MUST NOT retroactively rewrite interval 1!
        await policy_engine.update_settings(session, tariff_ils_per_kwh=1.50)
        totals_after_tariff = await energy_engine.get_persisted_totals(session, site_id="ALL")
        assert totals_after_tariff["net_electricity_ils"] == ils_before

        # Disconnect a node -> coverage_pct MUST drop below 100% rather than inventing savings!
        ws06 = await session.get(Node, "WS-06")
        assert ws06 is not None
        ws06.status = "offline"
        ws06.connected = False
        ws06.connection_state = "disconnected"
        await session.commit()

        snap = await energy_engine.record_snapshot(session, interval_sec=60.0)
        assert snap.coverage_pct < 100.0
        assert snap.unknown_nodes >= 1


@pytest.mark.asyncio
async def test_readonly_report_endpoint_never_broadcasts_ws_event(
    finance_client: tuple[httpx.AsyncClient, async_sessionmaker[AsyncSession]],
) -> None:
    client, _ = finance_client
    seq_before = ws_hub.dashboard_seq
    resp = await client.get("/api/agent/report")
    assert resp.status_code == 200
    data = resp.json()
    assert data["scenario_snapshot_id"] is not None
    # GET /api/agent/report MUST NOT broadcast `final_report` over WS!
    assert ws_hub.dashboard_seq == seq_before
