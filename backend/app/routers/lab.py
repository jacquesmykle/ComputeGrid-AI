"""Lab-only simulation router — agent-confirmed injections & sustained gateway partitions (Section 8.1 & 8.2 fixes)."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app import database
from backend.app.auth import AuthPrincipal, require_lab_operator
from backend.app.config import settings
from backend.app.database import get_db
from backend.app.engines.compute_engine import compute_engine, serialize_node, serialize_site
from backend.app.engines.energy_engine import energy_engine
from backend.app.engines.policy_engine import policy_engine
from backend.app.models import LabCommandRequest, Node, Site, utcnow
from backend.app.ws_hub import ws_hub

router = APIRouter(prefix="/api/lab", tags=["lab"])


async def dispatch_confirmed_lab_command(
    db: AsyncSession,
    *,
    node: Node,
    kind: str,
    cmd_payload: dict[str, Any],
    actor: str,
    wait_sec: float = 3.0,
) -> dict[str, Any]:
    """Record a LabCommandRequest, send to real endpoint agent, and await bounded confirmation without fabricating DB state."""
    now = utcnow()
    req_id = f"LCMD-{uuid.uuid4().hex[:10].upper()}"
    full_cmd = {"command": "LAB_SIMULATE_EVENT", "kind": kind, "request_id": req_id, **cmd_payload}
    row = LabCommandRequest(
        request_id=req_id,
        site_id=node.site_id,
        target_node_id=node.node_id,
        command_kind=kind,
        payload_json=json.dumps(full_cmd, ensure_ascii=False),
        status="requested",
        actor=actor,
        expires_at=now + timedelta(seconds=15),
    )
    db.add(row)
    await db.commit()

    sent = await ws_hub.send_agent_command(
        node.node_id,
        full_cmd,
        site_id=node.site_id,
        prefer_gateway=settings.is_gateway_topology,
    )
    if not sent:
        row.status = "rejected"
        row.reason_he = "העמדה או שער האתר אינם מחוברים כעת."
        await db.commit()
        return {"request_id": req_id, "status": "rejected", "agent_confirmed": False, "response": None}

    polls = max(1, int(wait_sec / 0.2))
    final_status = "requested"
    resp_data: dict[str, Any] | None = None
    for _ in range(polls):
        await asyncio.sleep(0.2)
        async with database.async_session_factory() as poll_sess:
            cur = await poll_sess.get(LabCommandRequest, req_id)
            if cur and cur.status in {"applied", "rejected", "timed_out"}:
                final_status = cur.status
                if cur.response_json:
                    try:
                        resp_data = json.loads(cur.response_json)
                    except Exception:
                        resp_data = None
                break

    return {
        "request_id": req_id,
        "status": final_status,
        "agent_confirmed": final_status == "applied",
        "response": resp_data,
    }


@router.post("/clock/advance")
async def lab_advance_clock(
    payload: dict[str, Any] = Body(default_factory=dict),
    principal: AuthPrincipal = Depends(require_lab_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Advance simulated clock across eligible sites/nodes (agent-owned in gateway mode — NEVER fabricates simulated_off in DB!)."""
    minutes = float(payload.get("minutes", 60.0))
    set_iso = payload.get("set_iso")
    site_id = payload.get("site_id")
    auto_trigger_off = bool(payload.get("trigger_evening_evaluation", True))

    q = select(Node).order_by(Node.node_id.asc())
    if site_id and site_id != "ALL":
        q = q.where(Node.site_id == site_id)
    nodes = list((await db.execute(q)).scalars().all())

    if settings.is_gateway_topology:
        # In gateway mode, send real LAB_SIMULATE_EVENT(advance_clock) to every non-protected connected agent
        # and let each agent's real LocalShutdownCoordinator decide countdown/sleep/off and report back!
        cmd_results: list[dict[str, Any]] = []
        targeted: list[str] = []
        for n in nodes:
            if n.policy_group == "protected" or n.is_critical:
                continue
            if not n.connected:
                continue
            targeted.append(n.node_id)
            req_id = f"LCMD-{uuid.uuid4().hex[:10].upper()}"
            cmd = {
                "command": "LAB_SIMULATE_EVENT",
                "kind": "advance_clock",
                "request_id": req_id,
                "minutes": minutes,
                "set_iso": set_iso,
            }
            db.add(
                LabCommandRequest(
                    request_id=req_id,
                    site_id=n.site_id,
                    target_node_id=n.node_id,
                    command_kind="advance_clock",
                    payload_json=json.dumps(cmd, ensure_ascii=False),
                    status="requested",
                    actor=principal.username,
                    expires_at=utcnow() + timedelta(seconds=15),
                )
            )
            cmd_results.append({"node_id": n.node_id, "request_id": req_id, "cmd": cmd, "site_id": n.site_id})
        await db.commit()

        for item in cmd_results:
            await ws_hub.send_agent_command(
                item["node_id"],
                item["cmd"],
                site_id=item["site_id"],
                prefer_gateway=True,
            )

        # Wait briefly for agent confirmations (up to 3.0s)
        req_ids = [item["request_id"] for item in cmd_results]
        confirmed_nodes: list[str] = []
        if req_ids:
            for _ in range(15):
                await asyncio.sleep(0.2)
                db.expire_all()
                rows = list(
                    (await db.execute(select(LabCommandRequest).where(LabCommandRequest.request_id.in_(req_ids))))
                    .scalars()
                    .all()
                )
                confirmed_nodes = [r.target_node_id for r in rows if r.status == "applied" and r.target_node_id]
                if len(confirmed_nodes) >= len(req_ids):
                    break

        await policy_engine._record_audit(
            db,
            actor=principal.username,
            actor_role=principal.role,
            site_id=site_id if site_id and site_id != "ALL" else None,
            action="lab_advance_clock",
            target_node_id=None,
            approved=True,
            rule_name="LAB_EVENING_CLOCK_ADVANCED_AGENT_OWNED",
            reason_he=(
                f"פקודת קידום שעון ({minutes:.0f} דק׳) נשלחה ל-{len(targeted)} עמדות "
                f"({len(confirmed_nodes)} אישרו ביצוע מקומי; עמדות מוגנות לא נגעו)."
            ),
            context={"minutes": minutes, "set_iso": set_iso, "targeted": targeted, "confirmed": confirmed_nodes},
        )
        await db.commit()
        await energy_engine.record_snapshot(db)
        return {
            "ok": True,
            "minutes": minutes,
            "set_iso": set_iso,
            "agent_owned": True,
            "targeted_nodes": targeted,
            "confirmed_nodes": confirmed_nodes,
            "affected_energy_only_nodes": [
                n.node_id for n in nodes if n.node_id in confirmed_nodes and n.policy_group == "energy_only"
            ],
        }

    # Direct local_native mode compatibility
    cmd = {
        "command": "LAB_SIMULATE_EVENT",
        "kind": "advance_clock",
        "minutes": minutes,
        "set_iso": set_iso,
    }
    affected: list[str] = []
    for n in nodes:
        if n.policy_group == "protected" or n.is_critical:
            continue
        await ws_hub.send_agent_command(n.node_id, cmd)
        if auto_trigger_off and n.policy_group == "energy_only" and n.hardware_class == "weak":
            if n.presence_state in {"idle", "logged_off"} and n.local_override_state != "SHUTDOWN_CANCELLED_BY_USER":
                if n.power_state == "on":
                    n.power_state = "shutdown_pending"
                    n.energy_saving_substate = "countdown"
                    n.shutdown_warning_he = "העמדה תכובה לצורך חיסכון בחשמל בעוד 60 שניות. ניתן לבטל או לדחות."
                    n.last_decision_code = "SHUTDOWN_COUNTDOWN_STARTED"
                    n.last_decision_reason_he = n.shutdown_warning_he
                elif n.power_state == "shutdown_pending":
                    n.power_state = "simulated_off"
                    n.energy_saving_substate = "off"
                    n.status = "sleep"
                    n.cpu_percent = 0.0
                    n.estimated_watts = n.off_watts
                    n.shutdown_warning_he = None
                    n.last_decision_code = "SIMULATED_SHUTDOWN_CONFIRMED"
                    n.last_decision_reason_he = "כיבוי מקומי הושלם בהדמיה [סימולציה] לאחר אימות סוף יום."
                n.updated_at = utcnow()
                affected.append(n.node_id)

    await policy_engine._record_audit(
        db,
        actor=principal.username,
        actor_role=principal.role,
        site_id=site_id if site_id and site_id != "ALL" else None,
        action="lab_advance_clock",
        target_node_id=None,
        approved=True,
        rule_name="LAB_EVENING_CLOCK_ADVANCED",
        reason_he=f"שעון ההדמיה קודם ב-{minutes:.0f} דקות ({len(affected)} עמדות energy_only הוערכו; עמדות מוגנות לא נגעו).",
        context={"minutes": minutes, "set_iso": set_iso, "affected_nodes": affected},
    )
    await db.commit()
    for n in nodes:
        if n.node_id in affected:
            await ws_hub.broadcast_dashboard("node_updated", serialize_node(n))
    await energy_engine.record_snapshot(db)
    return {"ok": True, "minutes": minutes, "affected_energy_only_nodes": affected}


