"""Idempotent versioned schema migration runner supporting SQLite and PostgreSQL.

Safely upgrades legacy `bc56869` and `43a45ea` databases without dropping tables,
losing historical jobs, or resetting the emergency-stop latch:
- 001_baseline_schema: Baseline ComputeGrid tables
- 002_two_site_policy_and_accounting: Two-site topology, offers, leases, doc results, energy intervals & outbox
- 003_health_server_agent_workloads: 20-PC tiers/cohorts, 8-check health & maintenance incidents,
  agent-confirmed lab commands, sustained site partitions, relayed gateway metrics,
  multi-workload job-scoped inputs/outputs, and Server Agent demands/heartbeats.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

from backend.app.database import Base

logger = logging.getLogger("computegrid.migrations")

# (table_name, column_name, sql_type_default_sqlite, sql_type_default_pg)
COLUMN_MIGRATIONS_002: list[tuple[str, str, str, str]] = [
    # nodes
    ("nodes", "site_id", "VARCHAR(32) NOT NULL DEFAULT 'SITE-LOCAL'", "VARCHAR(32) NOT NULL DEFAULT 'SITE-LOCAL'"),
    (
        "nodes",
        "policy_group",
        "VARCHAR(32) NOT NULL DEFAULT 'unclassified'",
        "VARCHAR(32) NOT NULL DEFAULT 'unclassified'",
    ),
    ("nodes", "org_role", "VARCHAR(64) NOT NULL DEFAULT 'unknown'", "VARCHAR(64) NOT NULL DEFAULT 'unknown'"),
    ("nodes", "hardware_class", "VARCHAR(32) NOT NULL DEFAULT 'unknown'", "VARCHAR(32) NOT NULL DEFAULT 'unknown'"),
    ("nodes", "presence_state", "VARCHAR(32) NOT NULL DEFAULT 'unknown'", "VARCHAR(32) NOT NULL DEFAULT 'unknown'"),
    (
        "nodes",
        "connection_state",
        "VARCHAR(32) NOT NULL DEFAULT 'disconnected'",
        "VARCHAR(32) NOT NULL DEFAULT 'disconnected'",
    ),
    ("nodes", "power_state", "VARCHAR(32) NOT NULL DEFAULT 'on'", "VARCHAR(32) NOT NULL DEFAULT 'on'"),
    ("nodes", "execution_state", "VARCHAR(32) NOT NULL DEFAULT 'idle'", "VARCHAR(32) NOT NULL DEFAULT 'idle'"),
    ("nodes", "protection_reason", "VARCHAR(128)", "VARCHAR(128)"),
    (
        "nodes",
        "policy_version",
        "VARCHAR(64) NOT NULL DEFAULT 'legacy-lab-v1'",
        "VARCHAR(64) NOT NULL DEFAULT 'legacy-lab-v1'",
    ),
    ("nodes", "boot_session_id", "VARCHAR(64)", "VARCHAR(64)"),
    ("nodes", "last_seq", "INTEGER NOT NULL DEFAULT 0", "INTEGER NOT NULL DEFAULT 0"),
    ("nodes", "enforceable_cpu_cores", "FLOAT NOT NULL DEFAULT 2.0", "DOUBLE PRECISION NOT NULL DEFAULT 2.0"),
    ("nodes", "enforceable_ram_gb", "FLOAT NOT NULL DEFAULT 4.0", "DOUBLE PRECISION NOT NULL DEFAULT 4.0"),
    ("nodes", "modeled_gpu_label", "VARCHAR(160)", "VARCHAR(160)"),
    ("nodes", "verified_gpu_count", "INTEGER NOT NULL DEFAULT 0", "INTEGER NOT NULL DEFAULT 0"),
    (
        "nodes",
        "telemetry_source",
        "VARCHAR(32) NOT NULL DEFAULT 'fixture_modeled'",
        "VARCHAR(32) NOT NULL DEFAULT 'fixture_modeled'",
    ),
    ("nodes", "offer_active", "BOOLEAN NOT NULL DEFAULT 0", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("nodes", "offer_id", "VARCHAR(64)", "VARCHAR(64)"),
    ("nodes", "offer_expires_at", "DATETIME", "TIMESTAMPTZ"),
    ("nodes", "offered_cpu_cores", "FLOAT NOT NULL DEFAULT 0.0", "DOUBLE PRECISION NOT NULL DEFAULT 0.0"),
    ("nodes", "offered_ram_gb", "FLOAT NOT NULL DEFAULT 0.0", "DOUBLE PRECISION NOT NULL DEFAULT 0.0"),
    ("nodes", "cooldown_until", "DATETIME", "TIMESTAMPTZ"),
    (
        "nodes",
        "schedule_confidence_band",
        "VARCHAR(32) NOT NULL DEFAULT 'insufficient'",
        "VARCHAR(32) NOT NULL DEFAULT 'insufficient'",
    ),
    ("nodes", "forecast_window_json", "TEXT", "TEXT"),
    ("nodes", "local_override_state", "VARCHAR(64)", "VARCHAR(64)"),
    ("nodes", "last_decision_code", "VARCHAR(64)", "VARCHAR(64)"),
    ("nodes", "last_decision_reason_he", "TEXT", "TEXT"),
    ("nodes", "shutdown_warning_he", "TEXT", "TEXT"),
    ("nodes", "off_watts", "FLOAT NOT NULL DEFAULT 2.0", "DOUBLE PRECISION NOT NULL DEFAULT 2.0"),
    # jobs
    ("jobs", "allowed_sites_json", "TEXT NOT NULL DEFAULT '[]'", "TEXT NOT NULL DEFAULT '[]'"),
    ("jobs", "selected_sites_json", "TEXT NOT NULL DEFAULT '[]'", "TEXT NOT NULL DEFAULT '[]'"),
    (
        "jobs",
        "data_locality_mode",
        "VARCHAR(32) NOT NULL DEFAULT 'any_eligible_site'",
        "VARCHAR(32) NOT NULL DEFAULT 'any_eligible_site'",
    ),
    ("jobs", "waiting_reason_code", "VARCHAR(64)", "VARCHAR(64)"),
    ("jobs", "waiting_reason_he", "TEXT", "TEXT"),
    ("jobs", "retry_count", "INTEGER NOT NULL DEFAULT 0", "INTEGER NOT NULL DEFAULT 0"),
    ("jobs", "repeated_docs_count", "INTEGER NOT NULL DEFAULT 0", "INTEGER NOT NULL DEFAULT 0"),
    ("jobs", "transfer_count", "INTEGER NOT NULL DEFAULT 0", "INTEGER NOT NULL DEFAULT 0"),
    (
        "jobs",
        "accounting_version",
        "VARCHAR(32) NOT NULL DEFAULT 'legacy_v1'",
        "VARCHAR(32) NOT NULL DEFAULT 'legacy_v1'",
    ),
    ("jobs", "scenario_snapshot_json", "TEXT", "TEXT"),
    # chunks
    ("chunks", "committed_doc_ids_json", "TEXT NOT NULL DEFAULT '[]'", "TEXT NOT NULL DEFAULT '[]'"),
    ("chunks", "assigned_site_id", "VARCHAR(32)", "VARCHAR(32)"),
    ("chunks", "current_attempt_id", "VARCHAR(64)", "VARCHAR(64)"),
    ("chunks", "lease_id", "VARCHAR(64)", "VARCHAR(64)"),
    ("chunks", "lease_expires_at", "DATETIME", "TIMESTAMPTZ"),
    ("chunks", "input_version", "VARCHAR(32) NOT NULL DEFAULT 'v1'", "VARCHAR(32) NOT NULL DEFAULT 'v1'"),
    # agent_logs
    ("agent_logs", "site_id", "VARCHAR(32)", "VARCHAR(32)"),
    ("agent_logs", "node_id", "VARCHAR(32)", "VARCHAR(32)"),
    (
        "agent_logs",
        "actor",
        "VARCHAR(64) NOT NULL DEFAULT 'ai_orchestrator'",
        "VARCHAR(64) NOT NULL DEFAULT 'ai_orchestrator'",
    ),
    ("agent_logs", "actor_role", "VARCHAR(32) NOT NULL DEFAULT 'system'", "VARCHAR(32) NOT NULL DEFAULT 'system'"),
    ("agent_logs", "reason_code", "VARCHAR(64)", "VARCHAR(64)"),
    ("agent_logs", "sequence_no", "INTEGER NOT NULL DEFAULT 0", "INTEGER NOT NULL DEFAULT 0"),
    # policy_audits
    ("policy_audits", "actor_role", "VARCHAR(32) NOT NULL DEFAULT 'system'", "VARCHAR(32) NOT NULL DEFAULT 'system'"),
    ("policy_audits", "site_id", "VARCHAR(32)", "VARCHAR(32)"),
    ("policy_audits", "job_id", "VARCHAR(64)", "VARCHAR(64)"),
    # energy_snapshots
    ("energy_snapshots", "site_id", "VARCHAR(32) NOT NULL DEFAULT 'ALL'", "VARCHAR(32) NOT NULL DEFAULT 'ALL'"),
    ("energy_snapshots", "protected_nodes", "INTEGER NOT NULL DEFAULT 0", "INTEGER NOT NULL DEFAULT 0"),
    ("energy_snapshots", "coverage_pct", "FLOAT NOT NULL DEFAULT 100.0", "DOUBLE PRECISION NOT NULL DEFAULT 100.0"),
    ("energy_snapshots", "unknown_nodes", "INTEGER NOT NULL DEFAULT 0", "INTEGER NOT NULL DEFAULT 0"),
    (
        "energy_snapshots",
        "source",
        "VARCHAR(32) NOT NULL DEFAULT 'modeled_from_live_state'",
        "VARCHAR(32) NOT NULL DEFAULT 'modeled_from_live_state'",
    ),
    # system_policy_state
    ("system_policy_state", "kill_switch_latched_at", "DATETIME", "TIMESTAMPTZ"),
    ("system_policy_state", "kill_switch_latched_by", "VARCHAR(64)", "VARCHAR(64)"),
    ("system_policy_state", "emergency_stop_acks_json", "TEXT NOT NULL DEFAULT '{}'", "TEXT NOT NULL DEFAULT '{}'"),
    ("system_policy_state", "lab_epoch", "INTEGER NOT NULL DEFAULT 1", "INTEGER NOT NULL DEFAULT 1"),
    (
        "system_policy_state",
        "policy_version",
        "VARCHAR(64) NOT NULL DEFAULT '2026.12.v1'",
        "VARCHAR(64) NOT NULL DEFAULT '2026.12.v1'",
    ),
    ("system_policy_state", "allow_real_os_shutdown", "BOOLEAN NOT NULL DEFAULT 0", "BOOLEAN NOT NULL DEFAULT FALSE"),
]

COLUMN_MIGRATIONS_003: list[tuple[str, str, str, str]] = [
    # sites
    ("sites", "last_gateway_seq", "INTEGER NOT NULL DEFAULT 0", "INTEGER NOT NULL DEFAULT 0"),
    ("sites", "lab_partitioned", "BOOLEAN NOT NULL DEFAULT 0", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("sites", "lab_partition_until", "DATETIME", "TIMESTAMPTZ"),
    ("sites", "lab_partition_reason", "TEXT", "TEXT"),
    ("sites", "gateway_metrics_json", "TEXT", "TEXT"),
    # nodes
    ("nodes", "performance_tier", "VARCHAR(32) NOT NULL DEFAULT 'unknown'", "VARCHAR(32) NOT NULL DEFAULT 'unknown'"),
    (
        "nodes",
        "initial_cohort",
        "VARCHAR(32) NOT NULL DEFAULT 'unclassified'",
        "VARCHAR(32) NOT NULL DEFAULT 'unclassified'",
    ),
    ("nodes", "operational_state", "VARCHAR(32) NOT NULL DEFAULT 'unknown'", "VARCHAR(32) NOT NULL DEFAULT 'unknown'"),
    ("nodes", "energy_saving_substate", "VARCHAR(32) NOT NULL DEFAULT 'none'", "VARCHAR(32) NOT NULL DEFAULT 'none'"),
    ("nodes", "health_status", "VARCHAR(32) NOT NULL DEFAULT 'unknown'", "VARCHAR(32) NOT NULL DEFAULT 'unknown'"),
    ("nodes", "health_summary_json", "TEXT", "TEXT"),
    ("nodes", "hardware_inventory_json", "TEXT", "TEXT"),
    ("nodes", "directory_context_json", "TEXT", "TEXT"),
    ("nodes", "data_clearance", "VARCHAR(32) NOT NULL DEFAULT 'internal'", "VARCHAR(32) NOT NULL DEFAULT 'internal'"),
    ("nodes", "scratch_free_gb", "FLOAT NOT NULL DEFAULT 10.0", "DOUBLE PRECISION NOT NULL DEFAULT 10.0"),
    ("nodes", "network_speed_mbps", "FLOAT NOT NULL DEFAULT 100.0", "DOUBLE PRECISION NOT NULL DEFAULT 100.0"),
    (
        "nodes",
        "supported_executors_json",
        "TEXT NOT NULL DEFAULT '[\"rag_embeddings\"]'",
        "TEXT NOT NULL DEFAULT '[\"rag_embeddings\"]'",
    ),
    ("nodes", "active_faults_count", "INTEGER NOT NULL DEFAULT 0", "INTEGER NOT NULL DEFAULT 0"),
    ("nodes", "last_retest_at", "DATETIME", "TIMESTAMPTZ"),
    # jobs
    ("jobs", "executor_version", "VARCHAR(32) NOT NULL DEFAULT 'v2.0'", "VARCHAR(32) NOT NULL DEFAULT 'v2.0'"),
    ("jobs", "explicit_node_ids_json", "TEXT NOT NULL DEFAULT '[]'", "TEXT NOT NULL DEFAULT '[]'"),
    ("jobs", "data_label", "VARCHAR(32) NOT NULL DEFAULT 'internal'", "VARCHAR(32) NOT NULL DEFAULT 'internal'"),
    ("jobs", "source_agent_id", "VARCHAR(64)", "VARCHAR(64)"),
    ("jobs", "external_job_id", "VARCHAR(128)", "VARCHAR(128)"),
    ("jobs", "demand_id", "VARCHAR(64)", "VARCHAR(64)"),
    ("jobs", "required_cpu_cores", "FLOAT NOT NULL DEFAULT 0.5", "DOUBLE PRECISION NOT NULL DEFAULT 0.5"),
    ("jobs", "required_ram_gb", "FLOAT NOT NULL DEFAULT 0.5", "DOUBLE PRECISION NOT NULL DEFAULT 0.5"),
    ("jobs", "required_gpu_count", "INTEGER NOT NULL DEFAULT 0", "INTEGER NOT NULL DEFAULT 0"),
    ("jobs", "required_scratch_gb", "FLOAT NOT NULL DEFAULT 0.1", "DOUBLE PRECISION NOT NULL DEFAULT 0.1"),
    ("jobs", "required_bandwidth_mbps", "FLOAT NOT NULL DEFAULT 1.0", "DOUBLE PRECISION NOT NULL DEFAULT 1.0"),
    ("jobs", "unit_label", "VARCHAR(32) NOT NULL DEFAULT 'docs'", "VARCHAR(32) NOT NULL DEFAULT 'docs'"),
    ("jobs", "input_digest", "VARCHAR(64)", "VARCHAR(64)"),
    ("jobs", "result_digest", "VARCHAR(64)", "VARCHAR(64)"),
    (
        "jobs",
        "retention_policy",
        "VARCHAR(64) NOT NULL DEFAULT 'delete_after_ack'",
        "VARCHAR(64) NOT NULL DEFAULT 'delete_after_ack'",
    ),
    # chunks
    ("chunks", "item_ids_json", "TEXT NOT NULL DEFAULT '[]'", "TEXT NOT NULL DEFAULT '[]'"),
    ("chunks", "reconcile_until", "DATETIME", "TIMESTAMPTZ"),
    ("chunks", "input_released_at", "DATETIME", "TIMESTAMPTZ"),
    # energy_intervals
    ("energy_intervals", "displaced_server_kwh", "FLOAT NOT NULL DEFAULT 0.0", "DOUBLE PRECISION NOT NULL DEFAULT 0.0"),
    (
        "energy_intervals",
        "incremental_infra_kwh",
        "FLOAT NOT NULL DEFAULT 0.0",
        "DOUBLE PRECISION NOT NULL DEFAULT 0.0",
    ),
    # defensive back-compat on system_policy_state for legacy upgraded DBs
    ("system_policy_state", "kill_switch_latched_at", "DATETIME", "TIMESTAMPTZ"),
    ("system_policy_state", "kill_switch_latched_by", "VARCHAR(64)", "VARCHAR(64)"),
    ("system_policy_state", "max_cluster_power_watts", "FLOAT", "DOUBLE PRECISION"),
]


def _apply_column_batch(conn: Connection, migrations: list[tuple[str, str, str, str]], is_pg: bool) -> None:
    inspector = inspect(conn)
    table_names = set(inspector.get_table_names())
    cols_cache: dict[str, set[str]] = {}
    for tbl, col, sqlite_def, pg_def in migrations:
        if tbl not in table_names:
            continue
        if tbl not in cols_cache:
            cols_cache[tbl] = {c["name"] for c in inspector.get_columns(tbl)}
        if col not in cols_cache[tbl]:
            col_def = pg_def if is_pg else sqlite_def
            conn.execute(text(f"ALTER TABLE {tbl} ADD COLUMN {col} {col_def}"))  # noqa: S608
            cols_cache[tbl].add(col)


def _apply_sync_migrations(conn: Connection) -> list[str]:
    from backend.app import models  # noqa: F401

    is_pg = conn.dialect.name.startswith("postgres")
    if is_pg:
        # Serialize concurrent startup + CLI upgrade calls cleanly inside PostgreSQL
        conn.execute(text("SELECT pg_advisory_xact_lock(70422026)"))

    inspector = inspect(conn)
    existing_tables = set(inspector.get_table_names())

    # 1. Create any missing tables first (including schema_migrations and new v2/v3 tables)
    Base.metadata.create_all(bind=conn)

    applied: set[str] = set()
    rows = conn.execute(text("SELECT version FROM schema_migrations")).fetchall()
    for r in rows:
        applied.add(str(r[0]))

    newly_applied: list[str] = []

    if "001_baseline_schema" not in applied:
        conn.execute(
            text("INSERT INTO schema_migrations (version, description, applied_at) VALUES (:v, :d, :t)"),
            {
                "v": "001_baseline_schema",
                "d": "Baseline ComputeGrid tables (bc56869 compatible)",
                "t": datetime.now(UTC),
            },
        )
        newly_applied.append("001_baseline_schema")

    if "002_two_site_policy_and_accounting" not in applied:
        _apply_column_batch(conn, COLUMN_MIGRATIONS_002, is_pg)

        # Safe backfill on upgraded legacy databases:
        # - Critical nodes -> protected; uncertain nodes -> unclassified (restricted no-action)
        # - Historical jobs -> accounting_version='legacy_v1'
        if "nodes" in existing_tables:
            conn.execute(
                text(
                    "UPDATE nodes SET policy_group = 'protected', protection_reason = 'CRITICAL_OPERATIONS' "
                    "WHERE is_critical = :t AND policy_group = 'unclassified'"
                ),
                {"t": True},
            )
            conn.execute(
                text("UPDATE nodes SET gpu_profile = NULL, verified_gpu_count = 0 WHERE verified_gpu_count = 0")
            )
        if "jobs" in existing_tables:
            conn.execute(text("UPDATE jobs SET accounting_version = 'legacy_v1' WHERE accounting_version IS NULL"))

        conn.execute(
            text("INSERT INTO schema_migrations (version, description, applied_at) VALUES (:v, :d, :t)"),
            {
                "v": "002_two_site_policy_and_accounting",
                "d": "Add two-site topology, endpoint policy axes, offers, leases, doc results, energy intervals & outbox",
                "t": datetime.now(UTC),
            },
        )
        newly_applied.append("002_two_site_policy_and_accounting")

    if "003_health_server_agent_workloads" not in applied:
        _apply_column_batch(conn, COLUMN_MIGRATIONS_003, is_pg)

        # Safe backfill of performance_tier and operational_state without erasing historical data or E-Stop latch!
        if "nodes" in existing_tables:
            conn.execute(
                text(
                    "UPDATE nodes SET performance_tier = 'strong' "
                    "WHERE cpu_cores >= 8 AND ram_gb >= 16 AND performance_tier = 'unknown'"
                )
            )
            conn.execute(
                text(
                    "UPDATE nodes SET performance_tier = 'medium' "
                    "WHERE cpu_cores >= 6 AND cpu_cores < 8 AND ram_gb >= 16 AND performance_tier = 'unknown'"
                )
            )
            conn.execute(
                text(
                    "UPDATE nodes SET performance_tier = 'weak' "
                    "WHERE cpu_cores <= 4 AND ram_gb <= 8 AND performance_tier = 'unknown'"
                )
            )
            conn.execute(
                text(
                    "UPDATE nodes SET operational_state = 'protected' "
                    "WHERE (policy_group = 'protected' OR is_critical = :t) AND operational_state = 'unknown'"
                ),
                {"t": True},
            )

        conn.execute(
            text("INSERT INTO schema_migrations (version, description, applied_at) VALUES (:v, :d, :t)"),
            {
                "v": "003_health_server_agent_workloads",
                "d": "Add 20-PC tiers/cohorts, 8-check health & maintenance incidents, lab command acks, sustained partitions, multi-workload IO & Server Agent tables",
                "t": datetime.now(UTC),
            },
        )
        newly_applied.append("003_health_server_agent_workloads")

    return newly_applied


async def run_migrations(target_engine: AsyncEngine) -> list[str]:
    """Run all pending migrations transactionally."""
    async with target_engine.begin() as conn:
        applied = await conn.run_sync(_apply_sync_migrations)
    if applied:
        logger.info("Applied database migrations: %s", ", ".join(applied))
    return applied


async def get_migration_status(target_engine: AsyncEngine) -> list[dict[str, str]]:
    async with target_engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT version, description, applied_at FROM schema_migrations ORDER BY version")
        )
        return [{"version": str(r[0]), "description": str(r[1]), "applied_at": str(r[2])} for r in rows.fetchall()]
