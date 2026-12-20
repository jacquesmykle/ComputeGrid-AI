"""Policy router — deterministic policy settings, immutable audit trail, and Global Kill Switch."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.agent_orchestrator.orchestrator import orchestrator
from backend.app.database import get_db
from backend.app.engines.compute_engine import compute_engine
from backend.app.engines.policy_engine import policy_engine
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
async def get_policy_settings(db: AsyncSession = Depends(get_db)) -> PolicySettingsOut:
    state = await policy_engine.get_state(db)
    return PolicySettingsOut.model_validate(state)


@router.put("/settings", response_model=PolicySettingsOut)
async def update_policy_settings(
    req: PolicySettingsUpdateRequest,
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
        actor="api_user",
    )
    if req.max_cluster_power_watts is not None and not req.clear_power_cap:
        asyncio.create_task(
            orchestrator.handle_event(
                "POWER_CAP_CHANGED",
                {"max_cluster_power_watts": state.max_cluster_power_watts},
            )
        )
    return PolicySettingsOut.model_validate(state)


@router.post("/kill-switch")
async def toggle_kill_switch(
    req: KillSwitchRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    state = await policy_engine.set_kill_switch(db, active=req.active, reason=req.reason, actor="api_user")
    cancelled_jobs = 0
    if req.active:
        cancelled_jobs = await compute_engine.cancel_all_active_jobs(db, reason=req.reason)
        log = AgentLog(
            event_type="KILL_SWITCH",
            observation_he="הופעלה השבתת חירום גלובלית מלוח הבקרה!",
            reasoning_he="מתג החירום הדטרמיניסטי גובר מיידית על כל משימות הסוכן ומעביר עמדות למצב בטוח.",
            decision_he=f"בוטלו {cancelled_jobs} משימות פעילות ונחסמו כל פעולות הסוכן.",
            tool_name="kill_switch",
            policy_verdict="blocked",
            outcome_he="כל העמדות שוחררו בהצלחה למצב בטוח.",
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
    }


@router.get("/audits", response_model=list[PolicyAuditOut])
async def list_policy_audits(
    limit: int = Query(default=100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
) -> list[PolicyAuditOut]:
    res = await db.execute(select(PolicyAudit).order_by(PolicyAudit.id.desc()).limit(limit))
    return [PolicyAuditOut.model_validate(a) for a in res.scalars().all()]
