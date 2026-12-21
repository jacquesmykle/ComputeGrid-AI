"""Tests for 20-PC inventory, directory boundary, 8-check health engine, incident deduplication & persistent learner."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import PROJECT_ROOT, settings
from backend.app.engines.compute_engine import compute_engine
from backend.app.engines.health_engine import health_engine
from backend.app.models import MaintenanceIncident, Node, NodeHealthCheck
from endpoint_agent.directory_adapter import ScopedHttpDirectoryProvider, create_directory_policy_provider
from endpoint_agent.hardware_provider import HardwareInventoryProvider
from endpoint_agent.health_provider import EndpointHealthProvider
from endpoint_agent.policy_provider import LocalInventoryPolicyProvider
from endpoint_agent.power_provider import SimulatedPowerProvider
from endpoint_agent.presence_provider import DockerDeterministicPresenceProvider
from endpoint_agent.schedule_learner import LocalScheduleLearner
from scripts.validate_inventory import validate_all

INV_PATH = PROJECT_ROOT / "config" / "two_site_inventory.json"


def test_20pc_inventory_and_compose_parity() -> None:
    validate_all()


def test_directory_adapter_boundary_and_fail_closed_http_provider() -> None:
    # Default creates LocalInventoryPolicyProvider with directory context populated
    prov = create_directory_policy_provider(INV_PATH)
    assert isinstance(prov, LocalInventoryPolicyProvider)
    ws07 = prov.get_node_policy("WS-07", "SITE-A")
    assert ws07 is not None
    assert ws07.policy_group == "protected"
    assert ws07.directory_context is not None
    assert ws07.directory_context.ou.startswith("OU=")

    ws15 = prov.get_node_policy("WS-15", "SITE-A")
    assert ws15 is not None
    assert ws15.initial_cohort == "faulty"
    assert ws15.initial_fault is not None
    assert ws15.initial_fault["check_name"] == "cpu_health"

    # Unreachable HTTP directory provider MUST fail closed (return None, never self-authorize!)
    http_prov = ScopedHttpDirectoryProvider(base_url="http://127.0.0.1:19998", bearer_token="tok", timeout_sec=0.3)
    assert http_prov.get_node_policy("WS-01", "SITE-A") is None


def test_eight_health_checks_fault_lifecycle_and_protected_zero_touch(tmp_path: Path) -> None:
    prov = LocalInventoryPolicyProvider(INV_PATH)
    pol_ws15 = prov.get_node_policy("WS-15", "SITE-A")
    pol_ws07 = prov.get_node_policy("WS-07", "SITE-A")
    assert pol_ws15 is not None and pol_ws07 is not None

    hw_prov = HardwareInventoryProvider(
        profile={
            "node_id": "WS-15",
            "cpu_cores": 12,
            "ram_gb": 32,
            "enforceable_cpu_cores": 4.0,
            "enforceable_ram_gb": 4.0,
            "scratch_free_gb": 24.0,
            "network_speed_mbps": 1000.0,
        }
    )
    pres_prov = DockerDeterministicPresenceProvider(initial_presence="idle", initial_idle_seconds=2400.0)
    hp = EndpointHealthProvider(node_id="WS-15", model_cache_dir=tmp_path, initial_fault=pol_ws15.initial_fault)
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)

    # Initial evaluation -> 8 checks present, cpu_health fails due to thermal fault!
    hw_prov.set_simulated_conditions(temperature_c=96.0)
    rep1 = hp.evaluate(
        policy=pol_ws15,
        hw=hw_prov.sample(),
        presence=pres_prov.sample(),
        connection_state="connected",
        is_executing=False,
        is_protected=False,
        supported_executors=["rag_embeddings", "text_classification"],
        now_utc=now,
    )
    assert len(rep1.checks) == 8
    check_names = {c.check_name for c in rep1.checks}
    assert check_names == {
        "cpu_health",
        "memory_health",
        "disk_health",
        "network_health",
        "os_health",
        "gpu_health",
        "security_compliance",
        "agent_health",
    }
    assert rep1.overall_status == "unhealthy"
    gpu_chk = next(c for c in rep1.checks if c.check_name == "gpu_health")
    assert gpu_chk.status == "not_applicable"  # CPU-only lab -> 0 verified GPUs

    # Clearing fault without retest does NOT alter last cached report until fresh retest runs!
    cleared = hp.clear_fault("cpu_health")
    assert cleared == ["cpu_health"]
    hw_prov.set_simulated_conditions(clear_temperature=True)
    rep2 = hp.evaluate(
        policy=pol_ws15,
        hw=hw_prov.sample(),
        presence=pres_prov.sample(),
        connection_state="connected",
        is_executing=False,
        is_protected=False,
        supported_executors=["rag_embeddings", "text_classification"],
        now_utc=now + timedelta(seconds=5),
        is_retest=True,
    )
    assert rep2.overall_status == "healthy"
    assert rep2.is_retest_result is True

    # Protected workstation WS-07 stays zero-touch (minimal security compliance pass, other 7 probes not_applicable)
    hp_prot = EndpointHealthProvider(node_id="WS-07", model_cache_dir=tmp_path, is_protected=True)
    rep_prot = hp_prot.evaluate(
        policy=pol_ws07,
        hw=hw_prov.sample(is_protected=True),
        presence=DockerDeterministicPresenceProvider(initial_presence="active", initial_idle_seconds=0.0).sample(),
        connection_state="connected",
        is_executing=False,
        is_protected=True,
        supported_executors=[],
        now_utc=now,
    )
    assert rep_prot.overall_status == "healthy"
    for c in rep_prot.checks:
        if c.check_name == "security_compliance":
            assert c.status == "pass"
        else:
            assert c.status == "not_applicable"


def test_persistent_learner_separates_observed_vs_seeded_and_simulated_power_modes(tmp_path: Path) -> None:
    state_file = tmp_path / "learner.json"
    learner = LocalScheduleLearner(state_path=state_file)
    now = datetime(2026, 12, 21, 10, 0, tzinfo=UTC)

    # Protected group ALWAYS returns insufficient & stores nothing
    f_prot = learner.forecast(policy_group="protected", user_key="u1", now_utc=now)
    assert f_prot.confidence_band == "insufficient"

    # Seed synthetic history, then observe real transitions — keep separate!
    learner.seed_synthetic_history(
        policy_group="compute_only",
        user_key="u_test",
        workdays=[6, 0, 1, 2, 3],
        start_hour=8.5,
        end_hour=17.5,
        reference_utc=now,
    )
    learner.observe_presence_transition(
        policy_group="compute_only",
        user_key="u_test",
        presence_state="active",
        cpu_percent=30.0,
        now_utc=now,
    )
    learner.observe_presence_transition(
        policy_group="compute_only",
        user_key="u_test",
        presence_state="idle",
        cpu_percent=5.0,
        now_utc=now + timedelta(hours=1),
    )
    assert state_file.exists()

    # Reload from disk and verify persistence & separation!
    reloaded = LocalScheduleLearner(state_path=state_file)
    assert len(reloaded._observed_records) >= 1
    assert all(not r.is_seeded for r in reloaded._observed_records)
    assert len(reloaded._seeded_records) >= 10
    assert all(r.is_seeded for r in reloaded._seeded_records)
    fc = reloaded.forecast(policy_group="compute_only", user_key="u_test", now_utc=now + timedelta(hours=10))
    assert fc.expected_idle_horizon_hours is not None

    # Distinct simulated_sleep vs simulated_off in SimulatedPowerProvider
    pp = SimulatedPowerProvider()
    assert pp.is_simulated is True
    ev_sleep = pp.execute_graceful_shutdown(reason_he="test", target_mode="sleep")
    assert ev_sleep.outcome == "confirmed" and ev_sleep.target_mode == "sleep" and pp.simulated_mode == "sleep"
    ev_off = pp.execute_graceful_shutdown(reason_he="test", target_mode="off")
    assert ev_off.outcome == "confirmed" and ev_off.target_mode == "off" and pp.simulated_mode == "off"


@pytest.mark.asyncio
async def test_health_engine_deduplication_ack_no_bypass_and_multi_fault_single_node_potential(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "deployment_topology", "two_site_demo")
    await compute_engine.seed_lab_nodes(db_session, force_reset=True)

    ws15 = await db_session.get(Node, "WS-15")
    assert ws15 is not None
    ws15.connected = True
    ws15.connection_state = "connected"
    ws15.operational_state = "unhealthy"
    await db_session.commit()

    # Ingest 2 faults on the SAME node WS-15 TWICE -> incidents MUST deduplicate (2 rows, NOT 4!)
    # AND recoverable CPU cores MUST count WS-15 ONCE (not 2x!)
    report_2faults = {
        "overall_status": "unhealthy",
        "active_fault_codes": ["THERMAL_FAILURE", "LOW_SCRATCH_SPACE"],
        "is_retest_result": False,
        "checks": [
            {
                "check_name": "cpu_health",
                "status": "fail",
                "severity": "high",
                "reason_code": "THERMAL_FAILURE",
                "reason_he": "חריגת טמפרטורה",
                "evidence_source": "simulated_sensor",
                "safe_remediation_he": "בדוק קירור",
            },
            {
                "check_name": "disk_health",
                "status": "fail",
                "severity": "medium",
                "reason_code": "LOW_SCRATCH_SPACE",
                "reason_he": "שטח דיסק נמוך",
                "evidence_source": "simulated_disk",
                "safe_remediation_he": "נקה תיקיית Scratch",
            },
        ],
    }
    await health_engine.ingest_health_report(db_session, ws15, report_2faults)
    await health_engine.ingest_health_report(db_session, ws15, report_2faults)
    await db_session.commit()

    incs = list(
        (await db_session.execute(select(MaintenanceIncident).where(MaintenanceIncident.node_id == "WS-15")))
        .scalars()
        .all()
    )
    assert len(incs) == 2
    assert all(i.occurrence_count == 2 for i in incs)

    # Acknowledge incident -> status becomes acknowledged, health remains UNHEALTHY, offer remains False!
    ack = await health_engine.acknowledge_incident(
        db_session,
        incident_id=incs[0].incident_id,
        actor="operator",
        actor_role="operator",
        note_he='נבדק ע"י טכנאי',
    )
    assert ack is not None and ack["status"] == "acknowledged"
    await db_session.refresh(ws15)
    assert ws15.health_status == "unhealthy"
    assert ws15.offer_active is False

    # Verify fleet summary counts WS-15 ONCE in lost potential despite 2 open incidents on WS-15!
    summary = await health_engine.get_fleet_summary(db_session, site_id="SITE-A")
    assert summary["potential"]["faulty_compute_nodes_count"] == 1
    assert summary["potential"]["lost_potential_cpu_cores"] == round(ws15.enforceable_cpu_cores, 2)

    # Now ingest confirmed passing retest -> both incidents auto-resolve & restored potential increases!
    pass_report = {
        "overall_status": "healthy",
        "active_fault_codes": [],
        "is_retest_result": True,
        "checks": [
            {
                "check_name": "cpu_health",
                "status": "pass",
                "severity": "info",
                "reason_code": "OK",
                "reason_he": "תקין",
            },
            {
                "check_name": "disk_health",
                "status": "pass",
                "severity": "info",
                "reason_code": "OK",
                "reason_he": "תקין",
            },
        ],
    }
    ws15.operational_state = "compute_ready"
    await health_engine.ingest_health_report(db_session, ws15, pass_report)
    await db_session.commit()

    summary2 = await health_engine.get_fleet_summary(db_session, site_id="SITE-A")
    assert summary2["potential"]["faulty_compute_nodes_count"] == 0
    assert "WS-15" in summary2["potential"]["restored_nodes"]
    assert summary2["potential"]["restored_potential_cpu_cores"] == round(ws15.enforceable_cpu_cores, 2)

    checks_rows = list(
        (await db_session.execute(select(NodeHealthCheck).where(NodeHealthCheck.node_id == "WS-15"))).scalars().all()
    )
    assert len(checks_rows) == 2
    assert all(c.status == "pass" for c in checks_rows)
