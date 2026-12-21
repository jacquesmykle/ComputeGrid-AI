import React, { useEffect, useState } from "react";
import { CheckCircle2, Clock, FileCheck2, FileText, Loader2, RefreshCw, XCircle } from "lucide-react";
import type { JobInfo, WorkloadOutputsResponse } from "../types";
import { formatTimeLtr } from "../types";
import {
  dataLabelHe,
  formatTypedOutputSummary,
  renderMixedHebrew,
  siteLabelHe,
  taskTypeLabelHe,
  unitLabelHe,
} from "../utils/hebrewFormat";
import { Button } from "./ui/Button";
import { DialogShell } from "./ui/DialogShell";
import { Ltr } from "./ui/Ltr";

interface JobDetailDialogProps {
  job: JobInfo | null;
  onClose: () => void;
  onOpenReport: (jobId: string) => void;
  onFetchJobOutputs: (jobId: string, limit?: number) => Promise<WorkloadOutputsResponse>;
}

const PRIORITY_HE: Record<JobInfo["priority"], string> = {
  low: "נמוכה",
  normal: "רגילה",
  high: "גבוהה",
  critical: "קריטית",
};

function JobStatusText({ status }: { status: JobInfo["status"] }) {
  if (status === "completed") {
    return (
      <span className="cg-status font-medium text-[var(--good)]">
        <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
        הושלמה
      </span>
    );
  }
  if (status === "running") {
    return (
      <span className="cg-status font-medium text-[var(--accent)]">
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

export const JobDetailDialog: React.FC<JobDetailDialogProps> = ({
  job,
  onClose,
  onOpenReport,
  onFetchJobOutputs,
}) => {
  const [tabState, setTabState] = useState<{ jobId: string | null; tab: "details" | "outputs" }>({
    jobId: null,
    tab: "details",
  });
  const [outputsState, setOutputsState] = useState<{
    jobId: string | null;
    tick: number;
    error: string | null;
    data: WorkloadOutputsResponse | null;
  }>({ jobId: null, tick: -1, error: null, data: null });
  const [refreshTick, setRefreshTick] = useState(0);
  const [expandedKey, setExpandedKey] = useState<string | null>(null);

  const jobId = job?.id ?? null;
  const activeTab: "details" | "outputs" = tabState.jobId === jobId ? tabState.tab : "details";

  useEffect(() => {
    if (!jobId || activeTab !== "outputs") return;
    let cancelled = false;
    onFetchJobOutputs(jobId, 200)
      .then((res) => {
        if (!cancelled) setOutputsState({ jobId, tick: refreshTick, error: null, data: res });
      })
      .catch((err) => {
        if (!cancelled) {
          setOutputsState({
            jobId,
            tick: refreshTick,
            error: err instanceof Error ? err.message : "טעינת הפלטים המאומתים נכשלה.",
            data: null,
          });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [jobId, activeTab, refreshTick, onFetchJobOutputs]);

  if (!job) return null;

  const outputsMatch = outputsState.jobId === job.id && outputsState.tick === refreshTick;
  const outputsLoading = activeTab === "outputs" && !outputsMatch;
  const outputsData = outputsMatch ? outputsState.data : null;
  const outputsError = outputsMatch ? outputsState.error : null;

  const setActiveTab = (tab: "details" | "outputs") => {
    setTabState({ jobId: job.id, tab });
  };

  const refreshOutputs = () => {
    setRefreshTick((t) => t + 1);
  };

  return (
    <DialogShell
      open={Boolean(job)}
      onClose={onClose}
      size="lg"
      title={
        <span>
          פרטי משימה · <Ltr>{job.id}</Ltr>
        </span>
      }
      subtitle={
        <span>
          {taskTypeLabelHe(job.task_type)}
          {job.executor_version ? ` (${job.executor_version})` : ""} · {dataLabelHe(job.data_label)}
        </span>
      }
    >
      {/* Sticky Tab Bar */}
      <div className="sticky top-0 z-10 flex items-center justify-between gap-3 border-b border-[var(--rule)] bg-[var(--wash)] px-[24px] py-2.5">
        <div className="cg-seg" role="tablist" aria-label="תצוגת פרטי משימה">
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "details"}
            className={activeTab === "details" ? "on" : ""}
            onClick={() => setActiveTab("details")}
          >
            פרטי משימה
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "outputs"}
            className={activeTab === "outputs" ? "on" : ""}
            onClick={() => setActiveTab("outputs")}
          >
            <FileCheck2 className="h-4 w-4" aria-hidden="true" />
            פלטים מאומתים (Outputs)
          </button>
        </div>

        {activeTab === "outputs" && (
          <Button
            variant="secondary"
            size="sm"
            icon={<RefreshCw className="h-3.5 w-3.5" />}
            onClick={refreshOutputs}
            disabled={outputsLoading}
          >
            רענון פלטים
          </Button>
        )}
      </div>

      {activeTab === "details" ? (
        <div className="px-[24px] py-[20px]">
          <h3 className="cg-h3">{renderMixedHebrew(job.title)}</h3>
          <p className="mt-1.5 text-[14px] leading-[1.65] text-[var(--muted)]">
            {renderMixedHebrew(job.goal_text_he)}
          </p>

          {job.waiting_reason_he && (
            <div className="mt-3 rounded-[8px] border border-[var(--busy)] bg-[var(--wash)] px-3.5 py-2 text-[13px] text-[var(--warn)]">
              {renderMixedHebrew(job.waiting_reason_he)}
            </div>
          )}

          <div className="mt-4">
            <div className="cg-pair">
              <span>מצב ועדיפות</span>
              <span className="inline-flex items-center gap-3">
                <JobStatusText status={job.status} />
                <span className="text-[13px] text-[var(--muted)]">
                  עדיפות: {PRIORITY_HE[job.priority] || job.priority}
                </span>
              </span>
            </div>
            <div className="cg-pair">
              <span>מנוע ביצוע וסיווג מידע</span>
              <span>
                {taskTypeLabelHe(job.task_type)}{" "}
                <Ltr className="text-[13px] text-[var(--soft)]">({job.executor_version || "v1.0"})</Ltr> ·{" "}
                {dataLabelHe(job.data_label)}
              </span>
            </div>
            {(job.demand_id || job.source_agent_id) && (
              <div className="cg-pair">
                <span>קישור לשרת מקור (Server Agent)</span>
                <Ltr>
                  {job.demand_id || "—"} · {job.source_agent_id || ""}
                  {job.external_job_id ? ` (${job.external_job_id})` : ""}
                </Ltr>
              </div>
            )}
            <div className="cg-pair">
              <span>אתרים מותרים / נבחרים</span>
              <span>
                {job.allowed_sites.length > 0 ? job.allowed_sites.map(siteLabelHe).join(", ") : "כל האתרים"}
                {job.selected_sites.length > 0 && ` ← ${job.selected_sites.map(siteLabelHe).join(", ")}`}
              </span>
            </div>
            <div className="cg-pair">
              <span>יחידות ייחודיות מאומתות ({unitLabelHe(job.unit_label)})</span>
              <span>
                <Ltr>
                  {job.completed_docs} / {job.total_docs}
                </Ltr>
                {job.repeated_docs_count > 0 && (
                  <span className="ms-1 text-[13px] text-[var(--muted)]">
                    (<Ltr>{job.repeated_docs_count}</Ltr> חוזרים)
                  </span>
                )}{" "}
                ·{" "}
                <span className="text-[13px] text-[var(--muted)]">
                  <Ltr>{job.completed_chunks}/{job.total_chunks}</Ltr> מקטעים
                </span>
              </span>
            </div>
            <div className="cg-pair">
              <span>זמן יעד (SLA) וקצב עיבוד</span>
              <span>
                <Ltr>{job.deadline_sec}s</Ltr> · <Ltr>{job.throughput_docs_per_sec.toFixed(1)}/s</Ltr>
              </span>
            </div>
            <div className="cg-pair">
              <span>אנרגיית משימה / עלות משוערת</span>
              <Ltr>
                {job.energy_consumed_wh.toFixed(2)} Wh · ₪{job.cost_ils.toFixed(4)}
              </Ltr>
            </div>
            <div className="cg-pair">
              <span>שיבושים / חזרות / העברות אתר</span>
              <Ltr>
                {job.disruptions_handled} / {job.retry_count} / {job.transfer_count}
              </Ltr>
            </div>
            {(job.input_digest || job.result_digest) && (
              <div className="cg-pair">
                <span>חתימות קריפטוגרפיות (SHA-256)</span>
                <Ltr className="text-[12.5px]">
                  in: {job.input_digest ? job.input_digest.slice(0, 14) : "—"} · out:{" "}
                  {job.result_digest ? job.result_digest.slice(0, 14) : "—"}
                </Ltr>
              </div>
            )}
            <div className="cg-pair">
              <span>שעת עדכון / סיום</span>
              <Ltr>{formatTimeLtr(job.completed_at || job.started_at || job.created_at)}</Ltr>
            </div>
          </div>

          {job.assigned_node_ids.length > 0 && (
            <div className="mt-4 border-t border-[var(--rule)] pt-4">
              <div className="text-[13px] text-[var(--muted)]">עמדות משתתפות</div>
              <div className="mt-1 text-[14px] font-medium text-[var(--ink)]" dir="ltr" style={{ textAlign: "right" }}>
                {job.assigned_node_ids.join(", ")}
              </div>
            </div>
          )}

          <div className="mt-[22px] flex flex-wrap items-center justify-between gap-2">
            <Button variant="secondary" onClick={onClose}>
              סגירה
            </Button>
            <Button
              variant="primary"
              icon={<FileText className="h-4 w-4" />}
              onClick={() => {
                const id = job.id;
                onClose();
                onOpenReport(id);
              }}
            >
              הצגת דוח יעילות מלא
            </Button>
          </div>
        </div>
      ) : (
        <div className="px-[24px] py-[18px] space-y-4">
          {outputsLoading ? (
            <div className="py-12 text-center text-[14px] text-[var(--muted)]">
              טוען פלטים מאומתים מ־<Ltr>/api/v2/jobs/{job.id}/outputs</Ltr>...
            </div>
          ) : outputsError ? (
            <div role="alert" className="rounded-[8px] border border-[var(--badline)] bg-[var(--wash)] p-4 text-[14px] text-[var(--bad)]">
              {outputsError}
            </div>
          ) : outputsData ? (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-[var(--line)] bg-[var(--wash)] px-4 py-2.5 text-[13px]">
                <span>
                  סך פלטים שמורים: <Ltr className="font-semibold text-[var(--ink)]">{outputsData.count}</Ltr>{" "}
                  ({unitLabelHe(job.unit_label)})
                </span>
                <span className="text-[var(--muted)]">
                  חתימה כוללת (<Ltr>result_digest</Ltr>):{" "}
                  <Ltr className="font-semibold text-[var(--good)]">
                    {outputsData.result_digest || job.result_digest || "ממתין לסיום"}
                  </Ltr>
                </span>
              </div>

              {outputsData.outputs.length === 0 ? (
                <div className="py-10 text-center text-[14px] text-[var(--muted)]">
                  טרם נשמרו פלטי ביצוע עבור משימה זו.
                </div>
              ) : (
                <div className="cg-table-frame cg-table-bounded rounded-[10px] border border-[var(--line)]">
                  <table className="cg-table" aria-label="פלטים מאומתים למשימה">
                    <thead>
                      <tr>
                        <th>מזהה פריט</th>
                        <th>עמדה / אתר</th>
                        <th>תמצית פלט מאומת</th>
                        <th className="end">חתימת פלט</th>
                      </tr>
                    </thead>
                    <tbody>
                      {outputsData.outputs.map((item) => {
                        const rowKey = `${job.id}:${item.item_id}`;
                        const isOpen = expandedKey === rowKey;
                        return (
                          <React.Fragment key={item.item_id}>
                            <tr
                              className="cg-row-click"
                              onClick={() => setExpandedKey(isOpen ? null : rowKey)}
                            >
                              <td>
                                <Ltr className="font-medium text-[var(--ink)]">{item.item_id}</Ltr>
                              </td>
                              <td>
                                <Ltr>{item.node_id || "—"}</Ltr>
                                {item.site_id && (
                                  <span className="ms-1.5 text-[12px] text-[var(--muted)]">
                                    ({siteLabelHe(item.site_id)})
                                  </span>
                                )}
                              </td>
                              <td className="whitespace-normal max-w-[300px] text-[13px] text-[var(--ink)]">
                                <Ltr>{formatTypedOutputSummary(outputsData.task_type, item.output)}</Ltr>
                              </td>
                              <td className="end">
                                <Ltr className="text-[12px] text-[var(--soft)]">
                                  {item.output_digest.slice(0, 14)}
                                </Ltr>
                              </td>
                            </tr>
                            {isOpen && (
                              <tr>
                                <td colSpan={4} className="whitespace-normal bg-[var(--wash)] px-4 py-3">
                                  <pre className="cg-pre mt-0 text-[12px]">
                                    {JSON.stringify(item.output, null, 2)}
                                  </pre>
                                </td>
                              </tr>
                            )}
                          </React.Fragment>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          ) : null}

          <div className="flex justify-end">
            <Button variant="secondary" onClick={onClose}>
              סגירה
            </Button>
          </div>
        </div>
      )}
    </DialogShell>
  );
};
