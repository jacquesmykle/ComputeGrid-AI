import React, { useState } from "react";
import {
  Activity,
  ArrowLeft,
  Brain,
  Cpu,
  FileText,
  Gauge,
  Info,
  Play,
  Shield,
  ShieldAlert,
  Sparkles,
  Zap,
} from "lucide-react";
import {
  DEMO_DEFAULT_GOAL,
  STATUS_META,
  formatTimeLtr,
  type AgentLogEntry,
  type EnergySnapshot,
  type JobInfo,
  type NodeInfo,
  type PlannerStatus,
  type PolicySettings,
} from "../types";
import type { NavTab } from "../App";
import { Badge } from "./ui/Badge";
import { Button } from "./ui/Button";
import { EmptyState } from "./ui/EmptyState";
import { Ltr } from "./ui/Ltr";

interface KpiOverviewProps {
  nodes: NodeInfo[];
  jobs: JobInfo[];
  agentLogs: AgentLogEntry[];
  energySnapshots: EnergySnapshot[];
  policy: PolicySettings;
  planner: PlannerStatus;
  topologyDisclosureHe: string;
  onSubmitGoal: (
    goalTextHe: string,
    opts?: { docCount?: number; deadlineSec?: number; powerCapWatts?: number | null }
  ) => Promise<any>;
  onSelectNode: (nodeId: string) => void;
  onNavigateTab: (tab: NavTab) => void;
}

