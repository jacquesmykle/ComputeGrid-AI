import React from "react";
import type { AgentLogEntry, NodeInfo, NodeStatus, PolicyAuditEntry, UserRole } from "../types";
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
    "GPU",
    "CPU",
    "M",
    "h",
    "d",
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

export type DisplayStateKey =
  | "protected"
  | "shutdown_pending"
  | "simulated_off"
  | "processing"
  | "available"
  | "user_active"
  | "offline";

export interface DisplayStateMeta {
  key: DisplayStateKey;
  dotClass: "ok" | "blue" | "busy" | "idle" | "bad";
  labelShort: string;
  labelFull: string;
  rank: number;
}

/**
 * Derive non-overlapping Hebrew operational state from the separated endpoint state axes:
 * distinguishes planned simulated shutdown from unplanned outage, and clearly highlights protected stations.
 */
export function nodeDisplayState(node: NodeInfo): DisplayStateMeta {
  if (node.connection_state === "disconnected" || node.status === "offline" || node.status === "error") {
    return {
      key: "offline",
      dotClass: "bad",
      labelShort: "הקשר נותק",
      labelFull: "הקשר נותק (תקלה / איבוד תקשורת)",
      rank: 6,
    };
  }
  if (node.policy_group === "protected" || node.is_critical) {
    return {
      key: "protected",
      dotClass: "busy",
      labelShort: "מוגנת",
      labelFull: node.is_critical ? "מוגנת · עמדה קריטית" : "מוגנת · החרגת תפקיד/מדיניות",
      rank: 4,
    };
  }
  if (node.power_state === "shutdown_pending") {
    return {
      key: "shutdown_pending",
      dotClass: "busy",
      labelShort: "ממתינה לכיבוי",
      labelFull: "ממתינה לכיבוי מקומי (ספירה לאחור)",
      rank: 2,
    };
  }
  if (node.power_state === "simulated_off" || node.power_state === "off" || node.status === "sleep") {
    return {
      key: "simulated_off",
      dotClass: "idle",
      labelShort: "כבויה בהדמיה",
      labelFull: "כבויה בהדמיה [סימולציה] — חיסכון חשמל",
      rank: 5,
    };
  }
  if (node.execution_state === "executing" || node.status === "processing") {
    return {
      key: "processing",
      dotClass: "blue",
      labelShort: "מבצעת עיבוד",
      labelFull: "מבצעת עיבוד ONNX מבוזר",
      rank: 0,
    };
  }
  if (node.presence_state === "active" || node.presence_state === "remote_active" || node.status === "user_active") {
    return {
      key: "user_active",
      dotClass: "busy",
      labelShort: "בשימוש",
      labelFull: "בשימוש משתמש — מוגנת מעיבוד וכיבוי",
      rank: 3,
    };
  }
  return {
    key: "available",
    dotClass: "ok",
    labelShort: node.offer_active ? "זמינה לעיבוד" : "פנויה",
    labelFull: node.offer_active ? "זמינה לעיבוד (הצעה מקומית פעילה)" : "פנויה מקומית",
    rank: 1,
  };
}

export function nodeStatusMeta(status: NodeStatus): {
  dotClass: string;
  labelShort: string;
  labelFull: string;
  filterKey: "available" | "user_active" | "sleep" | "processing" | "offline";
} {
  switch (status) {
    case "processing":
      return { dotClass: "blue", labelShort: "מבצעת עיבוד", labelFull: "מבצעת עיבוד", filterKey: "processing" };
    case "available":
      return { dotClass: "ok", labelShort: "זמינה לעיבוד", labelFull: "זמינה לעיבוד", filterKey: "available" };
    case "user_active":
      return { dotClass: "busy", labelShort: "בשימוש", labelFull: "בשימוש משתמש", filterKey: "user_active" };
    case "sleep":
      return { dotClass: "idle", labelShort: "כבויה בהדמיה", labelFull: "כבויה בהדמיה [סימולציה]", filterKey: "sleep" };
    default:
      return { dotClass: "bad", labelShort: "הקשר נותק", labelFull: "הקשר נותק / תקלה", filterKey: "offline" };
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
      return "חזקה (מתאימה לעיבוד)";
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
 * Structured event summarizer: uses structured `node_id`, `site_id`, `reason_code`, `actor`
 * instead of regex-scraping workstation IDs out of free text.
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
      title: "עיבוד המסמכים הושלם",
      detail: decision.split(/[.。]/)[0] || "המשימה הסתיימה והתוצאות נשמרו",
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
    lab_site_disconnect: "ניתוק שער אתר (מעבדה)",
    lab_site_reconnect: "חיבור מחדש של שער אתר (מעבדה)",
    lab_advance_clock: "קידום שעון ערב (מעבדה)",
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
