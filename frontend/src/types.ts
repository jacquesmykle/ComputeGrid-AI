export type NodeStatus = "available" | "processing" | "user_active" | "sleep" | "offline" | "error";
export type PolicyGroup = "protected" | "energy_only" | "compute_only" | "unclassified";
export type HardwareClass = "weak" | "capable" | "unknown";
export type UserRole = "viewer" | "operator" | "admin";

// ============================================================================
// Canonical V2 Enums & Constants
// ============================================================================

export type OperationalState =
  | "compute_ready"
  | "computing"
  | "energy_saving"
  | "unhealthy"
  | "protected"
  | "temporarily_busy"
  | "unknown";

export type EnergySavingSubstate = "none" | "eligible" | "countdown" | "asleep" | "off";

export type PerformanceTier = "strong" | "medium" | "weak" | "unknown";

export type InitialCohort =
  | "healthy_strong"
  | "healthy_medium"
  | "weak"
  | "protected"
  | "faulty"
  | "unclassified";

export type HealthStatus = "healthy" | "degraded" | "unhealthy" | "unknown";

export type HealthCheckName =
  | "cpu_health"
  | "memory_health"
  | "disk_health"
  | "network_health"
  | "os_health"
  | "gpu_health"
  | "security_compliance"
  | "agent_health";

export type HealthCheckStatus = "pass" | "warn" | "fail" | "not_applicable" | "unknown";
export type HealthSeverity = "info" | "low" | "medium" | "high" | "critical";
export type IncidentStatus = "open" | "acknowledged" | "retesting" | "retest_pending" | "resolved";

export type TaskType =
  | "rag_embeddings"
  | "text_classification"
  | "log_analytics"
  | "media_transcode"
  | "tabular_analytics"
  | "ci_packaged_test"
  | "numerical_simulation";

export type SourceServerFamily =
  | "ai_server"
  | "monitoring_server"
  | "video_server"
  | "analytics_server"
  | "cicd_server"
  | "simulation_server";

export type DataLabel = "public" | "internal" | "confidential" | "restricted";

export type LabCommandStatus = "requested" | "applied" | "rejected" | "timed_out" | "not_applicable";

export const ALL_OPERATIONAL_STATES: OperationalState[] = [
  "computing",
  "compute_ready",
  "energy_saving",
  "unhealthy",
  "protected",
  "temporarily_busy",
  "unknown",
];

export const ALL_INITIAL_COHORTS: InitialCohort[] = [
  "healthy_strong",
  "healthy_medium",
  "weak",
  "protected",
  "faulty",
];

export const ALL_HEALTH_CHECKS: HealthCheckName[] = [
  "cpu_health",
  "memory_health",
  "disk_health",
  "network_health",
  "os_health",
  "gpu_health",
  "security_compliance",
  "agent_health",
];

export const ALL_TASK_TYPES: TaskType[] = [
  "rag_embeddings",
  "text_classification",
  "log_analytics",
  "media_transcode",
  "tabular_analytics",
  "ci_packaged_test",
  "numerical_simulation",
];

// ============================================================================
// Auth, Sites & Offers
// ============================================================================

export interface AuthConfig {
  auth_mode: "enforced" | "lab_demo" | string;
  lab_injectors_enabled: boolean;
  deployment_topology: string;
}

export interface AuthUser {
  username: string;
  role: UserRole;
  auth_mode: string;
  lab_injectors_enabled: boolean;
}

export interface GatewayMetrics {
  status: string;
  site_id: string;
  protocol_version: string;
  boot_session_id: string;
  master_connected: boolean;
  partitioned: boolean;
  connected_agents: number;
  active_offers: number;
  buffered_events: number;
  dropped_expired_events: number;
  reconnect_count: number;
  bytes_sent: number;
  bytes_received: number;
  master_contact_age_sec: number | null;
  emergency_stop_active: boolean;
  lab_epoch: number;
}

export interface SiteInfo {
  site_id: string;
  display_name_he: string;
  timezone: string;
  gateway_connected: boolean;
  gateway_last_seen_at: string | null;
  gateway_protocol_version: string | null;
  max_power_watts: number | null;
  max_bandwidth_mbps: number;
  link_cost_score: number;
  status: string;
  outage_count: number;
  reconnect_count: number;
  lab_partitioned?: boolean;
  gateway_metrics?: GatewayMetrics | null;
  updated_at: string;
}

