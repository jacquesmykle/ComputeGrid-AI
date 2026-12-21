"""Typed domain models, separated state axes, and versioned protocol envelopes for Endpoint Agents."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

PROTOCOL_VERSION = "2.0"

PolicyGroup = Literal["protected", "energy_only", "compute_only", "unclassified"]
HardwareClass = Literal["weak", "capable", "unknown"]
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
PowerState = Literal["on", "shutdown_pending", "simulated_off", "confirmed_off", "unknown"]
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
) -> LegacyNodeStatus:
    """Map separated state axes to a backward-compatible legacy status without hiding truth."""
    if connection_state == "offline":
        return "offline"
    if power_state in {"simulated_off", "confirmed_off"}:
        return "sleep"
    if execution_state in {"executing", "stopping"}:
        return "processing"
    if policy_group == "protected":
        return "user_active"
    if presence_state in {"active", "remote_active", "unknown"}:
        return "user_active"
    if execution_state in {"stopped_by_user", "cooldown", "emergency_stopped"}:
        return "user_active"
    return "available"


@dataclass(frozen=True)
class HardwareThresholds:
    weak_max_cpu_cores: int = 4
    weak_max_ram_gb: int = 8
    capable_min_cpu_cores: int = 6
    capable_min_ram_gb: int = 16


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
    raw_profile: dict[str, Any] = field(default_factory=dict)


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
            "decided_at_utc": self.decided_at_utc.isoformat(),
        }


@dataclass(frozen=True)
class ShutdownEvent:
    outcome: ShutdownOutcome
    reason_code: str
    reason_he: str
    simulated: bool
    countdown_sec: int = 0
    snooze_until_utc: datetime | None = None
    timestamp_utc: datetime = field(default_factory=utcnow)

    def to_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome,
            "reason_code": self.reason_code,
            "reason_he": self.reason_he,
            "simulated": self.simulated,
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
) -> dict[str, Any]:
    """Construct a versioned protocol envelope with monotonic sequence and UTC metadata."""
    return {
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
