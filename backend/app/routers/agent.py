"""AI Orchestrator router — Hebrew NL goals, live decision log, planner status, read-only report."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.agent_orchestrator.orchestrator import orchestrator
from backend.app.auth import AuthPrincipal, require_operator, require_viewer
from backend.app.database import get_db
from backend.app.models import AgentLog
from backend.app.schemas import AgentLogOut, FinalEfficiencyReport, GoalSubmitRequest

router = APIRouter(prefix="/api/agent", tags=["agent"])


@router.post("/goal")
async def submit_goal(
    req: GoalSubmitRequest,
    principal: AuthPrincipal = Depends(require_operator),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await orchestrator.submit_goal(db, req, actor=principal.username, actor_role=principal.role)


@router.get("/logs", response_model=list[AgentLogOut])
async def list_agent_logs(
    site_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> list[AgentLogOut]:
    q = select(AgentLog).order_by(AgentLog.id.desc()).limit(limit)
    if site_id and site_id != "ALL":
        q = q.where(AgentLog.site_id == site_id)
    rows = list((await db.execute(q)).scalars().all())
    rows.reverse()
    return [AgentLogOut.model_validate(r) for r in rows]


@router.get("/status")
async def get_planner_status(
    _principal: AuthPrincipal = Depends(require_viewer),
) -> dict[str, Any]:
    return await orchestrator.get_planner_status()


@router.get("/report", response_model=FinalEfficiencyReport)
async def get_efficiency_report(
    job_id: str | None = Query(default=None),
    site_scope: str = Query(default="ALL"),
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> FinalEfficiencyReport:
    return await orchestrator.get_final_report(db, job_id=job_id, site_scope=site_scope)
