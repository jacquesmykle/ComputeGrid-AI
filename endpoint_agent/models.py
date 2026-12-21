"""Typed domain models, separated state axes, 8-check health models, and protocol envelopes for Endpoint Agents."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

PROTOCOL_VERSION = "2.1"

PolicyGroup = Literal["protected", "energy_only", "compute_only", "unclassified"]
HardwareClass = Literal["weak", "capable", "unknown"]
PerformanceTier = Literal["strong", "medium", "weak", "unknown"]
OperationalState = Literal[
    "protected",
    "energy_saving",
    "unhealthy",
    "temporarily_busy",
    "compute_ready",
    "computing",
    "unknown",
]
EnergySavingSubstate = Literal["none", "eligible", "countdown", "asleep", "off"]
HealthCheckStatus = Literal["pass", "fail", "unknown", "not_applicable"]
HealthSeverity = Literal["info", "low", "medium", "high", "critical"]
OverallHealthStatus = Literal["healthy", "degraded", "unhealthy", "unknown"]
PresenceState = Literal[
    "active",
    "idle",
    "locked",
    "logged_off",
    "remote_active",
    "remote_disconnected",
    "unknown",
]
ConnectionState = Literal["connected", "degraded", "disconnected", "offline"]
PowerState = Literal["on", "shutdown_pending", "simulated_sleep", "simulated_off", "confirmed_off", "unknown"]
ExecutionState = Literal[
    "idle",
    "offering",
    "executing",
    "stopping",
    "cooldown",
    "stopped_by_user",
    "emergency_stopped",
]
LocalActionType = Literal["offer_compute", "local_shutdown", "no_action"]
ConfidenceBand = Literal["insufficient", "low", "medium", "high"]
ShutdownOutcome = Literal["planned", "cancelled", "deferred", "attempted", "failed", "confirmed"]
LegacyNodeStatus = Literal["available", "processing", "user_active", "sleep", "offline", "error"]


def utcnow() -> datetime:
    return datetime.now(UTC)


def derive_legacy_status(
    *,
    policy_group: PolicyGroup,
    presence_state: PresenceState,
    connection_state: ConnectionState,
    power_state: PowerState,
    execution_state: ExecutionState,
    health_status: OverallHealthStatus = "healthy",
) -> LegacyNodeStatus:
    """Map separated state axes to a backward-compatible legacy status without hiding truth.

    Compatibility note for frozen frontend (`frontend/src/utils/hebrewFormat.tsx`):
    The frozen UI maps `status === "error"` to `"הקשר נותק"` (offline/lost contact).
    Therefore, a connected but `unhealthy` PC keeps `status="available"` (with `offer_active=False`,
    truthful `connected=True`, `presence_state="idle"`, and a clear Hebrew fault explanation in
    `last_decision_reason_he`), while reporting `operational_state="unhealthy"` via additive fields & `/api/v2`.
    """
    if connection_state == "offline":
        return "offline"
    if power_state in {"simulated_sleep", "simulated_off", "confirmed_off"}:
        return "sleep"
    if execution_state in {"executing", "stopping"}:
        return "processing"
    if policy_group == "protected":
        return "user_active"
    if presence_state in {"active", "remote_active", "unknown"}:
        return "user_active"
    if execution_state in {"stopped_by_user", "cooldown", "emergency_stopped"}:
        return "user_active"
    # Even if health_status == "unhealthy", keep legacy status "available" while connected & idle
    # so frozen frontend never falsely claims lost connectivity or active user.
    _ = health_status
    return "available"


def derive_operational_state(
    *,
    policy_group: PolicyGroup,
    presence_state: PresenceState,
    connection_state: ConnectionState,
    power_state: PowerState,
    execution_state: ExecutionState,
    health_status: OverallHealthStatus,
    offer_active: bool,
    active_chunk_id: str | None = None,
    has_temporary_pressure: bool = False,
) -> tuple[OperationalState, EnergySavingSubstate]:
    """Derive a single disjoint operational classification + energy-saving substate.

    Every machine is counted into exactly ONE operational state:
    protected | energy_saving | unhealthy | temporarily_busy | compute_ready | computing | unknown
    """
    if connection_state in {"offline", "disconnected"}:
        return ("unknown", "none")

    if policy_group == "protected":
        return ("protected", "none")

    if health_status == "unhealthy":
        return ("unhealthy", "none")

    if policy_group == "energy_only":
        if power_state in {"simulated_off", "confirmed_off"}:
            return ("energy_saving", "off")
        if power_state == "simulated_sleep":
            return ("energy_saving", "asleep")
        if power_state == "shutdown_pending":
            return ("energy_saving", "countdown")
        if presence_state in {"active", "remote_active"}:
            return ("temporarily_busy", "none")
        if presence_state in {"unknown"}:
            return ("unknown", "none")
        return ("energy_saving", "eligible")

    if policy_group == "compute_only":
        if execution_state in {"executing", "stopping"} and active_chunk_id:
            return ("computing", "none")
        if (
            presence_state in {"active", "remote_active", "remote_disconnected"}
            or execution_state in {"cooldown", "stopped_by_user"}
            or has_temporary_pressure
        ):
            return ("temporarily_busy", "none")
        if presence_state == "unknown" or health_status == "unknown":
            return ("unknown", "none")
        if offer_active and health_status in {"healthy", "degraded"} and power_state == "on":
            return ("compute_ready", "none")
        if execution_state == "emergency_stopped":
            return ("temporarily_busy", "none")
        return ("temporarily_busy", "none")

    return ("unknown", "none")


@dataclass(frozen=True)
class HardwareThresholds:
    weak_max_cpu_cores: int = 4
    weak_max_ram_gb: int = 8
    medium_min_cpu_cores: int = 6
    medium_min_ram_gb: int = 16
    strong_min_cpu_cores: int = 8
    strong_min_ram_gb: int = 16
    capable_min_cpu_cores: int = 6
    capable_min_ram_gb: int = 16
    reclaim_cooldown_sec: int = 300


@dataclass(frozen=True)
class DirectoryContext:
    ou: str
    org_role: str
    ad_groups: list[str]
    endpoint_class: Literal["normal", "operational", "critical"]
    explicit_exclusion: bool
    data_clearance: str
    security_policy: str
    allowed_workloads: list[str]
    source_mode: Literal["synthetic_lab_fixture", "scoped_http_directory", "unenrolled"]
    verified_at_utc: datetime = field(default_factory=utcnow)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ou": self.ou,
            "org_role": self.org_role,
            "ad_groups": list(self.ad_groups),
            "endpoint_class": self.endpoint_class,
            "explicit_exclusion": self.explicit_exclusion,
            "data_clearance": self.data_clearance,
            "security_policy": self.security_policy,
            "allowed_workloads": list(self.allowed_workloads),
            "source_mode": self.source_mode,
            "verified_at_utc": self.verified_at_utc.isoformat(),
        }


@dataclass(frozen=True)
class SessionInfo:
    session_id: str
    user_pseudonym: str
    org_role: str = "standard"
    is_protected_user: bool = False
    is_remote: bool = False
    is_active: bool = True
    is_locked: bool = False
    is_disconnected: bool = False
    idle_seconds: float = 0.0


@dataclass(frozen=True)
class ManagedNodePolicy:
    node_id: str
    site_id: str
    display_name_he: str
    policy_group: PolicyGroup
    org_role: str
    policy_version: str
    valid_until_utc: datetime
    is_critical: bool = False
    protection_reason: str | None = None
    explicit_exclusion: bool = False
    allow_gpu_compute: bool = False
    local_consent_default: bool = True
    approved_schedule: dict[str, Any] | None = None
    timezone: str = "Asia/Jerusalem"
    evening_window_start: str = "18:00"
    evening_window_end: str = "06:30"
    performance_tier: PerformanceTier = "unknown"
    initial_cohort: str = "unclassified"
    data_clearance: str = "internal"
    power_policy_mode: Literal["off", "sleep"] = "off"
    allowed_workloads: list[str] = field(default_factory=lambda: ["rag_embeddings"])
    directory_context: DirectoryContext | None = None
    initial_fault: dict[str, Any] | None = None
    reclaim_cooldown_sec: int = 300
    raw_profile: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class HealthCheckResult:
    check_name: str
    status: HealthCheckStatus
    severity: HealthSeverity
    reason_code: str
    reason_he: str
    evidence_source: str
    safe_remediation_he: str | None
    observed_at_utc: datetime
    expires_at_utc: datetime
    metrics: dict[str, Any] = field(default_factory=dict)
    hard_safety_failure: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "check_name": self.check_name,
            "status": self.status,
            "severity": self.severity,
            "reason_code": self.reason_code,
            "reason_he": self.reason_he,
            "evidence_source": self.evidence_source,
            "safe_remediation_he": self.safe_remediation_he,
            "observed_at_utc": self.observed_at_utc.isoformat(),
            "expires_at_utc": self.expires_at_utc.isoformat(),
            "metrics": dict(self.metrics),
            "hard_safety_failure": self.hard_safety_failure,
        }


@dataclass(frozen=True)
class HealthReport:
    overall_status: OverallHealthStatus
    checks: list[HealthCheckResult]
    active_fault_codes: list[str]
    hard_safety_stop: bool
    observed_at_utc: datetime
    is_retest_result: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "overall_status": self.overall_status,
            "checks": [c.to_dict() for c in self.checks],
            "active_fault_codes": list(self.active_fault_codes),
            "hard_safety_stop": self.hard_safety_stop,
            "observed_at_utc": self.observed_at_utc.isoformat(),
            "is_retest_result": self.is_retest_result,
        }


@dataclass(frozen=True)
class HardwareSnapshot:
    modeled_cpu_cores: int
    modeled_ram_gb: float
    enforceable_cpu_cores: float
    enforceable_ram_gb: float
    available_ram_gb: float
    cpu_percent: float
    ram_percent: float
    temperature_c: float | None
    on_battery: bool
    verified_gpu_count: int
    usable_gpus: list[str]
    modeled_gpu_label: str | None
    hardware_class: HardwareClass
    telemetry_source: Literal["cgroup", "host_os", "fixture_modeled"]
    offered_cpu_cores: float
    offered_ram_gb: float
    scratch_free_gb: float
    thermal_ok: bool
    power_ok: bool
    memory_ok: bool
    veto_reasons: list[str] = field(default_factory=list)
    performance_tier: PerformanceTier = "unknown"
    cpu_model: str = "x86_64 Generic CPU"
    disk_type: str = "ssd_virtual"
    disk_capacity_gb: float = 0.0
    network_link_up: bool = True
    network_speed_mbps: float = 100.0
    hardware_inventory: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PresenceSnapshot:
    presence_state: PresenceState
    sessions: list[SessionInfo]
    idle_seconds: float
    unsaved_work_risk: bool = False
    update_in_progress: bool = False
    backup_in_progress: bool = False
    protected_process_running: bool = False
    os_inhibitor_active: bool = False
    source: str = "deterministic_lab"
    reason_code: str = "PRESENCE_OBSERVED"
    reason_he: str = "מצב נוכחות זוהה"


@dataclass(frozen=True)
class ScheduleForecast:
    eligible_for_learning: bool
    confidence_band: ConfidenceBand
    comparable_days: int
    predicted_start_hour: float | None
    predicted_end_hour: float | None
    end_buffer_min: int
    after_expected_workday: bool
    inside_evening_window: bool
    is_weekend_or_holiday: bool
    source: Literal["learned", "approved_schedule", "observation_only", "disabled_protected"]
    reason_code: str
    reason_he: str
    expected_idle_horizon_hours: float | None = None
    observed_days_count: int = 0
    synthetic_days_count: int = 0

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "confidence_band": self.confidence_band,
            "comparable_days": self.comparable_days,
            "predicted_start_hour": self.predicted_start_hour,
            "predicted_end_hour": self.predicted_end_hour,
            "end_buffer_min": self.end_buffer_min,
            "after_expected_workday": self.after_expected_workday,
            "inside_evening_window": self.inside_evening_window,
            "source": self.source,
            "reason_code": self.reason_code,
            "expected_idle_horizon_hours": self.expected_idle_horizon_hours,
            "observed_days_count": self.observed_days_count,
            "synthetic_days_count": self.synthetic_days_count,
        }


@dataclass(frozen=True)
class LocalDecision:
    action: LocalActionType
    reason_code: str
    reason_he: str
    policy_group: PolicyGroup
    hardware_class: HardwareClass
    policy_version: str
    confidence_band: ConfidenceBand
    forecast_window: dict[str, Any] | None = None
    protection_reason: str | None = None
    operational_state: OperationalState = "unknown"
    energy_saving_substate: EnergySavingSubstate = "none"
    evidence_source: str = "endpoint_policy_engine"
    decided_at_utc: datetime = field(default_factory=utcnow)

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "reason_code": self.reason_code,
            "reason_he": self.reason_he,
            "policy_group": self.policy_group,
            "hardware_class": self.hardware_class,
            "policy_version": self.policy_version,
            "confidence_band": self.confidence_band,
            "forecast_window": self.forecast_window,
            "protection_reason": self.protection_reason,
            "operational_state": self.operational_state,
            "energy_saving_substate": self.energy_saving_substate,
            "evidence_source": self.evidence_source,
            "decided_at_utc": self.decided_at_utc.isoformat(),
        }


@dataclass(frozen=True)
class ShutdownEvent:
    outcome: ShutdownOutcome
    reason_code: str
    reason_he: str
    simulated: bool
    target_mode: Literal["off", "sleep"] = "off"
    countdown_sec: int = 0
    snooze_until_utc: datetime | None = None
    timestamp_utc: datetime = field(default_factory=utcnow)

    def to_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome,
            "reason_code": self.reason_code,
            "reason_he": self.reason_he,
            "simulated": self.simulated,
            "target_mode": self.target_mode,
            "countdown_sec": self.countdown_sec,
            "snooze_until_utc": self.snooze_until_utc.isoformat() if self.snooze_until_utc else None,
            "timestamp_utc": self.timestamp_utc.isoformat(),
        }


def build_envelope(
    *,
    msg_type: str,
    site_id: str,
    node_id: str | None,
    boot_session_id: str,
    seq: int,
    policy_version: str,
    payload: dict[str, Any],
    expires_at_utc: datetime | None = None,
    priority: Literal["normal", "high"] = "normal",
    lab_epoch: int | None = None,
) -> dict[str, Any]:
    """Construct a versioned protocol envelope with monotonic sequence and UTC metadata."""
    env: dict[str, Any] = {
        "protocol_version": PROTOCOL_VERSION,
        "event_id": f"EVT-{uuid.uuid4().hex[:12].upper()}",
        "type": msg_type,
        "priority": priority,
        "site_id": site_id,
        "node_id": node_id,
        "boot_session_id": boot_session_id,
        "seq": seq,
        "policy_version": policy_version,
        "timestamp_utc": utcnow().isoformat(),
        "expires_at_utc": expires_at_utc.isoformat() if expires_at_utc else None,
        "payload": payload,
    }
    if lab_epoch is not None:
        env["lab_epoch"] = lab_epoch
    return env
