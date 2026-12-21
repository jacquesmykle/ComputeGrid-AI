import React from "react";
import type {
  AgentLogEntry,
  DataLabel,
  EnergySavingSubstate,
  HealthCheckName,
  HealthCheckStatus,
  HealthSeverity,
  IncidentStatus,
  InitialCohort,
  NodeInfo,
  NodeStatus,
  OperationalState,
  PerformanceTier,
  PolicyAuditEntry,
  SourceServerFamily,
  TaskType,
  UserRole,
} from "../types";
import { Ltr } from "../components/ui/Ltr";

/**
 * Isolate contiguous Latin technical phrases (e.g. "RAG Embeddings", "WS-06", "402 W", "JOB-891EC594")
 * inside a single <bdi dir="ltr"> so multi-word English sequences and hyphenated IDs never flip or break across RTL lines.
 */
export function renderMixedHebrew(text: string): React.ReactNode {
  if (!text) return text;
  const normalized = text.replace(/(^|[\s(])([ובלמכשה]{1,2})-(\d|[A-Za-z₪])/g, "$1$2־$3");

  const tokenPattern = /(?:₪-?\d[\d.,]*|-?\d[\d.,]*%?|[A-Za-z][A-Za-z0-9._:/-]*)/g;
  const unitSet = new Set([
    "W",
    "Wh",
    "kWh",
    "docs/s",
    "docs/Wh",
    "ms",
    "s",
    "GB",
    "GiB",
    "MB",
    "Mbps",
    "GPU",
    "CPU",
    "cores",
    "M",
    "h",
    "d",
    "°C",
  ]);
  const trailingPunct = new Set([".", ",", ":", ";", "-", "/"]);

  const ranges: Array<{ start: number; end: number; isNum: boolean }> = [];
  let match: RegExpExecArray | null;
  while ((match = tokenPattern.exec(normalized)) !== null) {
    const start = match.index;
    let end = start + match[0].length;
    while (end > start && trailingPunct.has(normalized[end - 1])) {
      end -= 1;
    }
    if (end <= start) continue;

    const tok = normalized.slice(start, end);
    const isNum = /^-?\d/.test(tok) && !tok.endsWith("%");
    const prev = ranges[ranges.length - 1];
    const gap = prev ? normalized.slice(prev.end, start) : null;

    if (prev && (gap === "" || gap === " ")) {
      if (prev.isNum && unitSet.has(tok)) {
        prev.end = end;
        prev.isNum = false;
        continue;
      }
      if (gap === " " && !prev.isNum && !isNum) {
        prev.end = end;
        continue;
      }
    }
    ranges.push({ start, end, isNum });
  }

  const finalRanges = ranges.filter((r) => !r.isNum);
  if (finalRanges.length === 0) return normalized;

  const parts: React.ReactNode[] = [];
  let cursor = 0;
  let key = 0;
  for (const r of finalRanges) {
    if (r.start > cursor) {
      parts.push(<React.Fragment key={`t-${key++}`}>{normalized.slice(cursor, r.start)}</React.Fragment>);
    }
    parts.push(<Ltr key={`l-${key++}`}>{normalized.slice(r.start, r.end)}</Ltr>);
    cursor = r.end;
  }
  if (cursor < normalized.length) {
    parts.push(<React.Fragment key={`t-${key}`}>{normalized.slice(cursor)}</React.Fragment>);
  }
  return parts;
}

// ============================================================================
// Disjoint 7-State Operational Classification (Primary V2 Source of Truth)
// ============================================================================

export type DisplayStateKey = OperationalState;

export interface DisplayStateMeta {
  key: OperationalState;
  dotClass: "ok" | "blue" | "busy" | "idle" | "bad";
  labelShort: string;
  labelFull: string;
  sublabel?: string;
  rank: number;
}

const KNOWN_OP_STATES = new Set<OperationalState>([
  "compute_ready",
  "computing",
  "energy_saving",
  "unhealthy",
  "protected",
  "temporarily_busy",
  "unknown",
]);

/**
 * Resolve the authoritative disjoint operational state of a workstation.
 * Always prioritizes backend v2 `operational_state` (fixing the legacy status="available" bug on unhealthy PCs!).
 */
export function resolveOperationalState(node: NodeInfo): OperationalState {
  const raw = node.operational_state as OperationalState | undefined;
  if (raw && KNOWN_OP_STATES.has(raw)) {
    return raw;
  }
  // Safe fallback if a legacy snapshot lacks operational_state
  if (!node.connected || node.connection_state === "disconnected" || node.status === "offline") {
    return "unknown";
  }
  if (node.policy_group === "protected" || node.is_critical) {
    return "protected";
  }
  if (node.health_status === "unhealthy" || (node.active_faults_count ?? 0) > 0 || node.status === "error") {
    return "unhealthy";
  }
  if (node.execution_state === "executing" || node.status === "processing") {
    return "computing";
  }
  if (node.policy_group === "energy_only") {
    return "energy_saving";
  }
  if (node.presence_state === "active" || node.presence_state === "remote_active" || node.status === "user_active") {
    return "temporarily_busy";
  }
  if (node.policy_group === "compute_only" && node.offer_active) {
    return "compute_ready";
  }
  return "unknown";
}

export function energySavingSubstateLabelHe(sub?: EnergySavingSubstate | string | null): string {
  switch (sub) {
    case "eligible":
      return "זכאית לחיסכון";
    case "countdown":
      return "ספירה לאחור לכיבוי";
    case "asleep":
      return "בשינה [סימולציה]";
    case "off":
      return "כבויה [סימולציה]";
    default:
      return "חיסכון בחשמל";
  }
}

export function operationalStateLabelHe(state: OperationalState | string): string {
  switch (state) {
    case "computing":
      return "בעיבוד פעיל";
    case "compute_ready":
      return "כשירה לעיבוד";
    case "energy_saving":
      return "חיסכון בחשמל";
    case "unhealthy":
      return "לא תקינה";
    case "protected":
      return "מוגנת";
    case "temporarily_busy":
      return "עסוקה זמנית";
    default:
      return "לא ידוע";
  }
}

export function operationalStateDotClass(state: OperationalState | string): "ok" | "blue" | "busy" | "idle" | "bad" {
  switch (state) {
    case "computing":
      return "blue";
    case "compute_ready":
      return "ok";
    case "unhealthy":
      return "bad";
    case "protected":
    case "temporarily_busy":
      return "busy";
    case "energy_saving":
    default:
      return "idle";
  }
}

export function nodeDisplayState(node: NodeInfo): DisplayStateMeta {
  const op = resolveOperationalState(node);
  const sub = node.energy_saving_substate as EnergySavingSubstate | undefined;
  const faults = node.active_faults_count ?? 0;

  switch (op) {
    case "computing":
      return {
        key: "computing",
        dotClass: "blue",
        labelShort: "בעיבוד פעיל",
        labelFull: "בעיבוד פעיל (מקטע עיבוד מבוזר)",
        rank: 0,
      };
    case "compute_ready":
      return {
        key: "compute_ready",
        dotClass: "ok",
        labelShort: "כשירה לעיבוד",
        labelFull: node.offer_active ? "כשירה לעיבוד (הצעה מקומית פעילה)" : "כשירה לעיבוד",
        rank: 1,
      };
    case "unhealthy":
      return {
        key: "unhealthy",
        dotClass: "bad",
        labelShort: faults > 0 ? `לא תקינה (${faults})` : "לא תקינה",
        labelFull:
          faults > 0
            ? `לא תקינה · ${faults} תקלות תקינות פתוחות (הצעות עיבוד הוסרו)`
            : "לא תקינה · הצעות עיבוד הוסרו עד לבדיקה תקינה",
        sublabel: faults > 0 ? `${faults} תקלות` : undefined,
        rank: 2,
      };
    case "temporarily_busy":
      return {
        key: "temporarily_busy",
        dotClass: "busy",
        labelShort: "עסוקה זמנית",
        labelFull: "עסוקה זמנית · משתמש פעיל או בתקופת צינון",
        rank: 3,
      };
    case "energy_saving": {
      const subLabel = energySavingSubstateLabelHe(sub);
      const isCountdown = sub === "countdown" || node.power_state === "shutdown_pending";
      return {
        key: "energy_saving",
        dotClass: isCountdown ? "busy" : "idle",
        labelShort: sub && sub !== "none" ? subLabel : "חיסכון בחשמל",
        labelFull: `חיסכון בחשמל · ${subLabel}`,
        sublabel: subLabel,
        rank: 4,
      };
    }
    case "protected":
      return {
        key: "protected",
        dotClass: "busy",
        labelShort: "מוגנת",
        labelFull: node.is_critical ? "מוגנת · עמדה קריטית (ללא מגע)" : "מוגנת · החרגת תפקיד/מדיניות",
        rank: 5,
      };
    default:
      return {
        key: "unknown",
        dotClass: !node.connected ? "bad" : "idle",
        labelShort: !node.connected ? "מנותקת" : "לא ידוע",
        labelFull: !node.connected ? "הקשר נותק / ממתינה לרישום משער האתר" : "מצב לא ידוע (בטוח)",
        rank: 6,
      };
  }
}

export function nodeStatusMeta(status: NodeStatus): {
  dotClass: string;
  labelShort: string;
  labelFull: string;
  filterKey: "available" | "user_active" | "sleep" | "processing" | "offline";
} {
  switch (status) {
    case "processing":
      return { dotClass: "blue", labelShort: "בעיבוד פעיל", labelFull: "בעיבוד פעיל", filterKey: "processing" };
    case "available":
      return { dotClass: "ok", labelShort: "כשירה לעיבוד", labelFull: "כשירה לעיבוד", filterKey: "available" };
    case "user_active":
      return { dotClass: "busy", labelShort: "עסוקה זמנית", labelFull: "עסוקה זמנית", filterKey: "user_active" };
    case "sleep":
      return { dotClass: "idle", labelShort: "כבויה בהדמיה", labelFull: "כבויה בהדמיה [סימולציה]", filterKey: "sleep" };
    default:
      return { dotClass: "bad", labelShort: "הקשר נותק", labelFull: "הקשר נותק / תקלה", filterKey: "offline" };
  }
}

// ============================================================================
// V2 Domain Label Formatters
// ============================================================================

export function performanceTierLabelHe(tier?: PerformanceTier | string | null): string {
  switch (tier) {
    case "strong":
      return "חזקה";
    case "medium":
      return "בינונית";
    case "weak":
      return "חלשה";
    default:
      return "לא ידועה";
  }
}

export function initialCohortLabelHe(cohort?: InitialCohort | string | null): string {
  switch (cohort) {
    case "healthy_strong":
      return "חזקות תקינות";
    case "healthy_medium":
      return "בינוניות תקינות";
    case "weak":
      return "חלשות (חיסכון)";
    case "protected":
      return "מוגנות";
    case "faulty":
      return "תקולות ברות-תיקון";
    default:
      return "לא מסווגות";
  }
}

export function healthCheckNameLabelHe(name: HealthCheckName | string): string {
  switch (name) {
    case "cpu_health":
      return "תקינות מעבד וטמפרטורה";
    case "memory_health":
      return "תקינות זיכרון (RAM)";
    case "disk_health":
      return "שטח דיסק ו-Scratch";
    case "network_health":
      return "קישוריות ורוחב פס";
    case "os_health":
      return "תקינות מערכת הפעלה";
    case "gpu_health":
      return "מאיצי GPU (אימות)";
    case "security_compliance":
      return "תאימות אבטחה ומדיניות";
    case "agent_health":
      return "בריאות סוכן הקצה";
    default:
      return name;
  }
}

export function healthCheckStatusLabelHe(status: HealthCheckStatus | string): string {
  switch (status) {
    case "pass":
      return "תקין";
    case "warn":
      return "אזהרה";
    case "fail":
      return "נכשל";
    case "not_applicable":
      return "לא רלוונטי";
    default:
      return "לא ידוע";
  }
}

export function severityLabelHe(sev: HealthSeverity | string): string {
  switch (sev) {
    case "critical":
      return "קריטי";
    case "high":
      return "גבוה";
    case "medium":
      return "בינוני";
    case "low":
      return "נמוך";
    default:
      return "מידע";
  }
}

export function incidentStatusLabelHe(status: IncidentStatus | string): string {
  switch (status) {
    case "open":
      return "פתוחה";
    case "acknowledged":
      return "אושרה לטיפול";
    case "retesting":
    case "retest_pending":
      return "בבדיקה מחדש";
    case "resolved":
      return "נפתרה";
    default:
      return status;
  }
}

export function taskTypeLabelHe(taskType: TaskType | string): string {
  switch (taskType) {
    case "rag_embeddings":
      return "יצירת Embeddings (RAG)";
    case "text_classification":
      return "סיווג מסמכים (ONNX)";
    case "log_analytics":
      return "ניתוח יומני מערכת";
    case "media_transcode":
      return "עיבוד וקידוד מדיה";
    case "tabular_analytics":
      return "אנליטיקה טבלאית";
    case "ci_packaged_test":
      return "בדיקות CI ארוזות";
    case "numerical_simulation":
      return "סימולציה נומרית (Monte Carlo)";
    default:
      return taskType;
  }
}

export function sourceServerFamilyLabelHe(family: SourceServerFamily | string): string {
  switch (family) {
    case "ai_server":
      return "שרת AI";
    case "monitoring_server":
      return "שרת ניטור";
    case "video_server":
      return "שרת וידאו ומדיה";
    case "analytics_server":
      return "שרת אנליטיקה";
    case "cicd_server":
      return "שרת CI/CD";
    case "simulation_server":
      return "שרת סימולציה";
    default:
      return family;
  }
}

export function unitLabelHe(unit?: string | null): string {
  switch (unit) {
    case "docs":
      return "מסמכים";
    case "log_batches":
      return "אצוות יומנים";
    case "segments":
      return "מקטעי מדיה";
    case "partitions":
      return "מחיצות";
    case "test_cases":
      return "מקרי בדיקה";
    default:
      return "פריטים";
  }
}

export function dataLabelHe(label?: DataLabel | string | null): string {
  switch (label) {
    case "public":
      return "ציבורי";
    case "internal":
      return "פנימי";
    case "confidential":
      return "חסוי";
    case "restricted":
      return "מוגבל (חסום להאצלה)";
    default:
      return label || "פנימי";
  }
}

export function demandStatusLabelHe(status: string): string {
  switch (status) {
    case "submitted":
      return "הוגשה";
    case "queued":
      return "בתור";
    case "running":
      return "בעיבוד";
    case "completed":
      return "הושלמה";
    case "acknowledged":
      return "אושרה במקור";
    case "failed":
      return "נכשלה";
    case "cancelled":
      return "בוטלה";
    case "rejected":
      return "נדחתה במדיניות";
    default:
      return status;
  }
}

export function policyGroupLabelHe(group: string): string {
  switch (group) {
    case "compute_only":
      return "עיבוד בלבד";
    case "energy_only":
      return "חיסכון חשמל";
    case "protected":
      return "מוגנת";
    default:
      return "לא מסווגת";
  }
}

export function hardwareClassLabelHe(cls: string): string {
  switch (cls) {
    case "capable":
      return "כשירת חומרה לעיבוד";
    case "weak":
      return "חלשה (חיסכון חשמל)";
    default:
      return "לא מאומתת";
  }
}

export function presenceLabelHe(presence: string): string {
  switch (presence) {
    case "active":
      return "משתמש פעיל מקומית";
    case "remote_active":
      return "משתמש פעיל מרחוק";
    case "idle":
      return "פנויה (חוסר פעילות)";
    case "logged_off":
      return "מנותק (Logged off)";
    default:
      return "לא ידוע (מצב בטוח)";
  }
}

export function siteLabelHe(siteId: string): string {
  if (siteId === "SITE-A") return "אתר א׳";
  if (siteId === "SITE-B") return "אתר ב׳";
  if (siteId === "ALL") return "כל האתרים";
  return siteId;
}

export function roleLabelHe(role: UserRole | string): string {
  if (role === "admin") return "מנהל מערכת";
  if (role === "operator") return "מפעיל";
  return "צופה";
}

export function shortStationDisplayName(displayNameHe: string): string {
  return (
    displayNameHe
      .replace(/^עמדת\s+/, "")
      .replace(/\(קריטית\)$/, "")
      .replace(/\(מוגנת[^)]*\)$/, "")
      .replace(/\(תקלה[^)]*\)$/, "")
      .replace(/\(שטח דיסק[^)]*\)$/, "")
      .replace(/\(חוסר תאימות[^)]*\)$/, "")
      .trim()
      .replace(/\s+\d{2}$/, "")
      .trim() || displayNameHe
  );
}

