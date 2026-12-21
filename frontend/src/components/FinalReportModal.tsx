import React from "react";
import { Download, Printer, ShieldCheck } from "lucide-react";
import type { FinalEfficiencyReport, LatencyDistribution } from "../types";
import { formatTimeLtr } from "../types";
import { renderMixedHebrew, siteLabelHe } from "../utils/hebrewFormat";
import { Button } from "./ui/Button";
import { DialogShell } from "./ui/DialogShell";
import { Ltr } from "./ui/Ltr";

interface FinalReportModalProps {
  open: boolean;
  report: FinalEfficiencyReport | null;
  onClose: () => void;
}

function formatLatency(dist?: LatencyDistribution | null): string {
  if (!dist || dist.sample_count === 0 || dist.p50_ms == null) {
    return "לא נמדד (n=0)";
  }
  return `p50=${dist.p50_ms}ms · p95=${dist.p95_ms ?? dist.p50_ms}ms · max=${dist.max_ms ?? dist.p50_ms}ms (n=${dist.sample_count})`;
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
  const projMonthly = proj?.monthly;
  const policyOutcomes = Object.entries(report.policy_outcomes || {});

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
          היקף: {siteLabelHe(report.site_scope)} · הופק ב־<Ltr>{formatTimeLtr(report.generated_at)}</Ltr> ·{" "}
          {report.planner_label_he}
          {report.scenario_snapshot_id && (
            <>
              {" "}
              · מזהה תמונת מצב: <Ltr>{report.scenario_snapshot_id}</Ltr>
            </>
          )}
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
            <div className="text-[13px] text-[var(--muted)]">מסמכים ייחודיים מאומתים</div>
            <div className="mt-1.5 text-[24px] font-semibold text-[var(--ink)]">
              <Ltr>
                {report.unique_committed_docs || report.completed_docs} / {report.total_docs}
              </Ltr>
            </div>
            <div className="mt-1 text-[12.5px] text-[var(--soft)]">
              <Ltr>{report.throughput_docs_per_sec.toFixed(1)} docs/s</Ltr> · חוזרים:{" "}
              <Ltr>{report.repeated_docs}</Ltr>
            </div>
          </div>

          <div className="rounded-[10px] border border-[var(--line)] bg-[var(--paper)] p-4">
            <div className="text-[13px] text-[var(--muted)]">אנרגיית משימה (תוספתית)</div>
            <div className="mt-1.5 text-[24px] font-semibold text-[var(--ink)]">
              <Ltr>{report.energy_consumed_wh.toFixed(2)} Wh</Ltr>
            </div>
            <div className="mt-1 text-[12.5px] text-[var(--soft)]">
              עלות משימה: <Ltr>₪{report.cost_ils.toFixed(4)}</Ltr>
            </div>
          </div>

          <div className="rounded-[10px] border border-[var(--line)] bg-[var(--paper)] p-4">
            <div className="text-[13px] text-[var(--muted)]">מאזן צי (כיבוי מול עיבוד)</div>
            <div
              className={`mt-1.5 text-[24px] font-semibold ${
                report.fleet_net_electricity_ils >= 0 ? "text-[var(--good)]" : "text-[var(--bad)]"
              }`}
            >
              <Ltr>
                {report.fleet_net_electricity_ils >= 0 ? "" : "-"}₪
                {Math.abs(report.fleet_net_electricity_ils).toFixed(4)}
              </Ltr>
            </div>
            <div className="mt-1 text-[12.5px] text-[var(--soft)]">
              כיבוי חסך <Ltr>{report.fleet_shutdown_saved_kwh.toFixed(4)} kWh</Ltr> · כיסוי{" "}
              <Ltr>{report.accounting_coverage_pct.toFixed(0)}%</Ltr>
            </div>
          </div>

          <div className="rounded-[10px] border border-[var(--line)] bg-[var(--paper)] p-4">
            <div className="text-[13px] text-[var(--muted)]">עמידות והתערבות ידנית</div>
            <div className="mt-1.5 text-[24px] font-semibold text-[var(--accent)]">
              <Ltr>{report.human_interventions}</Ltr>
            </div>
            <div className="mt-1 text-[12.5px] text-[var(--soft)]">
              שיבושים: <Ltr>{report.disruptions_handled}</Ltr> · חזרות: <Ltr>{report.retry_count}</Ltr> · העברות:{" "}
              <Ltr>{report.transfer_count}</Ltr>
            </div>
          </div>
        </div>

        {/* Measured Stop Latency Distributions (Worker-Local vs End-to-End) */}
        <div className="rounded-[10px] border border-[var(--line)] bg-[var(--paper)] p-4">
          <div className="text-[13px] font-semibold text-[var(--ink)]">זמני עצירה מדודים (ללא זיוף)</div>
          <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2 text-[13px]">
            <div className="cg-pair py-1">
              <span>עצירה מקומית בעמדה (Worker-Local)</span>
              <Ltr className="font-medium text-[var(--ink)]">{formatLatency(report.worker_stop_latency)}</Ltr>
            </div>
            <div className="cg-pair py-1">
              <span>עצירה מקצה לקצה (End-to-End)</span>
              <Ltr className="font-medium text-[var(--ink)]">{formatLatency(report.end_to_end_stop_latency)}</Ltr>
            </div>
          </div>
        </div>

        {/* Governance, Sites & Node Allocation */}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div className="rounded-[10px] border border-[var(--line)] p-4">
            <div className="text-[13px] font-medium text-[var(--muted)]">
              עמדות ואתרים שביצעו עיבוד{" "}
              {report.sites_used.length > 0 && `(${report.sites_used.map(siteLabelHe).join(", ")})`}
            </div>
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
            <div className="text-[13px] font-medium text-[var(--muted)]">כבויות בהדמיה [סימולציה]</div>
            <div className="mt-2.5 flex flex-wrap gap-1.5" dir="ltr">
              {(report.nodes_simulated_off.length > 0
                ? report.nodes_simulated_off
                : report.nodes_slept_after_job
              ).length > 0 ? (
                (report.nodes_simulated_off.length > 0
                  ? report.nodes_simulated_off
                  : report.nodes_slept_after_job
                ).map((id) => (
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
              עמדות מוגנות ({report.protected_nodes_count || report.critical_nodes_protected.length})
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

        {/* Policy Outcomes Breakdown */}
        {policyOutcomes.length > 0 && (
          <div className="rounded-[10px] border border-[var(--line)] p-4">
            <div className="mb-2 text-[13px] font-semibold text-[var(--ink)]">תוצאות אכיפת מדיניות</div>
            <div className="flex flex-wrap gap-2 text-[13px]">
              {policyOutcomes.map(([k, count]) => (
                <span key={k} className="rounded-[6px] bg-[var(--wash)] px-2.5 py-1 text-[var(--muted)]">
                  <Ltr className="font-medium text-[var(--ink)]">{k}</Ltr>: <Ltr>{count}</Ltr>
                </span>
              ))}
            </div>
          </div>
        )}

        {/* Enterprise Scale Projection (v2) */}
        {proj && (
          <div className="rounded-[10px] border border-[var(--line)] bg-[var(--wash)] p-5">
            <h3 className="cg-h3">
              הערכת פוטנציאל בקנה מידה (מודל v2 · {proj.workstations.toLocaleString("en-US")} עמדות)
            </h3>
            <div className="mt-3 grid grid-cols-1 gap-x-8 sm:grid-cols-2">
              <div>
                <div className="cg-pair">
                  <span>חלוקת קבוצות זרות</span>
                  <span>
                    <Ltr>{proj.eligible_weak_count}</Ltr> חלשות · <Ltr>{proj.eligible_strong_count}</Ltr> חזקות ·{" "}
                    <Ltr>{proj.protected_count}</Ltr> מוגנות
                  </span>
                </div>
                <div className="cg-pair">
                  <span>שעות ליבה חודשיות (מוצעות / שימושיות)</span>
                  <span className="font-semibold text-[var(--accent)]">
                    <Ltr>
                      {projMonthly
                        ? `${projMonthly.offered_core_hours.toLocaleString("en-US")} / ${projMonthly.useful_core_hours.toLocaleString("en-US")}`
                        : `${proj.monthly_core_hours.toLocaleString("en-US")}`}
                    </Ltr>
                  </span>
                </div>
              </div>
              <div>
                <div className="cg-pair">
                  <span>אנרגיה נטו חודשית</span>
                  <Ltr>{proj.monthly_kwh_saved.toLocaleString("en-US")} kWh</Ltr>
                </div>
                <div className="cg-pair">
                  <span>מאזן חשמל חודשי נטו</span>
                  <span
                    className={`font-semibold ${
                      proj.monthly_savings_ils >= 0 ? "text-[var(--good)]" : "text-[var(--bad)]"
                    }`}
                  >
                    <Ltr>
                      {proj.monthly_savings_ils >= 0 ? "" : "-"}₪
                      {Math.abs(proj.monthly_savings_ils).toLocaleString("en-US", {
                        minimumFractionDigits: 2,
                        maximumFractionDigits: 2,
                      })}
                    </Ltr>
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
          <p>
            איכות ראיות: <Ltr>{report.evidence_quality}</Ltr> · גרסת התחשבנות: <Ltr>{report.accounting_version}</Ltr>
          </p>
          <p>{report.sleep_simulation_disclosure_he}</p>
          <p>{report.topology_disclosure_he}</p>
        </div>
      </div>
    </DialogShell>
  );
};
