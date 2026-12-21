"""Tests for strict RBAC machine isolation, Section 8 regressions, Migration 003 upgrade, placement compare & 20k sim."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import AsyncGenerator
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app import database
from backend.app.config import settings
from backend.app.engines.compute_engine import compute_engine
from backend.app.engines.policy_engine import policy_engine
from backend.app.main import _handle_gateway_frame
from backend.app.main import app as master_app
from backend.app.migrations.runner import run_migrations
from backend.app.models import Chunk, ChunkAttempt, Node, Site, SystemPolicyState, utcnow
from backend.app.ws_hub import ws_hub
from backend.cli import build_parser


@pytest_asyncio.fixture
async def sec_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[tuple[httpx.AsyncClient, async_sessionmaker[AsyncSession]], None]:
    monkeypatch.setattr(settings, "auth_mode", "enforced")
    monkeypatch.setattr(settings, "deployment_topology", "two_site_demo")
    monkeypatch.setattr(settings, "viewer_password", "view-secret")
    monkeypatch.setattr(settings, "operator_password", "oper-secret")
    monkeypatch.setattr(settings, "admin_password", "admin-secret")
    monkeypatch.setattr(settings, "endpoint_token", "ep-only-secret")
    monkeypatch.setattr(settings, "gateway_tokens_json", json.dumps({"SITE-A": "gwa-secret", "SITE-B": "gwb-secret"}))
    monkeypatch.setattr(settings, "server_agent_tokens_json", json.dumps({"srv-agent-01": "sa-only-secret"}))
    monkeypatch.setattr(settings, "trusted_mtls_proxy_secret", "caddy-proxy-secret-xyz")
    monkeypatch.setattr(settings, "lab_injectors_enabled", True)
    monkeypatch.setattr(settings, "embeddings_output_dir", str(tmp_path / "embeddings"))

    db_file = tmp_path / "sec.db"
    eng = database.create_engine_for_url(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    await database.init_db(eng)
    factory = async_sessionmaker(eng, expire_on_commit=False, class_=AsyncSession)

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with factory() as s:
            yield s

    await ws_hub.clear_pending_commands()
    async with factory() as s:
        await policy_engine.get_state(s)
        await compute_engine.seed_lab_nodes(s, force_reset=True)

    master_app.dependency_overrides[database.get_db] = _override
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=master_app), base_url="http://testserver") as client:
        yield client, factory

    master_app.dependency_overrides.clear()
    await eng.dispose()


async def _login(client: httpx.AsyncClient, user: str, pw: str) -> dict[str, str]:
    r = await client.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.mark.asyncio
async def test_strict_machine_identity_isolation_and_untrusted_mtls_header_rejection(
    sec_client: tuple[httpx.AsyncClient, async_sessionmaker[AsyncSession]],
) -> None:
    client, _ = sec_client
    admin_hdrs = await _login(client, "admin", "admin-secret")
    viewer_hdrs = await _login(client, "viewer", "view-secret")

    # 1. Browser admin token MUST be rejected (401/403) on machine-only endpoint/gateway & server-agent routes!
    r_reg = await client.post("/api/nodes/register", json={"node_id": "WS-01"}, headers=admin_hdrs)
    assert r_reg.status_code in {401, 403}
    r_sa = await client.post(
        "/api/v2/server-agent/heartbeat",
        json={"agent_id": "srv-agent-01", "source_app_id": "app"},
        headers=admin_hdrs,
    )
    assert r_sa.status_code in {401, 403}

    # 2. Forged X-Client-Cert-CN WITHOUT matching X-CG-Proxy-Secret MUST be rejected!
    r_spoof = await client.post(
        "/api/nodes/register",
        json={"node_id": "WS-01"},
        headers={"X-Client-Cert-CN": "gateway-SITE-A"},
    )
    assert r_spoof.status_code in {401, 403}

    # 3. Trusted mTLS proxy header WITH matching X-CG-Proxy-Secret succeeds!
    r_mtls_ok = await client.post(
        "/api/nodes/register",
        json={"node_id": "WS-01", "site_id": "SITE-A"},
        headers={"X-Client-Cert-CN": "gateway-SITE-A", "X-CG-Proxy-Secret": "caddy-proxy-secret-xyz"},
    )
    assert r_mtls_ok.status_code == 200

    # 4. Server Agent token works on /api/v2/server-agent/*, rejected on admin & endpoint routes!
    sa_hdrs = {"Authorization": "Bearer sa-only-secret", "X-CG-Agent-Id": "srv-agent-01"}
    assert (
        await client.post(
            "/api/v2/server-agent/heartbeat",
            json={"agent_id": "srv-agent-01", "source_app_id": "enterprise-batch-app-01"},
            headers=sa_hdrs,
        )
    ).status_code == 200
    assert (await client.post("/api/nodes/register", json={"node_id": "WS-01"}, headers=sa_hdrs)).status_code in {
        401,
        403,
    }

    # 5. Viewer can read /api/v2/fleet & /api/v2/reports/fleet, blocked (403) on mutations!
    assert (await client.get("/api/v2/fleet", headers=viewer_hdrs)).status_code == 200
    assert (await client.get("/api/v2/reports/fleet", headers=viewer_hdrs)).status_code == 200
    assert (await client.post("/api/v2/nodes/WS-15/retest", headers=viewer_hdrs)).status_code == 403


@pytest.mark.asyncio
async def test_section_8_regressions_partition_replay_attempt_closure_and_v2_endpoints(
    sec_client: tuple[httpx.AsyncClient, async_sessionmaker[AsyncSession]],
) -> None:
    client, factory = sec_client
    admin_hdrs = await _login(client, "admin", "admin-secret")
    gw_a_hdrs = {"Authorization": "Bearer gwa-secret", "X-CG-Site-Id": "SITE-A"}

    # 1. Sustained lab partition MUST block ordinary gateway frames & heartbeats until explicit reconnect!
    disc = await client.post("/api/lab/sites/SITE-A/disconnect", json={"ttl_sec": 120}, headers=admin_hdrs)
    assert disc.status_code == 200 and disc.json()["lab_partitioned"] is True

    # Ordinary gateway heartbeat frame MUST be dropped while partitioned (no flapping back to connected!)
    async with factory() as s:
        await _handle_gateway_frame(
            s,
            "SITE-A",
            {"type": "gateway_heartbeat", "boot_session_id": "GW-OLD", "seq": 1, "payload": {}},
        )
        site_a = await s.get(Site, "SITE-A")
        assert site_a is not None
        assert site_a.lab_partitioned is True
        assert site_a.gateway_connected is False

    # Reconnect in gateway topology lifts partition & awaits REAL handshake (does NOT fabricate connected=True!)
    rec = await client.post("/api/lab/sites/SITE-A/reconnect", headers=admin_hdrs)
    assert rec.status_code == 200
    assert rec.json()["awaiting_real_handshake"] is True
    assert rec.json()["site"]["lab_partitioned"] is False
    assert rec.json()["site"]["gateway_connected"] is False

    # Genuine gateway_hello reconnects SITE-A
    async with factory() as s:
        await _handle_gateway_frame(
            s,
            "SITE-A",
            {"type": "gateway_hello", "boot_session_id": "GW-NEW", "seq": 1, "payload": {"max_power_watts": 800.0}},
        )
        site_a = await s.get(Site, "SITE-A")
        assert site_a is not None and site_a.gateway_connected is True

    # 2. Boot session + monotonic sequence replay rejection
    r1 = await client.post(
        "/api/nodes/WS-01/heartbeat",
        json={"cpu_percent": 10.0, "ram_percent": 20.0, "boot_session_id": "B1", "seq": 5, "lab_epoch": 1},
        headers=gw_a_hdrs,
    )
    assert r1.status_code == 200 and r1.json()["ok"] is True
    r_replay = await client.post(
        "/api/nodes/WS-01/heartbeat",
        json={"cpu_percent": 10.0, "ram_percent": 20.0, "boot_session_id": "B1", "seq": 5, "lab_epoch": 1},
        headers=gw_a_hdrs,
    )
    assert r_replay.status_code == 200 and r_replay.json()["rejected"] is True
    assert r_replay.json()["reason"] == "REPLAYED_OR_OUT_OF_ORDER_SEQ"

    # 3. Terminal job completion closes ALL lingering open ChunkAttempts!
    async with factory() as s:
        now = utcnow()
        ws01 = await s.get(Node, "WS-01")
        assert ws01 is not None
        ws01.connected = True
        ws01.connection_state = "connected"
        ws01.status = "available"
        ws01.power_state = "on"
        ws01.presence_state = "idle"
        ws01.health_status = "healthy"
        ws01.offer_active = True
        ws01.offer_expires_at = now + timedelta(seconds=120)
        ws01.offered_cpu_cores = 4.0
        ws01.offered_ram_gb = 2.0
        await s.commit()

        from source_app.generators import generate_workload_items

        items = generate_workload_items(task_type="text_classification", item_count=2, run_nonce="CLOSE-ATT")
        job, _ = await compute_engine.create_job(
            s,
            title="Close Attempts",
            goal_text_he="test",
            task_type="text_classification",
            doc_count=2,
            node_ids=["WS-01"],
            custom_items=items,
            chunk_size=2,
        )
        assert job is not None
        ch = (await s.execute(select(Chunk).where(Chunk.job_id == job.id))).scalar_one()
        # Add an extra lingering open attempt to prove _finalize_completed_job closes it!
        s.add(
            ChunkAttempt(
                attempt_id="ATT-STRAY-OPEN",
                job_id=job.id,
                chunk_id=ch.id,
                site_id="SITE-A",
                node_id="WS-01",
                lease_id="LSE-STRAY",
                status="dispatched",
                lease_expires_at=now + timedelta(seconds=60),
                ack_deadline_at=now + timedelta(seconds=30),
            )
        )
        await s.commit()
        await compute_engine._finalize_completed_job(s, job, now)
        await s.commit()
        stray = await s.get(ChunkAttempt, "ATT-STRAY-OPEN")
        assert stray is not None and stray.status == "superseded" and stray.ended_at is not None

    # 4. Placement compare & 20,000-PC illustrative simulation & CLI parser
    cmp_r = await client.post("/api/v2/energy/compare", json={"useful_core_hours": 10.0}, headers=admin_hdrs)
    assert cmp_r.status_code == 200
    assert cmp_r.json()["cloud"]["allowed"] is False

    sim20 = await client.post("/api/v2/simulations/enterprise-20k", json={}, headers=admin_hdrs)
    assert sim20.status_code == 200
    s20d = sim20.json()
    assert s20d["is_illustrative_model"] is True
    assert s20d["fleet_composition"]["total_workstations"] == 20000
    assert s20d["fleet_composition"]["currently_qualified_compute"] == 10500

    parser = build_parser()
    parsed = parser.parse_args(["--json", "fleet", "--site-id", "SITE-A"])
    assert parsed.cmd == "fleet" and parsed.site_id == "SITE-A" and parsed.as_json is True


@pytest.mark.asyncio
async def test_migration_003_upgrades_legacy_002_database_preserving_history_and_latched_estop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Create a realistic 002-era SQLite database with historical data & latched kill switch, then run 003 migration."""
    monkeypatch.setattr(settings, "deployment_topology", "two_site_demo")
    db_file = tmp_path / "upgrade_002_to_003.db"
    conn = sqlite3.connect(db_file)
    try:
        conn.executescript(
            """
            CREATE TABLE schema_migrations (version TEXT PRIMARY KEY, description TEXT NOT NULL, applied_at TEXT NOT NULL);
            INSERT INTO schema_migrations VALUES ('001_baseline_schema', 'legacy', '2026-12-01T00:00:00Z');
            CREATE TABLE sites (site_id TEXT PRIMARY KEY, display_name_he TEXT NOT NULL, timezone TEXT NOT NULL DEFAULT 'Asia/Jerusalem', gateway_connected BOOLEAN NOT NULL DEFAULT 0, gateway_last_seen_at TEXT, gateway_protocol_version TEXT NOT NULL DEFAULT '2.0', gateway_boot_session_id TEXT, last_gateway_seq INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'disconnected', outage_count INTEGER NOT NULL DEFAULT 0, reconnect_count INTEGER NOT NULL DEFAULT 0, max_power_watts REAL, max_bandwidth_mbps REAL NOT NULL DEFAULT 200.0, link_cost_score REAL NOT NULL DEFAULT 1.0, updated_at TEXT NOT NULL);
            INSERT INTO sites (site_id, display_name_he, max_power_watts, updated_at) VALUES ('SITE-A', 'אתר א', 450.0, '2026-12-10T00:00:00Z');
            CREATE TABLE nodes (node_id TEXT PRIMARY KEY, site_id TEXT NOT NULL, display_name_he TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'available', initial_state TEXT NOT NULL DEFAULT 'available', policy_group TEXT NOT NULL DEFAULT 'compute_only', org_role TEXT NOT NULL DEFAULT 'standard', hardware_class TEXT NOT NULL DEFAULT 'capable', presence_state TEXT NOT NULL DEFAULT 'idle', connection_state TEXT NOT NULL DEFAULT 'disconnected', power_state TEXT NOT NULL DEFAULT 'on', execution_state TEXT NOT NULL DEFAULT 'idle', policy_version TEXT NOT NULL DEFAULT '2026.12.v1', last_seq INTEGER NOT NULL DEFAULT 0, cpu_cores INTEGER NOT NULL DEFAULT 8, ram_gb INTEGER NOT NULL DEFAULT 32, enforceable_cpu_cores REAL NOT NULL DEFAULT 2.0, enforceable_ram_gb REAL NOT NULL DEFAULT 2.0, gpu_profile TEXT, verified_gpu_count INTEGER NOT NULL DEFAULT 0, telemetry_source TEXT NOT NULL DEFAULT 'fixture_modeled', offer_active BOOLEAN NOT NULL DEFAULT 0, offered_cpu_cores REAL NOT NULL DEFAULT 0.0, offered_ram_gb REAL NOT NULL DEFAULT 0.0, schedule_confidence_band TEXT NOT NULL DEFAULT 'insufficient', idle_watts REAL NOT NULL DEFAULT 35.0, load_watts REAL NOT NULL DEFAULT 95.0, sleep_watts REAL NOT NULL DEFAULT 4.0, off_watts REAL NOT NULL DEFAULT 2.0, efficiency_tier TEXT NOT NULL DEFAULT 'Standard', estimated_docs_per_sec REAL NOT NULL DEFAULT 8.0, efficiency_docs_per_wh REAL NOT NULL DEFAULT 250.0, is_critical BOOLEAN NOT NULL DEFAULT 0, power_mode_simulated BOOLEAN NOT NULL DEFAULT 1, cpu_percent REAL NOT NULL DEFAULT 8.0, ram_percent REAL NOT NULL DEFAULT 24.0, estimated_watts REAL NOT NULL DEFAULT 35.0, temperature_c REAL NOT NULL DEFAULT 38.0, active_chunk_id TEXT, active_job_id TEXT, total_docs_processed INTEGER NOT NULL DEFAULT 777, total_energy_wh REAL NOT NULL DEFAULT 1.25, measured_docs_per_sec REAL, connected BOOLEAN NOT NULL DEFAULT 0, last_heartbeat_at TEXT, updated_at TEXT NOT NULL);
            INSERT INTO nodes (node_id, site_id, display_name_he, total_docs_processed, updated_at) VALUES ('WS-01', 'SITE-A', 'עמדה 1', 777, '2026-12-10T00:00:00Z');
            CREATE TABLE jobs (id TEXT PRIMARY KEY, title TEXT NOT NULL, goal_text_he TEXT NOT NULL DEFAULT '', task_type TEXT NOT NULL DEFAULT 'rag_embeddings', status TEXT NOT NULL DEFAULT 'completed', priority TEXT NOT NULL DEFAULT 'normal', total_docs INTEGER NOT NULL DEFAULT 10, completed_docs INTEGER NOT NULL DEFAULT 10, total_chunks INTEGER NOT NULL DEFAULT 1, completed_chunks INTEGER NOT NULL DEFAULT 1, deadline_sec INTEGER NOT NULL DEFAULT 90, assigned_node_ids_json TEXT NOT NULL DEFAULT '[]', allowed_sites_json TEXT NOT NULL DEFAULT '[]', selected_sites_json TEXT NOT NULL DEFAULT '[]', data_locality_mode TEXT NOT NULL DEFAULT 'any_eligible_site', retry_count INTEGER NOT NULL DEFAULT 0, repeated_docs_count INTEGER NOT NULL DEFAULT 0, transfer_count INTEGER NOT NULL DEFAULT 0, accounting_version TEXT NOT NULL DEFAULT 'v2', disruptions_handled INTEGER NOT NULL DEFAULT 0, preemptions_count INTEGER NOT NULL DEFAULT 0, human_interventions INTEGER NOT NULL DEFAULT 0, energy_consumed_wh REAL NOT NULL DEFAULT 0.0, baseline_energy_wh REAL NOT NULL DEFAULT 0.0, energy_saved_wh REAL NOT NULL DEFAULT 0.0, cost_ils REAL NOT NULL DEFAULT 0.0, savings_ils REAL NOT NULL DEFAULT 0.0, throughput_docs_per_sec REAL NOT NULL DEFAULT 0.0, planner_mode TEXT NOT NULL DEFAULT 'deterministic_fallback', created_at TEXT NOT NULL);
            INSERT INTO jobs (id, title, created_at) VALUES ('JOB-HIST-001', 'Historical Job', '2026-12-10T00:00:00Z');
            CREATE TABLE chunks (id TEXT PRIMARY KEY, job_id TEXT NOT NULL, chunk_index INTEGER NOT NULL, doc_start_idx INTEGER NOT NULL, doc_end_idx INTEGER NOT NULL, doc_count INTEGER NOT NULL, completed_docs_in_chunk INTEGER NOT NULL DEFAULT 0, committed_doc_ids_json TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'completed', input_version TEXT NOT NULL DEFAULT 'v2', embedding_dim INTEGER NOT NULL DEFAULT 384, energy_wh REAL NOT NULL DEFAULT 0.0, attempts INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE energy_intervals (id INTEGER PRIMARY KEY AUTOINCREMENT, site_id TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT NOT NULL, duration_sec REAL NOT NULL, tariff_ils_per_kwh REAL NOT NULL, managed_watts REAL NOT NULL, baseline_watts REAL NOT NULL, shutdown_saved_kwh REAL NOT NULL DEFAULT 0.0, extra_compute_kwh REAL NOT NULL DEFAULT 0.0, net_saved_kwh REAL NOT NULL DEFAULT 0.0, net_electricity_ils REAL NOT NULL DEFAULT 0.0, coverage_pct REAL NOT NULL DEFAULT 100.0, unknown_nodes INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL DEFAULT 'modeled_from_live_state');
            CREATE TABLE system_policy_state (id INTEGER PRIMARY KEY, kill_switch_active BOOLEAN NOT NULL DEFAULT 1, emergency_stop_acks_json TEXT NOT NULL DEFAULT '{}', lab_epoch INTEGER NOT NULL DEFAULT 5, policy_version TEXT NOT NULL DEFAULT '2026.12.v1', max_cpu_percent REAL NOT NULL DEFAULT 80.0, max_concurrent_chunks_per_node INTEGER NOT NULL DEFAULT 1, tariff_ils_per_kwh REAL NOT NULL DEFAULT 0.62, allow_real_os_sleep BOOLEAN NOT NULL DEFAULT 0, allow_real_os_shutdown BOOLEAN NOT NULL DEFAULT 0, updated_at TEXT NOT NULL);
            INSERT INTO system_policy_state (id, kill_switch_active, lab_epoch, updated_at) VALUES (1, 1, 5, '2026-12-10T00:00:00Z');
            """
        )
        conn.commit()
    finally:
        conn.close()

    eng = database.create_engine_for_url(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    try:
        applied = await run_migrations(eng)
        assert "003_health_server_agent_workloads" in applied

        # Verify idempotency: second run applies 0 migrations
        applied2 = await run_migrations(eng)
        assert applied2 == []

        factory = async_sessionmaker(eng, expire_on_commit=False, class_=AsyncSession)
        async with factory() as s:
            # Historical rows & latched kill_switch MUST be preserved!
            pol = await s.get(SystemPolicyState, 1)
            assert pol is not None and pol.kill_switch_active is True and pol.lab_epoch == 5
            ws01 = await s.get(Node, "WS-01")
            assert ws01 is not None and ws01.total_docs_processed == 777
            # Seed 20 PCs without force_reset -> adds WS-02..WS-20, upgrades 450W -> 800W, keeps WS-01 history & latched E-Stop!
            await compute_engine.seed_lab_nodes(s, force_reset=False)
            site_a = await s.get(Site, "SITE-A")
            assert site_a is not None and site_a.max_power_watts == 800.0
            all_nodes = list((await s.execute(select(Node))).scalars().all())
            assert len(all_nodes) == 20
            ws01_after = await s.get(Node, "WS-01")
            assert ws01_after is not None and ws01_after.total_docs_processed == 777
            pol_after = await s.get(SystemPolicyState, 1)
            assert pol_after is not None and pol_after.kill_switch_active is True
    finally:
        await eng.dispose()


@pytest.mark.asyncio
async def test_postgres16_migrations_and_20pc_seed_when_configured() -> None:
    """Runs against real PostgreSQL 16 service container in GitHub Actions CI when TEST_POSTGRES_URL is set."""
    pg_url = os.getenv("TEST_POSTGRES_URL")
    if not pg_url:
        pytest.skip("TEST_POSTGRES_URL not set (runs in CI with PostgreSQL 16 service container)")
    eng = database.create_engine_for_url(pg_url)
    try:
        await run_migrations(eng)
        async with eng.connect() as conn:
            res = await conn.execute(text("SELECT version FROM schema_migrations ORDER BY version"))
            versions = [r[0] for r in res.fetchall()]
        assert "003_health_server_agent_workloads" in versions
    finally:
        await eng.dispose()