/**
 * Client-side preview of Hebrew free-text goal parsing (mirrors backend orchestrator parser).
 */
export function parseHebrewGoalClient(goalTextHe: string): {
  docCount: number | null;
  deadlineSec: number | null;
  allowedSites: string[] | null;
} {
  const text = goalTextHe.trim();
  let docCount: number | null = null;
  const docMatch = text.match(/(\d{2,4})\s*מסמכ/);
  if (docMatch) {
    docCount = Math.max(10, Math.min(2000, Number(docMatch[1])));
  }

  let deadlineSec: number | null = null;
  const secMatch = text.match(/(\d{2,4})\s*שני/);
  if (secMatch) {
    deadlineSec = Math.max(15, Math.min(3600, Number(secMatch[1])));
  } else {
    const minMatch = text.match(/(\d{1,3})\s*דק/);
    if (minMatch) {
      deadlineSec = Math.max(15, Math.min(3600, Number(minMatch[1]) * 60));
    }
  }

  let allowedSites: string[] | null = null;
  const hasA = text.includes("אתר א") || text.toUpperCase().includes("SITE-A");
  const hasB = text.includes("אתר ב") || text.toUpperCase().includes("SITE-B");
  if (hasA && !hasB) allowedSites = ["SITE-A"];
  else if (hasB && !hasA) allowedSites = ["SITE-B"];

  return { docCount, deadlineSec, allowedSites };
}

