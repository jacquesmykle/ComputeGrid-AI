"""ComputeGrid AI Master Control Plane — REST API, Site Gateway WSS Multiplexer, Prometheus & RTL SPA."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.agent_orchestrator.orchestrator import orchestrator
from backend.app.agent_orchestrator.tools import topology_disclosure_text
from backend.app.auth import (
    AuthPrincipal,
    require_viewer,
    verify_dashboard_ws,
    verify_gateway_ws,
)
from backend.app.config import settings
from backend.app.database import async_session_factory, get_db, init_db
from backend.app.engines.benchmark_engine import benchmark_engine
from backend.app.engines.compute_engine import compute_engine, serialize_job, serialize_node, serialize_site
from backend.app.engines.energy_engine import energy_engine
from backend.app.engines.health_engine import health_engine
from backend.app.engines.policy_engine import policy_engine, serialize_policy_state
from backend.app.metrics import (
    GATEWAY_BYTES_TOTAL,
    GATEWAY_RECONNECTS_TOTAL,
    GATEWAY_RELAYED_ACTIVE_OFFERS,
    GATEWAY_RELAYED_BUFFERED_EVENTS,
    GATEWAY_RELAYED_CONNECTED_AGENTS,
    GATEWAY_RELAYED_DROPPED_EXPIRED,
    GATEWAY_RELAYED_PARTITIONED,
    SITE_GATEWAY_UP,
    render_metrics_text,
)
from backend.app.models import (
    AgentLog,
    ComputeOffer,
    EnergySnapshot,
    Job,
    LabCommandRequest,
    Node,
    PolicyAudit,
    Site,
    utcnow,
)
from backend.app.outbox import outbox_dispatcher
from backend.app.routers import agent, auth, energy, jobs, lab, nodes, policy, server_agent, sites, v2
from backend.app.routers.nodes import apply_node_heartbeat, apply_node_registration
from backend.app.schemas import (
    AgentLogOut,
    ComputeOfferOut,
    EnergySnapshotOut,
    NodeHeartbeatRequest,
    NodeRegisterRequest,
    PolicyAuditOut,
)
from backend.app.ws_hub import ws_hub

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("computegrid.main")

STATIC_DIR = Path(__file__).resolve().parents[1] / "static"


async def _background_monitor_loop(stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        try:
            async with async_session_factory() as session:
                await compute_engine.check_heartbeats(session)
                await compute_engine.dispatch_pending_chunks(session)
                await energy_engine.record_snapshot(session)
                await health_engine.get_fleet_summary(session, site_id="ALL")
        except asyncio.CancelledError:
            return
        except Exception as exc:
            logger.exception("Background monitor tick failed: %s", exc)

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=settings.heartbeat_interval_sec)
        except TimeoutError:
            pass


async def _ollama_keepwarm_loop(stop_event: asyncio.Event) -> None:
    if not settings.ollama_warmup_on_startup:
        return
    while not stop_event.is_set():
        try:
            if await orchestrator.llm.is_available(force_probe=True):
                warmed = await orchestrator.llm.warmup()
                if warmed:
                    logger.info(
                        "Ollama model %s preloaded into RAM (keep_alive=%s)",
                        orchestrator.llm.model,
                        orchestrator.llm.keep_alive,
                    )
        except asyncio.CancelledError:
            return
        except Exception as exc:
            logger.warning("Background Ollama warmup skipped: %s", exc)

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=43200.0)
        except TimeoutError:
            pass


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await init_db()
    async with async_session_factory() as session:
        await policy_engine.get_state(session)
        await compute_engine.seed_lab_nodes(session, force_reset=False)
        await compute_engine.reconcile_on_startup(session)
        compute_engine.load_dataset()
        await energy_engine.record_snapshot(session)

    compute_engine.set_orchestrator_callback(orchestrator.handle_event)

    stop_event = asyncio.Event()
    monitor_task = asyncio.create_task(_background_monitor_loop(stop_event))
    warmup_task = asyncio.create_task(_ollama_keepwarm_loop(stop_event))
    logger.info(
        "ComputeGrid AI Master started on port %d (topology=%s, auth_mode=%s)",
        settings.port,
        settings.deployment_topology,
        settings.auth_mode,
    )
    try:
        yield
    finally:
        stop_event.set()
        monitor_task.cancel()
        warmup_task.cancel()
        await asyncio.gather(monitor_task, warmup_task, return_exceptions=True)
        await outbox_dispatcher.close()


app = FastAPI(
    title="ComputeGrid AI — Two-Site Autonomous Compute & Energy Management",
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-CG-Site-Id", "X-CG-Node-Id"],
)

# Mount REST API routers
app.include_router(auth.router)
app.include_router(sites.router)
app.include_router(lab.router)
app.include_router(nodes.router)
app.include_router(jobs.router)
app.include_router(agent.router)
app.include_router(energy.router)
app.include_router(policy.router)
app.include_router(v2.router)
app.include_router(server_agent.router)


@app.get("/metrics")
async def prometheus_metrics() -> Response:
    """Internal Prometheus scrape endpoint (blocked on external Caddy routes)."""
    return Response(content=render_metrics_text(), media_type="text/plain; version=0.0.4; charset=utf-8")


@app.get("/api/health")
async def health(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    planner_status = await orchestrator.get_planner_status()
    site_rows = list((await db.execute(select(Site).order_by(Site.site_id.asc()))).scalars().all())
    policy_state = await policy_engine.get_state(db)
    return {
        "status": "ok",
        "protocol_version": "2.0",
        "lab_epoch": compute_engine.lab_epoch,
        "auth_mode": settings.auth_mode,
        "lab_injectors_enabled": settings.lab_injectors_enabled,
        "deployment_topology": settings.deployment_topology,
        "topology_disclosure_he": topology_disclosure_text(settings.deployment_topology),
        "kill_switch_active": policy_state.kill_switch_active,
        "sites": [
            {
                "site_id": s.site_id,
                "gateway_connected": s.gateway_connected,
                "status": s.status,
            }
            for s in site_rows
        ],
        "planner": planner_status,
    }


@app.get("/api/state")
async def get_full_state(
    site_id: str = Query(default="ALL"),
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Read-only hydration of complete live dashboard state with sequence number for dedupe."""
    sites_rows = list((await db.execute(select(Site).order_by(Site.site_id.asc()))).scalars().all())
    nodes_q = select(Node).order_by(Node.node_id.asc())
    if site_id != "ALL":
        nodes_q = nodes_q.where(Node.site_id == site_id)
    all_nodes = list((await db.execute(nodes_q)).scalars().all())

    jobs_res = await db.execute(select(Job).order_by(Job.created_at.desc()).limit(25))
    all_jobs = list(jobs_res.scalars().all())

    logs_q = select(AgentLog).order_by(AgentLog.id.desc()).limit(80)
    if site_id != "ALL":
        logs_q = logs_q.where((AgentLog.site_id == site_id) | (AgentLog.site_id.is_(None)))
    logs = list((await db.execute(logs_q)).scalars().all())
    logs.reverse()

    audits_q = select(PolicyAudit).order_by(PolicyAudit.id.desc()).limit(80)
    if site_id != "ALL":
        audits_q = audits_q.where((PolicyAudit.site_id == site_id) | (PolicyAudit.site_id.is_(None)))
    audits = list((await db.execute(audits_q)).scalars().all())

    snaps = list(
        (
            await db.execute(
                select(EnergySnapshot)
                .where(EnergySnapshot.site_id == site_id)
                .order_by(EnergySnapshot.id.desc())
                .limit(60)
            )
        )
        .scalars()
        .all()
    )
    snaps.reverse()

    offers_q = select(ComputeOffer).where(ComputeOffer.status.in_(["active", "reserved"]))
    if site_id != "ALL":
        offers_q = offers_q.where(ComputeOffer.site_id == site_id)
    offers = list((await db.execute(offers_q)).scalars().all())

    policy_state = await policy_engine.get_state(db)
    latest_bench = await benchmark_engine.get_latest(db)
    planner_status = await orchestrator.get_planner_status()
    power_summary = energy_engine.compute_cluster_power_summary(all_nodes)
    accounting = await energy_engine.get_persisted_totals(db, site_id=site_id)

    return {
        "seq": ws_hub.dashboard_seq,
        "site_scope": site_id,
        "lab_epoch": compute_engine.lab_epoch,
        "auth_mode": settings.auth_mode,
        "lab_injectors_enabled": settings.lab_injectors_enabled,
        "deployment_topology": settings.deployment_topology,
        "topology_disclosure_he": topology_disclosure_text(settings.deployment_topology),
        "planner": planner_status,
        "power_summary": power_summary,
        "accounting": accounting,
        "policy": serialize_policy_state(policy_state),
        "sites": [serialize_site(s) for s in sites_rows],
        "offers": [ComputeOfferOut.model_validate(o).model_dump(mode="json") for o in offers],
        "nodes": [serialize_node(n) for n in all_nodes],
        "jobs": [serialize_job(j) for j in all_jobs],
        "agent_logs": [AgentLogOut.model_validate(log_entry).model_dump(mode="json") for log_entry in logs],
        "policy_audits": [PolicyAuditOut.model_validate(a).model_dump(mode="json") for a in audits],
        "energy_snapshots": [EnergySnapshotOut.model_validate(s).model_dump(mode="json") for s in snaps],
        "latest_benchmark": latest_bench.model_dump(mode="json") if latest_bench else None,
    }


