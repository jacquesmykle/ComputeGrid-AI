import React, { useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, ArrowLeft, ShieldAlert } from "lucide-react";
import type {
  CreateJobRequest,
  DataLabel,
  ExecutorSpec,
  NodeInfo,
  PlannerStatus,
  SiteInfo,
  TaskType,
} from "../types";
import { ALL_TASK_TYPES, DEMO_DEFAULT_GOAL } from "../types";
import {
  dataLabelHe,
  parseHebrewGoalClient,
  resolveOperationalState,
  siteLabelHe,
  sourceServerFamilyLabelHe,
  taskTypeLabelHe,
  unitLabelHe,
} from "../utils/hebrewFormat";
import { Button } from "./ui/Button";
import { DialogShell } from "./ui/DialogShell";
import { Ltr } from "./ui/Ltr";

interface NewJobDialogProps {
  open: boolean;
  onClose: () => void;
  initialTaskType?: TaskType | null;
  planner: PlannerStatus;
  sites: SiteInfo[];
  nodes: NodeInfo[];
  registeredExecutors: Record<string, ExecutorSpec>;
  killSwitchActive: boolean;
  onSubmitGoal: (
    goalTextHe: string,
    opts?: { docCount?: number; deadlineSec?: number; allowedSites?: string[] | null }
  ) => Promise<any>;
  onCreateJob: (req: CreateJobRequest) => Promise<any>;
}

const DEFAULT_TITLES: Record<TaskType, string> = {
  rag_embeddings: "יצירת Embeddings למסמכי RAG (ONNX)",
  text_classification: "סיווג מסמכים ארגוניים (ONNX E5)",
  log_analytics: "ניתוח וצבירת יומני מערכת (Logs)",
  media_transcode: "עיבוד וקידוד מקטעי מדיה",
  tabular_analytics: "אנליטיקה סטטיסטית למחיצות טבלאיות",
  ci_packaged_test: "הרצת חבילת בדיקות CI ארוזות",
  numerical_simulation: "סימולציה נומרית Monte Carlo (PCG64)",
};

const DEFAULT_COUNTS: Record<TaskType, number> = {
  rag_embeddings: 200,
  text_classification: 120,
  log_analytics: 80,
  media_transcode: 40,
  tabular_analytics: 60,
  ci_packaged_test: 24,
  numerical_simulation: 40,
};