export interface ComputeOfferInfo {
  offer_id: string;
  site_id: string;
  node_id: string;
  policy_version: string;
  cpu_cores: number;
  ram_gb: number;
  verified_gpu_count: number;
  status: string;
  reserved_by_attempt_id: string | null;
  withdrawal_reason: string | null;
  expires_at: string;
  created_at: string;
}

export interface PowerSummary {
  actual_watts: number;
  baseline_watts: number;
  watts_saved: number;
  savings_pct: number;
  active_nodes: number;
  processing_nodes: number;
  available_nodes: number;
  user_active_nodes: number;
  sleep_nodes: number;
  offline_nodes: number;
  protected_nodes: number;
  unknown_nodes: number;
  coverage_pct: number;
}

export interface PersistedAccounting {
  site_id: string;
  interval_count: number;
  managed_kwh: number;
  baseline_kwh: number;
  gross_shutdown_saved_kwh: number;
  extra_compute_kwh: number;
  net_saved_kwh: number;
  net_electricity_ils: number;
  avg_coverage_pct: number;
  source: string;
}

// ============================================================================
// Nodes (with Additive V2 Health, Tier & Operational State Fields)
// ============================================================================

export interface NodeInfo {
  node_id: string;
  site_id: string;
  display_name_he: string;
  status: NodeStatus;
  initial_state: NodeStatus;
  policy_group: PolicyGroup | string;
  org_role: string;
  hardware_class: HardwareClass | string;
  presence_state: string;
  connection_state: string;
  power_state: string;
  execution_state: string;
  protection_reason: string | null;
  policy_version: string;
  cpu_cores: number;
  ram_gb: number;
  enforceable_cpu_cores: number;
  enforceable_ram_gb: number;
  gpu_profile: string | null;
  modeled_gpu_label: string | null;
  verified_gpu_count: number;
  telemetry_source: string;
  offer_active: boolean;
  offer_id: string | null;
  offer_expires_at: string | null;
  offered_cpu_cores: number;
  offered_ram_gb: number;
  schedule_confidence_band: string;
  forecast_window: Record<string, unknown> | null;
  local_override_state: string | null;
  last_decision_code: string | null;
  last_decision_reason_he: string | null;
  shutdown_warning_he: string | null;
  idle_watts: number;
  load_watts: number;
  sleep_watts: number;
  off_watts: number;
  efficiency_tier: string;
  estimated_docs_per_sec: number;
  efficiency_docs_per_wh: number;
  is_critical: boolean;
  power_mode_simulated: boolean;
  cpu_percent: number;
  ram_percent: number;
  estimated_watts: number;
  temperature_c: number;
  active_chunk_id: string | null;
  active_job_id: string | null;
  total_docs_processed: number;
  total_energy_wh: number;
  measured_docs_per_sec: number | null;
  connected: boolean;
  last_heartbeat_at: string | null;
  updated_at: string;
  // Additive v2 fields
  performance_tier?: PerformanceTier | string;
  initial_cohort?: InitialCohort | string;
  operational_state?: OperationalState | string;
  energy_saving_substate?: EnergySavingSubstate | string;
  health_status?: HealthStatus | string;
  active_faults_count?: number;
  data_clearance?: DataLabel | string;
  scratch_free_gb?: number;
  network_speed_mbps?: number;
  supported_executors?: TaskType[] | string[];
  last_retest_at?: string | null;
}

// ============================================================================
// Jobs (with Additive V2 Multi-Workload & Server Agent Linkage Fields)
// ============================================================================

