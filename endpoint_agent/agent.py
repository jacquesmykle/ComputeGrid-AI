"""ComputeGrid AI Endpoint Agent — endpoint-owned policy, presence, schedule, reclaim, shutdown & ONNX execution.

Runs identically in:
1. Two-site gateway topology (`esxi_two_site` / `two_site_demo`) — connects strictly to local Site Gateway;
2. Local Windows native lab (`scripts/start_native_lab.ps1`);
3. Single-host Docker (`docker-compose.yml` / `docker-compose.prod.yml`) or standalone VM (`install_endpoint_vm.sh`).

CLI invocation remains stable: `python -m endpoint_agent.agent`
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import psutil
import websockets

from endpoint_agent.hardware_provider import HardwareInventoryProvider
from endpoint_agent.models import (
    PROTOCOL_VERSION,
    ConnectionState,
    ExecutionState,
    HardwareSnapshot,
    LocalDecision,
    ManagedNodePolicy,
    PolicyGroup,
    PresenceSnapshot,
    ScheduleForecast,
    build_envelope,
    derive_legacy_status,
    utcnow,
)
from endpoint_agent.policy_provider import (
    LocalInventoryPolicyProvider,
    TrustedPolicyProvider,
    evaluate_static_authorization,
)
from endpoint_agent.power_provider import LocalShutdownCoordinator, PowerProvider, create_power_provider
from endpoint_agent.presence_provider import (
    DockerDeterministicPresenceProvider,
    PresenceProvider,
    create_presence_provider,
)
from endpoint_agent.schedule_learner import LocalScheduleLearner, SimulatedClock
from endpoint_agent.transport import build_auth_headers, build_ssl_context, create_http_client, to_ws_url
from endpoint_agent.user_control import LocalUserControlIPC, LocalUserControlStore
from endpoint_agent.worker import LocalEmbeddingWorker

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("computegrid.agent")

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def load_node_profile(node_id: str, config_path: Path) -> dict[str, Any]:
    """Load profile dictionary from either two_site_inventory.json or legacy lab_nodes.json."""
    if config_path.exists():
        raw = json.loads(config_path.read_text(encoding="utf-8"))
        entries = raw.get("nodes", []) if isinstance(raw, dict) else raw
        for prof in entries:
            if prof.get("node_id") == node_id:
                return dict(prof)
    return {
        "node_id": node_id,
        "site_id": os.getenv("SITE_ID", "SITE-A"),
        "display_name_he": f"עמדת קצה {node_id}",
        "policy_group": "unclassified",
        "org_role": "unknown",
        "initial_state": "user_active",
        "initial_presence": "unknown",
        "cpu_cores": psutil.cpu_count(logical=False) or 4,
        "ram_gb": max(4, round(psutil.virtual_memory().total / (1024**3))),
        "gpu_profile": None,
        "idle_watts": 35.0,
        "load_watts": 95.0,
        "sleep_watts": 4.0,
        "off_watts": 2.0,
        "efficiency_tier": "Unclassified",
        "is_critical": False,
        "onnx_threads": int(os.getenv("ONNX_INTRA_OP_THREADS", "2")),
        "pacing_delay_ms": 0,
    }


class EndpointAgent:
    """Modular, endpoint-authoritative workstation agent."""

    def __init__(
        self,
        *,
        node_id: str,
        controller_url: str | None = None,
        gateway_url: str | None = None,
        site_id: str | None = None,
        profile: dict[str, Any],
        model_cache_dir: Path,
        policy_provider: TrustedPolicyProvider | None = None,
        presence_provider: PresenceProvider | None = None,
        hardware_provider: HardwareInventoryProvider | None = None,
        schedule_learner: LocalScheduleLearner | None = None,
        power_provider: PowerProvider | None = None,
        user_controls: LocalUserControlStore | None = None,
        clock: SimulatedClock | None = None,
        heartbeat_interval: float = 2.0,
        offer_ttl_sec: float = 12.0,
        allow_real_os_sleep: bool = False,
        allow_real_os_shutdown: bool = False,
        preload_model: bool = False,
        offline_strict: bool = False,
        fixture_pacing_enabled: bool = False,
        endpoint_token: str | None = None,
        control_dir: Path | None = None,
        enable_local_ipc: bool = False,
    ) -> None:
        self.node_id = node_id
        self.gateway_url = gateway_url.rstrip("/") if gateway_url else None
        self.controller_url = (controller_url or "http://127.0.0.1:8000").rstrip("/")
        self.gateway_mode = self.gateway_url is not None
        self.target_base_url = self.gateway_url if self.gateway_mode else self.controller_url
        if self.target_base_url is None:
            raise ValueError("Either gateway_url or controller_url must be configured")

        self.profile = dict(profile)
        self.site_id = site_id or str(profile.get("site_id", os.getenv("SITE_ID", "SITE-A")))
        self.boot_session_id = f"BOOT-{uuid.uuid4().hex[:10].upper()}"
        self.heartbeat_interval = max(0.2, heartbeat_interval)
        self.offer_ttl_sec = max(4.0, offer_ttl_sec)
        self.allow_real_os_sleep = allow_real_os_sleep
        self.allow_real_os_shutdown = allow_real_os_shutdown
        self.endpoint_token = endpoint_token or os.getenv("ENDPOINT_TOKEN")
        self.clock = clock or SimulatedClock()

        # Resolve trusted policy provider first
        if policy_provider is not None:
            self.policy_provider: TrustedPolicyProvider = policy_provider
        else:
            default_inv = Path(os.getenv("LAB_NODES_PATH", str(PROJECT_ROOT / "config" / "two_site_inventory.json")))
            self.policy_provider = LocalInventoryPolicyProvider(default_inv)

        self.managed_policy: ManagedNodePolicy | None = self.policy_provider.get_node_policy(node_id, self.site_id)
        is_protected_init = bool(
            (
                self.managed_policy
                and (self.managed_policy.policy_group == "protected" or self.managed_policy.is_critical)
            )
            or profile.get("is_critical", False)
            or profile.get("policy_group") == "protected"
        )

        # Separated providers
        self.hardware_provider = hardware_provider or HardwareInventoryProvider(
            profile=self.profile,
            thresholds=self.policy_provider.get_thresholds(),
            demo_fixture_classification=os.getenv("DEMO_FIXTURE_CLASSIFICATION", "true").lower() == "true",
            allow_gpu_policy=bool(self.managed_policy.allow_gpu_compute) if self.managed_policy else False,
        )
        self.presence_provider = presence_provider or create_presence_provider(
            mode=os.getenv("PRESENCE_MODE", "deterministic_lab"),
            profile=self.profile,
            is_protected=is_protected_init,
        )
        self.user_controls = user_controls or LocalUserControlStore(
            state_path=(control_dir / f"{node_id}_controls.json") if control_dir else None,
            default_consent=bool(self.profile.get("local_consent", True)),
        )
        self.power_provider = power_provider or create_power_provider(
            allow_real_os_shutdown=allow_real_os_shutdown,
            standalone_enrolled=os.getenv("STANDALONE_ENROLLED", "false").lower() == "true",
        )
        self.shutdown_coordinator = LocalShutdownCoordinator(
            power_provider=self.power_provider,
            user_controls=self.user_controls,
            idle_threshold_min=int(os.getenv("SHUTDOWN_IDLE_THRESHOLD_MIN", "30")),
            countdown_sec=int(os.getenv("SHUTDOWN_COUNTDOWN_SEC", "60")),
            logged_off_grace_sec=int(os.getenv("LOGGED_OFF_GRACE_SEC", "30")),
        )
        tz_name = self.managed_policy.timezone if self.managed_policy else "Asia/Jerusalem"
        ev_start = self.managed_policy.evening_window_start if self.managed_policy else "18:00"
        ev_end = self.managed_policy.evening_window_end if self.managed_policy else "06:30"
        self.schedule_learner = schedule_learner or LocalScheduleLearner(
            timezone_name=tz_name,
            evening_window_start=ev_start,
            evening_window_end=ev_end,
            state_path=(control_dir / f"{node_id}_schedule.json") if control_dir else None,
        )
        self._seed_schedule_if_configured()

        # Worker is ONLY initialized/loaded for compute_only endpoints (protected & energy_only NEVER load weights!)
        threads = int(os.getenv("ONNX_INTRA_OP_THREADS", str(profile.get("onnx_threads", 2))))
        pacing_ms = int(profile.get("pacing_delay_ms", 0))
        can_preload = (
            preload_model
            and not is_protected_init
            and (self.managed_policy is not None and self.managed_policy.policy_group == "compute_only")
        )
        self.worker = LocalEmbeddingWorker(
            cache_dir=model_cache_dir,
            threads=threads,
            pacing_delay_ms=pacing_ms,
            fixture_pacing_enabled=fixture_pacing_enabled,
            offline_strict=offline_strict,
            preload=can_preload,
        )

        # Runtime state axes
        self.connection_state: ConnectionState = "disconnected"
        self.execution_state: ExecutionState = "idle"
        self.active_chunk_id: str | None = None
        self.active_job_id: str | None = None
        self.active_attempt_id: str | None = None
        self.active_lease_id: str | None = None
        self.active_lease_expires_mono: float | None = None
        self.active_offer_id: str | None = None
        self.active_offer_expires_utc: datetime | None = None
        self.emergency_stop_active: bool = False
        self.policy_stale: bool = False
        self.last_decision: LocalDecision | None = None
        self.last_hardware: HardwareSnapshot | None = None
        self.last_presence: PresenceSnapshot | None = None
        self.last_forecast: ScheduleForecast | None = None
        self.status: str = str(profile.get("initial_state", "available"))
        self.power_mode_simulated: bool = self.power_provider.is_simulated

        # Concurrency & cancellation primitives
        self._seq: int = 0
        self._cancel_event = threading.Event()
        self._cancel_triggered_at: list[float] = []
        self._cancel_reason_ref: list[str] = []
        self._chunk_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._outbound_ws: Any = None
        self._outbound_queue: asyncio.Queue[tuple[int, dict[str, Any]]] = asyncio.Queue()
        self._crashed: bool = False
        self._last_known_epoch: int = 0
        self._stop_event = asyncio.Event()
        self._reclaim_cooldown_sec = int(os.getenv("RECLAIM_COOLDOWN_SEC", "120"))
        self._compute_idle_threshold_sec = int(os.getenv("COMPUTE_IDLE_THRESHOLD_SEC", "600"))
        self._enable_local_ipc = enable_local_ipc
        self._control_dir = control_dir or (PROJECT_ROOT / ".cg_local_ipc")
        self._ipc: LocalUserControlIPC | None = None

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _seed_schedule_if_configured(self) -> None:
        seeded = self.profile.get("seeded_schedule")
        if not seeded or not self.managed_policy:
            return
        if self.managed_policy.policy_group == "protected":
            return
        user_key = f"seeded-{self.node_id}"
        self.schedule_learner.seed_synthetic_history(
            policy_group=self.managed_policy.policy_group,
            user_key=user_key,
            workdays=list(seeded.get("workdays", [6, 0, 1, 2, 3])),
            start_hour=float(seeded.get("start_hour", 8.5)),
            end_hour=float(seeded.get("end_hour", 17.5)),
            reference_utc=self.clock.now_utc(),
        )

    def _effective_user_key(self, presence: PresenceSnapshot) -> str:
        if self.profile.get("seeded_schedule"):
            return f"seeded-{self.node_id}"
        if presence.sessions:
            return presence.sessions[0].user_pseudonym
        return f"anon-{self.node_id}"

    def evaluate_local_cycle(self) -> LocalDecision:
        """Execute one deterministic local policy/presence/hardware/schedule evaluation cycle.

        Runs identically whether online or offline (cached policy within validity limits).
        """
        now_utc = self.clock.now_utc()
        self.managed_policy = self.policy_provider.get_node_policy(self.node_id, self.site_id)

        presence = self.presence_provider.sample()
        self.last_presence = presence

        is_off = self.shutdown_coordinator.power_state in {"simulated_off", "confirmed_off"}
        is_prot_hint = bool(self.managed_policy and self.managed_policy.policy_group == "protected")
        hw = self.hardware_provider.sample(
            is_executing=(self.execution_state == "executing"),
            is_power_off=is_off,
            is_protected=is_prot_hint,
        )
        self.last_hardware = hw

        static_dec = evaluate_static_authorization(
            policy=self.managed_policy,
            sessions=presence.sessions,
            hardware_class=hw.hardware_class,
            now_utc=now_utc,
        )

        # Immediately withdraw offer & cancel active work if endpoint became protected!
        if static_dec.policy_group == "protected":
            if self.active_chunk_id or self.active_offer_id:
                self.trigger_local_stop(reason_code=static_dec.reason_code, reason_he=static_dec.reason_he)
            self.shutdown_coordinator.cancel_pending(
                reason_code=static_dec.reason_code, reason_he=static_dec.reason_he, now=now_utc
            )
            self.last_forecast = self.schedule_learner.forecast(
                policy_group="protected", user_key="none", now_utc=now_utc
            )
            self.last_decision = static_dec
            self._sync_derived_status(static_dec.policy_group, presence)
            return static_dec

        # Simulated off halts offers, inference, and normal activity sampling
        if is_off:
            self.active_offer_id = None
            self.active_offer_expires_utc = None
            dec = LocalDecision(
                action="no_action",
                reason_code="SIMULATED_POWER_OFF",
                reason_he="העמדה במצב כבויה בהדמיה [סימולציה] — ללא הצעות עיבוד או דגימה רגילה.",
                policy_group=static_dec.policy_group,
                hardware_class=hw.hardware_class,
                policy_version=static_dec.policy_version,
                confidence_band="high",
                decided_at_utc=now_utc,
            )
            self.last_decision = dec
            self._sync_derived_status(static_dec.policy_group, presence)
            return dec

        # Schedule learning runs ONLY after non-protected group resolution
        forecast = self.schedule_learner.forecast(
            policy_group=static_dec.policy_group,
            user_key=self._effective_user_key(presence),
            now_utc=now_utc,
            approved_schedule=self.managed_policy.approved_schedule if self.managed_policy else None,
        )
        self.last_forecast = forecast

        # Emergency stop blocks all offers & cancels pending shutdowns
        if self.emergency_stop_active:
            if self.active_chunk_id or self.active_offer_id:
                self.trigger_local_stop(reason_code="EMERGENCY_STOP", reason_he="עצירת חירום פעילה.")
            self.shutdown_coordinator.cancel_pending(
                reason_code="EMERGENCY_STOP", reason_he="עצירת חירום פעילה — הכיבוי בוטל.", now=now_utc
            )
            self.execution_state = "emergency_stopped"
            dec = LocalDecision(
                action="no_action",
                reason_code="EMERGENCY_STOP_ACTIVE",
                reason_he="עצירת חירום פעילה — כל הצעות העיבוד והכיבוי מושעות.",
                policy_group=static_dec.policy_group,
                hardware_class=hw.hardware_class,
                policy_version=static_dec.policy_version,
                confidence_band=forecast.confidence_band,
                forecast_window=forecast.to_summary_dict(),
                decided_at_utc=now_utc,
            )
            self.last_decision = dec
            self._sync_derived_status(static_dec.policy_group, presence)
            return dec

        # Static denial (expired, unenrolled, hardware/policy mismatch, conflict)
        if static_dec.action == "no_action":
            self.active_offer_id = None
            self.active_offer_expires_utc = None
            self.last_decision = static_dec
            self._sync_derived_status(static_dec.policy_group, presence)
            return static_dec

        # Branch A: energy_only (weak office/HR/logistics PC) -> evaluate local shutdown ONLY
        if static_dec.action == "local_shutdown":
            self.active_offer_id = None
            self.active_offer_expires_utc = None
            ev = self.shutdown_coordinator.evaluate_tick(
                policy=self.managed_policy,
                policy_group=static_dec.policy_group,
                hardware_class=hw.hardware_class,
                presence=presence,
                forecast=forecast,
                emergency_stop_active=self.emergency_stop_active,
                policy_stale=self.policy_stale,
                now_utc=now_utc,
            )
            if ev is not None:
                self._enqueue_priority_event("power_event", ev.to_dict(), priority="normal")
            if self.shutdown_coordinator.power_state in {"shutdown_pending", "simulated_off"}:
                dec = LocalDecision(
                    action="local_shutdown",
                    reason_code=ev.reason_code if ev else "LOCAL_SHUTDOWN_ACTIVE",
                    reason_he=ev.reason_he if ev else "הליך כיבוי מקומי פעיל.",
                    policy_group="energy_only",
                    hardware_class=hw.hardware_class,
                    policy_version=static_dec.policy_version,
                    confidence_band=forecast.confidence_band,
                    forecast_window=forecast.to_summary_dict(),
                    decided_at_utc=now_utc,
                )
            else:
                blocker = self.shutdown_coordinator.check_safety_blockers(
                    policy=self.managed_policy,
                    policy_group="energy_only",
                    hardware_class=hw.hardware_class,
                    presence=presence,
                    forecast=forecast,
                    emergency_stop_active=self.emergency_stop_active,
                    policy_stale=self.policy_stale,
                    now_utc=now_utc,
                )
                code, he = (
                    blocker if blocker else ("ENERGY_ONLY_OBSERVING", "מעקב שעות עבודה — ממתין לתנאי כיבוי בטוחים.")
                )
                dec = LocalDecision(
                    action="no_action",
                    reason_code=code,
                    reason_he=he,
                    policy_group="energy_only",
                    hardware_class=hw.hardware_class,
                    policy_version=static_dec.policy_version,
                    confidence_band=forecast.confidence_band,
                    forecast_window=forecast.to_summary_dict(),
                    decided_at_utc=now_utc,
                )
            self.last_decision = dec
            self._sync_derived_status("energy_only", presence)
            return dec

        # Branch B: compute_only (capable enrolled PC) -> evaluate compute offer ONLY (NEVER auto-shutdown)
        blocked, blk_code, blk_he = self.user_controls.is_compute_blocked(now_utc)
        if blocked:
            if self.active_chunk_id or self.active_offer_id:
                self.trigger_local_stop(reason_code=blk_code or "LOCAL_VETO", reason_he=blk_he)
            self.execution_state = "cooldown" if blk_code == "POST_RETURN_COOLDOWN" else "stopped_by_user"
            dec = LocalDecision(
                action="no_action",
                reason_code=blk_code or "LOCAL_VETO",
                reason_he=blk_he,
                policy_group="compute_only",
                hardware_class=hw.hardware_class,
                policy_version=static_dec.policy_version,
                confidence_band=forecast.confidence_band,
                forecast_window=forecast.to_summary_dict(),
                decided_at_utc=now_utc,
            )
            self.last_decision = dec
            self._sync_derived_status("compute_only", presence)
            return dec

        # Presence verification: active, remote_active, remote_disconnected, or unknown blocks compute;
        # locked requires sustained idle duration as well.
        absence_confirmed = presence.presence_state == "logged_off" or (
            presence.presence_state in {"idle", "locked"} and presence.idle_seconds >= self._compute_idle_threshold_sec
        )
        if not absence_confirmed:
            if self.active_chunk_id or self.active_offer_id:
                self.trigger_local_stop(reason_code=presence.reason_code, reason_he=presence.reason_he)
            self.execution_state = "idle"
            dec = LocalDecision(
                action="no_action",
                reason_code=presence.reason_code,
                reason_he=presence.reason_he,
                policy_group="compute_only",
                hardware_class=hw.hardware_class,
                policy_version=static_dec.policy_version,
                confidence_band=forecast.confidence_band,
                forecast_window=forecast.to_summary_dict(),
                decided_at_utc=now_utc,
            )
            self.last_decision = dec
            self._sync_derived_status("compute_only", presence)
            return dec

        if hw.veto_reasons or hw.offered_cpu_cores <= 0 or hw.offered_ram_gb <= 0:
            if self.active_chunk_id or self.active_offer_id:
                self.trigger_local_stop(
                    reason_code=hw.veto_reasons[0] if hw.veto_reasons else "NO_HEADROOM",
                    reason_he="תנאי חומרה/תרמיות/סוללה אינם מאפשרים תרומת עיבוד כעת.",
                )
            self.execution_state = "idle"
            dec = LocalDecision(
                action="no_action",
                reason_code=hw.veto_reasons[0] if hw.veto_reasons else "INSUFFICIENT_HEADROOM",
                reason_he=f"הצעת העיבוד הושהתה עקב אילוץ חומרה מקומי ({', '.join(hw.veto_reasons) or 'headroom'}).",
                policy_group="compute_only",
                hardware_class=hw.hardware_class,
                policy_version=static_dec.policy_version,
                confidence_band=forecast.confidence_band,
                forecast_window=forecast.to_summary_dict(),
                decided_at_utc=now_utc,
            )
            self.last_decision = dec
            self._sync_derived_status("compute_only", presence)
            return dec

        # Eligible to offer compute!
        if self.active_offer_id is None:
            self.active_offer_id = f"OFR-{self.node_id}-{uuid.uuid4().hex[:8].upper()}"
        self.active_offer_expires_utc = utcnow() + timedelta(seconds=self.offer_ttl_sec)
        if self.execution_state not in {"executing", "stopping"}:
            self.execution_state = "offering"

        dec = LocalDecision(
            action="offer_compute",
            reason_code="COMPUTE_OFFER_ACTIVE",
            reason_he=(
                f"היעדרות משתמש מאומתת ({int(presence.idle_seconds // 60)} דק׳) — "
                f"מוצעות {hw.offered_cpu_cores} ליבות ו־{hw.offered_ram_gb:.1f} GiB RAM."
            ),
            policy_group="compute_only",
            hardware_class=hw.hardware_class,
            policy_version=static_dec.policy_version,
            confidence_band=forecast.confidence_band,
            forecast_window=forecast.to_summary_dict(),
            decided_at_utc=now_utc,
        )
        self.last_decision = dec
        self._sync_derived_status("compute_only", presence)
        return dec

    def _sync_derived_status(self, group: PolicyGroup, presence: PresenceSnapshot) -> None:
        self.status = derive_legacy_status(
            policy_group=group,
            presence_state=presence.presence_state,
            connection_state="offline" if self._crashed else self.connection_state,
            power_state=self.shutdown_coordinator.power_state,
            execution_state=self.execution_state,
        )

    def trigger_local_stop(self, *, reason_code: str, reason_he: str, apply_cooldown: bool = False) -> dict[str, Any]:
        """Immediate local stop path (<1s target) — NEVER waits for network, gateway, Master, or LLM.

        Order:
        1. Revoke offer and drain queued assignments.
        2. Signal running worker cancel_event immediately with monotonic timestamp.
        3. Apply cooldown if triggered by local user return/reclaim.
        4. Enqueue async withdrawal notification upstream.
        """
        t0 = time.monotonic()
        revoked_offer_id = self.active_offer_id
        self.active_offer_id = None
        self.active_offer_expires_utc = None
        self._drain_chunk_queue()

        had_running = self.active_chunk_id is not None
        if had_running:
            self.execution_state = "stopping"
            self._cancel_triggered_at.append(t0)
            self._cancel_reason_ref.clear()
            self._cancel_reason_ref.append(reason_code)
            self._cancel_event.set()
        elif not self.emergency_stop_active:
            self.execution_state = "cooldown" if apply_cooldown else "stopped_by_user"

        if apply_cooldown:
            self.user_controls.apply_reclaim(cooldown_sec=self._reclaim_cooldown_sec, now=self.clock.now_utc())
            if isinstance(self.presence_provider, DockerDeterministicPresenceProvider):
                self.presence_provider.set_state(presence_state="active", idle_seconds=0.0)

        if revoked_offer_id:
            self._enqueue_priority_event(
                "offer_withdraw",
                {
                    "offer_id": revoked_offer_id,
                    "reason_code": reason_code,
                    "reason_he": reason_he,
                },
                priority="high",
            )

        local_signal_ms = round((time.monotonic() - t0) * 1000.0, 2)
        return {
            "ok": True,
            "node_id": self.node_id,
            "had_running_chunk": had_running,
            "revoked_offer_id": revoked_offer_id,
            "reason_code": reason_code,
            "reason_he": reason_he,
            "local_signal_ms": local_signal_ms,
        }

    async def handle_local_user_ipc(self, action: str, args: dict[str, Any]) -> dict[str, Any]:
        """Handle local OS-user IPC actions (“אני חוזר לעבוד”, pause, cancel/snooze shutdown)."""
        now_utc = self.clock.now_utc()
        if action == "reclaim":
            res = self.trigger_local_stop(
                reason_code="LOCAL_USER_RECLAIM",
                reason_he="המשתמש הפעיל 'אני חוזר לעבוד' מקומית — העיבוד מופסק מיד.",
                apply_cooldown=True,
            )
            self.evaluate_local_cycle()
            return res
        if action == "pause":
            mins = int(args.get("minutes", 60))
            self.user_controls.apply_pause(minutes=mins, now=now_utc)
            res = self.trigger_local_stop(
                reason_code="LOCAL_USER_PAUSED",
                reason_he=f"המשתמש השהה תרומת עיבוד ל־{mins} דקות.",
            )
            self.evaluate_local_cycle()
            return res
        if action == "cancel_shutdown":
            self.user_controls.apply_cancel_shutdown(now=now_utc)
            ev = self.shutdown_coordinator.cancel_pending(
                reason_code="SHUTDOWN_CANCELLED_BY_USER",
                reason_he="המשתמש ביטל את אזהרת הכיבוי המקומית.",
                now=now_utc,
            )
            self.evaluate_local_cycle()
            return {"ok": True, "event": ev.to_dict() if ev else None}
        if action == "snooze_shutdown":
            mins = int(args.get("minutes", 60))
            self.user_controls.apply_snooze_shutdown(minutes=mins, now=now_utc)
            ev = self.shutdown_coordinator.cancel_pending(
                reason_code="SHUTDOWN_SNOOZED_BY_USER",
                reason_he=f"המשתמש דחה את הכיבוי ב־{mins} דקות.",
                now=now_utc,
            )
            self.evaluate_local_cycle()
            return {"ok": True, "snooze_minutes": mins, "event": ev.to_dict() if ev else None}
        return self.build_status_payload()

    def _enqueue_priority_event(self, msg_type: str, payload: dict[str, Any], *, priority: str = "normal") -> None:
        policy_ver = self.managed_policy.policy_version if self.managed_policy else "none"
        env = build_envelope(
            msg_type=msg_type,
            site_id=self.site_id,
            node_id=self.node_id,
            boot_session_id=self.boot_session_id,
            seq=self._next_seq(),
            policy_version=policy_ver,
            payload=payload,
            priority="high" if priority == "high" else "normal",
        )
        prio_num = 0 if priority == "high" else 1
        try:
            self._outbound_queue.put_nowait((prio_num, env))
        except asyncio.QueueFull:
            pass

    def build_status_payload(self) -> dict[str, Any]:
        """Build minimal privacy-safe telemetry & state payload (protected nodes emit minimal inventory only)."""
        dec = self.last_decision or self.evaluate_local_cycle()
        hw = self.last_hardware or self.hardware_provider.sample()
        pres = self.last_presence or self.presence_provider.sample()
        pol = self.managed_policy

        if dec.policy_group == "protected":
            # Protected endpoints send ONLY minimal managed inventory + protection reason (no detailed telemetry)
            return {
                "node_id": self.node_id,
                "site_id": self.site_id,
                "boot_session_id": self.boot_session_id,
                "seq": self._seq,
                "policy_version": dec.policy_version,
                "policy_group": "protected",
                "protection_reason": dec.protection_reason,
                "hardware_class": hw.hardware_class,
                "presence_state": "active",
                "connection_state": "offline" if self._crashed else self.connection_state,
                "power_state": "on",
                "execution_state": "idle",
                "status": "user_active",
                "is_critical": bool(pol.is_critical) if pol else bool(self.profile.get("is_critical", False)),
                "cpu_percent": 0.0,
                "ram_percent": 0.0,
                "temperature_c": 35.0,
                "enforceable_cpu_cores": hw.enforceable_cpu_cores,
                "enforceable_ram_gb": hw.enforceable_ram_gb,
                "verified_gpu_count": 0,
                "telemetry_source": "protected_minimal",
                "active_chunk_id": None,
                "offer": None,
                "local_decision": dec.to_dict(),
                "power_mode_simulated": True,
                "local_override_state": None,
            }

        offer_dict: dict[str, Any] | None = None
        if self.active_offer_id and self.active_offer_expires_utc and dec.action == "offer_compute":
            offer_dict = {
                "offer_id": self.active_offer_id,
                "site_id": self.site_id,
                "node_id": self.node_id,
                "policy_version": dec.policy_version,
                "cpu_cores": hw.offered_cpu_cores,
                "ram_gb": hw.offered_ram_gb,
                "verified_gpu_count": hw.verified_gpu_count,
                "expires_at_utc": self.active_offer_expires_utc.isoformat(),
            }

        return {
            "node_id": self.node_id,
            "site_id": self.site_id,
            "boot_session_id": self.boot_session_id,
            "seq": self._seq,
            "policy_version": dec.policy_version,
            "policy_group": dec.policy_group,
            "protection_reason": dec.protection_reason,
            "hardware_class": hw.hardware_class,
            "presence_state": pres.presence_state,
            "connection_state": "offline" if self._crashed else self.connection_state,
            "power_state": self.shutdown_coordinator.power_state,
            "execution_state": self.execution_state,
            "status": self.status,
            "is_critical": bool(pol.is_critical) if pol else False,
            "cpu_percent": hw.cpu_percent,
            "ram_percent": hw.ram_percent,
            "temperature_c": hw.temperature_c
            if hw.temperature_c is not None
            else round(33.0 + hw.cpu_percent * 0.35, 1),
            "enforceable_cpu_cores": hw.enforceable_cpu_cores,
            "enforceable_ram_gb": hw.enforceable_ram_gb,
            "verified_gpu_count": hw.verified_gpu_count,
            "modeled_gpu_label": hw.modeled_gpu_label,
            "telemetry_source": hw.telemetry_source,
            "active_chunk_id": self.active_chunk_id,
            "offer": offer_dict,
            "local_decision": dec.to_dict(),
            "schedule_confidence_band": dec.confidence_band,
            "forecast_window": dec.forecast_window,
            "shutdown_warning_he": self.shutdown_coordinator.warning_message_he,
            "power_mode_simulated": self.power_provider.is_simulated,
            "local_override_state": self.user_controls.state.last_user_action,
            "emergency_stop_active": self.emergency_stop_active,
        }

    def _can_accept_assignment(self, cmd: dict[str, Any]) -> tuple[bool, str, str]:
        """Strict endpoint-side eligibility gate checked on receipt AND immediately before execution."""
        dec = self.evaluate_local_cycle()
        if self._crashed:
            return False, "AGENT_OFFLINE", "העמדה מנותקת."
        if self.emergency_stop_active:
            return False, "EMERGENCY_STOP_ACTIVE", "עצירת חירום פעילה — המשימה נדחתה."
        if dec.policy_group == "protected":
            return False, dec.protection_reason or "PROTECTED_WORKSTATION", "עמדה מוגנת — דחיית כל משימת עיבוד."
        if dec.policy_group != "compute_only" or dec.action != "offer_compute":
            return False, dec.reason_code, dec.reason_he
        task_type = str(cmd.get("task_type", "rag_embeddings"))
        if task_type != "rag_embeddings":
            return False, "UNSUPPORTED_TASK_TYPE", f"סוג משימה '{task_type}' אינו מורשה או חסר מנוע ביצוע."
        cmd_site = cmd.get("site_id")
        if cmd_site and cmd_site != self.site_id:
            return False, "SITE_MISMATCH", f"אי-התאמת אתר ({cmd_site} != {self.site_id})."
        if self.active_chunk_id is not None:
            return False, "NODE_BUSY", "העמדה כבר מבצעת מקטע פעיל."
        return True, "ASSIGNMENT_ACCEPTED", "המקטע התקבל לביצוע מקומי."

    def _drain_chunk_queue(self) -> None:
        while not self._chunk_queue.empty():
            try:
                self._chunk_queue.get_nowait()
                self._chunk_queue.task_done()
            except asyncio.QueueEmpty:
                break

    async def run(self) -> None:
        psutil.cpu_percent(interval=None)
        if self._enable_local_ipc:
            self._ipc = LocalUserControlIPC(
                node_id=self.node_id,
                control_dir=self._control_dir,
                handler=self.handle_local_user_ipc,
            )
            await self._ipc.start()

        ssl_ctx = build_ssl_context(
            ca_cert_path=Path(os.getenv("TLS_CA_CERT", "")) if os.getenv("TLS_CA_CERT") else None,
            client_cert_path=Path(os.getenv("TLS_CLIENT_CERT", "")) if os.getenv("TLS_CLIENT_CERT") else None,
            client_key_path=Path(os.getenv("TLS_CLIENT_KEY", "")) if os.getenv("TLS_CLIENT_KEY") else None,
        )

        # Local decision loop MUST start even when registration fails (offline cached-policy evaluation)
        local_loop_task = asyncio.create_task(self._local_decision_loop())
        lease_watch_task = asyncio.create_task(self._lease_watchdog_loop())
        async with create_http_client(
            endpoint_token=self.endpoint_token,
            site_id=self.site_id,
            node_id=self.node_id,
            ssl_context=ssl_ctx,
        ) as client:
            ws_task = asyncio.create_task(self._ws_loop(client, ssl_ctx))
            hb_task = asyncio.create_task(self._heartbeat_loop(client))
            worker_task = asyncio.create_task(self._chunk_consumer_loop(client))
            try:
                await self._stop_event.wait()
            finally:
                for task in (local_loop_task, lease_watch_task, ws_task, hb_task, worker_task):
                    task.cancel()
                await asyncio.gather(
                    local_loop_task, lease_watch_task, ws_task, hb_task, worker_task, return_exceptions=True
                )
                if self._ipc:
                    await self._ipc.stop()

    async def _local_decision_loop(self) -> None:
        """Runs continuously regardless of Master/Gateway reachability."""
        while not self._stop_event.is_set():
            try:
                if not self._crashed:
                    self.evaluate_local_cycle()
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.debug("[%s] Local decision tick error: %s", self.node_id, exc)
            await asyncio.sleep(min(1.0, self.heartbeat_interval))

    async def _lease_watchdog_loop(self) -> None:
        """Stop running chunk automatically if its lease expires while disconnected."""
        while not self._stop_event.is_set():
            try:
                if (
                    self.active_chunk_id is not None
                    and self.active_lease_expires_mono is not None
                    and time.monotonic() > self.active_lease_expires_mono
                ):
                    logger.warning(
                        "[%s] Local lease expired for %s — stopping execution", self.node_id, self.active_chunk_id
                    )
                    self.trigger_local_stop(
                        reason_code="LEASE_EXPIRED",
                        reason_he="פג תוקף החכירה המקומית של המקטע בזמן ניתוק — העיבוד הופסק.",
                    )
            except asyncio.CancelledError:
                return
            await asyncio.sleep(0.5)

    async def _register_once(self, client: httpx.AsyncClient) -> bool:
        dec = self.evaluate_local_cycle()
        hw = self.last_hardware or self.hardware_provider.sample()
        pol = self.managed_policy
        payload = {
            "node_id": self.node_id,
            "site_id": self.site_id,
            "boot_session_id": self.boot_session_id,
            "protocol_version": PROTOCOL_VERSION,
            "display_name_he": pol.display_name_he if pol else self.profile.get("display_name_he"),
            "cpu_cores": hw.modeled_cpu_cores,
            "ram_gb": int(hw.modeled_ram_gb),
            "enforceable_cpu_cores": hw.enforceable_cpu_cores,
            "enforceable_ram_gb": hw.enforceable_ram_gb,
            "verified_gpu_count": hw.verified_gpu_count,
            "gpu_profile": None,
            "modeled_gpu_label": hw.modeled_gpu_label,
            "idle_watts": self.profile.get("idle_watts", 35.0),
            "load_watts": self.profile.get("load_watts", 95.0),
            "sleep_watts": self.profile.get("sleep_watts", 4.0),
            "off_watts": self.profile.get("off_watts", 2.0),
            "efficiency_tier": self.profile.get("efficiency_tier", "Standard"),
            "is_critical": bool(pol.is_critical) if pol else bool(self.profile.get("is_critical", False)),
            "policy_group": dec.policy_group,
            "hardware_class": dec.hardware_class,
            "protection_reason": dec.protection_reason,
            "policy_version": dec.policy_version,
            "initial_state": self.status,
            "power_mode_simulated": self.power_provider.is_simulated,
        }
        try:
            url = f"{self.target_base_url}/api/nodes/register"
            resp = await client.post(url, json=payload)
            if resp.status_code < 300:
                data = resp.json()
                self._last_known_epoch = int(data.get("lab_epoch", 0))
                if data.get("kill_switch_active"):
                    self.emergency_stop_active = True
                self.connection_state = "connected"
                logger.info(
                    "[%s@%s] Registered (%s, group=%s, hw=%s, epoch=%d)",
                    self.node_id,
                    self.site_id,
                    "gateway" if self.gateway_mode else "direct",
                    dec.policy_group,
                    dec.hardware_class,
                    self._last_known_epoch,
                )
                return True
        except Exception as exc:
            logger.debug("[%s] Registration failed (will continue local loop offline): %s", self.node_id, exc)
        self.connection_state = "disconnected"
        return False

    async def _ws_loop(self, client: httpx.AsyncClient, ssl_ctx: Any) -> None:
        ws_url = to_ws_url(self.target_base_url, f"/ws/agent/{self.node_id}")
        headers = build_auth_headers(endpoint_token=self.endpoint_token, site_id=self.site_id, node_id=self.node_id)
        backoff = 1.0
        while not self._stop_event.is_set():
            if self._crashed:
                await asyncio.sleep(1.0)
                continue
            try:
                connect_kwargs: dict[str, Any] = {
                    "ping_interval": 20,
                    "ping_timeout": 10,
                    "additional_headers": headers,
                }
                if ssl_ctx is not None and ws_url.startswith("wss://"):
                    connect_kwargs["ssl"] = ssl_ctx
                async with websockets.connect(ws_url, **connect_kwargs) as ws:
                    self._outbound_ws = ws
                    self.connection_state = "connected"
                    backoff = 1.0
                    logger.info("[%s@%s] Outbound WebSocket connected -> %s", self.node_id, self.site_id, ws_url)
                    sender = asyncio.create_task(self._ws_sender_loop(ws))
                    try:
                        async for raw in ws:
                            if self._crashed:
                                break
                            try:
                                frame = json.loads(raw)
                            except Exception as exc:
                                logger.debug("[%s] Ignoring malformed command frame: %s", self.node_id, exc)
                                continue
                            await self._handle_command(client, frame)
                    finally:
                        sender.cancel()
                        self._outbound_ws = None
            except asyncio.CancelledError:
                return
            except Exception as exc:
                self._outbound_ws = None
                self.connection_state = "disconnected"
                if not self._crashed:
                    logger.debug("[%s] WS reconnect in %.1fs (%s)", self.node_id, backoff, exc)
                await asyncio.sleep(backoff)
                backoff = min(5.0, backoff * 1.5)

    async def _ws_sender_loop(self, ws: Any) -> None:
        while not self._stop_event.is_set():
            try:
                _prio, env = await self._outbound_queue.get()
                await ws.send(json.dumps(env, ensure_ascii=False))
                self._outbound_queue.task_done()
            except asyncio.CancelledError:
                return
            except Exception:
                return

    async def _heartbeat_loop(self, client: httpx.AsyncClient) -> None:
        registered = await self._register_once(client)
        while not self._stop_event.is_set():
            try:
                if self._crashed:
                    try:
                        h = await client.get(f"{self.target_base_url}/api/health", timeout=4.0)
                        if h.status_code == 200:
                            epoch = int(h.json().get("lab_epoch", 0))
                            if epoch > self._last_known_epoch:
                                self._last_known_epoch = epoch
                                self._crashed = False
                                self.shutdown_coordinator.reset_lab_power()
                                registered = await self._register_once(client)
                    except Exception as exc:
                        logger.debug("[%s] Health poll during simulated crash failed: %s", self.node_id, exc)
                    await asyncio.sleep(self.heartbeat_interval)
                    continue

                if not registered:
                    registered = await self._register_once(client)
                    if not registered:
                        await asyncio.sleep(self.heartbeat_interval)
                        continue

                self.evaluate_local_cycle()
                payload = self.build_status_payload()
                resp = await client.post(
                    f"{self.target_base_url}/api/nodes/{self.node_id}/heartbeat",
                    json=payload,
                    timeout=8.0,
                )
                if resp.status_code == 200:
                    self.connection_state = "connected"
                    data = resp.json()
                    if "lab_epoch" in data:
                        self._last_known_epoch = max(self._last_known_epoch, int(data["lab_epoch"]))
                    if "kill_switch_active" in data:
                        self._reconcile_emergency_stop(bool(data["kill_switch_active"]))
                    for cmd in data.get("pending_commands", []):
                        await self._handle_command(client, cmd)
                elif resp.status_code == 404:
                    registered = False
            except asyncio.CancelledError:
                return
            except Exception as exc:
                self.connection_state = "disconnected"
                logger.debug("[%s] Heartbeat error: %s", self.node_id, exc)

            await asyncio.sleep(self.heartbeat_interval)

    def _reconcile_emergency_stop(self, active: bool) -> None:
        if active and not self.emergency_stop_active:
            self.emergency_stop_active = True
            self.trigger_local_stop(reason_code="EMERGENCY_STOP", reason_he="עצירת חירום גלובלית הופעלה.")
            self.shutdown_coordinator.cancel_pending(
                reason_code="EMERGENCY_STOP", reason_he="עצירת חירום ביטלה כיבוי ממתין."
            )
            self._enqueue_priority_event(
                "emergency_stop_ack",
                {"node_id": self.node_id, "site_id": self.site_id, "stopped": True},
                priority="high",
            )
        elif not active and self.emergency_stop_active:
            self.emergency_stop_active = False
            if self.execution_state == "emergency_stopped":
                self.execution_state = "idle"

    async def _chunk_consumer_loop(self, client: httpx.AsyncClient) -> None:
        while not self._stop_event.is_set():
            try:
                cmd = await self._chunk_queue.get()
            except asyncio.CancelledError:
                return
            try:
                # Re-verify eligibility immediately before execution!
                ok, code, he = self._can_accept_assignment(cmd)
                if not ok:
                    await self._send_assignment_reject(client, cmd, reason_code=code, reason_he=he)
                    continue

                self._cancel_event = threading.Event()
                self._cancel_triggered_at = []
                self._cancel_reason_ref = []
                self.active_job_id = str(cmd["job_id"])
                self.active_chunk_id = str(cmd["chunk_id"])
                self.active_attempt_id = cmd.get("attempt_id")
                self.active_lease_id = cmd.get("lease_id")
                ttl_sec = float(cmd.get("lease_ttl_sec", 45.0))
                self.active_lease_expires_mono = time.monotonic() + ttl_sec
                self.execution_state = "executing"
                self.status = "processing"

                await self._send_assignment_ack(client, cmd)
                await self._execute_chunk(client, cmd)
            finally:
                self._chunk_queue.task_done()

    async def _send_assignment_ack(self, client: httpx.AsyncClient, cmd: dict[str, Any]) -> None:
        if not cmd.get("attempt_id"):
            return
        try:
            await client.post(
                f"{self.target_base_url}/api/jobs/{cmd['job_id']}/chunks/{cmd['chunk_id']}/ack",
                json={
                    "node_id": self.node_id,
                    "site_id": self.site_id,
                    "attempt_id": cmd.get("attempt_id"),
                    "lease_id": cmd.get("lease_id"),
                    "accepted": True,
                },
                timeout=6.0,
            )
        except Exception as exc:
            logger.debug("[%s] Assignment ACK send failed: %s", self.node_id, exc)

    async def _send_assignment_reject(
        self, client: httpx.AsyncClient, cmd: dict[str, Any], *, reason_code: str, reason_he: str
    ) -> None:
        try:
            await client.post(
                f"{self.target_base_url}/api/jobs/{cmd['job_id']}/chunks/{cmd['chunk_id']}/ack",
                json={
                    "node_id": self.node_id,
                    "site_id": self.site_id,
                    "attempt_id": cmd.get("attempt_id"),
                    "lease_id": cmd.get("lease_id"),
                    "accepted": False,
                    "reason_code": reason_code,
                    "reason_he": reason_he,
                },
                timeout=6.0,
            )
        except Exception as exc:
            logger.debug("[%s] Assignment REJECT send failed: %s", self.node_id, exc)

    async def _handle_command(self, client: httpx.AsyncClient, frame: dict[str, Any]) -> None:
        # Unwrap protocol v2 envelope if wrapped
        cmd = (
            frame.get("payload") if frame.get("protocol_version") and isinstance(frame.get("payload"), dict) else frame
        )
        action = cmd.get("command") or frame.get("type")

        if action == "ASSIGN_CHUNK":
            ok, code, he = self._can_accept_assignment(cmd)
            if not ok:
                await self._send_assignment_reject(client, cmd, reason_code=code, reason_he=he)
                return
            self._chunk_queue.put_nowait(cmd)
        elif action in {"PREEMPT_CHUNK", "CANCEL_CHUNK"}:
            reason_code = str(cmd.get("reason", "REMOTE_CANCEL"))
            self.trigger_local_stop(
                reason_code=reason_code,
                reason_he=f"התקבלה בקשת עצירה ({reason_code}).",
                apply_cooldown=(reason_code in {"USER_RETURNED", "LOCAL_USER_RECLAIM"}),
            )
        elif action == "EMERGENCY_STOP":
            self._reconcile_emergency_stop(bool(cmd.get("active", True)))
        elif action == "LEASE_RENEW":
            if self.active_lease_id and cmd.get("lease_id") == self.active_lease_id:
                ttl = float(cmd.get("lease_ttl_sec", 45.0))
                self.active_lease_expires_mono = time.monotonic() + ttl
        elif action == "SET_POWER_STATE":
            # In gateway / endpoint-owned mode, remote power commands NEVER invoke physical power actions!
            if self.gateway_mode:
                logger.warning("[%s] Ignoring remote SET_POWER_STATE in endpoint-owned gateway mode", self.node_id)
                return
            # Legacy compatibility mode only (strictly simulated, never physical!)
            target = cmd.get("target_state", "available")
            if target == "sleep":
                self.trigger_local_stop(reason_code="LEGACY_SIMULATED_SLEEP", reason_he="מצב שינה [סימולציה] תואם.")
                self.shutdown_coordinator.power_state = "simulated_off"
                self.status = "sleep"
            else:
                self.shutdown_coordinator.reset_lab_power()
                self.status = "available"
        elif action == "SIMULATE_CRASH":
            self.trigger_local_stop(reason_code="SIMULATED_CRASH", reason_he="הוזרקה נפילת עמדה.")
            self._crashed = True
            self.connection_state = "offline"
            self.status = "offline"
        elif action == "LAB_SIMULATE_EVENT":
            await self._handle_lab_simulation(cmd)
        elif action == "RESET_STATE":
            self.trigger_local_stop(reason_code="LAB_RESET", reason_he="איפוס מעבדה.")
            self._crashed = False
            self.shutdown_coordinator.reset_lab_power()
            self.user_controls.clear_overrides(consent=bool(self.profile.get("local_consent", True)))
            self.clock.reset_realtime()
            if isinstance(self.presence_provider, DockerDeterministicPresenceProvider):
                init_p = str(cmd.get("initial_presence", self.profile.get("initial_presence", "idle")))
                self.presence_provider.set_state(
                    presence_state=init_p,  # type: ignore[arg-type]
                    idle_seconds=0.0 if init_p == "active" else 2400.0,
                    unsaved_work_risk=False,
                    update_in_progress=False,
                    backup_in_progress=False,
                    protected_process_running=False,
                    os_inhibitor_active=False,
                )
            self.execution_state = "idle"
            self.evaluate_local_cycle()

    async def _handle_lab_simulation(self, cmd: dict[str, Any]) -> None:
        """Lab-only presence/clock/reclaim injector routed through the real endpoint decision providers."""
        kind = str(cmd.get("kind", ""))
        if kind == "local_reclaim":
            await self.handle_local_user_ipc("reclaim", {})
        elif kind == "advance_clock":
            if cmd.get("set_iso"):
                self.clock.set_utc(datetime.fromisoformat(str(cmd["set_iso"]).replace("Z", "+00:00")))
            else:
                self.clock.advance(minutes=float(cmd.get("minutes", 60.0)))
            if isinstance(self.presence_provider, DockerDeterministicPresenceProvider):
                self.presence_provider.advance_idle(float(cmd.get("minutes", 60.0)) * 60.0)
            self.evaluate_local_cycle()
        elif kind == "set_presence" and isinstance(self.presence_provider, DockerDeterministicPresenceProvider):
            self.presence_provider.set_state(
                presence_state=cmd.get("presence_state"),
                idle_seconds=cmd.get("idle_seconds"),
                unsaved_work_risk=cmd.get("unsaved_work_risk"),
                update_in_progress=cmd.get("update_in_progress"),
                backup_in_progress=cmd.get("backup_in_progress"),
                protected_process_running=cmd.get("protected_process_running"),
                os_inhibitor_active=cmd.get("os_inhibitor_active"),
            )
            self.evaluate_local_cycle()
        elif kind == "cancel_shutdown":
            await self.handle_local_user_ipc("cancel_shutdown", {})
        elif kind == "snooze_shutdown":
            await self.handle_local_user_ipc("snooze_shutdown", {"minutes": int(cmd.get("minutes", 60))})
        elif kind == "overload":
            self.hardware_provider.set_simulated_conditions(overload=bool(cmd.get("active", True)))
            self.evaluate_local_cycle()

    async def _execute_chunk(self, client: httpx.AsyncClient, cmd: dict[str, Any]) -> None:
        job_id = str(cmd["job_id"])
        chunk_id = str(cmd["chunk_id"])
        attempt_id = cmd.get("attempt_id")
        lease_id = cmd.get("lease_id")
        documents = list(cmd.get("documents", []))
        cancel_ev = self._cancel_event
        cancel_ref = self._cancel_triggered_at
        reason_ref = self._cancel_reason_ref
        try:
            result = await asyncio.to_thread(
                self.worker.embed_chunk,
                documents,
                cancel_ev,
                cancel_ref,
                reason_ref,
            )
            if self.active_chunk_id == chunk_id:
                self.active_chunk_id = None
                self.active_job_id = None
                self.active_attempt_id = None
                self.active_lease_id = None
                self.active_lease_expires_mono = None
                if self.execution_state in {"executing", "stopping"}:
                    self.execution_state = "idle"

            if result.preempted:
                actual_reason = result.cancel_reason or (reason_ref[0] if reason_ref else "LOCAL_STOP")
                logger.info(
                    "[%s] Chunk %s stopped in %.1fms (reason=%s, completed %d/%d docs)",
                    self.node_id,
                    chunk_id,
                    result.preemption_latency_ms,
                    actual_reason,
                    result.docs_processed,
                    len(documents),
                )
                try:
                    await client.post(
                        f"{self.target_base_url}/api/jobs/{job_id}/chunks/{chunk_id}/preempted",
                        json={
                            "node_id": self.node_id,
                            "site_id": self.site_id,
                            "attempt_id": attempt_id,
                            "lease_id": lease_id,
                            "docs_completed_before_preempt": result.docs_processed,
                            "preemption_latency_ms": result.preemption_latency_ms,
                            "model_load_ms": result.model_load_ms,
                            "inference_ms": result.inference_ms,
                            "cold_start": result.cold_start,
                            "reason": actual_reason,
                            "doc_outputs": [d.to_dict() for d in result.doc_outputs],
                        },
                        timeout=10.0,
                    )
                except Exception as exc:
                    logger.debug("[%s] Preempt ack delivery deferred (offline/disconnected): %s", self.node_id, exc)
                return

            await client.post(
                f"{self.target_base_url}/api/jobs/{job_id}/chunks/{chunk_id}/complete",
                json={
                    "node_id": self.node_id,
                    "site_id": self.site_id,
                    "attempt_id": attempt_id,
                    "lease_id": lease_id,
                    "docs_processed": result.docs_processed,
                    "embedding_dim": result.embedding_dim,
                    "avg_vector_norm": result.avg_vector_norm,
                    "processing_time_ms": result.processing_time_ms,
                    "model_load_ms": result.model_load_ms,
                    "inference_ms": result.inference_ms,
                    "cold_start": result.cold_start,
                    "vector_checksum": result.vector_checksum,
                    "doc_outputs": [d.to_dict() for d in result.doc_outputs],
                },
                timeout=20.0,
            )
            logger.info(
                "[%s@%s] Completed %s: %d docs (%d-dim ONNX) in %.0fms (load=%.0fms, inf=%.0fms)",
                self.node_id,
                self.site_id,
                chunk_id,
                result.docs_processed,
                result.embedding_dim,
                result.processing_time_ms,
                result.model_load_ms,
                result.inference_ms,
            )
        except Exception as exc:
            logger.exception("[%s] Chunk %s execution error: %s", self.node_id, chunk_id, exc)
            if self.active_chunk_id == chunk_id:
                self.active_chunk_id = None
                self.active_job_id = None
                self.active_attempt_id = None
                self.active_lease_id = None
                self.active_lease_expires_mono = None
                self.execution_state = "idle"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ComputeGrid AI Endpoint Agent")
    parser.add_argument("--node-id", default=os.getenv("NODE_ID", "WS-01"))
    parser.add_argument("--site-id", default=os.getenv("SITE_ID"))
    parser.add_argument("--controller-url", default=os.getenv("CONTROLLER_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--gateway-url", default=os.getenv("GATEWAY_URL"))
    parser.add_argument(
        "--config",
        type=Path,
        default=Path(os.getenv("LAB_NODES_PATH", str(PROJECT_ROOT / "config" / "two_site_inventory.json"))),
    )
    parser.add_argument(
        "--model-cache",
        type=Path,
        default=Path(os.getenv("MODEL_CACHE_DIR", str(PROJECT_ROOT / "models_cache"))),
    )
    parser.add_argument("--heartbeat-interval", type=float, default=float(os.getenv("HEARTBEAT_INTERVAL_SEC", "2.0")))
    parser.add_argument(
        "--allow-real-os-sleep",
        action="store_true",
        default=os.getenv("ALLOW_REAL_OS_SLEEP", "false").lower() == "true",
    )
    parser.add_argument(
        "--allow-real-os-shutdown",
        action="store_true",
        default=os.getenv("ALLOW_REAL_OS_SHUTDOWN", "false").lower() == "true",
    )
    parser.add_argument(
        "--preload-model",
        action="store_true",
        default=os.getenv("PRELOAD_MODEL", "false").lower() == "true",
    )
    parser.add_argument(
        "--offline-strict",
        action="store_true",
        default=os.getenv("OFFLINE_STRICT", "false").lower() == "true",
    )
    parser.add_argument(
        "--enable-local-ipc",
        action="store_true",
        default=os.getenv("ENABLE_LOCAL_IPC", "false").lower() == "true",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    profile = load_node_profile(args.node_id, args.config)
    policy_provider = LocalInventoryPolicyProvider(args.config)
    agent = EndpointAgent(
        node_id=args.node_id,
        controller_url=args.controller_url,
        gateway_url=args.gateway_url,
        site_id=args.site_id,
        profile=profile,
        model_cache_dir=args.model_cache,
        policy_provider=policy_provider,
        heartbeat_interval=args.heartbeat_interval,
        allow_real_os_sleep=args.allow_real_os_sleep,
        allow_real_os_shutdown=args.allow_real_os_shutdown,
        preload_model=args.preload_model,
        offline_strict=args.offline_strict,
        enable_local_ipc=args.enable_local_ipc,
    )
    try:
        asyncio.run(agent.run())
    except KeyboardInterrupt:
        logger.info("[%s] Shutdown requested", args.node_id)


if __name__ == "__main__":
    main()
