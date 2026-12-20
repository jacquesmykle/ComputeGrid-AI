import React, { useEffect, useRef, useState } from "react";
import { AlertTriangle, ArrowLeft } from "lucide-react";
import type { PlannerStatus } from "../types";
import { DEMO_DEFAULT_GOAL } from "../types";
import { Button } from "./ui/Button";
import { DialogShell } from "./ui/DialogShell";
import { Ltr } from "./ui/Ltr";

interface NewJobDialogProps {
  open: boolean;
  onClose: () => void;
  planner: PlannerStatus;
  killSwitchActive: boolean;
  onSubmitGoal: (
    goalTextHe: string,
    opts?: { docCount?: number; deadlineSec?: number }
  ) => Promise<any>;
}

export const NewJobDialog: React.FC<NewJobDialogProps> = ({
  open,
  onClose,
  planner,
  killSwitchActive,
  onSubmitGoal,
}) => {
  const [goalText, setGoalText] = useState("");
  const [deadlineSec, setDeadlineSec] = useState(90);
  const [submitting, setSubmitting] = useState(false);
  const [validationError, setValidationError] = useState<string | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const timer = window.setTimeout(() => textareaRef.current?.focus(), 30);
    return () => window.clearTimeout(timer);
  }, [open]);

  const handleClose = () => {
    setValidationError(null);
    onClose();
  };

  const handleLoadExample = () => {
    setGoalText(DEMO_DEFAULT_GOAL);
    setDeadlineSec(90);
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
      const res = await onSubmitGoal(trimmed, {
        docCount: 500,
        deadlineSec: Math.max(15, Number(deadlineSec) || 90),
      });
      if (res?.ok !== false) {
        setGoalText("");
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
            placeholder="תאר את המשימה בעברית..."
            disabled={killSwitchActive || submitting}
            className="cg-input mt-[9px] mb-[14px] block min-h-[123px] w-full resize-y leading-[1.55]"
          />
        </label>

        <button
          type="button"
          onClick={handleLoadExample}
          disabled={killSwitchActive || submitting}
          className="cg-link"
        >
          טעינת דוגמה עם 500 מסמכים
        </button>

        {validationError && (
          <p role="alert" className="mt-3 text-[14px] text-[var(--bad)]">
            {validationError}
          </p>
        )}

        <div className="my-[20px] grid gap-[14px]">
          <div className="flex flex-wrap items-center gap-[15px]">
            <label className="flex items-center gap-[10px] text-[15px] text-[var(--ink)]">
              <span>זמן יעד בשניות</span>
              <input
                type="number"
                min={15}
                max={600}
                value={deadlineSec}
                onChange={(e) => setDeadlineSec(Number(e.target.value))}
                disabled={killSwitchActive || submitting}
                dir="ltr"
                className="cg-input w-[95px] py-[7px]"
              />
            </label>
          </div>
          <span className="text-[14px] text-[var(--muted)]">
            מודל מקומי · <Ltr>{modelCaption}</Ltr>
          </span>
        </div>

        <div className="mt-[25px] flex flex-wrap items-center justify-between gap-[9px]">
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