export interface JobInfo {
  id: string;
  title: string;
  goal_text_he: string;
  task_type: TaskType | string;
  status: "queued" | "running" | "completed" | "cancelled" | "failed";
  priority: "low" | "normal" | "high" | "critical";
  total_docs: number;
  completed_docs: number;
  total_chunks: number;
  completed_chunks: number;
  deadline_sec: number;
  power_cap_watts: number | null;
  assigned_node_ids: string[];
  allowed_sites: string[];
  selected_sites: string[];
  waiting_reason_code: string | null;
  waiting_reason_he: string | null;
  retry_count: number;
  repeated_docs_count: number;
  transfer_count: number;
  accounting_version: string;
  progress_percent: number;
  eta_sec: number | null;
  disruptions_handled: number;
  preemptions_count: number;
  last_preemption_ms: number | null;
  human_interventions: number;
  energy_consumed_wh: number;
  baseline_energy_wh: number;
  energy_saved_wh: number;
  cost_ils: number;
  savings_ils: number;
  throughput_docs_per_sec: number;
  planner_mode: string;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  // Additive v2 fields
  executor_version?: string;
  data_label?: DataLabel | string;
  unit_label?: string;
  demand_id?: string | null;
  source_agent_id?: string | null;
  external_job_id?: string | null;
  input_digest?: string | null;
  result_digest?: string | null;
}

export interface CreateJobRequest {
  title: string;
  goal_text_he?: string;
  task_type?: TaskType | string;
  doc_count?: number;
  deadline_sec?: number;
  priority?: "low" | "normal" | "high" | "critical";
  power_cap_watts?: number | null;
  node_ids?: string[] | null;
  allowed_sites?: string[] | null;
  data_label?: DataLabel;
  required_cpu_cores?: number;
  required_ram_gb?: number;
  required_gpu_count?: number;
  required_scratch_gb?: number;
  required_bandwidth_mbps?: number;
  items?: Array<Record<string, unknown>> | null;
}

// ============================================================================
// V2 Fleet Summary, Health Checks & Maintenance Incidents
// ============================================================================

export interface ExecutorSpec {
  executor_version: string;
  source_server_family: SourceServerFamily | string;
  unit_label: string;
  uses_onnx: boolean;
  min_cpu_cores: number;
  min_ram_gb: number;
  description_he: string;
}

export interface HealthCheckResult {
  check_name: HealthCheckName | string;
  status: HealthCheckStatus;
  severity: HealthSeverity;
  reason_code: string;
  reason_he: string;
  evidence_source: string;
  safe_remediation_he: string | null;
  metrics: Record<string, unknown>;
  observed_at: string | null;
  expires_at: string | null;
}

export interface MaintenanceIncident {
  incident_id: string;
  node_id: string;
  site_id: string;
  check_name: HealthCheckName | string;
  reason_code: string;
  reason_he: string;
  severity: HealthSeverity;
  status: IncidentStatus;
  priority_score: number;
  recommended_action_he: string;
  recoverable_cpu_cores: number;
  recoverable_ram_gb: number;
  occurrence_count: number;
  first_observed_at: string | null;
  last_observed_at: string | null;
  acknowledged_by: string | null;
  acknowledged_at: string | null;
  resolved_at: string | null;
  resolution_note_he: string | null;
}

export interface PotentialSummary {
  faulty_compute_nodes_count: number;
  lost_potential_cpu_cores: number;
  lost_potential_ram_gb: number;
  restored_nodes: string[];
  restored_potential_cpu_cores: number;
  restored_potential_ram_gb: number;
  repaired_nodes_committed_outputs: number;
}

export interface FleetSummaryV2 {
  site_scope: string;
  total_nodes: number;
  connected_nodes: number;
  initial_cohort_counts: Record<InitialCohort, number>;
  operational_state_counts: Record<OperationalState, number>;
  qualified_compute_now: number;
  energy_saving_substates: {
    eligible: number;
    countdown: number;
    asleep: number;
    off: number;
  };
  capacity: {
    offered_cpu_cores_now: number;
    usable_ram_gb_now: number;
    usable_scratch_gb_now: number;
    usable_bandwidth_mbps_now: number;
    verified_gpu_hours: number;
    useful_cpu_core_hours_observed: number;
  };
  potential: PotentialSummary;
  maintenance_backlog_count: number;
  maintenance_backlog: MaintenanceIncident[];
  resolved_incidents_count: number;
  completed_work_by_type: Record<
    string,
    { jobs_total: number; jobs_completed: number; items_completed: number; unit_label: string }
  >;
}