/**
 * Structured event summarizer: uses structured `node_id`, `site_id`, `reason_code`, `actor`.
 */
export function summarizeDecision(entry: AgentLogEntry): {
  title: string;
  detail: string;
  outcomeLabel: "אושר" | "תכנון מחדש" | "נחסם";
  outcomeTone: "ok" | "blue" | "bad";
} {
  const type = entry.event_type.toUpperCase();
  const decision = (entry.decision_he || "").trim();
  const outcome = (entry.outcome_he || "").trim();
  const scopeTag = [entry.site_id ? siteLabelHe(entry.site_id) : null, entry.node_id].filter(Boolean).join(" · ");

  const outcomeLabel: "אושר" | "תכנון מחדש" | "נחסם" =
    entry.policy_verdict === "blocked"
      ? "נחסם"
      : entry.plan_changed || type === "POWER_CAP_CHANGED" || type === "REPLAN_EXECUTED" || type === "SITE_DISCONNECTED"
        ? "תכנון מחדש"
        : "אושר";

  const outcomeTone: "ok" | "blue" | "bad" =
    outcomeLabel === "נחסם" ? "bad" : outcomeLabel === "תכנון מחדש" ? "blue" : "ok";

  if (type === "KILL_SWITCH") {
    return {
      title: "עצירת חירום ננעלה",
      detail: decision || outcome || "כל המשימות הופסקו והצעות העיבוד בוטלו עד לשחרור מנהל",
      outcomeLabel,
      outcomeTone,
    };
  }
  if (entry.policy_verdict === "blocked") {
    return {
      title: scopeTag ? `פעולה נחסמה · ${scopeTag}` : "פעולה נחסמה על ידי המדיניות",
      detail: outcome || decision || entry.reason_code || "כלל בטיחות הופעל",
      outcomeLabel,
      outcomeTone,
    };
  }
  if (type === "JOB_COMPLETED") {
    return {
      title: "המשימה הושלמה",
      detail: decision.split(/[.。]/)[0] || "המשימה הסתיימה והתוצאות המאומתות נשמרו",
      outcomeLabel,
      outcomeTone,
    };
  }
  if (type === "PLAN_CREATED" || type === "PLAN_SUMMARY") {
    return {
      title: scopeTag ? `משימה יצאה לדרך · ${scopeTag}` : "המשימה יצאה לדרך",
      detail: decision.split(/[.。]/)[0] || outcome,
      outcomeLabel,
      outcomeTone,
    };
  }
  if (type === "SITE_DISCONNECTED") {
    return {
      title: entry.site_id ? `ניתוק שער · ${siteLabelHe(entry.site_id)}` : "ניתוק שער אתר",
      detail: decision.split(/[.。]/)[0] || "העומס הועבר לאתרים מחוברים",
      outcomeLabel,
      outcomeTone,
    };
  }
  if (type === "POWER_CAP_CHANGED") {
    return {
      title: "מגבלת ההספק עודכנה",
      detail: outcome.split(/[.。]/)[0] || decision.split(/[.。]/)[0] || "התזמון הותאם למגבלת ההספק",
      outcomeLabel,
      outcomeTone,
    };
  }
  if (type === "USER_RETURNED" || type === "REPLAN_EXECUTED") {
    return {
      title: entry.node_id ? `שחרור עמדה מקומי · ${entry.node_id}` : "תכנון מחדש אוטונומי",
      detail: decision.split(/[.。]/)[0] || outcome.split(/[.。]/)[0] || "המקטע הוחזר לתור ונמסר לעמדה זמינה",
      outcomeLabel,
      outcomeTone,
    };
  }
  if (type === "NODE_OFFLINE") {
    return {
      title: entry.node_id ? `איבוד קשר · ${entry.node_id}` : "התאוששות מאיבוד קשר",
      detail: decision.split(/[.。]/)[0] || "המקטעים הוקצו מחדש אוטומטית",
      outcomeLabel,
      outcomeTone,
    };
  }

  const fallbackTitle = decision.split(/[.。]/)[0]?.trim() || entry.event_type;
  const fallbackDetail = (outcome || entry.observation_he || "").split(/[.。]/)[0]?.trim() || "";
  return {
    title: fallbackTitle.length > 48 ? `${fallbackTitle.slice(0, 45)}…` : fallbackTitle,
    detail: fallbackDetail.length > 72 ? `${fallbackDetail.slice(0, 69)}…` : fallbackDetail,
    outcomeLabel,
    outcomeTone,
  };
}

