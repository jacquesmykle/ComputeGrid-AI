"""Energy router — live telemetry, cumulative kWh/₪ savings, node docs/Wh ranking, org scale simulator."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.database import get_db
from backend.app.engines.energy_engine import energy_engine
from backend.app.engines.policy_engine import policy_engine
from backend.app.models import EnergySnapshot, Node
from backend.app.schemas import (
    EnergySnapshotOut,
    OrgScaleSimulationRequest,
    OrgScaleSimulationResponse,
)

router = APIRouter(prefix="/api/energy", tags=["energy"])


@router.get("/telemetry")
async def get_energy_telemetry(
    limit: int = Query(default=60, ge=5, le=300),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    nodes_res = await db.execute(select(Node).order_by(Node.efficiency_docs_per_wh.desc()))
    nodes = list(nodes_res.scalars().all())
    summary = energy_engine.compute_cluster_power_summary(nodes)
    policy = await policy_engine.get_state(db)

    snaps_res = await db.execute(
        select(EnergySnapshot).order_by(EnergySnapshot.id.desc()).limit(limit)
    )
    snaps = list(snaps_res.scalars().all())
    snaps.reverse()

    latest = snaps[-1] if snaps else None
    ranking = [
        {
            "node_id": n.node_id,
            "display_name_he": n.display_name_he,
            "status": n.status,
            "efficiency_tier": n.efficiency_tier,
            "efficiency_docs_per_wh": round(n.efficiency_docs_per_wh, 1),
            "idle_watts": n.idle_watts,
            "load_watts": n.load_watts,
            "sleep_watts": n.sleep_watts,
            "estimated_watts": round(n.estimated_watts, 1),
            "is_critical": n.is_critical,
            "total_docs_processed": n.total_docs_processed,
            "total_energy_wh": round(n.total_energy_wh, 4),
        }
        for n in nodes
    ]

    return {
        "summary": summary,
        "tariff_ils_per_kwh": policy.tariff_ils_per_kwh,
        "max_cluster_power_watts": policy.max_cluster_power_watts,
        "cumulative_kwh": latest.cumulative_kwh if latest else 0.0,
        "cumulative_saved_kwh": latest.cumulative_saved_kwh if latest else 0.0,
        "cumulative_savings_ils": latest.cumulative_savings_ils if latest else 0.0,
        "snapshots": [EnergySnapshotOut.model_validate(s).model_dump(mode="json") for s in snaps],
        "efficiency_ranking": ranking,
    }


@router.post("/simulate", response_model=OrgScaleSimulationResponse)
async def simulate_org_scale(req: OrgScaleSimulationRequest) -> OrgScaleSimulationResponse:
    return energy_engine.simulate_enterprise_scale(req)
