import React, { useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  ChartNoAxesColumn,
  CheckCircle2,
  Clock,
  FileText,
  Info,
  Loader2,
  Plus,
  Server,
  XCircle,
} from "lucide-react";
import type { BenchmarkResponse, FleetSummaryV2, JobInfo } from "../types";
import { formatTimeLtr } from "../types";
import {
  dataLabelHe,
  renderMixedHebrew,
  siteLabelHe,
  taskTypeLabelHe,
  unitLabelHe,
} from "../utils/hebrewFormat";
import { Button } from "./ui/Button";
import { Ltr } from "./ui/Ltr";

interface JobsPanelProps {
  jobs: JobInfo[];
  benchmark: BenchmarkResponse | null;
  fleetSummaryV2: FleetSummaryV2 | null;
  canOperate: boolean;
  onUpdatePriority: (jobId: string, priority: JobInfo["priority"]) => Promise<any>;
  onRunBenchmark: (docCount?: number, deadlineSec?: number) => Promise<any>;
  onOpenReport: (jobId?: string) => Promise<any>;
  onOpenNewJob: () => void;
  onSelectJob: (job: JobInfo) => void;
  topologyDisclosureHe?: string;
}

const PRIORITY_OPTIONS: Array<{ value: JobInfo["priority"]; label: string }> = [
  { value: "low", label: "נמוכה" },
  { value: "normal", label: "רגילה" },
  { value: "high", label: "גבוהה" },
  { value: "critical", label: "קריטית" },
];

function JobStatusText({ status }: { status: JobInfo["status"] }) {
  if (status === "completed") {
    return (
      <span className="cg-status text-[var(--good)]">
        <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
        הושלמה
      </span>
    );
  }
  if (status === "running") {
    return (
      <span className="cg-status text-[var(--accent)]">
        <Loader2 className="h-4 w-4 shrink-0 animate-spin" aria-hidden="true" />
        בעיבוד
      </span>
    );
  }
  if (status === "queued") {
    return (
      <span className="cg-status text-[var(--muted)]">
        <Clock className="h-4 w-4 shrink-0" aria-hidden="true" />
        בהמתנה
      </span>
    );
  }
  return (
    <span className="cg-status text-[var(--bad)]">
      <XCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
      {status === "cancelled" ? "בוטלה" : "נכשלה"}
    </span>
  );
}

function RtlAxisTick({ x, y, payload }: any) {
  return (
    <text
      x={x}
      y={Number(y) + 14}
      textAnchor="middle"
      fill="var(--muted)"
      fontSize={13}
      direction="rtl"
      unicodeBidi="isolate"
    >
      {payload?.value}
    </text>
  );
}

function BenchmarkTooltip({ active, payload }: any) {
  if (!active || !payload?.length) return null;
  const row = payload[0]?.payload;
  if (!row) return null;
  return (
    <div
      dir="rtl"
      className="rounded-[7px] px-[13px] py-[9px] text-[13px] leading-[1.65]"
      style={{
        backgroundColor: "var(--ink)",
        color: "var(--paper)",
        boxShadow: "0 4px 16px rgba(8, 23, 46, 0.18)",
      }}
    >
      <div className="font-semibold">{row.label}</div>
      <div>
        זמן סיום: <Ltr className="font-semibold">{row.timeSec} s</Ltr>
      </div>
      <div>
        אנרגיה למשימה: <Ltr className="font-semibold">{row.energyWh} Wh</Ltr>
      </div>
    </div>
  );
}