@app.websocket("/ws")
async def dashboard_websocket(ws: WebSocket) -> None:
    principal = verify_dashboard_ws(ws)
    if principal is None:
        await ws.close(code=4401, reason="Authentication required")
        return
    await ws_hub.connect_dashboard(ws)
    try:
        while True:
            msg = await ws.receive_text()
            if msg == "ping":
                await ws.send_text(json.dumps({"type": "pong", "seq": ws_hub.dashboard_seq}))
    except WebSocketDisconnect:
        await ws_hub.disconnect_dashboard(ws)
    except Exception:
        await ws_hub.disconnect_dashboard(ws)


async def _handle_gateway_frame(session: AsyncSession, site_id: str, frame: dict[str, Any]) -> None:
    """Process one multiplexed upstream frame from an authenticated Site Gateway."""
    ftype = str(frame.get("type", ""))
    payload = frame.get("payload") if isinstance(frame.get("payload"), dict) else {}
    node_id = frame.get("node_id") or payload.get("node_id")
    now = utcnow()

    site = await session.get(Site, site_id)
    # Management poll while partitioned: keep WSS open for LAB_PARTITION(active=False) WITHOUT marking site connected!
    if ftype == "gateway_mgmt_poll":
        GATEWAY_RELAYED_PARTITIONED.labels(site_id=site_id).set(1 if (site and site.lab_partitioned) else 0)
        return

    # Section 8.2 fix: drop ALL ordinary upstream frames while controlled lab partition is active!
    if site is not None and site.lab_partitioned:
        GATEWAY_RELAYED_PARTITIONED.labels(site_id=site_id).set(1)
        return

    # Gateway-level boot_session_id + monotonic sequence replay rejection
    gw_boot = str(frame.get("boot_session_id", "") or "")
    gw_seq = frame.get("seq")
    if site is not None and gw_boot and ftype != "gateway_hello":
        if site.gateway_boot_session_id and gw_boot == site.gateway_boot_session_id:
            if isinstance(gw_seq, int) and gw_seq <= site.last_gateway_seq:
                return
            if isinstance(gw_seq, int):
                site.last_gateway_seq = gw_seq

    if site is None:
        site = Site(
            site_id=site_id,
            display_name_he=str(payload.get("display_name_he", site_id)),
            gateway_connected=True,
            gateway_last_seen_at=now,
            gateway_protocol_version=str(frame.get("protocol_version", "2.0")),
            gateway_boot_session_id=gw_boot or None,
            last_gateway_seq=int(gw_seq) if isinstance(gw_seq, int) else 0,
            status="connected",
            lab_partitioned=False,
        )
        session.add(site)
    else:
        if not site.gateway_connected:
            site.reconnect_count += 1
            GATEWAY_RECONNECTS_TOTAL.labels(site_id=site_id).inc()
        site.gateway_connected = True
        site.gateway_last_seen_at = now
        site.gateway_protocol_version = str(frame.get("protocol_version", "2.0"))
        site.status = "connected"
        site.updated_at = now
    SITE_GATEWAY_UP.labels(site_id=site_id).set(1)
    GATEWAY_RELAYED_PARTITIONED.labels(site_id=site_id).set(0)

    if ftype == "gateway_hello":
        site.gateway_boot_session_id = gw_boot
        site.last_gateway_seq = int(gw_seq) if isinstance(gw_seq, int) else 0
        if payload.get("max_power_watts"):
            site.max_power_watts = float(payload["max_power_watts"])
        await session.commit()
        await ws_hub.broadcast_dashboard("site_updated", serialize_site(site))
        # Reconcile latched Emergency Stop & lab_epoch immediately on gateway connect!
        pol = await policy_engine.get_state(session)
        await ws_hub.send_gateway_frame(
            site_id,
            {
                "protocol_version": "2.0",
                "type": "MASTER_SYNC",
                "site_id": site_id,
                "timestamp_utc": now.isoformat(),
                "payload": {
                    "command": "MASTER_SYNC",
                    "lab_epoch": pol.lab_epoch,
                    "kill_switch_active": pol.kill_switch_active,
                    "policy_version": pol.policy_version,
                },
            },
        )
        return

    if ftype == "gateway_heartbeat":
        await session.commit()
        return

    if ftype == "gateway_metrics":
        site.gateway_metrics_json = json.dumps(payload, ensure_ascii=False)
        GATEWAY_RELAYED_CONNECTED_AGENTS.labels(site_id=site_id).set(int(payload.get("connected_agents", 0)))
        GATEWAY_RELAYED_ACTIVE_OFFERS.labels(site_id=site_id).set(int(payload.get("active_offers", 0)))
        GATEWAY_RELAYED_BUFFERED_EVENTS.labels(site_id=site_id).set(int(payload.get("buffered_events", 0)))
        GATEWAY_RELAYED_DROPPED_EXPIRED.labels(site_id=site_id).set(int(payload.get("dropped_expired_events", 0)))
        GATEWAY_RELAYED_PARTITIONED.labels(site_id=site_id).set(1 if payload.get("partitioned") else 0)
        await session.commit()
        return

    if ftype == "agent_register" and node_id:
        reg_fields = {k: v for k, v in payload.items() if k in NodeRegisterRequest.model_fields}
        reg_fields["node_id"] = str(node_id)
        reg_fields["site_id"] = site_id
        await apply_node_registration(session, NodeRegisterRequest(**reg_fields))
        return

    if ftype == "agent_heartbeat" and node_id:
        hb_fields = {k: v for k, v in payload.items() if k in NodeHeartbeatRequest.model_fields}
        hb_fields["site_id"] = site_id
        hb_fields.setdefault("cpu_percent", 0.0)
        hb_fields.setdefault("ram_percent", 0.0)
        await apply_node_heartbeat(session, str(node_id), NodeHeartbeatRequest(**hb_fields))
        return

    if ftype == "health_report" and node_id:
        node = await session.get(Node, str(node_id))
        hrep = payload.get("health_report")
        if node and node.site_id == site_id and isinstance(hrep, dict):
            await health_engine.ingest_health_report(session, node, hrep)
            if payload.get("operational_state"):
                node.operational_state = (
                    "protected"
                    if (node.policy_group == "protected" or node.is_critical)
                    else str(payload["operational_state"])
                )
            ofr = payload.get("offer")
            if isinstance(ofr, dict) and node.health_status != "unhealthy" and node.policy_group == "compute_only":
                hb_req = NodeHeartbeatRequest(
                    cpu_percent=node.cpu_percent,
                    ram_percent=node.ram_percent,
                    site_id=site_id,
                    offer=ofr,
                    operational_state=node.operational_state,
                )
                await apply_node_heartbeat(session, str(node_id), hb_req)
            else:
                await session.commit()
                await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))
        return

    if ftype == "lab_command_ack":
        req_id = str(payload.get("request_id", ""))
        if req_id:
            lr = await session.get(LabCommandRequest, req_id)
            if lr is not None:
                lr.status = str(payload.get("status", "applied"))
                lr.reason_he = str(payload.get("reason_he", "")) or lr.reason_he
                lr.response_json = json.dumps(payload, ensure_ascii=False)
                lr.updated_at = now
                await session.commit()
        return

    if ftype == "offer_withdraw" and node_id:
        node = await session.get(Node, str(node_id))
        if node and node.site_id == site_id:
            if node.offer_id:
                ofr = await session.get(ComputeOffer, node.offer_id)
                if ofr:
                    ofr.status = "withdrawn"
                    ofr.withdrawal_reason = str(payload.get("reason_code", "WITHDRAWN"))
            node.offer_active = False
            node.offer_id = None
            node.offered_cpu_cores = 0.0
            node.offered_ram_gb = 0.0
            node.last_decision_code = str(payload.get("reason_code", "OFFER_WITHDRAWN"))
            node.last_decision_reason_he = str(payload.get("reason_he", "הצעת העיבוד בוטלה מקומית."))
            node.updated_at = now
            await session.commit()
            await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))
        return

    if ftype == "assignment_ack" and payload.get("job_id") and payload.get("chunk_id"):
        await compute_engine.acknowledge_assignment(
            session,
            str(payload["job_id"]),
            str(payload["chunk_id"]),
            node_id=str(node_id or payload.get("node_id", "")),
            attempt_id=payload.get("attempt_id"),
            lease_id=payload.get("lease_id"),
            accepted=bool(payload.get("accepted", True)),
            reason_code=payload.get("reason_code"),
            reason_he=payload.get("reason_he"),
        )
        return

    if ftype == "chunk_complete" and payload.get("job_id") and payload.get("chunk_id"):
        await compute_engine.complete_chunk(
            session,
            str(payload["job_id"]),
            str(payload["chunk_id"]),
            node_id=str(node_id or payload.get("node_id", "")),
            attempt_id=payload.get("attempt_id"),
            lease_id=payload.get("lease_id"),
            task_type=payload.get("task_type"),
            executor_version=payload.get("executor_version"),
            docs_processed=int(payload.get("docs_processed", 0)),
            embedding_dim=int(payload.get("embedding_dim", 384)),
            avg_vector_norm=float(payload.get("avg_vector_norm", 1.0)),
            processing_time_ms=float(payload.get("processing_time_ms", 10.0)),
            model_load_ms=float(payload.get("model_load_ms", 0.0)),
            inference_ms=float(payload.get("inference_ms", 0.0)),
            cold_start=bool(payload.get("cold_start", False)),
            vector_checksum=payload.get("vector_checksum"),
            doc_outputs=payload.get("doc_outputs") or [],
            item_outputs=payload.get("item_outputs") or [],
        )
        return

    if ftype == "chunk_preempted" and payload.get("job_id") and payload.get("chunk_id"):
        await compute_engine.acknowledge_chunk_preemption(
            session,
            str(payload["job_id"]),
            str(payload["chunk_id"]),
            node_id=str(node_id or payload.get("node_id", "")),
            attempt_id=payload.get("attempt_id"),
            task_type=payload.get("task_type"),
            executor_version=payload.get("executor_version"),
            preemption_latency_ms=float(payload.get("preemption_latency_ms", 0.0)),
            docs_completed_before_preempt=int(payload.get("docs_completed_before_preempt", 0)),
            model_load_ms=float(payload.get("model_load_ms", 0.0)),
            inference_ms=float(payload.get("inference_ms", 0.0)),
            cold_start=bool(payload.get("cold_start", False)),
            reason=str(payload.get("reason", "LOCAL_STOP")),
            doc_outputs=payload.get("doc_outputs") or [],
            item_outputs=payload.get("item_outputs") or [],
        )
        return

    if ftype == "power_event":
        await policy_engine._record_audit(
            session,
            actor=str(node_id or f"gateway-{site_id}"),
            actor_role="endpoint",
            site_id=site_id,
            action=f"local_power_{payload.get('outcome', 'event')}",
            target_node_id=str(node_id) if node_id else None,
            approved=True,
            rule_name=str(payload.get("reason_code", "LOCAL_POWER_EVENT")),
            reason_he=str(payload.get("reason_he", "אירוע כיבוי מקומי בעמדה.")),
            context=payload,
        )
        await session.commit()
        await ws_hub.broadcast_dashboard("power_event", {"site_id": site_id, "node_id": node_id, **payload})
        return

    if ftype == "emergency_stop_ack":
        await policy_engine.record_emergency_stop_ack(
            session,
            site_id=site_id,
            node_id=str(node_id) if node_id else None,
            status="acknowledged",
        )
        return

    await session.commit()


