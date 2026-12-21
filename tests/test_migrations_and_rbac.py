"""Tests for schema migrations (legacy SQLite backfill), backup/import dry-run, and strict RBAC enforcement."""

from __future__ import annotations

import sqlite3
from collections.abc import AsyncGenerator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app import database
from backend.app.config import settings
from backend.app.engines.compute_engine import compute_engine
from backend.app.engines.policy_engine import policy_engine
from backend.app.main import app
from backend.app.migrations.cli import backup_sqlite_snapshot, import_sqlite_to_target
from backend.app.migrations.runner import get_migration_status, run_migrations
from backend.app.models import Job, Node


@pytest.mark.asyncio
async def test_legacy_sqlite_schema_migration_backfills_unclassified_and_preserves_jobs(tmp_path: Path) -> None:
    """Create a pre-migration bc56869-style SQLite DB, run migrations, verify safe backfill & backup/import."""
    legacy_db = tmp_path / "legacy_bc56869.db"
    conn = sqlite3.connect(str(legacy_db))
    conn.executescript(
        """
        CREATE TABLE nodes (
            node_id VARCHAR(32) PRIMARY KEY,
            display_name_he VARCHAR(120) NOT NULL,
            status VARCHAR(32) NOT NULL,
            initial_state VARCHAR(32) NOT NULL,
            cpu_cores INTEGER NOT NULL,
            ram_gb INTEGER NOT NULL,
            gpu_profile VARCHAR(64),
            idle_watts REAL NOT NULL,
            load_watts REAL NOT NULL,
            sleep_watts REAL NOT NULL,
            efficiency_tier VARCHAR(32) NOT NULL,
            estimated_docs_per_sec REAL NOT NULL,
            efficiency_docs_per_wh REAL NOT NULL,
            is_critical BOOLEAN NOT NULL,
            power_mode_simulated BOOLEAN NOT NULL,
            cpu_percent REAL NOT NULL,
            ram_percent REAL NOT NULL,
            estimated_watts REAL NOT NULL,
            temperature_c REAL NOT NULL,
            active_chunk_id VARCHAR(64),
            active_job_id VARCHAR(64),
            total_docs_processed INTEGER NOT NULL,
            total_energy_wh REAL NOT NULL,
            measured_docs_per_sec REAL,
            connected BOOLEAN NOT NULL,
            last_heartbeat_at DATETIME,
            updated_at DATETIME NOT NULL
        );
        CREATE TABLE jobs (
            id VARCHAR(64) PRIMARY KEY,
            title VARCHAR(160) NOT NULL,
            goal_text_he TEXT NOT NULL,
            task_type VARCHAR(64) NOT NULL,
            status VARCHAR(32) NOT NULL,
            priority VARCHAR(32) NOT NULL,
            total_docs INTEGER NOT NULL,
            completed_docs INTEGER NOT NULL,
            total_chunks INTEGER NOT NULL,
            completed_chunks INTEGER NOT NULL,
            deadline_sec INTEGER NOT NULL,
            power_cap_watts REAL,
            assigned_node_ids_json TEXT NOT NULL,
            disruptions_handled INTEGER NOT NULL,
            preemptions_count INTEGER NOT NULL,
            last_preemption_ms REAL,
            human_interventions INTEGER NOT NULL,
            energy_consumed_wh REAL NOT NULL,
            baseline_energy_wh REAL NOT NULL,
            energy_saved_wh REAL NOT NULL,
            cost_ils REAL NOT NULL,
            savings_ils REAL NOT NULL,
            throughput_docs_per_sec REAL NOT NULL,
            planner_mode VARCHAR(64) NOT NULL,
            created_at DATETIME NOT NULL,
            started_at DATETIME,
            completed_at DATETIME
        );
        INSERT INTO nodes VALUES (
            'WS-LEGACY-01','עמדה ישנה','available','available',8,16,NULL,30,90,3,'high',10,400,0,1,5,20,30,35,NULL,NULL,100,1.5,10,1,'2026-01-01 00:00:00','2026-01-01 00:00:00'
        );
        INSERT INTO nodes VALUES (
            'WS-07','עמדת שו"ב 07','user_active','user_active',8,32,NULL,40,110,4,'critical',12,350,1,1,20,40,55,40,NULL,NULL,0,0,NULL,1,'2026-01-01 00:00:00','2026-01-01 00:00:00'
        );
        INSERT INTO jobs VALUES (
            'JOB-OLD-001','משימה ישנה','מטרה ישנה','rag_embeddings','completed','normal',500,500,34,34,90,NULL,'["WS-LEGACY-01"]',0,0,NULL,0,2.5,5.0,2.5,0.001,0.001,25.0,'deterministic_fallback','2026-01-01 00:00:00','2026-01-01 00:00:00','2026-01-01 00:00:20'
        );
        """
    )
    conn.commit()
    conn.close()

    # 1. Consistent backup snapshot
    bak_path = tmp_path / "backups" / "consistent.db"
    bak_res = backup_sqlite_snapshot(legacy_db, bak_path)
    assert bak_res["ok"] is True
    assert bak_res["integrity_check"] == "ok"

    # 2. Apply migrations to backup copy
    eng = database.create_engine_for_url(f"sqlite+aiosqlite:///{bak_path.as_posix()}")
    applied = await run_migrations(eng)
    assert "002_two_site_policy_and_accounting" in applied
    status = await get_migration_status(eng)
    assert len(status) >= 2

    factory = async_sessionmaker(eng, expire_on_commit=False, class_=AsyncSession)
    async with factory() as session:
        # Uncertain non-critical legacy node MUST be backfilled to `unclassified` (never upgraded!)
        n1 = await session.get(Node, "WS-LEGACY-01")
        n7 = await session.get(Node, "WS-07")
        j1 = await session.get(Job, "JOB-OLD-001")
        assert n1 is not None and n1.policy_group == "unclassified"
        assert n7 is not None and n7.policy_group == "protected"
        assert j1 is not None and j1.accounting_version == "legacy_v1" and j1.completed_docs == 500
    await eng.dispose()

    # 3. Dry-run and applied import verification into fresh target database
    target_db = tmp_path / "target_copy.db"
    target_url = f"sqlite+aiosqlite:///{target_db.as_posix()}"
    dry = await import_sqlite_to_target(sqlite_path=bak_path, target_url=target_url, dry_run=True)
    assert dry["ok"] is True and dry["verified"] is True and dry["source_counts"]["jobs"] == 1
    assert not target_db.exists()

    applied_imp = await import_sqlite_to_target(sqlite_path=bak_path, target_url=target_url, dry_run=False)
    assert applied_imp["ok"] is True and applied_imp["verified"] is True
    assert applied_imp["target_counts"]["jobs"] == 1
    assert applied_imp["target_counts"]["nodes"] == 2


