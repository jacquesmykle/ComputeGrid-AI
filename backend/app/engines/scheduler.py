"""Single authoritative deterministic eligibility & site/node ranking engine.

Shared across PolicyEngine, ComputeEngine, AIOrchestrator, direct job APIs, plan estimation,
replanning, and dispatch so every component enforces the exact same invariants.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from backend.app.config import settings
from backend.app.models import Node, Site, SystemPolicyState, utcnow

# Only allowlisted tasks WITH a real registered executor are accepted.
# `doc_classification` is intentionally NOT registered until it has a real executor.
REGISTERED_TASK_EXECUTORS = frozenset({"rag_embeddings"})


@dataclass(frozen=True)
class EligibilityResult:
    eligible: bool
    reason_code: str
    reason_he: str
    site_id: str
    node_id: str


@dataclass(frozen=True)
class PlacementPlan:
    selected_nodes: list[Node]
    selected_sites: list[str]
    rejected_reasons: dict[str, str] = field(default_factory=dict)
    cap_shortfall: bool = False
    unavoidable_baseline_watts: float = 0.0
    effective_power_cap_watts: float | None = None
    waiting_reason_code: str | None = None
    waiting_reason_he: str | None = None


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def is_task_type_executable(task_type: str) -> tuple[bool, str, str]:
    if task_type in REGISTERED_TASK_EXECUTORS:
        return True, "TASK_TYPE_ALLOWED", "סוג העבודה מאושר ובעל מנוע ביצוע רשום."
    if task_type == "doc_classification":
        return (
            False,
            "NO_REGISTERED_EXECUTOR",
            "סוג העבודה 'doc_classification' נחסם: אין עדיין מנוע ביצוע אמיתי רשום עבורו.",
        )
    return (
        False,
        "WHITELISTED_TASK_TYPE",
        f"סוג העבודה '{task_type}' אינו מורשה. מותרים רק: {', '.join(sorted(REGISTERED_TASK_EXECUTORS))}.",
    )


def evaluate_node_eligibility(
    *,
    node: Node,
    site: Site | None,
    policy: SystemPolicyState,
    task_type: str = "rag_embeddings",
    allowed_sites: list[str] | None = None,
    require_fresh_offer: bool | None = None,
    require_connected: bool | None = None,
    now_utc: datetime | None = None,
) -> EligibilityResult:
    """Deterministic single source of truth for whether a node can accept compute work right now."""
    now = now_utc or utcnow()
    gateway_mode = settings.is_gateway_topology
    must_offer = require_fresh_offer if require_fresh_offer is not None else gateway_mode
    must_connect = require_connected if require_connected is not None else gateway_mode

    if policy.kill_switch_active:
        return EligibilityResult(
            False, "KILL_SWITCH_ACTIVE", "עצירת החירום הגלובלית פעילה.", node.site_id, node.node_id
        )

    ok_task, task_code, task_he = is_task_type_executable(task_type)
    if not ok_task:
        return EligibilityResult(False, task_code, task_he, node.site_id, node.node_id)

    # 1. Protected & critical nodes are strictly forbidden
    if node.is_critical:
        return EligibilityResult(
            False,
            "CRITICAL_NODE_PROTECTED",
            f"העמדה {node.node_id} מסומנת כקריטית ומוגנת מכל עיבוד.",
            node.site_id,
            node.node_id,
        )
    if node.policy_group == "protected" or node.protection_reason:
        return EligibilityResult(
            False,
            node.protection_reason or "PROTECTED_WORKSTATION",
            f"העמדה {node.node_id} מוגנת ({node.protection_reason or 'protected'}) ונותרת ללא התערבות.",
            node.site_id,
            node.node_id,
        )

    # 2. Policy group & hardware class separation
    if node.policy_group == "energy_only":
        return EligibilityResult(
            False,
            "ENERGY_ONLY_NODE_NO_COMPUTE",
            f"העמדה {node.node_id} מוגדרת לחיסכון חשמל בלבד (energy_only) ואסורה לקבלת משימות עיבוד.",
            node.site_id,
            node.node_id,
        )
    if node.policy_group != "compute_only":
        return EligibilityResult(
            False,
            "POLICY_UNCLASSIFIED",
            f"העמדה {node.node_id} אינה מאושרת כ-compute_only ({node.policy_group}).",
            node.site_id,
            node.node_id,
        )
    if node.hardware_class not in {"capable"}:
        return EligibilityResult(
            False,
            "HARDWARE_NOT_CAPABLE",
            f"חומרת העמדה {node.node_id} ({node.hardware_class}) אינה עומדת בסף לעיבוד.",
            node.site_id,
            node.node_id,
        )

    # 3. Data locality / allowed sites boundary
    if allowed_sites and node.site_id not in allowed_sites:
        return EligibilityResult(
            False,
            "SITE_LOCALITY_RESTRICTED",
            f"העמדה {node.node_id} באתר {node.site_id} מחוץ לגבולות האתר המותרים למשימה.",
            node.site_id,
            node.node_id,
        )

    # 4. Gateway & heartbeat freshness
    if gateway_mode:
        if site is None or not site.gateway_connected:
            return EligibilityResult(
                False,
                "SITE_GATEWAY_DISCONNECTED",
                f"שער האתר {node.site_id} מנותק או לא מאומת.",
                node.site_id,
                node.node_id,
            )
        gw_seen = _ensure_utc(site.gateway_last_seen_at)
        if gw_seen is None or (now - gw_seen) > timedelta(seconds=settings.gateway_timeout_sec):
            return EligibilityResult(
                False,
                "SITE_GATEWAY_STALE",
                f"אין אות חיים עדכני משער האתר {node.site_id}.",
                node.site_id,
                node.node_id,
            )

    if node.status in {"offline", "error"} or node.connection_state == "offline":
        return EligibilityResult(False, "NODE_UNAVAILABLE", f"העמדה {node.node_id} מנותקת.", node.site_id, node.node_id)

    if must_connect:
        hb = _ensure_utc(node.last_heartbeat_at)
        if not node.connected or hb is None or (now - hb) > timedelta(seconds=settings.heartbeat_timeout_sec):
            return EligibilityResult(
                False,
                "HEARTBEAT_STALE",
                f"פעימת הלב של {node.node_id} אינה עדכנית.",
                node.site_id,
                node.node_id,
            )

    # 5. Power & Presence safety
    if node.power_state in {"simulated_off", "confirmed_off", "shutdown_pending"} or node.status == "sleep":
        return EligibilityResult(
            False,
            "NODE_NOT_POWERED_ON",
            f"העמדה {node.node_id} במצב כבויה/שינה ואינה זמינה לעיבוד.",
            node.site_id,
            node.node_id,
        )
    if node.status == "user_active" or node.presence_state in {
        "active",
        "remote_active",
        "remote_disconnected",
        "unknown",
    }:
        return EligibilityResult(
            False,
            "USER_PRIORITY_PROTECTED",
            f"העמדה {node.node_id} בשימוש משתמש או במצב נוכחות לא מאומת ({node.presence_state}).",
            node.site_id,
            node.node_id,
        )
    cd = _ensure_utc(node.cooldown_until)
    if cd is not None and now < cd:
        return EligibilityResult(
            False,
            "POST_RETURN_COOLDOWN",
            f"העמדה {node.node_id} בתקופת צינון לאחר חזרת משתמש.",
            node.site_id,
            node.node_id,
        )

    # 6. Fresh unexpired local compute offer (no dispatch before fresh offers!)
    if must_offer:
        exp = _ensure_utc(node.offer_expires_at)
        if not node.offer_active or exp is None or now > exp or node.offered_cpu_cores <= 0:
            return EligibilityResult(
                False,
                "NO_FRESH_OFFER",
                f"העמדה {node.node_id} לא פרסמה הצעת עיבוד תקפה ועדכנית.",
                node.site_id,
                node.node_id,
            )

    # 7. Per-node concurrency & CPU headroom
    if node.active_chunk_id is not None and policy.max_concurrent_chunks_per_node <= 1:
        return EligibilityResult(
            False,
            "CONCURRENCY_CAP_EXCEEDED",
            f"העמדה {node.node_id} כבר מבצעת מקטע פעיל.",
            node.site_id,
            node.node_id,
        )
    if node.status != "processing" and node.cpu_percent > policy.max_cpu_percent:
        return EligibilityResult(
            False,
            "CPU_CAP_EXCEEDED",
            f"ניצולת המעבד בעמדה {node.node_id} ({node.cpu_percent:.0f}%) חוצה את הסף ({policy.max_cpu_percent:.0f}%).",
            node.site_id,
            node.node_id,
        )

    return EligibilityResult(True, "ELIGIBLE", "העמדה כשירה ובעלת הצעת עיבוד תקפה.", node.site_id, node.node_id)


def compute_strictest_power_cap(
    *,
    policy_cap: float | None,
    job_cap: float | None,
) -> float | None:
    caps = [c for c in (policy_cap, job_cap) if c is not None]
    return min(caps) if caps else None


def estimate_node_compute_watts(node: Node) -> float:
    return round(node.idle_watts + (node.load_watts - node.idle_watts) * 0.78, 2)


def select_and_rank_targets(
    *,
    all_nodes: list[Node],
    sites_by_id: dict[str, Site],
    policy: SystemPolicyState,
    task_type: str = "rag_embeddings",
    allowed_sites: list[str] | None = None,
    candidate_node_ids: list[str] | None = None,
    job_power_cap_watts: float | None = None,
    require_fresh_offer: bool | None = None,
    require_connected: bool | None = None,
    now_utc: datetime | None = None,
) -> PlacementPlan:
    """Rank eligible sites and nodes deterministically while strictly enforcing fleet & site power caps.

    If unavoidable baseline power exceeds the active cap, returns cap_shortfall=True and pauses
    compute — NEVER sleeps a workstation to satisfy a cap!
    """
    now = now_utc or utcnow()
    eff_fleet_cap = compute_strictest_power_cap(
        policy_cap=policy.max_cluster_power_watts,
        job_cap=job_power_cap_watts,
    )

    # Calculate unavoidable baseline wattage of live non-offline machines
    current_fleet_watts = sum(
        n.estimated_watts for n in all_nodes if n.status not in {"offline", "error"} and n.connection_state != "offline"
    )
    if eff_fleet_cap is not None and current_fleet_watts > eff_fleet_cap + 1e-6:
        return PlacementPlan(
            selected_nodes=[],
            selected_sites=[],
            cap_shortfall=True,
            unavoidable_baseline_watts=round(current_fleet_watts, 1),
            effective_power_cap_watts=eff_fleet_cap,
            waiting_reason_code="BASELINE_EXCEEDS_POWER_CAP",
            waiting_reason_he=(
                f"הספק הבסיס הבלתי-נמנע של העמדות הפעילות ({current_fleet_watts:.0f}W) חורג ממגבלת ההספק "
                f"({eff_fleet_cap:.0f}W). העיבוד מושהה עד לפינוי תקציב הספק (ללא כיבוי עמדות מרחוק)."
            ),
        )

    eligible_nodes: list[Node] = []
    rejected: dict[str, str] = {}
    cand_set = set(candidate_node_ids) if candidate_node_ids else None

    for node in all_nodes:
        if cand_set is not None and node.node_id not in cand_set:
            continue
        site = sites_by_id.get(node.site_id)
        ev = evaluate_node_eligibility(
            node=node,
            site=site,
            policy=policy,
            task_type=task_type,
            allowed_sites=allowed_sites,
            require_fresh_offer=require_fresh_offer,
            require_connected=require_connected,
            now_utc=now,
        )
        if ev.eligible:
            eligible_nodes.append(node)
        else:
            rejected[node.node_id] = ev.reason_code

    if not eligible_nodes:
        # Derive clearest aggregate waiting reason
        if allowed_sites and all(
            (sites_by_id.get(sid) is None or not sites_by_id[sid].gateway_connected) for sid in allowed_sites
        ):
            code = "ALLOWED_SITE_OFFLINE"
            he = f"האתר המורשה ({', '.join(allowed_sites)}) אינו מחובר כעת — המשימה ממתינה לחיבור מחדש בהתאם לכללי מיקום מידע."
        elif any(r == "NO_FRESH_OFFER" for r in rejected.values()):
            code = "WAITING_FOR_FRESH_OFFERS"
            he = "ממתין להצעות עיבוד עדכניות מעמדות כשירות."
        else:
            code = "NO_ELIGIBLE_NODES"
            he = "אין כעת עמדות כשירות העומדות במדיניות, בנוכחות ובתקציב ההספק."
        return PlacementPlan(
            selected_nodes=[],
            selected_sites=[],
            rejected_reasons=rejected,
            effective_power_cap_watts=eff_fleet_cap,
            waiting_reason_code=code,
            waiting_reason_he=he,
        )

    # Group eligible nodes by site and rank sites by spare capacity & link cost
    nodes_by_site: dict[str, list[Node]] = {}
    for n in eligible_nodes:
        nodes_by_site.setdefault(n.site_id, []).append(n)

    def _site_sort_key(sid: str) -> tuple[float, float, str]:
        s = sites_by_id.get(sid)
        spare_cores = sum(max(n.offered_cpu_cores, n.enforceable_cpu_cores) for n in nodes_by_site[sid])
        link_cost = s.link_cost_score if s else 1.0
        # Higher spare capacity and lower link cost win; stable tie-break on site_id
        return (-spare_cores, link_cost, sid)

    ranked_sites = sorted(nodes_by_site.keys(), key=_site_sort_key)

    def _node_sort_key(n: Node) -> tuple[float, float, float, str]:
        dps = (
            n.measured_docs_per_sec
            if n.measured_docs_per_sec and n.measured_docs_per_sec > 0
            else n.estimated_docs_per_sec
        )
        inc_w = max(1.0, estimate_node_compute_watts(n) - n.idle_watts)
        inc_eff = (dps * 3600.0) / inc_w
        headroom = max(0.0, 100.0 - n.cpu_percent)
        return (-inc_eff, -dps, -headroom, n.node_id)

    # Interleave across ranked sites so multi-site jobs naturally utilize both healthy sites while honoring site & fleet caps
    site_queues = {sid: sorted(nodes_by_site[sid], key=_node_sort_key) for sid in ranked_sites}
    site_current_watts = {
        sid: sum(
            n.estimated_watts
            for n in all_nodes
            if n.site_id == sid and n.status not in {"offline", "error"} and n.connection_state != "offline"
        )
        for sid in ranked_sites
    }

    projected_fleet = current_fleet_watts
    selected: list[Node] = []
    used_sites: list[str] = []

    while any(site_queues.values()):
        progressed = False
        for sid in ranked_sites:
            q = site_queues[sid]
            if not q:
                continue
            cand = q.pop(0)
            progressed = True
            delta_w = max(0.0, estimate_node_compute_watts(cand) - cand.estimated_watts)
            site_obj = sites_by_id.get(sid)
            site_cap = site_obj.max_power_watts if site_obj else None

            if site_cap is not None and (site_current_watts[sid] + delta_w) > site_cap + 1e-6:
                rejected[cand.node_id] = "SITE_POWER_CAP_EXCEEDED"
                continue
            if eff_fleet_cap is not None and (projected_fleet + delta_w) > eff_fleet_cap + 1e-6:
                rejected[cand.node_id] = "CLUSTER_POWER_CAP_EXCEEDED"
                continue

            site_current_watts[sid] += delta_w
            projected_fleet += delta_w
            selected.append(cand)
            if sid not in used_sites:
                used_sites.append(sid)
        if not progressed:
            break

    if not selected and eff_fleet_cap is not None:
        return PlacementPlan(
            selected_nodes=[],
            selected_sites=[],
            rejected_reasons=rejected,
            cap_shortfall=True,
            unavoidable_baseline_watts=round(current_fleet_watts, 1),
            effective_power_cap_watts=eff_fleet_cap,
            waiting_reason_code="CLUSTER_POWER_CAP_EXCEEDED",
            waiting_reason_he=(
                f"לא ניתן להקצות עמדת עיבוד נוספת מבלי לחרוג ממגבלת ההספק ({eff_fleet_cap:.0f}W; "
                f"הספק נוכחי {current_fleet_watts:.0f}W)."
            ),
        )

    return PlacementPlan(
        selected_nodes=selected,
        selected_sites=used_sites,
        rejected_reasons=rejected,
        cap_shortfall=False,
        unavoidable_baseline_watts=round(current_fleet_watts, 1),
        effective_power_cap_watts=eff_fleet_cap,
    )