@app.websocket("/ws/gateway/{site_id}")
async def gateway_websocket(ws: WebSocket, site_id: str) -> None:
    """Authenticated, site-scoped multiplexing WSS channel for Site A and Site B Gateways."""
    principal = verify_gateway_ws(ws, site_id)
    if principal is None:
        await ws.close(code=4403, reason="Unauthorized gateway identity")
        return
    await ws_hub.connect_gateway(site_id, ws)
    logger.info("Site Gateway connected on /ws/gateway/%s (%s)", site_id, principal.auth_method)
    try:
        while True:
            raw = await ws.receive_text()
            GATEWAY_BYTES_TOTAL.labels(site_id=site_id, direction="inbound").inc(len(raw.encode("utf-8")))
            try:
                frame = json.loads(raw)
            except Exception as exc:
                logger.debug("Ignoring invalid JSON frame from gateway %s: %s", site_id, exc)
                continue
            # Enforce site membership: gateway for SITE-A cannot spoof SITE-B frames
            if frame.get("site_id") and frame.get("site_id") != site_id:
                continue
            async with async_session_factory() as session:
                try:
                    await _handle_gateway_frame(session, site_id, frame)
                except Exception:
                    await session.rollback()
                    logger.exception("Error processing gateway %s frame type=%s", site_id, frame.get("type"))
    except WebSocketDisconnect:
        await ws_hub.disconnect_gateway(site_id, ws)
        async with async_session_factory() as session:
            await compute_engine.handle_site_disconnected(session, site_id, reason="ניתוק חיבור WSS של שער האתר")
    except Exception as exc:
        logger.warning("Gateway %s WS error: %s", site_id, exc)
        await ws_hub.disconnect_gateway(site_id, ws)
        async with async_session_factory() as session:
            await compute_engine.handle_site_disconnected(session, site_id, reason=f"שגיאת תקשורת שער: {exc}")


