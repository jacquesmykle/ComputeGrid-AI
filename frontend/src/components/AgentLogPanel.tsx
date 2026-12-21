import React, { useMemo, useState } from "react";
import { Info, Search } from "lucide-react";
import type { AgentLogEntry, PolicyAuditEntry, SiteInfo } from "../types";
import { formatTimeLtr } from "../types";
import { renderMixedHebrew, siteLabelHe, summarizeAudit, summarizeDecision } from "../utils/hebrewFormat";
import { Ltr } from "./ui/Ltr";

interface AgentLogPanelProps {
  agentLogs: AgentLogEntry[];
  policyAudits: PolicyAuditEntry[];
  sites: SiteInfo[];
  siteScope: string;
  onChangeSiteScope: (scope: string) => void;
  topologyDisclosureHe?: string;
}

type OutcomeFilter = "" | "אושר" | "תכנון מחדש" | "נחסם";

export const AgentLogPanel: React.FC<AgentLogPanelProps> = ({
  agentLogs,
  policyAudits,
  sites,
  siteScope,
  onChangeSiteScope,
  topologyDisclosureHe,
}) => {
  const [mode, setMode] = useState<"decisions" | "audits">("decisions");
  const [outcomeFilter, setOutcomeFilter] = useState<OutcomeFilter>("");
  const [query, setQuery] = useState("");
  const [selectedId, setSelectedId] = useState<number | null>(null);

  const decisionItems = useMemo(() => {
    const q = query.trim().toLowerCase();
    return [...agentLogs]
      .reverse()
      .map((entry) => ({ entry, summary: summarizeDecision(entry) }))
      .filter(({ entry, summary }) => {
        if (outcomeFilter && summary.outcomeLabel !== outcomeFilter) return false;
        if (!q) return true;
        return [
          summary.title,
          summary.detail,
          entry.event_type,
          entry.observation_he,
          entry.reasoning_he,
          entry.decision_he,
          entry.outcome_he,
          entry.tool_name || "",
          entry.job_id || "",
          entry.site_id || "",
          entry.node_id || "",
          entry.reason_code || "",
          entry.actor || "",
        ]
          .join(" ")
          .toLowerCase()
          .includes(q);
      });
  }, [agentLogs, outcomeFilter, query]);

  const auditItems = useMemo(() => {
    const q = query.trim().toLowerCase();
    return [...policyAudits]
      .map((entry) => ({ entry, summary: summarizeAudit(entry) }))
      .filter(({ entry, summary }) => {
        if (outcomeFilter && summary.outcomeLabel !== outcomeFilter) return false;
        if (!q) return true;
        return [
          summary.title,
          entry.action,
          entry.rule_name,
          entry.reason_he,
          entry.target_node_id || "",
          entry.site_id || "",
          entry.job_id || "",
          entry.actor,
        ]
          .join(" ")
          .toLowerCase()
          .includes(q);
      });
  }, [policyAudits, outcomeFilter, query]);

  const activeList = mode === "decisions" ? decisionItems : auditItems;
  const effectiveSelectedId = activeList.some((item) => item.entry.id === selectedId)
    ? selectedId
    : (activeList[0]?.entry.id ?? null);

  const selectedDecision =
    mode === "decisions"
      ? decisionItems.find((d) => d.entry.id === effectiveSelectedId) ?? decisionItems[0] ?? null
      : null;

  const selectedAudit =
    mode === "audits"
      ? auditItems.find((a) => a.entry.id === effectiveSelectedId) ?? auditItems[0] ?? null
      : null;

  const filterChips: Array<{ value: OutcomeFilter; label: string }> = [
    { value: "", label: "הכול" },
    { value: "אושר", label: "אושר" },
    ...(mode === "decisions"
      ? [{ value: "תכנון מחדש" as OutcomeFilter, label: "תכנון מחדש" }]
      : []),
    { value: "נחסם", label: "נחסם" },
  ];

  const parseJsonSafe = (raw: string | null) => {
    if (!raw) return null;
    try {
      return JSON.parse(raw);
    } catch {
      return raw;
    }
  };

  return (
    <div className="cg-page">
      {/* Main Master-Detail Panel (No Redundant Page Header; Pinned Toolbar; Independent Scrollable Panes) */}
      <div className="cg-page-body cg-wrap">
        <section className="cg-panel flex min-h-0 flex-1 flex-col overflow-hidden">
          <div className="cg-toolbox">
            <div className="flex flex-wrap items-center gap-3">
              {sites.length > 1 && (
                <div className="cg-seg" role="group" aria-label="סינון יומן לפי אתר">
                  <button
                    type="button"
                    onClick={() => onChangeSiteScope("ALL")}
                    className={siteScope === "ALL" ? "on" : ""}
                  >
                    כל האתרים
                  </button>
                  {sites.map((s) => (
                    <button
                      key={s.site_id}
                      type="button"
                      onClick={() => onChangeSiteScope(s.site_id)}
                      className={siteScope === s.site_id ? "on" : ""}
                    >
                      {siteLabelHe(s.site_id)}
                    </button>
                  ))}
                </div>
              )}

              <div className="cg-seg" role="tablist" aria-label="סוג יומן">
                <button
                  type="button"
                  role="tab"
                  aria-selected={mode === "decisions"}
                  className={mode === "decisions" ? "on" : ""}
                  onClick={() => {
                    setMode("decisions");
                    setOutcomeFilter("");
                    setSelectedId(null);
                  }}
                >
                  החלטות הסוכן
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={mode === "audits"}
                  className={mode === "audits" ? "on" : ""}
                  onClick={() => {
                    setMode("audits");
                    setOutcomeFilter("");
                    setSelectedId(null);
                  }}
                >
                  ביקורת מדיניות
                </button>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-[10px]">
              <div className="cg-filters" role="group" aria-label="סינון לפי תוצאה">
                {filterChips.map((chip) => (
                  <button
                    key={chip.label}
                    type="button"
                    className={outcomeFilter === chip.value ? "on" : ""}
                    onClick={() => setOutcomeFilter(chip.value)}
                  >
                    {chip.label}
                  </button>
                ))}
              </div>

              <label className="cg-search">
                <Search className="h-[17px] w-[17px] shrink-0 text-[var(--soft)]" aria-hidden="true" />
                <input
                  type="search"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="חיפוש עמדה, אתר או קוד סיבה"
                  aria-label="חיפוש ביומן"
                />
              </label>
            </div>
          </div>

          {activeList.length === 0 ? (
            <div className="flex flex-1 items-center justify-center border-t border-[var(--rule)] px-4 py-12 text-[15px] text-[var(--muted)]">
              {agentLogs.length === 0 && policyAudits.length === 0
                ? "טרם נרשמו החלטות או בדיקות מדיניות באשכול."
                : "לא נמצאו אירועים שתואמים לחיפוש או לסינון."}
            </div>
          ) : (
            <div className="cg-logframe">
              {/* Master List */}
              <div className="cg-loglist" role="listbox" aria-label="רשימת אירועים">
                {mode === "decisions"
                  ? decisionItems.map(({ entry, summary }) => {
                      const isSel = selectedDecision?.entry.id === entry.id;
                      return (
                        <button
                          key={entry.id}
                          type="button"
                          role="option"
                          aria-selected={isSel}
                          onClick={() => setSelectedId(entry.id)}
                          className={`cg-logitem ${isSel ? "selected" : ""}`}
                        >
                          <strong className="block text-[15px] font-semibold text-[var(--ink)]">
                            {renderMixedHebrew(summary.title)}
                          </strong>
                          <span className="mt-[6px] flex items-center justify-between gap-2 text-[13px] text-[var(--muted)]">
                            <span className="cg-status text-[13px]">
                              <i className={`cg-dot ${summary.outcomeTone}`} aria-hidden="true" />
                              {summary.outcomeLabel}
                              {entry.site_id && ` · ${siteLabelHe(entry.site_id)}`}
                            </span>
                            <Ltr>{formatTimeLtr(entry.timestamp)}</Ltr>
                          </span>
                        </button>
                      );
                    })
                  : auditItems.map(({ entry, summary }) => {
                      const isSel = selectedAudit?.entry.id === entry.id;
                      return (
                        <button
                          key={entry.id}
                          type="button"
                          role="option"
                          aria-selected={isSel}
                          onClick={() => setSelectedId(entry.id)}
                          className={`cg-logitem ${isSel ? "selected" : ""}`}
                        >
                          <strong className="block text-[15px] font-semibold text-[var(--ink)]">
                            {renderMixedHebrew(summary.title)}
                          </strong>
                          <span className="mt-[6px] flex items-center justify-between gap-2 text-[13px] text-[var(--muted)]">
                            <span className="cg-status text-[13px]">
                              <i className={`cg-dot ${summary.outcomeTone}`} aria-hidden="true" />
                              {summary.outcomeLabel}
                              {entry.site_id && ` · ${siteLabelHe(entry.site_id)}`}
                            </span>
                            <Ltr>{formatTimeLtr(entry.timestamp)}</Ltr>
                          </span>
                        </button>
                      );
                    })}
              </div>

              {/* Detail Reading Pane */}
              <article className="cg-logdetail">
                {mode === "decisions" && selectedDecision && (
                  <>
                    <h2>{renderMixedHebrew(selectedDecision.summary.title)}</h2>
                    <div className="flex flex-wrap items-center gap-[9px] text-[14px] text-[var(--muted)]">
                      <Ltr>{formatTimeLtr(selectedDecision.entry.timestamp)}</Ltr>
                      <i className="cg-divdot" aria-hidden="true" />
                      <span
                        className={
                          selectedDecision.summary.outcomeTone === "bad"
                            ? "font-medium text-[var(--bad)]"
                            : selectedDecision.summary.outcomeTone === "blue"
                              ? "font-medium text-[var(--accent)]"
                              : "font-medium text-[var(--good)]"
                        }
                      >
                        {selectedDecision.summary.outcomeLabel === "נחסם"
                          ? "הפעולה נחסמה על ידי המדיניות"
                          : selectedDecision.summary.outcomeLabel === "תכנון מחדש"
                            ? "תכנון מחדש אוטונומי"
                            : "הפעולה אושרה"}
                      </span>
                      {selectedDecision.entry.site_id && (
                        <>
                          <i className="cg-divdot" aria-hidden="true" />
                          <span>{siteLabelHe(selectedDecision.entry.site_id)}</span>
                        </>
                      )}
                      {selectedDecision.entry.node_id && (
                        <>
                          <i className="cg-divdot" aria-hidden="true" />
                          <Ltr>{selectedDecision.entry.node_id}</Ltr>
                        </>
                      )}
                      {selectedDecision.entry.job_id && (
                        <>
                          <i className="cg-divdot" aria-hidden="true" />
                          <Ltr>{selectedDecision.entry.job_id}</Ltr>
                        </>
                      )}
                      {selectedDecision.entry.reason_code && (
                        <>
                          <i className="cg-divdot" aria-hidden="true" />
                          <Ltr>{selectedDecision.entry.reason_code}</Ltr>
                        </>
                      )}
                    </div>

                    <h3>מה קרה</h3>
                    <p>{renderMixedHebrew(selectedDecision.entry.observation_he || "—")}</p>

                    <h3>שיקולים</h3>
                    <p>{renderMixedHebrew(selectedDecision.entry.reasoning_he || "—")}</p>

                    <h3>החלטה ותוצאה</h3>
                    <p>{renderMixedHebrew(selectedDecision.entry.decision_he || "—")}</p>
                    {selectedDecision.entry.outcome_he &&
                      selectedDecision.entry.outcome_he !== selectedDecision.entry.decision_he && (
                        <p className="mt-2">{renderMixedHebrew(selectedDecision.entry.outcome_he)}</p>
                      )}

                    <details className="cg-details">
                      <summary>פרטים טכניים מובנים</summary>
                      <pre className="cg-pre">
                        {JSON.stringify(
                          {
                            id: selectedDecision.entry.id,
                            event: selectedDecision.entry.event_type,
                            site_id: selectedDecision.entry.site_id,
                            node_id: selectedDecision.entry.node_id,
                            job_id: selectedDecision.entry.job_id,
                            actor: selectedDecision.entry.actor,
                            actor_role: selectedDecision.entry.actor_role,
                            reason_code: selectedDecision.entry.reason_code,
                            tool: selectedDecision.entry.tool_name,
                            policy_verdict: selectedDecision.entry.policy_verdict,
                            plan_changed: selectedDecision.entry.plan_changed,
                            planner_mode: selectedDecision.entry.planner_mode,
                            timestamp: selectedDecision.entry.timestamp,
                            tool_args: parseJsonSafe(selectedDecision.entry.tool_args_json),
                          },
                          null,
                          2
                        )}
                      </pre>
                    </details>
                  </>
                )}

                {mode === "audits" && selectedAudit && (
                  <>
                    <h2>{renderMixedHebrew(selectedAudit.summary.title)}</h2>
                    <div className="flex flex-wrap items-center gap-[9px] text-[14px] text-[var(--muted)]">
                      <Ltr>{formatTimeLtr(selectedAudit.entry.timestamp)}</Ltr>
                      <i className="cg-divdot" aria-hidden="true" />
                      <span
                        className={
                          selectedAudit.entry.verdict === "approved"
                            ? "font-medium text-[var(--good)]"
                            : "font-medium text-[var(--bad)]"
                        }
                      >
                        {selectedAudit.entry.verdict === "approved"
                          ? "הבקשה אושרה במנוע המדיניות"
                          : "הבקשה נחסמה במנוע המדיניות"}
                      </span>
                      {selectedAudit.entry.site_id && (
                        <>
                          <i className="cg-divdot" aria-hidden="true" />
                          <span>{siteLabelHe(selectedAudit.entry.site_id)}</span>
                        </>
                      )}
                    </div>

                    <h3>כלל מדיניות</h3>
                    <p>
                      <Ltr className="font-medium text-[var(--ink)]">{selectedAudit.entry.rule_name}</Ltr>
                    </p>

                    <h3>נימוק ופירוט</h3>
                    <p>{renderMixedHebrew(selectedAudit.entry.reason_he)}</p>

                    <h3>גורם מפעיל ויעד</h3>
                    <p>
                      גורם: <Ltr>{selectedAudit.entry.actor}</Ltr> (<Ltr>{selectedAudit.entry.actor_role}</Ltr>) · פעולה:{" "}
                      <Ltr>{selectedAudit.entry.action}</Ltr>
                      {selectedAudit.entry.target_node_id && (
                        <>
                          {" "}
                          · עמדת יעד: <Ltr>{selectedAudit.entry.target_node_id}</Ltr>
                        </>
                      )}
                      {selectedAudit.entry.job_id && (
                        <>
                          {" "}
                          · משימה: <Ltr>{selectedAudit.entry.job_id}</Ltr>
                        </>
                      )}
                    </p>

                    <details className="cg-details">
                      <summary>פרטים טכניים מובנים</summary>
                      <pre className="cg-pre">
                        {JSON.stringify(
                          {
                            id: selectedAudit.entry.id,
                            actor: selectedAudit.entry.actor,
                            actor_role: selectedAudit.entry.actor_role,
                            site_id: selectedAudit.entry.site_id,
                            job_id: selectedAudit.entry.job_id,
                            action: selectedAudit.entry.action,
                            target_node_id: selectedAudit.entry.target_node_id,
                            verdict: selectedAudit.entry.verdict,
                            rule_name: selectedAudit.entry.rule_name,
                            timestamp: selectedAudit.entry.timestamp,
                            context: parseJsonSafe(selectedAudit.entry.context_json),
                          },
                          null,
                          2
                        )}
                      </pre>
                    </details>
                  </>
                )}
              </article>
            </div>
          )}
        </section>

        <footer className="cg-source">
          <Info className="h-[15px] w-[15px] shrink-0" aria-hidden="true" />
          <span>
            {topologyDisclosureHe ||
              "סביבת הדגמה מקומית. כל פעולות המדיניות, אישורי התחזוקה והעצירות נרשמות ביומן הביקורת."}
          </span>
        </footer>
      </div>
    </div>
  );
};
