"""Deterministic tests for endpoint policy matrix, schedule learning, local shutdown, local IPC reclaim & power safety."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from backend.app.config import PROJECT_ROOT
from endpoint_agent.models import (
    HardwareThresholds,
    ManagedNodePolicy,
    PresenceSnapshot,
    ScheduleForecast,
    SessionInfo,
)
from endpoint_agent.policy_provider import (
    LocalInventoryPolicyProvider,
    classify_hardware,
    evaluate_static_authorization,
    resolve_effective_group,
)
from endpoint_agent.power_provider import (
    GracefulNativeShutdownProvider,
    LocalShutdownCoordinator,
    SimulatedPowerProvider,
    create_power_provider,
    is_physical_power_hard_disabled,
)
from endpoint_agent.schedule_learner import LocalScheduleLearner, SimulatedClock
from endpoint_agent.user_control import (
    LocalUserControlIPC,
    LocalUserControlStore,
    send_local_ipc_command,
)


def _policy(
    *,
    node_id: str = "WS-TEST",
    group: str = "compute_only",
    org_role: str = "engineering",
    is_critical: bool = False,
    protection_reason: str | None = None,
    valid_delta_hours: int = 24,
) -> ManagedNodePolicy:
    return ManagedNodePolicy(
        node_id=node_id,
        site_id="SITE-A",
        display_name_he=node_id,
        policy_group=group,  # type: ignore[arg-type]
        org_role=org_role,
        is_critical=is_critical,
        protection_reason=protection_reason,
        policy_version="2026.12.v1",
        valid_until_utc=datetime.now(UTC) + timedelta(hours=valid_delta_hours),
    )


def test_hardware_classification_and_role_hardware_matrix() -> None:
    th = HardwareThresholds(weak_max_cpu_cores=4, weak_max_ram_gb=8, capable_min_cpu_cores=6, capable_min_ram_gb=16)
    assert classify_hardware(4, 8, th) == "weak"
    assert classify_hardware(6, 16, th) == "capable"
    # Intermediate hardware MUST classify as unknown (fail-closed!)
    assert classify_hardware(4, 16, th) == "unknown"
    assert classify_hardware(5, 12, th) == "unknown"

    # Protected stays inert regardless of hardware
    for hw in ("weak", "capable", "unknown"):
        dec = evaluate_static_authorization(
            policy=_policy(group="protected", org_role="critical_operations", is_critical=True),
            sessions=[],
            hardware_class=hw,  # type: ignore[arg-type]
        )
        assert dec.action == "no_action"
        assert dec.policy_group == "protected"

    # Energy-only authorizes local_shutdown ONLY on weak hardware
    assert (
        evaluate_static_authorization(
            policy=_policy(group="energy_only", org_role="office_logistics"),
            sessions=[],
            hardware_class="weak",
        ).action
        == "local_shutdown"
    )
    assert (
        evaluate_static_authorization(
            policy=_policy(group="energy_only", org_role="office_logistics"),
            sessions=[],
            hardware_class="capable",
        ).action
        == "no_action"
    )

    # Compute-only authorizes offer_compute ONLY on capable hardware
    assert (
        evaluate_static_authorization(
            policy=_policy(group="compute_only", org_role="engineering"),
            sessions=[],
            hardware_class="capable",
        ).action
        == "offer_compute"
    )
    assert (
        evaluate_static_authorization(
            policy=_policy(group="compute_only", org_role="engineering"),
            sessions=[],
            hardware_class="weak",
        ).action
        == "no_action"
    )

    # Unenrolled or expired policy -> no_action
    assert evaluate_static_authorization(policy=None, sessions=[], hardware_class="capable").action == "no_action"
    assert (
        evaluate_static_authorization(
            policy=_policy(group="compute_only", valid_delta_hours=-1),
            sessions=[],
            hardware_class="capable",
        ).reason_code
        == "POLICY_EXPIRED"
    )


def test_multi_session_strictest_protection_wins_and_inventory_groups() -> None:
    pol = _policy(group="compute_only", org_role="engineering")
    sessions = [
        SessionInfo(session_id="s1", user_pseudonym="u1", org_role="engineering", is_active=True),
        SessionInfo(session_id="s2", user_pseudonym="u2", org_role="manager", is_active=True, is_remote=True),
    ]
    eff_group, prot_reason, _ = resolve_effective_group(pol, sessions)
    assert eff_group == "protected"
    assert prot_reason is not None

    # Conflicting energy_only + compute_only sessions -> unclassified (safe no_action)
    conflict_sessions = [
        SessionInfo(session_id="s1", user_pseudonym="u1", org_role="engineering", is_active=False),
        SessionInfo(session_id="s2", user_pseudonym="u2", org_role="hr", is_active=False),
    ]
    eff2, _, _ = resolve_effective_group(pol, conflict_sessions)
    assert eff2 == "unclassified"

    # Verify two_site_inventory.json groups match exact spec (WS-07 critical + WS-08 manager protected!)
    provider = LocalInventoryPolicyProvider(PROJECT_ROOT / "config" / "two_site_inventory.json")
    ws07 = provider.get_node_policy("WS-07", "SITE-A")
    ws08 = provider.get_node_policy("WS-08", "SITE-B")
    assert ws07 is not None and ws07.policy_group == "protected" and ws07.is_critical is True
    assert ws08 is not None and ws08.policy_group == "protected" and ws08.is_critical is False


def test_schedule_learner_cold_start_dst_overnight_irregular_and_protected(tmp_path: Path) -> None:
    learner = LocalScheduleLearner(
        timezone_name="Asia/Jerusalem",
        state_path=tmp_path / "sched.json",
        min_comparable_days=3,
        end_buffer_min=30,
    )

    # 1. Protected workstations NEVER record or learn
    assert (
        learner.record_day(
            policy_group="protected",
            user_key="u-prot",
            date_iso="2026-03-22",
            weekday=6,
            start_hour=8.5,
            end_hour=17.5,
        )
        is False
    )
    f_prot = learner.forecast(
        policy_group="protected",
        user_key="u-prot",
        now_utc=datetime(2026, 3, 29, 19, 0, tzinfo=UTC),
    )
    assert f_prot.eligible_for_learning is False
    assert f_prot.source == "disabled_protected"

    # 2. Cold start (< 3 comparable days) -> observation_only unless approved_schedule supplied
    f_cold = learner.forecast(
        policy_group="energy_only",
        user_key="u-office",
        now_utc=datetime(2026, 3, 29, 19, 0, tzinfo=UTC),
    )
    assert f_cold.source == "observation_only"
    assert f_cold.after_expected_workday is False

    f_approved = learner.forecast(
        policy_group="energy_only",
        user_key="u-office",
        now_utc=datetime(2026, 3, 29, 19, 0, tzinfo=UTC),
        approved_schedule={"start_hour": 8.5, "end_hour": 17.5},
    )
    assert f_approved.source == "approved_schedule"
    assert f_approved.after_expected_workday is True

    # 3. DST transition in Asia/Jerusalem (spring forward last Friday of March 2026: Mar 27 -> UTC+3)
    for d in ("2026-03-08", "2026-03-15", "2026-03-22"):  # Sundays (weekday=6)
        assert learner.record_day(
            policy_group="energy_only",
            user_key="u-dst",
            date_iso=d,
            weekday=6,
            start_hour=8.5,
            end_hour=17.5,
        )
    # 17:30 + 30m buffer = 18:00 local. On Sunday 2026-03-29 (IDT = UTC+3), 15:30 UTC is 18:30 local -> after workday!
    f_dst = learner.forecast(
        policy_group="energy_only",
        user_key="u-dst",
        now_utc=datetime(2026, 3, 29, 15, 30, tzinfo=UTC),
    )
    assert f_dst.source == "learned"
    assert f_dst.after_expected_workday is True

    # 4. Overnight shift crossing midnight (22:00 -> 06:00)
    for d in ("2026-03-08", "2026-03-15", "2026-03-22"):
        learner.record_day(
            policy_group="energy_only",
            user_key="u-night",
            date_iso=d,
            weekday=6,
            start_hour=22.0,
            end_hour=6.0,
        )
    # Monday 03:00 IDT (00:00 UTC on 2026-03-30) is STILL inside the overnight shift!
    f_night_during = learner.forecast(
        policy_group="energy_only",
        user_key="u-night",
        now_utc=datetime(2026, 3, 30, 0, 0, tzinfo=UTC),
    )
    assert f_night_during.after_expected_workday is False

    # 5. Irregular high-variance shift -> observation_only
    for d, end_h in (("2026-03-01", 12.0), ("2026-03-08", 21.0), ("2026-03-15", 13.0), ("2026-03-22", 22.0)):
        learner.record_day(
            policy_group="energy_only",
            user_key="u-irreg",
            date_iso=d,
            weekday=6,
            start_hour=8.0,
            end_hour=end_h,
        )
    f_irreg = learner.forecast(
        policy_group="energy_only",
        user_key="u-irreg",
        now_utc=datetime(2026, 3, 29, 20, 0, tzinfo=UTC),
    )
    assert f_irreg.source == "observation_only"
    assert f_irreg.reason_code == "IRREGULAR_SCHEDULE_VARIANCE"

    # SimulatedClock advances cleanly without touching system time
    clk = SimulatedClock(datetime(2026, 3, 29, 15, 0, tzinfo=UTC))
    clk.advance(minutes=90)
    assert clk.now_utc() == datetime(2026, 3, 29, 16, 30, tzinfo=UTC)


def test_local_shutdown_countdown_cancel_snooze_inhibitors_and_physical_safety(tmp_path: Path) -> None:
    # Physical power MUST be hard-disabled in test/CI/lab environments
    hard_disabled, reason = is_physical_power_hard_disabled()
    assert hard_disabled is True
    assert reason

    prov = create_power_provider(allow_real_os_shutdown=True, standalone_enrolled=True)
    assert prov.is_simulated is True

    native = GracefulNativeShutdownProvider(allow_real_os_shutdown=True, standalone_enrolled=True)
    native_ev = native.execute_graceful_shutdown(reason_he="test")
    assert native_ev.outcome == "deferred"

    store = LocalUserControlStore(tmp_path / "controls.json")
    coord = LocalShutdownCoordinator(
        power_provider=SimulatedPowerProvider(),
        user_controls=store,
        idle_threshold_min=30,
        countdown_sec=60,
        logged_off_grace_sec=30,
    )
    pol = _policy(group="energy_only", org_role="office_logistics")
    forecast_ok = ScheduleForecast(
        eligible_for_learning=True,
        confidence_band="high",
        comparable_days=5,
        predicted_start_hour=8.5,
        predicted_end_hour=17.5,
        end_buffer_min=30,
        after_expected_workday=True,
        inside_evening_window=True,
        is_weekend_or_holiday=False,
        source="learned",
        reason_code="AFTER_LEARNED_WORKDAY",
        reason_he="ok",
    )
    t0 = datetime.now(UTC)

    # 1. Inhibitor blocks shutdown with `deferred`
    ev_inh = coord.evaluate_tick(
        policy=pol,
        policy_group="energy_only",
        hardware_class="weak",
        presence=PresenceSnapshot(presence_state="idle", idle_seconds=2400, sessions=[], unsaved_work_risk=True),
        forecast=forecast_ok,
        emergency_stop_active=False,
        policy_stale=False,
        now_utc=t0,
    )
    assert ev_inh is not None and ev_inh.outcome == "deferred" and ev_inh.reason_code == "UNSAVED_WORK_RISK"

    # 2. Clean idle -> starts countdown (`planned`)
    ev_plan = coord.evaluate_tick(
        policy=pol,
        policy_group="energy_only",
        hardware_class="weak",
        presence=PresenceSnapshot(presence_state="idle", idle_seconds=2400, sessions=[]),
        forecast=forecast_ok,
        emergency_stop_active=False,
        policy_stale=False,
        now_utc=t0,
    )
    assert ev_plan is not None and ev_plan.outcome == "planned"
    assert coord.power_state == "shutdown_pending"

    # 3. User snoozes -> cancels pending cleanly
    store.apply_snooze_shutdown(minutes=60, now=t0 + timedelta(seconds=10))
    ev_snooze = coord.evaluate_tick(
        policy=pol,
        policy_group="energy_only",
        hardware_class="weak",
        presence=PresenceSnapshot(presence_state="idle", idle_seconds=2410, sessions=[]),
        forecast=forecast_ok,
        emergency_stop_active=False,
        policy_stale=False,
        now_utc=t0 + timedelta(seconds=15),
    )
    assert ev_snooze is not None and ev_snooze.outcome == "cancelled"
    assert coord.power_state == "on"

    # 4. After snooze expires + countdown completes -> confirmed simulated_off
    t_after = t0 + timedelta(minutes=65)
    ev_plan2 = coord.evaluate_tick(
        policy=pol,
        policy_group="energy_only",
        hardware_class="weak",
        presence=PresenceSnapshot(presence_state="logged_off", idle_seconds=0, sessions=[]),
        forecast=forecast_ok,
        emergency_stop_active=False,
        policy_stale=False,
        now_utc=t_after,
    )
    assert ev_plan2 is not None and ev_plan2.outcome == "planned"
    ev_done = coord.evaluate_tick(
        policy=pol,
        policy_group="energy_only",
        hardware_class="weak",
        presence=PresenceSnapshot(presence_state="logged_off", idle_seconds=0, sessions=[]),
        forecast=forecast_ok,
        emergency_stop_active=False,
        policy_stale=False,
        now_utc=t_after + timedelta(seconds=35),
    )
    assert ev_done is not None and ev_done.outcome == "confirmed" and ev_done.simulated is True
    assert coord.power_state == "simulated_off"


@pytest.mark.asyncio
async def test_local_user_ipc_reclaim_works_offline_and_persists_cooldown(tmp_path: Path) -> None:
    store = LocalUserControlStore(tmp_path / "user_ctrl.json")
    reclaimed = {"called": False}

    async def _handler(action: str, _args: dict) -> dict:
        if action == "reclaim":
            reclaimed["called"] = True
            store.apply_reclaim(cooldown_sec=300)
            return {"ok": True, "action": "reclaim"}
        return {"ok": True, "action": action}

    ipc = LocalUserControlIPC(node_id="WS-01", control_dir=tmp_path, handler=_handler)
    await ipc.start()
    try:
        resp = await send_local_ipc_command(ipc.endpoint_info_path, "reclaim")
        assert resp["ok"] is True
        assert reclaimed["called"] is True
    finally:
        await ipc.stop()

    # Reload store (simulating agent restart) -> cooldown MUST persist!
    reloaded = LocalUserControlStore(tmp_path / "user_ctrl.json")
    blocked, code, _ = reloaded.is_compute_blocked()
    assert blocked is True
    assert code == "POST_RETURN_COOLDOWN"
