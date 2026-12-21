import React from "react";
import { CheckCircle2, Clock, FileText, Loader2, XCircle } from "lucide-react";
import type { JobInfo } from "../types";
import { formatTimeLtr } from "../types";
import { renderMixedHebrew, siteLabelHe } from "../utils/hebrewFormat";
import { Button } from "./ui/Button";
import { DialogShell } from "./ui/DialogShell";
import { Ltr } from "./ui/Ltr";

interface JobDetailDialogProps {
  job: JobInfo | null;
  onClose: () => void;
  onOpenReport: (jobId: string) => void;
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
}) => {
  if (!job) return null;

  return (
    <DialogShell
      open={Boolean(job)}
      onClose={onClose}
      title={
        <span>
          פרטי משימה · <Ltr>{job.id}</Ltr>
        </span>
      }
    >
      <div className="px-[24px] py-[22px]">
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
            <span>מצב</span>
            <JobStatusText status={job.status} />
          </div>
          <div className="cg-pair">
            <span>עדיפות</span>
            <span>{PRIORITY_HE[job.priority] || job.priority}</span>
          </div>
          <div className="cg-pair">
            <span>אתרים מותרים / נבחרים</span>
            <span>
              {job.allowed_sites.length > 0 ? job.allowed_sites.map(siteLabelHe).join(", ") : "כל האתרים"}
              {job.selected_sites.length > 0 && ` ← ${job.selected_sites.map(siteLabelHe).join(", ")}`}
            </span>
          </div>
          <div className="cg-pair">
            <span>מסמכים ייחודיים מאומתים / חוזרים</span>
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
              <Ltr>{job.deadline_sec}s</Ltr> · <Ltr>{job.throughput_docs_per_sec.toFixed(1)} docs/s</Ltr>
            </span>
          </div>
          <div className="cg-pair">
            <span>אנרגיית משימה / הפרש עלות</span>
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

        <div className="mt-[25px] flex flex-wrap items-center justify-between gap-2">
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
    </DialogShell>
  );
};
