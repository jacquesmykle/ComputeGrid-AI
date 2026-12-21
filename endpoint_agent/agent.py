"""ComputeGrid AI Endpoint Agent — directory policy, 8-check health, persistent learner, 6-family executors & reclaim.

Runs identically in:
1. Two-site gateway topology (`esxi_two_site` / `two_site_demo`) — connects strictly to local Site Gateway;
2. Local Windows native lab (`scripts/start_native_lab.ps1`);
3. Single-host Docker (`docker-compose.yml` / `docker-compose.prod.yml`) or standalone VM.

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

from endpoint_agent.directory_adapter import create_directory_policy_provider
from endpoint_agent.executors import EXECUTOR_CATALOG, MultiWorkloadExecutor
from endpoint_agent.hardware_provider import HardwareInventoryProvider
from endpoint_agent.health_provider import EndpointHealthProvider
from endpoint_agent.models import (
    PROTOCOL_VERSION,
    ConnectionState,
    EnergySavingSubstate,
    ExecutionState,
    HardwareSnapshot,
    HealthReport,
    LocalDecision,
    ManagedNodePolicy,
    OperationalState,
    PolicyGroup,
    PresenceSnapshot,
    ScheduleForecast,
    SessionInfo,
    build_envelope,
    derive_legacy_status,
    derive_operational_state,
    utcnow,
)
from endpoint_agent.policy_provider import (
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


def _resolve_default_state_dir(control_dir: Path | None) -> Path | None:
    if control_dir is not None:
        return control_dir
    env_dir = os.getenv("AGENT_STATE_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    return None


class EndpointAgent:
    """Modular, endpoint-authoritative workstation agent with 8-check health & multi-workload executors."""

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
        health_provider: EndpointHealthProvider | None = None,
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
        # Hard safety enforcement: never permit physical OS sleep/shutdown in containers/lab/dev/CI
        self.allow_real_os_sleep = False
        self.allow_real_os_shutdown = False
        _ = (allow_real_os_sleep, allow_real_os_shutdown)
        self.endpoint_token = endpoint_token or os.getenv("ENDPOINT_TOKEN")
        self.clock = clock or SimulatedClock()

        # Resolve trusted directory / inventory policy provider first (BEFORE detailed profiling!)
        if policy_provider is not None:
            self.policy_provider: TrustedPolicyProvider = policy_provider
        else:
            default_inv = Path(os.getenv("LAB_NODES_PATH", str(PROJECT_ROOT / "config" / "two_site_inventory.json")))
            self.policy_provider = create_directory_policy_provider(default_inv)

        self.managed_policy: ManagedNodePolicy | None = self.policy_provider.get_node_policy(node_id, self.site_id)
        is_protected_init = bool(
            (
                self.managed_policy
                and (self.managed_policy.policy_group == "protected" or self.managed_policy.is_critical)
            )
            or profile.get("is_critical", False)
            or profile.get("policy_group") == "protected"
        )

        # Private persistent per-agent state directory (survives container replacement)
        state_dir = _resolve_default_state_dir(control_dir)
        self._state_dir = state_dir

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
            state_path=(state_dir / f"{node_id}_controls.json") if state_dir else None,
            default_consent=bool(self.profile.get("local_consent", True)),
        )
        self.power_provider = power_provider or create_power_provider(
            allow_real_os_shutdown=False,
            standalone_enrolled=False,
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
            state_path=(state_dir / f"{node_id}_schedule.json") if state_dir else None,
        )
        self._seed_schedule_if_configured()

        # Non-invasive 8-check Health Provider (protected PCs receive zero-touch minimal checks & no initial fault)
        initial_fault = (
            self.managed_policy.initial_fault
            if (self.managed_policy and self.managed_policy.initial_fault)
            else (profile.get("initial_fault") if isinstance(profile.get("initial_fault"), dict) else None)
        )
        self.health_provider = health_provider or EndpointHealthProvider(
            node_id=node_id,
            model_cache_dir=model_cache_dir,
            initial_fault=None if is_protected_init else initial_fault,
            is_protected=is_protected_init,
        )
        # Apply hardware-linked initial fault conditions (e.g., WS-15 thermal, WS-19 scratch) cleanly
        self._sync_hardware_fault_overrides()

        # Worker + Multi-workload executors (protected & energy_only NEVER preload ONNX weights!)
        threads = int(os.getenv("ONNX_INTRA_OP_THREADS", str(profile.get("onnx_threads", 2))))
        pacing_ms = int(profile.get("pacing_delay_ms", 0))
        can_preload = (
            preload_model
            and not is_protected_init
            and not bool(self.health_provider.active_injected_faults)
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
        self.executor = MultiWorkloadExecutor(self.worker)

        # Runtime state axes
        self.connection_state: ConnectionState = "disconnected"
        self.execution_state: ExecutionState = "idle"
        self.operational_state: OperationalState = "protected" if is_protected_init else "unknown"
        self.energy_saving_substate: EnergySavingSubstate = "none"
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
        self.last_health_report: HealthReport | None = None
        self.status: str = str(profile.get("initial_state", "available"))
        self.power_mode_simulated: bool = self.power_provider.is_simulated

        # Two-phase assignment payload delivery coordination (attempt_id -> asyncio.Future)
        self._pending_payload_futures: dict[str, asyncio.Future[dict[str, Any]]] = {}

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
        # Unified reclaim cooldown from trusted policy (300s default, env override if set)
        policy_cd = self.managed_policy.reclaim_cooldown_sec if self.managed_policy else 300
        self._reclaim_cooldown_sec = int(os.getenv("RECLAIM_COOLDOWN_SEC", str(policy_cd)))
        self._compute_idle_threshold_sec = int(os.getenv("COMPUTE_IDLE_THRESHOLD_SEC", "600"))
        self._enable_local_ipc = enable_local_ipc
        self._control_dir = control_dir or (PROJECT_ROOT / ".cg_local_ipc")
        self._ipc: LocalUserControlIPC | None = None

    def _sync_hardware_fault_overrides(self) -> None:
        faults = self.health_provider.active_injected_faults
        cpu_f = faults.get("cpu_health")
        if cpu_f and "temperature_c" in cpu_f:
            self.hardware_provider.set_simulated_conditions(temperature_c=float(cpu_f["temperature_c"]))
        else:
            self.hardware_provider.set_simulated_conditions(clear_temperature=True)
        disk_f = faults.get("disk_health")
        if disk_f and "scratch_free_gb" in disk_f:
            self.hardware_provider.set_simulated_conditions(scratch_free_gb=float(disk_f["scratch_free_gb"]))
        else:
            self.hardware_provider.set_simulated_conditions(clear_scratch=True)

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

    def _allowed_executors_for_node(self) -> list[str]:
        if not self.managed_policy or self.managed_policy.policy_group != "compute_only":
            return []
        registered = set(EXECUTOR_CATALOG.keys())
        policy_allowed = [t for t in self.managed_policy.allowed_workloads if t in registered]
        return sorted(policy_allowed) if policy_allowed else sorted(registered)

    def evaluate_local_cycle(self, *, is_retest: bool = False) -> LocalDecision:
        """Execute one deterministic local policy/presence/hardware/health/schedule evaluation cycle.

        Runs identically whether online or offline (cached policy within validity limits).
        """
        now_utc = self.clock.now_utc()
        self.managed_policy = self.policy_provider.get_node_policy(self.node_id, self.site_id)

        presence = self.presence_provider.sample()
        self.last_presence = presence

        is_off = self.shutdown_coordinator.power_state in {"simulated_sleep", "simulated_off", "confirmed_off"}
        # Resolve protection FIRST (before detailed hardware profiling or schedule learning!)
        session_protected = any(s.is_protected_user for s in presence.sessions)
        is_prot_hint = bool(
            session_protected
            or (
                self.managed_policy
                and (
                    self.managed_policy.policy_group == "protected"
                    or self.managed_policy.is_critical
                    or self.managed_policy.explicit_exclusion
                )
            )
        )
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
            self.last_health_report = self.health_provider.evaluate(
                policy=self.managed_policy,
                hw=hw,
                presence=presence,
                connection_state="offline" if self._crashed else self.connection_state,
                is_executing=False,
                is_protected=True,
                supported_executors=[],
                now_utc=now_utc,
                is_retest=is_retest,
            )
            self.operational_state, self.energy_saving_substate = derive_operational_state(
                policy_group="protected",
                presence_state=presence.presence_state,
                connection_state="offline" if self._crashed else self.connection_state,
                power_state="on",
                execution_state="idle",
                health_status="healthy",
                offer_active=False,
            )
            self.last_decision = static_dec
            self._sync_derived_status("protected", presence)
            return static_dec

        # Connect real permitted session transitions to coarse workday learner (keeps observed & synthetic separate!)
        self.schedule_learner.observe_presence_transition(
            policy_group=static_dec.policy_group,
            user_key=self._effective_user_key(presence),
            presence_state=presence.presence_state,
            cpu_percent=hw.cpu_percent,
            now_utc=now_utc,
            local_consent=self.user_controls.state.local_consent,
        )

        # Run non-invasive 8-check health evaluation BEFORE first offer, periodically, on faults & retest
        health_rep = self.health_provider.evaluate(
            policy=self.managed_policy,
            hw=hw,
            presence=presence,
            connection_state="offline" if self._crashed else self.connection_state,
            is_executing=(self.execution_state == "executing"),
            is_protected=False,
            supported_executors=self._allowed_executors_for_node(),
            now_utc=now_utc,
            is_retest=is_retest,
        )
        self.last_health_report = health_rep

        # Hard-safety health failure stops active work & withdraws offer immediately!
        if health_rep.overall_status == "unhealthy":
            if self.active_chunk_id or self.active_offer_id:
                first_fail = next((c for c in health_rep.checks if c.status == "fail"), None)
                self.trigger_local_stop(
                    reason_code=first_fail.reason_code if first_fail else "HEALTH_CHECK_FAILED",
                    reason_he=first_fail.reason_he if first_fail else "תקלת תקינות מקומית — הצעת העיבוד הוסרה.",
                )

        # Simulated off/sleep halts offers, inference, and normal activity sampling
        if is_off:
            self.active_offer_id = None
            self.active_offer_expires_utc = None
            mode_he = "שינה" if self.shutdown_coordinator.power_state == "simulated_sleep" else "כבויה"
            self.operational_state, self.energy_saving_substate = derive_operational_state(
                policy_group=static_dec.policy_group,
                presence_state=presence.presence_state,
                connection_state="offline" if self._crashed else self.connection_state,
                power_state=self.shutdown_coordinator.power_state,
                execution_state=self.execution_state,
                health_status=health_rep.overall_status,
                offer_active=False,
            )
            dec = LocalDecision(
                action="no_action",
                reason_code="SIMULATED_SLEEP_ACTIVE"
                if self.shutdown_coordinator.power_state == "simulated_sleep"
                else "SIMULATED_POWER_OFF",
                reason_he=f"העמדה במצב {mode_he} בהדמיה [סימולציה] — ללא הצעות עיבוד או דגימה רגילה.",
                policy_group=static_dec.policy_group,
                hardware_class=hw.hardware_class,
                policy_version=static_dec.policy_version,
                confidence_band="high",
                operational_state=self.operational_state,
                energy_saving_substate=self.energy_saving_substate,
                decided_at_utc=now_utc,
            )
            self.last_decision = dec
            self._sync_derived_status(static_dec.policy_group, presence)
            return dec

        # Schedule learning forecast runs ONLY after non-protected group resolution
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
            self.operational_state, self.energy_saving_substate = derive_operational_state(
                policy_group=static_dec.policy_group,
                presence_state=presence.presence_state,
                connection_state="offline" if self._crashed else self.connection_state,
                power_state=self.shutdown_coordinator.power_state,
                execution_state=self.execution_state,
                health_status=health_rep.overall_status,
                offer_active=False,
            )
            dec = LocalDecision(
                action="no_action",
                reason_code="EMERGENCY_STOP_ACTIVE",
                reason_he="עצירת חירום פעילה — כל הצעות העיבוד והכיבוי מושעות.",
                policy_group=static_dec.policy_group,
                hardware_class=hw.hardware_class,
                policy_version=static_dec.policy_version,
                confidence_band=forecast.confidence_band,
                forecast_window=forecast.to_summary_dict(),
                operational_state=self.operational_state,
                energy_saving_substate=self.energy_saving_substate,
                decided_at_utc=now_utc,
            )
            self.last_decision = dec
            self._sync_derived_status(static_dec.policy_group, presence)
            return dec

        # Static denial (expired, unenrolled, hardware/policy mismatch, conflict)
        if static_dec.action == "no_action":
            self.active_offer_id = None
            self.active_offer_expires_utc = None
            self.operational_state, self.energy_saving_substate = derive_operational_state(
                policy_group=static_dec.policy_group,
                presence_state=presence.presence_state,
                connection_state="offline" if self._crashed else self.connection_state,
                power_state=self.shutdown_coordinator.power_state,
                execution_state=self.execution_state,
                health_status=health_rep.overall_status,
                offer_active=False,
            )
            self.last_decision = static_dec
            self._sync_derived_status(static_dec.policy_group, presence)
            return static_dec

        # Branch A: energy_only (weak office/HR/logistics PC) -> evaluate local shutdown/sleep ONLY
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

            self.operational_state, self.energy_saving_substate = derive_operational_state(
                policy_group="energy_only",
                presence_state=presence.presence_state,
                connection_state="offline" if self._crashed else self.connection_state,
                power_state=self.shutdown_coordinator.power_state,
                execution_state=self.execution_state,
                health_status=health_rep.overall_status,
                offer_active=False,
            )
            if self.shutdown_coordinator.power_state in {"shutdown_pending", "simulated_sleep", "simulated_off"}:
                dec = LocalDecision(
                    action="local_shutdown",
                    reason_code=ev.reason_code if ev else "LOCAL_SHUTDOWN_ACTIVE",
                    reason_he=ev.reason_he if ev else "הליך חיסכון חשמל מקומי פעיל.",
                    policy_group="energy_only",
                    hardware_class=hw.hardware_class,
                    policy_version=static_dec.policy_version,
                    confidence_band=forecast.confidence_band,
                    forecast_window=forecast.to_summary_dict(),
                    operational_state=self.operational_state,
                    energy_saving_substate=self.energy_saving_substate,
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
                    blocker if blocker else ("ENERGY_ONLY_OBSERVING", "מעקב שעות עבודה — ממתין לתנאי חיסכון בטוחים.")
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
                    operational_state=self.operational_state,
                    energy_saving_substate=self.energy_saving_substate,
                    decided_at_utc=now_utc,
                )
            self.last_decision = dec
            self._sync_derived_status("energy_only", presence)
            return dec

        # Branch B: compute_only (capable enrolled PC) -> health gate -> user controls -> presence -> headroom -> offer
        if health_rep.overall_status == "unhealthy":
            self.active_offer_id = None
            self.active_offer_expires_utc = None
            if self.execution_state in {"offering"}:
                self.execution_state = "idle"
            first_fail = next((c for c in health_rep.checks if c.status == "fail"), None)
            self.operational_state, self.energy_saving_substate = derive_operational_state(
                policy_group="compute_only",
                presence_state=presence.presence_state,
                connection_state="offline" if self._crashed else self.connection_state,
                power_state=self.shutdown_coordinator.power_state,
                execution_state=self.execution_state,
                health_status="unhealthy",
                offer_active=False,
            )
            dec = LocalDecision(
                action="no_action",
                reason_code=first_fail.reason_code if first_fail else "HEALTH_CHECK_FAILED",
                reason_he=first_fail.reason_he if first_fail else "תקלת תקינות מקומית מונעת הצעת משאבי עיבוד.",
                policy_group="compute_only",
                hardware_class=hw.hardware_class,
                policy_version=static_dec.policy_version,
                confidence_band=forecast.confidence_band,
                forecast_window=forecast.to_summary_dict(),
                operational_state=self.operational_state,
                energy_saving_substate="none",
                evidence_source=first_fail.evidence_source if first_fail else "health_provider",
                decided_at_utc=now_utc,
            )
            self.last_decision = dec
            self._sync_derived_status("compute_only", presence)
            return dec

        blocked, blk_code, blk_he = self.user_controls.is_compute_blocked(now_utc)
        if blocked:
            if self.active_chunk_id or self.active_offer_id:
                self.trigger_local_stop(reason_code=blk_code or "LOCAL_VETO", reason_he=blk_he)
            self.execution_state = "cooldown" if blk_code == "POST_RETURN_COOLDOWN" else "stopped_by_user"
            self.operational_state, self.energy_saving_substate = derive_operational_state(
                policy_group="compute_only",
                presence_state=presence.presence_state,
                connection_state="offline" if self._crashed else self.connection_state,
                power_state=self.shutdown_coordinator.power_state,
                execution_state=self.execution_state,
                health_status=health_rep.overall_status,
                offer_active=False,
            )
            dec = LocalDecision(
                action="no_action",
                reason_code=blk_code or "LOCAL_VETO",
                reason_he=blk_he,
                policy_group="compute_only",
                hardware_class=hw.hardware_class,
                policy_version=static_dec.policy_version,
                confidence_band=forecast.confidence_band,
                forecast_window=forecast.to_summary_dict(),
                operational_state=self.operational_state,
                energy_saving_substate="none",
                decided_at_utc=now_utc,
            )
            self.last_decision = dec
            self._sync_derived_status("compute_only", presence)
            return dec

        absence_confirmed = presence.presence_state == "logged_off" or (
            presence.presence_state in {"idle", "locked"} and presence.idle_seconds >= self._compute_idle_threshold_sec
        )
        if not absence_confirmed:
            if self.active_chunk_id or self.active_offer_id:
                self.trigger_local_stop(reason_code=presence.reason_code, reason_he=presence.reason_he)
            self.execution_state = "idle"
            self.operational_state, self.energy_saving_substate = derive_operational_state(
                policy_group="compute_only",
                presence_state=presence.presence_state,
                connection_state="offline" if self._crashed else self.connection_state,
                power_state=self.shutdown_coordinator.power_state,
                execution_state=self.execution_state,
                health_status=health_rep.overall_status,
                offer_active=False,
            )
            dec = LocalDecision(
                action="no_action",
                reason_code=presence.reason_code,
                reason_he=presence.reason_he,
                policy_group="compute_only",
                hardware_class=hw.hardware_class,
                policy_version=static_dec.policy_version,
                confidence_band=forecast.confidence_band,
                forecast_window=forecast.to_summary_dict(),
                operational_state=self.operational_state,
                energy_saving_substate="none",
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
            self.operational_state, self.energy_saving_substate = derive_operational_state(
                policy_group="compute_only",
                presence_state=presence.presence_state,
                connection_state="offline" if self._crashed else self.connection_state,
                power_state=self.shutdown_coordinator.power_state,
                execution_state=self.execution_state,
                health_status=health_rep.overall_status,
                offer_active=False,
                has_temporary_pressure=True,
            )
            dec = LocalDecision(
                action="no_action",
                reason_code=hw.veto_reasons[0] if hw.veto_reasons else "INSUFFICIENT_HEADROOM",
                reason_he=f"הצעת העיבוד הושהתה עקב אילוץ חומרה מקומי ({', '.join(hw.veto_reasons) or 'headroom'}).",
                policy_group="compute_only",
                hardware_class=hw.hardware_class,
                policy_version=static_dec.policy_version,
                confidence_band=forecast.confidence_band,
                forecast_window=forecast.to_summary_dict(),
                operational_state=self.operational_state,
                energy_saving_substate="none",
                decided_at_utc=now_utc,
            )
            self.last_decision = dec
            self._sync_derived_status("compute_only", presence)
            return dec

        # Eligible to offer compute! Issue fresh offer ID if none active or after recovery retest
        if self.active_offer_id is None or is_retest:
            self.active_offer_id = f"OFR-{self.node_id}-{uuid.uuid4().hex[:8].upper()}"
        self.active_offer_expires_utc = utcnow() + timedelta(seconds=self.offer_ttl_sec)
        if self.execution_state not in {"executing", "stopping"}:
            self.execution_state = "offering"

        self.operational_state, self.energy_saving_substate = derive_operational_state(
            policy_group="compute_only",
            presence_state=presence.presence_state,
            connection_state="offline" if self._crashed else self.connection_state,
            power_state=self.shutdown_coordinator.power_state,
            execution_state=self.execution_state,
            health_status=health_rep.overall_status,
            offer_active=True,
            active_chunk_id=self.active_chunk_id,
        )
        dec = LocalDecision(
            action="offer_compute",
            reason_code="COMPUTE_OFFER_ACTIVE",
            reason_he=(
                f"היעדרות משתמש מאומתת ({int(presence.idle_seconds // 60)} דק׳) — "
                f"מוצעות {hw.offered_cpu_cores} ליבות ו־{hw.offered_ram_gb:.1f} GiB RAM ({hw.performance_tier})."
            ),
            policy_group="compute_only",
            hardware_class=hw.hardware_class,
            policy_version=static_dec.policy_version,
            confidence_band=forecast.confidence_band,
            forecast_window=forecast.to_summary_dict(),
            operational_state=self.operational_state,
            energy_saving_substate="none",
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
            health_status=self.last_health_report.overall_status if self.last_health_report else "unknown",
        )

    def trigger_local_stop(self, *, reason_code: str, reason_he: str, apply_cooldown: bool = False) -> dict[str, Any]:
        """Immediate local stop path (<1s target) — NEVER runs slow health probes or waits on network/Master/LLM."""
        t0 = time.monotonic()
        revoked_offer_id = self.active_offer_id
        self.active_offer_id = None
        self.active_offer_expires_utc = None
        self._drain_chunk_queue()

        # Cancel any pending two-phase payload wait immediately
        for fut in list(self._pending_payload_futures.values()):
            if not fut.done():
                fut.cancel()
        self._pending_payload_futures.clear()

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
            lab_epoch=self._last_known_epoch or 1,
        )
        prio_num = 0 if priority == "high" else 1
        try:
            self._outbound_queue.put_nowait((prio_num, env))
        except asyncio.QueueFull:
            pass

    def build_status_payload(self) -> dict[str, Any]:
        """Build minimal privacy-safe telemetry, health & state payload (protected nodes emit minimal inventory only)."""
        dec = self.last_decision or self.evaluate_local_cycle()
        hw = self.last_hardware or self.hardware_provider.sample(is_protected=(dec.policy_group == "protected"))
        pres = self.last_presence or self.presence_provider.sample()
        pol = self.managed_policy
        hrep = self.last_health_report
        dir_ctx = pol.directory_context.to_dict() if (pol and pol.directory_context) else None

        if dec.policy_group == "protected":
            return {
                "node_id": self.node_id,
                "site_id": self.site_id,
                "boot_session_id": self.boot_session_id,
                "seq": self._next_seq(),
                "lab_epoch": self._last_known_epoch or 1,
                "policy_version": dec.policy_version,
                "policy_group": "protected",
                "protection_reason": dec.protection_reason,
                "hardware_class": hw.hardware_class,
                "performance_tier": pol.performance_tier if pol else hw.performance_tier,
                "initial_cohort": pol.initial_cohort if pol else "protected",
                "operational_state": "protected",
                "energy_saving_substate": "none",
                "presence_state": "active",
                "connection_state": "offline" if self._crashed else self.connection_state,
                "power_state": "on",
                "execution_state": "idle",
                "status": "user_active",
                "is_critical": bool(pol.is_critical) if pol else bool(self.profile.get("is_critical", False)),
                "cpu_percent": 0.0,
                "ram_percent": 0.0,
                "temperature_c": 35.0,
                "enforceable_cpu_cores": 0.0,
                "enforceable_ram_gb": 0.0,
                "verified_gpu_count": 0,
                "telemetry_source": "protected_minimal",
                "data_clearance": pol.data_clearance if pol else "restricted",
                "scratch_free_gb": 0.0,
                "network_speed_mbps": 0.0,
                "supported_executors": [],
                "health_status": "healthy",
                "health_report": hrep.to_dict() if hrep else None,
                "hardware_inventory": hw.hardware_inventory,
                "directory_context": dir_ctx,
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
            "seq": self._next_seq(),
            "lab_epoch": self._last_known_epoch or 1,
            "policy_version": dec.policy_version,
            "policy_group": dec.policy_group,
            "protection_reason": dec.protection_reason,
            "hardware_class": hw.hardware_class,
            "performance_tier": hw.performance_tier,
            "initial_cohort": pol.initial_cohort if pol else "unclassified",
            "operational_state": self.operational_state,
            "energy_saving_substate": self.energy_saving_substate,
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
            "data_clearance": pol.data_clearance if pol else "internal",
            "scratch_free_gb": hw.scratch_free_gb,
            "network_speed_mbps": hw.network_speed_mbps,
            "supported_executors": self._allowed_executors_for_node(),
            "health_status": hrep.overall_status if hrep else "unknown",
            "health_report": hrep.to_dict() if hrep else None,
            "hardware_inventory": hw.hardware_inventory,
            "directory_context": dir_ctx,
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
        if self.last_health_report and self.last_health_report.overall_status == "unhealthy":
            return False, "NODE_UNHEALTHY", "תקלת תקינות פעילה בעמדה — דחיית משימת עיבוד."
        if dec.policy_group != "compute_only" or dec.action != "offer_compute":
            return False, dec.reason_code, dec.reason_he
        task_type = str(cmd.get("task_type", "rag_embeddings"))
        allowed_execs = self._allowed_executors_for_node()
        if task_type not in EXECUTOR_CATALOG or task_type not in allowed_execs:
            return False, "UNSUPPORTED_TASK_TYPE", f"סוג משימה '{task_type}' אינו מורשה או חסר מנוע ביצוע."
        cmd_site = cmd.get("site_id")
        if cmd_site and cmd_site != self.site_id:
            return False, "SITE_MISMATCH", f"אי-התאמת אתר ({cmd_site} != {self.site_id})."
        cmd_offer = cmd.get("offer_id")
        if cmd_offer and self.active_offer_id and cmd_offer != self.active_offer_id:
            return False, "OFFER_MISMATCH", "מזהה הצעת העיבוד אינו תואם להצעה הפעילה בעמדה."
        cmd_pol_ver = cmd.get("policy_version")
        if cmd_pol_ver and self.managed_policy and cmd_pol_ver != self.managed_policy.policy_version:
            return False, "POLICY_VERSION_MISMATCH", "גרסת המדיניות אינה תואמת — נדרש סנכרון."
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
            "performance_tier": hw.performance_tier,
            "initial_cohort": pol.initial_cohort if pol else "unclassified",
            "data_clearance": pol.data_clearance if pol else "internal",
            "supported_executors": self._allowed_executors_for_node(),
            "protection_reason": dec.protection_reason,
            "policy_version": dec.policy_version,
            "initial_state": self.status,
            "power_mode_simulated": self.power_provider.is_simulated,
            "directory_context": pol.directory_context.to_dict() if (pol and pol.directory_context) else None,
        }
        try:
            t0 = time.monotonic()
            url = f"{self.target_base_url}/api/nodes/register"
            resp = await client.post(url, json=payload)
            if resp.status_code < 300:
                self.health_provider.record_gateway_rtt((time.monotonic() - t0) * 1000.0)
                data = resp.json()
                self._last_known_epoch = int(data.get("lab_epoch", 1))
                if data.get("kill_switch_active"):
                    self.emergency_stop_active = True
                self.connection_state = "connected"
                logger.info(
                    "[%s@%s] Registered (%s, group=%s, tier=%s, health=%s, epoch=%d)",
                    self.node_id,
                    self.site_id,
                    "gateway" if self.gateway_mode else "direct",
                    dec.policy_group,
                    hw.performance_tier,
                    self.last_health_report.overall_status if self.last_health_report else "unknown",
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
                t0 = time.monotonic()
                resp = await client.post(
                    f"{self.target_base_url}/api/nodes/{self.node_id}/heartbeat",
                    json=payload,
                    timeout=8.0,
                )
                if resp.status_code == 200:
                    self.health_provider.record_gateway_rtt((time.monotonic() - t0) * 1000.0)
                    self.connection_state = "connected"
                    data = resp.json()
                    if "lab_epoch" in data:
                        self._last_known_epoch = max(self._last_known_epoch, int(data["lab_epoch"]))
                    if "kill_switch_active" in data:
                        self._reconcile_emergency_stop(bool(data["kill_switch_active"]))
                    if data.get("require_reregister"):
                        registered = await self._register_once(client)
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

                # Two-phase handshake: if payload is withheld pending acceptance, register waiter BEFORE sending ACK
                payload_mode = str(cmd.get("payload_mode", "inline"))
                wait_fut: asyncio.Future[dict[str, Any]] | None = None
                if payload_mode == "two_phase" and not cmd.get("documents") and not cmd.get("items"):
                    loop = asyncio.get_running_loop()
                    wait_fut = loop.create_future()
                    if self.active_attempt_id:
                        self._pending_payload_futures[self.active_attempt_id] = wait_fut

                await self._send_assignment_ack(client, cmd)

                if wait_fut is not None:
                    try:
                        delivered = await asyncio.wait_for(wait_fut, timeout=10.0)
                        cmd = {**cmd, **delivered}
                    except (TimeoutError, asyncio.CancelledError):
                        logger.warning(
                            "[%s] Two-phase payload delivery timed out/cancelled for %s",
                            self.node_id,
                            self.active_chunk_id,
                        )
                        if self.active_attempt_id:
                            self._pending_payload_futures.pop(self.active_attempt_id, None)
                        self._clear_active_chunk()
                        continue

                await self._execute_chunk(client, cmd)
            finally:
                self._chunk_queue.task_done()

    def _clear_active_chunk(self) -> None:
        self.active_chunk_id = None
        self.active_job_id = None
        self.active_attempt_id = None
        self.active_lease_id = None
        self.active_lease_expires_mono = None
        if self.execution_state in {"executing", "stopping"}:
            self.execution_state = "idle"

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
        cmd = (
            frame.get("payload") if frame.get("protocol_version") and isinstance(frame.get("payload"), dict) else frame
        )
        action = cmd.get("command") or frame.get("type")

        if action in {"ASSIGN_CHUNK", "OFFER_ASSIGNMENT"}:
            ok, code, he = self._can_accept_assignment(cmd)
            if not ok:
                await self._send_assignment_reject(client, cmd, reason_code=code, reason_he=he)
                return
            self._chunk_queue.put_nowait(cmd)
        elif action == "DELIVER_PAYLOAD":
            att_id = str(cmd.get("attempt_id", ""))
            fut = self._pending_payload_futures.pop(att_id, None)
            if fut and not fut.done():
                fut.set_result(cmd)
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
        elif action == "RUN_HEALTH_RETEST":
            req_id = cmd.get("request_id")
            self._sync_hardware_fault_overrides()
            self.evaluate_local_cycle(is_retest=True)
            hrep = self.last_health_report
            self._enqueue_priority_event(
                "health_report",
                {
                    "node_id": self.node_id,
                    "site_id": self.site_id,
                    "request_id": req_id,
                    "is_retest": True,
                    "health_report": hrep.to_dict() if hrep else None,
                    "operational_state": self.operational_state,
                    "offer": self.build_status_payload().get("offer"),
                },
                priority="high",
            )
            if req_id:
                self._enqueue_priority_event(
                    "lab_command_ack",
                    {
                        "request_id": req_id,
                        "node_id": self.node_id,
                        "status": "applied",
                        "health_status": hrep.overall_status if hrep else "unknown",
                    },
                    priority="high",
                )
        elif action == "FORCE_REREGISTER":
            # Issued by gateway after lab partition recovery: rotate session & send fresh register + heartbeat
            self.boot_session_id = f"BOOT-{uuid.uuid4().hex[:10].upper()}"
            self._seq = 0
            self.active_offer_id = None
            await self._register_once(client)
        elif action == "SET_POWER_STATE":
            if self.gateway_mode:
                logger.warning("[%s] Ignoring remote SET_POWER_STATE in endpoint-owned gateway mode", self.node_id)
                return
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
            self.hardware_provider.set_simulated_conditions(overload=False, on_battery=False)
            # Restore initial lab faults (e.g. WS-15, WS-19, WS-20) on lab reset
            self.health_provider.clear_fault()
            init_fault = (
                self.managed_policy.initial_fault
                if (self.managed_policy and self.managed_policy.initial_fault)
                else self.profile.get("initial_fault")
            )
            if isinstance(init_fault, dict) and not (
                self.managed_policy and self.managed_policy.policy_group == "protected"
            ):
                self.health_provider.inject_fault(init_fault)
            self._sync_hardware_fault_overrides()
            if isinstance(self.presence_provider, DockerDeterministicPresenceProvider):
                init_p = str(cmd.get("initial_presence", self.profile.get("initial_presence", "idle")))
                self.presence_provider.set_state(
                    presence_state=init_p,  # type: ignore[arg-type]
                    idle_seconds=0.0 if init_p == "active" else 2400.0,
                    extra_sessions=[],
                    unsaved_work_risk=False,
                    update_in_progress=False,
                    backup_in_progress=False,
                    protected_process_running=False,
                    os_inhibitor_active=False,
                )
            self.execution_state = "idle"
            self.evaluate_local_cycle()

    async def _handle_lab_simulation(self, cmd: dict[str, Any]) -> None:
        """Lab-only presence/clock/fault/reclaim injector routed through real endpoint providers + confirmed ACK."""
        kind = str(cmd.get("kind", ""))
        req_id = cmd.get("request_id")
        is_protected = bool(self.managed_policy and self.managed_policy.policy_group == "protected")

        if is_protected and kind in {
            "inject_fault",
            "clear_fault",
            "set_presence",
            "overload",
            "set_protected_session",
        }:
            if req_id:
                self._enqueue_priority_event(
                    "lab_command_ack",
                    {
                        "request_id": req_id,
                        "node_id": self.node_id,
                        "status": "rejected",
                        "reason_code": "PROTECTED_NODE_FORBIDDEN",
                        "reason_he": "עמדה מוגנת חסומה להזרקות מעבדה.",
                    },
                    priority="high",
                )
            return

        status_ack = "applied"
        extra: dict[str, Any] = {}

        if kind == "local_reclaim":
            res = await self.handle_local_user_ipc("reclaim", {})
            extra["reclaim"] = res
        elif kind == "advance_clock":
            if cmd.get("set_iso"):
                self.clock.set_utc(datetime.fromisoformat(str(cmd["set_iso"]).replace("Z", "+00:00")))
            else:
                self.clock.advance(minutes=float(cmd.get("minutes", 60.0)))
            if isinstance(self.presence_provider, DockerDeterministicPresenceProvider):
                mins = float(cmd.get("minutes", 0.0))
                if mins > 0:
                    self.presence_provider.advance_idle(mins * 60.0)
            self.evaluate_local_cycle()
            extra["clock_utc"] = self.clock.now_utc().isoformat()
            extra["power_state"] = self.shutdown_coordinator.power_state
        elif kind == "set_presence" and isinstance(self.presence_provider, DockerDeterministicPresenceProvider):
            if cmd.get("clear_cooldown"):
                self.user_controls.clear_overrides(consent=bool(self.profile.get("local_consent", True)))
            self.presence_provider.set_state(
                presence_state=cmd.get("presence_state"),
                idle_seconds=cmd.get("idle_seconds"),
                unsaved_work_risk=cmd.get("unsaved_work_risk"),
                update_in_progress=cmd.get("update_in_progress"),
                backup_in_progress=cmd.get("backup_in_progress"),
                protected_process_running=cmd.get("protected_process_running"),
                os_inhibitor_active=cmd.get("os_inhibitor_active"),
            )
            if cmd.get("presence_state") in {"idle", "logged_off"} and self.shutdown_coordinator.power_state in {
                "simulated_off",
                "simulated_sleep",
            }:
                self.shutdown_coordinator.reset_lab_power()
            self.evaluate_local_cycle()
        elif kind == "set_protected_session" and isinstance(
            self.presence_provider, DockerDeterministicPresenceProvider
        ):
            attach = bool(cmd.get("active", True))
            if attach:
                extra_sess = [
                    SessionInfo(
                        session_id="prot-temp-1",
                        user_pseudonym="u_protected_exec",
                        org_role="executive",
                        is_protected_user=True,
                        is_remote=False,
                        is_active=True,
                    )
                ]
            else:
                extra_sess = []
            self.presence_provider.set_state(extra_sessions=extra_sess)
            self.evaluate_local_cycle()
            extra["protected_session_active"] = attach
        elif kind == "cancel_shutdown":
            await self.handle_local_user_ipc("cancel_shutdown", {})
        elif kind == "snooze_shutdown":
            await self.handle_local_user_ipc("snooze_shutdown", {"minutes": int(cmd.get("minutes", 60))})
        elif kind == "overload":
            self.hardware_provider.set_simulated_conditions(overload=bool(cmd.get("active", True)))
            self.evaluate_local_cycle()
        elif kind == "inject_fault":
            ok, msg = self.health_provider.inject_fault(cmd.get("fault") or cmd)
            self._sync_hardware_fault_overrides()
            self.evaluate_local_cycle()
            status_ack = "applied" if ok else "rejected"
            extra["message"] = msg
        elif kind == "clear_fault":
            # Clearing an injected fault NEVER forces health to pass on its own — agent awaits explicit retest!
            cleared = self.health_provider.clear_fault(cmd.get("check_name"))
            self._sync_hardware_fault_overrides()
            extra["cleared_checks"] = cleared
            if cmd.get("auto_retest"):
                self.evaluate_local_cycle(is_retest=True)
        elif kind == "run_retest":
            self._sync_hardware_fault_overrides()
            self.evaluate_local_cycle(is_retest=True)
            extra["health_status"] = self.last_health_report.overall_status if self.last_health_report else "unknown"
        elif kind == "recover_crash":
            self._crashed = False
            self.connection_state = "connected"
            self.evaluate_local_cycle()
        else:
            status_ack = "rejected"
            extra["reason"] = f"Unknown lab event kind '{kind}'"

        if req_id:
            self._enqueue_priority_event(
                "lab_command_ack",
                {
                    "request_id": req_id,
                    "node_id": self.node_id,
                    "status": status_ack,
                    "operational_state": self.operational_state,
                    "power_state": self.shutdown_coordinator.power_state,
                    "health_status": self.last_health_report.overall_status if self.last_health_report else "unknown",
                    "offer_active": self.active_offer_id is not None,
                    **extra,
                },
                priority="high",
            )

    async def _execute_chunk(self, client: httpx.AsyncClient, cmd: dict[str, Any]) -> None:
        job_id = str(cmd["job_id"])
        chunk_id = str(cmd["chunk_id"])
        attempt_id = cmd.get("attempt_id")
        lease_id = cmd.get("lease_id")
        task_type = str(cmd.get("task_type", "rag_embeddings"))
        items = list(cmd.get("items") or cmd.get("documents") or [])
        cancel_ev = self._cancel_event
        cancel_ref = self._cancel_triggered_at
        reason_ref = self._cancel_reason_ref
        try:
            result = await asyncio.to_thread(
                self.executor.execute_chunk,
                task_type=task_type,
                items=items,
                cancel_event=cancel_ev,
                cancel_triggered_at_ref=cancel_ref,
                cancel_reason_ref=reason_ref,
            )
            if self.active_chunk_id == chunk_id:
                self._clear_active_chunk()

            if result.preempted:
                actual_reason = result.cancel_reason or (reason_ref[0] if reason_ref else "LOCAL_STOP")
                logger.info(
                    "[%s] Chunk %s (%s) stopped in %.1fms (reason=%s, completed %d/%d items)",
                    self.node_id,
                    chunk_id,
                    task_type,
                    result.preemption_latency_ms,
                    actual_reason,
                    result.items_processed,
                    len(items),
                )
                try:
                    await client.post(
                        f"{self.target_base_url}/api/jobs/{job_id}/chunks/{chunk_id}/preempted",
                        json={
                            "node_id": self.node_id,
                            "site_id": self.site_id,
                            "attempt_id": attempt_id,
                            "lease_id": lease_id,
                            "task_type": task_type,
                            "executor_version": result.executor_version,
                            "docs_completed_before_preempt": result.items_processed,
                            "preemption_latency_ms": result.preemption_latency_ms,
                            "model_load_ms": result.model_load_ms,
                            "inference_ms": result.inference_ms,
                            "cold_start": result.cold_start,
                            "reason": actual_reason,
                            "doc_outputs": result.doc_outputs,
                            "item_outputs": [o.to_dict() for o in result.item_outputs],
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
                    "task_type": task_type,
                    "executor_version": result.executor_version,
                    "docs_processed": result.items_processed,
                    "embedding_dim": result.embedding_dim,
                    "avg_vector_norm": result.avg_vector_norm,
                    "processing_time_ms": result.processing_time_ms,
                    "model_load_ms": result.model_load_ms,
                    "inference_ms": result.inference_ms,
                    "cold_start": result.cold_start,
                    "vector_checksum": result.result_digest,
                    "doc_outputs": result.doc_outputs,
                    "item_outputs": [o.to_dict() for o in result.item_outputs],
                },
                timeout=25.0,
            )
            logger.info(
                "[%s@%s] Completed %s (%s %s): %d items in %.0fms (load=%.0fms, exec=%.0fms)",
                self.node_id,
                self.site_id,
                chunk_id,
                task_type,
                result.executor_version,
                result.items_processed,
                result.processing_time_ms,
                result.model_load_ms,
                result.inference_ms,
            )
        except Exception as exc:
            logger.exception("[%s] Chunk %s (%s) execution error: %s", self.node_id, chunk_id, task_type, exc)
            if self.active_chunk_id == chunk_id:
                self._clear_active_chunk()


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
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=Path(os.getenv("AGENT_STATE_DIR")) if os.getenv("AGENT_STATE_DIR") else None,
    )
    parser.add_argument("--heartbeat-interval", type=float, default=float(os.getenv("HEARTBEAT_INTERVAL_SEC", "2.0")))
    parser.add_argument("--allow-real-os-sleep", action="store_true", default=False)
    parser.add_argument("--allow-real-os-shutdown", action="store_true", default=False)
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
    policy_provider = create_directory_policy_provider(args.config)
    agent = EndpointAgent(
        node_id=args.node_id,
        controller_url=args.controller_url,
        gateway_url=args.gateway_url,
        site_id=args.site_id,
        profile=profile,
        model_cache_dir=args.model_cache,
        policy_provider=policy_provider,
        heartbeat_interval=args.heartbeat_interval,
        allow_real_os_sleep=False,
        allow_real_os_shutdown=False,
        preload_model=args.preload_model,
        offline_strict=args.offline_strict,
        control_dir=args.state_dir,
        enable_local_ipc=args.enable_local_ipc,
    )
    try:
        asyncio.run(agent.run())
    except KeyboardInterrupt:
        logger.info("[%s] Shutdown requested", args.node_id)


if __name__ == "__main__":
    main()
