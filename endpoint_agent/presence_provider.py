"""Coarse OS session & presence providers for Windows, Ubuntu/systemd-logind, and deterministic Docker labs.

Privacy & safety invariants:
- Uses ONLY coarse OS session state (active, idle duration, lock/unlock, logon/logoff, remote session).
- Never records keystrokes, mouse coordinates, screenshots, files, or window/application titles.
- A screen lock, low CPU, or disconnected remote session alone is NEVER sufficient proof of safe end-of-work.
- If a background service cannot observe the interactive session, it reports `unknown` (safe no-action).
"""

from __future__ import annotations

import ctypes
import hashlib
import logging
import os
import platform
import shutil
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from typing import Any

from endpoint_agent.models import PresenceSnapshot, PresenceState, SessionInfo

logger = logging.getLogger("computegrid.presence")


def pseudonymize_user(raw_user: str, salt: str = "computegrid-local-salt") -> str:
    digest = hashlib.sha256(f"{salt}:{raw_user}".encode()).hexdigest()[:12]
    return f"u_{digest}"


class PresenceProvider(ABC):
    @abstractmethod
    def sample(self) -> PresenceSnapshot:
        """Return current coarse presence and OS safety signals."""


class DockerDeterministicPresenceProvider(PresenceProvider):
    """Deterministic presence provider used in Docker containers, native lab simulations, and unit tests."""

    def __init__(
        self,
        *,
        initial_presence: PresenceState = "idle",
        default_org_role: str = "standard",
        is_protected_user: bool = False,
        initial_idle_seconds: float = 900.0,
    ) -> None:
        self._lock = threading.Lock()
        self._presence_state: PresenceState = initial_presence
        self._default_org_role = default_org_role
        self._is_protected_user = is_protected_user
        self._idle_seconds: float = 0.0 if initial_presence in {"active", "remote_active"} else initial_idle_seconds
        self._last_updated_mono: float = time.monotonic()
        self._extra_sessions: list[SessionInfo] = []
        self._unsaved_work_risk: bool = False
        self._update_in_progress: bool = False
        self._backup_in_progress: bool = False
        self._protected_process_running: bool = False
        self._os_inhibitor_active: bool = False
        self._advance_idle_realtime: bool = False

    def set_state(
        self,
        *,
        presence_state: PresenceState | None = None,
        idle_seconds: float | None = None,
        extra_sessions: list[SessionInfo] | None = None,
        unsaved_work_risk: bool | None = None,
        update_in_progress: bool | None = None,
        backup_in_progress: bool | None = None,
        protected_process_running: bool | None = None,
        os_inhibitor_active: bool | None = None,
    ) -> None:
        with self._lock:
            if presence_state is not None:
                self._presence_state = presence_state
                if presence_state in {"active", "remote_active"} and idle_seconds is None:
                    self._idle_seconds = 0.0
            if idle_seconds is not None:
                self._idle_seconds = max(0.0, float(idle_seconds))
            if extra_sessions is not None:
                self._extra_sessions = list(extra_sessions)
            if unsaved_work_risk is not None:
                self._unsaved_work_risk = unsaved_work_risk
            if update_in_progress is not None:
                self._update_in_progress = update_in_progress
            if backup_in_progress is not None:
                self._backup_in_progress = backup_in_progress
            if protected_process_running is not None:
                self._protected_process_running = protected_process_running
            if os_inhibitor_active is not None:
                self._os_inhibitor_active = os_inhibitor_active
            self._last_updated_mono = time.monotonic()

    def advance_idle(self, delta_seconds: float) -> None:
        with self._lock:
            if self._presence_state not in {"active", "remote_active"}:
                self._idle_seconds = max(0.0, self._idle_seconds + delta_seconds)

    def sample(self) -> PresenceSnapshot:
        with self._lock:
            idle_sec = self._idle_seconds
            if self._advance_idle_realtime and self._presence_state in {"idle", "locked", "logged_off"}:
                idle_sec += max(0.0, time.monotonic() - self._last_updated_mono)

            sessions: list[SessionInfo] = []
            if self._presence_state != "logged_off":
                sessions.append(
                    SessionInfo(
                        session_id="local-1",
                        user_pseudonym=pseudonymize_user(f"lab-{self._default_org_role}"),
                        org_role=self._default_org_role,
                        is_protected_user=self._is_protected_user,
                        is_remote=self._presence_state in {"remote_active", "remote_disconnected"},
                        is_active=self._presence_state in {"active", "remote_active"},
                        is_locked=self._presence_state == "locked",
                        is_disconnected=self._presence_state == "remote_disconnected",
                        idle_seconds=idle_sec,
                    )
                )
            sessions.extend(self._extra_sessions)

            # Effective presence reflects strictest active/uncertain state across all sessions
            eff_state: PresenceState = self._presence_state
            for sess in self._extra_sessions:
                if sess.is_active:
                    eff_state = "remote_active" if sess.is_remote else "active"
                    idle_sec = 0.0
                    break
                if sess.is_disconnected and eff_state in {"idle", "logged_off"}:
                    eff_state = "remote_disconnected"

            reason_map = {
                "active": ("USER_ACTIVE", "המשתמש פעיל כעת בעמדה."),
                "remote_active": ("REMOTE_SESSION_ACTIVE", "סשן מרוחק פעיל בעמדה."),
                "remote_disconnected": ("REMOTE_SESSION_DISCONNECTED", "סשן מרוחק מנותק — לא מספיק לכיבוי ללא אימות."),
                "locked": ("SESSION_LOCKED", "העמדה נעולה — נעילה לבדה אינה מספיקה ללא משך חוסר פעילות מאומת."),
                "idle": ("USER_IDLE", f"חוסר פעילות מאומת במשך {int(idle_sec // 60)} דקות."),
                "logged_off": ("USER_LOGGED_OFF", "אין משתמש מחובר בעמדה."),
                "unknown": ("PRESENCE_UNKNOWN", "לא ניתן לאמת את מצב הסשן האינטראקטיבי — מצב בטוח ללא פעולה."),
            }
            code, he = reason_map.get(eff_state, ("PRESENCE_UNKNOWN", "מצב נוכחות לא ידוע."))

            return PresenceSnapshot(
                presence_state=eff_state,
                sessions=sessions,
                idle_seconds=round(idle_sec, 1),
                unsaved_work_risk=self._unsaved_work_risk,
                update_in_progress=self._update_in_progress,
                backup_in_progress=self._backup_in_progress,
                protected_process_running=self._protected_process_running,
                os_inhibitor_active=self._os_inhibitor_active,
                source="deterministic_lab",
                reason_code=code,
                reason_he=he,
            )


