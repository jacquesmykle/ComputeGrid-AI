import React, { useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Award, BarChart3, Clock, FileCheck2, ListChecks, PlayCircle } from "lucide-react";
import { formatTimeLtr, type BenchmarkResponse, type JobInfo } from "../types";
import { Badge } from "./ui/Badge";
import { Button } from "./ui/Button";
import { EmptyState } from "./ui/EmptyState";
import { Ltr } from "./ui/Ltr";

interface JobsPanelProps {
  jobs: JobInfo[];
  benchmark: BenchmarkResponse | null;
  onUpdatePriority: (jobId: string, priority: JobInfo["priority"]) => Promise<any>;
  onRunBenchmark: (docCount?: number, deadlineSec?: number) => Promise<any>;
  onOpenReport: (jobId?: string) => Promise<any>;
  onNavigateToOverview: () => void;
}

const JOB_STATUS_META: Record<
  JobInfo["status"],
  { label: string; tone: "neutral" | "info" | "success" | "danger"; dot: string }
> = {
  queued: { label: "בתור", tone: "neutral", dot: "#64748B" },
  running: { label: "רץ כעת", tone: "info", dot: "#3B82F6" },
  completed: { label: "הושלם", tone: "success", dot: "#10B981" },
  cancelled: { label: "בוטל", tone: "danger", dot: "#EF4444" },
  failed: { label: "נכשל", tone: "danger", dot: "#EF4444" },
};

const BenchmarkTooltip: React.FC<any> = ({ active, payload, label }) => {
  if (!active || !payload || payload.length === 0) return null;
  return (
    <div
      dir="rtl"
      className="rounded-[8px] border border-[var(--border-default)] bg-elevated px-3 py-2 text-xs shadow-popover"
    >
      <div className="mb-1.5 font-semibold text-ink-primary">{label}</div>
      <div className="space-y-1">
        {payload.map((entry: any) => (
          <div key={entry.dataKey} className="flex items-center justify-between gap-4">
            <span className="flex items-center gap-1.5 text-ink-secondary">
              <span
                className="h-2 w-2 rounded-full"
                style={{ backgroundColor: entry.color }}
              />
              {entry.name}
            </span>
            <Ltr mono className="font-semibold text-ink-primary">
              {entry.value}
            </Ltr>
          </div>
        ))}
      </div>
    </div>
  );
};