export const KpiOverview: React.FC<KpiOverviewProps> = ({
  nodes,
  jobs,
  agentLogs,
  energySnapshots,
  policy,
  planner,
  topologyDisclosureHe,
  onSubmitGoal,
  onSelectNode,
  onNavigateTab,
}) => {
  const [goalText, setGoalText] = useState(DEMO_DEFAULT_GOAL);
  const [deadlineSec, setDeadlineSec] = useState<number>(90);
  const [submitting, setSubmitting] = useState(false);

  const onlineNodes = nodes.filter((n) => n.status !== "offline" && n.status !== "error");
  const processingCount = nodes.filter((n) => n.status === "processing").length;
  const availableCount = nodes.filter((n) => n.status === "available").length;
  const userActiveCount = nodes.filter((n) => n.status === "user_active").length;
  const sleepCount = nodes.filter((n) => n.status === "sleep").length;
  const offlineCount = nodes.filter((n) => n.status === "offline" || n.status === "error").length;

  const freeCpuCores = nodes
    .filter((n) => n.status === "available" || n.status === "processing")
    .reduce((acc, n) => acc + n.cpu_cores, 0);
  const availableGpus = nodes.filter(
    (n) => (n.status === "available" || n.status === "processing") && Boolean(n.gpu_profile)
  ).length;

  const latestSnap = energySnapshots[energySnapshots.length - 1];
  const liveWatts =
    latestSnap?.actual_watts ??
    nodes.reduce((acc, n) => acc + (n.status === "offline" ? 0 : n.estimated_watts), 0);
  const baselineWatts =
    latestSnap?.baseline_watts ??
    nodes.reduce(
      (acc, n) => acc + (n.status === "offline" ? 0 : Math.max(n.idle_watts, n.estimated_watts)),
      0
    );
  const savedWattsNow = Math.max(0, baselineWatts - liveWatts);

  const activeJob = jobs.find((j) => j.status === "running") || jobs[0] || null;
  const totalCompletedDocs = jobs.reduce((acc, j) => acc + j.completed_docs, 0);
  const totalSavingsIls =
    (latestSnap?.cumulative_savings_ils || 0) +
    jobs.reduce((acc, j) => acc + j.savings_ils, 0);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!goalText.trim() || submitting) return;
    setSubmitting(true);
    try {
      await onSubmitGoal(goalText.trim(), { deadlineSec });
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-4">
      {/* Unified Hairline-Divided Metric Strip (Vercel / Datadog craft) */}
      <section
        aria-label="מדדי אשכול בזמן אמת"
        className="panel grid grid-cols-1 divide-y divide-[var(--border-subtle)] sm:grid-cols-2 sm:divide-y-0 lg:grid-cols-4 lg:divide-x lg:divide-x-reverse"
      >
        {/* 1. Cluster Nodes */}
        <div className="p-4">
          <div className="flex items-center justify-between text-xs text-ink-secondary">
            <span>עמדות באשכול</span>
            <Activity className="h-3.5 w-3.5 text-ink-muted" aria-hidden="true" />
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <Ltr mono className="text-2xl font-semibold tracking-tight text-ink-primary">
              {onlineNodes.length}/{nodes.length}
            </Ltr>
            <span className="text-xs text-ink-muted">מחוברות</span>
          </div>
          <div className="mt-2.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[11px] text-ink-secondary">
            <span className="inline-flex items-center gap-1">
              <span className="h-1.5 w-1.5 rounded-full bg-[#3B82F6]" />
              <Ltr mono>{processingCount}</Ltr> עיבוד
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-1.5 w-1.5 rounded-full bg-[#10B981]" />
              <Ltr mono>{availableCount}</Ltr> זמינות
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-1.5 w-1.5 rounded-full bg-[#F59E0B]" />
              <Ltr mono>{userActiveCount}</Ltr> משתמש
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-1.5 w-1.5 rounded-full bg-[#64748B]" />
              <Ltr mono>{sleepCount}</Ltr> שינה
            </span>
            {offlineCount > 0 && (
              <span className="inline-flex items-center gap-1 text-[#FCA5A5]">
                <span className="h-1.5 w-1.5 rounded-full bg-[#EF4444]" />
                <Ltr mono>{offlineCount}</Ltr> תקלה
              </span>
            )}
          </div>
        </div>

        {/* 2. Compute Capacity */}
        <div className="p-4">
          <div className="flex items-center justify-between text-xs text-ink-secondary">
            <span>כוח מחשוב זמין / פעיל</span>
            <Cpu className="h-3.5 w-3.5 text-ink-muted" aria-hidden="true" />
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <Ltr mono className="text-2xl font-semibold tracking-tight text-ink-primary">
              {freeCpuCores}
            </Ltr>
            <span className="text-xs text-ink-muted">ליבות CPU זמינות</span>
          </div>
          <div className="mt-2.5 flex items-center justify-between text-[11px] text-ink-muted">
            <span>פרופילי GPU זמינים</span>
            <span className="text-ink-secondary">
              <Ltr mono>{availableGpus}</Ltr> (סימולציה)
            </span>
          </div>
        </div>

        {/* 3. Real ONNX Embeddings */}
        <div className="p-4">
          <div className="flex items-center justify-between text-xs text-ink-secondary">
            <span>מסמכי Embeddings (ONNX)</span>
            <FileText className="h-3.5 w-3.5 text-ink-muted" aria-hidden="true" />
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <Ltr mono className="text-2xl font-semibold tracking-tight text-ink-primary">
              {activeJob ? `${activeJob.completed_docs}/${activeJob.total_docs}` : totalCompletedDocs}
            </Ltr>
            <span className="text-xs text-ink-muted">מסמכים</span>
          </div>
          <div className="mt-2.5 flex items-center justify-between text-[11px] text-ink-muted">
            <span>מודל מקומי</span>
            <Ltr mono className="text-ink-secondary">
              multilingual-e5-small
            </Ltr>
          </div>
        </div>

        {/* 4. Power & Savings */}
        <div className="p-4">
          <div className="flex items-center justify-between text-xs text-ink-secondary">
            <span>הספק אשכול וחיסכון</span>
            <Zap className="h-3.5 w-3.5 text-ink-muted" aria-hidden="true" />
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <Ltr mono className="text-2xl font-semibold tracking-tight text-ink-primary">
              {Math.round(liveWatts)}W
            </Ltr>
            <Ltr mono className="text-xs font-medium text-[#34D399]">
              -{Math.round(savedWattsNow)}W
            </Ltr>
          </div>
          <div className="mt-2.5 flex items-center justify-between text-[11px] text-ink-muted">
            <span>
              {policy.max_cluster_power_watts ? (
                <>
                  מגבלה פעילה: <Ltr mono>{Math.round(policy.max_cluster_power_watts)}W</Ltr>
                </>
              ) : (
                <>
                  תעריף <Ltr mono>₪{policy.tariff_ils_per_kwh.toFixed(2)}/kWh</Ltr>
                </>
              )}
            </span>
            <Ltr mono className="font-medium text-[#34D399]">
              ₪{totalSavingsIls.toFixed(4)}
            </Ltr>
          </div>
        </div>
      </section>

      {/* Linear-Style Hebrew Goal Command Composer */}
      <section aria-label="הזנת מטרה אסטרטגית לסוכן" className="panel overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4 py-3">
          <div className="flex items-center gap-2.5">
            <Brain className="h-4 w-4 text-[#3B82F6]" aria-hidden="true" />
            <h2 className="text-[13px] font-semibold text-ink-primary">
              הזנת מטרה אסטרטגית בשפה טבעית (עברית)
            </h2>
            <Badge tone={planner.ollama_available ? "info" : "neutral"}>
              {planner.active_label_he}
            </Badge>
          </div>
          <Button
            variant="ghost"
            size="xs"
            icon={<Sparkles className="h-3.5 w-3.5 text-[#3B82F6]" />}
            onClick={() => {
              setGoalText(DEMO_DEFAULT_GOAL);
              setDeadlineSec(90);
            }}
          >
            טען תרחיש הדגמה (500 מסמכים)
          </Button>
        </div>

        <form onSubmit={handleSubmit} className="p-4">
          <label htmlFor="goal-input" className="sr-only">
            תיאור מטרת העיבוד בעברית
          </label>
          <textarea
            id="goal-input"
            rows={2}
            value={goalText}
            onChange={(e) => setGoalText(e.target.value)}
            placeholder="תאר את מטרת העיבוד, זמן היעד ואילוצי האנרגיה בעברית..."
            className="w-full resize-none rounded-[8px] border border-[var(--border-default)] bg-canvas px-3.5 py-2.5 text-[13px] leading-relaxed text-ink-primary placeholder-ink-faint transition-colors focus:border-[#3B82F6] focus:outline-none"
          />

          <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-3 text-xs text-ink-secondary">
              <label className="inline-flex items-center gap-2">
                <Gauge className="h-3.5 w-3.5 text-ink-muted" aria-hidden="true" />
                <span>יעד SLA (שניות):</span>
                <input
                  type="number"
                  min={20}
                  max={600}
                  value={deadlineSec}
                  onChange={(e) => setDeadlineSec(Number(e.target.value) || 90)}
                  className="h-7 w-20 rounded-[6px] border border-[var(--border-default)] bg-canvas px-2 text-center font-mono text-xs text-ink-primary tabular focus:border-[#3B82F6] focus:outline-none"
                  dir="ltr"
                />
              </label>

              {policy.kill_switch_active && (
                <Badge tone="danger" dotColor="#EF4444">
                  <ShieldAlert className="me-1 inline h-3 w-3" />
                  מתג השבתת חירום פעיל — שחרר לפני שיגור
                </Badge>
              )}
            </div>

            <Button
              type="submit"
              variant="primary"
              size="md"
              loading={submitting}
              disabled={!goalText.trim()}
              icon={<Play className="h-3.5 w-3.5" />}
            >
              {submitting ? "מתכנן ומשגר..." : "שגר מטרה לסוכן ה-AI"}
            </Button>
          </div>
        </form>
      </section>

      {/* Active / Most Recent Job Live Strip */}
      {activeJob && (
        <section aria-label="משימת עיבוד פעילה" className="panel p-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex min-w-0 items-center gap-3">
              <span
                className={`h-2.5 w-2.5 shrink-0 rounded-full ${
                  activeJob.status === "running"
                    ? "animate-pulse bg-[#3B82F6]"
                    : activeJob.status === "completed"
                    ? "bg-[#10B981]"
                    : "bg-[#64748B]"
                }`}
                aria-hidden="true"
              />
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="truncate text-[13px] font-semibold text-ink-primary">
                    {activeJob.title}
                  </span>
                  <Ltr mono className="rounded bg-subtle px-1.5 py-0.5 text-[11px] text-ink-secondary">
                    {activeJob.id}
                  </Ltr>
                </div>
                <div className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-ink-secondary">
                  <span>
                    עמדות:{" "}
                    <Ltr mono className="text-ink-primary">
                      {activeJob.assigned_node_ids.join(", ") || "—"}
                    </Ltr>
                  </span>
                  <span>
                    שיבושים אוטונומיים: <Ltr mono>{activeJob.disruptions_handled}</Ltr>
                  </span>
                  <span>
                    התערבויות ידניות:{" "}
                    <Ltr mono className="font-semibold text-[#34D399]">
                      {activeJob.human_interventions}
                    </Ltr>
                  </span>
                </div>
              </div>
            </div>

            <div className="flex items-center gap-4">
              <div className="flex flex-col items-end gap-0.5">
                <Ltr block mono className="text-[13px] font-semibold text-ink-primary">
                  {activeJob.completed_docs}/{activeJob.total_docs} ({activeJob.progress_percent.toFixed(1)}%)
                </Ltr>
                <Ltr block mono className="text-[11px] text-ink-muted">
                  {activeJob.throughput_docs_per_sec.toFixed(1)} docs/s
                  {activeJob.last_preemption_ms !== null
                    ? ` · Preempt ${Math.round(activeJob.last_preemption_ms)}ms`
                    : ""}
                </Ltr>
              </div>
              <Button variant="secondary" size="xs" onClick={() => onNavigateTab("jobs")}>
                פרטי משימה והשוואה
              </Button>
            </div>
          </div>

          <div
            className="mt-3 h-1.5 w-full overflow-hidden rounded-full bg-subtle"
            role="progressbar"
            aria-valuenow={Math.round(activeJob.progress_percent)}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-label="התקדמות משימת עיבוד"
          >
            <div
              className="h-full rounded-full transition-[width] duration-300 ease-expo"
              style={{
                width: `${Math.min(100, activeJob.progress_percent)}%`,
                backgroundColor: activeJob.status === "completed" ? "#10B981" : "#3B82F6",
              }}
            />
          </div>
        </section>
      )}

      {/* Split Operational View: 10-Node Live Matrix + Streamlined Autonomous Decisions */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        {/* Compact Endpoint Matrix */}
        <section aria-label="תמונת מצב עמדות חיה" className="panel flex flex-col xl:col-span-7">
          <div className="flex items-center justify-between border-b border-[var(--border-subtle)] px-4 py-3">
            <h3 className="text-[13px] font-semibold text-ink-primary">
              מצב עמדות קצה חי
            </h3>
            <button
              type="button"
              onClick={() => onNavigateTab("nodes")}
              className="inline-flex cursor-pointer items-center gap-1 text-xs font-medium text-[#60A5FA] transition-colors hover:text-[#93C5FD]"
            >
              <span>מפה וטבלה מלאה</span>
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>

          <div className="grid grid-cols-2 gap-2.5 p-4 sm:grid-cols-5">
            {nodes.map((node) => {
              const meta = STATUS_META[node.status] || STATUS_META.available;
              return (
                <button
                  key={node.node_id}
                  type="button"
                  onClick={() => onSelectNode(node.node_id)}
                  className="group flex cursor-pointer flex-col rounded-[8px] border border-[var(--border-subtle)] bg-canvas/80 p-3 text-start transition-colors duration-150 hover:border-[var(--border-strong)] hover:bg-elevated"
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="flex items-center gap-1.5">
                      <span
                        className={`h-2 w-2 shrink-0 rounded-full ${
                          node.status === "processing" ? "animate-pulse" : ""
                        }`}
                        style={{ backgroundColor: meta.hex }}
                        aria-hidden="true"
                      />
                      <Ltr mono className="text-xs font-semibold text-ink-primary">
                        {node.node_id}
                      </Ltr>
                    </span>
                    {node.is_critical && (
                      <Shield
                        className="h-3.5 w-3.5 shrink-0 text-[#F59E0B]"
                        aria-label="עמדה קריטית מוגנת"
                      />
                    )}
                  </div>

                  <span className="mt-1 truncate text-[11px] text-ink-secondary">
                    {node.display_name_he}
                  </span>

                  {/* Thin CPU Utilization Track */}
                  <div className="mt-2.5 h-1 w-full overflow-hidden rounded-full bg-subtle">
                    <div
                      className="h-full rounded-full transition-[width] duration-300"
                      style={{
                        width: `${Math.min(100, node.cpu_percent)}%`,
                        backgroundColor: meta.hex,
                      }}
                    />
                  </div>

                  <div className="mt-2 flex items-center justify-between text-[11px] text-ink-muted">
                    <Ltr mono>{Math.round(node.cpu_percent)}%</Ltr>
                    <Ltr mono className="text-ink-secondary">
                      {Math.round(node.estimated_watts)}W
                    </Ltr>
                  </div>
                </button>
              );
            })}
          </div>
        </section>

        {/* Streamlined Recent Autonomous Decisions */}
        <section aria-label="החלטות אחרונות של הסוכן" className="panel flex flex-col xl:col-span-5">
          <div className="flex items-center justify-between border-b border-[var(--border-subtle)] px-4 py-3">
            <h3 className="text-[13px] font-semibold text-ink-primary">
              החלטות אחרונות של סוכן ה-AI
            </h3>
            <button
              type="button"
              onClick={() => onNavigateTab("logs")}
              className="inline-flex cursor-pointer items-center gap-1 text-xs font-medium text-[#60A5FA] transition-colors hover:text-[#93C5FD]"
            >
              <span>יומן מלא</span>
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>

          <div className="flex-1 p-3">
            {agentLogs.length === 0 ? (
              <EmptyState
                icon={<Brain className="h-4 w-4" />}
                title="אין עדיין החלטות פעילות"
                description="שגר מטרה בעברית בחלק העליון כדי לצפות בתכנון האוטונומי, אישורי המדיניות והתכנון מחדש בזמן אמת."
              />
            ) : (
              <div className="max-h-[268px] divide-y divide-[var(--border-subtle)] overflow-y-auto">
                {[...agentLogs]
                  .reverse()
                  .slice(0, 6)
                  .map((log) => (
                    <div key={log.id} className="py-2.5 first:pt-1 last:pb-1">
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          {log.plan_changed && <Badge tone="warning">תכנון מחדש</Badge>}
                          <Badge
                            tone={
                              log.policy_verdict === "approved"
                                ? "success"
                                : log.policy_verdict === "blocked"
                                ? "danger"
                                : "neutral"
                            }
                          >
                            {log.policy_verdict === "approved"
                              ? "אושר"
                              : log.policy_verdict === "blocked"
                              ? "נחסם"
                              : "תצפית"}
                          </Badge>
                          <Ltr mono className="text-[10px] text-ink-muted">
                            {log.event_type}
                          </Ltr>
                        </div>
                        <Ltr mono className="text-[11px] text-ink-faint">
                          {formatTimeLtr(log.timestamp)}
                        </Ltr>
                      </div>
                      <p className="mt-1.5 line-clamp-2 text-xs font-medium text-ink-primary">
                        {log.decision_he}
                      </p>
                      {log.outcome_he && (
                        <p className="mt-0.5 line-clamp-1 text-[11px] text-ink-secondary">
                          {log.outcome_he}
                        </p>
                      )}
                    </div>
                  ))}
              </div>
            )}
          </div>
        </section>
      </div>

      {/* Quiet Single-Line Honesty & Topology Footer Disclosure */}
      {topologyDisclosureHe && (
        <div className="flex items-center gap-2 px-1 text-[11px] text-ink-muted">
          <Info className="h-3.5 w-3.5 shrink-0 text-ink-faint" aria-hidden="true" />
          <span>{topologyDisclosureHe}</span>
        </div>
      )}
    </div>
  );
};
