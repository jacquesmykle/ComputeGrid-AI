"""ComputeGrid AI — FastAPI Control Plane, WebSocket Hub & Single-Port Static SPA Server (:8000)."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.agent_orchestrator.orchestrator import orchestrator
from backend.app.agent_orchestrator.tools import topology_disclosure_text
from backend.app.config import settings
from backend.app.database import async_session_factory, get_db, init_db
from backend.app.engines.benchmark_engine import benchmark_engine
from backend.app.engines.compute_engine import compute_engine, serialize_job, serialize_node
from backend.app.engines.energy_engine import energy_engine
from backend.app.engines.policy_engine import policy_engine
from backend.app.models import AgentLog, EnergySnapshot, Job, Node, PolicyAudit
from backend.app.routers import agent, energy, jobs, nodes, policy
from backend.app.schemas import AgentLogOut, EnergySnapshotOut, PolicyAuditOut, PolicySettingsOut
from backend.app.ws_hub import ws_hub

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("computegrid.main")

STATIC_DIR = Path(__file__).resolve().parents[1] / "static"


async def _background_monitor_loop(stop_event: asyncio.Event) -> None:
    """Periodic deterministic monitor: heartbeat timeout checks, energy snapshots, pending chunk dispatch."""
    while not stop_event.is_set():
        try:
            async with async_session_factory() as session:
                await compute_engine.check_heartbeats(session)
                await compute_engine.dispatch_pending_chunks(session)
                await energy_engine.record_snapshot(session)
        except asyncio.CancelledError:
            return
        except Exception as exc:
            logger.exception("Background monitor tick failed: %s", exc)

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=settings.heartbeat_interval_sec)
        except TimeoutError:
            pass


async def _ollama_keepwarm_loop(stop_event: asyncio.Event) -> None:
    """Best-effort non-blocking startup and periodic warmup so qwen2.5:7b stays resident in RAM."""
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
        compute_engine.load_dataset()
        await energy_engine.record_snapshot(session)

    compute_engine.set_orchestrator_callback(orchestrator.handle_event)

    stop_event = asyncio.Event()
    monitor_task = asyncio.create_task(_background_monitor_loop(stop_event))
    warmup_task = asyncio.create_task(_ollama_keepwarm_loop(stop_event))
    logger.info(
        "ComputeGrid AI Control Plane started on port %d (topology=%s)", settings.port, settings.deployment_topology
    )
    try:
        yield
    finally:
        stop_event.set()
        monitor_task.cancel()
        warmup_task.cancel()
        await asyncio.gather(monitor_task, warmup_task, return_exceptions=True)


app = FastAPI(
    title="ComputeGrid AI — Autonomous Compute & Energy Management",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)

# Mount REST API routers
app.include_router(nodes.router)
app.include_router(jobs.router)
app.include_router(agent.router)
app.include_router(energy.router)
app.include_router(policy.router)


@app.get("/api/health")
async def health() -> dict[str, Any]:
    planner_status = await orchestrator.get_planner_status()
    return {
        "status": "ok",
        "lab_epoch": compute_engine.lab_epoch,
        "deployment_topology": settings.deployment_topology,
        "topology_disclosure_he": topology_disclosure_text(settings.deployment_topology),
        "planner": planner_status,
    }


@app.get("/api/state")
async def get_full_state(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Hydrate complete live dashboard state in a single call."""
    nodes_res = await db.execute(select(Node).order_by(Node.node_id.asc()))
    all_nodes = list(nodes_res.scalars().all())
    jobs_res = await db.execute(select(Job).order_by(Job.created_at.desc()).limit(20))
    all_jobs = list(jobs_res.scalars().all())
    logs_res = await db.execute(select(AgentLog).order_by(AgentLog.id.desc()).limit(80))
    logs = list(logs_res.scalars().all())
    logs.reverse()
    audits_res = await db.execute(select(PolicyAudit).order_by(PolicyAudit.id.desc()).limit(80))
    audits = list(audits_res.scalars().all())
    snaps_res = await db.execute(select(EnergySnapshot).order_by(EnergySnapshot.id.desc()).limit(60))
    snaps = list(snaps_res.scalars().all())
    snaps.reverse()

    policy_state = await policy_engine.get_state(db)
    latest_bench = await benchmark_engine.get_latest(db)
    planner_status = await orchestrator.get_planner_status()
    power_summary = energy_engine.compute_cluster_power_summary(all_nodes)

    return {
        "lab_epoch": compute_engine.lab_epoch,
        "deployment_topology": settings.deployment_topology,
        "topology_disclosure_he": topology_disclosure_text(settings.deployment_topology),
        "planner": planner_status,
        "power_summary": power_summary,
        "policy": PolicySettingsOut.model_validate(policy_state).model_dump(mode="json"),
        "nodes": [serialize_node(n) for n in all_nodes],
        "jobs": [serialize_job(j) for j in all_jobs],
        "agent_logs": [AgentLogOut.model_validate(log_entry).model_dump(mode="json") for log_entry in logs],
        "policy_audits": [PolicyAuditOut.model_validate(a).model_dump(mode="json") for a in audits],
        "energy_snapshots": [EnergySnapshotOut.model_validate(s).model_dump(mode="json") for s in snaps],
        "latest_benchmark": latest_bench.model_dump(mode="json") if latest_bench else None,
    }


@app.websocket("/ws")
async def dashboard_websocket(ws: WebSocket) -> None:
    await ws_hub.connect_dashboard(ws)
    try:
        while True:
            # Keep socket alive; respond to client pings
            msg = await ws.receive_text()
            if msg == "ping":
                await ws.send_text('{"type":"pong"}')
    except WebSocketDisconnect:
        await ws_hub.disconnect_dashboard(ws)
    except Exception:
        await ws_hub.disconnect_dashboard(ws)


@app.websocket("/ws/agent/{node_id}")
async def agent_websocket(ws: WebSocket, node_id: str) -> None:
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
    if full_path.startswith("api/") or full_path.startswith("ws"):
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