export interface FleetV2Response {
  deployment_topology: string;
  lab_epoch: number;
  registered_executors: Record<string, ExecutorSpec>;
  policy: PolicySettings;
  sites: SiteInfo[];
  summary: FleetSummaryV2;
  energy_accounting?: PersistedAccounting;
  nodes: NodeInfo[];
}

export interface NodeHealthDetail {
  node_id: string;
  site_id: string;
  display_name_he: string;
  policy_group: string;
  performance_tier: PerformanceTier | string;
  initial_cohort: InitialCohort | string;
  operational_state: OperationalState | string;
  energy_saving_substate: EnergySavingSubstate | string;
  health_status: HealthStatus | string;
  active_faults_count: number;
  connected: boolean;
  offer_active: boolean;
  offer_id: string | null;
  last_retest_at: string | null;
  availability_forecast?: {
    confidence_band?: string;
    expected_idle_horizon_hours?: number | null;
    outcome?: string;
    [key: string]: unknown;
  } | null;
  hardware_inventory: Record<string, unknown>;
  directory_context: Record<string, unknown>;
  checks: HealthCheckResult[];
  incidents: MaintenanceIncident[];
}

export interface LabFaultRequest {
  action: "inject" | "clear";
  check_name?: HealthCheckName | string;
  reason_code?: string;
  reason_he?: string;
  severity?: "low" | "medium" | "high" | "critical";
  safe_remediation_he?: string;
  temperature_c?: number;
  scratch_free_gb?: number;
  auto_retest?: boolean;
}

// ============================================================================
// V2 Server Agents, Workload Demands & Verified Typed Outputs
// ============================================================================

export interface ServerAgentInfo {
  agent_id: string;
  source_app_id: string;
  status: string;
  source_cpu_percent: number;
  source_ram_percent: number;
  verified_gpu_count: number;
  queue_depth: number;
  oldest_wait_sec: number;
  last_seen_at: string | null;
  meta: Record<string, unknown>;
}

export interface WorkloadDemandSummary {
  demand_id: string;
  idempotency_key: string;
  source_agent_id: string;
  source_app_id: string;
  external_job_id: string;
  job_id: string | null;
  task_type: TaskType | string;
  executor_version: string;
  input_version: string;
  input_digest: string | null;
  item_count: number;
  unit_label: string;
  data_label: DataLabel | string;
  permitted_sites: string[];
  required_cpu_cores: number;
  required_ram_gb: number;
  required_gpu_count: number;
  required_scratch_gb: number;
  required_bandwidth_mbps: number;
  retention_policy: string;
  status: string;
  rejection_reason_code: string | null;
  rejection_reason_he: string | null;
  result_digest: string | null;
  delivered_at: string | null;
  acknowledged_at: string | null;
  created_at: string | null;
  updated_at: string | null;
  job: JobInfo | null;
}

export interface DemandChunkSummary {
  id: string;
  chunk_index: number;
  doc_count: number;
  completed_docs_in_chunk: number;
  status: string;
  assigned_site_id: string | null;
  assigned_node_id: string | null;
  attempts: number;
  input_released_at: string | null;
}

export interface WorkloadDemandDetail extends WorkloadDemandSummary {
  chunks: DemandChunkSummary[];
}

export interface WorkloadOutputItem {
  item_id: string;
  task_type?: string;
  executor_version?: string;
  site_id: string | null;
  node_id: string | null;
  output_digest: string;
  output: Record<string, unknown>;
}

export interface WorkloadOutputsResponse {
  demand_id?: string;
  job_id: string;
  task_type: string;
  executor_version?: string;
  result_digest: string | null;
  count: number;
  outputs: WorkloadOutputItem[];
}

// ============================================================================
// V2 Placement Energy Comparator & Hypothetical 20,000-PC Model
// ============================================================================

export interface PlacementComparisonRequest {
  task_type?: TaskType | string;
  item_count?: number;
  useful_core_hours?: number;
  tariff_ils_per_kwh?: number;
  on_prem_server_w_per_core?: number;
  on_prem_pue?: number;
  on_prem_idle_overhead_w?: number;
  endpoint_delta_w_per_core?: number;
  endpoint_infra_overhead_kwh?: number;
  cloud_rate_ils_per_core_hour?: number;
  cloud_egress_gb?: number;
  cloud_egress_ils_per_gb?: number;
  data_transfer_allowed_to_cloud?: boolean;
}

