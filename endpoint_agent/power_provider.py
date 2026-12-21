"""Endpoint-owned local power providers and safe graceful shutdown coordinator.

Hard safety invariants:
- Physical OS shutdown (`ALLOW_REAL_OS_SHUTDOWN`) and sleep (`ALLOW_REAL_OS_SLEEP`) are kept strictly
  separate and HARD-DISABLED in Docker, ESXi lab VMs, shared-host development, and CI.
- `SimulatedPowerProvider` is the default and only provider permitted in containers, CI, and lab VMs.
- No remote API, gateway, or LLM command can invoke or enable physical power actions.
- Every pre-shutdown safety condition is rechecked immediately before acting; applications are NEVER
  force-closed.
- Distinct outcomes are tracked separately: planned, cancelled, deferred, attempted, failed, confirmed.
"""

from __future__ import annotations

import logging
import os
import platform
import shutil
import subprocess
from abc import ABC, abstractmethod
from datetime import datetime, timedelta
from pathlib import Path

from endpoint_agent.models import (
    HardwareClass,
    ManagedNodePolicy,
    PolicyGroup,
    PowerState,
    PresenceSnapshot,
    ScheduleForecast,
    ShutdownEvent,
    utcnow,
)
from endpoint_agent.user_control import LocalUserControlStore

logger = logging.getLogger("computegrid.power")

LAB_TOPOLOGIES = frozenset(
    {"local_native", "esxi_docker_single_host", "esxi_multi_vm", "esxi_two_site", "two_site_demo"}
)


def is_physical_power_hard_disabled() -> tuple[bool, str]:
    """Enforce hard disablement of real OS power actions in Docker, CI, shared dev, and lab VM profiles."""
    if Path("/.dockerenv").exists():
        return True, "DOCKER_CONTAINER_DETECTED"
    if os.getenv("CI", "").lower() in {"true", "1"} or os.getenv("GITHUB_ACTIONS", "").lower() == "true":
        return True, "CI_ENVIRONMENT_DETECTED"
    if os.getenv("PYTEST_CURRENT_TEST"):
        return True, "TEST_ENVIRONMENT_DETECTED"
    topo = os.getenv("DEPLOYMENT_TOPOLOGY", "local_native").lower()
    if topo in LAB_TOPOLOGIES:
        return True, f"LAB_TOPOLOGY_{topo.upper()}"
    return False, ""


class PowerProvider(ABC):
    @property
    @abstractmethod
    def is_simulated(self) -> bool:
        """True when power transitions are simulated rather than physical OS power-offs."""

    @abstractmethod
    def execute_graceful_shutdown(self, *, reason_he: str) -> ShutdownEvent:
        """Attempt a graceful local shutdown (never force-closing apps)."""

    @abstractmethod
    def reset_simulated_off(self) -> bool:
        """Lab-only reset out of simulated off state; always returns False for physical providers."""


class SimulatedPowerProvider(PowerProvider):
    """Safe default power provider for Docker, ESXi lab VMs, shared dev, and CI."""

    def __init__(self) -> None:
        self.simulated_off: bool = False
        self.last_shutdown_at_utc: datetime | None = None

    @property
    def is_simulated(self) -> bool:
        return True

    def execute_graceful_shutdown(self, *, reason_he: str) -> ShutdownEvent:
        self.simulated_off = True
        self.last_shutdown_at_utc = utcnow()
        return ShutdownEvent(
            outcome="confirmed",
            reason_code="SIMULATED_SHUTDOWN_CONFIRMED",
            reason_he=f"העמדה עברה למצב כבויה בהדמיה [סימולציה]. {reason_he}".strip(),
            simulated=True,
            timestamp_utc=self.last_shutdown_at_utc,
        )

    def reset_simulated_off(self) -> bool:
        was_off = self.simulated_off
        self.simulated_off = False
        return was_off


