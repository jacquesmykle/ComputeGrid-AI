import React, { useState } from "react";
import { Brain, CheckCircle2, RefreshCw, ShieldAlert, ShieldCheck, Wrench } from "lucide-react";
import { formatTimeLtr, type AgentLogEntry, type PolicyAuditEntry } from "../types";

interface AgentLogPanelProps {
  agentLogs: AgentLogEntry[];
  policyAudits: PolicyAuditEntry[];
}

export const AgentLogPanel: React.FC<AgentLogPanelProps> = ({ agentLogs, policyAudits }) => {
  const [view, setView] = useState<"decisions" | "audits">("decisions");

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/80 px-4 py-3">
        <div className="flex items-center gap-2.5">
          <Brain className="h-5 w-5 text-blue-400" />
          <div>
            <h2 className="text-base font-semibold text-slate-100">
              יומן החלטות סוכן ה-AI וביקורת מדיניות (Immutable Audit)
            </h2>
            <p className="text-xs text-slate-400">
              שקיפות מלאה: כל תצפית, שיקול דעת, בדיקת מדיניות (אושר / נחסם), כלי שהופעל ותכנון מחדש בעברית.
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2 rounded-lg border border-slate-800 bg-slate-950 p-1 text-xs">
          <button
            type="button"
            onClick={() => setView("decisions")}
            className={`rounded-md px-3 py-1.5 font-medium transition ${
              view === "decisions"
                ? "bg-blue-600 text-white"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            יומן החלטות הסוכן ({agentLogs.length})
          </button>
          <button
            type="button"
            onClick={() => setView("audits")}
            className={`rounded-md px-3 py-1.5 font-medium transition ${
              view === "audits"
                ? "bg-emerald-600 text-white"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            יומן ביקורת מדיניות ({policyAudits.length})
          </button>
        </div>
      </div>

      {view === "decisions" ? (
        agentLogs.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-800 bg-slate-900/40 p-10 text-center text-sm text-slate-500">
            טרם התקבלו החלטות סוכן. שגר מטרה בעברית מלוח הסקירה כדי לצפות בזרימת השיקולים בזמן אמת.
          </div>
        ) : (
          <div className="space-y-3">
            {[...agentLogs].reverse().map((log) => {
              const isBlocked = log.policy_verdict === "blocked";
              const isApproved = log.policy_verdict === "approved";
              return (
                <div
                  key={log.id}
                  className={`rounded-xl border p-4 transition ${
                    log.plan_changed
                      ? "border-amber-500/50 bg-amber-500/5"
                      : isBlocked
                      ? "border-red-500/40 bg-red-500/5"
                      : "border-slate-800 bg-slate-900/80"
                  }`}
                >
                  {/* Header Badges */}
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-300" dir="ltr">
                        {log.event_type}
                      </span>
                      {log.plan_changed && (
                        <span className="inline-flex items-center gap-1 rounded bg-amber-500/20 px-2 py-0.5 text-[11px] font-bold text-amber-300">
                          <RefreshCw className="h-3 w-3" />
                          תכנון מחדש
                        </span>
                      )}
                      {isApproved && (
                        <span className="inline-flex items-center gap-1 rounded bg-emerald-500/15 px-2 py-0.5 text-[11px] font-semibold text-emerald-300">
                          <ShieldCheck className="h-3.5 w-3.5" />
                          מדיניות: אושר
                        </span>
                      )}
                      {isBlocked && (
                        <span className="inline-flex items-center gap-1 rounded bg-red-500/20 px-2 py-0.5 text-[11px] font-semibold text-red-300">
                          <ShieldAlert className="h-3.5 w-3.5" />
                          מדיניות: נחסם
                        </span>
                      )}
                      {log.tool_name && (
                        <span
                          className="inline-flex items-center gap-1 rounded bg-indigo-500/15 px-2 py-0.5 font-mono text-[11px] text-indigo-300"
                          dir="ltr"
                        >
                          <Wrench className="h-3 w-3" />
                          {log.tool_name}
                        </span>
                      )}
                      <span className="rounded bg-slate-800/80 px-2 py-0.5 text-[10px] text-slate-400">
                        {log.planner_mode === "ollama"
                          ? "Ollama מקומי"
                          : "מצב תכנון מקומי גיבוי"}
                      </span>
                    </div>
                    <span className="font-mono text-xs text-slate-500" dir="ltr">
                      {formatTimeLtr(log.timestamp)}
                    </span>
                  </div>

                  {/* Structured 4-Step Pipeline: Observation -> Reasoning -> Decision -> Outcome */}
                  <div className="mt-3 grid grid-cols-1 gap-2.5 text-xs md:grid-cols-2">
                    <div className="rounded-lg bg-slate-950/70 p-2.5">
                      <span className="text-[10px] font-semibold text-slate-500">תצפית (Observation)</span>
                      <p className="mt-1 text-slate-200">{log.observation_he}</p>
                    </div>
                    <div className="rounded-lg bg-slate-950/70 p-2.5">
                      <span className="text-[10px] font-semibold text-slate-500">שיקול דעת (Reasoning)</span>
                      <p className="mt-1 text-slate-300">{log.reasoning_he}</p>
                    </div>
                    <div className="rounded-lg bg-slate-950/70 p-2.5">
                      <span className="text-[10px] font-semibold text-blue-400">החלטה (Decision)</span>
                      <p className="mt-1 font-medium text-slate-100">{log.decision_he}</p>
                    </div>
                    <div className="rounded-lg bg-slate-950/70 p-2.5">
                      <span className="text-[10px] font-semibold text-emerald-400">תוצאה (Outcome)</span>
                      <p className="mt-1 text-slate-200">{log.outcome_he}</p>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )
      ) : (
        <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/80">
          <table className="w-full text-start text-xs">
            <thead className="bg-slate-950 text-slate-400">
              <tr>
                <th className="px-3 py-2.5 text-start">שעה</th>
                <th className="px-3 py-2.5 text-start">פסיקה</th>
                <th className="px-3 py-2.5 text-start">פעולה</th>
                <th className="px-3 py-2.5 text-start">עמדה</th>
                <th className="px-3 py-2.5 text-start">כלל מדיניות</th>
                <th className="px-3 py-2.5 text-start">נימוק בעברית</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {policyAudits.length === 0 ? (
                <tr>
                  <td colSpan={6} className="p-8 text-center text-slate-500">
                    אין עדיין רשומות ביקורת מדיניות.
                  </td>
                </tr>
              ) : (
                policyAudits.map((a) => (
                  <tr key={a.id} className="hover:bg-slate-800/30">
                    <td className="px-3 py-2.5 font-mono text-slate-400" dir="ltr">
                      {formatTimeLtr(a.timestamp)}
                    </td>
                    <td className="px-3 py-2.5">
                      {a.verdict === "approved" ? (
                        <span className="inline-flex items-center gap-1 rounded bg-emerald-500/15 px-2 py-0.5 font-semibold text-emerald-300">
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          אושר
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 rounded bg-red-500/20 px-2 py-0.5 font-semibold text-red-300">
                          <ShieldAlert className="h-3.5 w-3.5" />
                          נחסם
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2.5 font-mono text-slate-200" dir="ltr">
                      {a.action}
                    </td>
                    <td className="px-3 py-2.5 font-mono text-blue-300" dir="ltr">
                      {a.target_node_id || "כללי"}
                    </td>
                    <td className="px-3 py-2.5 font-mono text-[11px] text-slate-400" dir="ltr">
                      {a.rule_name}
                    </td>
                    <td className="px-3 py-2.5 text-slate-200">{a.reason_he}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
