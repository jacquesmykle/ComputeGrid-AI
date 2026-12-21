"""Deterministic Server Agent offload decision engine (local | defer | reject | offload)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from endpoint_agent.executors import EXECUTOR_CATALOG

DecisionKind = Literal["local", "defer", "reject", "offload"]

CLEARANCE_RANK: dict[str, int] = {
    "public": 0,
    "internal": 1,
    "confidential": 2,
    "restricted": 3,
}


@dataclass(frozen=True)
class OffloadDecision:
    decision: DecisionKind
    reason_code: str
    reason_he: str
    executor_version: str | None
    effective_permitted_sites: list[str]
    expected_benefit_note: str


def evaluate_offload_decision(
    *,
    job: dict[str, Any],
    source_metrics: dict[str, Any],
    agent_allowed_sites: list[str],
    max_offload_clearance: str = "confidential",
    min_items_to_offload: int = 1,
) -> OffloadDecision:
    """Decide whether a discovered source job should stay local, defer, reject, or offload to ComputeGrid.

    Invariants:
    - Unsupported / unregistered tasks stay at the source (`local`) with an actionable reason.
    - Over-classified (`restricted` or exceeding `max_offload_clearance`) jobs are rejected for offload
      before any payload leaves the source server.
    - A source may ONLY narrow `permitted_sites` (intersection with `agent_allowed_sites`); an empty
      intersection rejects cleanly instead of widening to unrestricted.
    - GPU-mandatory workloads in a 0-GPU lab stay local (`local`) with a clear explanation.
    """
    task_type = str(job.get("task_type", ""))
    data_label = str(job.get("data_label", "internal")).lower()
    item_count = int(job.get("item_count", 0))
    req_gpu = int(job.get("required_gpu_count", 0))
    deadline_sec = int(job.get("deadline_sec", 90))
    requested_sites = job.get("permitted_sites")

    # 1. Classification / data clearance guard
    if data_label not in CLEARANCE_RANK:
        return OffloadDecision(
            decision="reject",
            reason_code="UNKNOWN_DATA_CLASSIFICATION",
            reason_he=f"סיווג מידע לא מוכר '{data_label}' — העבודה נדחית להעברה (fail-closed).",
            executor_version=None,
            effective_permitted_sites=[],
            expected_benefit_note="blocked_by_classification",
        )
    if data_label == "restricted" or CLEARANCE_RANK[data_label] > CLEARANCE_RANK.get(max_offload_clearance, 2):
        return OffloadDecision(
            decision="local",
            reason_code="DATA_CLASSIFICATION_RESTRICTED_LOCAL_ONLY",
            reason_he=f"סיווג המידע '{data_label}' חורג ממגבלת ההעברה המאושרת ({max_offload_clearance}) — נשמר מקומית בשרת.",
            executor_version=None,
            effective_permitted_sites=[],
            expected_benefit_note="kept_local_for_data_security",
        )

    # 2. Allowlisted versioned executor compatibility
    spec = EXECUTOR_CATALOG.get(task_type)
    if spec is None:
        return OffloadDecision(
            decision="local",
            reason_code="UNSUPPORTED_WORKLOAD_STAY_LOCAL",
            reason_he=f"סוג המשימה '{task_type}' אינו רשום ברשימת המנועים המאושרים — נשמר להרצה מקומית בשרת.",
            executor_version=None,
            effective_permitted_sites=[],
            expected_benefit_note="unsupported_executor_kept_local",
        )

    # 3. GPU requirement check (0 verified GPUs in lab -> do not offload GPU-mandatory jobs)
    if req_gpu > 0:
        return OffloadDecision(
            decision="local",
            reason_code="GPU_REQUIRED_NO_VERIFIED_FLEET_GPU",
            reason_he="המשימה דורשת GPU מאומת ואינה מתאימה לצי CPU בלבד — נשארת בשרת המקור.",
            executor_version=spec.executor_version,
            effective_permitted_sites=[],
            expected_benefit_note="gpu_requirement_kept_local",
        )

    # 4. Site narrowing (source may narrow permissions ONLY; empty intersection denies!)
    if requested_sites is not None:
        if not isinstance(requested_sites, list):
            return OffloadDecision(
                decision="reject",
                reason_code="MALFORMED_PERMITTED_SITES",
                reason_he="רשימת אתרים מורשים לא תקינה.",
                executor_version=spec.executor_version,
                effective_permitted_sites=[],
                expected_benefit_note="malformed_policy",
            )
        if agent_allowed_sites:
            eff_sites = [s for s in requested_sites if s in set(agent_allowed_sites)]
        else:
            eff_sites = list(requested_sites)
        if not eff_sites:
            return OffloadDecision(
                decision="reject",
                reason_code="EMPTY_PERMITTED_SITES_INTERSECTION",
                reason_he="חיתוך האתרים המורשים ריק — אין אתר מורשה להעברת המשימה.",
                executor_version=spec.executor_version,
                effective_permitted_sites=[],
                expected_benefit_note="empty_site_intersection",
            )
    else:
        eff_sites = list(agent_allowed_sites)

    # 5. Partitioning, size & deadline benefit check
    if item_count < max(1, min_items_to_offload):
        return OffloadDecision(
            decision="local",
            reason_code="BELOW_OFFLOAD_MIN_BATCH",
            reason_he=f"גודל אצווה קטן ({item_count} פריטים) — תקורת העברה עולה על התועלת, ירוץ מקומית.",
            executor_version=spec.executor_version,
            effective_permitted_sites=eff_sites,
            expected_benefit_note="transfer_overhead_exceeds_benefit",
        )
    if deadline_sec < 10:
        return OffloadDecision(
            decision="defer",
            reason_code="DEADLINE_TOO_TIGHT_FOR_OFFLOAD",
            reason_he=f"יעד זמן קצר מדי ({deadline_sec}s) להעברה מבוזרת — ממתין/מקומי.",
            executor_version=spec.executor_version,
            effective_permitted_sites=eff_sites,
            expected_benefit_note="tight_deadline",
        )

    src_cpu = float(source_metrics.get("cpu_percent", 0.0))
    q_depth = int(source_metrics.get("queue_depth", 0))
    return OffloadDecision(
        decision="offload",
        reason_code="OFFLOAD_APPROVED_BENEFICIAL",
        reason_he=(
            f"מאושר להעברה למאגר העמדות ({task_type} {spec.executor_version}, {item_count} {spec.unit_label}, "
            f"תור מקור={q_depth}, CPU מקור={src_cpu:.0f}%)."
        ),
        executor_version=spec.executor_version,
        effective_permitted_sites=eff_sites,
        expected_benefit_note=f"parallel_offload_{item_count}_{spec.unit_label}",
    )