export const JobsPanel: React.FC<JobsPanelProps> = ({
  jobs,
  benchmark,
  fleetSummaryV2,
  canOperate,
  onUpdatePriority,
  onRunBenchmark,
  onOpenReport,
  onOpenNewJob,
  onSelectJob,
  topologyDisclosureHe,
}) => {
  const [runningBench, setRunningBench] = useState(false);

  const activeJobs = jobs.filter((j) => j.status === "running" || j.status === "queued");
  const historyJobs = jobs.filter((j) => j.status !== "running" && j.status !== "queued");
  const workByType = Object.entries(fleetSummaryV2?.completed_work_by_type || {});

  const handleBenchmark = async () => {
    setRunningBench(true);
    try {
      await onRunBenchmark(500, 90);
    } finally {
      setRunningBench(false);
    }
  };

  const benchChartData = benchmark
    ? benchmark.modes.map((m) => ({
        label: m.label_he,
        shortLabel:
          m.mode === "autonomous_ai"
            ? "סוכן AI"
            : m.mode === "rule_based"
              ? "חוקים קבועים"
              : "ללא ניהול",
        timeSec: Number(m.completion_time_sec.toFixed(1)),
        energyWh: Number(m.energy_per_job_wh.toFixed(2)),
      }))
    : [];

  return (
    <div className="cg-page">
      <div className="cg-page-scroll">
        <div className="cg-wrap">
          {/* Live Running / Queued Work (Pinned Panel Header, Bounded Scrollable List) */}
          {activeJobs.length > 0 && (
            <section className="cg-panel mb-[var(--g)] overflow-hidden" aria-label="משימות פעילות">
              <div className="cg-panel-head flex-wrap">
                <div className="flex flex-wrap items-center gap-3">
                  <h2 className="cg-h2">עבודה פעילה כעת</h2>
                  <span className="cg-status text-[13px] font-medium text-[var(--accent)]">
                    <i className="cg-dot blue" aria-hidden="true" />
                    עיבוד מבוזר חי (<Ltr>{activeJobs.length}</Ltr>)
                  </span>
                </div>
                {canOperate && (
                  <Button
                    variant="primary"
                    size="sm"
                    icon={<Plus className="h-4 w-4" />}
                    onClick={onOpenNewJob}
                  >
                    משימה חדשה
                  </Button>
                )}
              </div>

              <div className="max-h-[300px] divide-y divide-[var(--rule)] overflow-y-auto border-t border-[var(--rule)]">
                {activeJobs.map((job) => (
                  <div key={job.id} className="px-[var(--pad)] py-4">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="flex flex-wrap items-center gap-2.5">
                        <button
                          type="button"
                          onClick={() => onSelectJob(job)}
                          className="cursor-pointer border-0 bg-transparent p-0 text-[15.5px] font-semibold text-[var(--ink)] hover:text-[var(--accent)]"
                        >
                          {renderMixedHebrew(job.title)}
                        </button>
                        <span className="cg-pill blue">
                          {taskTypeLabelHe(job.task_type)}
                          {job.executor_version && (
                            <Ltr className="text-[11px] opacity-80">{job.executor_version}</Ltr>
                          )}
                        </span>
                        {job.data_label && <span className="cg-pill">{dataLabelHe(job.data_label)}</span>}
                        {job.demand_id && (
                          <span className="cg-pill ok">
                            <Server className="h-3 w-3" aria-hidden="true" />
                            <Ltr>{job.demand_id}</Ltr>
                          </span>
                        )}
                        <Ltr className="text-[12.5px] text-[var(--soft)]">{job.id}</Ltr>
                        <JobStatusText status={job.status} />
                      </div>

                      <div className="flex flex-wrap items-center gap-4 text-[13.5px] text-[var(--muted)]">
                        {canOperate && (
                          <label className="flex items-center gap-2 text-[13px]">
                            <span>עדיפות</span>
                            <select
                              value={job.priority}
                              onChange={(e) =>
                                onUpdatePriority(job.id, e.target.value as JobInfo["priority"])
                              }
                              className="cg-input py-1 text-[13px]"
                            >
                              {PRIORITY_OPTIONS.map((o) => (
                                <option key={o.value} value={o.value}>
                                  {o.label}
                                </option>
                              ))}
                            </select>
                          </label>
                        )}
                        <span className="font-medium text-[var(--ink)]">
                          <Ltr>
                            {job.completed_docs} / {job.total_docs}
                          </Ltr>{" "}
                          {unitLabelHe(job.unit_label)}
                        </span>
                        <Ltr>{job.throughput_docs_per_sec.toFixed(1)}/s</Ltr>
                        {job.eta_sec != null && (
                          <span>
                            ETA <Ltr>{Math.round(job.eta_sec)}s</Ltr>
                          </span>
                        )}
                      </div>
                    </div>

                    {job.waiting_reason_he && (
                      <div className="mt-2 rounded-[6px] bg-[var(--wash)] px-3 py-1.5 text-[13px] text-[var(--warn)]">
                        {renderMixedHebrew(job.waiting_reason_he)}
                      </div>
                    )}

                    <div
                      className="mt-3 h-[6px] w-full overflow-hidden rounded-full bg-[var(--track)]"
                      role="progressbar"
                      aria-valuenow={Math.round(job.progress_percent)}
                      aria-valuemin={0}
                      aria-valuemax={100}
                    >
                      <div
                        className="h-full rounded-full bg-[var(--blue)] transition-all duration-300"
                        style={{ width: `${Math.min(100, Math.max(2, job.progress_percent))}%` }}
                      />
                    </div>

                    <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[12.5px] text-[var(--muted)]">
                      <span>
                        אתרים:{" "}
                        {job.allowed_sites.length > 0 ? job.allowed_sites.map(siteLabelHe).join(", ") : "כל האתרים"} · עמדות:{" "}
                        <Ltr>{job.assigned_node_ids.join(", ") || "ממתין להצעה"}</Ltr>
                      </span>
                      <span>
                        מקטעים: <Ltr>{job.completed_chunks}/{job.total_chunks}</Ltr> · חזרות:{" "}
                        <Ltr>{job.retry_count}</Ltr> · העברות: <Ltr>{job.transfer_count}</Ltr>
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </section>
          )}

          {/* Job History Table (Pinned Panel Head + Sticky Table Column Headers) */}
          <section className="cg-panel overflow-hidden">
            <div className="cg-panel-head flex-wrap">
              <div className="flex flex-wrap items-center gap-3">
                <h2 className="cg-h2">היסטוריית משימות</h2>
                {workByType.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5">
                    {workByType.map(([t, st]) => (
                      <span key={t} className="cg-pill text-[11.5px]">
                        {taskTypeLabelHe(t)}: <Ltr>{st.items_completed}</Ltr> {unitLabelHe(st.unit_label)}
                      </span>
                    ))}
                  </div>
                )}
              </div>

              {canOperate && activeJobs.length === 0 && (
                <Button
                  variant="primary"
                  size="sm"
                  icon={<Plus className="h-4 w-4" />}
                  onClick={onOpenNewJob}
                >
                  משימה חדשה
                </Button>
              )}
            </div>

            {historyJobs.length === 0 ? (
              <div className="border-t border-[var(--rule)] px-[var(--pad)] py-12 text-center text-[15px] text-[var(--muted)]">
                טרם הושלמו משימות באשכול. לחץ על ״משימה חדשה״ להרצת עיבוד מבוזר באחת מ-6 משפחות השרתים.
              </div>
            ) : (
              <div className="cg-table-frame cg-table-bounded">
                <table className="cg-table" aria-label="היסטוריית משימות">
                  <thead>
                    <tr>
                      <th>משימה וסוג עומס</th>
                      <th>מצב</th>
                      <th className="cg-hide-small">התקדמות (יחידות)</th>
                      <th className="cg-hide-med">סיווג / מקור</th>
                      <th className="cg-hide-med">אתרים</th>
                      <th>אנרגיה</th>
                      <th className="end">סיום</th>
                      <th aria-label="דוח" />
                    </tr>
                  </thead>
                  <tbody>
                    {historyJobs.map((job) => (
                      <tr
                        key={job.id}
                        className="cg-row-click"
                        onClick={() => onSelectJob(job)}
                      >
                        <td>
                          <div className="flex flex-wrap items-center gap-2">
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                onSelectJob(job);
                              }}
                              className="cursor-pointer border-0 bg-transparent p-0 font-medium text-[var(--ink)] hover:text-[var(--accent)]"
                            >
                              {renderMixedHebrew(job.title)}
                            </button>
                            <span className="cg-pill text-[11px]">
                              {taskTypeLabelHe(job.task_type)}
                              {job.executor_version && <Ltr>{job.executor_version}</Ltr>}
                            </span>
                          </div>
                          <small className="block text-[12px] text-[var(--soft)]">
                            <Ltr>{job.id}</Ltr>
                            {job.result_digest && (
                              <>
                                {" "}
                                · digest <Ltr>{job.result_digest.slice(0, 12)}</Ltr>
                              </>
                            )}
                          </small>
                        </td>
                        <td>
                          <JobStatusText status={job.status} />
                        </td>
                        <td className="cg-hide-small">
                          <Ltr>
                            {job.completed_docs} / {job.total_docs}
                          </Ltr>{" "}
                          <span className="text-[12.5px] text-[var(--muted)]">
                            {unitLabelHe(job.unit_label)}
                          </span>
                          {job.repeated_docs_count > 0 && (
                            <small className="ms-1 text-[11.5px] text-[var(--soft)]">
                              (+<Ltr>{job.repeated_docs_count}</Ltr> חוזרים)
                            </small>
                          )}
                        </td>
                        <td className="cg-hide-med">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="cg-pill text-[11px]">{dataLabelHe(job.data_label)}</span>
                            {job.demand_id && (
                              <span className="cg-pill ok text-[11px]">
                                <Ltr>{job.demand_id}</Ltr>
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="cg-hide-med">
                          {job.selected_sites.length > 0
                            ? job.selected_sites.map(siteLabelHe).join(", ")
                            : job.allowed_sites.length > 0
                              ? job.allowed_sites.map(siteLabelHe).join(", ")
                              : "—"}
                        </td>
                        <td>
                          <Ltr>{job.energy_consumed_wh.toFixed(2)} Wh</Ltr>
                        </td>
                        <td className="end">
                          <Ltr>{formatTimeLtr(job.completed_at || job.started_at || job.created_at)}</Ltr>
                        </td>
                        <td className="end">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              onOpenReport(job.id);
                            }}
                            className="cg-btn plain"
                          >
                            <FileText className="h-4 w-4" aria-hidden="true" />
                            דוח
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* Honest 3-Mode Benchmark Section */}
          {!benchmark ? (
            <section className="cg-panel cg-gap-top flex flex-wrap items-center justify-between gap-4 p-[var(--pad)]">
              <div>
                <h2 className="cg-h2">השוואת מצבי הפעלה (מודל השוואתי)</h2>
                <p className="mt-[5px] text-[14px] text-[var(--muted)]">
                  השוואה תחת כללי בטיחות זהים בין הפעלה ללא ניהול, חוקים קבועים וסוכן AI — כולל מדדי זמן עצירה מדודים.
                </p>
              </div>
              {canOperate && (
                <Button
                  variant="secondary"
                  loading={runningBench}
                  icon={<ChartNoAxesColumn className="h-[18px] w-[18px]" />}
                  onClick={handleBenchmark}
                >
                  השוואת מצבים
                </Button>
              )}
            </section>
          ) : (
            <section className="cg-panel cg-gap-top overflow-hidden">
              <div className="cg-panel-head flex-wrap">
                <div>
                  <h2 className="cg-h2">השוואת מצבי הפעלה (מודל השוואתי)</h2>
                  <p className="mt-1 text-[13.5px] text-[var(--muted)]">
                    {renderMixedHebrew(benchmark.summary_he)}
                  </p>
                </div>
                {canOperate && (
                  <Button
                    variant="secondary"
                    size="sm"
                    loading={runningBench}
                    icon={<ChartNoAxesColumn className="h-4 w-4" />}
                    onClick={handleBenchmark}
                  >
                    הרצה מחדש
                  </Button>
                )}
              </div>

              <div className="cg-table-frame cg-table-bounded">
                <table className="cg-table" aria-label="השוואת שלושת מצבי ההפעלה">
                  <thead>
                    <tr>
                      <th>מצב הפעלה</th>
                      <th>זמן סיום</th>
                      <th>קצב עיבוד</th>
                      <th>ניצולת</th>
                      <th>תגובה למשתמש</th>
                      <th>אנרגיה</th>
                      <th>הפרש מול בסיס</th>
                      <th>עלות</th>
                      <th className="end">התערבות ידנית</th>
                    </tr>
                  </thead>
                  <tbody>
                    {benchmark.modes.map((m) => {
                      const isAi = m.mode === "autonomous_ai";
                      return (
                        <tr
                          key={m.mode}
                          style={isAi ? { backgroundColor: "var(--tint)" } : undefined}
                        >
                          <td className={`font-semibold ${isAi ? "text-[var(--accent)]" : "text-[var(--ink)]"}`}>
                            {m.label_he}
                          </td>
                          <td>
                            <Ltr>{m.completion_time_sec.toFixed(1)} s</Ltr>
                          </td>
                          <td>
                            <Ltr>{m.throughput_docs_per_sec.toFixed(1)} docs/s</Ltr>
                          </td>
                          <td>
                            <Ltr>{m.resource_utilization_pct.toFixed(0)}%</Ltr>
                          </td>
                          <td>
                            {m.user_return_response_ms != null ? (
                              <Ltr>{Math.round(m.user_return_response_ms)} ms</Ltr>
                            ) : (
                              <span className="text-[var(--soft)]">לא נמדד</span>
                            )}
                          </td>
                          <td>
                            <Ltr>{m.energy_per_job_wh.toFixed(2)} Wh</Ltr>
                          </td>
                          <td
                            className={
                              m.net_energy_savings_pct > 0
                                ? "font-semibold text-[var(--good)]"
                                : m.net_energy_savings_pct < 0
                                  ? "text-[var(--warn)]"
                                  : ""
                            }
                          >
                            <Ltr>{m.net_energy_savings_pct.toFixed(1)}%</Ltr>
                          </td>
                          <td>
                            <Ltr>₪{m.cost_per_job_ils.toFixed(4)}</Ltr>
                          </td>
                          <td className="end">
                            <Ltr>{m.human_interventions}</Ltr>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {benchmark.measured_worker_stop_latency && (
                <div className="flex flex-wrap items-center gap-4 border-t border-[var(--rule)] bg-[var(--wash)] px-[var(--pad)] py-3 text-[13px] text-[var(--muted)]">
                  <span>
                    עצירה מקומית בעמדה (מדוד):{" "}
                    {benchmark.measured_worker_stop_latency.sample_count > 0 ? (
                      <Ltr className="font-medium text-[var(--ink)]">
                        p50={benchmark.measured_worker_stop_latency.p50_ms}ms · p95=
                        {benchmark.measured_worker_stop_latency.p95_ms}ms (n=
                        {benchmark.measured_worker_stop_latency.sample_count})
                      </Ltr>
                    ) : (
                      <span>לא נמדד (n=0)</span>
                    )}
                  </span>
                  {benchmark.measured_end_to_end_stop_latency && (
                    <span>
                      עצירה מקצה לקצה:{" "}
                      {benchmark.measured_end_to_end_stop_latency.sample_count > 0 ? (
                        <Ltr className="font-medium text-[var(--ink)]">
                          p50={benchmark.measured_end_to_end_stop_latency.p50_ms}ms · p95=
                          {benchmark.measured_end_to_end_stop_latency.p95_ms}ms (n=
                          {benchmark.measured_end_to_end_stop_latency.sample_count})
                        </Ltr>
                      ) : (
                        <span>לא נמדד (n=0)</span>
                      )}
                    </span>
                  )}
                </div>
              )}

              {/* Clean Comparison Bar Chart */}
              <div className="border-t border-[var(--rule)] px-[var(--pad)] py-5">
                <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
                  <span className="text-[14px] font-medium text-[var(--ink)]">
                    השוואת זמן סיום (<Ltr>s</Ltr>) וצריכת אנרגיה (<Ltr>Wh</Ltr>)
                  </span>
                  <div className="cg-key mt-0">
                    <span>
                      <i style={{ borderColor: "var(--graph)" }} />
                      זמן סיום (<Ltr>s</Ltr>)
                    </span>
                    <span>
                      <i style={{ borderColor: "var(--ok)" }} />
                      אנרגיה (<Ltr>Wh</Ltr>)
                    </span>
                  </div>
                </div>

                <div className="h-[210px] w-full" dir="ltr">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={benchChartData} margin={{ top: 8, right: 16, left: 0, bottom: 4 }} barGap={10}>
                      <CartesianGrid vertical={false} stroke="var(--line)" strokeDasharray="3 4" />
                      <XAxis
                        dataKey="shortLabel"
                        tick={<RtlAxisTick />}
                        axisLine={{ stroke: "var(--line)" }}
                        tickLine={false}
                        tickMargin={8}
                      />
                      <YAxis
                        width={42}
                        tick={{ fill: "var(--soft)", fontSize: 12 }}
                        axisLine={false}
                        tickLine={false}
                      />
                      <Tooltip content={<BenchmarkTooltip />} cursor={{ fill: "var(--wash)" }} />
                      <Bar dataKey="timeSec" name="זמן סיום" fill="var(--graph)" radius={[5, 5, 0, 0]} maxBarSize={44} />
                      <Bar dataKey="energyWh" name="אנרגיה" fill="var(--ok)" radius={[5, 5, 0, 0]} maxBarSize={44} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </div>
            </section>
          )}

          <footer className="cg-source">
            <Info className="h-[15px] w-[15px] shrink-0" aria-hidden="true" />
            <span>
              {topologyDisclosureHe ||
                "תמיכה ב-7 מנועי ביצוע מאושרים across 6 משפחות שרתי DC עם חתימות SHA-256 מאומתות לכל פלט."}
            </span>
          </footer>
        </div>
      </div>
    </div>
  );
};
