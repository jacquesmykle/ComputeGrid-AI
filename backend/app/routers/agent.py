"""AI Orchestrator router — Hebrew NL goals, live decision log, planner status, final efficiency report."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.agent_orchestrator.orchestrator import orchestrator
from backend.app.database import get_db
from backend.app.models import AgentLog
from backend.app.schemas import AgentLogOut, FinalEfficiencyReport, GoalSubmitRequest

router = APIRouter(prefix="/api/agent", tags=["agent"])


@router.post("/goal")
async def submit_goal(
    req: GoalSubmitRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await orchestrator.submit_goal(db, req)


@router.get("/logs", response_model=list[AgentLogOut])
async def list_agent_logs(
    limit: int = Query(default=100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
) -> list[AgentLogOut]:
    res = await db.execute(select(AgentLog).order_by(AgentLog.id.desc()).limit(limit))
    rows = list(res.scalars().all())
    rows.reverse()
    return [AgentLogOut.model_validate(r) for r in rows]


@router.get("/status")
async def get_planner_status() -> dict[str, Any]:
    return await orchestrator.get_planner_status()


@router.get("/report", response_model=FinalEfficiencyReport)
async def get_efficiency_report(
    job_id: Optional[str] = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> FinalEfficiencyReport:
    return await orchestrator.get_final_report(db, job_id=job_id)