class GracefulNativeShutdownProvider(PowerProvider):
    """Strictly opt-in graceful native OS shutdown restricted to standalone enrolled non-lab endpoints."""

    def __init__(self, *, allow_real_os_shutdown: bool = False, standalone_enrolled: bool = False) -> None:
        self._allow = allow_real_os_shutdown
        self._standalone_enrolled = standalone_enrolled

    @property
    def is_simulated(self) -> bool:
        return False

    def execute_graceful_shutdown(self, *, reason_he: str) -> ShutdownEvent:
        hard_disabled, disable_reason = is_physical_power_hard_disabled()
        if hard_disabled or not self._allow or not self._standalone_enrolled:
            return ShutdownEvent(
                outcome="deferred",
                reason_code=disable_reason or "REAL_SHUTDOWN_DISABLED",
                reason_he="כיבוי פיזי חסום במדיניות הסביבה (מותר רק בעמדות עצמאיות רשומות עם opt-in מפורש).",
                simulated=False,
            )

        sys_name = platform.system().lower()
        try:
            if sys_name == "linux":
                systemctl = shutil.which("systemctl")
                if not systemctl:
                    raise FileNotFoundError("systemctl not found")
                # Graceful poweroff (no --force), honors systemd inhibitors
                subprocess.Popen([systemctl, "poweroff"])  # noqa: S603
            elif sys_name == "windows":
                shutdown_bin = shutil.which("shutdown.exe")
                if not shutdown_bin:
                    raise FileNotFoundError("shutdown.exe not found")
                # Graceful shutdown WITHOUT /f (never force-close applications!)
                subprocess.Popen([shutdown_bin, "/s", "/t", "30", "/c", "ComputeGrid: כיבוי חיסכון בחשמל"])  # noqa: S603
            else:
                raise RuntimeError(f"Unsupported OS: {sys_name}")

            return ShutdownEvent(
                outcome="attempted",
                reason_code="NATIVE_SHUTDOWN_ATTEMPTED",
                reason_he=f"נשלחה בקשת כיבוי מדורג למערכת ההפעלה (ממתין לאימות חיצוני/אתחול). {reason_he}".strip(),
                simulated=False,
            )
        except Exception as exc:
            logger.error("Graceful native shutdown failed: %s", exc)
            return ShutdownEvent(
                outcome="failed",
                reason_code="NATIVE_SHUTDOWN_FAILED",
                reason_he=f"כשל בהפעלת כיבוי מדורג: {exc}",
                simulated=False,
            )

    def reset_simulated_off(self) -> bool:
        return False


def create_power_provider(*, allow_real_os_shutdown: bool = False, standalone_enrolled: bool = False) -> PowerProvider:
    hard_disabled, _ = is_physical_power_hard_disabled()
    if allow_real_os_shutdown and standalone_enrolled and not hard_disabled:
        return GracefulNativeShutdownProvider(allow_real_os_shutdown=True, standalone_enrolled=True)
    return SimulatedPowerProvider()