@app.websocket("/ws/agent/{node_id}")
async def agent_websocket(ws: WebSocket, node_id: str) -> None:
    """Direct agent WebSocket preserved ONLY for non-gateway compatible modes."""
    if settings.is_gateway_topology:
        await ws.close(code=4403, reason="Direct agent bypass forbidden in gateway topology")
        return
    await ws_hub.connect_agent(node_id, ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        await ws_hub.disconnect_agent(node_id, ws)
    except Exception:
        await ws_hub.disconnect_agent(node_id, ws)


# Serve pre-built Vite React bundle from backend/static/ on single inbound port :8000
if (STATIC_DIR / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(STATIC_DIR / "assets")), name="static-assets")


@app.get("/{full_path:path}")
async def serve_spa(full_path: str):
    if full_path.startswith("api/") or full_path.startswith("ws") or full_path == "metrics":
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    static_root = STATIC_DIR.resolve()
    candidate = (STATIC_DIR / full_path).resolve()
    if full_path and candidate.is_relative_to(static_root) and candidate.is_file():
        return FileResponse(str(candidate))
    index_file = STATIC_DIR / "index.html"
    if index_file.exists():
        return FileResponse(str(index_file))
    return JSONResponse(
        {
            "status": "backend_ready",
            "message": "Frontend not built yet. Run `python scripts/prepare_offline_bundle.py` to build backend/static/.",
        }
    )
