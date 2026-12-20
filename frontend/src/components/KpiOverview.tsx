import React, { useState } from "react";
import {
  Activity,
  Brain,
  Cpu,
  FileText,
  Gauge,
  Play,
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
  type PolicySettings,
} from "../types";

interface KpiOverviewProps {
  nodes: NodeInfo[];
  jobs: JobInfo[];
  agentLogs: AgentLogEntry[];
  energySnapshots: EnergySnapshot[];
  policy: PolicySettings;
  onSubmitGoal: (
    goalTextHe: string,
    opts?: { docCount?: number; deadlineSec?: number; powerCapWatts?: number | null }
  ) => Promise<any>;
  onSelectNode: (nodeId: string) => void;
  onNavigateTab: (tab: "overview" | "nodes" | "jobs" | "energy" | "logs") => void;
}

export const KpiOverview: React.FC<KpiOverviewProps> = ({
  nodes,
  jobs,
  agentLogs,
  energySnapshots,
  policy,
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
      (acc, n) =>
        acc + (n.status === "offline" ? 0 : Math.max(n.idle_watts, n.estimated_watts)),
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
    <div className="space-y-6">
      {/* Top KPI Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {/* Cluster Nodes KPI */}
        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 shadow-sm">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-slate-400">עמדות באשכול (חי)</span>
            <Activity className="h-4 w-4 text-emerald-400" />
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-slate-50" dir="ltr">
              {onlineNodes.length}/{nodes.length}
            </span>
            <span className="text-xs text-slate-400">מחוברות</span>
          </div>
          <div className="mt-3 flex flex-wrap gap-1.5 text-[11px]">
            <span className="inline-flex items-center gap-1 rounded bg-[#3B82F6]/15 px-1.5 py-0.5 text-[#60A5FA]">
              <span className="h-1.5 w-1.5 rounded-full bg-[#3B82F6]" />
              {processingCount} עיבוד
            </span>
            <span className="inline-flex items-center gap-1 rounded bg-[#10B981]/15 px-1.5 py-0.5 text-[#34D399]">
              <span className="h-1.5 w-1.5 rounded-full bg-[#10B981]" />
              {availableCount} זמינות
            </span>
            <span className="inline-flex items-center gap-1 rounded bg-[#F59E0B]/15 px-1.5 py-0.5 text-[#FBBF24]">
              <span className="h-1.5 w-1.5 rounded-full bg-[#F59E0B]" />
              {userActiveCount} משתמש
            </span>
            <span className="inline-flex items-center gap-1 rounded bg-[#64748B]/20 px-1.5 py-0.5 text-[#94A3B8]">
              <span className="h-1.5 w-1.5 rounded-full bg-[#64748B]" />
              {sleepCount} שינה
            </span>
            {offlineCount > 0 && (
              <span className="inline-flex items-center gap-1 rounded bg-[#EF4444]/15 px-1.5 py-0.5 text-[#F87171]">
                <span className="h-1.5 w-1.5 rounded-full bg-[#EF4444]" />
                {offlineCount} תקלה
              </span>
            )}
          </div>
        </div>

        {/* Free Compute Capacity KPI */}
        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 shadow-sm">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-slate-400">כוח מחשוב פנוי / בשימוש AI</span>
            <Cpu className="h-4 w-4 text-blue-400" />
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-slate-50" dir="ltr">
              {freeCpuCores}
            </span>
            <span className="text-xs text-slate-400">ליבות CPU זמינות</span>
          </div>
          <div className="mt-3 flex items-center justify-between text-xs text-slate-400">
            <span>פרופילי GPU זמינים:</span>
            <span className="font-semibold text-blue-300" dir="ltr">
              {availableGpus} (סימולציה)
            </span>
          </div>
        </div>

        {/* Processed Documents KPI */}
        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 shadow-sm">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-slate-400">מסמכי Embeddings אמיתיים</span>
            <FileText className="h-4 w-4 text-indigo-400" />
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-slate-50" dir="ltr">
              {activeJob ? `${activeJob.completed_docs}/${activeJob.total_docs}` : totalCompletedDocs}
            </span>
            <span className="text-xs text-slate-400">מסמכים</span>
          </div>
          <div className="mt-3 flex items-center justify-between text-xs text-slate-400">
            <span>מודל ONNX מקומי:</span>
            <span className="font-mono text-[11px] text-indigo-300" dir="ltr">
              multilingual-e5-small
            </span>
          </div>
        </div>

        {/* Live Power & Savings KPI */}
        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 shadow-sm">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-slate-400">הספק אשכול חי וחיסכון</span>
            <Zap className="h-4 w-4 text-amber-400" />
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-slate-50" dir="ltr">
              {Math.round(liveWatts)}W
            </span>
            <span className="text-xs text-emerald-400" dir="ltr">
              (-{Math.round(savedWattsNow)}W)
            </span>
          </div>
          <div className="mt-3 flex items-center justify-between text-xs text-slate-400">
            <span>
              {policy.max_cluster_power_watts
                ? `מגבלת הספק פעילה: ${Math.round(policy.max_cluster_power_watts)}W`
                : `חיסכון משוער (₪${policy.tariff_ils_per_kwh.toFixed(2)}/kWh)`}
            </span>
            <span className="font-semibold text-emerald-300" dir="ltr">
              ₪{totalSavingsIls.toFixed(4)}
            </span>
          </div>
        </div>
      </div>

      {/* Hebrew Natural Language Goal Input Card */}
      <div className="rounded-xl border border-slate-800 bg-gradient-to-l from-slate-900 via-slate-900 to-blue-950/30 p-5 shadow-md">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-blue-500/15 text-blue-400">
              <Brain className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-base font-semibold text-slate-50">
                הזנת מטרה אסטרטגית בשפה טבעית (עברית)
              </h2>
              <p className="text-xs text-slate-400">
                סוכן ה-AI מנתח את האשכול, מתכנן הקצאה יעילה אנרגטית (docs/Wh), מאמת מול מנוע המדיניות ומתכנן מחדש בשיבושים.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => {
              setGoalText(DEMO_DEFAULT_GOAL);
              setDeadlineSec(90);
            }}
            className="inline-flex items-center gap-1.5 rounded-lg border border-blue-500/40 bg-blue-500/10 px-3 py-1.5 text-xs font-medium text-blue-300 transition hover:bg-blue-500/20"
          >
            <Sparkles className="h-3.5 w-3.5" />
            טען תרחיש הדגמה (500 מסמכים)
          </button>
        </div>

        <form onSubmit={handleSubmit} className="mt-4 space-y-3">
          <textarea
            rows={2}
            value={goalText}
            onChange={(e) => setGoalText(e.target.value)}
            placeholder="תאר מטרת עיבוד ויעד חיסכון בעברית..."
            className="w-full rounded-lg border border-slate-700 bg-slate-950/90 p-3 text-sm text-slate-100 placeholder-slate-500 focus:border-blue-500 focus:outline-none focus:ring-1 focus:ring-blue-500"
          />
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-4 text-xs text-slate-300">
              <label className="flex items-center gap-2">
                <Gauge className="h-4 w-4 text-slate-400" />
                <span>יעד SLA (שניות):</span>
                <input
                  type="number"
                  min={20}
                  max={600}
                  value={deadlineSec}
                  onChange={(e) => setDeadlineSec(Number(e.target.value) || 90)}
                  className="w-20 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-center text-xs text-slate-100"
                  dir="ltr"
                />
              </label>
              {policy.kill_switch_active && (
                <span className="inline-flex items-center gap-1 rounded bg-red-500/15 px-2.5 py-1 text-xs font-medium text-red-300">
                  <ShieldAlert className="h-3.5 w-3.5" />
                  מתג השבתת חירום פעיל — יש לבטלו לפני שיגור משימה
                </span>
              )}
            </div>
            <button
              type="submit"
              disabled={submitting || !goalText.trim()}
              className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-5 py-2 text-sm font-semibold text-white shadow-sm transition hover:bg-blue-500 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Play className="h-4 w-4" />
              {submitting ? "מתכנן ומשגר..." : "שגר מטרה לסוכן ה-AI"}
            </button>
          </div>
        </form>
      </div>

      {/* Active Job Live Banner (if any job exists) */}
      {activeJob && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-3">
              <span
                className={`inline-flex h-2.5 w-2.5 rounded-full ${
                  activeJob.status === "running"
                    ? "animate-pulse bg-[#3B82F6]"
                    : activeJob.status === "completed"
                    ? "bg-[#10B981]"
                    : "bg-slate-500"
                }`}
              />
              <div>
                <div className="flex items-center gap-2">
                  <span className="text-sm font-semibold text-slate-100">{activeJob.title}</span>
                  <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-300" dir="ltr">
                    {activeJob.id}
                  </span>
                </div>
                <div className="mt-0.5 text-xs text-slate-400">
                  עמדות מוקצות:{" "}
                  <span className="font-mono text-slate-200" dir="ltr">
                    {activeJob.assigned_node_ids.join(", ") || "—"}
                  </span>{" "}
                  | שיבושים שטופלו אוטונומית: {activeJob.disruptions_handled} | התערבויות ידניות:{" "}
                  <strong className="text-emerald-400">{activeJob.human_interventions}</strong>
                </div>
              </div>
            </div>
            <div className="flex items-center gap-4 text-xs">
              <div className="text-end">
                <div className="font-semibold text-slate-100" dir="ltr">
                  {activeJob.completed_docs} / {activeJob.total_docs} ({activeJob.progress_percent.toFixed(1)}%)
                </div>
                <div className="text-slate-400" dir="ltr">
                  {activeJob.throughput_docs_per_sec.toFixed(1)} docs/s
                  {activeJob.last_preemption_ms !== null
                    ? ` | Preempt: ${activeJob.last_preemption_ms.toFixed(0)}ms`
                    : ""}
                </div>
              </div>
              <button
                type="button"
                onClick={() => onNavigateTab("jobs")}
                className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-700"
              >
                פרטי משימה והשוואה
              </button>
            </div>
          </div>
          <div className="mt-3 h-2.5 w-full overflow-hidden rounded-full bg-slate-800">
            <div
              className="h-full rounded-full bg-gradient-to-l from-blue-500 to-emerald-400 transition-all duration-300"
              style={{ width: `${Math.min(100, activeJob.progress_percent)}%` }}
            />
          </div>
        </div>
      )}

      {/* Split Live Pulse: Quick Endpoint Strip + Latest AI Decisions */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Compact Endpoint Map Preview */}
        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 lg:col-span-7">
          <div className="mb-3 flex items-center justify-between">
            <h3 className="text-sm font-semibold text-slate-100">מצב עמדות חי (לחץ לפרטים ופעולות)</h3>
            <button
              type="button"
              onClick={() => onNavigateTab("nodes")}
              className="text-xs text-blue-400 hover:text-blue-300"
            >
              מפה מלאה ←
            </button>
          </div>
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-5">
            {nodes.map((node) => {
              const meta = STATUS_META[node.status] || STATUS_META.available;
              return (
                <button
                  key={node.node_id}
                  type="button"
                  onClick={() => onSelectNode(node.node_id)}
                  className={`flex flex-col rounded-lg border p-2.5 text-start transition hover:brightness-110 ${meta.bgClass} ${meta.borderClass}`}
                >
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-xs font-bold text-slate-100" dir="ltr">
                      {node.node_id}
                    </span>
                    <span
                      className="h-2.5 w-2.5 rounded-full"
                      style={{ backgroundColor: meta.dotStyle }}
                    />
                  </div>
                  <div className="mt-1 truncate text-[11px] text-slate-300">
                    {node.display_name_he}
                  </div>
                  <div className="mt-2 flex items-center justify-between text-[10px] text-slate-300" dir="ltr">
                    <span>{Math.round(node.cpu_percent)}% CPU</span>
                    <span>{Math.round(node.estimated_watts)}W</span>
                  </div>
                </button>
              );
            })}
          </div>
        </div>

        {/* Latest Hebrew AI Decisions */}
        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 lg:col-span-5">
          <div className="mb-3 flex items-center justify-between">
            <h3 className="text-sm font-semibold text-slate-100">החלטות אחרונות של סוכן ה-AI</h3>
            <button
              type="button"
              onClick={() => onNavigateTab("logs")}
              className="text-xs text-blue-400 hover:text-blue-300"
            >
              יומן מלא ←
            </button>
          </div>
          {agentLogs.length === 0 ? (
            <div className="rounded-lg border border-dashed border-slate-800 p-6 text-center text-xs text-slate-500">
              טרם נרשמו החלטות סוכן. שגר מטרה בעברית למעלה כדי לראות תכנון אוטונומי חי.
            </div>
          ) : (
            <div className="max-h-64 space-y-2.5 overflow-y-auto pe-1">
              {[...agentLogs]
                .reverse()
                .slice(0, 6)
                .map((log) => (
                  <div
                    key={log.id}
                    className={`rounded-lg border p-2.5 text-xs ${
                      log.plan_changed
                        ? "border-amber-500/40 bg-amber-500/5"
                        : "border-slate-800 bg-slate-950/60"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5">
                        {log.plan_changed && (
                          <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300">
                            תכנון מחדש
                          </span>
                        )}
                        <span
                          className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
                            log.policy_verdict === "approved"
                              ? "bg-emerald-500/15 text-emerald-300"
                              : log.policy_verdict === "blocked"
                              ? "bg-red-500/15 text-red-300"
                              : "bg-slate-800 text-slate-300"
                          }`}
                        >
                          {log.policy_verdict === "approved"
                            ? "אושר"
                            : log.policy_verdict === "blocked"
                            ? "נחסם"
                            : "תצפית"}
                        </span>
                      </div>
                      <span className="font-mono text-[10px] text-slate-500" dir="ltr">
                        {formatTimeLtr(log.timestamp)}
                      </span>
                    </div>
                    <p className="mt-1.5 font-medium text-slate-200">{log.decision_he}</p>
                    <p className="mt-0.5 text-[11px] text-slate-400">{log.outcome_he}</p>
                  </div>
                ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
