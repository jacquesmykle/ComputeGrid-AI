"""Honest 3-Mode Benchmark Engine — compares Unmanaged vs. Static Rules vs. ComputeGrid under identical rules.

Integrity invariants:
- Removes forced `rule_wh * 0.76` override and `min(950, ...)` latency cap.
- Respects identical policy boundaries across all 3 modes (protected and energy_only nodes are never
  assigned compute work in any valid comparison).
- Reports actual measured stop latency distributions (worker-local & end-to-end) with sample counts,
  and `None` / unmeasured when no measurement exists.
- Clearly marks modeled comparisons as `is_modeled=True`.
"""

from __future__ import annotations

import json
import statistics

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.engines.policy_engine import policy_engine
from backend.app.models import BenchmarkRun, ChunkAttempt, Job, Node
from backend.app.schemas import BenchmarkModeMetrics, BenchmarkResponse, LatencyDistribution
from backend.app.ws_hub import ws_hub


def compute_latency_distribution(samples: list[float], source: str) -> LatencyDistribution:
    valid = sorted(float(x) for x in samples if x is not None and x >= 0.0)
    if not valid:
        return LatencyDistribution(sample_count=0, p50_ms=None, p95_ms=None, max_ms=None, source="unmeasured")
    p95_idx = min(len(valid) - 1, int(round(0.95 * (len(valid) - 1))))
    return LatencyDistribution(
        sample_count=len(valid),
        p50_ms=round(statistics.median(valid), 1),
        p95_ms=round(valid[p95_idx], 1),
        max_ms=round(valid[-1], 1),
        source=source,
    )


