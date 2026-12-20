import React, { useMemo, useState } from "react";
import {
  Brain,
  CheckCircle2,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Wrench,
} from "lucide-react";
import { formatTimeLtr, type AgentLogEntry, type PolicyAuditEntry } from "../types";
import { Badge } from "./ui/Badge";
import { Button } from "./ui/Button";
import { EmptyState } from "./ui/EmptyState";
import { Ltr } from "./ui/Ltr";

interface AgentLogPanelProps {
  agentLogs: AgentLogEntry[];
  policyAudits: PolicyAuditEntry[];
  onNavigateToOverview: () => void;
}

type LogFilter = "all" | "replan" | "approved" | "blocked";

export const AgentLogPanel: React.FC<AgentLogPanelProps> = ({
  agentLogs,
  policyAudits,
  onNavigateToOverview,
}) => {
  const [view, setView] = useState<"decisions" | "audits">("decisions");
  const [filter, setFilter] = useState<LogFilter>("all");
  const [search, setSearch] = useState("");

  const filteredDecisions = useMemo(() => {
    const q = search.trim().toLowerCase();
    return [...agentLogs].reverse().filter((log) => {
      if (filter === "replan" && !log.plan_changed) return false;
      if (filter === "approved" && log.policy_verdict !== "approved") return false;
      if (filter === "blocked" && log.policy_verdict !== "blocked") return false;
      if (!q) return true;
      return (
        log.decision_he.toLowerCase().includes(q) ||
        log.observation_he.toLowerCase().includes(q) ||
        log.reasoning_he.toLowerCase().includes(q) ||
        log.event_type.toLowerCase().includes(q) ||
        (log.tool_name || "").toLowerCase().includes(q)
      );
    });
  }, [agentLogs, filter, search]);

  const filteredAudits = useMemo(() => {
    const q = search.trim().toLowerCase();
    return policyAudits.filter((a) => {
      if (filter === "approved" && a.verdict !== "approved") return false;
      if (filter === "blocked" && a.verdict !== "blocked") return false;
      if (!q) return true;
      return (
        a.reason_he.toLowerCase().includes(q) ||
        a.action.toLowerCase().includes(q) ||
        a.rule_name.toLowerCase().includes(q) ||
        (a.target_node_id || "").toLowerCase().includes(q)
      );
    });
  }, [policyAudits, filter, search]);

  return (
    <div className="space-y-4">
      {/* Unified Datadog-Style Controls Bar */}
      <div className="panel flex flex-wrap items-center justify-between gap-3 px-4 py-3">
        <div className="flex flex-wrap items-center gap-2">
          <div
            className="inline-flex rounded-[7px] border border-[var(--border-default)] bg-canvas p-0.5 text-xs"
            role="tablist"
            aria-label="תצוגת יומן"
          >
            <button
              type="button"
              role="tab"
              aria-selected={view === "decisions"}
              onClick={() => setView("decisions")}
              className={`cursor-pointer rounded-[5px] px-3 py-1.5 font-medium transition-colors ${
                view === "decisions"
                  ? "bg-elevated text-ink-primary"
                  : "text-ink-muted hover:text-ink-primary"
              }`}
            >
              יומן החלטות הסוכן (<Ltr mono>{agentLogs.length}</Ltr>)
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={view === "audits"}
              onClick={() => setView("audits")}
              className={`cursor-pointer rounded-[5px] px-3 py-1.5 font-medium transition-colors ${
                view === "audits"
                  ? "bg-elevated text-ink-primary"
                  : "text-ink-muted hover:text-ink-primary"
              }`}
            >
              ביקורת מדיניות (<Ltr mono>{policyAudits.length}</Ltr>)
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-1">
            {(
              [
                { id: "all", label: "הכל" },
                ...(view === "decisions" ? [{ id: "replan", label: "תכנון מחדש" }] : []),
                { id: "approved", label: "אושר" },
                { id: "blocked", label: "נחסם" },
              ] as Array<{ id: LogFilter; label: string }>
            ).map((opt) => (
              <button
                key={opt.id}
                type="button"
                onClick={() => setFilter(opt.id)}
                className={`cursor-pointer rounded-[6px] border px-2.5 py-1 text-xs font-medium transition-colors ${
                  filter === opt.id
                    ? "border-[var(--border-strong)] bg-elevated text-ink-primary"
                    : "border-transparent text-ink-secondary hover:bg-canvas hover:text-ink-primary"
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>

        <div className="relative">
          <Search
            className="pointer-events-none absolute top-1/2 start-2.5 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted"
            aria-hidden="true"
          />
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="חיפוש ביומן (WS-07, תכנון...)"
            aria-label="חיפוש ביומן החלטות וביקורת מדיניות"
            className="h-8 w-56 rounded-[7px] border border-[var(--border-default)] bg-canvas pe-3 ps-8 text-xs text-ink-primary placeholder-ink-faint focus:border-[#3B82F6] focus:outline-none"
          />
        </div>
      </div>

      {/* Streamlined Decision Stream (Zero nested sub-cards) */}
      {view === "decisions" ? (
        agentLogs.length === 0 ? (
          <EmptyState
            icon={<Brain className="h-4 w-4" />}
            title="טרם התקבלו החלטות סוכן"
            description="שגר מטרה בעברית מלוח הסקירה המרכזית כדי לעקוב אחרי תצפיות הסוכן, אישורי מנוע המדיניות ותכנון מחדש בזמן אמת."
            action={
              <Button variant="primary" size="xs" onClick={onNavigateToOverview}>
                עבור לסקירה המרכזית
              </Button>
            }
          />
        ) : filteredDecisions.length === 0 ? (
          <EmptyState
            icon={<Search className="h-4 w-4" />}
            title="אין החלטות תואמות לסינון"
            description="נסה להרחיב את הסינון או לנקות את שדה החיפוש."
            action={
              <Button
                variant="secondary"
                size="xs"
                onClick={() => {
                  setFilter("all");
                  setSearch("");
                }}
              >
                איפוס סינון
              </Button>
            }
          />
        ) : (
          <div className="panel divide-y divide-[var(--border-subtle)] overflow-hidden">
            {filteredDecisions.map((log) => {
              const isBlocked = log.policy_verdict === "blocked";
              const isApproved = log.policy_verdict === "approved";
              return (
                <article
                  key={log.id}
                  className={`p-4 transition-colors hover:bg-elevated/60 ${
                    log.plan_changed ? "bg-[rgba(245,158,11,0.03)]" : ""
                  }`}
                >
                  {/* Row 1: Compact Metadata Strip */}
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Ltr
                        mono
                        className="rounded bg-subtle px-2 py-0.5 text-[11px] font-medium text-ink-secondary"
                      >
                        {log.event_type}
                      </Ltr>

                      {log.plan_changed && (
                        <Badge tone="warning">
                          <RefreshCw className="me-1 inline h-3 w-3" aria-hidden="true" />
                          תכנון מחדש
                        </Badge>
                      )}

                      {isApproved && (
                        <Badge tone="success">
                          <ShieldCheck className="me-1 inline h-3 w-3" aria-hidden="true" />
                          מדיניות: אושר
                        </Badge>
                      )}

                      {isBlocked && (
                        <Badge tone="danger">
                          <ShieldAlert className="me-1 inline h-3 w-3" aria-hidden="true" />
                          מדיניות: נחסם
                        </Badge>
                      )}

                      {log.tool_name && (
                        <Badge tone="info">
                          <Wrench className="me-1 inline h-3 w-3" aria-hidden="true" />
                          <Ltr mono>{log.tool_name}</Ltr>
                        </Badge>
                      )}

                      <span className="text-[11px] text-ink-muted">
                        · {log.planner_mode === "ollama" ? "Ollama מקומי" : "מצב תכנון מקומי גיבוי"}
                      </span>
                    </div>

                    <Ltr mono className="text-[11px] text-ink-faint">
                      {formatTimeLtr(log.timestamp)}
                    </Ltr>
                  </div>

                  {/* Row 2: Primary Decision Headline */}
                  <p className="mt-2.5 text-[13px] font-semibold leading-snug text-ink-primary">
                    {log.decision_he}
                  </p>

                  {/* Row 3: Clean Inline Key-Value Detail (No nested boxes) */}
                  <dl className="mt-2.5 grid grid-cols-1 gap-x-6 gap-y-2 border-t border-[var(--border-subtle)] pt-2.5 text-xs md:grid-cols-3">
                    <div>
                      <dt className="text-[11px] font-medium text-ink-muted">תצפית</dt>
                      <dd className="mt-0.5 leading-relaxed text-ink-secondary">
                        {log.observation_he}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[11px] font-medium text-ink-muted">שיקול דעת</dt>
                      <dd className="mt-0.5 leading-relaxed text-ink-secondary">
                        {log.reasoning_he}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[11px] font-medium text-[#34D399]">תוצאה</dt>
                      <dd className="mt-0.5 leading-relaxed text-ink-primary">
                        {log.outcome_he || "—"}
                      </dd>
                    </div>
                  </dl>
                </article>
              );
            })}
          </div>
        )
      ) : (
        /* Immutable Policy Audit Trail Table */
        <div className="panel overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-start text-xs">
              <thead className="border-b border-[var(--border-subtle)] bg-canvas/80 text-[11px] font-medium text-ink-muted">
                <tr>
                  <th className="px-4 py-2.5 text-start">שעה</th>
                  <th className="px-4 py-2.5 text-start">פסיקה</th>
                  <th className="px-4 py-2.5 text-start">פעולה</th>
                  <th className="px-4 py-2.5 text-start">עמדה</th>
                  <th className="px-4 py-2.5 text-start">כלל מדיניות</th>
                  <th className="px-4 py-2.5 text-start">נימוק בעברית</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {filteredAudits.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="p-8 text-center text-ink-muted">
                      אין רשומות ביקורת מדיניות תואמות.
                    </td>
                  </tr>
                ) : (
                  filteredAudits.map((a) => (
                    <tr key={a.id} className="transition-colors hover:bg-elevated">
                      <td className="px-4 py-2.5">
                        <Ltr mono className="text-ink-muted">
                          {formatTimeLtr(a.timestamp)}
                        </Ltr>
                      </td>
                      <td className="px-4 py-2.5">
                        {a.verdict === "approved" ? (
                          <Badge tone="success">
                            <CheckCircle2 className="me-1 inline h-3 w-3" />
                            אושר
                          </Badge>
                        ) : (
                          <Badge tone="danger">
                            <ShieldAlert className="me-1 inline h-3 w-3" />
                            נחסם
                          </Badge>
                        )}
                      </td>
                      <td className="px-4 py-2.5">
                        <Ltr mono className="text-ink-primary">
                          {a.action}
                        </Ltr>
                      </td>
                      <td className="px-4 py-2.5">
                        <Ltr mono className="text-[#93C5FD]">
                          {a.target_node_id || "כללי"}
                        </Ltr>
                      </td>
                      <td className="px-4 py-2.5">
                        <Ltr mono className="text-[11px] text-ink-muted">
                          {a.rule_name}
                        </Ltr>
                      </td>
                      <td className="px-4 py-2.5 leading-relaxed text-ink-secondary">
                        {a.reason_he}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
};