export const NewJobDialog: React.FC<NewJobDialogProps> = ({
  open,
  onClose,
  initialTaskType,
  planner,
  sites,
  nodes,
  registeredExecutors,
  killSwitchActive,
  onSubmitGoal,
  onCreateJob,
}) => {
  const [mode, setMode] = useState<"structured" | "goal">("structured");

  // Structured Multi-Workload state (keyed remount resets cleanly on dialog open)
  const initialTask: TaskType = initialTaskType ?? "rag_embeddings";
  const [taskType, setTaskType] = useState<TaskType>(initialTask);
  const [title, setTitle] = useState<string>(DEFAULT_TITLES[initialTask]);
  const [titleTouched, setTitleTouched] = useState(false);
  const [itemCount, setItemCount] = useState<number>(DEFAULT_COUNTS[initialTask]);
  const [deadlineSec, setDeadlineSec] = useState<number>(90);
  const [priority, setPriority] = useState<"low" | "normal" | "high" | "critical">("normal");
  const [dataLabel, setDataLabel] = useState<DataLabel>("internal");
  const [structuredSite, setStructuredSite] = useState<string>("ALL");
  const [selectedNodeIds, setSelectedNodeIds] = useState<string[]>([]);
  const [reqCpuCores, setReqCpuCores] = useState<number>(0.5);
  const [reqRamGb, setReqRamGb] = useState<number>(0.5);
  const [reqGpuCount, setReqGpuCount] = useState<number>(0);

  // Hebrew Free-Text Goal state
  const [goalText, setGoalText] = useState("");
  const [docCountOverride, setDocCountOverride] = useState<string>("");
  const [deadlineOverride, setDeadlineOverride] = useState<string>("");
  const [goalSiteSelection, setGoalSiteSelection] = useState<string>("AUTO");

  const [submitting, setSubmitting] = useState(false);
  const [validationError, setValidationError] = useState<string | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    if (open && mode === "goal") {
      const timer = window.setTimeout(() => textareaRef.current?.focus(), 30);
      return () => window.clearTimeout(timer);
    }
  }, [open, mode]);

  const parsed = useMemo(() => parseHebrewGoalClient(goalText), [goalText]);

  const computeNodes = useMemo(
    () =>
      nodes
        .filter((n) => n.policy_group === "compute_only")
        .sort((a, b) => a.node_id.localeCompare(b.node_id)),
    [nodes]
  );

  const activeSpec = registeredExecutors[taskType];
  const unitHe = unitLabelHe(activeSpec?.unit_label || (taskType === "rag_embeddings" || taskType === "text_classification" ? "docs" : "items"));

  const handleSelectTaskType = (t: TaskType) => {
    setTaskType(t);
    if (!titleTouched) {
      setTitle(DEFAULT_TITLES[t]);
    }
    setItemCount(DEFAULT_COUNTS[t]);
    const spec = registeredExecutors[t];
    if (spec) {
      setReqCpuCores(spec.min_cpu_cores);
      setReqRamGb(spec.min_ram_gb);
    }
    setValidationError(null);
  };

  const toggleNodeId = (nid: string) => {
    setSelectedNodeIds((prev) =>
      prev.includes(nid) ? prev.filter((x) => x !== nid) : [...prev, nid]
    );
  };

  const handleClose = () => {
    setValidationError(null);
    onClose();
  };

  const handleLoadExample = () => {
    setGoalText(DEMO_DEFAULT_GOAL);
    setDocCountOverride("");
    setDeadlineOverride("");
    setGoalSiteSelection("AUTO");
    setValidationError(null);
    textareaRef.current?.focus();
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (killSwitchActive) {
      setValidationError("עצירת החירום פעילה — יש לשחרר אותה לפני שליחת משימות חדשות.");
      return;
    }

    setSubmitting(true);
    setValidationError(null);
    try {
      if (mode === "structured") {
        const cleanTitle = title.trim() || DEFAULT_TITLES[taskType];
        const req: CreateJobRequest = {
          title: cleanTitle,
          goal_text_he: cleanTitle,
          task_type: taskType,
          doc_count: Math.max(1, Math.min(2000, itemCount || 1)),
          deadline_sec: Math.max(10, Math.min(3600, deadlineSec || 90)),
          priority,
          data_label: dataLabel,
          allowed_sites: structuredSite === "ALL" ? null : [structuredSite],
          node_ids: selectedNodeIds.length > 0 ? selectedNodeIds : null,
          required_cpu_cores: reqCpuCores,
          required_ram_gb: reqRamGb,
          required_gpu_count: reqGpuCount,
        };
        const res = await onCreateJob(req);
        if (res?.ok !== false) {
          setSelectedNodeIds([]);
          setReqGpuCount(0);
          setDataLabel("internal");
          onClose();
        } else {
          const rulePart = res?.rule_name ? ` [${res.rule_name}]` : "";
          setValidationError(`${res?.reason_he || "המשימה נחסמה על ידי מנוע המדיניות."}${rulePart}`);
        }
      } else {
        const trimmed = goalText.trim();
        if (!trimmed) {
          setValidationError("יש להזין מטרה בעברית לפני השליחה לסוכן.");
          textareaRef.current?.focus();
          return;
        }
        const opts: { docCount?: number; deadlineSec?: number; allowedSites?: string[] | null } = {};
        if (docCountOverride.trim()) {
          opts.docCount = Math.max(10, Math.min(2000, Number(docCountOverride) || 500));
        }
        if (deadlineOverride.trim()) {
          opts.deadlineSec = Math.max(15, Math.min(3600, Number(deadlineOverride) || 90));
        }
        if (goalSiteSelection !== "AUTO" && goalSiteSelection !== "ALL") {
          opts.allowedSites = [goalSiteSelection];
        }
        const res = await onSubmitGoal(trimmed, opts);
        if (res?.ok !== false) {
          setGoalText("");
          setDocCountOverride("");
          setDeadlineOverride("");
          setGoalSiteSelection("AUTO");
          onClose();
        } else {
          setValidationError(res.reason_he || "המשימה נחסמה על ידי מנוע המדיניות.");
        }
      }
    } finally {
      setSubmitting(false);
    }
  };

  const resolvedDocCount = docCountOverride.trim()
    ? Math.max(10, Math.min(2000, Number(docCountOverride) || 500))
    : (parsed.docCount ?? 500);
  const resolvedDeadlineSec = deadlineOverride.trim()
    ? Math.max(15, Math.min(3600, Number(deadlineOverride) || 90))
    : (parsed.deadlineSec ?? 90);
  const resolvedAllowedSites =
    goalSiteSelection === "AUTO"
      ? parsed.allowedSites
      : goalSiteSelection === "ALL"
        ? null
        : [goalSiteSelection];

  const modelCaption = planner.ollama_available
    ? `Ollama · ${planner.ollama_model}`
    : planner.active_label_he;

  return (
    <DialogShell open={open} onClose={handleClose} size="lg" title="משימה חדשה">
      <div className="sticky top-0 z-10 border-b border-[var(--rule)] bg-[var(--wash)] px-[24px] py-2.5">
        <div className="cg-seg" role="tablist" aria-label="שיטת פתיחת משימה">
          <button
            type="button"
            role="tab"
            aria-selected={mode === "structured"}
            className={mode === "structured" ? "on" : ""}
            onClick={() => {
              setMode("structured");
              setValidationError(null);
            }}
          >
            משימה רב-סוגית (6 משפחות שרתים)
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "goal"}
            className={mode === "goal" ? "on" : ""}
            onClick={() => {
              setMode("goal");
              setValidationError(null);
            }}
          >
            מטרה חופשית בעברית (סוכן AI)
          </button>
        </div>
      </div>

      <form onSubmit={handleSubmit} className="px-[24px] py-[20px]">
        {killSwitchActive && (
          <div
            role="alert"
            className="mb-4 flex items-center gap-2.5 rounded-[8px] border border-[var(--badline)] bg-[color-mix(in_srgb,var(--bad)_7%,var(--paper))] px-3.5 py-2.5 text-[14px] text-[var(--bad)]"
          >
            <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>עצירת חירום פעילה — שליחת משימות חדשות חסומה עד לשחרור המתג.</span>
          </div>
        )}

        {mode === "structured" ? (
          <div className="space-y-4">
            {/* 7 Allowlisted Executors Grid */}
            <div>
              <div className="mb-2 text-[13.5px] font-semibold text-[var(--ink)]">
                בחר סוג עומס מאושר (7 מנועי ביצוע · 6 משפחות שרתי DC)
              </div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {ALL_TASK_TYPES.map((t) => {
                  const spec = registeredExecutors[t];
                  const selected = taskType === t;
                  return (
                    <button
                      key={t}
                      type="button"
                      onClick={() => handleSelectTaskType(t)}
                      disabled={killSwitchActive || submitting}
                      className={`rounded-[10px] border p-2.5 text-start transition-colors ${
                        selected
                          ? "border-[var(--accent)] bg-[var(--tint)]"
                          : "border-[var(--line)] bg-[var(--paper)] hover:border-[var(--control)] hover:bg-[var(--wash)]"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-1.5">
                        <span className="text-[13px] font-semibold text-[var(--ink)]">
                          {taskTypeLabelHe(t)}
                        </span>
                        <Ltr className="text-[11px] font-medium text-[var(--soft)]">
                          {spec?.executor_version || (t === "rag_embeddings" ? "v2.0" : "v1.0")}
                        </Ltr>
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11.5px] text-[var(--muted)]">
                        {spec?.source_server_family && (
                          <span>{sourceServerFamilyLabelHe(spec.source_server_family)}</span>
                        )}
                        {spec?.uses_onnx && (
                          <span className="rounded bg-[var(--wash)] px-1.5 py-0.2 text-[10.5px] font-semibold text-[var(--accent)]">
                            ONNX
                          </span>
                        )}
                      </div>
                    </button>
                  );
                })}
              </div>
              {activeSpec?.description_he && (
                <p className="mt-2 text-[12.5px] text-[var(--muted)]">{activeSpec.description_he}</p>
              )}
            </div>

            {/* Title & Core Parameters */}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="block text-[13px] font-medium text-[var(--ink)] sm:col-span-2">
                כותרת המשימה
                <input
                  type="text"
                  value={title}
                  onChange={(e) => {
                    setTitle(e.target.value);
                    setTitleTouched(true);
                  }}
                  disabled={killSwitchActive || submitting}
                  className="cg-input mt-1 w-full py-1.5 text-[14px]"
                />
              </label>

              <label className="block text-[13px] text-[var(--muted)]">
                כמות ({unitHe})
                <input
                  type="number"
                  min={1}
                  max={2000}
                  value={itemCount}
                  onChange={(e) => setItemCount(Math.max(1, Math.min(2000, Number(e.target.value) || 1)))}
                  disabled={killSwitchActive || submitting}
                  dir="ltr"
                  className="cg-input mt-1 w-full py-1.5 text-left"
                />
              </label>

              <label className="block text-[13px] text-[var(--muted)]">
                יעד SLA (שניות)
                <input
                  type="number"
                  min={10}
                  max={3600}
                  value={deadlineSec}
                  onChange={(e) => setDeadlineSec(Math.max(10, Math.min(3600, Number(e.target.value) || 90)))}
                  disabled={killSwitchActive || submitting}
                  dir="ltr"
                  className="cg-input mt-1 w-full py-1.5 text-left"
                />
              </label>

              <label className="block text-[13px] text-[var(--muted)]">
                סיווג מידע (<Ltr>data_label</Ltr>)
                <select
                  value={dataLabel}
                  onChange={(e) => setDataLabel(e.target.value as DataLabel)}
                  disabled={killSwitchActive || submitting}
                  className="cg-input mt-1 w-full py-1.5 text-[13.5px]"
                >
                  <option value="public">ציבורי (public)</option>
                  <option value="internal">פנימי (internal)</option>
                  <option value="confidential">חסוי (confidential — עמדות מוסמכות בלבד)</option>
                  <option value="restricted">מוגבל (restricted — נדחה במדיניות)</option>
                </select>
              </label>

              <label className="block text-[13px] text-[var(--muted)]">
                עדיפות ואתרי יעד
                <div className="mt-1 grid grid-cols-2 gap-2">
                  <select
                    value={priority}
                    onChange={(e) => setPriority(e.target.value as typeof priority)}
                    disabled={killSwitchActive || submitting}
                    className="cg-input w-full py-1.5 text-[13px]"
                  >
                    <option value="low">נמוכה</option>
                    <option value="normal">רגילה</option>
                    <option value="high">גבוהה</option>
                    <option value="critical">קריטית</option>
                  </select>
                  <select
                    value={structuredSite}
                    onChange={(e) => setStructuredSite(e.target.value)}
                    disabled={killSwitchActive || submitting}
                    className="cg-input w-full py-1.5 text-[13px]"
                  >
                    <option value="ALL">כל האתרים</option>
                    {sites.map((s) => (
                      <option key={s.site_id} value={s.site_id}>
                        {siteLabelHe(s.site_id)} בלבד
                      </option>
                    ))}
                  </select>
                </div>
              </label>
            </div>

            {dataLabel === "restricted" && (
              <div className="flex items-start gap-2 rounded-[8px] border border-[var(--busy)] bg-[var(--wash)] px-3 py-2 text-[12.5px] text-[var(--warn)]">
                <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                <span>
                  מדיניות האבטחה אוסרת האצלת נתונים ברמת <strong>{dataLabelHe("restricted")}</strong> לעמדות קצה.
                  שליחת המשימה תיבדק ותיחסם באופן דטרמיניסטי ותתועד ביומן הביקורת.
                </span>
              </div>
            )}

            {/* Optional Explicit Target Nodes & Resource Constraints */}
            <details className="cg-details mt-0">
              <summary>אפשרויות מתקדמות (עמדות מועדפות ודרישות משאבים)</summary>
              <div className="mt-3 space-y-3 rounded-[10px] border border-[var(--rule)] bg-[var(--wash)] p-3">
                <div>
                  <div className="mb-1.5 text-[12px] text-[var(--muted)]">
                    עמדות מועדפות (אופציונלי — גיבוי אוטומטי באתרים המותרים בעת חזרת משתמש)
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {computeNodes.map((n) => {
                      const chosen = selectedNodeIds.includes(n.node_id);
                      const op = resolveOperationalState(n);
                      return (
                        <button
                          key={n.node_id}
                          type="button"
                          onClick={() => toggleNodeId(n.node_id)}
                          className={`cg-pill cursor-pointer ${chosen ? "blue" : op === "unhealthy" ? "bad" : ""}`}
                        >
                          <Ltr>{n.node_id}</Ltr> ({siteLabelHe(n.site_id)})
                        </button>
                      );
                    })}
                  </div>
                </div>

                <div className="grid grid-cols-3 gap-2.5 text-[12px] text-[var(--muted)]">
                  <label className="block">
                    מינ׳ ליבות CPU
                    <input
                      type="number"
                      step="0.25"
                      min={0.1}
                      max={64}
                      value={reqCpuCores}
                      onChange={(e) => setReqCpuCores(Math.max(0.1, Number(e.target.value) || 0.5))}
                      dir="ltr"
                      className="cg-input mt-1 w-full py-1 text-left"
                    />
                  </label>
                  <label className="block">
                    מינ׳ RAM (GiB)
                    <input
                      type="number"
                      step="0.25"
                      min={0.1}
                      max={256}
                      value={reqRamGb}
                      onChange={(e) => setReqRamGb(Math.max(0.1, Number(e.target.value) || 0.5))}
                      dir="ltr"
                      className="cg-input mt-1 w-full py-1 text-left"
                    />
                  </label>
                  <label className="block">
                    דרישת GPU (0 במעבדה)
                    <input
                      type="number"
                      min={0}
                      max={8}
                      value={reqGpuCount}
                      onChange={(e) => setReqGpuCount(Math.max(0, Number(e.target.value) || 0))}
                      dir="ltr"
                      className="cg-input mt-1 w-full py-1 text-left"
                    />
                  </label>
                </div>
              </div>
            </details>
          </div>
        ) : (
          <div>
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
                className="cg-input mt-[9px] mb-[12px] block min-h-[112px] w-full resize-y leading-[1.55]"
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

            <div className="my-[16px] grid gap-[12px] rounded-[10px] border border-[var(--rule)] bg-[var(--wash)] p-3.5">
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
                      value={goalSiteSelection}
                      onChange={(e) => setGoalSiteSelection(e.target.value)}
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
                מודל מקומי · <Ltr>{modelCaption}</Ltr>
              </span>
            </div>
          </div>
        )}

        {validationError && (
          <div
            role="alert"
            className="mt-4 flex items-start gap-2 rounded-[8px] border border-[var(--badline)] bg-[color-mix(in_srgb,var(--bad)_7%,var(--paper))] px-3.5 py-2.5 text-[13.5px] text-[var(--bad)]"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{validationError}</span>
          </div>
        )}

        <div className="mt-[22px] flex flex-wrap items-center justify-between gap-[9px]">
          <Button variant="secondary" onClick={handleClose} disabled={submitting}>
            ביטול
          </Button>
          <Button
            type="submit"
            variant="primary"
            loading={submitting}
            disabled={killSwitchActive || (mode === "goal" && !goalText.trim())}
            icon={<ArrowLeft className="h-[18px] w-[18px]" />}
          >
            {mode === "structured" ? "שיגור משימה לשרת הראשי" : "שליחה לסוכן"}
          </Button>
        </div>
      </form>
    </DialogShell>
  );
};
