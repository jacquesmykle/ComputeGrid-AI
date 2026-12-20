import React from "react";
import type { AgentLogEntry, NodeStatus, PolicyAuditEntry } from "../types";
import { Ltr } from "../components/ui/Ltr";

/**
 * Isolate contiguous Latin technical phrases (e.g. "RAG Embeddings", "WS-06", "402 W", "JOB-891EC594")
 * inside a single <bdi dir="ltr"> so multi-word English sequences and hyphenated IDs never flip or break across RTL lines.
 */
export function renderMixedHebrew(text: string): React.ReactNode {
  if (!text) return text;
  // Replace ASCII hyphen after 1- or 2-letter Hebrew prefixes (ו-, ב-, ל-, מ-, כ-, לכ-, מכ-)
  // before numbers/Latin/shekel with a Hebrew maqaf (־) so RTL bidi never flips prefixes across hyphens.
  const normalized = text.replace(/(^|[\s(])([ובלמכשה]{1,2})-(\d|[A-Za-z₪])/g, "$1$2־$3");

  // Strictly linear O(n) single-token scanner (zero nested/backtracking quantifiers for safe-regex compliance).
  // Adjacent number+unit tokens (with or without space) and Latin phrases merge into one <bdi dir="ltr">
  // while leaving trailing sentence punctuation outside <bdi>.
  const tokenPattern = /(?:₪\d[\d.,]*|[A-Za-z][A-Za-z0-9._:/-]*|\d[\d.,]*%?)/g;
  const unitSet = new Set([
    "W",
    "Wh",
    "kWh",
    "docs/s",
    "docs/Wh",
    "ms",
    "s",
    "GB",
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
    const isNum = /^\d/.test(tok) && !tok.endsWith("%");
    const prev = ranges[ranges.length - 1];
    const gap = prev ? normalized.slice(prev.end, start) : null;

    // Keep pure Hebrew-embedded standalone integers (like "4 עמדות") as plain RTL unless paired with a Latin unit or "%"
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

export function nodeStatusMeta(status: NodeStatus): {
  dotClass: string;
  labelShort: string;
  labelFull: string;
  filterKey: "available" | "user_active" | "sleep" | "processing" | "offline";
} {
  switch (status) {
    case "processing":
      return {
        dotClass: "blue",
        labelShort: "בעיבוד",
        labelFull: "מבצעת עיבוד",
        filterKey: "processing",
      };
    case "available":
      return {
        dotClass: "ok",
        labelShort: "זמינה",
        labelFull: "זמינה לעיבוד",
        filterKey: "available",
      };
    case "user_active":
      return {
        dotClass: "busy",
        labelShort: "בשימוש",
        labelFull: "בשימוש משתמש",
        filterKey: "user_active",
      };
    case "sleep":
      return {
        dotClass: "idle",
        labelShort: "בשינה [סימולציה]",
        labelFull: "מצב שינה [סימולציה]",
        filterKey: "sleep",
      };
    default:
      return {
        dotClass: "bad",
        labelShort: "תקלה",
        labelFull: "תקלה / ניתוק",
        filterKey: "offline",
      };
  }
}

export function shortStationDisplayName(displayNameHe: string): string {
  // Cleanly strip redundant prefix/number suffix when shown next to WS-XX, keeping natural Hebrew department label
  return (
    displayNameHe
      .replace(/^עמדת\s+/, "")
      .replace(/\(קריטית\)$/, "")
      .trim()
      .replace(/\s+\d{2}$/, "")
      .trim() || displayNameHe
  );
}

export function summarizeDecision(entry: AgentLogEntry): {
  title: string;
  detail: string;
  outcomeLabel: "אושר" | "תכנון מחדש" | "נחסם";
  outcomeTone: "ok" | "blue" | "bad";
} {
  const type = entry.event_type.toUpperCase();
  const decision = (entry.decision_he || "").trim();
  const outcome = (entry.outcome_he || "").trim();
  const nodeMatches = Array.from(new Set((decision + " " + outcome).match(/WS-\d+/g) || []));

  const outcomeLabel: "אושר" | "תכנון מחדש" | "נחסם" =
    entry.policy_verdict === "blocked"
      ? "נחסם"
      : entry.plan_changed || type === "POWER_CAP_CHANGED" || type === "REPLAN_EXECUTED"
        ? "תכנון מחדש"
        : "אושר";

  const outcomeTone: "ok" | "blue" | "bad" =
    outcomeLabel === "נחסם" ? "bad" : outcomeLabel === "תכנון מחדש" ? "blue" : "ok";

  if (type === "KILL_SWITCH") {
    return {
      title: "עצירת חירום הופעלה",
      detail: decision || outcome || "כל העמדות שוחררו למצב בטוח ופעולות הסוכן נחסמו",
      outcomeLabel,
      outcomeTone,
    };
  }
  if (entry.policy_verdict === "blocked") {
    return {
      title: "פעולה נחסמה על ידי המדיניות",
      detail:
        nodeMatches.length > 0
          ? `הגנת מדיניות הופעלה עבור ${nodeMatches.join(", ")}`
          : outcome || decision,
      outcomeLabel,
      outcomeTone,
    };
  }
  if (type === "JOB_COMPLETED") {
    return {
      title: "עיבוד המסמכים הושלם",
      detail:
        nodeMatches.length > 0
          ? `${nodeMatches.length} עמדות עברו למצב שינה [סימולציה] והופק דוח מסכם`
          : "המשימה הסתיימה והופק דוח יעילות מסכם",
      outcomeLabel,
      outcomeTone,
    };
  }
  if (type === "PLAN_CREATED" || type === "PLAN_SUMMARY") {
    return {
      title: "המשימה יצאה לדרך",
      detail:
        nodeMatches.length > 0
          ? `העבודה חולקה בין ${nodeMatches.length} עמדות זמינות`
          : decision.split(/[.。]/)[0] || outcome,
      outcomeLabel,
      outcomeTone,
    };
  }
  if (type === "ENERGY_OPTIMIZATION") {
    return {
      title: nodeMatches.length === 1 ? `העברת ${nodeMatches[0]} למצב שינה` : "ייעול צריכת חשמל",
      detail:
        nodeMatches.length === 1
          ? `העמדה ${nodeMatches[0]} הועברה למצב שינה [סימולציה] לחיסכון בחשמל`
          : decision.split(/[.。]/)[0] || "עמדות פנויות הועברו למצב שינה [סימולציה]",
      outcomeLabel,
      outcomeTone,
    };
  }
  if (type === "POWER_CAP_CHANGED") {
    return {
      title: "מגבלת ההספק עודכנה",
      detail: outcome.split(/[.。]/)[0] || decision.split(/[.。]/)[0] || "האשכול הותאם למגבלת ההספק",
      outcomeLabel,
      outcomeTone,
    };
  }
  if (type === "USER_RETURNED" || type === "REPLAN_EXECUTED") {
    return {
      title: "תכנון מחדש אוטונומי",
      detail: decision.split(/[.。]/)[0] || outcome.split(/[.。]/)[0] || "העומס הועבר לעמדות זמינות",
      outcomeLabel,
      outcomeTone,
    };
  }
  if (type === "NODE_OFFLINE") {
    return {
      title: "התאוששות מתקלת עמדה",
      detail:
        nodeMatches.length > 0
          ? `זוהה ניתוק ב־${nodeMatches[0]} והמקטעים הוקצו מחדש`
          : decision.split(/[.。]/)[0] || "המקטעים הוקצו מחדש אוטומטית",
      outcomeLabel,
      outcomeTone,
    };
  }

  const fallbackTitle = decision.split(/[.。]/)[0]?.trim() || entry.event_type;
  const fallbackDetail = (outcome || entry.observation_he || "").split(/[.。]/)[0]?.trim() || "";
  return {
    title: fallbackTitle.length > 46 ? `${fallbackTitle.slice(0, 43)}…` : fallbackTitle,
    detail: fallbackDetail.length > 68 ? `${fallbackDetail.slice(0, 65)}…` : fallbackDetail,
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
    sleep_node: approved ? "מעבר למצב שינה אושר" : "מעבר למצב שינה נחסם",
    wake_node: approved ? "הערת עמדה אושרה" : "הערת עמדה נחסמה",
    reallocate_job: approved ? "הקצאה מחדש אושרה" : "הקצאה מחדש נחסמה",
    kill_switch: "מתג עצירת חירום הופעל",
    update_policy: "עדכון מדיניות אושר",
  };
  const baseTitle =
    actionMap[audit.action] || (approved ? `בדיקת מדיניות אושרה (${audit.action})` : `בדיקת מדיניות נחסמה (${audit.action})`);
  return {
    title: audit.target_node_id ? `${baseTitle} · ${audit.target_node_id}` : baseTitle,
    outcomeLabel: approved ? "אושר" : "נחסם",
    outcomeTone: approved ? "ok" : "bad",
  };
}

export function topologyLabelHe(topology: string): string {
  if (topology === "esxi_docker_single_host") return "סביבת Docker מקומית";
  if (topology === "esxi_multi_vm") return "אשכול VM מקומי";
  return "סביבה מקומית";
}
