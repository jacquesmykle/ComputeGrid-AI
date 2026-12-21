"""Lab-only simulation router — gated strictly by LAB_INJECTORS_ENABLED and operator/admin RBAC."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.auth import AuthPrincipal, require_lab_operator
from backend.app.config import settings
from backend.app.database import get_db
from backend.app.engines.compute_engine import compute_engine, serialize_node, serialize_site
from backend.app.engines.energy_engine import energy_engine
from backend.app.engines.policy_engine import policy_engine
from backend.app.models import Node, Site, utcnow
from backend.app.ws_hub import ws_hub

router = APIRouter(prefix="/api/lab", tags=["lab"])


@router.post("/clock/advance")
async def lab_advance_clock(
    payload: dict[str, Any],
    principal: AuthPrincipal = Depends(require_lab_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Advance simulated evening clock across eligible sites/nodes to demonstrate local weak-PC shutdown."""
    minutes = float(payload.get("minutes", 60.0))
    set_iso = payload.get("set_iso")
    site_id = payload.get("site_id")
    auto_trigger_off = bool(payload.get("trigger_evening_evaluation", True))

    cmd = {
        "command": "LAB_SIMULATE_EVENT",
        "kind": "advance_clock",
        "minutes": minutes,
        "set_iso": set_iso,
    }
    if site_id and site_id != "ALL" and ws_hub.is_gateway_connected(site_id):
        await ws_hub.send_gateway_frame(
            site_id,
            {"protocol_version": "2.0", "type": "LAB_SIMULATE_EVENT", "site_id": site_id, "payload": cmd},
        )
    elif settings.is_gateway_topology:
        await ws_hub.broadcast_all_gateways({"protocol_version": "2.0", "type": "LAB_SIMULATE_EVENT", "payload": cmd})

    # Also update simulated lab nodes when no external agents are driving them in unit/UI tests
    q = select(Node)
    if site_id and site_id != "ALL":
        q = q.where(Node.site_id == site_id)
    nodes = list((await db.execute(q)).scalars().all())
    affected: list[str] = []
    for n in nodes:
        if n.policy_group == "protected" or n.is_critical:
            continue
        if not settings.is_gateway_topology:
            await ws_hub.send_agent_command(n.node_id, cmd)
        if auto_trigger_off and n.policy_group == "energy_only" and n.hardware_class == "weak":
            if n.presence_state in {"idle", "logged_off"} and n.local_override_state != "SHUTDOWN_CANCELLED_BY_USER":
                if n.power_state == "on":
                    n.power_state = "shutdown_pending"
                    n.shutdown_warning_he = "העמדה תכובה לצורך חיסכון בחשמל בעוד 60 שניות. ניתן לבטל או לדחות."
                    n.last_decision_code = "SHUTDOWN_COUNTDOWN_STARTED"
                    n.last_decision_reason_he = n.shutdown_warning_he
                elif n.power_state == "shutdown_pending":
                    n.power_state = "simulated_off"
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
    principal: AuthPrincipal = Depends(require_lab_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    res = await compute_engine.handle_site_disconnected(db, site_id, reason=f"הדמיית ניתוק אתר ({principal.username})")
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
        reason_he=f"הוזרק ניתוק יזום של שער האתר {site_id}.",
    )
    await db.commit()
    return res


@router.post("/sites/{site_id}/reconnect")
async def lab_reconnect_site(
    site_id: str,
    principal: AuthPrincipal = Depends(require_lab_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    site = await db.get(Site, site_id)
    if site is None:
        raise HTTPException(status_code=404, detail="האתר לא נמצא")
    now = utcnow()
    site.gateway_connected = True
    site.gateway_last_seen_at = now
    site.status = "connected"
    site.reconnect_count += 1
    site.updated_at = now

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
            if n.policy_group == "compute_only" and n.presence_state == "idle":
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
    await ws_hub.send_agent_command(
        node_id,
        {"command": "LAB_SIMULATE_EVENT", "kind": "local_reclaim"},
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
    return res


@router.post("/nodes/{node_id}/presence")
async def lab_set_presence(
    node_id: str,
    payload: dict[str, Any],
    principal: AuthPrincipal = Depends(require_lab_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Update simulated local presence / cancel shutdown / make reserve donor locally eligible."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(status_code=404, detail="העמדה לא נמצאה")
    if node.policy_group == "protected" or node.is_critical:
        raise HTTPException(status_code=403, detail="עמדה מוגנת היא לקריאה בלבד.")

    presence_state = str(payload.get("presence_state", "idle"))
    idle_seconds = float(payload.get("idle_seconds", 2400.0 if presence_state in {"idle", "logged_off"} else 0.0))
    now = utcnow()

    await ws_hub.send_agent_command(
        node_id,
        {
            "command": "LAB_SIMULATE_EVENT",
            "kind": "set_presence",
            "presence_state": presence_state,
            "idle_seconds": idle_seconds,
            "unsaved_work_risk": payload.get("unsaved_work_risk"),
            "update_in_progress": payload.get("update_in_progress"),
            "os_inhibitor_active": payload.get("os_inhibitor_active"),
        },
        site_id=node.site_id,
        prefer_gateway=settings.is_gateway_topology,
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
        if node.policy_group == "compute_only" and node.hardware_class == "capable":
            node.offer_active = True
            node.offer_expires_at = now + timedelta(seconds=settings.offer_ttl_sec)
            node.offered_cpu_cores = node.enforceable_cpu_cores
            node.offered_ram_gb = min(node.enforceable_ram_gb, 1.5)
            node.execution_state = "offering"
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
    for n in nodes:
        if n.policy_group == "compute_only":
            n.cpu_percent = 93.0 if active else 7.0
            if active:
                n.offer_active = False
                n.offered_cpu_cores = 0.0
                n.last_decision_code = "HOST_CPU_OVERLOADED"
                n.last_decision_reason_he = "עומס CPU מקומי גבוה — הצעת העיבוד הושהתה."
            else:
                n.offer_active = True
                n.offered_cpu_cores = n.enforceable_cpu_cores
                n.offer_expires_at = utcnow() + timedelta(seconds=settings.offer_ttl_sec)
            n.updated_at = utcnow()
            await ws_hub.send_agent_command(
                n.node_id,
                {"command": "LAB_SIMULATE_EVENT", "kind": "overload", "active": active},
                site_id=site_id,
                prefer_gateway=settings.is_gateway_topology,
            )
    await db.commit()
    for n in nodes:
        await ws_hub.broadcast_dashboard("node_updated", serialize_node(n))
    return {"ok": True, "site_id": site_id, "overload_active": active}