@pytest_asyncio.fixture
async def rbac_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[httpx.AsyncClient, None]:
    monkeypatch.setattr(settings, "auth_mode", "enforced")
    monkeypatch.setattr(settings, "viewer_password", "pw-viewer")
    monkeypatch.setattr(settings, "operator_password", "pw-operator")
    monkeypatch.setattr(settings, "admin_password", "pw-admin")
    monkeypatch.setattr(settings, "gateway_tokens_json", '{"SITE-A":"gw-tok-a","SITE-B":"gw-tok-b"}')
    monkeypatch.setattr(settings, "endpoint_token", "ep-tok-secret")
    monkeypatch.setattr(settings, "lab_injectors_enabled", True)

    db_file = tmp_path / "rbac.db"
    eng = database.create_engine_for_url(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    await database.init_db(eng)
    factory = async_sessionmaker(eng, expire_on_commit=False, class_=AsyncSession)

    async def _override() -> AsyncGenerator[AsyncSession, None]:
        async with factory() as s:
            yield s

    async with factory() as s:
        await policy_engine.get_state(s)
        await compute_engine.seed_lab_nodes(s, force_reset=True)

    app.dependency_overrides[database.get_db] = _override
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
        yield client
    app.dependency_overrides.clear()
    await eng.dispose()


@pytest.mark.asyncio
async def test_rbac_role_matrix_and_machine_identity_separation(rbac_client: httpx.AsyncClient) -> None:
    # Bad login fails 401
    bad = await rbac_client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
    assert bad.status_code == 401

    v_tok = (await rbac_client.post("/api/auth/login", json={"username": "viewer", "password": "pw-viewer"})).json()[
        "access_token"
    ]
    o_tok = (
        await rbac_client.post("/api/auth/login", json={"username": "operator", "password": "pw-operator"})
    ).json()["access_token"]
    a_tok = (await rbac_client.post("/api/auth/login", json={"username": "admin", "password": "pw-admin"})).json()[
        "access_token"
    ]

    v_hdr = {"Authorization": f"Bearer {v_tok}"}
    o_hdr = {"Authorization": f"Bearer {o_tok}"}
    a_hdr = {"Authorization": f"Bearer {a_tok}"}
    ep_hdr = {"Authorization": "Bearer ep-tok-secret"}

    # Viewer can read /api/state and /api/energy/simulate, CANNOT submit jobs or trigger kill switch or edit policy
    assert (await rbac_client.get("/api/state", headers=v_hdr)).status_code == 200
    assert (await rbac_client.post("/api/energy/simulate", json={}, headers=v_hdr)).status_code == 200
    assert (
        await rbac_client.post("/api/agent/goal", json={"goal_text_he": "עבד 30 מסמכים"}, headers=v_hdr)
    ).status_code == 403
    assert (await rbac_client.post("/api/policy/kill-switch", json={"active": True}, headers=v_hdr)).status_code == 403
    assert (
        await rbac_client.put("/api/policy/settings", json={"tariff_ils_per_kwh": 0.70}, headers=v_hdr)
    ).status_code == 403

    # Operator CAN activate kill switch, CANNOT edit policy or release kill switch
    assert (
        await rbac_client.put("/api/policy/settings", json={"tariff_ils_per_kwh": 0.70}, headers=o_hdr)
    ).status_code == 403
    assert (await rbac_client.post("/api/policy/kill-switch", json={"active": True}, headers=o_hdr)).status_code == 200
    assert (
        await rbac_client.post(
            "/api/policy/kill-switch",
            json={"active": False, "admin_username": "admin", "admin_password": "pw-admin"},
            headers=o_hdr,
        )
    ).status_code == 403

    # Endpoint/Gateway machine tokens CANNOT access user dashboard/admin endpoints!
    assert (await rbac_client.get("/api/state", headers=ep_hdr)).status_code == 401
    assert (
        await rbac_client.put("/api/policy/settings", json={"tariff_ils_per_kwh": 0.70}, headers=ep_hdr)
    ).status_code == 401

    # Admin CAN release with fresh re-auth and update tariff
    assert (
        await rbac_client.post(
            "/api/policy/kill-switch",
            json={"active": False, "admin_username": "admin", "admin_password": "pw-admin"},
            headers=a_hdr,
        )
    ).status_code == 200
    assert (
        await rbac_client.put("/api/policy/settings", json={"tariff_ils_per_kwh": 0.75}, headers=a_hdr)
    ).status_code == 200
    assert (await rbac_client.post("/api/auth/logout", headers=a_hdr)).status_code == 200
