import React, { useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, ArrowLeft } from "lucide-react";
import type { PlannerStatus, SiteInfo } from "../types";
import { DEMO_DEFAULT_GOAL } from "../types";
import { parseHebrewGoalClient, siteLabelHe } from "../utils/hebrewFormat";
import { Button } from "./ui/Button";
import { DialogShell } from "./ui/DialogShell";
import { Ltr } from "./ui/Ltr";

interface NewJobDialogProps {
  open: boolean;
  onClose: () => void;
  planner: PlannerStatus;
  sites: SiteInfo[];
  killSwitchActive: boolean;
  onSubmitGoal: (
    goalTextHe: string,
    opts?: { docCount?: number; deadlineSec?: number; allowedSites?: string[] | null }
  ) => Promise<any>;
}

export const NewJobDialog: React.FC<NewJobDialogProps> = ({
  open,
  onClose,
  planner,
  sites,
  killSwitchActive,
  onSubmitGoal,
}) => {
  const [goalText, setGoalText] = useState("");
  const [docCountOverride, setDocCountOverride] = useState<string>("");
  const [deadlineOverride, setDeadlineOverride] = useState<string>("");
  const [siteSelection, setSiteSelection] = useState<string>("AUTO");
  const [submitting, setSubmitting] = useState(false);
  const [validationError, setValidationError] = useState<string | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const timer = window.setTimeout(() => textareaRef.current?.focus(), 30);
    return () => window.clearTimeout(timer);
  }, [open]);

  const parsed = useMemo(() => parseHebrewGoalClient(goalText), [goalText]);

  const resolvedDocCount = docCountOverride.trim()
    ? Math.max(10, Math.min(2000, Number(docCountOverride) || 500))
    : (parsed.docCount ?? 500);
  const resolvedDeadlineSec = deadlineOverride.trim()
    ? Math.max(15, Math.min(3600, Number(deadlineOverride) || 90))
    : (parsed.deadlineSec ?? 90);
  const resolvedAllowedSites =
    siteSelection === "AUTO"
      ? parsed.allowedSites
      : siteSelection === "ALL"
        ? null
        : [siteSelection];

  const handleClose = () => {
    setValidationError(null);
    onClose();
  };

  const handleLoadExample = () => {
    setGoalText(DEMO_DEFAULT_GOAL);
    setDocCountOverride("");
    setDeadlineOverride("");
    setSiteSelection("AUTO");
    setValidationError(null);
    textareaRef.current?.focus();
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = goalText.trim();
    if (!trimmed) {
      setValidationError("יש להזין מטרה בעברית לפני השליחה לסוכן.");
      textareaRef.current?.focus();
      return;
    }
    if (killSwitchActive) {
      setValidationError("עצירת החירום פעילה — יש לשחרר אותה לפני שליחת משימות חדשות.");
      return;
    }

    setSubmitting(true);
    setValidationError(null);
    try {
      // Only transmit explicit numeric overrides when the user actually filled them;
      // otherwise let the backend Hebrew goal parser resolve free-text numbers cleanly!
      const opts: { docCount?: number; deadlineSec?: number; allowedSites?: string[] | null } = {};
      if (docCountOverride.trim()) {
        opts.docCount = resolvedDocCount;
      }
      if (deadlineOverride.trim()) {
        opts.deadlineSec = resolvedDeadlineSec;
      }
      if (siteSelection !== "AUTO" && siteSelection !== "ALL") {
        opts.allowedSites = [siteSelection];
      }

      const res = await onSubmitGoal(trimmed, opts);
      if (res?.ok !== false) {
        setGoalText("");
        setDocCountOverride("");
        setDeadlineOverride("");
        setSiteSelection("AUTO");
        onClose();
      } else {
        setValidationError(res.reason_he || "המשימה נחסמה על ידי מנוע המדיניות.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  const modelCaption = planner.ollama_available
    ? `Ollama · ${planner.ollama_model}`
    : planner.active_label_he;

  return (
    <DialogShell open={open} onClose={handleClose} title="משימה חדשה">
      <form onSubmit={handleSubmit} className="px-[24px] py-[22px]">
        {killSwitchActive && (
          <div
            role="alert"
            className="mb-4 flex items-center gap-2.5 rounded-[8px] border border-[var(--badline)] bg-[color-mix(in_srgb,var(--bad)_7%,var(--paper))] px-3.5 py-2.5 text-[14px] text-[var(--bad)]"
          >
            <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>עצירת חירום פעילה — שליחת משימות חדשות חסומה עד לשחרור המתג.</span>
          </div>
        )}

        <label className="block text-[15px] font-medium text-[var(--ink)]">
          מה תרצה לבצע?
          <textarea
            ref={textareaRef}
            value={goalText}
            onChange={(e) => {
              setGoalText(e.target.value);
              if (validationError) setValidationError(null);
            }}
            placeholder="לדוגמה: עבד 120 מסמכים תוך 60 שניות באתר א׳ בלבד..."
            disabled={killSwitchActive || submitting}
            className="cg-input mt-[9px] mb-[12px] block min-h-[116px] w-full resize-y leading-[1.55]"
          />
        </label>

        <div className="flex flex-wrap items-center justify-between gap-2">
          <button
            type="button"
            onClick={handleLoadExample}
            disabled={killSwitchActive || submitting}
            className="cg-link"
          >
            טעינת דוגמה עם 500 מסמכים
          </button>

          {goalText.trim() && (
            <span className="text-[13px] text-[var(--muted)]">
              פענוח חי: <Ltr className="font-semibold text-[var(--ink)]">{resolvedDocCount}</Ltr> מסמכים ·{" "}
              <Ltr className="font-semibold text-[var(--ink)]">{resolvedDeadlineSec}s</Ltr> ·{" "}
              {resolvedAllowedSites ? resolvedAllowedSites.map(siteLabelHe).join(", ") : "כל האתרים"}
            </span>
          )}
        </div>

        {validationError && (
          <p role="alert" className="mt-3 text-[14px] text-[var(--bad)]">
            {validationError}
          </p>
        )}

        <div className="my-[18px] grid gap-[14px] rounded-[10px] border border-[var(--rule)] bg-[var(--wash)] p-3.5">
          <div className="flex flex-wrap items-center gap-[14px]">
            <label className="flex items-center gap-[8px] text-[14px] text-[var(--ink)]">
              <span>עקיפת מסמכים</span>
              <input
                type="number"
                min={10}
                max={2000}
                value={docCountOverride}
                placeholder={String(parsed.docCount ?? 500)}
                onChange={(e) => setDocCountOverride(e.target.value)}
                disabled={killSwitchActive || submitting}
                dir="ltr"
                className="cg-input w-[88px] py-[6px]"
              />
            </label>

            <label className="flex items-center gap-[8px] text-[14px] text-[var(--ink)]">
              <span>יעד בשניות</span>
              <input
                type="number"
                min={15}
                max={3600}
                value={deadlineOverride}
                placeholder={String(parsed.deadlineSec ?? 90)}
                onChange={(e) => setDeadlineOverride(e.target.value)}
                disabled={killSwitchActive || submitting}
                dir="ltr"
                className="cg-input w-[88px] py-[6px]"
              />
            </label>

            {sites.length > 1 && (
              <label className="flex items-center gap-[8px] text-[14px] text-[var(--ink)]">
                <span>מיקום</span>
                <select
                  value={siteSelection}
                  onChange={(e) => setSiteSelection(e.target.value)}
                  disabled={killSwitchActive || submitting}
                  className="cg-input py-[6px] text-[13px]"
                >
                  <option value="AUTO">לפי הטקסט (אוטומטי)</option>
                  <option value="ALL">כל האתרים</option>
                  {sites.map((s) => (
                    <option key={s.site_id} value={s.site_id}>
                      {siteLabelHe(s.site_id)} בלבד
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>

          <span className="text-[13px] text-[var(--muted)]">
            מודל מקומי · <Ltr>{modelCaption}</Ltr> · עיבוד Embeddings מאושר בלבד
          </span>
        </div>

        <div className="mt-[22px] flex flex-wrap items-center justify-between gap-[9px]">
          <Button variant="secondary" onClick={handleClose} disabled={submitting}>
            ביטול
          </Button>
          <Button
            type="submit"
            variant="primary"
            loading={submitting}
            disabled={killSwitchActive || !goalText.trim()}
            icon={<ArrowLeft className="h-[18px] w-[18px]" />}
          >
            שליחה לסוכן
          </Button>
        </div>
      </form>
    </DialogShell>
  );
};
