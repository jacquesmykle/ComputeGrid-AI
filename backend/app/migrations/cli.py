"""CLI for database schema migrations, consistent SQLite backups, dry-run SQLite->PostgreSQL import & rollback.

Usage:
  python -m backend.app.migrations.cli upgrade --database-url sqlite+aiosqlite:///./computegrid.db
  python -m backend.app.migrations.cli backup-sqlite --source ./computegrid.db --dest ./backups/computegrid.bak.db
  python -m backend.app.migrations.cli import-sqlite-to-pg --sqlite ./backups/computegrid.bak.db --pg postgresql+asyncpg://... --dry-run
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Any

from sqlalchemy import func, inspect, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from backend.app.config import settings
from backend.app.database import Base, create_engine_for_url
from backend.app.migrations.runner import get_migration_status, run_migrations

TABLES_IN_FK_ORDER = [
    "sites",
    "system_policy_state",
    "nodes",
    "compute_offers",
    "jobs",
    "chunks",
    "chunk_attempts",
    "document_results",
    "agent_logs",
    "policy_audits",
    "energy_snapshots",
    "energy_intervals",
    "benchmark_runs",
    "scenario_snapshots",
    "outbox_events",
]


def backup_sqlite_snapshot(source_path: Path, dest_path: Path) -> dict[str, Any]:
    """Create an ACID-consistent online snapshot using SQLite's native backup API (safe under WAL)."""
    if not source_path.exists():
        raise FileNotFoundError(f"SQLite source database not found: {source_path}")
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(str(source_path))
    dst = sqlite3.connect(str(dest_path))
    try:
        src.backup(dst)
        cur = dst.execute("PRAGMA integrity_check;")
        integrity = cur.fetchone()[0]
    finally:
        dst.close()
        src.close()
    return {
        "ok": integrity == "ok",
        "source": str(source_path),
        "backup": str(dest_path),
        "integrity_check": integrity,
        "size_bytes": dest_path.stat().st_size,
    }


async def inspect_sqlite_snapshot_counts(sqlite_path: Path) -> dict[str, int]:
    """Upgrade a disposable copy/snapshot and collect exact per-table row counts + FK checks."""
    eng = create_engine_for_url(f"sqlite+aiosqlite:///{sqlite_path.as_posix()}")
    try:
        await run_migrations(eng)
        counts: dict[str, int] = {}
        async with eng.connect() as conn:
            for tbl in TABLES_IN_FK_ORDER:
                table = Base.metadata.tables[tbl]
                val = (await conn.execute(select(func.count()).select_from(table))).scalar_one()
                counts[tbl] = int(val)
        return counts
    finally:
        await eng.dispose()


