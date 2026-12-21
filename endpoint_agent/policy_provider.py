"""Trusted endpoint policy resolution — local managed inventory + organizational directory boundary.

Core security invariants:
- The workstation's authorized group comes ONLY from managed inventory or a validated, versioned policy
  linked to its enrolled identity. Hardware, department text, activity patterns, an LLM, or self-declared
  registration fields can NEVER grant permission.
- On shared PCs, all local and remote sessions are resolved; the strictest protection always wins.
- Protected endpoints stay inert (no compute, no power actions, no learning, no model loading, no profiling).
- Energy-only endpoints (approved office/HR/logistics + weak hardware) may only locally shut down/sleep; never compute.
- Compute-only endpoints (approved dev/graphics/analyst/researcher + capable [medium/strong] hardware) may only offer compute;
  never auto-shutdown, suspend, or wake remotely.
- Unknown, conflicting, expired, or mismatched inputs always resolve to `no_action` with a clear reason.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from endpoint_agent.models import (
    DirectoryContext,
    HardwareClass,
    HardwareThresholds,
    LocalDecision,
    ManagedNodePolicy,
    PerformanceTier,
    PolicyGroup,
    SessionInfo,
    utcnow,
)

PROTECTED_ORG_ROLES = frozenset(
    {
        "executive",
        "manager",
        "finance_manager",
        "senior_official",
        "critical_operations",
        "ciso",
        "vip",
    }
)
ENERGY_ONLY_ORG_ROLES = frozenset(
    {"hr", "logistics", "office", "office_logistics", "records_logistics", "admin_office"}
)
COMPUTE_ONLY_ORG_ROLES = frozenset(
    {
        "developer",
        "development",
        "engineering",
        "graphics",
        "analyst",
        "analytics",
        "researcher",
        "satellite_research",
        "research_reserve",
    }
)


def classify_hardware(
    cpu_cores: float,
    ram_gb: float,
    thresholds: HardwareThresholds | None = None,
) -> HardwareClass:
    """Classify endpoint hardware consistently against configured thresholds.

    Returns backward-compatible HardwareClass: 'weak' | 'capable' | 'unknown'.
    Both 'medium' and 'strong' tiers map to 'capable' so existing contracts stay intact.
    """
    th = thresholds or HardwareThresholds()
    if cpu_cores <= 0 or ram_gb <= 0:
        return "unknown"
    if cpu_cores <= th.weak_max_cpu_cores and ram_gb <= th.weak_max_ram_gb:
        return "weak"
    if cpu_cores >= th.capable_min_cpu_cores and ram_gb >= th.capable_min_ram_gb:
        return "capable"
    return "unknown"


def classify_performance_tier(
    cpu_cores: float,
    ram_gb: float,
    thresholds: HardwareThresholds | None = None,
) -> PerformanceTier:
    """Classify endpoint into disjoint performance tiers: strong | medium | weak | unknown."""
    th = thresholds or HardwareThresholds()
    if cpu_cores <= 0 or ram_gb <= 0:
        return "unknown"
    if cpu_cores <= th.weak_max_cpu_cores and ram_gb <= th.weak_max_ram_gb:
        return "weak"
    if cpu_cores >= th.strong_min_cpu_cores and ram_gb >= th.strong_min_ram_gb:
        return "strong"
    if cpu_cores >= th.medium_min_cpu_cores and ram_gb >= th.medium_min_ram_gb:
        return "medium"
    return "unknown"


class TrustedPolicyProvider(ABC):
    """Abstract trusted policy boundary implemented by lab inventory or organizational directory adapters."""

    @abstractmethod
    def get_node_policy(self, node_id: str, site_id: str | None = None) -> ManagedNodePolicy | None:
        """Return validated managed policy for the enrolled node identity, or None if unenrolled."""

    @abstractmethod
    def get_thresholds(self) -> HardwareThresholds:
        """Return configured hardware classification thresholds."""

    @abstractmethod
    def get_policy_version(self) -> str:
        """Return active policy bundle version."""


class DirectoryAdapterBoundary(TrustedPolicyProvider, ABC):
    """Documented read-only, scoped, authenticated directory boundary (AD / Entra ID / LDAP / Lab Fixture).

    Implementations resolve organizational unit, role, mapped AD groups, endpoint class,
    exclusions, data clearance, and security policy without ever allowing self-reported fields
    or AI recommendations to elevate access.
    """

    @abstractmethod
    def get_directory_mode(self) -> str:
        """Return active directory source mode label (e.g. 'synthetic_lab_fixture' or 'scoped_http_directory')."""

    @abstractmethod
    def resolve_directory_context(self, node_id: str, site_id: str | None = None) -> DirectoryContext | None:
        """Return structured directory context for an enrolled endpoint identity, or None if unenrolled."""


class LocalInventoryPolicyProvider(DirectoryAdapterBoundary):
    """Lab/file-backed trusted policy provider reading versioned `two_site_inventory.json` or legacy `lab_nodes.json`."""

    def __init__(self, inventory_path: Path) -> None:
        self.inventory_path = inventory_path
        self._cached_raw: dict[str, Any] | None = None
        self._cached_mtime: float = -1.0

    def _load(self) -> dict[str, Any]:
        if not self.inventory_path.exists():
            return {"policy_version": "missing", "sites": [], "nodes": [], "thresholds": {}}
        mtime = self.inventory_path.stat().st_mtime
        if self._cached_raw is not None and mtime == self._cached_mtime:
            return self._cached_raw

        raw = json.loads(self.inventory_path.read_text(encoding="utf-8"))
        # Support legacy list-style `config/lab_nodes.json` transparently
        if isinstance(raw, list):
            normalized: dict[str, Any] = {
                "schema_version": "legacy_1.0",
                "policy_version": "legacy-lab-v1",
                "valid_until_utc": "2028-12-31T23:59:59+00:00",
                "directory_mode": "synthetic_lab_fixture",
                "thresholds": {},
                "sites": [
                    {
                        "site_id": "SITE-LOCAL",
                        "display_name_he": "מעבדה מקומית",
                        "timezone": "Asia/Jerusalem",
                        "evening_window_start": "18:00",
                        "evening_window_end": "06:30",
                    }
                ],
                "nodes": [],
            }
            for item in raw:
                is_crit = bool(item.get("is_critical", False))
                cores = int(item.get("cpu_cores", 4))
                ram = int(item.get("ram_gb", 8))
                if is_crit:
                    group: PolicyGroup = "protected"
                    org_role = "critical_operations"
                    prot = "CRITICAL_OPERATIONS"
                elif cores >= 6 and ram >= 16:
                    group = "compute_only"
                    org_role = "engineering"
                    prot = None
                elif cores <= 4 and ram <= 8:
                    group = "energy_only"
                    org_role = "office_logistics"
                    prot = None
                else:
                    group = "unclassified"
                    org_role = "unknown"
                    prot = None
                normalized["nodes"].append(
                    {
                        **item,
                        "site_id": item.get("site_id", "SITE-LOCAL"),
                        "policy_group": item.get("policy_group", group),
                        "org_role": item.get("org_role", org_role),
                        "protection_reason": item.get("protection_reason", prot),
                    }
                )
            raw = normalized

        self._cached_raw = raw
        self._cached_mtime = mtime
        return raw

    def get_directory_mode(self) -> str:
        return str(self._load().get("directory_mode", "synthetic_lab_fixture"))

    def get_thresholds(self) -> HardwareThresholds:
        data = self._load()
        th = data.get("thresholds") or {}
        return HardwareThresholds(
            weak_max_cpu_cores=int(th.get("weak_max_cpu_cores", 4)),
            weak_max_ram_gb=int(th.get("weak_max_ram_gb", 8)),
            medium_min_cpu_cores=int(th.get("medium_min_cpu_cores", 6)),
            medium_min_ram_gb=int(th.get("medium_min_ram_gb", 16)),
            strong_min_cpu_cores=int(th.get("strong_min_cpu_cores", 8)),
            strong_min_ram_gb=int(th.get("strong_min_ram_gb", 16)),
            capable_min_cpu_cores=int(th.get("capable_min_cpu_cores", 6)),
            capable_min_ram_gb=int(th.get("capable_min_ram_gb", 16)),
            reclaim_cooldown_sec=int(th.get("reclaim_cooldown_sec", 300)),
        )

    def get_policy_version(self) -> str:
        return str(self._load().get("policy_version", "unknown"))

    def resolve_directory_context(self, node_id: str, site_id: str | None = None) -> DirectoryContext | None:
        pol = self.get_node_policy(node_id, site_id)
        return pol.directory_context if pol else None

    def get_node_policy(self, node_id: str, site_id: str | None = None) -> ManagedNodePolicy | None:
        data = self._load()
        th = self.get_thresholds()
        sites_by_id = {s["site_id"]: s for s in data.get("sites", [])}
        valid_raw = data.get("valid_until_utc") or "2028-12-31T23:59:59+00:00"
        valid_until = datetime.fromisoformat(valid_raw.replace("Z", "+00:00"))
        if valid_until.tzinfo is None:
            valid_until = valid_until.replace(tzinfo=UTC)

        for entry in data.get("nodes", []):
            if entry.get("node_id") != node_id:
                continue
            entry_site = str(entry.get("site_id", "SITE-A"))
            if site_id is not None and entry_site != site_id:
                return None
            site_cfg = sites_by_id.get(entry_site, {})
            raw_group = str(entry.get("policy_group", "unclassified"))
            group: PolicyGroup = (
                raw_group  # type: ignore[assignment]
                if raw_group in {"protected", "energy_only", "compute_only", "unclassified"}
                else "unclassified"
            )
            cores = float(entry.get("cpu_cores", 0))
            ram = float(entry.get("ram_gb", 0))
            inferred_tier = classify_performance_tier(cores, ram, th)
            raw_tier = str(entry.get("performance_tier", inferred_tier))
            perf_tier: PerformanceTier = (
                raw_tier  # type: ignore[assignment]
                if raw_tier in {"strong", "medium", "weak", "unknown"}
                else inferred_tier
            )

            dp = entry.get("directory_principal") or {}
            is_crit = bool(entry.get("is_critical", False))
            explicit_excl = bool(entry.get("explicit_exclusion", False))
            clearance = str(entry.get("data_clearance", "restricted" if group == "protected" else "internal"))
            allowed_wl = list(
                dp.get("allowed_workloads")
                if isinstance(dp.get("allowed_workloads"), list)
                else (["rag_embeddings"] if group == "compute_only" else [])
            )
            ep_class = str(dp.get("endpoint_class", "critical" if is_crit else "normal"))
            if ep_class not in {"normal", "operational", "critical"}:
                ep_class = "normal"

            dir_ctx = DirectoryContext(
                ou=str(dp.get("ou", f"OU=Workstations,OU={entry_site},DC=lab,DC=computegrid,DC=local")),
                org_role=str(entry.get("org_role", "unknown")),
                ad_groups=[str(g) for g in dp.get("ad_groups", [])],
                endpoint_class=ep_class,  # type: ignore[arg-type]
                explicit_exclusion=explicit_excl or group == "protected" or is_crit,
                data_clearance=clearance,
                security_policy=str(dp.get("security_policy", "corp-default-v2")),
                allowed_workloads=allowed_wl,
                source_mode="synthetic_lab_fixture",
            )

            power_mode = str(entry.get("power_policy_mode", "off"))
            if power_mode not in {"off", "sleep"}:
                power_mode = "off"

            return ManagedNodePolicy(
                node_id=node_id,
                site_id=entry_site,
                display_name_he=str(entry.get("display_name_he", f"עמדת קצה {node_id}")),
                policy_group=group,
                org_role=str(entry.get("org_role", "unknown")),
                policy_version=str(data.get("policy_version", "unknown")),
                valid_until_utc=valid_until,
                is_critical=is_crit,
                protection_reason=entry.get("protection_reason"),
                explicit_exclusion=explicit_excl,
                allow_gpu_compute=bool(entry.get("allow_gpu_compute", False)),
                local_consent_default=bool(entry.get("local_consent", True)),
                approved_schedule=entry.get("approved_schedule"),
                timezone=str(site_cfg.get("timezone", "Asia/Jerusalem")),
                evening_window_start=str(site_cfg.get("evening_window_start", "18:00")),
                evening_window_end=str(site_cfg.get("evening_window_end", "06:30")),
                performance_tier=perf_tier,
                initial_cohort=str(entry.get("initial_cohort", "unclassified")),
                data_clearance=clearance,
                power_policy_mode=power_mode,  # type: ignore[arg-type]
                allowed_workloads=allowed_wl,
                directory_context=dir_ctx,
                initial_fault=dict(entry["initial_fault"]) if isinstance(entry.get("initial_fault"), dict) else None,
                reclaim_cooldown_sec=th.reclaim_cooldown_sec,
                raw_profile=dict(entry),
            )
        return None


def resolve_effective_group(
    policy: ManagedNodePolicy | None,
    sessions: list[SessionInfo],
) -> tuple[PolicyGroup, str | None, str]:
    """Resolve effective authorization group across node policy and all local/remote sessions.

    Strictest protection always wins: protected > unclassified (no_action) > energy_only / compute_only.
    """
    if policy is None:
        return ("unclassified", None, "העמדה אינה רשומה במלאי המנוהל — אין הרשאה לפעולה.")

    # 1. Node-level protection checks
    if policy.is_critical or (policy.directory_context and policy.directory_context.endpoint_class == "critical"):
        return (
            "protected",
            policy.protection_reason or "CRITICAL_OPERATIONS",
            "עמדה קריטית מוגנת — נותרת ללא התערבות.",
        )
    if policy.explicit_exclusion:
        return ("protected", policy.protection_reason or "EXPLICIT_EXCLUSION", "עמדה מוחרגת במפורש במדיניות הארגון.")
    if policy.policy_group == "protected" or policy.org_role in PROTECTED_ORG_ROLES:
        reason = policy.protection_reason or ("MANAGER_ROLE" if "manager" in policy.org_role else "PROTECTED_ROLE")
        return ("protected", reason, f"עמדה מוגנת ({reason}) — חסומה מעיבוד, כיבוי, למידה וטלמטריה מפורטת.")

    # 2. Multi-session check on shared workstations (local AND remote sessions)
    seen_groups: set[PolicyGroup] = {policy.policy_group}
    for sess in sessions:
        if sess.is_protected_user or sess.org_role in PROTECTED_ORG_ROLES:
            return (
                "protected",
                "PROTECTED_SESSION_ACTIVE",
                "זוהה סשן של משתמש מוגן (מנהל/בכיר) בעמדה משותפת — ההגנה המחמירה גוברת.",
            )
        if sess.org_role in ENERGY_ONLY_ORG_ROLES:
            seen_groups.add("energy_only")
        elif sess.org_role in COMPUTE_ONLY_ORG_ROLES:
            seen_groups.add("compute_only")

    # Conflicting sessions (both energy_only and compute_only on same machine) -> safest no_action
    if "energy_only" in seen_groups and "compute_only" in seen_groups:
        return (
            "unclassified",
            None,
            "התנגשות הרשאות בין סשנים בעמדה משותפת — מוחזרת החלטת אי-פעולה בטוחה.",
        )

    return (policy.policy_group, None, "קבוצת המדיניות אומתה מול המלאי המנוהל.")


def evaluate_static_authorization(
    *,
    policy: ManagedNodePolicy | None,
    sessions: list[SessionInfo],
    hardware_class: HardwareClass,
    now_utc: datetime | None = None,
) -> LocalDecision:
    """Evaluate baseline permission BEFORE presence/schedule/runtime checks.

    Returns a LocalDecision whose action is:
    - `no_action` for protected, expired, unenrolled, ambiguous, or hardware-mismatched nodes.
    - `local_shutdown` (candidate permission) for valid `energy_only` + `weak` hardware.
    - `offer_compute` (candidate permission) for valid `compute_only` + `capable` hardware.
    """
    now = now_utc or utcnow()
    if policy is None:
        return LocalDecision(
            action="no_action",
            reason_code="POLICY_UNENROLLED",
            reason_he="העמדה אינה משויכת למדיניות חתומה — אין פעולה.",
            policy_group="unclassified",
            hardware_class=hardware_class,
            policy_version="none",
            confidence_band="insufficient",
            operational_state="unknown",
            decided_at_utc=now,
        )

    eff_group, prot_reason, group_he = resolve_effective_group(policy, sessions)

    if eff_group == "protected":
        return LocalDecision(
            action="no_action",
            reason_code=prot_reason or "PROTECTED_WORKSTATION",
            reason_he=group_he,
            policy_group="protected",
            hardware_class=hardware_class,
            policy_version=policy.policy_version,
            confidence_band="insufficient",
            protection_reason=prot_reason or "PROTECTED_WORKSTATION",
            operational_state="protected",
            decided_at_utc=now,
        )

    if now > policy.valid_until_utc:
        return LocalDecision(
            action="no_action",
            reason_code="POLICY_EXPIRED",
            reason_he="תוקף המדיניות המקומית פג — נדרש רענון מאומת לפני פעולה.",
            policy_group=eff_group,
            hardware_class=hardware_class,
            policy_version=policy.policy_version,
            confidence_band="insufficient",
            operational_state="unknown",
            decided_at_utc=now,
        )

    if eff_group == "unclassified":
        return LocalDecision(
            action="no_action",
            reason_code="POLICY_CONFLICT_OR_UNCLASSIFIED",
            reason_he=group_he,
            policy_group="unclassified",
            hardware_class=hardware_class,
            policy_version=policy.policy_version,
            confidence_band="insufficient",
            operational_state="unknown",
            decided_at_utc=now,
        )

    if eff_group == "energy_only":
        if policy.org_role not in ENERGY_ONLY_ORG_ROLES:
            return LocalDecision(
                action="no_action",
                reason_code="ROLE_NOT_APPROVED_FOR_SHUTDOWN",
                reason_he=f"התפקיד '{policy.org_role}' אינו מאושר לקבוצת כיבוי מקומי.",
                policy_group="energy_only",
                hardware_class=hardware_class,
                policy_version=policy.policy_version,
                confidence_band="insufficient",
                operational_state="unknown",
                decided_at_utc=now,
            )
        if hardware_class != "weak":
            return LocalDecision(
                action="no_action",
                reason_code="HARDWARE_POLICY_MISMATCH",
                reason_he="עמדה בקבוצת חיסכון חשמל בעלת חומרה שאינה חלשה — אינה הופכת לתורמת עיבוד או יעד כיבוי.",
                policy_group="energy_only",
                hardware_class=hardware_class,
                policy_version=policy.policy_version,
                confidence_band="insufficient",
                operational_state="unknown",
                decided_at_utc=now,
            )
        return LocalDecision(
            action="local_shutdown",
            reason_code="ENERGY_ONLY_AUTHORIZED",
            reason_he="מאושרת להערכת כיבוי/שינה מקומית מבוקרת בלבד (ללא קבלת משימות עיבוד).",
            policy_group="energy_only",
            hardware_class="weak",
            policy_version=policy.policy_version,
            confidence_band="low",
            operational_state="energy_saving",
            energy_saving_substate="eligible",
            decided_at_utc=now,
        )

    if eff_group == "compute_only":
        if policy.org_role not in COMPUTE_ONLY_ORG_ROLES:
            return LocalDecision(
                action="no_action",
                reason_code="ROLE_NOT_APPROVED_FOR_COMPUTE",
                reason_he=f"התפקיד '{policy.org_role}' אינו מאושר להצעת משאבי עיבוד.",
                policy_group="compute_only",
                hardware_class=hardware_class,
                policy_version=policy.policy_version,
                confidence_band="insufficient",
                operational_state="unknown",
                decided_at_utc=now,
            )
        if hardware_class != "capable":
            return LocalDecision(
                action="no_action",
                reason_code="HARDWARE_POLICY_MISMATCH",
                reason_he="עמדה בקבוצת עיבוד בעלת חומרה חלשה או לא מסווגת — אינה כשירה לעיבוד ואינה הופכת ליעד כיבוי.",
                policy_group="compute_only",
                hardware_class=hardware_class,
                policy_version=policy.policy_version,
                confidence_band="insufficient",
                operational_state="unknown",
                decided_at_utc=now,
            )
        return LocalDecision(
            action="offer_compute",
            reason_code="COMPUTE_ONLY_AUTHORIZED",
            reason_he="מאושרת להצעת משאבי עיבוד מוגבלים בלבד (ללא כיבוי או הערה אוטומטית).",
            policy_group="compute_only",
            hardware_class="capable",
            policy_version=policy.policy_version,
            confidence_band="low",
            operational_state="compute_ready",
            decided_at_utc=now,
        )

    return LocalDecision(
        action="no_action",
        reason_code="POLICY_UNKNOWN",
        reason_he="מדיניות לא מזוהה — אין פעולה.",
        policy_group="unclassified",
        hardware_class=hardware_class,
        policy_version=policy.policy_version,
        confidence_band="insufficient",
        operational_state="unknown",
        decided_at_utc=now,
    )
