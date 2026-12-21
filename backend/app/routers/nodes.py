"""Nodes router — registration, heartbeats with offers/policy axes, detail view & controlled lab actions."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.auth import (
    AuthPrincipal,
    require_endpoint_or_gateway,
    require_lab_operator,
    require_operator,
    require_viewer,
)
from backend.app.config import settings
from backend.app.database import get_db
from backend.app.engines.compute_engine import compute_engine, serialize_node
from backend.app.engines.energy_engine import energy_engine
from backend.app.engines.health_engine import health_engine
from backend.app.engines.policy_engine import policy_engine
from backend.app.models import Chunk, ComputeOffer, LabCommandRequest, Node, PolicyAudit, Site, utcnow
from backend.app.schemas import NodeHeartbeatRequest, NodePowerRequest, NodeRegisterRequest
from backend.app.ws_hub import ws_hub

router = APIRouter(prefix="/api/nodes", tags=["nodes"])


async def apply_node_registration(db: AsyncSession, req: NodeRegisterRequest) -> dict[str, Any]:
    """Shared node registration logic used by both HTTP endpoint and Site Gateway WSS frames."""
    node = await db.get(Node, req.node_id)
    now = utcnow()
    policy_state = await policy_engine.get_state(db)
    # Reject registrations during controlled lab partition
    if req.site_id:
        site = await db.get(Site, req.site_id)
        if site and site.lab_partitioned:
            return {"ok": False, "rejected": True, "reason": "SITE_LAB_PARTITIONED"}

    if node is None:
        # Unenrolled self-registration CANNOT self-grant compute or shutdown privileges!
        init_state = req.initial_state or "user_active"
        idle_w = req.idle_watts or 35.0
        load_w = req.load_watts or 95.0
        sleep_w = req.sleep_watts or 4.0
        off_w = req.off_watts or 2.0
        cpu_pct = 28.0 if init_state == "user_active" else (0.0 if init_state == "sleep" else 7.0)
        node = Node(
            node_id=req.node_id,
            site_id=req.site_id or "SITE-LOCAL",
            display_name_he=req.display_name_he or f"עמדת קצה {req.node_id}",
            status=init_state,
            initial_state=init_state,
            policy_group="protected" if req.is_critical else "unclassified",
            hardware_class=req.hardware_class or "unknown",
            performance_tier=req.performance_tier or "unknown",
            initial_cohort="protected" if req.is_critical else "unclassified",
            operational_state="protected" if req.is_critical else "unknown",
            data_clearance=req.data_clearance or ("restricted" if req.is_critical else "internal"),
            supported_executors_json=json.dumps(req.supported_executors or []),
            directory_context_json=json.dumps(req.directory_context, ensure_ascii=False)
            if req.directory_context is not None
            else None,
            protection_reason=req.protection_reason or ("CRITICAL_OPERATIONS" if req.is_critical else None),
            policy_version=req.policy_version or "unenrolled",
            boot_session_id=req.boot_session_id,
            last_seq=0,
            cpu_cores=req.cpu_cores or 4,
            ram_gb=req.ram_gb or 16,
            enforceable_cpu_cores=req.enforceable_cpu_cores or 2.0,
            enforceable_ram_gb=req.enforceable_ram_gb or 4.0,
            gpu_profile=None,
            modeled_gpu_label=req.modeled_gpu_label,
            verified_gpu_count=req.verified_gpu_count,
            idle_watts=idle_w,
            load_watts=load_w,
            sleep_watts=sleep_w,
            off_watts=off_w,
            efficiency_tier=req.efficiency_tier or "Unclassified",
            is_critical=bool(req.is_critical),
            power_mode_simulated=True,
            cpu_percent=cpu_pct,
            estimated_watts=energy_engine.calculate_node_watts(init_state, idle_w, load_w, sleep_w, cpu_pct),
            connected=True,
            connection_state="connected",
            last_heartbeat_at=now,
        )
        db.add(node)
    else:
        node.connected = True
        node.connection_state = "connected"
        node.last_heartbeat_at = now
        if req.boot_session_id and req.boot_session_id != node.boot_session_id:
            node.boot_session_id = req.boot_session_id
            node.last_seq = 0
        if req.enforceable_cpu_cores is not None:
            node.enforceable_cpu_cores = req.enforceable_cpu_cores
        if req.enforceable_ram_gb is not None:
            node.enforceable_ram_gb = req.enforceable_ram_gb
        if req.performance_tier:
            node.performance_tier = req.performance_tier
        if req.data_clearance and node.policy_group != "protected":
            node.data_clearance = req.data_clearance
        if req.supported_executors is not None and node.policy_group == "compute_only":
            node.supported_executors_json = json.dumps(req.supported_executors)
        if req.directory_context is not None:
            node.directory_context_json = json.dumps(req.directory_context, ensure_ascii=False)
        node.verified_gpu_count = req.verified_gpu_count
        if node.status == "offline":
            node.status = node.initial_state
            node.power_state = "on"
        node.power_mode_simulated = True
        node.updated_at = now

    await db.commit()
    await db.refresh(node)
    await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))
    return {
        "ok": True,
        "node_id": node.node_id,
        "site_id": node.site_id,
        "status": node.status,
        "policy_group": node.policy_group,
        "lab_epoch": compute_engine.lab_epoch,
        "kill_switch_active": policy_state.kill_switch_active,
    }


async def apply_node_heartbeat(db: AsyncSession, node_id: str, req: NodeHeartbeatRequest) -> dict[str, Any]:
    """Shared node heartbeat & offer upsert logic used by HTTP and Site Gateway WSS frames."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(status_code=404, detail="העמדה אינה רשומה")

    now = utcnow()
    policy_state = await policy_engine.get_state(db)

    # Enforce controlled lab partition gate: reject heartbeats while site is partitioned!
    site = await db.get(Site, node.site_id)
    if site and site.lab_partitioned:
        return {
            "ok": False,
            "rejected": True,
            "reason": "SITE_LAB_PARTITIONED",
            "lab_epoch": compute_engine.lab_epoch,
            "kill_switch_active": policy_state.kill_switch_active,
            "pending_commands": [],
        }

    # Replay & out-of-order protection per boot_session_id + lab_epoch
    if req.lab_epoch is not None and req.lab_epoch < policy_state.lab_epoch:
        return {
            "ok": False,
            "rejected": True,
            "reason": "STALE_LAB_EPOCH",
            "lab_epoch": policy_state.lab_epoch,
            "kill_switch_active": policy_state.kill_switch_active,
            "pending_commands": [],
        }
    if req.boot_session_id and node.boot_session_id and req.boot_session_id == node.boot_session_id:
        if req.seq is not None and req.seq <= node.last_seq:
            return {
                "ok": False,
                "rejected": True,
                "reason": "REPLAYED_OR_OUT_OF_ORDER_SEQ",
                "lab_epoch": policy_state.lab_epoch,
                "kill_switch_active": policy_state.kill_switch_active,
                "pending_commands": [],
            }
    elif req.boot_session_id and req.boot_session_id != node.boot_session_id:
        node.boot_session_id = req.boot_session_id
        node.last_seq = 0

    node.connected = True
    node.connection_state = "connected"
    node.last_heartbeat_at = now
    if req.seq is not None and req.seq > node.last_seq:
        node.last_seq = req.seq

    # Protected nodes stay strictly protected regardless of incoming telemetry (OR if protected user session is active!)
    is_protected = (
        node.policy_group == "protected"
        or node.is_critical
        or bool(node.protection_reason)
        or req.policy_group == "protected"
    )

    node.cpu_percent = 0.0 if is_protected else req.cpu_percent
    node.ram_percent = 0.0 if is_protected else req.ram_percent
    node.temperature_c = req.temperature_c
    node.power_mode_simulated = True

    if req.enforceable_cpu_cores is not None:
        node.enforceable_cpu_cores = req.enforceable_cpu_cores
    if req.enforceable_ram_gb is not None:
        node.enforceable_ram_gb = req.enforceable_ram_gb
    if req.verified_gpu_count is not None:
        node.verified_gpu_count = req.verified_gpu_count
    if req.telemetry_source:
        node.telemetry_source = req.telemetry_source
    if req.performance_tier:
        node.performance_tier = req.performance_tier
    if req.scratch_free_gb is not None and not is_protected:
        node.scratch_free_gb = float(req.scratch_free_gb)
    if req.network_speed_mbps is not None and not is_protected:
        node.network_speed_mbps = float(req.network_speed_mbps)
    if req.supported_executors is not None and node.policy_group == "compute_only" and not is_protected:
        node.supported_executors_json = json.dumps(req.supported_executors)
    if req.hardware_inventory is not None:
        node.hardware_inventory_json = json.dumps(req.hardware_inventory, ensure_ascii=False)
    if req.directory_context is not None:
        node.directory_context_json = json.dumps(req.directory_context, ensure_ascii=False)
    if req.presence_state:
        node.presence_state = "active" if is_protected else req.presence_state
    if req.power_state and not is_protected:
        node.power_state = req.power_state
    if req.execution_state and not is_protected:
        node.execution_state = req.execution_state
    if req.operational_state:
        node.operational_state = "protected" if is_protected else req.operational_state
    if req.energy_saving_substate is not None:
        node.energy_saving_substate = "none" if is_protected else req.energy_saving_substate
    if req.schedule_confidence_band and not is_protected:
        node.schedule_confidence_band = req.schedule_confidence_band
    if req.forecast_window is not None and not is_protected:
        node.forecast_window_json = json.dumps(req.forecast_window, ensure_ascii=False)
    if req.local_decision and isinstance(req.local_decision, dict):
        node.last_decision_code = str(req.local_decision.get("reason_code", "")) or node.last_decision_code
        node.last_decision_reason_he = str(req.local_decision.get("reason_he", "")) or node.last_decision_reason_he
    if req.shutdown_warning_he is not None:
        node.shutdown_warning_he = req.shutdown_warning_he
    if req.local_override_state is not None:
        node.local_override_state = req.local_override_state

    # Ingest 8-check non-invasive health report through persistent Health & Potential Engine!
    if req.health_report and isinstance(req.health_report, dict):
        await health_engine.ingest_health_report(db, node, req.health_report)
    elif req.health_status:
        node.health_status = "healthy" if is_protected else req.health_status

    if req.status and not is_protected:
        if node.status == "offline" or node.active_chunk_id is None:
            node.status = req.status
    elif is_protected:
        node.status = "user_active"
        node.power_state = "on"
        node.operational_state = "protected"

    # Process local ComputeOffer strictly for eligible HEALTHY compute_only nodes when E-Stop is NOT latched
    offer_data = req.offer
    if (
        offer_data
        and isinstance(offer_data, dict)
        and not is_protected
        and node.policy_group == "compute_only"
        and node.health_status != "unhealthy"
        and node.active_faults_count == 0
        and not policy_state.kill_switch_active
    ):
        oid = str(offer_data.get("offer_id", f"OFR-{node_id}"))
        exp_raw = offer_data.get("expires_at_utc")
        try:
            exp_dt = (
                datetime.fromisoformat(str(exp_raw).replace("Z", "+00:00"))
                if exp_raw
                else (now + timedelta(seconds=settings.offer_ttl_sec))
            )
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=UTC)
        except Exception:
            exp_dt = now + timedelta(seconds=settings.offer_ttl_sec)
        ofr_cores = float(offer_data.get("cpu_cores", node.enforceable_cpu_cores))
        ofr_ram = float(offer_data.get("ram_gb", 1.5))

        node.offer_active = exp_dt > now and ofr_cores > 0
        node.offer_id = oid if node.offer_active else None
        node.offer_expires_at = exp_dt if node.offer_active else None
        node.offered_cpu_cores = ofr_cores if node.offer_active else 0.0
        node.offered_ram_gb = ofr_ram if node.offer_active else 0.0

        existing_ofr = await db.get(ComputeOffer, oid)
        if existing_ofr is None and node.offer_active:
            db.add(
                ComputeOffer(
                    offer_id=oid,
                    site_id=node.site_id,
                    node_id=node.node_id,
                    policy_version=node.policy_version,
                    cpu_cores=ofr_cores,
                    ram_gb=ofr_ram,
                    verified_gpu_count=node.verified_gpu_count,
                    status="active",
                    expires_at=exp_dt,
                )
            )
        elif existing_ofr is not None:
            existing_ofr.expires_at = exp_dt
            existing_ofr.cpu_cores = ofr_cores
            existing_ofr.ram_gb = ofr_ram
            existing_ofr.updated_at = now
    elif (req.offer is None or is_protected or node.health_status == "unhealthy") and settings.is_gateway_topology:
        # Agent did not include an active offer (or became protected/unhealthy) -> clear active offer!
        node.offer_active = False
        node.offer_id = None
        node.offer_expires_at = None
        node.offered_cpu_cores = 0.0
        node.offered_ram_gb = 0.0

    # Self-healing orphan-chunk recovery
    requeue_needed = False
    if node.status == "processing" and node.active_chunk_id and req.active_chunk_id is None:
        orphan = await db.get(Chunk, node.active_chunk_id)
        if orphan and orphan.status == "assigned" and orphan.assigned_at is not None:
            assigned_ts = (
                orphan.assigned_at.replace(tzinfo=UTC) if orphan.assigned_at.tzinfo is None else orphan.assigned_at
            )
            if (now - assigned_ts) > timedelta(seconds=4.0):
                orphan.status = "pending"
                orphan.assigned_node_id = None
                orphan.current_attempt_id = None
                orphan.lease_id = None
                orphan.assigned_at = None
                node.active_chunk_id = None
                node.active_job_id = None
                node.status = "available"
                requeue_needed = True

    node.estimated_watts = energy_engine.calculate_node_watts(
        node.status,
        node.idle_watts,
        node.load_watts,
        node.sleep_watts,
        node.cpu_percent,
        power_state=node.power_state,
        off_watts=node.off_watts,
    )
    node.updated_at = now
    await db.commit()

    if requeue_needed or node.offer_active:
        await compute_engine.dispatch_pending_chunks(db)

    await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))
    pending = await ws_hub.drain_pending_commands(node_id)
    return {
        "ok": True,
        "status": node.status,
        "lab_epoch": compute_engine.lab_epoch,
        "kill_switch_active": policy_state.kill_switch_active,
        "pending_commands": pending,
    }


