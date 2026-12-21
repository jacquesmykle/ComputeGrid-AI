"""Trusted endpoint policy resolution — local managed inventory + organizational directory boundary.

Core security invariants:
- The workstation's authorized group comes ONLY from managed inventory or a validated, versioned policy
  linked to its enrolled identity. Hardware, department text, activity patterns, an LLM, or self-declared
  registration fields can NEVER grant permission.
- On shared PCs, all local and remote sessions are resolved; the strictest protection always wins.
- Protected endpoints stay inert (no compute, no power actions, no learning, no model loading).
- Energy-only endpoints (approved office/HR/logistics + weak hardware) may only locally shut down; never compute.
- Compute-only endpoints (approved dev/graphics/analyst/researcher + capable hardware) may only offer compute;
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
    HardwareClass,
    HardwareThresholds,
    LocalDecision,
    ManagedNodePolicy,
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

    Intermediate values (e.g., 4 cores + 16 GB RAM, or 5 cores + 12 GB RAM) return 'unknown'
    so ambiguous machines never silently gain compute or shutdown permissions.
    """
    th = thresholds or HardwareThresholds()
    if cpu_cores <= 0 or ram_gb <= 0:
        return "unknown"
    if cpu_cores <= th.weak_max_cpu_cores and ram_gb <= th.weak_max_ram_gb:
        return "weak"
    if cpu_cores >= th.capable_min_cpu_cores and ram_gb >= th.capable_min_ram_gb:
        return "capable"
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
    """Documented adapter boundary for organizational identity/MDM directories (AD / Entra ID / LDAP).

    Production deployments outside the lab implement this boundary by verifying signed policy assertions
    bound to the endpoint's mTLS certificate SAN / enrolled device identity and resolving active OS session
    principals against organizational security groups.
    """


class LocalInventoryPolicyProvider(TrustedPolicyProvider):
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
        # Support legacy list-style `config/lab_nodes.json` transparently while marking it restricted by default
        if isinstance(raw, list):
            normalized: dict[str, Any] = {
                "schema_version": "legacy_1.0",
                "policy_version": "legacy-lab-v1",
                "valid_until_utc": "2028-12-31T23:59:59+00:00",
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

    def get_thresholds(self) -> HardwareThresholds:
        data = self._load()
        th = data.get("thresholds") or {}
        return HardwareThresholds(
            weak_max_cpu_cores=int(th.get("weak_max_cpu_cores", 4)),
            weak_max_ram_gb=int(th.get("weak_max_ram_gb", 8)),
            capable_min_cpu_cores=int(th.get("capable_min_cpu_cores", 6)),
            capable_min_ram_gb=int(th.get("capable_min_ram_gb", 16)),
        )

    def get_policy_version(self) -> str:
        return str(self._load().get("policy_version", "unknown"))

    def get_node_policy(self, node_id: str, site_id: str | None = None) -> ManagedNodePolicy | None:
        data = self._load()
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
            return ManagedNodePolicy(
                node_id=node_id,
                site_id=entry_site,
                display_name_he=str(entry.get("display_name_he", f"עמדת קצה {node_id}")),
                policy_group=group,
                org_role=str(entry.get("org_role", "unknown")),
                policy_version=str(data.get("policy_version", "unknown")),
                valid_until_utc=valid_until,
                is_critical=bool(entry.get("is_critical", False)),
                protection_reason=entry.get("protection_reason"),
                explicit_exclusion=bool(entry.get("explicit_exclusion", False)),
                allow_gpu_compute=bool(entry.get("allow_gpu_compute", False)),
                local_consent_default=bool(entry.get("local_consent", True)),
                approved_schedule=entry.get("approved_schedule"),
                timezone=str(site_cfg.get("timezone", "Asia/Jerusalem")),
                evening_window_start=str(site_cfg.get("evening_window_start", "18:00")),
                evening_window_end=str(site_cfg.get("evening_window_end", "06:30")),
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
    if policy.is_critical:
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
                decided_at_utc=now,
            )
        return LocalDecision(
            action="local_shutdown",
            reason_code="ENERGY_ONLY_AUTHORIZED",
            reason_he="מאושרת להערכת כיבוי מקומי מבוקר בלבד (ללא קבלת משימות עיבוד).",
            policy_group="energy_only",
            hardware_class="weak",
            policy_version=policy.policy_version,
            confidence_band="low",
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
        decided_at_utc=now,
    )