export function summarizeAudit(audit: PolicyAuditEntry): {
  title: string;
  outcomeLabel: "אושר" | "נחסם";
  outcomeTone: "ok" | "bad";
} {
  const approved = audit.verdict === "approved";
  const actionMap: Record<string, string> = {
    start_job: approved ? "הפעלת משימה אושרה" : "הפעלת משימה נחסמה",
    dispatch_chunk: approved ? "שיגור מקטע עיבוד אושר" : "שיגור מקטע עיבוד נחסם",
    sleep_node: approved ? "פעולת חיסכון אושרה" : "פעולת חשמל מרחוק נחסמה",
    wake_node: approved ? "הערת עמדה אושרה" : "הערת עמדה נחסמה",
    reallocate_job: approved ? "הקצאה מחדש אושרה" : "הקצאה מחדש נחסמה",
    kill_switch: "עצירת חירום ננעלה",
    deactivate_kill_switch: approved ? "שחרור עצירת חירום אושר" : "שחרור עצירת חירום נחסם",
    update_policy: "עדכון מדיניות אושר",
    auth_login: approved ? "התחברות משתמש" : "ניסיון התחברות נכשל",
    auth_logout: "התנתקות משתמש",
    lab_local_reclaim: "שחרור מקומי ״אני חוזר לעבוד״",
    lab_site_disconnect: "ניתוק שער אתר מבוקר (Partition)",
    lab_site_reconnect: "הסרת ניתוק שער אתר (ממתין ל-Handshake)",
    lab_advance_clock: "קידום שעון ערב (מעבדה)",
    acknowledge_maintenance_incident: "אישור טיפול בתקלת תחזוקה",
    request_health_retest: "בקשת בדיקת תקינות מחודשת",
    lab_fault_inject: "הזרקת תקלת מעבדה לעמדה",
    lab_fault_clear: "ניקוי תקלת מעבדה בעמדה",
    lab_protected_session: "עדכון סשן משתמש מוגן זמני",
  };
  const baseTitle =
    actionMap[audit.action] ||
    (approved ? `בדיקת מדיניות אושרה (${audit.action})` : `בדיקת מדיניות נחסמה (${audit.action})`);
  const targetSuffix = [audit.site_id ? siteLabelHe(audit.site_id) : null, audit.target_node_id]
    .filter(Boolean)
    .join(" · ");
  return {
    title: targetSuffix ? `${baseTitle} · ${targetSuffix}` : baseTitle,
    outcomeLabel: approved ? "אושר" : "נחסם",
    outcomeTone: approved ? "ok" : "bad",
  };
}

