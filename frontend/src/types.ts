export type NodeStatus = "available" | "processing" | "user_active" | "sleep" | "offline" | "error";
export type PolicyGroup = "protected" | "energy_only" | "compute_only" | "unclassified";
export type HardwareClass = "weak" | "capable" | "unknown";
export type UserRole = "viewer" | "operator" | "admin";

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
}

export interface JobInfo {
  id: string;
  title: string;
  goal_text_he: string;
  task_type: string;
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
}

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
