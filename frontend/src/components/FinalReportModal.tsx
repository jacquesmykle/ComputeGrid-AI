import React from "react";
import { Download, Printer, ShieldCheck } from "lucide-react";
import type { FinalEfficiencyReport } from "../types";
import { formatTimeLtr } from "../types";
import { renderMixedHebrew } from "../utils/hebrewFormat";
import { Button } from "./ui/Button";
import { DialogShell } from "./ui/DialogShell";
import { Ltr } from "./ui/Ltr";

interface FinalReportModalProps {
  open: boolean;
  report: FinalEfficiencyReport | null;
  onClose: () => void;
}

export const FinalReportModal: React.FC<FinalReportModalProps> = ({ open, report, onClose }) => {
  if (!open || !report) return null;

  const handleDownloadJson = () => {
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `computegrid-report-${report.job_id}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const proj = report.enterprise_projection;

  return (
    <DialogShell
      open={open}
      onClose={onClose}
      size="lg"
      id="final-report-printable"
      title={
        <span>
          דוח יעילות מסכם · <Ltr>{report.job_id}</Ltr>
        </span>
      }
      subtitle={
        <span>
          הופק ב־<Ltr>{formatTimeLtr(report.generated_at)}</Ltr> · {report.planner_label_he}
        </span>
      }
      headerActions={
        <div className="flex items-center gap-2 print:hidden">
          <Button
            variant="secondary"
            size="sm"
            icon={<Download className="h-4 w-4" />}
            onClick={handleDownloadJson}
          >
            ייצוא JSON
          </Button>
          <Button
            variant="primary"
            size="sm"
            icon={<Printer className="h-4 w-4" />}
            onClick={() => window.print()}
          >
            הדפסה
          </Button>
        </div>
      }
    >
      <div className="space-y-6 px-[26px] py-[22px]">
        {/* Executive Summary Callout */}
        <div className="rounded-[10px] border border-[var(--line)] bg-[var(--wash)] px-4 py-3.5 text-[15px] leading-[1.65] text-[var(--ink)]">
          {renderMixedHebrew(report.executive_summary_he)}
        </div>

        {/* 4-Metric Key Outcome Row */}
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
          <div className="rounded-[10px] border border-[var(--line)] bg-[var(--paper)] p-4">
            <div className="text-[13px] text-[var(--muted)]">מסמכים שעובדו</div>
            <div className="mt-1.5 text-[24px] font-semibold text-[var(--ink)]">
              <Ltr>
                {report.completed_docs} / {report.total_docs}
              </Ltr>
            </div>
            <div className="mt-1 text-[13px] text-[var(--soft)]">
              <Ltr>{report.throughput_docs_per_sec.toFixed(1)} docs/s</Ltr> ·{" "}
              <Ltr>{report.duration_sec.toFixed(1)}s</Ltr>
            </div>
          </div>

          <div className="rounded-[10px] border border-[var(--line)] bg-[var(--paper)] p-4">
            <div className="text-[13px] text-[var(--muted)]">חיסכון באנרגיה</div>
            <div className="mt-1.5 text-[24px] font-semibold text-[var(--good)]">
              <Ltr>{report.energy_savings_pct.toFixed(1)}%</Ltr>
            </div>
            <div className="mt-1 text-[13px] text-[var(--soft)]">
              נחסכו <Ltr>{report.energy_saved_wh.toFixed(2)} Wh</Ltr>
            </div>
          </div>

          <div className="rounded-[10px] border border-[var(--line)] bg-[var(--paper)] p-4">
            <div className="text-[13px] text-[var(--muted)]">עלות / חיסכון</div>
            <div className="mt-1.5 text-[24px] font-semibold text-[var(--ink)]">
              <Ltr>₪{report.cost_ils.toFixed(4)}</Ltr>
            </div>
            <div className="mt-1 text-[13px] text-[var(--good)]">
              חיסכון <Ltr>₪{report.savings_ils.toFixed(4)}</Ltr>
            </div>
          </div>

          <div className="rounded-[10px] border border-[var(--line)] bg-[var(--paper)] p-4">
            <div className="text-[13px] text-[var(--muted)]">התערבות ידנית</div>
            <div className="mt-1.5 text-[24px] font-semibold text-[var(--accent)]">
              <Ltr>{report.human_interventions}</Ltr>
            </div>
            <div className="mt-1 text-[13px] text-[var(--soft)]">
              שיבושים שטופלו: <Ltr>{report.disruptions_handled}</Ltr>
              {report.last_preemption_ms != null && (
                <>
                  {" "}
                  · <Ltr>{Math.round(report.last_preemption_ms)} ms</Ltr>
                </>
              )}
            </div>
          </div>
        </div>

        {/* Governance & Node Allocation */}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div className="rounded-[10px] border border-[var(--line)] p-4">
            <div className="text-[13px] font-medium text-[var(--muted)]">עמדות שביצעו עיבוד</div>
            <div className="mt-2.5 flex flex-wrap gap-1.5" dir="ltr">
              {report.nodes_used.length > 0 ? (
                report.nodes_used.map((id) => (
                  <span
                    key={id}
                    className="whitespace-nowrap rounded-[6px] bg-[var(--tint)] px-2 py-0.5 text-[13px] font-medium text-[var(--accent)]"
                  >
                    {id}
                  </span>
                ))
              ) : (
                <span className="text-[13px] text-[var(--soft)]">—</span>
              )}
            </div>
          </div>

          <div className="rounded-[10px] border border-[var(--line)] p-4">
            <div className="text-[13px] font-medium text-[var(--muted)]">עברו לשינה [סימולציה]</div>
            <div className="mt-2.5 flex flex-wrap gap-1.5" dir="ltr">
              {report.nodes_slept_after_job.length > 0 ? (
                report.nodes_slept_after_job.map((id) => (
                  <span
                    key={id}
                    className="whitespace-nowrap rounded-[6px] bg-[var(--wash)] px-2 py-0.5 text-[13px] font-medium text-[var(--muted)]"
                  >
                    {id}
                  </span>
                ))
              ) : (
                <span className="text-[13px] text-[var(--soft)]">—</span>
              )}
            </div>
          </div>

          <div className="rounded-[10px] border border-[var(--line)] p-4">
            <div className="flex items-center gap-1.5 text-[13px] font-medium text-[var(--warn)]">
              <ShieldCheck className="h-4 w-4 shrink-0" aria-hidden="true" />
              עמדות קריטיות מוגנות
            </div>
            <div className="mt-2.5 flex flex-wrap gap-1.5" dir="ltr">
              {report.critical_nodes_protected.map((id) => (
                <span
                  key={id}
                  className="whitespace-nowrap rounded-[6px] bg-[var(--wash)] px-2 py-0.5 text-[13px] font-medium text-[var(--ink)]"
                >
                  {id}
                </span>
              ))}
            </div>
          </div>
        </div>

        {/* Enterprise Scale Projection */}
        {proj && (
          <div className="rounded-[10px] border border-[var(--line)] bg-[var(--wash)] p-5">
            <h3 className="cg-h3">הערכת פוטנציאל בקנה מידה ארגוני</h3>
            <div className="mt-3 grid grid-cols-1 gap-x-8 sm:grid-cols-2">
              <div>
                <div className="cg-pair">
                  <span>היקף הדמיה</span>
                  <span>
                    <Ltr>{proj.workstations.toLocaleString("en-US")}</Ltr> עמדות
                  </span>
                </div>
                <div className="cg-pair">
                  <span>כושר מחשוב חודשי זמין</span>
                  <span className="font-semibold text-[var(--accent)]">
                    <Ltr>{proj.monthly_core_hours_millions.toFixed(1)}M</Ltr> שעות ליבה
                  </span>
                </div>
              </div>
              <div>
                <div className="cg-pair">
                  <span>חיסכון שנתי באנרגיה</span>
                  <Ltr>{Math.round(proj.annual_kwh_saved).toLocaleString("en-US")} kWh</Ltr>
                </div>
                <div className="cg-pair">
                  <span>חיסכון שנתי משוער בעלות</span>
                  <span className="font-semibold text-[var(--good)]">
                    <Ltr>₪{Math.round(proj.annual_savings_ils).toLocaleString("en-US")}</Ltr>
                  </span>
                </div>
              </div>
            </div>
            <p className="mt-3 text-[13px] leading-[1.55] text-[var(--soft)]">{proj.disclaimer_he}</p>
          </div>
        )}

        {/* Key Autonomous Events Timeline */}
        {report.key_events.length > 0 && (
          <div>
            <h3 className="cg-h3 mb-2">אירועים מרכזיים במהלך המשימה</h3>
            <div className="divide-y divide-[var(--rule)] rounded-[10px] border border-[var(--line)]">
              {report.key_events.slice(0, 6).map((ev, idx) => (
                <div
                  key={`${ev.timestamp}-${idx}`}
                  className="flex items-center justify-between gap-4 px-4 py-2.5 text-[14px]"
                >
                  <span className="text-[var(--ink)]">{renderMixedHebrew(ev.decision_he)}</span>
                  <Ltr className="shrink-0 text-[13px] text-[var(--soft)]">
                    {formatTimeLtr(ev.timestamp)}
                  </Ltr>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Mandatory Transparency Disclosures */}
        <div className="space-y-1 border-t border-[var(--rule)] pt-3 text-[13px] text-[var(--soft)]">
          <p>{report.sleep_simulation_disclosure_he}</p>
          <p>{report.topology_disclosure_he}</p>
        </div>
      </div>
    </DialogShell>
  );
};
