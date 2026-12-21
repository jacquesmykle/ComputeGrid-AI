"""FastAPI runtime entrypoint for the ComputeGrid AI Site Gateway service."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse

from site_gateway.config import GatewaySettings, gateway_settings
from site_gateway.gateway import SiteGatewayService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("computegrid.gateway.main")


def create_gateway_app(cfg: GatewaySettings | None = None) -> FastAPI:
    effective_cfg = cfg or gateway_settings
    service = SiteGatewayService(effective_cfg)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        uplink_task = asyncio.create_task(service.run_master_uplink())
        logger.info(
            "Site Gateway %s started on :%d -> Master %s",
            effective_cfg.site_id,
            effective_cfg.listen_port,
            effective_cfg.master_url,
        )
        try:
            yield
        finally:
            service._stop_event.set()
            uplink_task.cancel()
            await asyncio.gather(uplink_task, return_exceptions=True)

    gw_app = FastAPI(title=f"ComputeGrid Site Gateway ({effective_cfg.site_id})", lifespan=lifespan)
    gw_app.state.gateway = service

    @gw_app.get("/healthz")
    @gw_app.get("/api/health")
    async def healthz() -> dict[str, Any]:
        return service.get_health_summary()

    @gw_app.get("/readyz")
    async def readyz() -> dict[str, Any]:
        h = service.get_health_summary()
        if not h["master_connected"]:
            raise HTTPException(status_code=503, detail="Master uplink not connected")
        return h

    @gw_app.get("/metrics", response_class=PlainTextResponse)
    async def metrics() -> str:
        return service.render_prometheus_metrics()

    @gw_app.post("/api/nodes/register")
    async def agent_register(
        payload: dict[str, Any],
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        if not service.verify_endpoint_token(authorization):
            raise HTTPException(status_code=401, detail="Invalid endpoint credentials")
        node_id = str(payload.get("node_id", ""))
        if not service.verify_site_membership(node_id, payload.get("site_id")):
            raise HTTPException(status_code=403, detail=f"Node {node_id} is not enrolled in site {service.site_id}")
        return await service.handle_agent_register(payload)

    @gw_app.post("/api/nodes/{node_id}/heartbeat")
    async def agent_heartbeat(
        node_id: str,
        payload: dict[str, Any],
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        if not service.verify_endpoint_token(authorization):
            raise HTTPException(status_code=401, detail="Invalid endpoint credentials")
        if not service.verify_site_membership(node_id, payload.get("site_id")):
            raise HTTPException(status_code=403, detail=f"Node {node_id} is not enrolled in site {service.site_id}")
        return await service.handle_agent_heartbeat(node_id, payload)

    @gw_app.post("/api/jobs/{job_id}/chunks/{chunk_id}/ack")
    async def chunk_ack(
        job_id: str,
        chunk_id: str,
        payload: dict[str, Any],
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        if not service.verify_endpoint_token(authorization):
            raise HTTPException(status_code=401, detail="Invalid endpoint credentials")
        return await service.handle_chunk_ack(job_id, chunk_id, payload)

    @gw_app.post("/api/jobs/{job_id}/chunks/{chunk_id}/complete")
    async def chunk_complete(
        job_id: str,
        chunk_id: str,
        payload: dict[str, Any],
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        if not service.verify_endpoint_token(authorization):
            raise HTTPException(status_code=401, detail="Invalid endpoint credentials")
        return await service.handle_chunk_complete(job_id, chunk_id, payload)

    @gw_app.post("/api/jobs/{job_id}/chunks/{chunk_id}/preempted")
    async def chunk_preempted(
        job_id: str,
        chunk_id: str,
        payload: dict[str, Any],
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        if not service.verify_endpoint_token(authorization):
            raise HTTPException(status_code=401, detail="Invalid endpoint credentials")
        return await service.handle_chunk_preempted(job_id, chunk_id, payload)

    @gw_app.post("/gateway/lab/partition")
    async def lab_partition(payload: dict[str, Any]) -> dict[str, Any]:
        if not effective_cfg.lab_injectors_enabled:
            raise HTTPException(status_code=403, detail="Lab injectors disabled")
        part = bool(payload.get("partitioned", True))
        await service.set_partitioned(part)
        return {"ok": True, "site_id": service.site_id, "partitioned": service.partitioned}

    @gw_app.websocket("/ws/agent/{node_id}")
    async def agent_ws(ws: WebSocket, node_id: str) -> None:
        auth = ws.headers.get("authorization")
        reported_site = ws.headers.get("x-cg-site-id")
        if not service.verify_endpoint_token(auth) or not service.verify_site_membership(node_id, reported_site):
            await ws.close(code=4403, reason="Unauthorized or site mismatch")
            return
        await service.connect_agent(node_id, ws)
        try:
            while True:
                raw = await ws.receive_text()
                await service.handle_agent_ws_message(node_id, raw)
        except WebSocketDisconnect:
            await service.disconnect_agent(node_id, ws)
        except Exception:
            await service.disconnect_agent(node_id, ws)

    return gw_app


app = create_gateway_app()


def main() -> None:
    import uvicorn

    uvicorn.run(
        "site_gateway.main:app",
        host=gateway_settings.listen_host,
        port=gateway_settings.listen_port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
