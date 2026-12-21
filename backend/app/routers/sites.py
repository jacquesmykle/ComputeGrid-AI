"""Sites & Compute Offers router — gateway health, site-scoped summaries, and active offers."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.auth import AuthPrincipal, require_viewer
from backend.app.database import get_db
from backend.app.engines.compute_engine import serialize_node, serialize_site
from backend.app.engines.energy_engine import energy_engine
from backend.app.models import ComputeOffer, Node, Site
from backend.app.schemas import ComputeOfferOut

router = APIRouter(prefix="/api", tags=["sites"])


@router.get("/sites")
async def list_sites(
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    sites = list((await db.execute(select(Site).order_by(Site.site_id.asc()))).scalars().all())
    nodes = list((await db.execute(select(Node))).scalars().all())
    out: list[dict[str, Any]] = []
    for s in sites:
        snodes = [n for n in nodes if n.site_id == s.site_id]
        summary = energy_engine.compute_cluster_power_summary(snodes)
        totals = await energy_engine.get_persisted_totals(db, site_id=s.site_id)
        out.append(
            {
                **serialize_site(s),
                "total_nodes": len(snodes),
                "connected_nodes": sum(1 for n in snodes if n.connected),
                "active_offers": sum(1 for n in snodes if n.offer_active),
                "offered_cpu_cores": round(sum(n.offered_cpu_cores for n in snodes if n.offer_active), 2),
                "power_summary": summary,
                "accounting": totals,
            }
        )
    return out


@router.get("/sites/{site_id}")
async def get_site_detail(
    site_id: str,
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    site = await db.get(Site, site_id)
    if site is None:
        raise HTTPException(status_code=404, detail="האתר לא נמצא")
    nodes = list(
        (await db.execute(select(Node).where(Node.site_id == site_id).order_by(Node.node_id.asc()))).scalars().all()
    )
    offers = list(
        (
            await db.execute(
                select(ComputeOffer)
                .where(ComputeOffer.site_id == site_id, ComputeOffer.status.in_(["active", "reserved"]))
                .order_by(ComputeOffer.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return {
        "site": serialize_site(site),
        "power_summary": energy_engine.compute_cluster_power_summary(nodes),
        "accounting": await energy_engine.get_persisted_totals(db, site_id=site_id),
        "nodes": [serialize_node(n) for n in nodes],
        "offers": [ComputeOfferOut.model_validate(o).model_dump(mode="json") for o in offers],
    }


@router.get("/offers")
async def list_offers(
    site_id: str | None = Query(default=None),
    _principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    q = (
        select(ComputeOffer)
        .where(ComputeOffer.status.in_(["active", "reserved"]))
        .order_by(ComputeOffer.created_at.desc())
    )
    if site_id and site_id != "ALL":
        q = q.where(ComputeOffer.site_id == site_id)
    rows = list((await db.execute(q)).scalars().all())
    return [ComputeOfferOut.model_validate(o).model_dump(mode="json") for o in rows]
