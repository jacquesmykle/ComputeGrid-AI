"""Pydantic v2 request, response, and WebSocket schemas for ComputeGrid AI."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


NodeStatus = Literal["available", "processing", "user_active", "sleep", "offline", "error"]
JobStatus = Literal["queued", "running", "completed", "cancelled", "failed"]
JobPriority = Literal["low", "normal", "high", "critical"]


class NodeRegisterRequest(BaseModel):
    node_id: str
    display_name_he: Optional[str] = None
    cpu_cores: Optional[int] = None
    ram_gb: Optional[int] = None
    gpu_profile: Optional[str] = None
    idle_watts: Optional[float] = None
    load_watts: Optional[float] = None
    sleep_watts: Optional[float] = None
    efficiency_tier: Optional[str] = None
    is_critical: Optional[bool] = None
    initial_state: Optional[NodeStatus] = None
    power_mode_simulated: bool = True


class NodeHeartbeatRequest(BaseModel):
    cpu_percent: float = Field(ge=0.0, le=100.0)
    ram_percent: float = Field(ge=0.0, le=100.0)
    temperature_c: float = Field(default=38.0)
    status: Optional[NodeStatus] = None
    active_chunk_id: Optional[str] = None
    power_mode_simulated: bool = True
    host_cpu_percent: Optional[float] = None


class NodePowerRequest(BaseModel):
    target_state: Literal["sleep", "wake", "available"]
    reason: str = "בקשה ידנית מלוח הבקרה"


class NodeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    node_id: str
    display_name_he: str
    status: str
    initial_state: str
    cpu_cores: int
    ram_gb: int
    gpu_profile: Optional[str]
    idle_watts: float
    load_watts: float
    sleep_watts: float
    efficiency_tier: str
    estimated_docs_per_sec: float
    efficiency_docs_per_wh: float
    is_critical: bool
    power_mode_simulated: bool
    cpu_percent: float
    ram_percent: float
    estimated_watts: float
    temperature_c: float
    active_chunk_id: Optional[str]
    active_job_id: Optional[str]
    total_docs_processed: int
    total_energy_wh: float
    measured_docs_per_sec: Optional[float]
    connected: bool
    last_heartbeat_at: Optional[datetime]
    updated_at: datetime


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
    assigned_node_id: Optional[str]
    embedding_dim: int
    avg_vector_norm: Optional[float]
    processing_time_ms: Optional[float]
    energy_wh: float
    preemption_latency_ms: Optional[float]
    attempts: int
    error_message: Optional[str]
    assigned_at: Optional[datetime]
    completed_at: Optional[datetime]


class ChunkCompleteRequest(BaseModel):
    node_id: str
    docs_processed: int
    embedding_dim: int = 384
    avg_vector_norm: float = 1.0
    processing_time_ms: float
    vector_checksum: Optional[str] = None


class ChunkPreemptedRequest(BaseModel):
    node_id: str
    docs_completed_before_preempt: int = 0
    preemption_latency_ms: float = 0.0
    reason: str = "USER_RETURNED"


class JobCreateRequest(BaseModel):
    title: str = "עיבוד מסמכים ויצירת Embeddings"
    goal_text_he: str = ""
    task_type: str = "rag_embeddings"
    doc_count: int = Field(default=500, ge=1, le=2000)
    node_ids: Optional[list[str]] = None
    deadline_sec: int = Field(default=90, ge=10, le=3600)
    priority: JobPriority = "normal"
    power_cap_watts: Optional[float] = None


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
    power_cap_watts: Optional[float]
    assigned_node_ids: list[str] = Field(default_factory=list)
    progress_percent: float = 0.0
    eta_sec: Optional[float] = None
    disruptions_handled: int
    preemptions_count: int
    last_preemption_ms: Optional[float]
    human_interventions: int
    energy_consumed_wh: float
    baseline_energy_wh: float
    energy_saved_wh: float
    cost_ils: float
    savings_ils: float
    throughput_docs_per_sec: float
    planner_mode: str
    created_at: datetime
    started_at: Optional[datetime]
    completed_at: Optional[datetime]


class GoalSubmitRequest(BaseModel):
    goal_text_he: str = Field(
        default="עבד 500 מסמכים, צור עבורם Embeddings, סיים את המשימה בזמן שהוגדר וצמצם ככל האפשר את צריכת החשמל, ללא פגיעה בעבודת המשתמשים."
    )
    doc_count: Optional[int] = Field(default=None, ge=10, le=2000)
    deadline_sec: Optional[int] = Field(default=None, ge=15, le=3600)
    power_cap_watts: Optional[float] = None
    priority: JobPriority = "normal"


class AgentLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    timestamp: datetime
    job_id: Optional[str]
    event_type: str
    observation_he: str
    reasoning_he: str
    decision_he: str
    tool_name: Optional[str]
    tool_args_json: Optional[str]
    policy_verdict: str
    outcome_he: str
    plan_changed: bool
    planner_mode: str


class PolicyAuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    timestamp: datetime
    actor: str
    action: str
    target_node_id: Optional[str]
    verdict: str
    rule_name: str
    reason_he: str
    context_json: Optional[str]


class PolicySettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    kill_switch_active: bool
    max_cpu_percent: float
    max_cluster_power_watts: Optional[float]
    max_concurrent_chunks_per_node: int
    tariff_ils_per_kwh: float
    allow_real_os_sleep: bool
    updated_at: datetime


class PolicySettingsUpdateRequest(BaseModel):
    max_cpu_percent: Optional[float] = Field(default=None, ge=10.0, le=100.0)
    max_cluster_power_watts: Optional[float] = Field(default=None, ge=50.0, le=50000.0)
    clear_power_cap: bool = False
    max_concurrent_chunks_per_node: Optional[int] = Field(default=None, ge=1, le=4)
    tariff_ils_per_kwh: Optional[float] = Field(default=None, ge=0.05, le=10.0)
    allow_real_os_sleep: Optional[bool] = None


class KillSwitchRequest(BaseModel):
    active: bool
    reason: str = "הפעלת השבתת חירום מלוח הבקרה"


class EnergySnapshotOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    timestamp: datetime
    actual_watts: float
    baseline_watts: float
    active_nodes: int
    processing_nodes: int
    available_nodes: int
    user_active_nodes: int
    sleep_nodes: int
    offline_nodes: int
    cumulative_kwh: float
    cumulative_saved_kwh: float
    cumulative_savings_ils: float


class OrgScaleSimulationRequest(BaseModel):
    workstations: int = Field(default=20000, ge=10, le=500000)
    idle_percent: float = Field(default=60.0, ge=5.0, le=95.0)
    free_cores_per_machine: int = Field(default=4, ge=1, le=64)
    idle_hours_per_day: float = Field(default=10.0, ge=1.0, le=24.0)
    idle_watts: float = Field(default=38.0, ge=5.0, le=300.0)
    sleep_watts: float = Field(default=4.0, ge=0.5, le=50.0)
    tariff_ils_per_kwh: float = Field(default=0.62, ge=0.05, le=10.0)
    days_per_month: int = Field(default=30, ge=1, le=31)


class OrgScaleSimulationResponse(BaseModel):
    workstations: int
    available_workstations: int
    total_free_cores: int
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
    disclaimer_he: str


class BenchmarkModeMetrics(BaseModel):
    mode: Literal["unmanaged", "rule_based", "autonomous_ai"]
    label_he: str
    description_he: str
    completion_time_sec: float
    throughput_docs_per_sec: float
    resource_utilization_pct: float
    user_return_response_ms: float
    energy_per_job_wh: float
    net_energy_savings_pct: float
    cost_per_job_ils: float
    human_interventions: int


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
    modes: list[BenchmarkModeMetrics]
    summary_he: str


class FinalEfficiencyReport(BaseModel):
    job_id: str
    title: str
    goal_text_he: str
    generated_at: datetime
    status: str
    planner_mode: str
    planner_label_he: str
    deployment_topology: str
    topology_disclosure_he: str
    sleep_simulation_disclosure_he: str
    total_docs: int
    completed_docs: int
    duration_sec: float
    throughput_docs_per_sec: float
    nodes_used: list[str]
    nodes_slept_after_job: list[str]
    critical_nodes_protected: list[str]
    disruptions_handled: int
    preemptions_count: int
    last_preemption_ms: Optional[float]
    human_interventions: int
    energy_consumed_wh: float
    baseline_energy_wh: float
    energy_saved_wh: float
    energy_savings_pct: float
    cost_ils: float
    savings_ils: float
    tariff_ils_per_kwh: float
    enterprise_projection: OrgScaleSimulationResponse
    executive_summary_he: str
    key_events: list[dict[str, Any]]