export interface PlacementComparisonResponse {
  task_type: string;
  item_count: number;
  useful_core_hours: number;
  measurement_source: string;
  formula: string;
  assumptions: Record<string, unknown>;
  on_prem_server: {
    option: string;
    estimated_kwh: number;
    estimated_cost_ils: number;
  };
  endpoint_offload: {
    option: string;
    feasible: boolean;
    selected_nodes: string[];
    selected_sites: string[];
    donor_delta_kwh: number;
    infra_overhead_kwh: number;
    estimated_kwh: number;
    estimated_cost_ils: number;
    net_saved_kwh_vs_on_prem: number;
    net_saved_ils_vs_on_prem: number;
  };
  defer_to_offpeak: {
    option: string;
    feasible: boolean;
    offpeak_tariff_ils_per_kwh: number;
    estimated_cost_ils: number | null;
  };
  cloud: {
    option: string;
    allowed: boolean;
    reason_code: string;
    compute_cost_ils: number | null;
    egress_cost_ils: number | null;
    estimated_cost_ils: number | null;
  };
  recommended_decision: string;
  reason_he: string;
}

export interface Enterprise20kSimulationRequest {
  total_workstations?: number;
  healthy_strong_count?: number;
  healthy_medium_count?: number;
  weak_count?: number;
  protected_count?: number;
  faulty_repairable_count?: number;
  days_per_month?: number;
  tariff_ils_per_kwh?: number;
  strong_offered_cores?: number;
  medium_offered_cores?: number;
  repair_recovery_fraction?: number;
  successful_off_fraction?: number;
  hours_off_per_day?: number;
  available_fraction?: number;
  idle_window_hours?: number;
  utilized_fraction?: number;
  useful_fraction?: number;
  added_infrastructure_kwh_month?: number;
  displaced_server_kwh_month?: number;
}

export interface Enterprise20kSimulationResponse {
  schema_version: string;
  is_illustrative_model: boolean;
  is_hypothetical: boolean;
  seeded_into_live_telemetry: boolean;
  measurement_source: string;
  total_workstations: number;
  fleet_composition: {
    total_workstations: number;
    healthy_strong: number;
    healthy_medium: number;
    currently_qualified_compute: number;
    weak_energy_saving: number;
    protected: number;
    faulty_repairable: number;
  };
  operational_state_counts: Record<OperationalState, number>;
  qualified_compute_workstations: number;
  unhealthy_recoverable_potential: {
    unhealthy_workstations: number;
    repair_recovery_fraction: number;
    expected_recovered_workstations: number;
    recoverable_cpu_cores: number;
    recoverable_ram_gib: number;
    estimated_monthly_recoverable_core_hours: number;
  };
  financial_projection: OrgScaleSimulationResponse;
  disclaimer_he: string;
}

// ============================================================================
// Logs, Policy, Energy Snapshots, Benchmarks & Reports
// ============================================================================

export interface AgentLogEntry {
  id: number;
  timestamp: string;
  job_id: string | null;
  site_id: string | null;
  node_id: string | null;
  actor: string;
  actor_role: string;
  reason_code: string | null;
  event_type: string;
  observation_he: string;
  reasoning_he: string;
  decision_he: string;
  tool_name: string | null;
  tool_args_json: string | null;
  policy_verdict: "approved" | "blocked" | "info" | string;
  outcome_he: string;
  plan_changed: boolean;
  planner_mode: string;
}

export interface PolicyAuditEntry {
  id: number;
  timestamp: string;
  actor: string;
  actor_role: string;
  site_id: string | null;
  job_id: string | null;
  action: string;
  target_node_id: string | null;
  verdict: "approved" | "blocked";
  rule_name: string;
  reason_he: string;
  context_json: string | null;
}

