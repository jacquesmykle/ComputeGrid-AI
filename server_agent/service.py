"""Application-side Server Agent runtime — monitors source queue, submits demands & verifies single logical delivery."""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI

from endpoint_agent.executors import EXECUTOR_CATALOG
from endpoint_agent.transport import build_ssl_context
from server_agent.config import ServerAgentSettings, server_agent_settings
from server_agent.decider import evaluate_offload_decision
from server_agent.store import ServerAgentStore

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("computegrid.server_agent")


class ServerAgentService:
    """Separately runnable application-side Server Agent connecting an approved source app to ComputeGrid Master."""

    def __init__(self, cfg: ServerAgentSettings) -> None:
        self.cfg = cfg
        self.store = ServerAgentStore(Path(cfg.state_db_path))
        self.started_mono = time.monotonic()
        self.last_source_metrics: dict[str, Any] = {}
        self.last_heartbeat_ok: bool = False
        self.last_poll_at: float = 0.0
        self._stop_event = asyncio.Event()
        self._cycle_lock = asyncio.Lock()

    def _master_headers(self) -> dict[str, str]:
        h = {"X-CG-Agent-Id": self.cfg.server_agent_id}
        if self.cfg.server_agent_token:
            h["Authorization"] = f"Bearer {self.cfg.server_agent_token}"
        return h

    def _source_headers(self) -> dict[str, str]:
        h: dict[str, str] = {}
        if self.cfg.source_app_token:
            h["Authorization"] = f"Bearer {self.cfg.source_app_token}"
        return h

    def _create_clients(self) -> tuple[httpx.AsyncClient, httpx.AsyncClient]:
        ssl_ctx = build_ssl_context(
            ca_cert_path=Path(self.cfg.tls_ca_cert) if self.cfg.tls_ca_cert else None,
        )
        verify: Any = ssl_ctx if ssl_ctx is not None else True
        master_client = httpx.AsyncClient(
            base_url=self.cfg.master_url.rstrip("/"),
            headers=self._master_headers(),
            verify=verify,
            timeout=20.0,
        )
        source_client = httpx.AsyncClient(
            base_url=self.cfg.source_app_url.rstrip("/"),
            headers=self._source_headers(),
            timeout=20.0,
        )
        return master_client, source_client

    async def poll_once(
        self,
        master_client: httpx.AsyncClient,
        source_client: httpx.AsyncClient,
    ) -> dict[str, Any]:
        """Run one deterministic discovery -> offload -> poll -> idempotent delivery -> ACK cycle."""
        async with self._cycle_lock:
            self.last_poll_at = time.monotonic()
            summary = {"discovered": 0, "offloaded": 0, "delivered": 0, "acked": 0, "errors": 0}

            # 1. Monitor authorized source application health & queue metrics
            try:
                m_resp = await source_client.get("/api/source/metrics")
                if m_resp.status_code == 200:
                    self.last_source_metrics = m_resp.json()
            except Exception as exc:
                logger.debug("Source metrics poll failed: %s", exc)
                summary["errors"] += 1
                return summary

            # 2. Send authenticated heartbeat to Master
            try:
                hb_resp = await master_client.post(
                    "/api/v2/server-agent/heartbeat",
                    json={
                        "agent_id": self.cfg.server_agent_id,
                        "source_app_id": self.cfg.source_app_id,
                        "status": "online" if self.last_source_metrics.get("healthy", True) else "degraded",
                        "source_cpu_percent": float(self.last_source_metrics.get("cpu_percent", 0.0)),
                        "source_ram_percent": float(self.last_source_metrics.get("ram_percent", 0.0)),
                        "verified_gpu_count": int(self.last_source_metrics.get("verified_gpu_count", 0)),
                        "queue_depth": int(self.last_source_metrics.get("queue_depth", 0)),
                        "oldest_wait_sec": float(self.last_source_metrics.get("oldest_wait_sec", 0.0)),
                        "meta": {"allowed_sites": self.cfg.allowed_sites_list},
                    },
                )
                self.last_heartbeat_ok = hb_resp.status_code < 300
            except Exception as exc:
                self.last_heartbeat_ok = False
                logger.debug("Master heartbeat failed: %s", exc)

            # 3. Discover queued jobs from durable source application queue
            try:
                q_resp = await source_client.get("/api/source/jobs", params={"status": "queued", "limit": 20})
                queued_jobs = q_resp.json() if q_resp.status_code == 200 else []
            except Exception as exc:
                logger.debug("Source queue discovery failed: %s", exc)
                queued_jobs = []
                summary["errors"] += 1

            for sjob in queued_jobs:
                ext_id = str(sjob["external_job_id"])
                existing = self.store.get_job(ext_id)
                if existing and existing["state"] in {"offloaded", "delivered", "acknowledged", "local", "rejected"}:
                    continue

                summary["discovered"] += 1
                dec = evaluate_offload_decision(
                    job=sjob,
                    source_metrics=self.last_source_metrics,
                    agent_allowed_sites=self.cfg.allowed_sites_list,
                    max_offload_clearance=self.cfg.max_offload_clearance,
                    min_items_to_offload=self.cfg.min_items_to_offload,
                )
                idem_key = f"{self.cfg.server_agent_id}:{ext_id}:{sjob['input_version']}"

                if dec.decision != "offload":
                    self.store.upsert_job(
                        external_job_id=ext_id,
                        idempotency_key=idem_key,
                        task_type=str(sjob["task_type"]),
                        decision=dec.decision,
                        decision_reason_code=dec.reason_code,
                        decision_reason_he=dec.reason_he,
                        state=dec.decision,
                    )
                    await source_client.post(
                        f"/api/source/jobs/{ext_id}/status",
                        json={
                            "status": (
                                "kept_local"
                                if dec.decision == "local"
                                else ("rejected" if dec.decision == "reject" else dec.decision)
                            ),
                            "decision": dec.decision,
                            "decision_reason_code": dec.reason_code,
                            "decision_reason_he": dec.reason_he,
                        },
                    )
                    continue

                # Fetch novel input items from source app and submit versioned demand to Master
                try:
                    items_resp = await source_client.get(f"/api/source/jobs/{ext_id}/items")
                    if items_resp.status_code != 200:
                        continue
                    items_data = items_resp.json()
                    items = list(items_data.get("items", []))
                    spec = EXECUTOR_CATALOG[str(sjob["task_type"])]

                    demand_payload = {
                        "idempotency_key": idem_key,
                        "source_app_id": str(sjob.get("source_app_id", self.cfg.source_app_id)),
                        "external_job_id": ext_id,
                        "title": str(sjob.get("title", ext_id)),
                        "task_type": str(sjob["task_type"]),
                        "executor_version": spec.executor_version,
                        "input_version": str(sjob["input_version"]),
                        "input_digest": str(sjob["input_digest"]),
                        "item_count": len(items),
                        "unit_label": spec.unit_label,
                        "data_label": str(sjob.get("data_label", "internal")),
                        "permitted_sites": dec.effective_permitted_sites,
                        "priority": str(sjob.get("priority", "normal")),
                        "deadline_sec": int(sjob.get("deadline_sec", 120)),
                        "required_cpu_cores": float(sjob.get("required_cpu_cores", spec.min_cpu_cores)),
                        "required_ram_gb": float(sjob.get("required_ram_gb", spec.min_ram_gb)),
                        "required_gpu_count": int(sjob.get("required_gpu_count", 0)),
                        "required_scratch_gb": float(sjob.get("required_scratch_gb", 0.1)),
                        "required_bandwidth_mbps": float(sjob.get("required_bandwidth_mbps", 1.0)),
                        "retention_policy": str(sjob.get("retention_policy", "delete_after_ack")),
                    }
                    d_resp = await master_client.post("/api/v2/server-agent/demands", json=demand_payload)
                    if d_resp.status_code >= 400:
                        err_detail = d_resp.text[:300]
                        self.store.upsert_job(
                            external_job_id=ext_id,
                            idempotency_key=idem_key,
                            task_type=str(sjob["task_type"]),
                            decision="rejected",
                            decision_reason_code="MASTER_DEMAND_REJECTED",
                            decision_reason_he=f"ה-Master דחה את דרישת העיבוד: {err_detail}",
                            state="rejected",
                            last_error=err_detail,
                        )
                        await source_client.post(
                            f"/api/source/jobs/{ext_id}/status",
                            json={
                                "status": "rejected",
                                "decision": "reject",
                                "decision_reason_code": "MASTER_DEMAND_REJECTED",
                                "decision_reason_he": f'נדחה ע"י Master: {err_detail}',
                            },
                        )
                        continue

                    d_data = d_resp.json()
                    if not d_data.get("ok"):
                        reason_code = str(d_data.get("rule_name") or d_data.get("reason_code") or "POLICY_DENIED")
                        reason_he = str(d_data.get("reason_he", 'נדחה ע"י מנוע המדיניות.'))
                        self.store.upsert_job(
                            external_job_id=ext_id,
                            idempotency_key=idem_key,
                            task_type=str(sjob["task_type"]),
                            decision="rejected",
                            decision_reason_code=reason_code,
                            decision_reason_he=reason_he,
                            state="rejected",
                        )
                        await source_client.post(
                            f"/api/source/jobs/{ext_id}/status",
                            json={
                                "status": "rejected",
                                "decision": "reject",
                                "decision_reason_code": reason_code,
                                "decision_reason_he": reason_he,
                            },
                        )
                        continue

                    demand_id = str(d_data["demand_id"])
                    master_job_id = str(d_data["job_id"])

                    # Upload bounded authenticated input batches
                    batch_sz = max(1, self.cfg.max_input_batch_items)
                    for start in range(0, len(items), batch_sz):
                        batch = items[start : start + batch_sz]
                        up_resp = await master_client.post(
                            f"/api/v2/server-agent/demands/{demand_id}/inputs",
                            json={
                                "input_version": str(sjob["input_version"]),
                                "start_index": start,
                                "finalize": (start + batch_sz >= len(items)),
                                "items": batch,
                            },
                        )
                        up_resp.raise_for_status()

                    self.store.upsert_job(
                        external_job_id=ext_id,
                        idempotency_key=idem_key,
                        task_type=str(sjob["task_type"]),
                        decision="offload",
                        decision_reason_code=dec.reason_code,
                        decision_reason_he=dec.reason_he,
                        demand_id=demand_id,
                        master_job_id=master_job_id,
                        state="offloaded",
                    )
                    await source_client.post(
                        f"/api/source/jobs/{ext_id}/status",
                        json={
                            "status": "offloaded",
                            "decision": "offload",
                            "decision_reason_code": dec.reason_code,
                            "decision_reason_he": dec.reason_he,
                            "demand_id": demand_id,
                            "master_job_id": master_job_id,
                        },
                    )
                    summary["offloaded"] += 1
                except Exception as exc:
                    logger.warning("Offload failed for %s: %s", ext_id, exc)
                    summary["errors"] += 1

            # 4. Poll in-flight offloaded demands & deliver verified results idempotently to source app
            in_flight = self.store.list_jobs(states=["offloaded", "delivered"])
            for tracked in in_flight:
                ext_id = str(tracked["external_job_id"])
                demand_id = tracked.get("demand_id")
                if not demand_id:
                    continue
                try:
                    if tracked["state"] == "offloaded":
                        st_resp = await master_client.get(f"/api/v2/server-agent/demands/{demand_id}")
                        if st_resp.status_code != 200:
                            continue
                        st_data = st_resp.json()
                        d_status = str(st_data.get("status", ""))
                        if d_status in {"cancelled", "failed"}:
                            self.store.upsert_job(
                                external_job_id=ext_id,
                                idempotency_key=tracked["idempotency_key"],
                                task_type=tracked["task_type"],
                                decision=tracked["decision"],
                                decision_reason_code=tracked["decision_reason_code"],
                                decision_reason_he=tracked["decision_reason_he"],
                                state="failed",
                                last_error=f"Master demand {d_status}",
                            )
                            await source_client.post(
                                f"/api/source/jobs/{ext_id}/status",
                                json={"status": d_status},
                            )
                            continue
                        if d_status not in {"completed", "delivered"}:
                            continue

                        # Retrieve validated results from Master
                        res_resp = await master_client.get(f"/api/v2/server-agent/demands/{demand_id}/results")
                        if res_resp.status_code != 200:
                            continue
                        res_data = res_resp.json()
                        delivery_key = tracked.get("delivery_key") or f"DLV-{demand_id}-{tracked['idempotency_key']}"

                        # Deliver idempotently to source_app (survives source_app restart!)
                        deliv_resp = await source_client.post(
                            f"/api/source/jobs/{ext_id}/results",
                            json={
                                "delivery_idempotency_key": delivery_key,
                                "demand_id": demand_id,
                                "master_job_id": tracked.get("master_job_id"),
                                "result_digest": str(res_data.get("result_digest", "")),
                                "outputs": list(res_data.get("outputs", [])),
                            },
                        )
                        if deliv_resp.status_code >= 400:
                            # Source app may be restarting — retry on next poll cycle without losing state!
                            self.store.upsert_job(
                                external_job_id=ext_id,
                                idempotency_key=tracked["idempotency_key"],
                                task_type=tracked["task_type"],
                                decision=tracked["decision"],
                                decision_reason_code=tracked["decision_reason_code"],
                                decision_reason_he=tracked["decision_reason_he"],
                                state="offloaded",
                                delivery_key=delivery_key,
                                last_error=f"source_delivery_http_{deliv_resp.status_code}",
                            )
                            continue

                        deliv_json = deliv_resp.json()
                        self.store.upsert_job(
                            external_job_id=ext_id,
                            idempotency_key=tracked["idempotency_key"],
                            task_type=tracked["task_type"],
                            decision=tracked["decision"],
                            decision_reason_code=tracked["decision_reason_code"],
                            decision_reason_he=tracked["decision_reason_he"],
                            state="delivered",
                            delivery_key=delivery_key,
                            result_digest=str(deliv_json.get("result_digest", res_data.get("result_digest", ""))),
                        )
                        summary["delivered"] += 1

                    # 5. Acknowledge durable source receipt back to Master (triggers retention purge!)
                    cur = self.store.get_job(ext_id)
                    if cur and cur["state"] == "delivered":
                        ack_resp = await master_client.post(
                            f"/api/v2/server-agent/demands/{demand_id}/ack",
                            json={
                                "delivery_idempotency_key": cur["delivery_key"],
                                "verified_at_source": True,
                                "result_digest": cur.get("result_digest", ""),
                            },
                        )
                        if ack_resp.status_code < 300:
                            self.store.upsert_job(
                                external_job_id=ext_id,
                                idempotency_key=cur["idempotency_key"],
                                task_type=cur["task_type"],
                                decision=cur["decision"],
                                decision_reason_code=cur["decision_reason_code"],
                                decision_reason_he=cur["decision_reason_he"],
                                state="acknowledged",
                                delivery_key=cur["delivery_key"],
                                result_digest=cur.get("result_digest"),
                            )
                            summary["acked"] += 1
                except Exception as exc:
                    logger.debug("Delivery/poll error for %s (%s): %s", ext_id, demand_id, exc)
                    summary["errors"] += 1

            return summary

    async def run_loop(self) -> None:
        master_client, source_client = self._create_clients()
        try:
            while not self._stop_event.is_set():
                try:
                    await self.poll_once(master_client, source_client)
                except asyncio.CancelledError:
                    return
                except Exception as exc:
                    logger.warning("Server Agent poll loop error: %s", exc)
                await asyncio.sleep(self.cfg.poll_interval_sec)
        finally:
            await master_client.aclose()
            await source_client.aclose()

    def get_status(self) -> dict[str, Any]:
        jobs = self.store.list_jobs()
        counts: dict[str, int] = {}
        for j in jobs:
            st = str(j["state"])
            counts[st] = counts.get(st, 0) + 1
        return {
            "status": "ok",
            "server_agent_id": self.cfg.server_agent_id,
            "source_app_id": self.cfg.source_app_id,
            "master_url": self.cfg.master_url,
            "source_app_url": self.cfg.source_app_url,
            "master_heartbeat_ok": self.last_heartbeat_ok,
            "uptime_sec": round(time.monotonic() - self.started_mono, 1),
            "source_metrics": self.last_source_metrics,
            "tracked_job_counts": counts,
            "recent_jobs": jobs[:20],
        }


def create_server_agent_app(cfg: ServerAgentSettings | None = None) -> FastAPI:
    eff_cfg = cfg or server_agent_settings
    svc = ServerAgentService(eff_cfg)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        task = asyncio.create_task(svc.run_loop())
        logger.info(
            "Server Agent %s started (source=%s -> master=%s)",
            eff_cfg.server_agent_id,
            eff_cfg.source_app_url,
            eff_cfg.master_url,
        )
        try:
            yield
        finally:
            svc._stop_event.set()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    app = FastAPI(title=f"ComputeGrid Server Agent ({eff_cfg.server_agent_id})", lifespan=lifespan)
    app.state.service = svc

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return svc.get_status()

    @app.post("/api/server-agent/poll-now")
    async def poll_now() -> dict[str, Any]:
        mc, sc = svc._create_clients()
        try:
            res = await svc.poll_once(mc, sc)
            return {"ok": True, **res}
        finally:
            await mc.aclose()
            await sc.aclose()

    return app


app = create_server_agent_app()


def main() -> None:
    import uvicorn

    uvicorn.run(
        "server_agent.service:app",
        host=server_agent_settings.listen_host,
        port=server_agent_settings.listen_port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