class LocalShutdownCoordinator:
    """State machine managing Hebrew warning countdown, logged-off grace, rechecks, and outcome history."""

    def __init__(
        self,
        *,
        power_provider: PowerProvider,
        user_controls: LocalUserControlStore,
        idle_threshold_min: int = 30,
        countdown_sec: int = 60,
        logged_off_grace_sec: int = 30,
    ) -> None:
        self.power_provider = power_provider
        self.user_controls = user_controls
        self.idle_threshold_min = max(1, idle_threshold_min)
        self.countdown_sec = max(1, countdown_sec)
        self.logged_off_grace_sec = max(1, logged_off_grace_sec)

        self.pending_deadline_utc: datetime | None = None
        self.power_state: PowerState = "on"
        self.events: list[ShutdownEvent] = []
        self.warning_message_he: str | None = None

    def _record(self, ev: ShutdownEvent) -> ShutdownEvent:
        self.events.append(ev)
        if len(self.events) > 50:
            self.events = self.events[-50:]
        return ev

    def cancel_pending(self, *, reason_code: str, reason_he: str, now: datetime | None = None) -> ShutdownEvent | None:
        if self.pending_deadline_utc is None and self.power_state != "shutdown_pending":
            return None
        self.pending_deadline_utc = None
        self.warning_message_he = None
        if self.power_state == "shutdown_pending":
            self.power_state = "on"
        return self._record(
            ShutdownEvent(
                outcome="cancelled",
                reason_code=reason_code,
                reason_he=reason_he,
                simulated=self.power_provider.is_simulated,
                timestamp_utc=now or utcnow(),
            )
        )

    def reset_lab_power(self) -> None:
        self.pending_deadline_utc = None
        self.warning_message_he = None
        self.power_provider.reset_simulated_off()
        self.power_state = "on"

    def check_safety_blockers(
        self,
        *,
        policy: ManagedNodePolicy | None,
        policy_group: PolicyGroup,
        hardware_class: HardwareClass,
        presence: PresenceSnapshot,
        forecast: ScheduleForecast,
        emergency_stop_active: bool,
        policy_stale: bool,
        now_utc: datetime,
    ) -> tuple[str, str] | None:
        """Return (reason_code, reason_he) if ANY precondition blocks local shutdown; None if safe."""
        if emergency_stop_active:
            return "EMERGENCY_STOP_ACTIVE", "עצירת חירום פעילה — פעולות כיבוי מבוטלות."
        if policy is None or policy_stale or now_utc > policy.valid_until_utc:
            return "STALE_OR_MISSING_POLICY", "מדיניות מקומית חסרה או פגת תוקף — הכיבוי נדחה."
        if policy_group != "energy_only":
            return "GROUP_NOT_ENERGY_ONLY", "העמדה אינה משויכת לקבוצת חיסכון חשמל בלבד — כיבוי אסור."
        if hardware_class != "weak":
            return "HARDWARE_NOT_WEAK", "חומרת העמדה אינה מסווגת כחלשה — כיבוי מקומי חסום."

        blocked, blk_code, blk_he = self.user_controls.is_shutdown_blocked(now_utc)
        if blocked:
            return blk_code or "USER_OVERRIDE", blk_he

        if presence.presence_state in {"active", "remote_active"}:
            return "USER_ACTIVE", "זוהה משתמש פעיל — הכיבוי בוטל."
        if presence.presence_state == "remote_disconnected":
            return "REMOTE_SESSION_DISCONNECTED", "סשן מרוחק מנותק — ממתין להתנתקות בטוחה לפני כיבוי."
        if presence.presence_state == "unknown":
            return "PRESENCE_UNKNOWN", "מצב הסשן אינו ניתן לאימות — הכיבוי נדחה."
        if presence.unsaved_work_risk:
            return "UNSAVED_WORK_RISK", "זוהה סיכון לעבודה לא שמורה — הכיבוי נדחה עד יציאה בטוחה."
        if presence.update_in_progress:
            return "OS_UPDATE_IN_PROGRESS", "עדכון מערכת פעיל — הכיבוי נדחה."
        if presence.backup_in_progress:
            return "BACKUP_IN_PROGRESS", "גיבוי פעיל — הכיבוי נדחה."
        if presence.protected_process_running:
            return "PROTECTED_PROCESS_ACTIVE", "תהליך עבודה מוגן פעיל — הכיבוי נדחה."
        if presence.os_inhibitor_active:
            return "OS_INHIBITOR_ACTIVE", "חוסם כיבוי של מערכת ההפעלה פעיל — הכיבוי נדחה."

        if not forecast.inside_evening_window:
            return "OUTSIDE_EVENING_WINDOW", "מחוץ לחלון הערב המאושר לכיבוי."
        if forecast.source == "observation_only" or forecast.confidence_band == "insufficient":
            return forecast.reason_code, forecast.reason_he
        if not forecast.after_expected_workday:
            return "BEFORE_WORKDAY_END_BUFFER", forecast.reason_he

        # Lock alone without sufficient sustained idle is insufficient!
        if presence.presence_state != "logged_off":
            if presence.idle_seconds < self.idle_threshold_min * 60.0:
                rem = int(max(1, (self.idle_threshold_min * 60.0 - presence.idle_seconds) // 60))
                return (
                    "INSUFFICIENT_IDLE_DURATION",
                    f"חוסר הפעילות טרם הגיע לסף ({self.idle_threshold_min} דק׳; נותרו כ־{rem} דק׳).",
                )
        return None

    def evaluate_tick(
        self,
        *,
        policy: ManagedNodePolicy | None,
        policy_group: PolicyGroup,
        hardware_class: HardwareClass,
        presence: PresenceSnapshot,
        forecast: ScheduleForecast,
        emergency_stop_active: bool,
        policy_stale: bool,
        now_utc: datetime,
    ) -> ShutdownEvent | None:
        """Advance local shutdown state machine (plan -> countdown warning -> recheck -> act/cancel)."""
        if self.power_state in {"simulated_off", "confirmed_off"}:
            return None

        blocker = self.check_safety_blockers(
            policy=policy,
            policy_group=policy_group,
            hardware_class=hardware_class,
            presence=presence,
            forecast=forecast,
            emergency_stop_active=emergency_stop_active,
            policy_stale=policy_stale,
            now_utc=now_utc,
        )

        if blocker is not None:
            code, he = blocker
            if self.pending_deadline_utc is not None or self.power_state == "shutdown_pending":
                return self.cancel_pending(reason_code=code, reason_he=he, now=now_utc)
            if code in {
                "UNSAVED_WORK_RISK",
                "OS_UPDATE_IN_PROGRESS",
                "BACKUP_IN_PROGRESS",
                "PROTECTED_PROCESS_ACTIVE",
                "OS_INHIBITOR_ACTIVE",
                "REMOTE_SESSION_DISCONNECTED",
                "STALE_OR_MISSING_POLICY",
            }:
                return self._record(
                    ShutdownEvent(
                        outcome="deferred",
                        reason_code=code,
                        reason_he=he,
                        simulated=self.power_provider.is_simulated,
                        timestamp_utc=now_utc,
                    )
                )
            return None

        # All safety checks passed! Start countdown warning (or logged-off grace) if not yet planned
        if self.pending_deadline_utc is None:
            grace = self.logged_off_grace_sec if presence.presence_state == "logged_off" else self.countdown_sec
            self.pending_deadline_utc = now_utc + timedelta(seconds=grace)
            self.power_state = "shutdown_pending"
            self.warning_message_he = (
                f"העמדה תכובה לצורך חיסכון בחשמל בעוד {grace} שניות. ניתן לבטל או לדחות (Snooze) בכל רגע."
            )
            return self._record(
                ShutdownEvent(
                    outcome="planned",
                    reason_code="SHUTDOWN_COUNTDOWN_STARTED",
                    reason_he=self.warning_message_he,
                    simulated=self.power_provider.is_simulated,
                    countdown_sec=grace,
                    timestamp_utc=now_utc,
                )
            )

        # Still counting down
        if now_utc < self.pending_deadline_utc:
            return None

        # Final recheck immediately before acting (already confirmed blocker is None above)
        self.pending_deadline_utc = None
        self.warning_message_he = None
        ev = self.power_provider.execute_graceful_shutdown(reason_he="כל תנאי הבטיחות אומתו מחדש לפני הכיבוי.")
        if ev.outcome == "confirmed" and ev.simulated:
            self.power_state = "simulated_off"
        elif ev.outcome == "attempted":
            self.power_state = "unknown"
        else:
            self.power_state = "on"
        return self._record(ev)
