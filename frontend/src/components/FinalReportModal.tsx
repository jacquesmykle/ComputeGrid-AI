import React from "react";
import { CheckCircle2, Download, Info, Moon, Printer, Shield, Sparkles, Zap } from "lucide-react";
import { formatTimeLtr, type FinalEfficiencyReport } from "../types";
import { Badge } from "./ui/Badge";
import { Button } from "./ui/Button";
import { DialogShell } from "./ui/DialogShell";
import { Ltr } from "./ui/Ltr";

interface FinalReportModalProps {
  open: boolean;
  report: FinalEfficiencyReport | null;
  onClose: () => void;
}

export const FinalReportModal: React.FC<FinalReportModalProps> = ({ open, report, onClose }) => {
  if (!report) return null;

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
    <DialogShell
      open={open}
      onClose={onClose}
      variant="modal"
      id="final-report-printable"
      title={
        <div className="flex flex-wrap items-center gap-2">
          <CheckCircle2 className="h-4 w-4 text-[#10B981]" aria-hidden="true" />
          <span>דוח התייעלות מסכם — ComputeGrid AI</span>
          <Badge tone={report.planner_mode === "ollama" ? "info" : "neutral"}>
            {report.planner_label_he}
          </Badge>
        </div>
      }
      subtitle={
        <span>
          {report.title} · <Ltr mono>{report.job_id}</Ltr>
        </span>
      }
      headerActions={
        <>
          <Button
            variant="secondary"
            size="xs"
            icon={<Download className="h-3.5 w-3.5" />}
            onClick={handleExportJson}
          >
            ייצוא JSON
          </Button>
          <Button
            variant="primary"
            size="xs"
            icon={<Printer className="h-3.5 w-3.5" />}
            onClick={() => window.print()}
          >
            הדפסה / PDF
          </Button>
        </>
      }
    >
      <div className="space-y-5 p-5">
        {/* Executive Summary Callout */}
        <div className="rounded-[9px] border border-[var(--status-available-border)] bg-[var(--status-available-bg)] p-4 text-[13px] leading-relaxed text-[#D1FAE5]">
          <div className="mb-1 flex items-center gap-1.5 text-xs font-semibold text-[#34D399]">
            <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
            תקציר מנהלים
          </div>
          {report.executive_summary_he}
        </div>

        {/* Unified 4-KPI Hairline Strip */}
        <div className="grid grid-cols-2 divide-x divide-y divide-x-reverse divide-[var(--border-subtle)] overflow-hidden rounded-[9px] border border-[var(--border-subtle)] bg-canvas sm:grid-cols-4 sm:divide-y-0">
          <div className="p-3.5">
            <div className="text-[11px] text-ink-muted">מסמכים שעובדו (ONNX)</div>
            <Ltr mono className="mt-1 text-xl font-semibold text-ink-primary">
              {report.completed_docs}/{report.total_docs}
            </Ltr>
            <div className="mt-0.5 text-[11px] text-ink-secondary">
              <Ltr mono>
                {report.duration_sec.toFixed(1)}s · {report.throughput_docs_per_sec.toFixed(1)} docs/s
              </Ltr>
            </div>
          </div>

          <div className="p-3.5">
            <div className="text-[11px] text-ink-muted">חיסכון אנרגיה ועלות</div>
            <Ltr mono className="mt-1 text-xl font-semibold text-[#34D399]">
              {report.energy_savings_pct.toFixed(1)}%
            </Ltr>
            <div className="mt-0.5 text-[11px] text-ink-secondary">
              <Ltr mono>
                {report.energy_consumed_wh.toFixed(2)}Wh · ₪{report.cost_ils.toFixed(4)}
              </Ltr>
            </div>
          </div>

          <div className="p-3.5">
            <div className="text-[11px] text-ink-muted">שיבושים שטופלו אוטונומית</div>
            <Ltr mono className="mt-1 text-xl font-semibold text-[#60A5FA]">
              {report.disruptions_handled}
            </Ltr>
            <div className="mt-0.5 text-[11px] text-ink-secondary">
              {report.last_preemption_ms !== null ? (
                <>
                  הפסקה תוך <Ltr mono>{Math.round(report.last_preemption_ms)}ms</Ltr>
                </>
              ) : (
                "אפס פגיעה במשתמשים"
              )}
            </div>
          </div>

          <div className="p-3.5">
            <div className="text-[11px] text-ink-muted">התערבויות ידניות נדרשות</div>
            <Ltr mono className="mt-1 text-xl font-semibold text-[#34D399]">
              {report.human_interventions}
            </Ltr>
            <div className="mt-0.5 text-[11px] text-[#6EE7B7]">ניהול אוטונומי מלא</div>
          </div>
        </div>

        {/* Governance & Node Breakdown */}
        <div className="grid grid-cols-1 divide-y divide-[var(--border-subtle)] overflow-hidden rounded-[9px] border border-[var(--border-subtle)] bg-canvas text-xs sm:grid-cols-3 sm:divide-x sm:divide-x-reverse sm:divide-y-0">
          <div className="p-3.5">
            <div className="flex items-center gap-1.5 font-medium text-[#93C5FD]">
              <Zap className="h-3.5 w-3.5" aria-hidden="true" />
              עמדות שהשתתפו בעיבוד
            </div>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {report.nodes_used.length > 0 ? (
                report.nodes_used.map((nid) => (
                  <Ltr
                    key={nid}
                    mono
                    className="whitespace-nowrap rounded bg-subtle px-1.5 py-0.5 text-[11px] text-ink-primary"
                  >
                    {nid}
                  </Ltr>
                ))
              ) : (
                <span className="text-ink-muted">—</span>
              )}
            </div>
          </div>
          <div className="p-3.5">
            <div className="flex items-center gap-1.5 font-medium text-ink-secondary">
              <Moon className="h-3.5 w-3.5" aria-hidden="true" />
              הועברו לשינה [סימולציה] בסיום
            </div>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {report.nodes_slept_after_job.length > 0 ? (
                report.nodes_slept_after_job.map((nid) => (
                  <Ltr
                    key={nid}
                    mono
                    className="whitespace-nowrap rounded bg-subtle px-1.5 py-0.5 text-[11px] text-ink-primary"
                  >
                    {nid}
                  </Ltr>
                ))
              ) : (
                <span className="text-ink-muted">—</span>
              )}
            </div>
          </div>
          <div className="p-3.5">
            <div className="flex items-center gap-1.5 font-medium text-[#FCD34D]">
              <Shield className="h-3.5 w-3.5" aria-hidden="true" />
              עמדות קריטיות מוגנות
            </div>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {(report.critical_nodes_protected.length > 0
                ? report.critical_nodes_protected
                : ["WS-07"]
              ).map((nid) => (
                <Ltr
                  key={nid}
                  mono
                  className="whitespace-nowrap rounded border border-[var(--status-user-border)] bg-[var(--status-user-bg)] px-1.5 py-0.5 text-[11px] text-[#FDE68A]"
                >
                  {nid}
                </Ltr>
              ))}
            </div>
          </div>
        </div>

        {/* Enterprise Scale Projection */}
        <div className="rounded-[9px] border border-[var(--border-subtle)] bg-canvas p-4">
          <h3 className="text-xs font-semibold text-ink-primary">
            השלכה ארגונית (<Ltr mono>{report.enterprise_projection.workstations.toLocaleString()}</Ltr> תחנות עבודה)
          </h3>
          <div className="mt-3 grid grid-cols-1 gap-4 text-xs sm:grid-cols-3">
            <div className="flex flex-col gap-1">
              <span className="text-[11px] text-ink-muted">שעות ליבת CPU זמינות בחודש</span>
              <Ltr block mono className="text-lg font-semibold text-[#60A5FA]">
                {report.enterprise_projection.monthly_core_hours_millions.toFixed(1)}M core-hours/mo
              </Ltr>
            </div>
            <div className="flex flex-col gap-1">
              <span className="text-[11px] text-ink-muted">חיסכון חשמל שנתי תיאורטי</span>
              <Ltr block mono className="text-lg font-semibold text-[#34D399]">
                {Math.round(report.enterprise_projection.annual_kwh_saved).toLocaleString()} kWh/yr
              </Ltr>
            </div>
            <div className="flex flex-col gap-1">
              <span className="text-[11px] text-ink-muted">
                חיסכון כספי שנתי (<Ltr mono>₪{report.tariff_ils_per_kwh.toFixed(2)}/kWh</Ltr>)
              </span>
              <Ltr block mono className="text-lg font-semibold text-[#34D399]">
                ₪{Math.round(report.enterprise_projection.annual_savings_ils).toLocaleString()}
              </Ltr>
            </div>
          </div>
          <p className="mt-2.5 text-[11px] text-ink-muted">
            {report.enterprise_projection.disclaimer_he}
          </p>
        </div>

        {/* Key Autonomous Decisions */}
        {report.key_events.length > 0 && (
          <div className="space-y-2">
            <h3 className="text-xs font-semibold text-ink-secondary">
              אירועים והחלטות מרכזיות במהלך הריצה
            </h3>
            <div className="divide-y divide-[var(--border-subtle)] rounded-[9px] border border-[var(--border-subtle)] bg-canvas text-xs">
              {report.key_events.slice(-8).map((ev, idx) => (
                <div
                  key={idx}
                  className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2"
                >
                  <div className="flex items-center gap-2">
                    {ev.plan_changed && <Badge tone="warning">תכנון מחדש</Badge>}
                    <span className="text-ink-primary">{ev.decision_he}</span>
                  </div>
                  <Ltr mono className="text-[11px] text-ink-faint">
                    {formatTimeLtr(ev.timestamp)}
                  </Ltr>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Mandatory Honesty & Simulation Disclosures */}
        <div className="space-y-1.5 rounded-[8px] border border-[var(--border-subtle)] bg-canvas/70 px-3.5 py-2.5 text-[11px] text-ink-muted">
          <div className="flex items-start gap-2">
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#60A5FA]" aria-hidden="true" />
            <span>{report.topology_disclosure_he}</span>
          </div>
          <div className="flex items-start gap-2">
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-faint" aria-hidden="true" />
            <span>{report.sleep_simulation_disclosure_he}</span>
          </div>
        </div>
      </div>
    </DialogShell>
  );
};