export interface PolicySettings {
  kill_switch_active: boolean;
  kill_switch_latched_at: string | null;
  kill_switch_latched_by: string | null;
  emergency_stop_acks: Record<
    string,
    { status?: string; updated_at?: string; node_id?: string | null; reason?: string }
  >;
  lab_epoch: number;
  policy_version: string;
  max_cpu_percent: number;
  max_cluster_power_watts: number | null;
  max_concurrent_chunks_per_node: number;
  tariff_ils_per_kwh: number;
  allow_real_os_sleep: boolean;
  allow_real_os_shutdown: boolean;
  updated_at: string;
}

export interface EnergySnapshot {
  id: number;
  timestamp: string;
  site_id: string;
  actual_watts: number;
  baseline_watts: number;
  active_nodes: number;
  processing_nodes: number;
  available_nodes: number;
  user_active_nodes: number;
  sleep_nodes: number;
  offline_nodes: number;
  protected_nodes: number;
  coverage_pct: number;
  unknown_nodes: number;
  cumulative_kwh: number;
  cumulative_saved_kwh: number;
  cumulative_savings_ils: number;
  source: string;
}

export interface PlannerStatus {
  ollama_available: boolean;
  ollama_url: string;
  ollama_model: string;
  active_mode: string;
  active_label_he: string;
}

export interface LatencyDistribution {
  sample_count: number;
  p50_ms: number | null;
  p95_ms: number | null;
  max_ms: number | null;
  source: string;
}

export interface BenchmarkModeMetrics {
  mode: "unmanaged" | "rule_based" | "autonomous_ai";
  label_he: string;
  description_he: string;
  completion_time_sec: number;
  throughput_docs_per_sec: number;
  resource_utilization_pct: number;
  user_return_response_ms: number | null;
  energy_per_job_wh: number;
  net_energy_savings_pct: number;
  cost_per_job_ils: number;
  human_interventions: number;
  is_modeled?: boolean;
}

export interface BenchmarkResponse {
  id: number;
  created_at: string;
  doc_count: number;
  deadline_sec: number;
  tariff_ils: number;
  source: string;
  is_modeled?: boolean;
  measured_worker_stop_latency?: LatencyDistribution;
  measured_end_to_end_stop_latency?: LatencyDistribution;
  modes: BenchmarkModeMetrics[];
  summary_he: string;
}

export interface FinancialSimulationRequestV2 {
  schema_version: "v2";
  scenario_preset: string;
  is_hypothetical: boolean;
  total_workstations: number;
  eligible_weak_count: number;
  protected_count: number;
  eligible_strong_count: number;
  unclassified_count: number;
  days: number;
  months_per_year: number;
  successful_off_fraction: number;
  hours_off: number;
  baseline_weak_w: number;
  off_w: number;
  available_fraction: number;
  idle_window_hours: number;
  offered_cores_per_pc: number;
  usable_ram_gib_per_pc: number;
  utilized_fraction: number;
  useful_fraction: number;
  compute_w: number;
  donor_baseline_w: number;
  verified_gpu_hours: number;
  added_infrastructure_kwh: number;
  tariff_ils_per_kwh: number;
  displaced_equivalent_units: number;
  validated_marginal_rate_ils: number;
  other_incremental_costs_ils: number;
}

export interface PeriodFinancialMetrics {
  period_label: "daily" | "monthly" | "annual";
  calendar_days: number;
  off_pc_hours: number;
  gross_saved_kwh: number;
  offered_pc_hours: number;
  offered_core_hours: number;
  running_pc_hours: number;
  useful_core_hours: number;
  verified_gpu_hours: number;
  usable_ram_gib_total: number;
  extra_compute_kwh: number;
  added_infrastructure_kwh: number;
  net_saved_kwh: number;
  net_electricity_ils: number;
  avoided_compute_ils: number;
  other_incremental_costs_ils: number;
  net_benefit_ils: number;
}

export interface SiteFinancialBreakdown {
  site_id: string;
  label_he: string;
  total_workstations: number;
  eligible_weak_count: number;
  protected_count: number;
  eligible_strong_count: number;
  unclassified_count: number;
  tariff_ils_per_kwh: number;
  monthly: PeriodFinancialMetrics;
}

