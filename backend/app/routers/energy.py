"""Energy router — site-scoped telemetry, interval-locked accounting & strict versioned v2/legacy_v1 simulator."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.auth import AuthPrincipal, require_viewer
from backend.app.database import get_db
from backend.app.engines.energy_engine import energy_engine
from backend.app.engines.policy_engine import policy_engine
from backend.app.models import EnergySnapshot, Node
from backend.app.schemas import (
    EnergySnapshotOut,
    FinancialSimulationRequestV2,
    LegacyOrgScaleSimulationRequest,
    OrgScaleSimulationResponse,
)

router = APIRouter(prefix="/api/energy", tags=["energy"])

LEGACY_ONLY_KEYS = frozenset(
    {
        "workstations",
        "idle_percent",
        "free_cores_per_machine",
        "idle_hours_per_day",
        "idle_watts",
        "sleep_watts",
        "days_per_month",
    }
)
V2_ONLY_KEYS = frozenset(
    {
        "total_workstations",
        "eligible_weak_count",
        "protected_count",
        "eligible_strong_count",
        "unclassified_count",
        "sites",
        "days",
        "successful_off_fraction",
        "hours_off",
        "baseline_weak_w",
        "off_w",
        "available_fraction",
        "idle_window_hours",
        "offered_cores_per_pc",
        "utilized_fraction",
        "useful_fraction",
        "compute_w",
        "donor_baseline_w",
        "added_infrastructure_kwh",
        "displaced_equivalent_units",
        "validated_marginal_rate_ils",
        "other_incremental_costs_ils",
    }
)


@router.get("/telemetry")
async def get_energy_telemetry(
    site_id: str = Query(default="ALL"),
    limit: int = Query(default=60, ge=5, le=300),
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    q = select(Node).order_by(Node.efficiency_docs_per_wh.desc())
    if site_id != "ALL":
        q = q.where(Node.site_id == site_id)
    nodes = list((await db.execute(q)).scalars().all())
    summary = energy_engine.compute_cluster_power_summary(nodes)
    policy = await policy_engine.get_state(db)
    accounting = await energy_engine.get_persisted_totals(db, site_id=site_id)

    snaps = list(
        (
            await db.execute(
                select(EnergySnapshot)
                .where(EnergySnapshot.site_id == site_id)
                .order_by(EnergySnapshot.id.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    snaps.reverse()

    latest = snaps[-1] if snaps else None
    ranking = [
        {
            "node_id": n.node_id,
            "site_id": n.site_id,
            "display_name_he": n.display_name_he,
            "status": n.status,
            "policy_group": n.policy_group,
            "efficiency_tier": n.efficiency_tier,
            "efficiency_docs_per_wh": round(n.efficiency_docs_per_wh, 1),
            "idle_watts": n.idle_watts,
            "load_watts": n.load_watts,
            "sleep_watts": n.sleep_watts,
            "off_watts": n.off_watts,
            "estimated_watts": round(n.estimated_watts, 1),
            "is_critical": n.is_critical,
            "total_docs_processed": n.total_docs_processed,
            "total_energy_wh": round(n.total_energy_wh, 4),
        }
        for n in nodes
    ]

    return {
        "site_id": site_id,
        "summary": summary,
        "accounting": accounting,
        "tariff_ils_per_kwh": policy.tariff_ils_per_kwh,
        "max_cluster_power_watts": policy.max_cluster_power_watts,
        "cumulative_kwh": latest.cumulative_kwh if latest else 0.0,
        "cumulative_saved_kwh": accounting["net_saved_kwh"],
        "cumulative_savings_ils": accounting["net_electricity_ils"],
        "coverage_pct": accounting["avg_coverage_pct"],
        "snapshots": [EnergySnapshotOut.model_validate(s).model_dump(mode="json") for s in snaps],
        "efficiency_ranking": ranking,
    }


@router.get("/accounting")
async def get_energy_accounting(
    site_id: str = Query(default="ALL"),
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await energy_engine.get_persisted_totals(db, site_id=site_id)


@router.post("/simulate", response_model=OrgScaleSimulationResponse)
async def simulate_org_scale(
    raw_body: dict[str, Any] = Body(default_factory=dict),
    _principal: AuthPrincipal = Depends(require_viewer),
) -> OrgScaleSimulationResponse:
    """Strictly validate versioned financial simulation request; reject unknown fields or conflicting aliases."""
    keys = set(raw_body.keys())
    has_legacy = bool(keys & LEGACY_ONLY_KEYS)
    has_v2 = bool(keys & V2_ONLY_KEYS)
    explicit_ver = raw_body.get("schema_version")

    if has_legacy and has_v2:
        raise HTTPException(
            status_code=422,
            detail="Conflicting legacy_v1 and v2 fields in the same request.",
        )

    use_legacy = explicit_ver == "legacy_v1" or (explicit_ver is None and has_legacy)
    try:
        if use_legacy:
            parsed_legacy = LegacyOrgScaleSimulationRequest.model_validate(raw_body)
            return energy_engine.simulate_legacy_v1(parsed_legacy)
        parsed_v2 = FinancialSimulationRequestV2.model_validate(raw_body)
        return energy_engine.simulate_v2(parsed_v2)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()) from exc