@router.get("")
async def list_nodes(
    site_id: str | None = None,
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    q = select(Node).order_by(Node.node_id.asc())
    if site_id and site_id != "ALL":
        q = q.where(Node.site_id == site_id)
    res = await db.execute(q)
    return [serialize_node(n) for n in res.scalars().all()]


@router.post("/reset-lab")
async def reset_lab(
    _principal: AuthPrincipal = Depends(require_lab_operator),
    db: AsyncSession = Depends(get_db),
) -> Any:
    ok, nodes, msg = await compute_engine.reset_lab_to_baseline(db)
    if not ok:
        return JSONResponse(
            status_code=409,
            content={
                "ok": False,
                "rule_name": "KILL_SWITCH_LATCHED",
                "message_he": msg,
                "reason_he": msg,
            },
        )
    await energy_engine.record_snapshot(db)
    return {
        "ok": True,
        "lab_epoch": compute_engine.lab_epoch,
        "message_he": msg,
        "nodes": [serialize_node(n) for n in nodes],
    }


@router.post("/register")
async def register_node(
    req: NodeRegisterRequest,
    _principal: AuthPrincipal = Depends(require_endpoint_or_gateway),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if settings.is_gateway_topology and _principal.role == "endpoint":
        raise HTTPException(
            status_code=403,
            detail="במצב שני אתרים על סוכנים להתחבר דרך שער האתר שלהם בלבד (אין עקיפה ישירה ל-Master).",
        )
    return await apply_node_registration(db, req)


@router.get("/{node_id}")
async def get_node_detail(
    node_id: str,
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(status_code=404, detail="העמדה לא נמצאה")

    chunks_res = await db.execute(
        select(Chunk).where(Chunk.assigned_node_id == node_id).order_by(Chunk.assigned_at.desc()).limit(15)
    )
    audits_res = await db.execute(
        select(PolicyAudit)
        .where(PolicyAudit.target_node_id == node_id)
        .order_by(PolicyAudit.timestamp.desc())
        .limit(15)
    )
    return {
        "node": serialize_node(node),
        "recent_chunks": [
            {
                "id": c.id,
                "job_id": c.job_id,
                "doc_count": c.doc_count,
                "completed_docs_in_chunk": c.completed_docs_in_chunk,
                "status": c.status,
                "embedding_dim": c.embedding_dim,
                "processing_time_ms": c.processing_time_ms,
                "energy_wh": c.energy_wh,
                "completed_at": c.completed_at.isoformat() if c.completed_at else None,
            }
            for c in chunks_res.scalars().all()
        ],
        "recent_audits": [
            {
                "id": a.id,
                "timestamp": a.timestamp.isoformat(),
                "actor": a.actor,
                "action": a.action,
                "verdict": a.verdict,
                "rule_name": a.rule_name,
                "reason_he": a.reason_he,
            }
            for a in audits_res.scalars().all()
        ],
    }


@router.post("/{node_id}/heartbeat")
async def node_heartbeat(
    node_id: str,
    req: NodeHeartbeatRequest,
    _principal: AuthPrincipal = Depends(require_endpoint_or_gateway),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if settings.is_gateway_topology and _principal.role == "endpoint":
        raise HTTPException(
            status_code=403,
            detail="במצב שני אתרים יש לשלוח פעימות לב דרך שער האתר בלבד.",
        )
    return await apply_node_heartbeat(db, node_id, req)


@router.post("/{node_id}/power")
async def set_node_power(
    node_id: str,
    req: NodePowerRequest,
    principal: AuthPrincipal = Depends(require_operator),
    db: AsyncSession = Depends(get_db),
) -> Any:
    if settings.is_gateway_topology:
        return JSONResponse(
            status_code=409,
            content={
                "ok": False,
                "disabled": True,
                "verdict": "blocked",
                "rule_name": "REMOTE_POWER_CONTROL_DISABLED",
                "reason_he": (
                    "שליטה מרחוק בחשמל מושבתת בטופולוגיית שני האתרים. "
                    "כל עמדת קצה מחליטה מקומית על כיבוי בהדמיה [סימולציה] בהתאם למדיניות ולנוכחות."
                ),
            },
        )
    target = "sleep" if req.target_state == "sleep" else "wake"
    return await compute_engine.set_node_power_state(
        db,
        node_id=node_id,
        target_state=target,
        reason=req.reason,
        actor=principal.username,
        actor_role=principal.role,
    )


@router.post("/{node_id}/simulate/user-return")
async def simulate_user_return(
    node_id: str,
    _principal: AuthPrincipal = Depends(require_lab_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    result = await compute_engine.handle_user_return(db, node_id, reason_code="LOCAL_USER_RECLAIM")
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail="העמדה לא נמצאה")
    return result


@router.post("/{node_id}/simulate/offline")
async def simulate_node_offline(
    node_id: str,
    _principal: AuthPrincipal = Depends(require_lab_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    result = await compute_engine.handle_node_offline(
        db,
        node_id,
        notify_agent_crash=True,
        reason="הזרקת נפילת עמדה מלוח המעבדה",
    )
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail="העמדה לא נמצאה")
    return result


@router.post("/{node_id}/simulate/available")
async def simulate_node_available(
    node_id: str,
    principal: AuthPrincipal = Depends(require_lab_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(status_code=404, detail="העמדה לא נמצאה")
    if node.policy_group == "protected" or node.is_critical:
        raise HTTPException(status_code=403, detail="לא ניתן לשנות מצב של עמדה מוגנת.")
    now = utcnow()
    if settings.is_gateway_topology:
        # Gateway mode (Section 8.1 fix): NEVER fabricate offers in DB! Send command and await agent confirmation.
        req_id = f"LCMD-{uuid.uuid4().hex[:10].upper()}"
        cmd = {
            "command": "LAB_SIMULATE_EVENT",
            "kind": "set_presence",
            "request_id": req_id,
            "presence_state": "idle",
            "idle_seconds": 2400,
            "clear_cooldown": True,
        }
        db.add(
            LabCommandRequest(
                request_id=req_id,
                site_id=node.site_id,
                target_node_id=node_id,
                command_kind="set_presence",
                payload_json=json.dumps(cmd, ensure_ascii=False),
                status="requested",
                actor=principal.username,
                expires_at=now + timedelta(seconds=15),
            )
        )
        await db.commit()
        sent = await ws_hub.send_agent_command(node_id, cmd, site_id=node.site_id, prefer_gateway=True)
        # Brief bounded poll for agent confirmation (up to 3.0s)
        final_status = "requested" if sent else "rejected"
        if sent:
            for _ in range(15):
                await asyncio.sleep(0.2)
                db.expire_all()
                lr = await db.get(LabCommandRequest, req_id)
                if lr and lr.status in {"applied", "rejected", "timed_out"}:
                    final_status = lr.status
                    break
        await db.refresh(node)
        return {
            "ok": final_status in {"applied", "requested"},
            "request_id": req_id,
            "command_status": final_status,
            "agent_confirmed": final_status == "applied",
            "node": serialize_node(node),
        }

    # Direct local_native mode compatibility
    node.status = "available"
    node.presence_state = "idle"
    node.power_state = "on"
    node.cooldown_until = None
    node.cpu_percent = 7.0
    if node.policy_group == "compute_only" and node.hardware_class == "capable" and node.health_status != "unhealthy":
        node.offer_active = True
        node.offer_expires_at = now + timedelta(seconds=settings.offer_ttl_sec)
        node.offered_cpu_cores = node.enforceable_cpu_cores
        node.offered_ram_gb = min(node.enforceable_ram_gb, 1.5)
        node.execution_state = "offering"
        node.operational_state = "compute_ready"
    node.estimated_watts = energy_engine.calculate_node_watts(
        "available", node.idle_watts, node.load_watts, node.sleep_watts, node.cpu_percent
    )
    node.temperature_c = 36.0
    node.updated_at = now
    await db.commit()
    await ws_hub.send_agent_command(
        node_id,
        {"command": "LAB_SIMULATE_EVENT", "kind": "set_presence", "presence_state": "idle", "idle_seconds": 2400},
        site_id=node.site_id,
        prefer_gateway=False,
    )
    await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))
    await compute_engine.dispatch_pending_chunks(db)
    return {"ok": True, "node": serialize_node(node)}
