"""Policy router — deterministic policy settings, immutable audit trail, and Latched Emergency Stop."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.agent_orchestrator.orchestrator import orchestrator
from backend.app.auth import (
    AuthPrincipal,
    require_admin,
    require_operator,
    require_viewer,
    verify_admin_reauthentication,
)
from backend.app.config import settings
from backend.app.database import get_db
from backend.app.engines.compute_engine import compute_engine
from backend.app.engines.policy_engine import policy_engine, serialize_policy_state
from backend.app.models import AgentLog, PolicyAudit
from backend.app.schemas import (
    KillSwitchRequest,
    PolicyAuditOut,
    PolicySettingsOut,
    PolicySettingsUpdateRequest,
)
from backend.app.ws_hub import ws_hub

router = APIRouter(prefix="/api/policy", tags=["policy"])


@router.get("/settings", response_model=PolicySettingsOut)
async def get_policy_settings(
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> PolicySettingsOut:
    state = await policy_engine.get_state(db)
    return PolicySettingsOut.model_validate(serialize_policy_state(state))


@router.put("/settings", response_model=PolicySettingsOut)
async def update_policy_settings(
    req: PolicySettingsUpdateRequest,
    principal: AuthPrincipal = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> PolicySettingsOut:
    state = await policy_engine.update_settings(
        db,
        max_cpu_percent=req.max_cpu_percent,
        max_cluster_power_watts=req.max_cluster_power_watts,
        clear_power_cap=req.clear_power_cap,
        max_concurrent_chunks_per_node=req.max_concurrent_chunks_per_node,
        tariff_ils_per_kwh=req.tariff_ils_per_kwh,
        allow_real_os_sleep=req.allow_real_os_sleep,
        actor=principal.username,
        actor_role=principal.role,
    )
    if req.max_cluster_power_watts is not None and not req.clear_power_cap:
        asyncio.create_task(
            orchestrator.handle_event(
                "POWER_CAP_CHANGED",
                {"max_cluster_power_watts": state.max_cluster_power_watts},
            )
        )
    elif req.clear_power_cap:
        asyncio.create_task(compute_engine.dispatch_pending_chunks(db))
    return PolicySettingsOut.model_validate(serialize_policy_state(state))


@router.post("/kill-switch")
async def toggle_kill_switch(
    req: KillSwitchRequest,
    principal: AuthPrincipal = Depends(require_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Activate (operator/admin) or explicitly release (admin + fresh re-authentication!) latched Emergency Stop."""
    if not req.active:
        # Releasing a latched Emergency Stop ALWAYS requires admin role + fresh admin re-authentication!
        if principal.role != "admin":
            raise HTTPException(
                status_code=403,
                detail="שחרור עצירת חירום מותר למנהל מערכת (admin) בלבד.",
            )
        if settings.auth_mode == "enforced":
            reauth = verify_admin_reauthentication(
                username=req.admin_username,
                password=req.admin_password,
                admin_token=req.admin_token,
            )
            if reauth is None:
                await policy_engine._record_audit(
                    db,
                    actor=principal.username,
                    actor_role=principal.role,
                    action="deactivate_kill_switch",
                    target_node_id=None,
                    approved=False,
                    rule_name="ADMIN_REAUTH_REQUIRED",
                    reason_he="שחרור עצירת חירום נחסם: נדרש אימות מנהל מערכת מחדש.",
                )
                await db.commit()
                raise HTTPException(
                    status_code=403,
                    detail="נדרש אימות מנהל מערכת מחדש (שם משתמש וסיסמת מנהל) כדי לשחרר את עצירת החירום.",
                )

    site_acks = await compute_engine.broadcast_emergency_stop(db, active=req.active, reason=req.reason)
    state = await policy_engine.set_kill_switch(
        db,
        active=req.active,
        reason=req.reason,
        actor=principal.username,
        actor_role=principal.role,
        site_acks=site_acks,
    )
    cancelled_jobs = 0
    if req.active:
        cancelled_jobs = await compute_engine.cancel_all_active_jobs(db, reason="EMERGENCY_STOP")
        log = AgentLog(
            actor=principal.username,
            actor_role=principal.role,
            reason_code="EMERGENCY_STOP_ACTIVATED",
            event_type="KILL_SWITCH",
            observation_he="הופעלה עצירת חירום גלובלית ננעלת!",
            reasoning_he="עצירת החירום ננעלת בבסיס הנתונים, מבטלת הצעות עיבוד, עוצרת משימות ועוקבת אחר אישורי אתרים.",
            decision_he=f"בוטלו {cancelled_jobs} משימות פעילות ונחסמו כל הפעולות עד לשחרור מנהל.",
            tool_name="kill_switch",
            policy_verdict="blocked",
            outcome_he="התבקשה עצירה מכלל השערים; אתרים מנותקים מסומנים כלא מאומתים עד לחיבור מחדש.",
            plan_changed=True,
            planner_mode="deterministic_fallback",
        )
        db.add(log)
        await db.commit()
        await db.refresh(log)
        await ws_hub.broadcast_dashboard(
            "agent_log",
            {
                "id": log.id,
                "timestamp": log.timestamp.isoformat(),
                "job_id": None,
                "site_id": None,
                "node_id": None,
                "actor": log.actor,
                "actor_role": log.actor_role,
                "reason_code": log.reason_code,
                "event_type": log.event_type,
                "observation_he": log.observation_he,
                "reasoning_he": log.reasoning_he,
                "decision_he": log.decision_he,
                "tool_name": log.tool_name,
                "tool_args_json": None,
                "policy_verdict": log.policy_verdict,
                "outcome_he": log.outcome_he,
                "plan_changed": log.plan_changed,
                "planner_mode": log.planner_mode,
            },
        )
    return {
        "ok": True,
        "kill_switch_active": state.kill_switch_active,
        "cancelled_jobs": cancelled_jobs,
        "site_acks": site_acks,
    }


@router.get("/audits", response_model=list[PolicyAuditOut])
async def list_policy_audits(
    site_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> list[PolicyAuditOut]:
    q = select(PolicyAudit).order_by(PolicyAudit.id.desc()).limit(limit)
    if site_id and site_id != "ALL":
        q = q.where(PolicyAudit.site_id == site_id)
    res = await db.execute(q)
    return [PolicyAuditOut.model_validate(a) for a in res.scalars().all()]
