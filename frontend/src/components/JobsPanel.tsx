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
import { Award, BarChart3, Clock, FileCheck2, PlayCircle, RefreshCw } from "lucide-react";
import { formatTimeLtr, type BenchmarkResponse, type JobInfo } from "../types";

interface JobsPanelProps {
  jobs: JobInfo[];
  benchmark: BenchmarkResponse | null;
  onUpdatePriority: (jobId: string, priority: JobInfo["priority"]) => Promise<any>;
  onRunBenchmark: (docCount?: number, deadlineSec?: number) => Promise<any>;
  onOpenReport: (jobId?: string) => Promise<any>;
}

const JOB_STATUS_HE: Record<JobInfo["status"], { label: string; cls: string }> = {
  queued: { label: "בתור", cls: "bg-slate-700 text-slate-200" },
  running: { label: "רץ כעת", cls: "bg-[#3B82F6]/20 text-[#60A5FA]" },
  completed: { label: "הושלם", cls: "bg-[#10B981]/20 text-[#34D399]" },
  cancelled: { label: "בוטל", cls: "bg-red-500/20 text-red-300" },
  failed: { label: "נכשל", cls: "bg-red-500/20 text-red-300" },
};

export const JobsPanel: React.FC<JobsPanelProps> = ({
  jobs,
  benchmark,
  onUpdatePriority,
  onRunBenchmark,
  onOpenReport,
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
        "זמן השלמה (שניות)": m.completion_time_sec,
        "אנרגיה למשימה (Wh)": m.energy_per_job_wh,
        "חיסכון נטו (%)": m.net_energy_savings_pct,
      }))
    : [];

  return (
    <div className="space-y-6">
      {/* Active & Historical Jobs */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-5">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-slate-100">ניהול משימות עיבוד מבוזר</h2>
            <p className="text-xs text-slate-400">
              מעקב חי אחר התקדמות מקטעי ONNX Embeddings, קצב מסמכים לשנייה, עדיפות ו-ETA.
            </p>
          </div>
          <span className="rounded-lg bg-slate-800 px-3 py-1 text-xs text-slate-300">
            סה&quot;כ משימות: <strong dir="ltr">{jobs.length}</strong>
          </span>
        </div>

        {jobs.length === 0 ? (
          <div className="rounded-lg border border-dashed border-slate-800 p-8 text-center text-sm text-slate-500">
            אין עדיין משימות. עבור לסקירה המרכזית ושגר מטרת עיבוד בעברית (למשל 500 מסמכים).
          </div>
        ) : (
          <div className="space-y-3">
            {jobs.map((job) => {
              const st = JOB_STATUS_HE[job.status] || JOB_STATUS_HE.queued;
              return (
                <div
                  key={job.id}
                  className="rounded-xl border border-slate-800 bg-slate-950/70 p-4"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-semibold text-slate-100">{job.title}</span>
                        <span className={`rounded px-2 py-0.5 text-[11px] font-semibold ${st.cls}`}>
                          {st.label}
                        </span>
                        <span className="font-mono text-xs text-slate-500" dir="ltr">
                          {job.id}
                        </span>
                      </div>
                      <p className="text-xs text-slate-400">{job.goal_text_he}</p>
                    </div>

                    <div className="flex items-center gap-2">
                      <select
                        value={job.priority}
                        onChange={(e) =>
                          onUpdatePriority(job.id, e.target.value as JobInfo["priority"])
                        }
                        className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-200"
                      >
                        <option value="low">עדיפות: נמוכה</option>
                        <option value="normal">עדיפות: רגילה</option>
                        <option value="high">עדיפות: גבוהה</option>
                        <option value="critical">עדיפות: קריטית</option>
                      </select>
                      {job.status === "completed" && (
                        <button
                          type="button"
                          onClick={() => onOpenReport(job.id)}
                          className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600/20 px-3 py-1.5 text-xs font-medium text-emerald-300 hover:bg-emerald-600/30"
                        >
                          <FileCheck2 className="h-3.5 w-3.5" />
                          דוח מסכם
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Progress Bar */}
                  <div className="mt-3">
                    <div className="mb-1 flex justify-between text-xs text-slate-300">
                      <span>
                        התקדמות: <strong dir="ltr">{job.completed_docs}/{job.total_docs}</strong> מסמכים (
                        <span dir="ltr">{job.completed_chunks}/{job.total_chunks}</span> מקטעים)
                      </span>
                      <span className="font-mono font-semibold text-blue-300" dir="ltr">
                        {job.progress_percent.toFixed(1)}%
                      </span>
                    </div>
                    <div className="h-2 w-full overflow-hidden rounded-full bg-slate-800">
                      <div
                        className="h-full rounded-full bg-gradient-to-l from-blue-500 to-emerald-400 transition-all duration-300"
                        style={{ width: `${Math.min(100, job.progress_percent)}%` }}
                      />
                    </div>
                  </div>

                  {/* Metrics Row */}
                  <div className="mt-3 grid grid-cols-2 gap-2 text-xs text-slate-400 sm:grid-cols-5">
                    <div>
                      קצב:{" "}
                      <span className="font-mono text-slate-100" dir="ltr">
                        {job.throughput_docs_per_sec.toFixed(1)} docs/s
                      </span>
                    </div>
                    <div className="flex items-center gap-1">
                      <Clock className="h-3.5 w-3.5 text-slate-500" />
                      ETA:{" "}
                      <span className="font-mono text-slate-100" dir="ltr">
                        {job.eta_sec !== null ? `${job.eta_sec.toFixed(0)}s` : "—"}
                      </span>
                    </div>
                    <div>
                      עמדות:{" "}
                      <span className="font-mono text-blue-300" dir="ltr">
                        {job.assigned_node_ids.join(", ") || "—"}
                      </span>
                    </div>
                    <div>
                      אנרגיה/חיסכון:{" "}
                      <span className="font-mono text-emerald-300" dir="ltr">
                        {job.energy_consumed_wh.toFixed(2)}Wh (₪{job.savings_ils.toFixed(4)})
                      </span>
                    </div>
                    <div>
                      שיבושים/ידני:{" "}
                      <span className="font-mono text-slate-200" dir="ltr">
                        {job.disruptions_handled} / {job.human_interventions}
                      </span>{" "}
                      <span className="text-[10px] text-slate-500" dir="ltr">
                        ({formatTimeLtr(job.created_at)})
                      </span>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* 3-Mode Benchmark Comparison */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <BarChart3 className="h-5 w-5 text-blue-400" />
            <div>
              <h2 className="text-base font-semibold text-slate-100">
                השוואת 3 מצבי הפעלה (3-Mode Benchmark)
              </h2>
              <p className="text-xs text-slate-400">
                מדידת הערך האסטרטגי של סוכן ה-AI האוטונומי מול אוטומציה סטטית ומצב ללא ניהול על אצווה של 500 מסמכים.
              </p>
            </div>
          </div>
          <button
            type="button"
            disabled={runningBench}
            onClick={handleBench}
            className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
          >
            {runningBench ? (
              <RefreshCw className="h-4 w-4 animate-spin" />
            ) : (
              <PlayCircle className="h-4 w-4" />
            )}
            הרץ השוואת 3 מצבים
          </button>
        </div>

        {!benchmark ? (
          <div className="mt-4 rounded-lg border border-dashed border-slate-800 p-8 text-center text-sm text-slate-500">
            לחץ על &quot;הרץ השוואת 3 מצבים&quot; להפקת טבלת וגרף ההשוואה המלאים.
          </div>
        ) : (
          <div className="mt-5 space-y-5">
            <div className="flex items-start gap-2.5 rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3 text-xs text-emerald-200">
              <Award className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
              <span>{benchmark.summary_he}</span>
            </div>

            {/* Comparison Table */}
            <div className="overflow-x-auto rounded-lg border border-slate-800">
              <table className="w-full text-start text-xs">
                <thead className="bg-slate-950 text-slate-400">
                  <tr>
                    <th className="px-3 py-2.5 text-start">מצב הפעלה</th>
                    <th className="px-3 py-2.5 text-center">זמן השלמה (s)</th>
                    <th className="px-3 py-2.5 text-center">קצב (docs/s)</th>
                    <th className="px-3 py-2.5 text-center">ניצולת (%)</th>
                    <th className="px-3 py-2.5 text-center">תגובה למשתמש (ms)</th>
                    <th className="px-3 py-2.5 text-center">אנרגיה למשימה (Wh)</th>
                    <th className="px-3 py-2.5 text-center">חיסכון נטו (%)</th>
                    <th className="px-3 py-2.5 text-center">עלות (₪)</th>
                    <th className="px-3 py-2.5 text-center">התערבויות ידניות</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800 bg-slate-900/50">
                  {benchmark.modes.map((m) => {
                    const isAi = m.mode === "autonomous_ai";
                    return (
                      <tr key={m.mode} className={isAi ? "bg-blue-500/10" : ""}>
                        <td className="px-3 py-3">
                          <div className={`font-semibold ${isAi ? "text-blue-300" : "text-slate-100"}`}>
                            {m.label_he}
                          </div>
                          <div className="mt-0.5 text-[11px] text-slate-400">{m.description_he}</div>
                        </td>
                        <td className="px-3 py-3 text-center font-mono text-slate-100" dir="ltr">
                          {m.completion_time_sec}s
                        </td>
                        <td className="px-3 py-3 text-center font-mono text-slate-100" dir="ltr">
                          {m.throughput_docs_per_sec}
                        </td>
                        <td className="px-3 py-3 text-center font-mono text-slate-100" dir="ltr">
                          {m.resource_utilization_pct}%
                        </td>
                        <td
                          className={`px-3 py-3 text-center font-mono font-semibold ${
                            m.user_return_response_ms < 1000 ? "text-emerald-400" : "text-amber-300"
                          }`}
                          dir="ltr"
                        >
                          {Math.round(m.user_return_response_ms)}ms
                        </td>
                        <td className="px-3 py-3 text-center font-mono text-slate-100" dir="ltr">
                          {m.energy_per_job_wh.toFixed(2)}
                        </td>
                        <td
                          className={`px-3 py-3 text-center font-mono font-semibold ${
                            isAi ? "text-emerald-400" : "text-slate-200"
                          }`}
                          dir="ltr"
                        >
                          {m.net_energy_savings_pct.toFixed(1)}%
                        </td>
                        <td className="px-3 py-3 text-center font-mono text-slate-100" dir="ltr">
                          ₪{m.cost_per_job_ils.toFixed(4)}
                        </td>
                        <td
                          className={`px-3 py-3 text-center font-mono font-bold ${
                            m.human_interventions === 0 ? "text-emerald-400" : "text-rose-300"
                          }`}
                          dir="ltr"
                        >
                          {m.human_interventions}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {/* Comparison Bar Chart */}
            <div className="h-64 w-full rounded-lg border border-slate-800 bg-slate-950/60 p-3">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={chartData} margin={{ top: 10, right: 20, left: 0, bottom: 5 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="name" stroke="#94a3b8" fontSize={12} />
                  <YAxis stroke="#94a3b8" fontSize={11} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "#0f172a",
                      borderColor: "#334155",
                      borderRadius: 8,
                      fontSize: 12,
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: 12 }} />
                  <Bar dataKey="זמן השלמה (שניות)" fill="#3B82F6" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="אנרגיה למשימה (Wh)" fill="#F59E0B" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="חיסכון נטו (%)" fill="#10B981" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
