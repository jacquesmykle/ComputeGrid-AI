"""Pydantic v2 request, response, auth, two-site, and repaired v2 financial schemas for ComputeGrid AI."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

NodeStatus = Literal["available", "processing", "user_active", "sleep", "offline", "error"]
PolicyGroup = Literal["protected", "energy_only", "compute_only", "unclassified"]
HardwareClass = Literal["weak", "capable", "unknown"]
JobStatus = Literal["queued", "running", "completed", "cancelled", "failed"]
JobPriority = Literal["low", "normal", "high", "critical"]
UserRole = Literal["viewer", "operator", "admin"]


# ============================================================================
# Authentication & RBAC Schemas
# ============================================================================


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class AuthUserOut(BaseModel):
    username: str
    role: UserRole
    auth_mode: str
    lab_injectors_enabled: bool


class LoginResponse(BaseModel):
    ok: bool = True
    access_token: str
    token_type: str = "bearer"  # noqa: S105
    expires_at: int
    user: AuthUserOut


# ============================================================================
# Sites & Offers
# ============================================================================


class SiteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    site_id: str
    display_name_he: str
    timezone: str
    gateway_connected: bool
    gateway_last_seen_at: datetime | None
    gateway_protocol_version: str | None
    max_power_watts: float | None
    max_bandwidth_mbps: float
    link_cost_score: float
    status: str
    outage_count: int
    reconnect_count: int
    updated_at: datetime


class ComputeOfferOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    offer_id: str
    site_id: str
    node_id: str
    policy_version: str
    cpu_cores: float
    ram_gb: float
    verified_gpu_count: int
    status: str
    reserved_by_attempt_id: str | None
    withdrawal_reason: str | None
    expires_at: datetime
    created_at: datetime


# ============================================================================
# Nodes & Endpoint Telemetry
# ============================================================================


class NodeRegisterRequest(BaseModel):
    node_id: str
    site_id: str | None = None
    boot_session_id: str | None = None
    protocol_version: str = "2.0"
    display_name_he: str | None = None
    cpu_cores: int | None = None
    ram_gb: int | None = None
    enforceable_cpu_cores: float | None = None
    enforceable_ram_gb: float | None = None
    gpu_profile: str | None = None
    modeled_gpu_label: str | None = None
    verified_gpu_count: int = 0
    idle_watts: float | None = None
    load_watts: float | None = None
    sleep_watts: float | None = None
    off_watts: float | None = None
    efficiency_tier: str | None = None
    is_critical: bool | None = None
    policy_group: str | None = None
    hardware_class: str | None = None
    protection_reason: str | None = None
    policy_version: str | None = None
    initial_state: NodeStatus | None = None
    power_mode_simulated: bool = True


class NodeHeartbeatRequest(BaseModel):
    cpu_percent: float = Field(ge=0.0, le=100.0)
    ram_percent: float = Field(ge=0.0, le=100.0)
    temperature_c: float = Field(default=38.0)
    status: NodeStatus | None = None
    site_id: str | None = None
    boot_session_id: str | None = None
    seq: int | None = None
    policy_version: str | None = None
    policy_group: str | None = None
    protection_reason: str | None = None
    hardware_class: str | None = None
    presence_state: str | None = None
    connection_state: str | None = None
    power_state: str | None = None
    execution_state: str | None = None
    enforceable_cpu_cores: float | None = None
    enforceable_ram_gb: float | None = None
    verified_gpu_count: int | None = None
    modeled_gpu_label: str | None = None
    telemetry_source: str | None = None
    active_chunk_id: str | None = None
    offer: dict[str, Any] | None = None
    local_decision: dict[str, Any] | None = None
    schedule_confidence_band: str | None = None
    forecast_window: dict[str, Any] | None = None
    shutdown_warning_he: str | None = None
    local_override_state: str | None = None
    power_mode_simulated: bool = True
    host_cpu_percent: float | None = None


class NodePowerRequest(BaseModel):
    target_state: Literal["sleep", "wake", "available"]
    reason: str = "בקשה ידנית מלוח הבקרה"


class NodeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    node_id: str
    site_id: str
    display_name_he: str
    status: str
    initial_state: str
    policy_group: str
    org_role: str
    hardware_class: str
    presence_state: str
    connection_state: str
    power_state: str
    execution_state: str
    protection_reason: str | None
    policy_version: str
    cpu_cores: int
    ram_gb: int
    enforceable_cpu_cores: float
    enforceable_ram_gb: float
    gpu_profile: str | None
    modeled_gpu_label: str | None
    verified_gpu_count: int
    telemetry_source: str
    offer_active: bool
    offer_id: str | None
    offer_expires_at: datetime | None
    offered_cpu_cores: float
    offered_ram_gb: float
    schedule_confidence_band: str
    forecast_window: dict[str, Any] | None = None
    local_override_state: str | None
    last_decision_code: str | None
    last_decision_reason_he: str | None
    shutdown_warning_he: str | None
    idle_watts: float
    load_watts: float
    sleep_watts: float
    off_watts: float
    efficiency_tier: str
    estimated_docs_per_sec: float
    efficiency_docs_per_wh: float
    is_critical: bool
    power_mode_simulated: bool
    cpu_percent: float
    ram_percent: float
    estimated_watts: float
    temperature_c: float
    active_chunk_id: str | None
    active_job_id: str | None
    total_docs_processed: int
    total_energy_wh: float
    measured_docs_per_sec: float | None
    connected: bool
    last_heartbeat_at: datetime | None
    updated_at: datetime


# ============================================================================
# Jobs, Chunks, Attempts & Per-Document Results
# ============================================================================


class ChunkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    job_id: str
    chunk_index: int
    doc_start_idx: int
    doc_end_idx: int
    doc_count: int
    completed_docs_in_chunk: int
    status: str
    assigned_node_id: str | None
    assigned_site_id: str | None
    current_attempt_id: str | None
    embedding_dim: int
    avg_vector_norm: float | None
    processing_time_ms: float | None
    energy_wh: float
    preemption_latency_ms: float | None
    attempts: int
    error_message: str | None
    assigned_at: datetime | None
    completed_at: datetime | None


class DocumentEmbeddingPayload(BaseModel):
    doc_id: str
    embedding_dim: int = 384
    vector_norm: float = 1.0
    vector_checksum: str = ""
    vector: list[float]


class ChunkAckRequest(BaseModel):
    node_id: str
    site_id: str | None = None
    attempt_id: str | None = None
    lease_id: str | None = None
    accepted: bool = True
    reason_code: str | None = None
    reason_he: str | None = None


class ChunkCompleteRequest(BaseModel):
    node_id: str
    site_id: str | None = None
    attempt_id: str | None = None
    lease_id: str | None = None
    docs_processed: int
    embedding_dim: int = 384
    avg_vector_norm: float = 1.0
    processing_time_ms: float
    model_load_ms: float = 0.0
    inference_ms: float = 0.0
    cold_start: bool = False
    vector_checksum: str | None = None
    doc_outputs: list[DocumentEmbeddingPayload] = Field(default_factory=list)


class ChunkPreemptedRequest(BaseModel):
    node_id: str
    site_id: str | None = None
    attempt_id: str | None = None
    lease_id: str | None = None
    docs_completed_before_preempt: int = 0
    preemption_latency_ms: float = 0.0
    model_load_ms: float = 0.0
    inference_ms: float = 0.0
    cold_start: bool = False
    reason: str = "LOCAL_STOP"
    doc_outputs: list[DocumentEmbeddingPayload] = Field(default_factory=list)


class JobCreateRequest(BaseModel):
    title: str = "עיבוד מסמכים ויצירת Embeddings"
    goal_text_he: str = ""
    task_type: str = "rag_embeddings"
    doc_count: int = Field(default=500, ge=1, le=2000)
    node_ids: list[str] | None = None
    allowed_sites: list[str] | None = None
    deadline_sec: int = Field(default=90, ge=10, le=3600)
    priority: JobPriority = "normal"
    power_cap_watts: float | None = None


class JobPriorityUpdateRequest(BaseModel):
    priority: JobPriority


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    goal_text_he: str
    task_type: str
    status: str
    priority: str
    total_docs: int
    completed_docs: int
    total_chunks: int
    completed_chunks: int
    deadline_sec: int
    power_cap_watts: float | None
    assigned_node_ids: list[str] = Field(default_factory=list)
    allowed_sites: list[str] = Field(default_factory=list)
    selected_sites: list[str] = Field(default_factory=list)
    waiting_reason_code: str | None = None
    waiting_reason_he: str | None = None
    retry_count: int = 0
    repeated_docs_count: int = 0
    transfer_count: int = 0
    accounting_version: str = "v2"
    progress_percent: float = 0.0
    eta_sec: float | None = None
    disruptions_handled: int
    preemptions_count: int
    last_preemption_ms: float | None
    human_interventions: int
    energy_consumed_wh: float
    baseline_energy_wh: float
    energy_saved_wh: float
    cost_ils: float
    savings_ils: float
    throughput_docs_per_sec: float
    planner_mode: str
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class GoalSubmitRequest(BaseModel):
    goal_text_he: str = Field(
        default="עבד 500 מסמכים, צור עבורם Embeddings, סיים את המשימה בזמן שהוגדר וצמצם ככל האפשר את צריכת החשמל, ללא פגיעה בעבודת המשתמשים."
    )
    doc_count: int | None = Field(default=None, ge=10, le=2000)
    deadline_sec: int | None = Field(default=None, ge=15, le=3600)
    power_cap_watts: float | None = None
    priority: JobPriority = "normal"
    allowed_sites: list[str] | None = None


# ============================================================================
# Logs, Audits & Policy Settings
# ============================================================================


class AgentLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    timestamp: datetime
    job_id: str | None
    site_id: str | None = None
    node_id: str | None = None
    actor: str = "ai_orchestrator"
    actor_role: str = "system"
    reason_code: str | None = None
    event_type: str
    observation_he: str
    reasoning_he: str
    decision_he: str
    tool_name: str | None
    tool_args_json: str | None
    policy_verdict: str
    outcome_he: str
    plan_changed: bool
    planner_mode: str


class PolicyAuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    timestamp: datetime
    actor: str
    actor_role: str = "system"
    site_id: str | None = None
    job_id: str | None = None
    action: str
    target_node_id: str | None
    verdict: str
    rule_name: str
    reason_he: str
    context_json: str | None


class PolicySettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    kill_switch_active: bool
    kill_switch_latched_at: datetime | None = None
    kill_switch_latched_by: str | None = None
    emergency_stop_acks: dict[str, Any] = Field(default_factory=dict)
    lab_epoch: int = 1
    policy_version: str = "2026.12.v1"
    max_cpu_percent: float
    max_cluster_power_watts: float | None
    max_concurrent_chunks_per_node: int
    tariff_ils_per_kwh: float
    allow_real_os_sleep: bool
    allow_real_os_shutdown: bool = False
    updated_at: datetime


class PolicySettingsUpdateRequest(BaseModel):
    max_cpu_percent: float | None = Field(default=None, ge=10.0, le=100.0)
    max_cluster_power_watts: float | None = Field(default=None, ge=10.0, le=50000.0)
    clear_power_cap: bool = False
    max_concurrent_chunks_per_node: int | None = Field(default=None, ge=1, le=4)
    tariff_ils_per_kwh: float | None = Field(default=None, ge=0.05, le=10.0)
    allow_real_os_sleep: bool | None = None


class KillSwitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    active: bool
    reason: str = "הפעלת עצירת חירום מלוח הבקרה"
    # Fresh administrator re-authentication required when active=False (releasing latched stop)
    admin_username: str | None = None
    admin_password: str | None = None
    admin_token: str | None = None


# ============================================================================
# Energy Snapshots & Repaired Versioned Financial Simulator (Legacy v1 + v2)
# ============================================================================


class EnergySnapshotOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    timestamp: datetime
    site_id: str = "ALL"
    actual_watts: float
    baseline_watts: float
    active_nodes: int
    processing_nodes: int
    available_nodes: int
    user_active_nodes: int
    sleep_nodes: int
    offline_nodes: int
    protected_nodes: int = 0
    coverage_pct: float = 100.0
    unknown_nodes: int = 0
    cumulative_kwh: float
    cumulative_saved_kwh: float
    cumulative_savings_ils: float
    source: str = "modeled_from_live_state"


class LegacyOrgScaleSimulationRequest(BaseModel):
    """Repaired legacy v1 simulator contract — rejects unknown fields and UI typo aliases."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["legacy_v1"] = "legacy_v1"
    workstations: int = Field(default=20000, ge=1, le=500000)
    idle_percent: float = Field(default=60.0, ge=0.0, le=100.0)
    free_cores_per_machine: int = Field(default=4, ge=0, le=128)
    idle_hours_per_day: float = Field(default=10.0, ge=0.0, le=24.0)
    idle_watts: float = Field(default=38.0, ge=0.0, le=500.0)
    sleep_watts: float = Field(default=4.0, ge=0.0, le=100.0)
    tariff_ils_per_kwh: float = Field(default=0.62, ge=0.01, le=20.0)
    days_per_month: int = Field(default=30, ge=1, le=31)


class SiteMixInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    site_id: str = Field(default="ALL", min_length=1, max_length=32)
    label_he: str = Field(default="כל האתרים", max_length=100)
    total_workstations: int = Field(ge=0, le=500000)
    eligible_weak_count: int = Field(ge=0, le=500000)
    protected_count: int = Field(ge=0, le=500000)
    eligible_strong_count: int = Field(ge=0, le=500000)
    unclassified_count: int = Field(default=0, ge=0, le=500000)
    successful_off_fraction: float | None = Field(default=None, ge=0.0, le=1.0)
    available_fraction: float | None = Field(default=None, ge=0.0, le=1.0)
    utilized_fraction: float | None = Field(default=None, ge=0.0, le=1.0)
    tariff_ils_per_kwh: float | None = Field(default=None, ge=0.01, le=20.0)

    @model_validator(mode="after")
    def _validate_disjoint_sum(self) -> SiteMixInput:
        total = self.eligible_weak_count + self.protected_count + self.eligible_strong_count + self.unclassified_count
        if total != self.total_workstations:
            raise ValueError(
                f"Site {self.site_id}: sum of disjoint groups ({total}) must equal total_workstations ({self.total_workstations})"
            )
        return self


class FinancialSimulationRequestV2(BaseModel):
    """Disjoint, site-aware financial & capacity simulation request (v2)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["v2"] = "v2"
    scenario_preset: str = "custom"
    is_hypothetical: bool = True
    # Fleet composition (used when `sites` is omitted)
    total_workstations: int = Field(default=100, ge=0, le=500000)
    eligible_weak_count: int = Field(default=60, ge=0, le=500000)
    protected_count: int = Field(default=10, ge=0, le=500000)
    eligible_strong_count: int = Field(default=30, ge=0, le=500000)
    unclassified_count: int = Field(default=0, ge=0, le=500000)
    sites: list[SiteMixInput] | None = None

    # Calendar
    days: int = Field(default=22, ge=1, le=31)
    months_per_year: int = Field(default=12, ge=1, le=12)

    # Weak PC local shutdown parameters
    successful_off_fraction: float = Field(default=0.5, ge=0.0, le=1.0)
    hours_off: float = Field(default=10.0, ge=0.0, le=24.0)
    baseline_weak_w: float = Field(default=40.0, ge=0.0, le=500.0)
    off_w: float = Field(default=2.0, ge=0.0, le=100.0)

    # Strong PC compute donor parameters
    available_fraction: float = Field(default=0.5, ge=0.0, le=1.0)
    idle_window_hours: float = Field(default=8.0, ge=0.0, le=24.0)
    offered_cores_per_pc: float = Field(default=4.0, ge=0.0, le=128.0)
    usable_ram_gib_per_pc: float = Field(default=8.0, ge=0.0, le=1024.0)
    utilized_fraction: float = Field(default=0.5, ge=0.0, le=1.0)
    useful_fraction: float = Field(default=0.9, ge=0.0, le=1.0)
    compute_w: float = Field(default=100.0, ge=0.0, le=1000.0)
    donor_baseline_w: float = Field(default=40.0, ge=0.0, le=500.0)
    verified_gpu_hours: float = Field(default=0.0, ge=0.0, le=10_000_000.0)

    # Infrastructure overhead, tariff & optional avoided spend (defaults to 0 when no verified demand)
    added_infrastructure_kwh: float = Field(default=11.6, ge=0.0, le=1_000_000.0)
    tariff_ils_per_kwh: float = Field(default=0.62, ge=0.01, le=20.0)
    displaced_equivalent_units: float = Field(default=0.0, ge=0.0, le=100_000_000.0)
    validated_marginal_rate_ils: float = Field(default=0.0, ge=0.0, le=10000.0)
    other_incremental_costs_ils: float = Field(default=0.0, ge=0.0, le=100_000_000.0)

    @model_validator(mode="after")
    def _validate_fleet(self) -> FinancialSimulationRequestV2:
        if self.sites is None:
            total = (
                self.eligible_weak_count + self.protected_count + self.eligible_strong_count + self.unclassified_count
            )
            if total != self.total_workstations:
                raise ValueError(
                    f"Disjoint fleet counts sum to {total}, which does not match total_workstations={self.total_workstations}"
                )
        if self.off_w > self.baseline_weak_w:
            raise ValueError("off_w cannot exceed baseline_weak_w")
        if self.compute_w < self.donor_baseline_w:
            raise ValueError("compute_w cannot be less than donor_baseline_w")
        return self


class PeriodFinancialMetrics(BaseModel):
    period_label: Literal["daily", "monthly", "annual"]
    calendar_days: int
    off_pc_hours: float
    gross_saved_kwh: float
    offered_pc_hours: float
    offered_core_hours: float
    running_pc_hours: float
    useful_core_hours: float
    verified_gpu_hours: float
    usable_ram_gib_total: float
    extra_compute_kwh: float
    added_infrastructure_kwh: float
    net_saved_kwh: float
    net_electricity_ils: float
    avoided_compute_ils: float
    other_incremental_costs_ils: float
    net_benefit_ils: float


class SiteFinancialBreakdown(BaseModel):
    site_id: str
    label_he: str
    total_workstations: int
    eligible_weak_count: int
    protected_count: int
    eligible_strong_count: int
    unclassified_count: int
    tariff_ils_per_kwh: float
    monthly: PeriodFinancialMetrics


class OrgScaleSimulationResponse(BaseModel):
    schema_version: str = "v2"
    scenario_preset: str = "custom"
    is_hypothetical: bool = True
    measurement_source: str = "modeled_enterprise_projection"
    # Fleet composition
    workstations: int
    eligible_weak_count: int = 0
    protected_count: int = 0
    eligible_strong_count: int = 0
    unclassified_count: int = 0
    # Legacy-compatible fields kept accurate (no double counting!)
    available_workstations: int
    total_free_cores: float
    daily_core_hours: float
    monthly_core_hours: float
    monthly_core_hours_millions: float
    daily_kwh_saved: float
    monthly_kwh_saved: float
    annual_kwh_saved: float
    daily_savings_ils: float
    monthly_savings_ils: float
    annual_savings_ils: float
    tariff_ils_per_kwh: float
    # Full v2 transparent periods & per-site breakdown
    daily: PeriodFinancialMetrics | None = None
    monthly: PeriodFinancialMetrics | None = None
    annual: PeriodFinancialMetrics | None = None
    site_breakdowns: list[SiteFinancialBreakdown] = Field(default_factory=list)
    assumptions: dict[str, Any] = Field(default_factory=dict)
    negative_net_explanation_he: str | None = None
    tariff_note_he: str = "תעריף החשמל (₪0.62/kWh כברירת מחדל) הוא דוגמה ניתנת לעריכה ואינו תעריף מאומת."
    disclaimer_he: str


# ============================================================================
# Honest Benchmark & Executive Report
# ============================================================================


class LatencyDistribution(BaseModel):
    sample_count: int = 0
    p50_ms: float | None = None
    p95_ms: float | None = None
    max_ms: float | None = None
    source: str = "unmeasured"


class BenchmarkModeMetrics(BaseModel):
    mode: Literal["unmanaged", "rule_based", "autonomous_ai"]
    label_he: str
    description_he: str
    completion_time_sec: float
    throughput_docs_per_sec: float
    resource_utilization_pct: float
    user_return_response_ms: float | None
    energy_per_job_wh: float
    net_energy_savings_pct: float
    cost_per_job_ils: float
    human_interventions: int
    is_modeled: bool = True


class BenchmarkRequest(BaseModel):
    doc_count: int = Field(default=500, ge=50, le=2000)
    deadline_sec: int = Field(default=90, ge=15, le=3600)


class BenchmarkResponse(BaseModel):
    id: int
    created_at: datetime
    doc_count: int
    deadline_sec: int
    tariff_ils: float
    source: str
    is_modeled: bool = True
    measured_worker_stop_latency: LatencyDistribution = Field(default_factory=LatencyDistribution)
    measured_end_to_end_stop_latency: LatencyDistribution = Field(default_factory=LatencyDistribution)
    modes: list[BenchmarkModeMetrics]
    summary_he: str


class FinalEfficiencyReport(BaseModel):
    job_id: str
    title: str
    goal_text_he: str
    generated_at: datetime
    status: str
    site_scope: str = "ALL"
    accounting_version: str = "v2"
    evidence_quality: str = "observed_execution_modeled_power"
    planner_mode: str
    planner_label_he: str
    deployment_topology: str
    topology_disclosure_he: str
    sleep_simulation_disclosure_he: str
    total_docs: int
    completed_docs: int
    unique_committed_docs: int = 0
    repeated_docs: int = 0
    retry_count: int = 0
    transfer_count: int = 0
    duration_sec: float
    throughput_docs_per_sec: float
    nodes_used: list[str]
    sites_used: list[str] = Field(default_factory=list)
    nodes_slept_after_job: list[str]
    nodes_simulated_off: list[str] = Field(default_factory=list)
    critical_nodes_protected: list[str]
    protected_nodes_count: int = 0
    disruptions_handled: int
    preemptions_count: int
    last_preemption_ms: float | None
    worker_stop_latency: LatencyDistribution = Field(default_factory=LatencyDistribution)
    end_to_end_stop_latency: LatencyDistribution = Field(default_factory=LatencyDistribution)
    human_interventions: int
    energy_consumed_wh: float
    baseline_energy_wh: float
    energy_saved_wh: float
    energy_savings_pct: float
    cost_ils: float
    savings_ils: float
    fleet_shutdown_saved_kwh: float = 0.0
    fleet_net_electricity_ils: float = 0.0
    accounting_coverage_pct: float = 100.0
    tariff_ils_per_kwh: float
    scenario_snapshot_id: str | None = None
    enterprise_projection: OrgScaleSimulationResponse
    policy_outcomes: dict[str, int] = Field(default_factory=dict)
    executive_summary_he: str
    key_events: list[dict[str, Any]]
