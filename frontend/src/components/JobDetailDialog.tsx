import React from "react";
import { CheckCircle2, Clock, FileText, Loader2, XCircle } from "lucide-react";
import type { JobInfo } from "../types";
import { formatTimeLtr } from "../types";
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
        <h3 className="cg-h3">{job.title}</h3>
        <p className="mt-1.5 text-[14px] leading-[1.65] text-[var(--muted)]">
          {job.goal_text_he}
        </p>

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
            <span>מסמכים ומקטעים</span>
            <span>
              <Ltr>
                {job.completed_docs} / {job.total_docs}
              </Ltr>{" "}
              <span className="text-[13px] text-[var(--muted)]">
                (<Ltr>{job.completed_chunks}/{job.total_chunks}</Ltr> מקטעים)
              </span>
            </span>
          </div>
          <div className="cg-pair">
            <span>זמן יעד (SLA)</span>
            <span>{job.deadline_sec} שניות</span>
          </div>
          <div className="cg-pair">
            <span>קצב עיבוד</span>
            <Ltr>{job.throughput_docs_per_sec.toFixed(1)} docs/s</Ltr>
          </div>
          <div className="cg-pair">
            <span>אנרגיה / חיסכון</span>
            <Ltr>
              {job.energy_consumed_wh.toFixed(2)} Wh · ₪{job.savings_ils.toFixed(4)}
            </Ltr>
          </div>
          <div className="cg-pair">
            <span>שיבושים שטופלו / התערבות ידנית</span>
            <Ltr>
              {job.disruptions_handled} / {job.human_interventions}
            </Ltr>
          </div>
          <div className="cg-pair">
            <span>שעת סיום</span>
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