@router.post("/sites/{site_id}/disconnect")
async def lab_disconnect_site(
    site_id: str,
    payload: dict[str, Any] = Body(default_factory=dict),
    principal: AuthPrincipal = Depends(require_lab_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Trigger a genuine sustained lab partition (Section 8.2 fix: blocks ordinary frames until explicit reconnect or TTL)."""
    ttl_sec = float(payload.get("ttl_sec", 120.0))
    res = await compute_engine.handle_site_disconnected(
        db,
        site_id,
        reason=f"הדמיית ניתוק אתר מבוקר ({principal.username})",
        lab_partition=True,
        partition_ttl_sec=ttl_sec,
    )
    if not res.get("ok"):
        raise HTTPException(status_code=404, detail="האתר לא נמצא")
    await policy_engine._record_audit(
        db,
        actor=principal.username,
        actor_role=principal.role,
        site_id=site_id,
        action="lab_site_disconnect",
        target_node_id=None,
        approved=True,
        rule_name="LAB_SITE_PARTITIONED",
        reason_he=f"הוזרק ניתוק מבוקר ומתמשך של שער האתר {site_id} (מגבלת בטיחות {min(ttl_sec, settings.lab_partition_max_sec):.0f} שנ׳).",
        context={"ttl_sec": ttl_sec},
    )
    await db.commit()
    return res


@router.post("/sites/{site_id}/reconnect")
async def lab_reconnect_site(
    site_id: str,
    principal: AuthPrincipal = Depends(require_lab_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Lift controlled lab partition & require REAL gateway handshake + agent re-registration (NEVER fabricates offers!)."""
    site = await db.get(Site, site_id)
    if site is None:
        raise HTTPException(status_code=404, detail="האתר לא נמצא")
    now = utcnow()
    site.lab_partitioned = False
    site.lab_partition_until = None
    site.lab_partition_reason = None
    site.updated_at = now

    if settings.is_gateway_topology:
        # Send LAB_PARTITION(active=False) over management path; gateway rotates boot_session_id & forces fresh agent handshake!
        sent = False
        if ws_hub.is_gateway_connected(site_id):
            sent = await ws_hub.send_gateway_frame(
                site_id,
                {
                    "protocol_version": "2.0",
                    "type": "LAB_PARTITION",
                    "site_id": site_id,
                    "priority": "high",
                    "timestamp_utc": now.isoformat(),
                    "payload": {"command": "LAB_PARTITION", "active": False},
                },
            )
        await policy_engine._record_audit(
            db,
            actor=principal.username,
            actor_role=principal.role,
            site_id=site_id,
            action="lab_site_reconnect",
            target_node_id=None,
            approved=True,
            rule_name="LAB_SITE_PARTITION_LIFTED",
            reason_he=f"ניתוק המעבדה של {site_id} הוסר — ממתין ל-handshake אמיתי משער האתר ורישום מחודש של העמדות.",
            context={"mgmt_frame_sent": sent},
        )
        await db.commit()
        await ws_hub.broadcast_dashboard("site_updated", serialize_site(site))
        return {
            "ok": True,
            "awaiting_real_handshake": True,
            "mgmt_frame_sent": sent,
            "site": serialize_site(site),
        }

    # Direct local_native mode compatibility
    site.gateway_connected = True
    site.gateway_last_seen_at = now
    site.status = "connected"
    site.reconnect_count += 1
    nodes = list((await db.execute(select(Node).where(Node.site_id == site_id))).scalars().all())
    for n in nodes:
        n.connected = True
        n.connection_state = "connected"
        n.last_heartbeat_at = now
        if n.status == "offline":
            n.status = n.initial_state
            n.power_state = "on"
            n.estimated_watts = energy_engine.calculate_node_watts(
                n.status, n.idle_watts, n.load_watts, n.sleep_watts, n.cpu_percent
            )
            if n.policy_group == "compute_only" and n.presence_state == "idle" and n.health_status != "unhealthy":
                n.offer_active = True
                n.offer_expires_at = now + timedelta(seconds=settings.offer_ttl_sec)
                n.offered_cpu_cores = n.enforceable_cpu_cores
                n.offered_ram_gb = min(n.enforceable_ram_gb, 1.5)
        n.updated_at = now

    await policy_engine._record_audit(
        db,
        actor=principal.username,
        actor_role=principal.role,
        site_id=site_id,
        action="lab_site_reconnect",
        target_node_id=None,
        approved=True,
        rule_name="LAB_SITE_RECONNECTED",
        reason_he=f"שער האתר {site_id} חובר מחדש והעמדות נרשמו לאימות מחודש.",
    )
    await db.commit()
    await ws_hub.broadcast_dashboard("site_updated", serialize_site(site))
    for n in nodes:
        await ws_hub.broadcast_dashboard("node_updated", serialize_node(n))
    await compute_engine.dispatch_pending_chunks(db)
    return {"ok": True, "site": serialize_site(site)}


@router.post("/nodes/{node_id}/local-reclaim")
async def lab_local_reclaim(
    node_id: str,
    principal: AuthPrincipal = Depends(require_lab_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Invoke the endpoint's local 'אני חוזר לעבוד' reclaim handler."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(status_code=404, detail="העמדה לא נמצאה")
    req_id = f"LCMD-{uuid.uuid4().hex[:10].upper()}"
    db.add(
        LabCommandRequest(
            request_id=req_id,
            site_id=node.site_id,
            target_node_id=node_id,
            command_kind="local_reclaim",
            payload_json=json.dumps({"kind": "local_reclaim", "request_id": req_id}),
            status="requested",
            actor=principal.username,
            expires_at=utcnow() + timedelta(seconds=15),
        )
    )
    await db.commit()
    await ws_hub.send_agent_command(
        node_id,
        {"command": "LAB_SIMULATE_EVENT", "kind": "local_reclaim", "request_id": req_id},
        site_id=node.site_id,
        prefer_gateway=settings.is_gateway_topology,
    )
    res = await compute_engine.handle_user_return(db, node_id, reason_code="LOCAL_USER_RECLAIM")
    await policy_engine._record_audit(
        db,
        actor=principal.username,
        actor_role=principal.role,
        site_id=node.site_id,
        action="lab_local_reclaim",
        target_node_id=node_id,
        approved=True,
        rule_name="LOCAL_USER_RECLAIM",
        reason_he=f"הופעל שחרור מקומי 'אני חוזר לעבוד' בעמדה {node_id}.",
    )
    await db.commit()
    return {**res, "request_id": req_id}


@router.post("/nodes/{node_id}/presence")
async def lab_set_presence(
    node_id: str,
    payload: dict[str, Any],
    principal: AuthPrincipal = Depends(require_lab_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Update simulated local presence / safety blockers (agent-confirmed in gateway mode, NEVER fabricates offers!)."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(status_code=404, detail="העמדה לא נמצאה")
    if node.policy_group == "protected" or node.is_critical:
        raise HTTPException(status_code=403, detail="עמדה מוגנת היא לקריאה בלבד.")

    presence_state = str(payload.get("presence_state", "idle"))
    idle_seconds = float(payload.get("idle_seconds", 2400.0 if presence_state in {"idle", "logged_off"} else 0.0))
    cmd_args = {
        "presence_state": presence_state,
        "idle_seconds": idle_seconds,
        "clear_cooldown": bool(payload.get("clear_cooldown", presence_state in {"idle", "logged_off"})),
        "unsaved_work_risk": payload.get("unsaved_work_risk"),
        "update_in_progress": payload.get("update_in_progress"),
        "backup_in_progress": payload.get("backup_in_progress"),
        "protected_process_running": payload.get("protected_process_running"),
        "os_inhibitor_active": payload.get("os_inhibitor_active"),
    }

    if settings.is_gateway_topology:
        res = await dispatch_confirmed_lab_command(
            db,
            node=node,
            kind="set_presence",
            cmd_payload=cmd_args,
            actor=principal.username,
        )
        await db.refresh(node)
        return {
            "ok": res["status"] in {"applied", "requested"},
            "request_id": res["request_id"],
            "command_status": res["status"],
            "agent_confirmed": res["agent_confirmed"],
            "node": serialize_node(node),
        }

    # Direct local_native mode compatibility
    now = utcnow()
    await ws_hub.send_agent_command(
        node_id,
        {"command": "LAB_SIMULATE_EVENT", "kind": "set_presence", **cmd_args},
        site_id=node.site_id,
        prefer_gateway=False,
    )
    node.presence_state = presence_state
    if presence_state in {"active", "remote_active"}:
        node.status = "user_active"
        node.offer_active = False
        node.offered_cpu_cores = 0.0
        node.offered_ram_gb = 0.0
        if node.power_state == "shutdown_pending":
            node.power_state = "on"
            node.shutdown_warning_he = None
            node.local_override_state = "SHUTDOWN_CANCELLED_BY_ACTIVITY"
            node.last_decision_code = "SHUTDOWN_CANCELLED_BY_ACTIVITY"
            node.last_decision_reason_he = "פעילות משתמש ביטלה את הכיבוי המתוכנן."
    elif presence_state in {"idle", "logged_off"}:
        node.status = "available"
        node.cooldown_until = None
        if node.power_state == "simulated_off":
            node.power_state = "on"
        if (
            node.policy_group == "compute_only"
            and node.hardware_class == "capable"
            and node.health_status != "unhealthy"
        ):
            node.offer_active = True
            node.offer_expires_at = now + timedelta(seconds=settings.offer_ttl_sec)
            node.offered_cpu_cores = node.enforceable_cpu_cores
            node.offered_ram_gb = min(node.enforceable_ram_gb, 1.5)
            node.execution_state = "offering"
            node.operational_state = "compute_ready"
            node.last_decision_code = "COMPUTE_OFFER_ACTIVE"
            node.last_decision_reason_he = "היעדרות משתמש אומתה מקומית — העמדה מציעה משאבי עיבוד."
    node.estimated_watts = energy_engine.calculate_node_watts(
        node.status, node.idle_watts, node.load_watts, node.sleep_watts, node.cpu_percent, power_state=node.power_state
    )
    node.updated_at = now
    await db.commit()
    await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))
    await compute_engine.dispatch_pending_chunks(db)
    return {"ok": True, "node": serialize_node(node)}


@router.post("/sites/{site_id}/overload")
async def lab_overload_site(
    site_id: str,
    payload: dict[str, Any],
    principal: AuthPrincipal = Depends(require_lab_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    active = bool(payload.get("active", True))
    nodes = list((await db.execute(select(Node).where(Node.site_id == site_id))).scalars().all())

    if settings.is_gateway_topology:
        targeted: list[str] = []
        for n in nodes:
            if n.policy_group == "compute_only" and n.connected:
                targeted.append(n.node_id)
                await ws_hub.send_agent_command(
                    n.node_id,
                    {"command": "LAB_SIMULATE_EVENT", "kind": "overload", "active": active},
                    site_id=site_id,
                    prefer_gateway=True,
                )
        return {
            "ok": True,
            "site_id": site_id,
            "overload_active": active,
            "agent_owned": True,
            "targeted_nodes": targeted,
        }

    for n in nodes:
        if n.policy_group == "compute_only":
            n.cpu_percent = 93.0 if active else 7.0
            if active:
                n.offer_active = False
                n.offered_cpu_cores = 0.0
                n.last_decision_code = "HOST_CPU_OVERLOADED"
                n.last_decision_reason_he = "עומס CPU מקומי גבוה — הצעת העיבוד הושהתה."
            elif n.health_status != "unhealthy":
                n.offer_active = True
                n.offered_cpu_cores = n.enforceable_cpu_cores
                n.offer_expires_at = utcnow() + timedelta(seconds=settings.offer_ttl_sec)
            n.updated_at = utcnow()
            await ws_hub.send_agent_command(
                n.node_id,
                {"command": "LAB_SIMULATE_EVENT", "kind": "overload", "active": active},
                site_id=site_id,
                prefer_gateway=False,
            )
    await db.commit()
    for n in nodes:
        await ws_hub.broadcast_dashboard("node_updated", serialize_node(n))
    return {"ok": True, "site_id": site_id, "overload_active": active}
