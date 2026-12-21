"""SQLAlchemy 2.0 ORM models for ComputeGrid AI (two-site, health/potential, multi-workload & Server Agent)."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.database import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


class SchemaMigration(Base):
    __tablename__ = "schema_migrations"

    version: Mapped[str] = mapped_column(String(64), primary_key=True)
    description: Mapped[str] = mapped_column(String(256), nullable=False)
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class Site(Base):
    __tablename__ = "sites"

    site_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    display_name_he: Mapped[str] = mapped_column(String(128), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="Asia/Jerusalem")
    gateway_connected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    gateway_last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    gateway_protocol_version: Mapped[str | None] = mapped_column(String(16), nullable=True)
    gateway_boot_session_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_gateway_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_power_watts: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_bandwidth_mbps: Mapped[float] = mapped_column(Float, nullable=False, default=200.0)
    link_cost_score: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="disconnected")
    outage_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reconnect_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    lab_partitioned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    lab_partition_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lab_partition_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    gateway_metrics_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class Node(Base):
    __tablename__ = "nodes"

    node_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    site_id: Mapped[str] = mapped_column(String(32), nullable=False, default="SITE-LOCAL", index=True)
    display_name_he: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="available")
    initial_state: Mapped[str] = mapped_column(String(32), nullable=False, default="available")

    # Separated endpoint-owned policy & runtime state axes
    policy_group: Mapped[str] = mapped_column(String(32), nullable=False, default="unclassified")
    org_role: Mapped[str] = mapped_column(String(64), nullable=False, default="unknown")
    hardware_class: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    performance_tier: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    initial_cohort: Mapped[str] = mapped_column(String(32), nullable=False, default="unclassified")
    operational_state: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    energy_saving_substate: Mapped[str] = mapped_column(String(32), nullable=False, default="none")
    presence_state: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    connection_state: Mapped[str] = mapped_column(String(32), nullable=False, default="disconnected")
    power_state: Mapped[str] = mapped_column(String(32), nullable=False, default="on")
    execution_state: Mapped[str] = mapped_column(String(32), nullable=False, default="idle")
    protection_reason: Mapped[str | None] = mapped_column(String(128), nullable=True)
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False, default="legacy-lab-v1")
    boot_session_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Health, directory & compliance metadata (migration 003)
    health_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    health_summary_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    hardware_inventory_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    directory_context_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    data_clearance: Mapped[str] = mapped_column(String(32), nullable=False, default="internal")
    scratch_free_gb: Mapped[float] = mapped_column(Float, nullable=False, default=10.0)
    network_speed_mbps: Mapped[float] = mapped_column(Float, nullable=False, default=100.0)
    supported_executors_json: Mapped[str] = mapped_column(Text, nullable=False, default='["rag_embeddings"]')
    active_faults_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_retest_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Hardware profile vs enforceable & offered capacity
    cpu_cores: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    ram_gb: Mapped[int] = mapped_column(Integer, nullable=False, default=16)
    enforceable_cpu_cores: Mapped[float] = mapped_column(Float, nullable=False, default=2.0)
    enforceable_ram_gb: Mapped[float] = mapped_column(Float, nullable=False, default=4.0)
    gpu_profile: Mapped[str | None] = mapped_column(String(128), nullable=True)
    modeled_gpu_label: Mapped[str | None] = mapped_column(String(160), nullable=True)
    verified_gpu_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    telemetry_source: Mapped[str] = mapped_column(String(32), nullable=False, default="fixture_modeled")

    # Active local compute offer
    offer_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    offer_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    offer_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    offered_cpu_cores: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    offered_ram_gb: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Local schedule forecast & decision explanation
    schedule_confidence_band: Mapped[str] = mapped_column(String(32), nullable=False, default="insufficient")
    forecast_window_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    local_override_state: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_decision_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_decision_reason_he: Mapped[str | None] = mapped_column(Text, nullable=True)
    shutdown_warning_he: Mapped[str | None] = mapped_column(Text, nullable=True)

    idle_watts: Mapped[float] = mapped_column(Float, nullable=False, default=35.0)
    load_watts: Mapped[float] = mapped_column(Float, nullable=False, default=95.0)
    sleep_watts: Mapped[float] = mapped_column(Float, nullable=False, default=4.0)
    off_watts: Mapped[float] = mapped_column(Float, nullable=False, default=2.0)

    efficiency_tier: Mapped[str] = mapped_column(String(64), nullable=False, default="Standard")
    estimated_docs_per_sec: Mapped[float] = mapped_column(Float, nullable=False, default=8.0)
    efficiency_docs_per_wh: Mapped[float] = mapped_column(Float, nullable=False, default=250.0)
    is_critical: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    power_mode_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # Live telemetry
    cpu_percent: Mapped[float] = mapped_column(Float, nullable=False, default=8.0)
    ram_percent: Mapped[float] = mapped_column(Float, nullable=False, default=24.0)
    estimated_watts: Mapped[float] = mapped_column(Float, nullable=False, default=35.0)
    temperature_c: Mapped[float] = mapped_column(Float, nullable=False, default=38.0)
    active_chunk_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    active_job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Cumulative stats
    total_docs_processed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_energy_wh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    measured_docs_per_sec: Mapped[float | None] = mapped_column(Float, nullable=True)

    connected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class NodeHealthCheck(Base):
    """Latest per-node per-check non-invasive health check result (8 checks per node)."""

    __tablename__ = "node_health_checks"
    __table_args__ = (UniqueConstraint("node_id", "check_name", name="uq_node_health_check"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    node_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    site_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    check_name: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="unknown"
    )  # pass|fail|unknown|not_applicable
    severity: Mapped[str] = mapped_column(String(32), nullable=False, default="info")  # info|low|medium|high|critical
    reason_code: Mapped[str] = mapped_column(String(64), nullable=False, default="CHECK_PENDING")
    reason_he: Mapped[str] = mapped_column(Text, nullable=False, default="")
    evidence_source: Mapped[str] = mapped_column(String(64), nullable=False, default="agent_probe")
    safe_remediation_he: Mapped[str | None] = mapped_column(Text, nullable=True)
    metrics_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class MaintenanceIncident(Base):
    """Persistent deduplicated maintenance incident tracked by the Health & Potential Engine."""

    __tablename__ = "maintenance_incidents"

    incident_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    node_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    site_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    check_name: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    reason_code: Mapped[str] = mapped_column(String(64), nullable=False)
    reason_he: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(String(32), nullable=False, default="high")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="open", index=True)
    # open | acknowledged | retesting | resolved
    priority_score: Mapped[float] = mapped_column(Float, nullable=False, default=50.0)
    recommended_action_he: Mapped[str] = mapped_column(Text, nullable=False, default="")
    recoverable_cpu_cores: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    recoverable_ram_gb: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    occurrence_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    first_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    last_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    acknowledged_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_note_he: Mapped[str | None] = mapped_column(Text, nullable=True)


class LabCommandRequest(Base):
    """Agent-confirmed request tracking for lab injections (requested|accepted|applied|rejected|timed_out)."""

    __tablename__ = "lab_command_requests"

    request_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    site_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    target_node_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    command_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="requested", index=True)
    actor: Mapped[str] = mapped_column(String(64), nullable=False, default="operator")
    reason_he: Mapped[str | None] = mapped_column(Text, nullable=True)
    response_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class ComputeOffer(Base):
    __tablename__ = "compute_offers"

    offer_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    site_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    node_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False)
    cpu_cores: Mapped[float] = mapped_column(Float, nullable=False)
    ram_gb: Mapped[float] = mapped_column(Float, nullable=False)
    verified_gpu_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active", index=True)
    reserved_by_attempt_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    withdrawal_reason: Mapped[str | None] = mapped_column(String(128), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    goal_text_he: Mapped[str] = mapped_column(Text, nullable=False, default="")
    task_type: Mapped[str] = mapped_column(String(64), nullable=False, default="rag_embeddings")
    executor_version: Mapped[str] = mapped_column(String(32), nullable=False, default="v2.0")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    priority: Mapped[str] = mapped_column(String(32), nullable=False, default="normal")

    total_docs: Mapped[int] = mapped_column(Integer, nullable=False, default=500)
    completed_docs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_chunks: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed_chunks: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    deadline_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=90)
    power_cap_watts: Mapped[float | None] = mapped_column(Float, nullable=True)
    assigned_node_ids_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    explicit_node_ids_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")

    # Two-site placement, clearance, resource requirements & Server Agent linkage
    allowed_sites_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    selected_sites_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    data_locality_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="any_eligible_site")
    data_label: Mapped[str] = mapped_column(String(32), nullable=False, default="internal")
    source_agent_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    external_job_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    demand_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    required_cpu_cores: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    required_ram_gb: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    required_gpu_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    required_scratch_gb: Mapped[float] = mapped_column(Float, nullable=False, default=0.1)
    required_bandwidth_mbps: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    unit_label: Mapped[str] = mapped_column(String(32), nullable=False, default="docs")
    input_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    result_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    retention_policy: Mapped[str] = mapped_column(String(64), nullable=False, default="delete_after_ack")

    waiting_reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    waiting_reason_he: Mapped[str | None] = mapped_column(Text, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    repeated_docs_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    transfer_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    accounting_version: Mapped[str] = mapped_column(String(32), nullable=False, default="v2")
    scenario_snapshot_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    disruptions_handled: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    preemptions_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_preemption_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    human_interventions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    energy_consumed_wh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    baseline_energy_wh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    energy_saved_wh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    cost_ils: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    savings_ils: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    throughput_docs_per_sec: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    planner_mode: Mapped[str] = mapped_column(String(64), nullable=False, default="deterministic_fallback")

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Chunk(Base):
    __tablename__ = "chunks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    job_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    doc_start_idx: Mapped[int] = mapped_column(Integer, nullable=False)
    doc_end_idx: Mapped[int] = mapped_column(Integer, nullable=False)
    doc_count: Mapped[int] = mapped_column(Integer, nullable=False)
    completed_docs_in_chunk: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    committed_doc_ids_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    item_ids_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")

    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    assigned_node_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    assigned_site_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    current_attempt_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reconcile_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    input_released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    input_version: Mapped[str] = mapped_column(String(32), nullable=False, default="v1")

    embedding_dim: Mapped[int] = mapped_column(Integer, nullable=False, default=384)
    avg_vector_norm: Mapped[float | None] = mapped_column(Float, nullable=True)
    processing_time_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    energy_wh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    preemption_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ChunkAttempt(Base):
    __tablename__ = "chunk_attempts"

    attempt_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    job_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chunk_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("chunks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    site_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    node_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    lease_id: Mapped[str] = mapped_column(String(64), nullable=False)
    offer_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="dispatched", index=True)
    docs_assigned: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    docs_committed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    docs_repeated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ack_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    model_load_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    inference_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    end_to_end_stop_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    cold_start: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cancel_reason: Mapped[str | None] = mapped_column(String(128), nullable=True)
    energy_wh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ack_deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    acked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DocumentResult(Base):
    """Durable, idempotent per-document embedding output record (unique per job_id + doc_id)."""

    __tablename__ = "document_results"
    __table_args__ = (UniqueConstraint("job_id", "doc_id", name="uq_doc_result_job_doc"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    result_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True, index=True)
    job_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chunk_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("chunks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    doc_id: Mapped[str] = mapped_column(String(64), nullable=False)
    attempt_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    site_id: Mapped[str] = mapped_column(String(32), nullable=False, default="SITE-LOCAL")
    node_id: Mapped[str] = mapped_column(String(32), nullable=False)
    embedding_dim: Mapped[int] = mapped_column(Integer, nullable=False, default=384)
    vector_norm: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    vector_checksum: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class WorkloadDemand(Base):
    """Versioned compute demand submitted by an authenticated application-side Server Agent."""

    __tablename__ = "workload_demands"

    demand_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True, index=True)
    source_agent_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    source_app_id: Mapped[str] = mapped_column(String(64), nullable=False)
    external_job_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    job_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    task_type: Mapped[str] = mapped_column(String(64), nullable=False)
    executor_version: Mapped[str] = mapped_column(String(32), nullable=False, default="v1.0")
    input_version: Mapped[str] = mapped_column(String(32), nullable=False, default="v1")
    input_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    item_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unit_label: Mapped[str] = mapped_column(String(32), nullable=False, default="items")
    data_label: Mapped[str] = mapped_column(String(32), nullable=False, default="internal")
    permitted_sites_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    required_cpu_cores: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    required_ram_gb: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    required_gpu_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    required_scratch_gb: Mapped[float] = mapped_column(Float, nullable=False, default=0.1)
    required_bandwidth_mbps: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    retention_policy: Mapped[str] = mapped_column(String(64), nullable=False, default="delete_after_ack")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="submitted", index=True)
    rejection_reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rejection_reason_he: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class WorkloadInput(Base):
    """Job-scoped input item uploaded by a Server Agent or v2 client (separate from legacy synthetic_docs.json)."""

    __tablename__ = "workload_inputs"
    __table_args__ = (UniqueConstraint("job_id", "item_id", name="uq_workload_input_job_item"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    demand_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    item_index: Mapped[int] = mapped_column(Integer, nullable=False)
    item_id: Mapped[str] = mapped_column(String(128), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    input_digest: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    input_version: Mapped[str] = mapped_column(String(32), nullable=False, default="v1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class WorkloadOutput(Base):
    """Durable, idempotent typed per-item output record across all approved workload families."""

    __tablename__ = "workload_outputs"
    __table_args__ = (UniqueConstraint("job_id", "item_id", name="uq_workload_output_job_item"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    result_key: Mapped[str] = mapped_column(String(196), nullable=False, unique=True, index=True)
    job_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chunk_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("chunks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    item_id: Mapped[str] = mapped_column(String(128), nullable=False)
    task_type: Mapped[str] = mapped_column(String(64), nullable=False)
    executor_version: Mapped[str] = mapped_column(String(32), nullable=False, default="v1.0")
    attempt_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    site_id: Mapped[str] = mapped_column(String(32), nullable=False, default="SITE-LOCAL")
    node_id: Mapped[str] = mapped_column(String(32), nullable=False)
    output_digest: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    output_json: Mapped[str] = mapped_column(Text, nullable=False)
    storage_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class ServerAgentHeartbeat(Base):
    """Latest health & source-application queue telemetry from an authenticated Server Agent."""

    __tablename__ = "server_agent_heartbeats"

    agent_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_app_id: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="online")
    source_cpu_percent: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    source_ram_percent: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    verified_gpu_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    queue_depth: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    oldest_wait_sec: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    meta_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class AgentLog(Base):
    __tablename__ = "agent_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    job_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    site_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    node_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    actor: Mapped[str] = mapped_column(String(64), nullable=False, default="ai_orchestrator")
    actor_role: Mapped[str] = mapped_column(String(32), nullable=False, default="system")
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    observation_he: Mapped[str] = mapped_column(Text, nullable=False)
    reasoning_he: Mapped[str] = mapped_column(Text, nullable=False)
    decision_he: Mapped[str] = mapped_column(Text, nullable=False)
    tool_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tool_args_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    policy_verdict: Mapped[str] = mapped_column(String(32), nullable=False, default="info")
    outcome_he: Mapped[str] = mapped_column(Text, nullable=False, default="")
    plan_changed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    planner_mode: Mapped[str] = mapped_column(String(64), nullable=False, default="deterministic_fallback")


class PolicyAudit(Base):
    __tablename__ = "policy_audits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    actor: Mapped[str] = mapped_column(String(64), nullable=False, default="ai_orchestrator")
    actor_role: Mapped[str] = mapped_column(String(32), nullable=False, default="system")
    site_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    job_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target_node_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    verdict: Mapped[str] = mapped_column(String(32), nullable=False)  # approved | blocked
    rule_name: Mapped[str] = mapped_column(String(64), nullable=False)
    reason_he: Mapped[str] = mapped_column(Text, nullable=False)
    context_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class EnergySnapshot(Base):
    __tablename__ = "energy_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    site_id: Mapped[str] = mapped_column(String(32), nullable=False, default="ALL", index=True)
    actual_watts: Mapped[float] = mapped_column(Float, nullable=False)
    baseline_watts: Mapped[float] = mapped_column(Float, nullable=False)
    active_nodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    processing_nodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    available_nodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    user_active_nodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sleep_nodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    offline_nodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    protected_nodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    coverage_pct: Mapped[float] = mapped_column(Float, nullable=False, default=100.0)
    unknown_nodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cumulative_kwh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    cumulative_saved_kwh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    cumulative_savings_ils: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="modeled_from_live_state")


class EnergyInterval(Base):
    """Persistent interval-based energy accounting with interval-locked tariffs and outage coverage."""

    __tablename__ = "energy_intervals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    site_id: Mapped[str] = mapped_column(String(32), nullable=False, default="ALL", index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    duration_sec: Mapped[float] = mapped_column(Float, nullable=False)
    tariff_ils_per_kwh: Mapped[float] = mapped_column(Float, nullable=False)
    managed_watts: Mapped[float] = mapped_column(Float, nullable=False)
    baseline_watts: Mapped[float] = mapped_column(Float, nullable=False)
    shutdown_saved_kwh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    displaced_server_kwh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    extra_compute_kwh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    incremental_infra_kwh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    net_saved_kwh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    net_electricity_ils: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    coverage_pct: Mapped[float] = mapped_column(Float, nullable=False, default=100.0)
    unknown_nodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="modeled_from_live_state")


class OutboxEvent(Base):
    """Transactional outbox on Master for reliable gateway dispatch & restart reconciliation."""

    __tablename__ = "outbox_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    topic: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    site_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    node_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ScenarioSnapshot(Base):
    __tablename__ = "scenario_snapshots"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False, default="v2")
    job_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    site_scope: Mapped[str] = mapped_column(String(32), nullable=False, default="ALL")
    inputs_json: Mapped[str] = mapped_column(Text, nullable=False)
    outputs_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class BenchmarkRun(Base):
    __tablename__ = "benchmark_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    doc_count: Mapped[int] = mapped_column(Integer, nullable=False, default=500)
    deadline_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=90)
    tariff_ils: Mapped[float] = mapped_column(Float, nullable=False, default=0.62)
    results_json: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="modeled_comparison")


class SystemPolicyState(Base):
    __tablename__ = "system_policy_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    kill_switch_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    kill_switch_latched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    kill_switch_latched_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    emergency_stop_acks_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    lab_epoch: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False, default="2026.12.v2")
    max_cpu_percent: Mapped[float] = mapped_column(Float, nullable=False, default=80.0)
    max_cluster_power_watts: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_concurrent_chunks_per_node: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    tariff_ils_per_kwh: Mapped[float] = mapped_column(Float, nullable=False, default=0.62)
    allow_real_os_sleep: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    allow_real_os_shutdown: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