export interface OrgScaleSimulationResponse {
  schema_version: string;
  scenario_preset: string;
  is_hypothetical: boolean;
  measurement_source: string;
  workstations: number;
  eligible_weak_count: number;
  protected_count: number;
  eligible_strong_count: number;
  unclassified_count: number;
  available_workstations: number;
  total_free_cores: number;
  daily_core_hours: number;
  monthly_core_hours: number;
  monthly_core_hours_millions: number;
  daily_kwh_saved: number;
  monthly_kwh_saved: number;
  annual_kwh_saved: number;
  daily_savings_ils: number;
  monthly_savings_ils: number;
  annual_savings_ils: number;
  tariff_ils_per_kwh: number;
  daily: PeriodFinancialMetrics | null;
  monthly: PeriodFinancialMetrics | null;
  annual: PeriodFinancialMetrics | null;
  site_breakdowns: SiteFinancialBreakdown[];
  assumptions: Record<string, unknown>;
  negative_net_explanation_he: string | null;
  tariff_note_he: string;
  disclaimer_he: string;
}

export interface FinalEfficiencyReport {
  job_id: string;
  title: string;
  goal_text_he: string;
  generated_at: string;
  status: string;
  site_scope: string;
  accounting_version: string;
  evidence_quality: string;
  planner_mode: string;
  planner_label_he: string;
  deployment_topology: string;
  topology_disclosure_he: string;
  sleep_simulation_disclosure_he: string;
  total_docs: number;
  completed_docs: number;
  unique_committed_docs: number;
  repeated_docs: number;
  retry_count: number;
  transfer_count: number;
  duration_sec: number;
  throughput_docs_per_sec: number;
  nodes_used: string[];
  sites_used: string[];
  nodes_slept_after_job: string[];
  nodes_simulated_off: string[];
  critical_nodes_protected: string[];
  protected_nodes_count: number;
  disruptions_handled: number;
  preemptions_count: number;
  last_preemption_ms: number | null;
  worker_stop_latency: LatencyDistribution;
  end_to_end_stop_latency: LatencyDistribution;
  human_interventions: number;
  energy_consumed_wh: number;
  baseline_energy_wh: number;
  energy_saved_wh: number;
  energy_savings_pct: number;
  cost_ils: number;
  savings_ils: number;
  fleet_shutdown_saved_kwh: number;
  fleet_net_electricity_ils: number;
  accounting_coverage_pct: number;
  tariff_ils_per_kwh: number;
  scenario_snapshot_id: string | null;
  enterprise_projection: OrgScaleSimulationResponse;
  policy_outcomes: Record<string, number>;
  executive_summary_he: string;
  key_events: Array<{
    timestamp: string;
    event_type: string;
    site_id?: string | null;
    node_id?: string | null;
    reason_code?: string | null;
    decision_he: string;
    policy_verdict: string;
    plan_changed: boolean;
  }>;
}

export interface NodeDetailResponse {
  node: NodeInfo;
  recent_chunks: Array<{
    id: string;
    job_id: string;
    doc_count: number;
    completed_docs_in_chunk?: number;
    status: string;
    embedding_dim: number;
    processing_time_ms: number | null;
    energy_wh: number;
    completed_at: string | null;
  }>;
  recent_audits: Array<{
    id: number;
    timestamp: string;
    actor?: string;
    site_id?: string | null;
    action: string;
    verdict: string;
    rule_name: string;
    reason_he: string;
  }>;
}

export interface ToastNotice {
  id: number;
  kind: "info" | "success" | "warning" | "error";
  message: string;
}

export const DEMO_DEFAULT_GOAL =
  "עבד 500 מסמכים, צור עבורם Embeddings, סיים את המשימה בזמן שהוגדר וצמצם ככל האפשר את צריכת החשמל, ללא פגיעה בעבודת המשתמשים.";

export function formatTimeLtr(iso?: string | null): string {
  if (!iso) return "--:--:--";
  try {
    const hasZone = /([Zz]|[+-]\d{2}:\d{2})$/.test(iso);
    const normalized = hasZone ? iso : `${iso}Z`;
    const d = new Date(normalized);
    if (Number.isNaN(d.getTime())) return iso.slice(11, 19);
    return d.toLocaleTimeString("en-GB", { hour12: false });
  } catch {
    return iso.slice(11, 19);
  }
}
