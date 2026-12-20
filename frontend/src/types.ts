export type NodeStatus = "available" | "processing" | "user_active" | "sleep" | "offline" | "error";

export interface NodeInfo {
  node_id: string;
  display_name_he: string;
  status: NodeStatus;
  initial_state: NodeStatus;
  cpu_cores: number;
  ram_gb: number;
  gpu_profile: string | null;
  idle_watts: number;
  load_watts: number;
  sleep_watts: number;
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
  action: string;
  target_node_id: string | null;
  verdict: "approved" | "blocked";
  rule_name: string;
  reason_he: string;
  context_json: string | null;
}

export interface PolicySettings {
  kill_switch_active: boolean;
  max_cpu_percent: number;
  max_cluster_power_watts: number | null;
  max_concurrent_chunks_per_node: number;
  tariff_ils_per_kwh: number;
  allow_real_os_sleep: boolean;
  updated_at: string;
}

export interface EnergySnapshot {
  id: number;
  timestamp: string;
  actual_watts: number;
  baseline_watts: number;
  active_nodes: number;
  processing_nodes: number;
  available_nodes: number;
  user_active_nodes: number;
  sleep_nodes: number;
  offline_nodes: number;
  cumulative_kwh: number;
  cumulative_saved_kwh: number;
  cumulative_savings_ils: number;
}

export interface PlannerStatus {
  ollama_available: boolean;
  ollama_url: string;
  ollama_model: string;
  active_mode: string;
  active_label_he: string;
}

export interface BenchmarkModeMetrics {
  mode: "unmanaged" | "rule_based" | "autonomous_ai";
  label_he: string;
  description_he: string;
  completion_time_sec: number;
  throughput_docs_per_sec: number;
  resource_utilization_pct: number;
  user_return_response_ms: number;
  energy_per_job_wh: number;
  net_energy_savings_pct: number;
  cost_per_job_ils: number;
  human_interventions: number;
}

export interface BenchmarkResponse {
  id: number;
  created_at: string;
  doc_count: number;
  deadline_sec: number;
  tariff_ils: number;
  source: string;
  modes: BenchmarkModeMetrics[];
  summary_he: string;
}

export interface OrgScaleSimulationResponse {
  workstations: number;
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
  disclaimer_he: string;
}

export interface FinalEfficiencyReport {
  job_id: string;
  title: string;
  goal_text_he: string;
  generated_at: string;
  status: string;
  planner_mode: string;
  planner_label_he: string;
  deployment_topology: string;
  topology_disclosure_he: string;
  sleep_simulation_disclosure_he: string;
  total_docs: number;
  completed_docs: number;
  duration_sec: number;
  throughput_docs_per_sec: number;
  nodes_used: string[];
  nodes_slept_after_job: string[];
  critical_nodes_protected: string[];
  disruptions_handled: number;
  preemptions_count: number;
  last_preemption_ms: number | null;
  human_interventions: number;
  energy_consumed_wh: number;
  baseline_energy_wh: number;
  energy_saved_wh: number;
  energy_savings_pct: number;
  cost_ils: number;
  savings_ils: number;
  tariff_ils_per_kwh: number;
  enterprise_projection: OrgScaleSimulationResponse;
  executive_summary_he: string;
  key_events: Array<{
    timestamp: string;
    event_type: string;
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
    status: string;
    embedding_dim: number;
    processing_time_ms: number | null;
    energy_wh: number;
    completed_at: string | null;
  }>;
  recent_audits: Array<{
    id: number;
    timestamp: string;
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

/** Mandatory Exact Status Color Palette per Engineering Specification */
export const STATUS_META: Record<
  NodeStatus,
  { hex: string; labelHe: string; bgClass: string; borderClass: string; textClass: string; dotStyle: string }
> = {
  processing: {
    hex: "#3B82F6",
    labelHe: "מבצעת עיבוד",
    bgClass: "bg-[#3B82F6]/15",
    borderClass: "border-[#3B82F6]/60",
    textClass: "text-[#60A5FA]",
    dotStyle: "#3B82F6",
  },
  available: {
    hex: "#10B981",
    labelHe: "זמינה לעיבוד",
    bgClass: "bg-[#10B981]/15",
    borderClass: "border-[#10B981]/50",
    textClass: "text-[#34D399]",
    dotStyle: "#10B981",
  },
  user_active: {
    hex: "#F59E0B",
    labelHe: "בשימוש משתמש",
    bgClass: "bg-[#F59E0B]/15",
    borderClass: "border-[#F59E0B]/50",
    textClass: "text-[#FBBF24]",
    dotStyle: "#F59E0B",
  },
  sleep: {
    hex: "#64748B",
    labelHe: "מצב שינה [סימולציה]",
    bgClass: "bg-[#64748B]/15",
    borderClass: "border-[#64748B]/50",
    textClass: "text-[#94A3B8]",
    dotStyle: "#64748B",
  },
  offline: {
    hex: "#EF4444",
    labelHe: "תקלה / ניתוק",
    bgClass: "bg-[#EF4444]/15",
    borderClass: "border-[#EF4444]/60",
    textClass: "text-[#F87171]",
    dotStyle: "#EF4444",
  },
  error: {
    hex: "#EF4444",
    labelHe: "תקלה / שגיאה",
    bgClass: "bg-[#EF4444]/15",
    borderClass: "border-[#EF4444]/60",
    textClass: "text-[#F87171]",
    dotStyle: "#EF4444",
  },
};

export const DEMO_DEFAULT_GOAL =
  "עבד 500 מסמכים, צור עבורם Embeddings, סיים את המשימה בזמן שהוגדר וצמצם ככל האפשר את צריכת החשמל, ללא פגיעה בעבודת המשתמשים.";

export function formatTimeLtr(iso?: string | null): string {
  if (!iso) return "--:--:--";
  try {
    // Normalize naive UTC timestamps from SQLite so every panel renders consistent local clock time
    const hasZone = /([Zz]|[+-]\d{2}:\d{2})$/.test(iso);
    const normalized = hasZone ? iso : `${iso}Z`;
    const d = new Date(normalized);
    if (Number.isNaN(d.getTime())) return iso.slice(11, 19);
    return d.toLocaleTimeString("en-GB", { hour12: false });
  } catch {
    return iso.slice(11, 19);
  }
}
