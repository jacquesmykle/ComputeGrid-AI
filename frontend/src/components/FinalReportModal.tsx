import React from "react";
import {
  CheckCircle2,
  Download,
  Info,
  Moon,
  Printer,
  Shield,
  Sparkles,
  X,
  Zap,
} from "lucide-react";
import { formatTimeLtr, type FinalEfficiencyReport } from "../types";

interface FinalReportModalProps {
  open: boolean;
  report: FinalEfficiencyReport | null;
  onClose: () => void;
}

export const FinalReportModal: React.FC<FinalReportModalProps> = ({ open, report, onClose }) => {
  if (!open || !report) return null;

  const handleExportJson = () => {
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `computegrid-report-${report.job_id}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-xs">
      <div
        id="final-report-printable"
        className="flex max-h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-slate-700 bg-slate-950 shadow-2xl"
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-800 bg-gradient-to-l from-slate-900 to-blue-950/50 px-6 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-400">
              <CheckCircle2 className="h-6 w-6" />
            </div>
            <div>
              <h2 className="text-lg font-bold text-slate-50">דוח התייעלות מסכם — ComputeGrid AI</h2>
              <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400">
                <span>{report.title}</span>
                <span className="font-mono text-slate-500" dir="ltr">
                  ({report.job_id})
                </span>
                <span className="rounded bg-blue-500/15 px-2 py-0.5 text-[11px] text-blue-300">
                  {report.planner_label_he}
                </span>
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleExportJson}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
            >
              <Download className="h-3.5 w-3.5" />
              ייצוא JSON
            </button>
            <button
              type="button"
              onClick={() => window.print()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-blue-500"
            >
              <Printer className="h-3.5 w-3.5" />
              הדפסה / PDF
            </button>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
            >
              <X className="h-5 w-5" />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="flex-1 space-y-5 overflow-y-auto p-6">
          {/* Executive Summary */}
          <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-4 text-sm leading-relaxed text-emerald-100">
            <div className="mb-1 flex items-center gap-1.5 text-xs font-semibold text-emerald-300">
              <Sparkles className="h-4 w-4" />
              תקציר מנהלים
            </div>
            {report.executive_summary_he}
          </div>

          {/* Core Measured KPIs */}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-xl border border-slate-800 bg-slate-900 p-3.5">
              <div className="text-xs text-slate-400">מסמכים שעובדו (ONNX)</div>
              <div className="mt-1 font-mono text-xl font-bold text-slate-50" dir="ltr">
                {report.completed_docs}/{report.total_docs}
              </div>
              <div className="mt-0.5 text-[11px] text-slate-400" dir="ltr">
                {report.duration_sec.toFixed(1)}s ({report.throughput_docs_per_sec.toFixed(1)} docs/s)
              </div>
            </div>

            <div className="rounded-xl border border-slate-800 bg-slate-900 p-3.5">
              <div className="text-xs text-slate-400">חיסכון אנרגיה ועלות</div>
              <div className="mt-1 font-mono text-xl font-bold text-emerald-400" dir="ltr">
                {report.energy_savings_pct.toFixed(1)}%
              </div>
              <div className="mt-0.5 font-mono text-[11px] text-slate-300" dir="ltr">
                {report.energy_consumed_wh.toFixed(2)}Wh | ₪{report.cost_ils.toFixed(4)}
              </div>
            </div>

            <div className="rounded-xl border border-slate-800 bg-slate-900 p-3.5">
              <div className="text-xs text-slate-400">שיבושים שטופלו אוטונומית</div>
              <div className="mt-1 font-mono text-xl font-bold text-blue-400" dir="ltr">
                {report.disruptions_handled}
              </div>
              <div className="mt-0.5 text-[11px] text-slate-400">
                {report.last_preemption_ms !== null
                  ? `זמן הפסקה: ${Math.round(report.last_preemption_ms)}ms`
                  : "אפס פגיעה במשתמשים"}
              </div>
            </div>

            <div className="rounded-xl border border-emerald-500/30 bg-slate-900 p-3.5">
              <div className="text-xs text-slate-400">התערבויות ידניות נדרשות</div>
              <div className="mt-1 font-mono text-xl font-bold text-emerald-400" dir="ltr">
                {report.human_interventions}
              </div>
              <div className="mt-0.5 text-[11px] text-emerald-300">ניהול אוטונומי מלא</div>
            </div>
          </div>

          {/* Governance & Power Actions */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 text-xs">
            <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
              <div className="flex items-center gap-1.5 font-semibold text-blue-300">
                <Zap className="h-4 w-4" />
                עמדות שהשתתפו בעיבוד
              </div>
              <div className="mt-1.5 font-mono text-slate-200" dir="ltr">
                {report.nodes_used.join(", ") || "—"}
              </div>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
              <div className="flex items-center gap-1.5 font-semibold text-slate-300">
                <Moon className="h-4 w-4" />
                הועברו לשינה [סימולציה] בסיום
              </div>
              <div className="mt-1.5 font-mono text-slate-200" dir="ltr">
                {report.nodes_slept_after_job.join(", ") || "—"}
              </div>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
              <div className="flex items-center gap-1.5 font-semibold text-amber-300">
                <Shield className="h-4 w-4" />
                עמדות קריטיות מוגנות
              </div>
              <div className="mt-1.5 font-mono text-amber-200" dir="ltr">
                {report.critical_nodes_protected.join(", ") || "WS-07"}
              </div>
            </div>
          </div>

          {/* Enterprise Scale Projection */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4">
            <h3 className="text-sm font-semibold text-slate-100">
              השלכה ארגונית ({report.enterprise_projection.workstations.toLocaleString()} תחנות עבודה)
            </h3>
            <div className="mt-3 grid grid-cols-1 gap-3 text-xs sm:grid-cols-3">
              <div>
                <span className="text-slate-400">שעות ליבת CPU זמינות בחודש:</span>
                <div className="font-mono text-lg font-bold text-blue-300" dir="ltr">
                  {report.enterprise_projection.monthly_core_hours_millions.toFixed(1)}M core-hours/mo
                </div>
              </div>
              <div>
                <span className="text-slate-400">חיסכון חשמל שנתי תיאורטי:</span>
                <div className="font-mono text-lg font-bold text-emerald-300" dir="ltr">
                  {Math.round(report.enterprise_projection.annual_kwh_saved).toLocaleString()} kWh/yr
                </div>
              </div>
              <div>
                <span className="text-slate-400">חיסכון כספי שנתי (₪{report.tariff_ils_per_kwh.toFixed(2)}/kWh):</span>
                <div className="font-mono text-lg font-bold text-emerald-400" dir="ltr">
                  ₪{Math.round(report.enterprise_projection.annual_savings_ils).toLocaleString()}
                </div>
              </div>
            </div>
            <p className="mt-2 text-[11px] text-slate-400">
              {report.enterprise_projection.disclaimer_he}
            </p>
          </div>

          {/* Key Autonomous Decisions Timeline */}
          {report.key_events.length > 0 && (
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
              <h3 className="mb-2 text-xs font-semibold text-slate-300">
                אירועים והחלטות מרכזיות במהלך הריצה
              </h3>
              <div className="space-y-1.5 text-xs">
                {report.key_events.slice(-8).map((ev, idx) => (
                  <div
                    key={idx}
                    className="flex flex-wrap items-center justify-between gap-2 rounded bg-slate-950/70 px-3 py-1.5"
                  >
                    <div className="flex items-center gap-2">
                      {ev.plan_changed && (
                        <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300">
                          תכנון מחדש
                        </span>
                      )}
                      <span className="text-slate-200">{ev.decision_he}</span>
                    </div>
                    <span className="font-mono text-[10px] text-slate-500" dir="ltr">
                      {formatTimeLtr(ev.timestamp)}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Mandatory Transparency & Credibility Disclosures */}
          <div className="space-y-1.5 rounded-xl border border-slate-800 bg-slate-900/40 p-3.5 text-[11px] text-slate-400">
            <div className="flex items-start gap-2">
              <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-blue-400" />
              <span>{report.topology_disclosure_he}</span>
            </div>
            <div className="flex items-start gap-2">
              <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-400" />
              <span>{report.sleep_simulation_disclosure_he}</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
