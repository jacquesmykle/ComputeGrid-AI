"""Durable SQLite state store for the application-side Server Agent (survives crashes & restarts)."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def utcnow_iso() -> str:
    return datetime.now(UTC).isoformat()


class ServerAgentStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _conn(self):
        con = sqlite3.connect(str(self.db_path), timeout=15.0)
        con.row_factory = sqlite3.Row
        try:
            yield con
            con.commit()
        finally:
            con.close()

    def _init_schema(self) -> None:
        with self._conn() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS tracked_jobs (
                    external_job_id TEXT PRIMARY KEY,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    task_type TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    decision_reason_code TEXT NOT NULL,
                    decision_reason_he TEXT NOT NULL,
                    demand_id TEXT,
                    master_job_id TEXT,
                    state TEXT NOT NULL,
                    delivery_key TEXT,
                    result_digest TEXT,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT,
                    meta_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )

    def get_job(self, external_job_id: str) -> dict[str, Any] | None:
        with self._conn() as con:
            row = con.execute("SELECT * FROM tracked_jobs WHERE external_job_id = ?", (external_job_id,)).fetchone()
            return dict(row) if row else None

    def list_jobs(self, states: list[str] | None = None) -> list[dict[str, Any]]:
        with self._conn() as con:
            if states:
                allowed = set(states)
                rows = con.execute("SELECT * FROM tracked_jobs ORDER BY created_at ASC").fetchall()
                return [dict(r) for r in rows if r["state"] in allowed]
            rows = con.execute("SELECT * FROM tracked_jobs ORDER BY created_at DESC LIMIT 100").fetchall()
            return [dict(r) for r in rows]

    def upsert_job(
        self,
        *,
        external_job_id: str,
        idempotency_key: str,
        task_type: str,
        decision: str,
        decision_reason_code: str,
        decision_reason_he: str,
        state: str,
        demand_id: str | None = None,
        master_job_id: str | None = None,
        delivery_key: str | None = None,
        result_digest: str | None = None,
        last_error: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = utcnow_iso()
        with self._conn() as con:
            existing = con.execute(
                "SELECT * FROM tracked_jobs WHERE external_job_id = ?", (external_job_id,)
            ).fetchone()
            if existing is None:
                con.execute(
                    """
                    INSERT INTO tracked_jobs (
                        external_job_id, idempotency_key, task_type, decision, decision_reason_code,
                        decision_reason_he, demand_id, master_job_id, state, delivery_key, result_digest,
                        last_error, meta_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        external_job_id,
                        idempotency_key,
                        task_type,
                        decision,
                        decision_reason_code,
                        decision_reason_he,
                        demand_id,
                        master_job_id,
                        state,
                        delivery_key,
                        result_digest,
                        last_error,
                        json.dumps(meta or {}, ensure_ascii=False),
                        now,
                        now,
                    ),
                )
            else:
                con.execute(
                    """
                    UPDATE tracked_jobs
                    SET decision = ?,
                        decision_reason_code = ?,
                        decision_reason_he = ?,
                        demand_id = COALESCE(?, demand_id),
                        master_job_id = COALESCE(?, master_job_id),
                        state = ?,
                        delivery_key = COALESCE(?, delivery_key),
                        result_digest = COALESCE(?, result_digest),
                        last_error = ?,
                        retry_count = CASE WHEN ? IS NOT NULL THEN retry_count + 1 ELSE retry_count END,
                        updated_at = ?
                    WHERE external_job_id = ?
                    """,
                    (
                        decision,
                        decision_reason_code,
                        decision_reason_he,
                        demand_id,
                        master_job_id,
                        state,
                        delivery_key,
                        result_digest,
                        last_error,
                        last_error,
                        now,
                        external_job_id,
                    ),
                )
        return self.get_job(external_job_id)  # type: ignore[return-value]