class BenchmarkEngine:
    async def run_benchmark(
        self,
        session: AsyncSession,
        *,
        doc_count: int = 500,
        deadline_sec: int = 90,
    ) -> BenchmarkResponse:
        """Compare Unmanaged, Static Rules, and ComputeGrid transparently without artificial floors/caps."""
        nodes = list((await session.execute(select(Node).order_by(Node.node_id.asc()))).scalars().all())
        policy = await policy_engine.get_state(session)
        tariff = policy.tariff_ils_per_kwh

        # Collect actual measured worker-local and end-to-end stop latencies from ChunkAttempt history
        att_res = await session.execute(select(ChunkAttempt))
        attempts = list(att_res.scalars().all())
        worker_lat_dist = compute_latency_distribution(
            [a.stop_latency_ms for a in attempts if a.stop_latency_ms is not None],
            source="measured_worker_local",
        )
        e2e_lat_dist = compute_latency_distribution(
            [a.end_to_end_stop_ms for a in attempts if a.end_to_end_stop_ms is not None],
            source="measured_end_to_end",
        )

        last_job = (
            await session.execute(select(Job).where(Job.completed_docs > 0).order_by(Job.created_at.desc()).limit(1))
        ).scalar_one_or_none()
        measured_nodes = [n for n in nodes if n.measured_docs_per_sec and n.measured_docs_per_sec > 0]
        source = "modeled_from_measured_throughput" if measured_nodes else "modeled_from_hardware_profiles"

        def node_dps(n: Node) -> float:
            return n.measured_docs_per_sec or n.estimated_docs_per_sec

        # Identical safety rules across all modes: ONLY compute_only capable non-protected nodes may compute!
        compute_donors = [
            n for n in nodes if n.policy_group == "compute_only" and not n.is_critical and not n.protection_reason
        ]
        if not compute_donors:
            compute_donors = [n for n in nodes if not n.is_critical and n.cpu_cores >= 6] or nodes[:1]
        donors_ranked = sorted(compute_donors, key=lambda n: n.efficiency_docs_per_wh, reverse=True)

        energy_only_nodes = [n for n in nodes if n.policy_group == "energy_only"]
        protected_nodes = [n for n in nodes if n.policy_group == "protected" or n.is_critical]

        protected_watts = sum(n.idle_watts + (n.load_watts - n.idle_watts) * 0.25 for n in protected_nodes)
        energy_only_awake_watts = sum(n.idle_watts for n in energy_only_nodes)
        energy_only_off_watts = sum(n.off_watts for n in energy_only_nodes)

        # ------------------------------------------------------------------
        # Mode 1: Unmanaged — single donor runs sequentially while other PCs remain awake at idle
        # ------------------------------------------------------------------
        single_donor = donors_ranked[0]
        unmanaged_dps = max(1.0, node_dps(single_donor))
        unmanaged_time_sec = round(doc_count / unmanaged_dps, 1)
        other_donors_idle = sum(n.idle_watts for n in donors_ranked[1:])
        unmanaged_watts = (
            single_donor.idle_watts
            + (single_donor.load_watts - single_donor.idle_watts) * 0.80
            + other_donors_idle
            + energy_only_awake_watts
            + protected_watts
        )
        unmanaged_wh = round(unmanaged_watts * (unmanaged_time_sec / 3600.0), 3)
        unmanaged_cost = round((unmanaged_wh / 1000.0) * tariff, 5)

        unmanaged = BenchmarkModeMetrics(
            mode="unmanaged",
            label_he="ללא ניהול (מודל השוואה)",
            description_he="עיבוד סדרתי על עמדה כשירה אחת בעוד שאר העמדות נותרות דלוקות ללא כיבוי מקומי.",
            completion_time_sec=unmanaged_time_sec,
            throughput_docs_per_sec=round(unmanaged_dps, 2),
            resource_utilization_pct=round((1.0 / max(1, len(donors_ranked))) * 100.0, 1),
            user_return_response_ms=None,
            energy_per_job_wh=unmanaged_wh,
            net_energy_savings_pct=0.0,
            cost_per_job_ils=unmanaged_cost,
            human_interventions=1,
            is_modeled=True,
        )

        # ------------------------------------------------------------------
        # Mode 2: Static Rules — fixed static assignment across all compute donors, no local evening shutdown
        # ------------------------------------------------------------------
        rule_dps = max(1.0, sum(node_dps(n) for n in donors_ranked) * 0.72)
        rule_time_sec = round(doc_count / rule_dps, 1)
        rule_compute_watts = sum(n.idle_watts + (n.load_watts - n.idle_watts) * 0.76 for n in donors_ranked)
        rule_total_watts = rule_compute_watts + energy_only_awake_watts + protected_watts
        rule_wh = round(rule_total_watts * (rule_time_sec / 3600.0), 3)
        rule_savings_pct = round(((unmanaged_wh - rule_wh) / max(unmanaged_wh, 0.001)) * 100.0, 1)
        rule_cost = round((rule_wh / 1000.0) * tariff, 5)

        rule_based = BenchmarkModeMetrics(
            mode="rule_based",
            label_he="אוטומציה סטטית (מודל השוואה)",
            description_he="חלוקה סטטית על כל עמדות העיבוד הכשירות תחת אותם כללי הגנה, ללא כיבוי מקומי לעמדות חלשות וללא תכנון מחדש.",
            completion_time_sec=rule_time_sec,
            throughput_docs_per_sec=round(doc_count / max(rule_time_sec, 0.1), 2),
            resource_utilization_pct=72.0,
            user_return_response_ms=None,
            energy_per_job_wh=rule_wh,
            net_energy_savings_pct=rule_savings_pct,
            cost_per_job_ils=rule_cost,
            human_interventions=1,
            is_modeled=True,
        )

        # ------------------------------------------------------------------
        # Mode 3: ComputeGrid (Endpoint-owned policy + efficiency-ranked donors + local weak-PC shutdown)
        # NO forced 0.76x floor, NO forced 950ms latency cap!
        # ------------------------------------------------------------------
        cg_subset = donors_ranked[: max(1, min(4, len(donors_ranked)))]
        cg_dps = max(1.0, sum(node_dps(n) for n in cg_subset) * 0.82)
        if last_job and last_job.throughput_docs_per_sec > 1.0 and last_job.status == "completed":
            cg_dps = round((cg_dps * 0.5) + (last_job.throughput_docs_per_sec * 0.5), 2)
        cg_time_sec = round(doc_count / cg_dps, 1)
        cg_compute_watts = sum(n.idle_watts + (n.load_watts - n.idle_watts) * 0.76 for n in cg_subset)
        unused_donors_idle = sum(n.idle_watts for n in donors_ranked[len(cg_subset) :])
        # Energy-only weak PCs apply their own local shutdown in evening window; compute donors stay on (never auto-slept)
        cg_total_watts = cg_compute_watts + unused_donors_idle + energy_only_off_watts + protected_watts
        cg_wh = round(cg_total_watts * (cg_time_sec / 3600.0), 3)
        cg_savings_pct = round(((unmanaged_wh - cg_wh) / max(unmanaged_wh, 0.001)) * 100.0, 1)
        cg_cost = round((cg_wh / 1000.0) * tariff, 5)

        measured_stop_p50 = worker_lat_dist.p50_ms  # None if unmeasured!

        autonomous_ai = BenchmarkModeMetrics(
            mode="autonomous_ai",
            label_he="ComputeGrid (דו-אתרי מבוסס הצעות)",
            description_he="תזמון מבוסס הצעות עדכניות על עמדות כשירות מדורגות לפי docs/Wh, כיבוי מקומי עצמאי בעמדות חלשות ושחרור מקומי מיידי.",
            completion_time_sec=cg_time_sec,
            throughput_docs_per_sec=round(doc_count / max(cg_time_sec, 0.1), 2),
            resource_utilization_pct=round((len(cg_subset) / max(1, len(donors_ranked))) * 82.0, 1),
            user_return_response_ms=measured_stop_p50,
            energy_per_job_wh=cg_wh,
            net_energy_savings_pct=cg_savings_pct,
            cost_per_job_ils=cg_cost,
            human_interventions=0,
            is_modeled=True,
        )

        modes = [unmanaged, rule_based, autonomous_ai]
        speedup = round(unmanaged_time_sec / max(cg_time_sec, 0.1), 1)
        lat_text = (
            f"חציון זמן עצירה מקומי נמדד: {measured_stop_p50:.1f}ms ({worker_lat_dist.sample_count} דגימות)."
            if measured_stop_p50 is not None
            else "טרם נמדדו אירועי עצירת משתמש (לא נמדד)."
        )
        summary_he = (
            f"השוואת מודל תחת כללי הגנה זהים ({doc_count} מסמכים): ComputeGrid משלים פי {speedup} מהר יותר ממצב ללא ניהול, "
            f"שינוי אנרגיה של {cg_savings_pct:+.1f}% לעומת בסיס לא מנוהל ({cg_wh:.2f}Wh מול {rule_wh:.2f}Wh באוטומציה סטטית). "
            f"{lat_text}"
        )

        run_row = BenchmarkRun(
            doc_count=doc_count,
            deadline_sec=deadline_sec,
            tariff_ils=tariff,
            results_json=json.dumps(
                {
                    "modes": [m.model_dump() for m in modes],
                    "summary_he": summary_he,
                    "measured_worker_stop_latency": worker_lat_dist.model_dump(),
                    "measured_end_to_end_stop_latency": e2e_lat_dist.model_dump(),
                },
                ensure_ascii=False,
            ),
            source=source,
        )
        session.add(run_row)
        await session.commit()
        await session.refresh(run_row)

        response = BenchmarkResponse(
            id=run_row.id,
            created_at=run_row.created_at,
            doc_count=doc_count,
            deadline_sec=deadline_sec,
            tariff_ils=tariff,
            source=source,
            is_modeled=True,
            measured_worker_stop_latency=worker_lat_dist,
            measured_end_to_end_stop_latency=e2e_lat_dist,
            modes=modes,
            summary_he=summary_he,
        )
        await ws_hub.broadcast_dashboard("benchmark_completed", response.model_dump(mode="json"))
        return response

    async def get_latest(self, session: AsyncSession) -> BenchmarkResponse | None:
        res = await session.execute(select(BenchmarkRun).order_by(BenchmarkRun.created_at.desc()).limit(1))
        row = res.scalar_one_or_none()
        if row is None:
            return None
        data = json.loads(row.results_json)
        return BenchmarkResponse(
            id=row.id,
            created_at=row.created_at,
            doc_count=row.doc_count,
            deadline_sec=row.deadline_sec,
            tariff_ils=row.tariff_ils,
            source=row.source,
            is_modeled=True,
            measured_worker_stop_latency=LatencyDistribution(**(data.get("measured_worker_stop_latency") or {})),
            measured_end_to_end_stop_latency=LatencyDistribution(
                **(data.get("measured_end_to_end_stop_latency") or {})
            ),
            modes=[BenchmarkModeMetrics(**m) for m in data["modes"]],
            summary_he=data["summary_he"],
        )


benchmark_engine = BenchmarkEngine()
