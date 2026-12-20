"""Deterministic Energy Engine — live wattage, baseline vs managed kWh/₪, docs/Wh, org simulator."""

from __future__ import annotations

import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import settings
from backend.app.models import EnergySnapshot, Node, SystemPolicyState
from backend.app.schemas import OrgScaleSimulationRequest, OrgScaleSimulationResponse
from backend.app.ws_hub import ws_hub


class EnergyEngine:
    def __init__(self) -> None:
        self._last_tick_mono: float | None = None
        self._cumulative_kwh: float = 0.0
        self._cumulative_saved_kwh: float = 0.0
        self._cumulative_savings_ils: float = 0.0

    def reset_counters(self) -> None:
        self._last_tick_mono = None
        self._cumulative_kwh = 0.0
        self._cumulative_saved_kwh = 0.0
        self._cumulative_savings_ils = 0.0

    @staticmethod
    def calculate_node_watts(
        status: str,
        idle_watts: float,
        load_watts: float,
        sleep_watts: float,
        cpu_percent: float,
    ) -> float:
        """Exact power model from specification."""
        if status == "sleep":
            return round(sleep_watts, 2)
        if status in {"offline", "error"}:
            return 0.0
        clamped_cpu = max(0.0, min(100.0, cpu_percent))
        watts = idle_watts + (load_watts - idle_watts) * (clamped_cpu / 100.0)
        return round(watts, 2)

    @staticmethod
    def calculate_efficiency_docs_per_wh(docs_per_sec: float, load_watts: float) -> float:
        """Compute node efficiency score in documents per Watt-hour (docs/Wh)."""
        if load_watts <= 0:
            return 0.0
        docs_per_hour = max(0.0, docs_per_sec) * 3600.0
        return round(docs_per_hour / load_watts, 2)

    @staticmethod
    def compute_cluster_power_summary(nodes: list[Node]) -> dict[str, Any]:
        actual_watts = 0.0
        baseline_watts = 0.0
        counts = {
            "processing": 0,
            "available": 0,
            "user_active": 0,
            "sleep": 0,
            "offline": 0,
        }

        for node in nodes:
            status = node.status
            if status in {"offline", "error"}:
                counts["offline"] += 1
                continue

            actual_watts += node.estimated_watts
            # Unmanaged baseline: every non-offline machine remains awake (at least idle_watts;
            # if processing or active user, baseline equals at least current watts or idle_watts).
            if status == "sleep":
                counts["sleep"] += 1
                baseline_watts += node.idle_watts
            elif status == "processing":
                counts["processing"] += 1
                baseline_watts += max(node.idle_watts, node.estimated_watts)
            elif status == "user_active":
                counts["user_active"] += 1
                baseline_watts += max(node.idle_watts, node.estimated_watts)
            else:
                counts["available"] += 1
                baseline_watts += max(node.idle_watts, node.estimated_watts)

        active_nodes = counts["processing"] + counts["available"] + counts["user_active"]
        return {
            "actual_watts": round(actual_watts, 2),
            "baseline_watts": round(baseline_watts, 2),
            "saved_watts_now": round(max(0.0, baseline_watts - actual_watts), 2),
            "active_nodes": active_nodes,
            **counts,
        }

    async def record_snapshot(self, session: AsyncSession) -> EnergySnapshot:
        """Record a live EnergySnapshot and broadcast to dashboard WebSockets."""
        result = await session.execute(select(Node))
        nodes = list(result.scalars().all())
        policy = await session.get(SystemPolicyState, 1)
        tariff = policy.tariff_ils_per_kwh if policy else settings.tariff_ils_per_kwh

        summary = self.compute_cluster_power_summary(nodes)
        now_mono = time.monotonic()
        if self._last_tick_mono is None:
            dt_sec = settings.heartbeat_interval_sec
        else:
            dt_sec = max(0.2, min(15.0, now_mono - self._last_tick_mono))
        self._last_tick_mono = now_mono

        dt_hours = dt_sec / 3600.0
        delta_kwh = (summary["actual_watts"] / 1000.0) * dt_hours
        delta_saved_kwh = (summary["saved_watts_now"] / 1000.0) * dt_hours

        self._cumulative_kwh += delta_kwh
        self._cumulative_saved_kwh += delta_saved_kwh
        self._cumulative_savings_ils = self._cumulative_saved_kwh * tariff

        snapshot = EnergySnapshot(
            actual_watts=summary["actual_watts"],
            baseline_watts=summary["baseline_watts"],
            active_nodes=summary["active_nodes"],
            processing_nodes=summary["processing"],
            available_nodes=summary["available"],
            user_active_nodes=summary["user_active"],
            sleep_nodes=summary["sleep"],
            offline_nodes=summary["offline"],
            cumulative_kwh=round(self._cumulative_kwh, 6),
            cumulative_saved_kwh=round(self._cumulative_saved_kwh, 6),
            cumulative_savings_ils=round(self._cumulative_savings_ils, 4),
        )
        session.add(snapshot)
        await session.commit()
        await session.refresh(snapshot)

        await ws_hub.broadcast_dashboard(
            "energy_snapshot",
            {
                "id": snapshot.id,
                "timestamp": snapshot.timestamp.isoformat(),
                "actual_watts": snapshot.actual_watts,
                "baseline_watts": snapshot.baseline_watts,
                "active_nodes": snapshot.active_nodes,
                "processing_nodes": snapshot.processing_nodes,
                "available_nodes": snapshot.available_nodes,
                "user_active_nodes": snapshot.user_active_nodes,
                "sleep_nodes": snapshot.sleep_nodes,
                "offline_nodes": snapshot.offline_nodes,
                "cumulative_kwh": snapshot.cumulative_kwh,
                "cumulative_saved_kwh": snapshot.cumulative_saved_kwh,
                "cumulative_savings_ils": snapshot.cumulative_savings_ils,
            },
        )
        return snapshot

    @staticmethod
    def simulate_enterprise_scale(req: OrgScaleSimulationRequest) -> OrgScaleSimulationResponse:
        """Enterprise scale calculator defaulting to 20,000 PCs -> 14.4M CPU core-hours/month."""
        available = int(round(req.workstations * (req.idle_percent / 100.0)))
        total_free_cores = available * req.free_cores_per_machine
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
            workstations=req.workstations,
            available_workstations=available,
            total_free_cores=total_free_cores,
            daily_core_hours=round(daily_core_hours, 1),
            monthly_core_hours=round(monthly_core_hours, 1),
            monthly_core_hours_millions=monthly_core_hours_millions,
            daily_kwh_saved=round(daily_kwh_saved, 2),
            monthly_kwh_saved=round(monthly_kwh_saved, 2),
            annual_kwh_saved=round(annual_kwh_saved, 2),
            daily_savings_ils=round(daily_savings_ils, 2),
            monthly_savings_ils=round(monthly_savings_ils, 2),
            annual_savings_ils=round(annual_savings_ils, 2),
            tariff_ils_per_kwh=req.tariff_ils_per_kwh,
            disclaimer_he=(
                "הערכה תיאורטית עליונה בלבד (לפני תקורות רשת, תזמון, חלונות תחזוקה ושונות חומרה). "
                "בסביבת הדגמה זו פעולות השינה והחיסכון הן סימולציה מבוקרת [סימולציה]."
            ),
        )


energy_engine = EnergyEngine()
