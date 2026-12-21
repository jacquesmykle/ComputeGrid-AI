"""Single authoritative Energy & Financial Accounting Engine.

Covers:
1. Live interval-based accounting persisted in `energy_intervals` (tariff-locked per interval,
   coverage tracking, never crediting outages as savings, persists across Master restarts).
2. Repaired legacy v1 enterprise calculator (rejects unknown/conflicting fields; exact 3.0M verification).
3. Disjoint, site-aware v2 financial & capacity calculator separating:
   - Weak PC local shutdown gross electricity savings
   - Strong PC compute donor extra electricity consumption + infrastructure overhead
   - Net electricity kWh & ₪ (transparently displaying negative costs without clamping to 0!)
   - Optional avoided compute spend (defaults to 0 unless verified rate & demand are given)
   - Offered vs useful CPU core-hours, separate verified GPU-hours, usable RAM GiB
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import settings
from backend.app.metrics import ACCOUNTING_COVERAGE_PCT, MODELED_POWER_WATTS
from backend.app.models import EnergyInterval, EnergySnapshot, Node, SystemPolicyState, utcnow
from backend.app.schemas import (
    FinancialSimulationRequestV2,
    LegacyOrgScaleSimulationRequest,
    OrgScaleSimulationResponse,
    PeriodFinancialMetrics,
    SiteFinancialBreakdown,
    SiteMixInput,
)
from backend.app.ws_hub import ws_hub

DEFAULT_TARIFF_NOTE_HE = "תעריף החשמל (₪0.62/kWh כברירת מחדל) הוא דוגמה ניתנת לעריכה ואינו תעריף מאומת."


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


class EnergyEngine:
    def __init__(self) -> None:
        self._last_snapshot_at: dict[str, datetime] = {}

    def reset_counters(self) -> None:
        self._last_snapshot_at.clear()

    @staticmethod
    def calculate_node_watts(
        status: str,
        idle_watts: float,
        load_watts: float,
        sleep_watts: float,
        cpu_percent: float,
        *,
        power_state: str | None = None,
        off_watts: float = 2.0,
    ) -> float:
        """Modeled live node wattage clearly distinguishing planned off/sleep vs unknown outage."""
        if status in {"offline", "error"}:
            return 0.0
        if power_state in {"simulated_off", "confirmed_off"}:
            return round(off_watts, 2)
        if status == "sleep":
            return round(sleep_watts, 2)
        clamped_cpu = max(0.0, min(100.0, cpu_percent))
        watts = idle_watts + (load_watts - idle_watts) * (clamped_cpu / 100.0)
        return round(watts, 2)

    @staticmethod
    def calculate_efficiency_docs_per_wh(docs_per_sec: float, load_watts: float) -> float:
        if load_watts <= 0:
            return 0.0
        docs_per_hour = max(0.0, docs_per_sec) * 3600.0
        return round(docs_per_hour / load_watts, 2)

    @staticmethod
    def compute_cluster_power_summary(nodes: list[Node]) -> dict[str, Any]:
        """Compute honest instantaneous power summary without crediting outages as energy savings."""
        actual_watts = 0.0
        baseline_watts = 0.0
        shutdown_saved_watts = 0.0
        extra_compute_watts = 0.0

        counts = {
            "processing": 0,
            "available": 0,
            "user_active": 0,
            "sleep": 0,
            "offline": 0,
            "protected": 0,
            "simulated_off": 0,
            "shutdown_pending": 0,
        }
        known_nodes = 0
        unknown_nodes = 0

        for node in nodes:
            if node.policy_group == "protected" or node.is_critical:
                counts["protected"] += 1

            # Outage / disconnected machines are UNKNOWN telemetry — NEVER infer energy savings from them!
            if node.status in {"offline", "error"} or node.connection_state == "offline":
                counts["offline"] += 1
                unknown_nodes += 1
                continue

            known_nodes += 1
            actual_watts += node.estimated_watts

            if node.power_state in {"simulated_off", "confirmed_off"} or node.status == "sleep":
                counts["sleep"] += 1
                if node.power_state in {"simulated_off", "confirmed_off"}:
                    counts["simulated_off"] += 1
                baseline_watts += node.idle_watts
                shutdown_saved_watts += max(0.0, node.idle_watts - node.estimated_watts)
            elif node.status == "processing":
                counts["processing"] += 1
                # Matched unmanaged baseline: machine sat idle without extra compute load
                baseline_watts += node.idle_watts
                extra_compute_watts += max(0.0, node.estimated_watts - node.idle_watts)
            elif node.status == "user_active":
                counts["user_active"] += 1
                baseline_watts += node.estimated_watts
            else:
                counts["available"] += 1
                if node.power_state == "shutdown_pending":
                    counts["shutdown_pending"] += 1
                baseline_watts += node.estimated_watts

        total_nodes = len(nodes)
        coverage_pct = round((known_nodes / total_nodes) * 100.0, 1) if total_nodes > 0 else 0.0
        net_saved_watts = round(shutdown_saved_watts - extra_compute_watts, 2)
        active_nodes = counts["processing"] + counts["available"] + counts["user_active"]

        return {
            "actual_watts": round(actual_watts, 2),
            "baseline_watts": round(baseline_watts, 2),
            "saved_watts_now": net_saved_watts,
            "shutdown_saved_watts_now": round(shutdown_saved_watts, 2),
            "extra_compute_watts_now": round(extra_compute_watts, 2),
            "coverage_pct": coverage_pct,
            "unknown_nodes": unknown_nodes,
            "active_nodes": active_nodes,
            **counts,
        }

    async def get_persisted_totals(self, session: AsyncSession, site_id: str = "ALL") -> dict[str, Any]:
        """Sum persistent interval-locked accounting rows (survives Master restarts & tariff changes)."""
        stmt = select(
            func.coalesce(func.sum(EnergyInterval.duration_sec), 0.0),
            func.coalesce(func.sum(EnergyInterval.shutdown_saved_kwh), 0.0),
            func.coalesce(func.sum(EnergyInterval.extra_compute_kwh), 0.0),
            func.coalesce(func.sum(EnergyInterval.net_saved_kwh), 0.0),
            func.coalesce(func.sum(EnergyInterval.net_electricity_ils), 0.0),
            func.coalesce(func.avg(EnergyInterval.coverage_pct), 100.0),
            func.count(EnergyInterval.id),
        ).where(EnergyInterval.site_id == site_id)
        row = (await session.execute(stmt)).one()
        return {
            "site_id": site_id,
            "total_duration_sec": round(float(row[0]), 2),
            "shutdown_saved_kwh": round(float(row[1]), 6),
            "gross_shutdown_saved_kwh": round(float(row[1]), 6),
            "extra_compute_kwh": round(float(row[2]), 6),
            "net_saved_kwh": round(float(row[3]), 6),
            "net_electricity_ils": round(float(row[4]), 5),
            "avg_coverage_pct": round(float(row[5]), 1) if int(row[6]) > 0 else 100.0,
            "interval_count": int(row[6]),
        }

    async def record_snapshot(
        self,
        session: AsyncSession,
        *,
        interval_sec: float | None = None,
    ) -> EnergySnapshot:
        """Persist interval-locked accounting per site and fleet-wide, then broadcast snapshot."""
        result = await session.execute(select(Node))
        nodes = list(result.scalars().all())
        policy = await session.get(SystemPolicyState, 1)
        tariff = policy.tariff_ils_per_kwh if policy else settings.tariff_ils_per_kwh
        now = utcnow()

        # Partition by site + aggregate "ALL"
        scopes: dict[str, list[Node]] = {"ALL": nodes}
        for n in nodes:
            scopes.setdefault(n.site_id, []).append(n)

        fleet_snapshot: EnergySnapshot | None = None

        for scope_id, scope_nodes in scopes.items():
            summary = self.compute_cluster_power_summary(scope_nodes)

            # Determine true elapsed interval from DB if restarted
            prev_ts = self._last_snapshot_at.get(scope_id)
            if prev_ts is None:
                last_iv_res = await session.execute(
                    select(EnergyInterval)
                    .where(EnergyInterval.site_id == scope_id)
                    .order_by(EnergyInterval.id.desc())
                    .limit(1)
                )
                last_iv = last_iv_res.scalar_one_or_none()
                if last_iv is not None:
                    prev_ts = _ensure_utc(last_iv.ended_at)

            if interval_sec is not None:
                dt_sec = max(0.2, float(interval_sec))
                started_at = now - timedelta(seconds=dt_sec)
            elif prev_ts is None:
                dt_sec = settings.heartbeat_interval_sec
                started_at = now - timedelta(seconds=dt_sec)
            else:
                raw_dt = (now - prev_ts).total_seconds()
                # Cap single unmonitored downtime gap at 15s (larger gaps are unmonitored/unknown)
                dt_sec = max(0.2, min(15.0, raw_dt))
                started_at = now - timedelta(seconds=dt_sec)
            self._last_snapshot_at[scope_id] = now

            dt_hours = dt_sec / 3600.0
            shutdown_saved_kwh = (summary["shutdown_saved_watts_now"] / 1000.0) * dt_hours
            extra_compute_kwh = (summary["extra_compute_watts_now"] / 1000.0) * dt_hours
            net_saved_kwh = shutdown_saved_kwh - extra_compute_kwh
            # Interval-locked tariff: changing tariff later NEVER rewrites past intervals!
            net_ils = net_saved_kwh * tariff
            source_label = "unknown_outage" if summary["coverage_pct"] == 0.0 else "modeled_from_live_state"

            interval = EnergyInterval(
                site_id=scope_id,
                started_at=started_at,
                ended_at=now,
                duration_sec=round(dt_sec, 3),
                tariff_ils_per_kwh=tariff,
                managed_watts=summary["actual_watts"],
                baseline_watts=summary["baseline_watts"],
                shutdown_saved_kwh=round(shutdown_saved_kwh, 7),
                extra_compute_kwh=round(extra_compute_kwh, 7),
                net_saved_kwh=round(net_saved_kwh, 7),
                net_electricity_ils=round(net_ils, 6),
                coverage_pct=summary["coverage_pct"],
                unknown_nodes=summary["unknown_nodes"],
                source=source_label,
            )
            session.add(interval)
            await session.flush()

            totals = await self.get_persisted_totals(session, site_id=scope_id)
            managed_kwh_res = await session.execute(
                select(
                    func.coalesce(
                        func.sum((EnergyInterval.managed_watts / 1000.0) * (EnergyInterval.duration_sec / 3600.0)), 0.0
                    )
                ).where(EnergyInterval.site_id == scope_id)
            )
            cum_managed_kwh = float(managed_kwh_res.scalar_one())

            snap = EnergySnapshot(
                site_id=scope_id,
                actual_watts=summary["actual_watts"],
                baseline_watts=summary["baseline_watts"],
                active_nodes=summary["active_nodes"],
                processing_nodes=summary["processing"],
                available_nodes=summary["available"],
                user_active_nodes=summary["user_active"],
                sleep_nodes=summary["sleep"],
                offline_nodes=summary["offline"],
                protected_nodes=summary["protected"],
                coverage_pct=summary["coverage_pct"],
                unknown_nodes=summary["unknown_nodes"],
                cumulative_kwh=round(cum_managed_kwh, 6),
                cumulative_saved_kwh=round(totals["net_saved_kwh"], 6),
                cumulative_savings_ils=round(totals["net_electricity_ils"], 5),
                source=source_label,
            )
            session.add(snap)
            await session.flush()

            # Update Prometheus gauges
            MODELED_POWER_WATTS.labels(site_id=scope_id, series="actual").set(summary["actual_watts"])
            MODELED_POWER_WATTS.labels(site_id=scope_id, series="baseline").set(summary["baseline_watts"])
            ACCOUNTING_COVERAGE_PCT.labels(site_id=scope_id).set(summary["coverage_pct"])

            if scope_id == "ALL":
                fleet_snapshot = snap

        await session.commit()
        if fleet_snapshot is None:
            raise RuntimeError("Missing fleet energy snapshot after capture")
        await session.refresh(fleet_snapshot)

        await ws_hub.broadcast_dashboard(
            "energy_snapshot",
            {
                "id": fleet_snapshot.id,
                "timestamp": fleet_snapshot.timestamp.isoformat(),
                "site_id": fleet_snapshot.site_id,
                "actual_watts": fleet_snapshot.actual_watts,
                "baseline_watts": fleet_snapshot.baseline_watts,
                "active_nodes": fleet_snapshot.active_nodes,
                "processing_nodes": fleet_snapshot.processing_nodes,
                "available_nodes": fleet_snapshot.available_nodes,
                "user_active_nodes": fleet_snapshot.user_active_nodes,
                "sleep_nodes": fleet_snapshot.sleep_nodes,
                "offline_nodes": fleet_snapshot.offline_nodes,
                "protected_nodes": fleet_snapshot.protected_nodes,
                "coverage_pct": fleet_snapshot.coverage_pct,
                "unknown_nodes": fleet_snapshot.unknown_nodes,
                "cumulative_kwh": fleet_snapshot.cumulative_kwh,
                "cumulative_saved_kwh": fleet_snapshot.cumulative_saved_kwh,
                "cumulative_savings_ils": fleet_snapshot.cumulative_savings_ils,
                "source": fleet_snapshot.source,
            },
        )
        return fleet_snapshot

    @staticmethod
    def simulate_legacy_v1(req: LegacyOrgScaleSimulationRequest) -> OrgScaleSimulationResponse:
        """Repaired legacy v1 calculator with exact canonical fields (e.g. 20k * 25% * 2 * 10 * 30 = 3,000,000)."""
        available = int(round(req.workstations * (req.idle_percent / 100.0)))
        total_free_cores = float(available * req.free_cores_per_machine)
        daily_core_hours = float(total_free_cores * req.idle_hours_per_day)
        monthly_core_hours = daily_core_hours * req.days_per_month
        monthly_core_hours_millions = round(monthly_core_hours / 1_000_000.0, 2)

        watts_saved_per_pc = max(0.0, req.idle_watts - req.sleep_watts)
        daily_kwh_saved = available * (watts_saved_per_pc / 1000.0) * req.idle_hours_per_day
        monthly_kwh_saved = daily_kwh_saved * req.days_per_month
        annual_kwh_saved = daily_kwh_saved * 365.0

        daily_savings_ils = daily_kwh_saved * req.tariff_ils_per_kwh
        monthly_savings_ils = monthly_kwh_saved * req.tariff_ils_per_kwh
        annual_savings_ils = annual_kwh_saved * req.tariff_ils_per_kwh

        return OrgScaleSimulationResponse(
            schema_version="legacy_v1",
            scenario_preset="legacy_compat",
            is_hypothetical=True,
            measurement_source="legacy_theoretical_capacity",
            workstations=req.workstations,
            available_workstations=available,
            total_free_cores=total_free_cores,
            daily_core_hours=round(daily_core_hours, 2),
            monthly_core_hours=round(monthly_core_hours, 2),
            monthly_core_hours_millions=monthly_core_hours_millions,
            daily_kwh_saved=round(daily_kwh_saved, 2),
            monthly_kwh_saved=round(monthly_kwh_saved, 2),
            annual_kwh_saved=round(annual_kwh_saved, 2),
            daily_savings_ils=round(daily_savings_ils, 2),
            monthly_savings_ils=round(monthly_savings_ils, 2),
            annual_savings_ils=round(annual_savings_ils, 2),
            tariff_ils_per_kwh=req.tariff_ils_per_kwh,
            assumptions=req.model_dump(),
            tariff_note_he=DEFAULT_TARIFF_NOTE_HE,
            disclaimer_he=(
                "חישוב תאימות לאחור (legacy_v1) — קיבולת תיאורטית עליונה בלבד. "
                "לתחשיב כלכלי מדויק המפריד עמדות חלשות, חזקות ומוגנות יש להשתמש בסכימת v2."
            ),
        )

    @staticmethod
    def _calc_site_period(
        *,
        eligible_weak_count: int,
        eligible_strong_count: int,
        successful_off_fraction: float,
        hours_off: float,
        baseline_weak_w: float,
        off_w: float,
        available_fraction: float,
        idle_window_hours: float,
        offered_cores_per_pc: float,
        usable_ram_gib_per_pc: float,
        utilized_fraction: float,
        useful_fraction: float,
        compute_w: float,
        donor_baseline_w: float,
        verified_gpu_hours: float,
        added_infrastructure_kwh: float,
        tariff_ils_per_kwh: float,
        displaced_equivalent_units: float,
        validated_marginal_rate_ils: float,
        other_incremental_costs_ils: float,
        calendar_days: int,
        period_label: str,
    ) -> PeriodFinancialMetrics:
        """Exact v2 formulas matching Section 5 specification verbatim."""
        off_pc_hours = eligible_weak_count * successful_off_fraction * hours_off * calendar_days
        gross_saved_kwh = off_pc_hours * (baseline_weak_w - off_w) / 1000.0

        offered_pc_hours = eligible_strong_count * available_fraction * idle_window_hours * calendar_days
        offered_core_hours = offered_pc_hours * offered_cores_per_pc
        running_pc_hours = offered_pc_hours * utilized_fraction
        useful_core_hours = running_pc_hours * offered_cores_per_pc * useful_fraction
        extra_compute_kwh = running_pc_hours * (compute_w - donor_baseline_w) / 1000.0

        net_saved_kwh = gross_saved_kwh - extra_compute_kwh - added_infrastructure_kwh
        net_electricity_ils = net_saved_kwh * tariff_ils_per_kwh

        # Cap displaced spend by actual useful work delivered and zero out unless validated rate > 0
        capped_displaced = (
            min(displaced_equivalent_units, useful_core_hours) if validated_marginal_rate_ils > 0 else 0.0
        )
        avoided_compute_ils = capped_displaced * validated_marginal_rate_ils
        net_benefit_ils = net_electricity_ils + avoided_compute_ils - other_incremental_costs_ils

        return PeriodFinancialMetrics(
            period_label=period_label,  # type: ignore[arg-type]
            calendar_days=calendar_days,
            off_pc_hours=round(off_pc_hours, 2),
            gross_saved_kwh=round(gross_saved_kwh, 3),
            offered_pc_hours=round(offered_pc_hours, 2),
            offered_core_hours=round(offered_core_hours, 2),
            running_pc_hours=round(running_pc_hours, 2),
            useful_core_hours=round(useful_core_hours, 2),
            verified_gpu_hours=round(verified_gpu_hours, 2),
            usable_ram_gib_total=round(eligible_strong_count * available_fraction * usable_ram_gib_per_pc, 2),
            extra_compute_kwh=round(extra_compute_kwh, 3),
            added_infrastructure_kwh=round(added_infrastructure_kwh, 3),
            net_saved_kwh=round(net_saved_kwh, 3),
            net_electricity_ils=round(net_electricity_ils, 2),
            avoided_compute_ils=round(avoided_compute_ils, 2),
            other_incremental_costs_ils=round(other_incremental_costs_ils, 2),
            net_benefit_ils=round(net_benefit_ils, 2),
        )

    @classmethod
    def simulate_v2(cls, req: FinancialSimulationRequestV2) -> OrgScaleSimulationResponse:
        """Authoritative disjoint per-site & fleet financial + capacity calculator."""
        site_inputs: list[SiteMixInput] = (
            list(req.sites)
            if req.sites
            else [
                SiteMixInput(
                    site_id="ALL",
                    label_he="כלל הארגון",
                    total_workstations=req.total_workstations,
                    eligible_weak_count=req.eligible_weak_count,
                    protected_count=req.protected_count,
                    eligible_strong_count=req.eligible_strong_count,
                    unclassified_count=req.unclassified_count,
                    successful_off_fraction=req.successful_off_fraction,
                    available_fraction=req.available_fraction,
                    utilized_fraction=req.utilized_fraction,
                    tariff_ils_per_kwh=req.tariff_ils_per_kwh,
                )
            ]
        )

        total_ws = sum(s.total_workstations for s in site_inputs)
        total_weak = sum(s.eligible_weak_count for s in site_inputs)
        total_prot = sum(s.protected_count for s in site_inputs)
        total_strong = sum(s.eligible_strong_count for s in site_inputs)
        total_unclass = sum(s.unclassified_count for s in site_inputs)

        # Allocate shared monthly infra/displaced/other costs proportionally by site size (counted once across fleet!)
        site_breakdowns: list[SiteFinancialBreakdown] = []
        agg_monthly_fields: dict[str, float] = {
            "off_pc_hours": 0.0,
            "gross_saved_kwh": 0.0,
            "offered_pc_hours": 0.0,
            "offered_core_hours": 0.0,
            "running_pc_hours": 0.0,
            "useful_core_hours": 0.0,
            "verified_gpu_hours": 0.0,
            "usable_ram_gib_total": 0.0,
            "extra_compute_kwh": 0.0,
            "added_infrastructure_kwh": 0.0,
            "net_saved_kwh": 0.0,
            "net_electricity_ils": 0.0,
            "avoided_compute_ils": 0.0,
            "other_incremental_costs_ils": 0.0,
            "net_benefit_ils": 0.0,
        }

        for s in site_inputs:
            weight = (s.total_workstations / total_ws) if total_ws > 0 else (1.0 / max(1, len(site_inputs)))
            s_tariff = s.tariff_ils_per_kwh if s.tariff_ils_per_kwh is not None else req.tariff_ils_per_kwh
            m = cls._calc_site_period(
                eligible_weak_count=s.eligible_weak_count,
                eligible_strong_count=s.eligible_strong_count,
                successful_off_fraction=(
                    s.successful_off_fraction if s.successful_off_fraction is not None else req.successful_off_fraction
                ),
                hours_off=req.hours_off,
                baseline_weak_w=req.baseline_weak_w,
                off_w=req.off_w,
                available_fraction=(
                    s.available_fraction if s.available_fraction is not None else req.available_fraction
                ),
                idle_window_hours=req.idle_window_hours,
                offered_cores_per_pc=req.offered_cores_per_pc,
                usable_ram_gib_per_pc=req.usable_ram_gib_per_pc,
                utilized_fraction=(s.utilized_fraction if s.utilized_fraction is not None else req.utilized_fraction),
                useful_fraction=req.useful_fraction,
                compute_w=req.compute_w,
                donor_baseline_w=req.donor_baseline_w,
                verified_gpu_hours=req.verified_gpu_hours * weight,
                added_infrastructure_kwh=req.added_infrastructure_kwh * weight,
                tariff_ils_per_kwh=s_tariff,
                displaced_equivalent_units=req.displaced_equivalent_units * weight,
                validated_marginal_rate_ils=req.validated_marginal_rate_ils,
                other_incremental_costs_ils=req.other_incremental_costs_ils * weight,
                calendar_days=req.days,
                period_label="monthly",
            )
            site_breakdowns.append(
                SiteFinancialBreakdown(
                    site_id=s.site_id,
                    label_he=s.label_he,
                    total_workstations=s.total_workstations,
                    eligible_weak_count=s.eligible_weak_count,
                    protected_count=s.protected_count,
                    eligible_strong_count=s.eligible_strong_count,
                    unclassified_count=s.unclassified_count,
                    tariff_ils_per_kwh=s_tariff,
                    monthly=m,
                )
            )
            for k in agg_monthly_fields:
                agg_monthly_fields[k] += float(getattr(m, k))

        monthly = PeriodFinancialMetrics(
            period_label="monthly",
            calendar_days=req.days,
            **{
                k: round(v, 2 if k.endswith("_ils") or k.endswith("_hours") or k.endswith("_total") else 3)
                for k, v in agg_monthly_fields.items()
            },
        )
        # Re-normalize exact net_electricity_ils and net_benefit_ils from unrounded site sums
        monthly.net_electricity_ils = round(agg_monthly_fields["net_electricity_ils"], 2)
        monthly.net_benefit_ils = round(agg_monthly_fields["net_benefit_ils"], 2)

        day_div = float(max(1, req.days))
        daily = PeriodFinancialMetrics(
            period_label="daily",
            calendar_days=1,
            off_pc_hours=round(monthly.off_pc_hours / day_div, 2),
            gross_saved_kwh=round(monthly.gross_saved_kwh / day_div, 3),
            offered_pc_hours=round(monthly.offered_pc_hours / day_div, 2),
            offered_core_hours=round(monthly.offered_core_hours / day_div, 2),
            running_pc_hours=round(monthly.running_pc_hours / day_div, 2),
            useful_core_hours=round(monthly.useful_core_hours / day_div, 2),
            verified_gpu_hours=round(monthly.verified_gpu_hours / day_div, 2),
            usable_ram_gib_total=monthly.usable_ram_gib_total,
            extra_compute_kwh=round(monthly.extra_compute_kwh / day_div, 3),
            added_infrastructure_kwh=round(monthly.added_infrastructure_kwh / day_div, 3),
            net_saved_kwh=round(monthly.net_saved_kwh / day_div, 3),
            net_electricity_ils=round(monthly.net_electricity_ils / day_div, 2),
            avoided_compute_ils=round(monthly.avoided_compute_ils / day_div, 2),
            other_incremental_costs_ils=round(monthly.other_incremental_costs_ils / day_div, 2),
            net_benefit_ils=round(monthly.net_benefit_ils / day_div, 2),
        )

        m_mult = float(req.months_per_year)
        annual = PeriodFinancialMetrics(
            period_label="annual",
            calendar_days=req.days * req.months_per_year,
            off_pc_hours=round(monthly.off_pc_hours * m_mult, 2),
            gross_saved_kwh=round(monthly.gross_saved_kwh * m_mult, 3),
            offered_pc_hours=round(monthly.offered_pc_hours * m_mult, 2),
            offered_core_hours=round(monthly.offered_core_hours * m_mult, 2),
            running_pc_hours=round(monthly.running_pc_hours * m_mult, 2),
            useful_core_hours=round(monthly.useful_core_hours * m_mult, 2),
            verified_gpu_hours=round(monthly.verified_gpu_hours * m_mult, 2),
            usable_ram_gib_total=monthly.usable_ram_gib_total,
            extra_compute_kwh=round(monthly.extra_compute_kwh * m_mult, 3),
            added_infrastructure_kwh=round(monthly.added_infrastructure_kwh * m_mult, 3),
            net_saved_kwh=round(monthly.net_saved_kwh * m_mult, 3),
            net_electricity_ils=round(monthly.net_electricity_ils * m_mult, 2),
            avoided_compute_ils=round(monthly.avoided_compute_ils * m_mult, 2),
            other_incremental_costs_ils=round(monthly.other_incremental_costs_ils * m_mult, 2),
            net_benefit_ils=round(monthly.net_benefit_ils * m_mult, 2),
        )

        neg_note: str | None = None
        if monthly.net_electricity_ils < 0:
            neg_note = (
                f"ערך שלילי (עלות חשמל נטו של ₪{abs(monthly.net_electricity_ils):.2f} לחודש): "
                "תוספת החשמל של העיבוד ותקורת התשתית עולות על החיסכון מכיבוי עמדות חלשות בתרחיש זה."
            )

        avail_donors = int(round(total_strong * req.available_fraction))
        return OrgScaleSimulationResponse(
            schema_version="v2",
            scenario_preset=req.scenario_preset,
            is_hypothetical=req.is_hypothetical,
            measurement_source="enterprise_projection_v2" if req.is_hypothetical else "lab_profile_model_v2",
            workstations=total_ws,
            eligible_weak_count=total_weak,
            protected_count=total_prot,
            eligible_strong_count=total_strong,
            unclassified_count=total_unclass,
            available_workstations=avail_donors,
            total_free_cores=round(avail_donors * req.offered_cores_per_pc, 2),
            daily_core_hours=daily.useful_core_hours,
            monthly_core_hours=monthly.useful_core_hours,
            monthly_core_hours_millions=round(monthly.useful_core_hours / 1_000_000.0, 4),
            daily_kwh_saved=daily.net_saved_kwh,
            monthly_kwh_saved=monthly.net_saved_kwh,
            annual_kwh_saved=annual.net_saved_kwh,
            daily_savings_ils=daily.net_benefit_ils,
            monthly_savings_ils=monthly.net_benefit_ils,
            annual_savings_ils=annual.net_benefit_ils,
            tariff_ils_per_kwh=req.tariff_ils_per_kwh,
            daily=daily,
            monthly=monthly,
            annual=annual,
            site_breakdowns=site_breakdowns,
            assumptions={
                "calendar_days_per_month": req.days,
                "months_per_year": req.months_per_year,
                "successful_off_fraction": req.successful_off_fraction,
                "hours_off": req.hours_off,
                "baseline_weak_w": req.baseline_weak_w,
                "off_w": req.off_w,
                "available_fraction": req.available_fraction,
                "idle_window_hours": req.idle_window_hours,
                "offered_cores_per_pc": req.offered_cores_per_pc,
                "utilized_fraction": req.utilized_fraction,
                "useful_fraction": req.useful_fraction,
                "incremental_compute_w": round(req.compute_w - req.donor_baseline_w, 2),
                "added_infrastructure_kwh": req.added_infrastructure_kwh,
                "validated_marginal_rate_ils": req.validated_marginal_rate_ils,
                "other_incremental_costs_ils": req.other_incremental_costs_ils,
            },
            negative_net_explanation_he=neg_note,
            tariff_note_he=DEFAULT_TARIFF_NOTE_HE,
            disclaimer_he=(
                "תחזית מודל מתמטי נפרדת מהרצת המעבדה (10 מכולות אינן מוקרנות ליניארית לצי ארגוני). "
                "עמדות חלשות (כיבוי מקומי), עמדות חזקות (תרומת עיבוד) ועמדות מוגנות מחושבות כקבוצות זרות ללא ספירה כפולה."
            ),
        )

    @classmethod
    def simulate_enterprise_scale(
        cls, req: FinancialSimulationRequestV2 | LegacyOrgScaleSimulationRequest
    ) -> OrgScaleSimulationResponse:
        if isinstance(req, LegacyOrgScaleSimulationRequest):
            return cls.simulate_legacy_v1(req)
        return cls.simulate_v2(req)


energy_engine = EnergyEngine()