class WindowsPresenceProvider(PresenceProvider):
    """Windows interactive session presence adapter using Win32 GetLastInputInfo.

    Degrades explicitly to `unknown` when running inside non-interactive Session 0 without a user helper.
    """

    def __init__(self, *, default_org_role: str = "standard", is_protected_user: bool = False) -> None:
        self._default_org_role = default_org_role
        self._is_protected_user = is_protected_user

    def sample(self) -> PresenceSnapshot:
        if platform.system().lower() != "windows":
            return PresenceSnapshot(
                presence_state="unknown",
                sessions=[],
                idle_seconds=0.0,
                source="windows_adapter",
                reason_code="UNSUPPORTED_OS",
                reason_he="מתאם Windows אינו נתמך במערכת הפעלה זו.",
            )
        try:

            class LASTINPUTINFO(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

            lii = LASTINPUTINFO()
            lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            if not user32.GetLastInputInfo(ctypes.byref(lii)):
                raise OSError("GetLastInputInfo returned 0 (non-interactive session)")
            tick = kernel32.GetTickCount()
            idle_ms = (tick - lii.dwTime) & 0xFFFFFFFF
            idle_sec = idle_ms / 1000.0
            user = os.getenv("USERNAME", "local_user")
            is_remote = bool(os.getenv("SESSIONNAME", "").upper().startswith("RDP"))
            state: PresenceState
            if idle_sec < 60.0:
                state = "remote_active" if is_remote else "active"
            else:
                state = "idle"
            return PresenceSnapshot(
                presence_state=state,
                sessions=[
                    SessionInfo(
                        session_id=os.getenv("SESSIONNAME", "Console"),
                        user_pseudonym=pseudonymize_user(user),
                        org_role=self._default_org_role,
                        is_protected_user=self._is_protected_user,
                        is_remote=is_remote,
                        is_active=idle_sec < 60.0,
                        idle_seconds=idle_sec,
                    )
                ],
                idle_seconds=round(idle_sec, 1),
                source="windows_win32",
                reason_code="USER_ACTIVE" if idle_sec < 60.0 else "USER_IDLE",
                reason_he="המשתמש פעיל ב-Windows."
                if idle_sec < 60.0
                else f"חוסר פעילות ב-Windows ({int(idle_sec // 60)} דקות).",
            )
        except Exception as exc:
            logger.debug("Windows interactive presence unavailable (likely Session 0): %s", exc)
            return PresenceSnapshot(
                presence_state="unknown",
                sessions=[],
                idle_seconds=0.0,
                source="windows_win32",
                reason_code="INTERACTIVE_SESSION_UNOBSERVABLE",
                reason_he="השירות אינו יכול לצפות בסשן האינטראקטיבי — נדרש סייען סשן או שמירה על אי-פעולה.",
            )


class UbuntuPresenceProvider(PresenceProvider):
    """Ubuntu / systemd-logind coarse session presence adapter using `loginctl` & `systemd-inhibit`."""

    def __init__(self, *, default_org_role: str = "standard", is_protected_user: bool = False) -> None:
        self._default_org_role = default_org_role
        self._is_protected_user = is_protected_user

    def sample(self) -> PresenceSnapshot:
        loginctl = shutil.which("loginctl")
        if not loginctl:
            return PresenceSnapshot(
                presence_state="unknown",
                sessions=[],
                idle_seconds=0.0,
                source="ubuntu_logind",
                reason_code="LOGINCTL_UNAVAILABLE",
                reason_he="כלי loginctl אינו זמין בסביבה זו — מצב נוכחות לא ידוע.",
            )
        try:
            res = subprocess.run(  # noqa: S603
                [loginctl, "list-sessions", "--no-legend"],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            if res.returncode != 0:
                raise RuntimeError(res.stderr.strip() or "loginctl failed")

            lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
            if not lines:
                return PresenceSnapshot(
                    presence_state="logged_off",
                    sessions=[],
                    idle_seconds=3600.0,
                    os_inhibitor_active=self._has_os_inhibitor(),
                    source="ubuntu_logind",
                    reason_code="USER_LOGGED_OFF",
                    reason_he="אין סשנים פעילים ב-logind.",
                )

            sessions: list[SessionInfo] = []
            any_active = False
            any_remote_active = False
            any_locked = False
            min_idle = 3600.0

            for ln in lines:
                parts = ln.split()
                sid = parts[0]
                user = parts[2] if len(parts) >= 3 else "unknown"
                props = self._inspect_session(loginctl, sid)
                remote = props.get("Remote", "no") == "yes"
                locked = props.get("LockedHint", "no") == "yes"
                idle_hint = props.get("IdleHint", "no") == "yes"
                st = props.get("State", "active")
                active = st == "active" and not idle_hint and not locked
                if active:
                    any_active = True
                    if remote:
                        any_remote_active = True
                    min_idle = 0.0
                if locked:
                    any_locked = True
                sessions.append(
                    SessionInfo(
                        session_id=sid,
                        user_pseudonym=pseudonymize_user(user),
                        org_role=self._default_org_role,
                        is_protected_user=self._is_protected_user,
                        is_remote=remote,
                        is_active=active,
                        is_locked=locked,
                        is_disconnected=(st == "closing" or (remote and not active)),
                        idle_seconds=0.0 if active else 600.0,
                    )
                )

            if any_remote_active:
                pstate: PresenceState = "remote_active"
            elif any_active:
                pstate = "active"
            elif any_locked:
                pstate = "locked"
            else:
                pstate = "idle"

            return PresenceSnapshot(
                presence_state=pstate,
                sessions=sessions,
                idle_seconds=min_idle,
                os_inhibitor_active=self._has_os_inhibitor(),
                source="ubuntu_logind",
                reason_code="LOGIND_OBSERVED",
                reason_he=f"מצב logind: {pstate}.",
            )
        except Exception as exc:
            logger.debug("Ubuntu loginctl presence check failed: %s", exc)
            return PresenceSnapshot(
                presence_state="unknown",
                sessions=[],
                idle_seconds=0.0,
                source="ubuntu_logind",
                reason_code="LOGIND_QUERY_FAILED",
                reason_he="קריאת סשנים מ-logind נכשלה — שמירה על אי-פעולה.",
            )

    @staticmethod
    def _inspect_session(loginctl: str, sid: str) -> dict[str, str]:
        res = subprocess.run(  # noqa: S603
            [
                loginctl,
                "show-session",
                sid,
                "-p",
                "Remote",
                "-p",
                "LockedHint",
                "-p",
                "IdleHint",
                "-p",
                "State",
            ],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        props: dict[str, str] = {}
        for line in res.stdout.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                props[k.strip()] = v.strip()
        return props

    @staticmethod
    def _has_os_inhibitor() -> bool:
        inhibit = shutil.which("systemd-inhibit")
        if not inhibit:
            return False
        try:
            res = subprocess.run(  # noqa: S603
                [inhibit, "--list", "--no-legend"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
            return any("shutdown" in ln or "sleep" in ln for ln in res.stdout.splitlines())
        except Exception:
            return False


def create_presence_provider(
    *,
    mode: str,
    profile: dict[str, Any],
    is_protected: bool = False,
) -> PresenceProvider:
    """Create the appropriate OS or deterministic presence provider."""
    org_role = str(profile.get("org_role", "standard"))
    if mode == "native_os":
        sys_name = platform.system().lower()
        if sys_name == "windows":
            return WindowsPresenceProvider(default_org_role=org_role, is_protected_user=is_protected)
        if sys_name == "linux":
            return UbuntuPresenceProvider(default_org_role=org_role, is_protected_user=is_protected)
    raw_init = str(profile.get("initial_presence", "idle"))
    init_p: PresenceState = (
        raw_init  # type: ignore[assignment]
        if raw_init in {"active", "idle", "locked", "logged_off", "remote_active", "remote_disconnected", "unknown"}
        else ("active" if profile.get("initial_state") == "user_active" else "idle")
    )
    return DockerDeterministicPresenceProvider(
        initial_presence=init_p,
        default_org_role=org_role,
        is_protected_user=is_protected,
        initial_idle_seconds=0.0 if init_p in {"active", "remote_active"} else 2400.0,
    )