export const JobsPanel: React.FC<JobsPanelProps> = ({
  jobs,
  benchmark,
  onUpdatePriority,
  onRunBenchmark,
  onOpenReport,
  onNavigateToOverview,
}) => {
  const [runningBench, setRunningBench] = useState(false);

  const handleBench = async () => {
    setRunningBench(true);
    try {
      await onRunBenchmark(500, 90);
    } finally {
      setRunningBench(false);
    }
  };

  const chartData = benchmark
    ? benchmark.modes.map((m) => ({
        name:
          m.mode === "unmanaged"
            ? "ללא ניהול"
            : m.mode === "rule_based"
            ? "חוקים קבועים"
            : "סוכן AI אוטונומי",
        "זמן השלמה בשניות": m.completion_time_sec,
        "אנרגיה ב-Wh": m.energy_per_job_wh,
        "חיסכון נטו באחוזים": m.net_energy_savings_pct,
      }))
    : [];

  return (
    <div className="space-y-5">
      {/* Jobs List Panel */}
      <section aria-label="משימות עיבוד מבוזר" className="panel overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4 py-3">
          <div>
            <h2 className="text-[13px] font-semibold text-ink-primary">
              משימות עיבוד מבוזר (ONNX Embeddings)
            </h2>
            <p className="text-[11px] text-ink-muted">
              מעקב חי אחר מקטעים, קצב עיבוד, עדיפויות וזמן משוער לסיום.
            </p>
          </div>
          <Badge tone="neutral">
            סה&quot;כ משימות: <Ltr mono className="ms-1">{jobs.length}</Ltr>
          </Badge>
        </div>

        <div className="p-4">
          {jobs.length === 0 ? (
            <EmptyState
              icon={<ListChecks className="h-4 w-4" />}
              title="טרם הורצו משימות עיבוד"
              description="עבור לסקירה המרכזית ושגר מטרת עיבוד בעברית (למשל 500 מסמכים) כדי לראות עיבוד ONNX מבוזר חי."
              action={
                <Button variant="primary" size="xs" onClick={onNavigateToOverview}>
                  עבור לשיגור מטרה
                </Button>
              }
            />
          ) : (
            <div className="divide-y divide-[var(--border-subtle)] rounded-[9px] border border-[var(--border-subtle)] bg-canvas/70">
              {jobs.map((job) => {
                const st = JOB_STATUS_META[job.status] || JOB_STATUS_META.queued;
                return (
                  <div key={job.id} className="space-y-3 p-4">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="min-w-0 space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-[13px] font-semibold text-ink-primary">
                            {job.title}
                          </span>
                          <Badge tone={st.tone} dotColor={st.dot} pulse={job.status === "running"}>
                            {st.label}
                          </Badge>
                          <Ltr mono className="text-[11px] text-ink-muted">
                            {job.id}
                          </Ltr>
                        </div>
                        <p className="line-clamp-1 text-xs text-ink-secondary">{job.goal_text_he}</p>
                      </div>

                      <div className="flex shrink-0 items-center gap-2">
                        <select
                          aria-label={`עדיפות משימה ${job.id}`}
                          value={job.priority}
                          onChange={(e) =>
                            onUpdatePriority(job.id, e.target.value as JobInfo["priority"])
                          }
                          className="h-8 rounded-[7px] border border-[var(--border-default)] bg-surface px-2.5 text-xs text-ink-primary focus:border-[#3B82F6] focus:outline-none"
                        >
                          <option value="low">עדיפות: נמוכה</option>
                          <option value="normal">עדיפות: רגילה</option>
                          <option value="high">עדיפות: גבוהה</option>
                          <option value="critical">עדיפות: קריטית</option>
                        </select>
                        {job.status === "completed" && (
                          <Button
                            variant="secondary"
                            size="sm"
                            icon={<FileCheck2 className="h-3.5 w-3.5 text-[#10B981]" />}
                            onClick={() => onOpenReport(job.id)}
                          >
                            דוח מסכם
                          </Button>
                        )}
                      </div>
                    </div>

                    {/* Progress Track */}
                    <div>
                      <div className="mb-1.5 flex items-center justify-between text-[11px] text-ink-secondary">
                        <span>
                          התקדמות:{" "}
                          <Ltr mono className="font-semibold text-ink-primary">
                            {job.completed_docs}/{job.total_docs}
                          </Ltr>{" "}
                          מסמכים (<Ltr mono>{job.completed_chunks}/{job.total_chunks}</Ltr> מקטעים)
                        </span>
                        <Ltr mono className="font-semibold text-[#60A5FA]">
                          {job.progress_percent.toFixed(1)}%
                        </Ltr>
                      </div>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-subtle">
                        <div
                          className="h-full rounded-full transition-[width] duration-300 ease-expo"
                          style={{
                            width: `${Math.min(100, job.progress_percent)}%`,
                            backgroundColor: job.status === "completed" ? "#10B981" : "#3B82F6",
                          }}
                        />
                      </div>
                    </div>

                    {/* Compact Metrics Row */}
                    <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5 text-[11px] text-ink-muted">
                      <span>
                        קצב:{" "}
                        <Ltr mono className="text-ink-primary">
                          {job.throughput_docs_per_sec.toFixed(1)} docs/s
                        </Ltr>
                      </span>
                      <span className="inline-flex items-center gap-1">
                        <Clock className="h-3 w-3" aria-hidden="true" />
                        ETA:{" "}
                        <Ltr mono className="text-ink-primary">
                          {job.eta_sec !== null ? `${job.eta_sec.toFixed(0)}s` : "—"}
                        </Ltr>
                      </span>
                      <span>
                        עמדות:{" "}
                        <Ltr mono className="text-[#93C5FD]">
                          {job.assigned_node_ids.join(", ") || "—"}
                        </Ltr>
                      </span>
                      <span>
                        אנרגיה / חיסכון:{" "}
                        <Ltr mono className="text-[#34D399]">
                          {job.energy_consumed_wh.toFixed(2)}Wh · ₪{job.savings_ils.toFixed(4)}
                        </Ltr>
                      </span>
                      <span>
                        שיבושים / ידני:{" "}
                        <Ltr mono className="text-ink-primary">
                          {job.disruptions_handled} / {job.human_interventions}
                        </Ltr>
                      </span>
                      <Ltr mono className="ms-auto text-ink-faint">
                        {formatTimeLtr(job.created_at)}
                      </Ltr>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </section>

      {/* 3-Mode Benchmark Section */}
      <section aria-label="השוואת 3 מצבי הפעלה" className="panel overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-subtle)] px-4 py-3">
          <div className="flex items-center gap-2.5">
            <BarChart3 className="h-4 w-4 text-[#3B82F6]" aria-hidden="true" />
            <div>
              <h2 className="text-[13px] font-semibold text-ink-primary">
                השוואת 3 מצבי הפעלה · <Ltr className="font-normal text-ink-secondary">3-Mode Benchmark</Ltr>
              </h2>
              <p className="text-[11px] text-ink-muted">
                מדידת הערך של סוכן ה-AI האוטונומי מול אוטומציה סטטית ומצב ללא ניהול על 500 מסמכים.
              </p>
            </div>
          </div>
          <Button
            variant="primary"
            size="sm"
            loading={runningBench}
            icon={<PlayCircle className="h-3.5 w-3.5" />}
            onClick={handleBench}
          >
            הרץ השוואת 3 מצבים
          </Button>
        </div>

        <div className="p-4">
          {!benchmark ? (
            <EmptyState
              icon={<BarChart3 className="h-4 w-4" />}
              title="טרם הופקה השוואת 3 מצבים"
              description="הפעל את ההשוואה כדי למדוד זמן השלמה, תפוקה, תגובה למשתמש, צריכת Wh ועלות ב-₪ מול חלופות בסיס."
              action={
                <Button variant="primary" size="xs" loading={runningBench} onClick={handleBench}>
                  הרץ השוואה כעת
                </Button>
              }
            />
          ) : (
            <div className="space-y-4">
              <div className="flex items-start gap-2.5 rounded-[8px] border border-[var(--status-available-border)] bg-[var(--status-available-bg)] px-3.5 py-2.5 text-xs text-[#A7F3D0]">
                <Award className="mt-0.5 h-4 w-4 shrink-0 text-[#10B981]" aria-hidden="true" />
                <span className="leading-relaxed">{benchmark.summary_he}</span>
              </div>

              {/* Table */}
              <div className="overflow-x-auto rounded-[9px] border border-[var(--border-subtle)]">
                <table className="w-full text-start text-xs">
                  <thead className="border-b border-[var(--border-subtle)] bg-canvas text-[11px] font-medium text-ink-muted">
                    <tr>
                      <th className="px-3.5 py-2.5 text-start">מצב הפעלה</th>
                      <th className="px-3 py-2.5 text-center">זמן השלמה</th>
                      <th className="px-3 py-2.5 text-center">קצב (docs/s)</th>
                      <th className="px-3 py-2.5 text-center">ניצולת</th>
                      <th className="px-3 py-2.5 text-center">תגובה למשתמש</th>
                      <th className="px-3 py-2.5 text-center">אנרגיה (Wh)</th>
                      <th className="px-3 py-2.5 text-center">חיסכון נטו</th>
                      <th className="px-3 py-2.5 text-center">עלות (₪)</th>
                      <th className="px-3 py-2.5 text-center">ידני</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-subtle)]">
                    {benchmark.modes.map((m) => {
                      const isAi = m.mode === "autonomous_ai";
                      return (
                        <tr
                          key={m.mode}
                          className={isAi ? "bg-[var(--status-processing-bg)]" : "bg-surface"}
                        >
                          <td className="px-3.5 py-3">
                            <div
                              className={`font-semibold ${
                                isAi ? "text-[#93C5FD]" : "text-ink-primary"
                              }`}
                            >
                              {m.label_he}
                            </div>
                            <div className="mt-0.5 text-[11px] text-ink-muted">
                              {m.description_he}
                            </div>
                          </td>
                          <td className="px-3 py-3 text-center">
                            <Ltr mono className="text-ink-primary">
                              {m.completion_time_sec}s
                            </Ltr>
                          </td>
                          <td className="px-3 py-3 text-center">
                            <Ltr mono className="text-ink-primary">
                              {m.throughput_docs_per_sec}
                            </Ltr>
                          </td>
                          <td className="px-3 py-3 text-center">
                            <Ltr mono className="text-ink-primary">
                              {m.resource_utilization_pct}%
                            </Ltr>
                          </td>
                          <td className="px-3 py-3 text-center">
                            <Ltr
                              mono
                              className={`font-semibold ${
                                m.user_return_response_ms < 1000
                                  ? "text-[#34D399]"
                                  : "text-[#FCD34D]"
                              }`}
                            >
                              {Math.round(m.user_return_response_ms)}ms
                            </Ltr>
                          </td>
                          <td className="px-3 py-3 text-center">
                            <Ltr mono className="text-ink-primary">
                              {m.energy_per_job_wh.toFixed(2)}
                            </Ltr>
                          </td>
                          <td className="px-3 py-3 text-center">
                            <Ltr
                              mono
                              className={`font-semibold ${
                                isAi ? "text-[#34D399]" : "text-ink-secondary"
                              }`}
                            >
                              {m.net_energy_savings_pct.toFixed(1)}%
                            </Ltr>
                          </td>
                          <td className="px-3 py-3 text-center">
                            <Ltr mono className="text-ink-primary">
                              ₪{m.cost_per_job_ils.toFixed(4)}
                            </Ltr>
                          </td>
                          <td className="px-3 py-3 text-center">
                            <Ltr
                              mono
                              className={`font-bold ${
                                m.human_interventions === 0 ? "text-[#34D399]" : "text-[#FCA5A5]"
                              }`}
                            >
                              {m.human_interventions}
                            </Ltr>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {/* Chronological / Categorical Chart in explicit LTR wrapper with RTL Tooltip */}
              <div
                dir="ltr"
                className="h-64 w-full rounded-[9px] border border-[var(--border-subtle)] bg-canvas p-3"
              >
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={chartData} margin={{ top: 10, right: 16, left: 0, bottom: 4 }}>
                    <CartesianGrid
                      vertical={false}
                      stroke="rgba(255,255,255,0.06)"
                      strokeDasharray="3 3"
                    />
                    <XAxis
                      dataKey="name"
                      stroke="#7C8396"
                      tick={{ fill: "#A6ACB8", fontSize: 12 }}
                      axisLine={{ stroke: "rgba(255,255,255,0.08)" }}
                      tickLine={false}
                    />
                    <YAxis
                      stroke="#7C8396"
                      tick={{ fill: "#7C8396", fontSize: 11 }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <Tooltip content={<BenchmarkTooltip />} cursor={{ fill: "rgba(255,255,255,0.03)" }} />
                    <Legend wrapperStyle={{ fontSize: 11, color: "#A6ACB8" }} />
                    <Bar dataKey="זמן השלמה בשניות" fill="#3B82F6" radius={[4, 4, 0, 0]} maxBarSize={36} />
                    <Bar dataKey="אנרגיה ב-Wh" fill="#F59E0B" radius={[4, 4, 0, 0]} maxBarSize={36} />
                    <Bar dataKey="חיסכון נטו באחוזים" fill="#10B981" radius={[4, 4, 0, 0]} maxBarSize={36} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>
          )}
        </div>
      </section>
    </div>
  );
};