export function topologyLabelHe(topology: string): string {
  if (topology === "esxi_two_site") return "אשכול שני אתרים (VMware ESXi)";
  if (topology === "two_site_demo") return "הדגמת שני אתרים מקומית";
  if (topology === "esxi_docker_single_host") return "סביבת Docker מקומית";
  if (topology === "esxi_multi_vm") return "אשכול VM מקומי";
  return "סביבה מקומית";
}

export function formatTypedOutputSummary(
  taskType: string,
  output: Record<string, unknown> | null | undefined
): string {
  const o = output || {};
  if (taskType === "rag_embeddings") {
    const dim = o.embedding_dim ?? 384;
    const norm = typeof o.vector_norm === "number" ? o.vector_norm.toFixed(3) : "—";
    return `dim=${dim}, norm=${norm}`;
  }
  if (taskType === "text_classification") {
    const label = String(o.predicted_label ?? o.label ?? "—");
    const score =
      typeof o.confidence === "number"
        ? o.confidence.toFixed(3)
        : typeof o.score === "number"
          ? o.score.toFixed(3)
          : "";
    return score ? `${label} (${score})` : label;
  }
  if (taskType === "log_analytics") {
    const total = o.total_lines ?? o.lines_parsed ?? o.event_count ?? "—";
    const sevCounts = o.severity_counts as Record<string, number> | undefined;
    const errs = (sevCounts?.ERROR ?? 0) + (sevCounts?.CRITICAL ?? 0);
    return `שורות: ${total} · שגיאות: ${errs}`;
  }
  if (taskType === "media_transcode") {
    const fmt = String(o.format ?? o.output_format ?? "IMG");
    const w = o.width ?? o.output_width ?? "?";
    const h = o.height ?? o.output_height ?? "?";
    const bytes = o.encoded_bytes ?? o.byte_size ?? 0;
    return `${fmt} ${w}×${h} (${bytes} B)`;
  }
  if (taskType === "tabular_analytics") {
    const cnt = o.count ?? o.row_count ?? "—";
    const sum = typeof o.sum === "number" ? o.sum.toFixed(2) : "—";
    return `count=${cnt}, sum=${sum}`;
  }
  if (taskType === "ci_packaged_test") {
    const passed = o.passed ?? o.tests_passed ?? "—";
    const total = o.total ?? o.tests_total ?? "—";
    return `passed ${passed}/${total}`;
  }
  if (taskType === "numerical_simulation") {
    const est =
      typeof o.estimate === "number"
        ? o.estimate.toFixed(5)
        : typeof o.mean === "number"
          ? o.mean.toFixed(5)
          : "—";
    const trials = o.trials ?? o.sample_count ?? "—";
    return `estimate=${est} (n=${trials})`;
  }
  const preview = JSON.stringify(o);
  return preview.length > 72 ? `${preview.slice(0, 69)}…` : preview;
}