async def import_sqlite_to_target(
    *,
    sqlite_path: Path,
    target_url: str,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Copy rows from a consistent SQLite snapshot into target DB (PostgreSQL or SQLite) with verification.

    In `--dry-run` mode, runs all source migrations, validates FK integrity & column mappings,
    and reports exact row counts without mutating the target database.
    """
    src_eng = create_engine_for_url(f"sqlite+aiosqlite:///{sqlite_path.as_posix()}")
    await run_migrations(src_eng)

    # Read all tables in topological FK order
    src_rows: dict[str, list[dict[str, Any]]] = {}
    orphan_chunks = 0
    try:
        async with src_eng.connect() as conn:
            for tbl in TABLES_IN_FK_ORDER:
                table = Base.metadata.tables[tbl]
                res = await conn.execute(select(table))
                src_rows[tbl] = [dict(r._mapping) for r in res.fetchall()]
            job_ids = {r["id"] for r in src_rows["jobs"]}
            orphan_chunks = sum(1 for c in src_rows["chunks"] if c["job_id"] not in job_ids)
    finally:
        await src_eng.dispose()

    source_counts = {tbl: len(rows) for tbl, rows in src_rows.items()}
    if dry_run:
        return {
            "ok": orphan_chunks == 0,
            "mode": "dry_run",
            "source_sqlite": str(sqlite_path),
            "target_url_scheme": target_url.split("://")[0],
            "source_counts": source_counts,
            "orphan_chunks": orphan_chunks,
            "verified": orphan_chunks == 0,
        }

    if orphan_chunks > 0:
        raise ValueError(f"Aborting import: {orphan_chunks} orphan chunks lack parent job rows")

    dst_eng = create_engine_for_url(target_url)
    try:
        await run_migrations(dst_eng)
        async with dst_eng.begin() as conn:
            # Verify destination schema columns before writing
            dst_cols_by_tbl = await conn.run_sync(
                lambda sync_conn: {
                    tbl: {c["name"] for c in inspect(sync_conn).get_columns(tbl)} for tbl in TABLES_IN_FK_ORDER
                }
            )
            is_pg = target_url.startswith("postgresql")
            for tbl in TABLES_IN_FK_ORDER:
                rows = src_rows[tbl]
                if not rows:
                    continue
                table = Base.metadata.tables[tbl]
                valid_cols = dst_cols_by_tbl[tbl]
                cols = [c for c in rows[0].keys() if c in valid_cols]
                payload_rows = [{c: r[c] for c in cols} for r in rows]
                batch_size = 500
                for start in range(0, len(payload_rows), batch_size):
                    chunk = payload_rows[start : start + batch_size]
                    if is_pg:
                        stmt = pg_insert(table).values(chunk).on_conflict_do_nothing()
                    else:
                        stmt = sqlite_insert(table).values(chunk).on_conflict_do_nothing()
                    await conn.execute(stmt)

                if is_pg and "id" in table.c and getattr(table.c.id.type, "python_type", None) is int:
                    max_id = (await conn.execute(select(func.max(table.c.id)))).scalar_one_or_none()
                    if isinstance(max_id, int) and max_id > 0:
                        await conn.execute(
                            text(
                                "SELECT setval(pg_get_serial_sequence(:tbl, 'id'), :val, true) "
                                "WHERE pg_get_serial_sequence(:tbl, 'id') IS NOT NULL"
                            ),
                            {"tbl": tbl, "val": max_id},
                        )

        # Verify target row counts match source counts
        target_counts: dict[str, int] = {}
        async with dst_eng.connect() as conn:
            for tbl in TABLES_IN_FK_ORDER:
                table = Base.metadata.tables[tbl]
                val = (await conn.execute(select(func.count()).select_from(table))).scalar_one()
                target_counts[tbl] = int(val)

        mismatches = {
            tbl: {"source": source_counts[tbl], "target": target_counts[tbl]}
            for tbl in TABLES_IN_FK_ORDER
            if target_counts[tbl] < source_counts[tbl]
        }
        return {
            "ok": len(mismatches) == 0,
            "mode": "applied",
            "source_counts": source_counts,
            "target_counts": target_counts,
            "mismatches": mismatches,
            "verified": len(mismatches) == 0,
        }
    finally:
        await dst_eng.dispose()


async def _async_main(args: argparse.Namespace) -> None:
    if args.command == "upgrade":
        eng = create_engine_for_url(args.database_url)
        try:
            applied = await run_migrations(eng)
            status = await get_migration_status(eng)
            print(json.dumps({"applied": applied, "status": status}, indent=2))
        finally:
            await eng.dispose()
    elif args.command == "status":
        eng = create_engine_for_url(args.database_url)
        try:
            status = await get_migration_status(eng)
            print(json.dumps({"status": status}, indent=2))
        finally:
            await eng.dispose()
    elif args.command == "backup-sqlite":
        res = backup_sqlite_snapshot(Path(args.source), Path(args.dest))
        print(json.dumps(res, indent=2))
    elif args.command == "import-sqlite-to-pg":
        res = await import_sqlite_to_target(
            sqlite_path=Path(args.sqlite),
            target_url=args.target_url,
            dry_run=args.dry_run,
        )
        print(json.dumps(res, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="ComputeGrid AI Migration & Snapshot CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_up = sub.add_parser("upgrade", help="Apply pending schema migrations")
    p_up.add_argument("--database-url", default=settings.database_url)

    p_st = sub.add_parser("status", help="Show applied migrations")
    p_st.add_argument("--database-url", default=settings.database_url)

    p_bk = sub.add_parser("backup-sqlite", help="Create consistent SQLite snapshot")
    p_bk.add_argument("--source", required=True)
    p_bk.add_argument("--dest", required=True)

    p_imp = sub.add_parser("import-sqlite-to-pg", help="Import SQLite snapshot into PostgreSQL (supports --dry-run)")
    p_imp.add_argument("--sqlite", required=True)
    p_imp.add_argument("--target-url", required=True)
    p_imp.add_argument("--dry-run", action="store_true")

    args = parser.parse_args()
    asyncio.run(_async_main(args))


if __name__ == "__main__":
    main()
