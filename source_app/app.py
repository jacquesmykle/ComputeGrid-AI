"""Isolated synthetic enterprise source application with durable SQLite queue & idempotent result receipt.

Runs as an isolated container (`cg-source-app`) on the Master VM representing a data-center application
server. Never touches host credentials, Docker socket, or unrelated system processes.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psutil
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from source_app.generators import compute_items_digest, generate_workload_items, verify_delivered_results

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("computegrid.source_app")


def utcnow_iso() -> str:
    return datetime.now(UTC).isoformat()


class EnqueueSourceJobRequest(BaseModel):
    external_job_id: str | None = None
    title: str = "משימת שרת ארגוני"
    source_app_id: str = "DC-APP-01"
    task_type: str = "rag_embeddings"
    item_count: int = Field(default=30, ge=1, le=2000)
    data_label: str = "internal"  # public | internal | confidential | restricted
    permitted_sites: list[str] | None = None
    priority: str = "normal"
    deadline_sec: int = Field(default=120, ge=10, le=3600)
    required_cpu_cores: float = 0.5
    required_ram_gb: float = 0.5
    required_gpu_count: int = 0
    required_scratch_gb: float = 0.1
    required_bandwidth_mbps: float = 1.0
    retention_policy: str = "delete_after_ack"
    seed: int = 2026
    items: list[dict[str, Any]] | None = None


class SourceStatusUpdateRequest(BaseModel):
    status: str
    decision: str | None = None
    decision_reason_code: str | None = None
    decision_reason_he: str | None = None
    demand_id: str | None = None
    master_job_id: str | None = None


class SourceDeliverResultsRequest(BaseModel):
    delivery_idempotency_key: str
    demand_id: str
    master_job_id: str | None = None
    result_digest: str
    outputs: list[dict[str, Any]]


class SourceAppStore:
    """Durable SQLite store for source application jobs, novel input items, and idempotent result integration."""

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
                CREATE TABLE IF NOT EXISTS source_jobs (
                    external_job_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    source_app_id TEXT NOT NULL,
                    task_type TEXT NOT NULL,
                    item_count INTEGER NOT NULL,
                    input_version TEXT NOT NULL,
                    input_digest TEXT NOT NULL,
                    data_label TEXT NOT NULL,
                    permitted_sites_json TEXT NOT NULL,
                    priority TEXT NOT NULL,
                    deadline_sec INTEGER NOT NULL,
                    required_cpu_cores REAL NOT NULL,
                    required_ram_gb REAL NOT NULL,
                    required_gpu_count INTEGER NOT NULL,
                    required_scratch_gb REAL NOT NULL,
                    required_bandwidth_mbps REAL NOT NULL,
                    retention_policy TEXT NOT NULL,
                    status TEXT NOT NULL,
                    decision TEXT,
                    decision_reason_code TEXT,
                    decision_reason_he TEXT,
                    demand_id TEXT,
                    master_job_id TEXT,
                    result_digest TEXT,
                    verification_json TEXT,
                    integration_count INTEGER NOT NULL DEFAULT 0,
                    last_delivery_key TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS source_job_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    external_job_id TEXT NOT NULL,
                    item_index INTEGER NOT NULL,
                    item_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    UNIQUE(external_job_id, item_id)
                );
                CREATE TABLE IF NOT EXISTS source_deliveries (
                    delivery_idempotency_key TEXT PRIMARY KEY,
                    external_job_id TEXT NOT NULL,
                    result_digest TEXT NOT NULL,
                    verified INTEGER NOT NULL,
                    delivered_at TEXT NOT NULL
                );
                """
            )

    def create_job(self, req: EnqueueSourceJobRequest) -> dict[str, Any]:
        nonce = uuid.uuid4().hex[:8].upper()
        ext_id = req.external_job_id or f"EXT-{req.task_type[:6].upper()}-{nonce}"
        items = (
            list(req.items)
            if req.items is not None
            else generate_workload_items(
                task_type=req.task_type,
                item_count=req.item_count,
                run_nonce=nonce,
                seed=req.seed,
            )
        )
        digest = compute_items_digest(items)
        now = utcnow_iso()
        with self._conn() as con:
            con.execute(
                """
                INSERT INTO source_jobs (
                    external_job_id, title, source_app_id, task_type, item_count, input_version, input_digest,
                    data_label, permitted_sites_json, priority, deadline_sec, required_cpu_cores, required_ram_gb,
                    required_gpu_count, required_scratch_gb, required_bandwidth_mbps, retention_policy,
                    status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?)
                """,
                (
                    ext_id,
                    req.title,
                    req.source_app_id,
                    req.task_type,
                    len(items),
                    f"v1-{nonce}",
                    digest,
                    req.data_label,
                    json.dumps(req.permitted_sites) if req.permitted_sites is not None else "null",
                    req.priority,
                    req.deadline_sec,
                    req.required_cpu_cores,
                    req.required_ram_gb,
                    req.required_gpu_count,
                    req.required_scratch_gb,
                    req.required_bandwidth_mbps,
                    req.retention_policy,
                    now,
                    now,
                ),
            )
            for idx, item in enumerate(items):
                iid = str(item.get("item_id") or item.get("doc_id") or f"ITEM-{idx + 1:04d}")
                con.execute(
                    "INSERT INTO source_job_items (external_job_id, item_index, item_id, payload_json) VALUES (?, ?, ?, ?)",
                    (ext_id, idx, iid, json.dumps(item, ensure_ascii=False)),
                )
        return self.get_job(ext_id)  # type: ignore[return-value]

    def _row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        raw_sites = d.pop("permitted_sites_json", "null")
        d["permitted_sites"] = json.loads(raw_sites) if raw_sites else None
        raw_ver = d.pop("verification_json", None)
        d["verification"] = json.loads(raw_ver) if raw_ver else None
        return d

    def list_jobs(self, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._conn() as con:
            if status:
                rows = con.execute(
                    "SELECT * FROM source_jobs WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = con.execute("SELECT * FROM source_jobs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
            return [self._row_to_dict(r) for r in rows]

    def get_job(self, external_job_id: str) -> dict[str, Any] | None:
        with self._conn() as con:
            row = con.execute("SELECT * FROM source_jobs WHERE external_job_id = ?", (external_job_id,)).fetchone()
            return self._row_to_dict(row) if row else None

    def get_job_items(self, external_job_id: str) -> list[dict[str, Any]]:
        with self._conn() as con:
            rows = con.execute(
                "SELECT payload_json FROM source_job_items WHERE external_job_id = ? ORDER BY item_index ASC",
                (external_job_id,),
            ).fetchall()
            return [json.loads(r["payload_json"]) for r in rows]

    def update_status(self, external_job_id: str, upd: SourceStatusUpdateRequest) -> dict[str, Any] | None:
        now = utcnow_iso()
        with self._conn() as con:
            row = con.execute("SELECT * FROM source_jobs WHERE external_job_id = ?", (external_job_id,)).fetchone()
            if row is None:
                return None
            con.execute(
                """
                UPDATE source_jobs
                SET status = ?,
                    decision = COALESCE(?, decision),
                    decision_reason_code = COALESCE(?, decision_reason_code),
                    decision_reason_he = COALESCE(?, decision_reason_he),
                    demand_id = COALESCE(?, demand_id),
                    master_job_id = COALESCE(?, master_job_id),
                    updated_at = ?
                WHERE external_job_id = ?
                """,
                (
                    upd.status,
                    upd.decision,
                    upd.decision_reason_code,
                    upd.decision_reason_he,
                    upd.demand_id,
                    upd.master_job_id,
                    now,
                    external_job_id,
                ),
            )
        return self.get_job(external_job_id)

    def deliver_results_idempotent(
        self, external_job_id: str, req: SourceDeliverResultsRequest, model_cache_dir: str | None = None
    ) -> dict[str, Any]:
        """Verify delivered results and commit exactly ONE logical integration even across retries & restarts."""
        now = utcnow_iso()
        with self._conn() as con:
            job_row = con.execute("SELECT * FROM source_jobs WHERE external_job_id = ?", (external_job_id,)).fetchone()
            if job_row is None:
                raise HTTPException(status_code=404, detail="External source job not found")

            # Idempotent retry check: already integrated with same key or already completed!
            existing_deliv = con.execute(
                "SELECT * FROM source_deliveries WHERE delivery_idempotency_key = ?",
                (req.delivery_idempotency_key,),
            ).fetchone()
            if existing_deliv is not None or job_row["integration_count"] >= 1:
                return {
                    "ok": True,
                    "duplicate_delivery_ignored": True,
                    "external_job_id": external_job_id,
                    "integration_count": int(job_row["integration_count"]),
                    "verified": bool(existing_deliv["verified"]) if existing_deliv else True,
                    "result_digest": job_row["result_digest"] or req.result_digest,
                }

        input_items = self.get_job_items(external_job_id)
        verification = verify_delivered_results(
            task_type=str(job_row["task_type"]),
            input_items=input_items,
            delivered_outputs=req.outputs,
            model_cache_dir=model_cache_dir,
        )
        computed_digest = hashlib.sha256(
            json.dumps(
                sorted([str(o.get("output_digest", o.get("vector_checksum", ""))) for o in req.outputs]),
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()[:24]

        with self._conn() as con:
            # Transactional idempotency guard
            again = con.execute(
                "SELECT integration_count, result_digest FROM source_jobs WHERE external_job_id = ?",
                (external_job_id,),
            ).fetchone()
            if again and int(again["integration_count"]) >= 1:
                return {
                    "ok": True,
                    "duplicate_delivery_ignored": True,
                    "external_job_id": external_job_id,
                    "integration_count": int(again["integration_count"]),
                    "verified": bool(verification.get("verified")),
                    "result_digest": again["result_digest"],
                }

            con.execute(
                """
                INSERT OR IGNORE INTO source_deliveries
                (delivery_idempotency_key, external_job_id, result_digest, verified, delivered_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    req.delivery_idempotency_key,
                    external_job_id,
                    req.result_digest or computed_digest,
                    1 if verification.get("verified") else 0,
                    now,
                ),
            )
            new_status = "completed" if verification.get("verified") else "verification_failed"
            con.execute(
                """
                UPDATE source_jobs
                SET status = ?,
                    demand_id = ?,
                    master_job_id = COALESCE(?, master_job_id),
                    result_digest = ?,
                    verification_json = ?,
                    integration_count = integration_count + 1,
                    last_delivery_key = ?,
                    updated_at = ?
                WHERE external_job_id = ?
                """,
                (
                    new_status,
                    req.demand_id,
                    req.master_job_id,
                    req.result_digest or computed_digest,
                    json.dumps(verification, ensure_ascii=False),
                    req.delivery_idempotency_key,
                    now,
                    external_job_id,
                ),
            )
        return {
            "ok": bool(verification.get("verified")),
            "duplicate_delivery_ignored": False,
            "external_job_id": external_job_id,
            "integration_count": 1,
            "verified": bool(verification.get("verified")),
            "verification": verification,
            "result_digest": req.result_digest or computed_digest,
        }

    def queue_metrics(self) -> dict[str, Any]:
        with self._conn() as con:
            rows = con.execute(
                "SELECT created_at FROM source_jobs WHERE status = 'queued' ORDER BY created_at ASC"
            ).fetchall()
            completed = con.execute("SELECT COUNT(*) FROM source_jobs WHERE status = 'completed'").fetchone()[0]
            offloaded = con.execute("SELECT COUNT(*) FROM source_jobs WHERE status = 'offloaded'").fetchone()[0]
        oldest_wait = 0.0
        if rows:
            try:
                first_dt = datetime.fromisoformat(str(rows[0]["created_at"]).replace("Z", "+00:00"))
                oldest_wait = round(max(0.0, (datetime.now(UTC) - first_dt).total_seconds()), 2)
            except Exception:
                oldest_wait = 0.0
        return {
            "queue_depth": len(rows),
            "offloaded_in_flight": int(offloaded),
            "completed_jobs": int(completed),
            "oldest_wait_sec": oldest_wait,
        }


def create_source_app(
    *,
    db_path: Path | None = None,
    source_token: str | None = None,
    model_cache_dir: str | None = None,
) -> FastAPI:
    eff_db = db_path or Path(
        os.getenv("SOURCE_APP_DB_PATH", str(Path(__file__).resolve().parents[1] / "db" / "source_app.db"))
    )
    eff_token = source_token if source_token is not None else os.getenv("SOURCE_APP_TOKEN", "")
    eff_cache = model_cache_dir or os.getenv("MODEL_CACHE_DIR", "/app/models_cache")
    store = SourceAppStore(eff_db)
    started_mono = time.monotonic()

    app = FastAPI(title="ComputeGrid Isolated Synthetic Source Application", version="1.0.0")
    app.state.store = store

    def _check_auth(authorization: str | None) -> None:
        if not eff_token:
            return
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(status_code=401, detail="Source App bearer token required")
        provided = authorization[7:].strip()
        if not hmac.compare_digest(provided, eff_token):
            raise HTTPException(status_code=401, detail="Invalid Source App token")

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        qm = store.queue_metrics()
        return {
            "status": "ok",
            "source_app_id": os.getenv("SOURCE_APP_ID", "DC-APP-01"),
            "uptime_sec": round(time.monotonic() - started_mono, 1),
            **qm,
        }

    @app.get("/api/source/metrics")
    async def source_metrics(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _check_auth(authorization)
        qm = store.queue_metrics()
        vm = psutil.virtual_memory()
        return {
            "source_app_id": os.getenv("SOURCE_APP_ID", "DC-APP-01"),
            "healthy": True,
            "cpu_percent": round(float(psutil.cpu_percent(interval=None)), 1),
            "ram_percent": round(float(vm.percent), 1),
            "verified_gpu_count": 0,
            **qm,
        }

    @app.post("/api/source/jobs")
    async def enqueue_job(
        req: EnqueueSourceJobRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _check_auth(authorization)
        job = store.create_job(req)
        return {"ok": True, "job": job}

    @app.get("/api/source/jobs")
    async def list_jobs(
        status: str | None = None,
        limit: int = 50,
        authorization: str | None = Header(default=None),
    ) -> list[dict[str, Any]]:
        _check_auth(authorization)
        return store.list_jobs(status=status, limit=limit)

    @app.get("/api/source/jobs/{external_job_id}")
    async def get_job(
        external_job_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _check_auth(authorization)
        job = store.get_job(external_job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Source job not found")
        return job

    @app.get("/api/source/jobs/{external_job_id}/items")
    async def get_job_items(
        external_job_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _check_auth(authorization)
        job = store.get_job(external_job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Source job not found")
        items = store.get_job_items(external_job_id)
        return {"external_job_id": external_job_id, "input_version": job["input_version"], "items": items}

    @app.post("/api/source/jobs/{external_job_id}/status")
    async def update_job_status(
        external_job_id: str,
        req: SourceStatusUpdateRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _check_auth(authorization)
        job = store.update_status(external_job_id, req)
        if job is None:
            raise HTTPException(status_code=404, detail="Source job not found")
        return {"ok": True, "job": job}

    @app.post("/api/source/jobs/{external_job_id}/results")
    async def deliver_results(
        external_job_id: str,
        req: SourceDeliverResultsRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _check_auth(authorization)
        return store.deliver_results_idempotent(external_job_id, req, model_cache_dir=eff_cache)

    return app


def main() -> None:
    import uvicorn

    port = int(os.getenv("SOURCE_APP_PORT", "8201"))
    uvicorn.run(create_source_app(), host="0.0.0.0", port=port, log_level="info")


if __name__ == "__main__":
    main()
