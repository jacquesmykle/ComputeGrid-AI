import React, { useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Info,
  RefreshCw,
  Search,
  ShieldAlert,
  Wrench,
} from "lucide-react";
import type { IncidentStatus, MaintenanceIncident, PotentialSummary, SiteInfo } from "../types";
import { formatTimeLtr } from "../types";
import {
  healthCheckNameLabelHe,
  incidentStatusLabelHe,
  renderMixedHebrew,
  severityLabelHe,
  siteLabelHe,
} from "../utils/hebrewFormat";
import { Button } from "./ui/Button";
import { Ltr } from "./ui/Ltr";

interface MaintenanceBacklogPanelProps {
  incidents: MaintenanceIncident[];
  potential: PotentialSummary | null;
  sites: SiteInfo[];
  siteScope: string;
  onChangeSiteScope: (scope: string) => void;
  canOperate: boolean;
  onSelectNode: (nodeId: string) => void;
  onAcknowledgeIncident: (incidentId: string, noteHe?: string) => Promise<any>;
  onRetestNode: (nodeId: string) => Promise<any>;
  onRefresh: () => Promise<any>;
  topologyDisclosureHe?: string;
}

type StatusFilter = "all" | "active" | "open" | "acknowledged" | "retesting" | "resolved";

function severityPillClass(sev: string): string {
  if (sev === "critical" || sev === "high") return "bad";
  if (sev === "medium") return "warn";
  return "";
}

function statusPillClass(st: IncidentStatus | string): string {
  if (st === "resolved") return "ok";
  if (st === "retesting" || st === "retest_pending") return "blue";
  if (st === "acknowledged") return "warn";
  return "bad";
}

export const MaintenanceBacklogPanel: React.FC<MaintenanceBacklogPanelProps> = ({
  incidents,
  potential,
  sites,
  siteScope,
  onChangeSiteScope,
  canOperate,
  onSelectNode,
  onAcknowledgeIncident,
  onRetestNode,
  onRefresh,
  topologyDisclosureHe,
}) => {
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("active");
  const [query, setQuery] = useState("");
  const [busyKey, setBusyKey] = useState<string | null>(null);

  const counts = useMemo(() => {
    const c = { all: incidents.length, active: 0, open: 0, acknowledged: 0, retesting: 0, resolved: 0 };
    for (const i of incidents) {
      if (i.status === "open") {
        c.open += 1;
        c.active += 1;
      } else if (i.status === "acknowledged") {
        c.acknowledged += 1;
        c.active += 1;
      } else if (i.status === "retesting" || i.status === "retest_pending") {
        c.retesting += 1;
        c.active += 1;
      } else if (i.status === "resolved") {
        c.resolved += 1;
      }
    }
    return c;
  }, [incidents]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return incidents.filter((inc) => {
      if (statusFilter === "active" && inc.status === "resolved") return false;
      if (statusFilter === "open" && inc.status !== "open") return false;
      if (statusFilter === "acknowledged" && inc.status !== "acknowledged") return false;
      if (statusFilter === "retesting" && inc.status !== "retesting" && inc.status !== "retest_pending") return false;
      if (statusFilter === "resolved" && inc.status !== "resolved") return false;
      if (!q) return true;
      return [
        inc.incident_id,
        inc.node_id,
        inc.site_id,
        siteLabelHe(inc.site_id),
        inc.check_name,
        healthCheckNameLabelHe(inc.check_name),
        inc.reason_code,
        inc.reason_he,
        inc.recommended_action_he,
      ]
        .join(" ")
        .toLowerCase()
        .includes(q);
    });
  }, [incidents, statusFilter, query]);

  const runAction = async (key: string, fn: () => Promise<any>) => {
    setBusyKey(key);
    try {
      await fn();
    } finally {
      setBusyKey(null);
    }
  };

  return (
    <div className="cg-page">
      <div className="cg-page-body cg-wrap">
        <section className="cg-panel flex min-h-0 flex-1 flex-col overflow-hidden">
          {/* Pinned Recoverable Capacity Potential KPI Strip */}
          <div className="shrink-0 grid grid-cols-2 gap-3 border-b border-[var(--rule)] bg-[var(--wash)] px-[var(--pad)] py-3.5 sm:grid-cols-4">
            <div className="rounded-[10px] border border-[var(--line)] bg-[var(--paper)] px-3.5 py-2.5">
              <div className="text-[12px] text-[var(--muted)]">תקלות פתוחות בתור</div>
              <div className="mt-0.5 flex items-baseline gap-2">
                <Ltr className={`text-[22px] font-bold ${counts.active > 0 ? "text-[var(--bad)]" : "text-[var(--good)]"}`}>
                  {counts.active}
                </Ltr>
                <span className="text-[12px] text-[var(--soft)]">
                  (<Ltr>{counts.resolved}</Ltr> נפתרו)
                </span>
              </div>
            </div>

            <div className="rounded-[10px] border border-[var(--line)] bg-[var(--paper)] px-3.5 py-2.5">
              <div className="text-[12px] text-[var(--muted)]">עמדות עיבוד תקולות</div>
              <div className="mt-0.5 flex items-baseline gap-2">
                <Ltr className="text-[22px] font-bold text-[var(--ink)]">
                  {potential?.faulty_compute_nodes_count ?? 0}
                </Ltr>
                <span className="text-[12px] text-[var(--soft)]">ללא הצעות פעילות</span>
              </div>
            </div>

            <div className="rounded-[10px] border border-[var(--badline)] bg-[color-mix(in_srgb,var(--bad)_4%,var(--paper))] px-3.5 py-2.5">
              <div className="text-[12px] text-[var(--muted)]">פוטנציאל אבוד (בר-שחזור)</div>
              <div className="mt-0.5 text-[18px] font-bold text-[var(--bad)]">
                <Ltr>
                  {(potential?.lost_potential_cpu_cores ?? 0).toFixed(1)}C ·{" "}
                  {(potential?.lost_potential_ram_gb ?? 0).toFixed(2)} GiB
                </Ltr>
              </div>
            </div>

            <div className="rounded-[10px] border border-[var(--line)] bg-[var(--paper)] px-3.5 py-2.5">
              <div className="text-[12px] text-[var(--muted)]">פוטנציאל שהושב לאחר תיקון</div>
              <div className="mt-0.5 text-[18px] font-bold text-[var(--good)]">
                <Ltr>
                  +{(potential?.restored_potential_cpu_cores ?? 0).toFixed(1)}C · +
                  {(potential?.restored_potential_ram_gb ?? 0).toFixed(2)} GiB
                </Ltr>
              </div>
              {(potential?.repaired_nodes_committed_outputs ?? 0) > 0 && (
                <div className="text-[11.5px] text-[var(--soft)]">
                  <Ltr>{potential?.repaired_nodes_committed_outputs}</Ltr> פלטים אומתו מעמדות שתוקנו
                </div>
              )}
            </div>
          </div>

          {/* Pinned Filter Toolbar & Compliance Helper */}
          <div className="cg-toolbox">
            <div className="flex flex-wrap items-center gap-2.5">
              {sites.length > 1 && (
                <div className="cg-seg" role="group" aria-label="סינון תחזוקה לפי אתר">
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

              <div className="cg-filters" role="group" aria-label="סינון לפי סטטוס תקלה">
                {(
                  [
                    { key: "active", label: "פעילות", count: counts.active },
                    { key: "open", label: "פתוחות", count: counts.open },
                    { key: "acknowledged", label: "אושרו לטיפול", count: counts.acknowledged },
                    { key: "retesting", label: "בבדיקה מחדש", count: counts.retesting },
                    { key: "resolved", label: "נפתרו", count: counts.resolved },
                    { key: "all", label: "הכול", count: counts.all },
                  ] as Array<{ key: StatusFilter; label: string; count: number }>
                ).map((opt) => (
                  <button
                    key={opt.key}
                    type="button"
                    onClick={() => setStatusFilter(opt.key)}
                    className={statusFilter === opt.key ? "on" : ""}
                  >
                    <span>{opt.label}</span>
                    <Ltr>{opt.count}</Ltr>
                  </button>
                ))}
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2.5">
              <label className="cg-search">
                <Search className="h-[17px] w-[17px] shrink-0 text-[var(--soft)]" aria-hidden="true" />
                <input
                  type="search"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="חיפוש עמדה, בדיקה או סיבה"
                  aria-label="חיפוש בתור תחזוקה"
                />
              </label>
              <Button
                variant="secondary"
                size="sm"
                loading={busyKey === "refresh"}
                disabled={busyKey !== null}
                icon={<RefreshCw className="h-3.5 w-3.5" />}
                onClick={() => runAction("refresh", onRefresh)}
              >
                רענון
              </Button>
            </div>

            <div className="flex w-full items-center gap-2 rounded-[8px] border border-[var(--rule)] bg-[var(--wash)] px-3 py-1.5 text-[12.5px] text-[var(--muted)]">
              <ShieldAlert className="h-4 w-4 shrink-0 text-[var(--accent)]" aria-hidden="true" />
              <span>
                אישור טיפול (<Ltr>Acknowledge</Ltr>) מתועד ביומן הביקורת בלבד ואינו עוקף בדיקת תקינות או מחזיר הצעות עיבוד.
                חזרה לעיבוד מתבצעת אך ורק לאחר בדיקת תקינות מחודשת (<Ltr>Retest</Ltr>) שעברה בהצלחה.
              </span>
            </div>
          </div>

          {/* Ranked Maintenance Table (Sticky Headers, Scrollable Body) */}
          {filtered.length === 0 ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-2 border-t border-[var(--rule)] px-4 py-12 text-center text-[15px] text-[var(--muted)]">
              <CheckCircle2 className="h-8 w-8 text-[var(--ok)]" aria-hidden="true" />
              <span>אין תקלות תחזוקה בסינון הנוכחי.</span>
            </div>
          ) : (
            <div className="cg-table-frame cg-table-scroll">
              <table className="cg-table" aria-label="תור תחזוקה מדורג לפי עדיפות">
                <thead>
                  <tr>
                    <th>ציון עדיפות</th>
                    <th>עמדה ואתר</th>
                    <th>בדיקה וחומרה</th>
                    <th>סיבה ופעולה מומלצת</th>
                    <th>קיבולת לשחזור</th>
                    <th>סטטוס</th>
                    <th className="end">פעולות</th>
                  </tr>
                </thead>
                <tbody>
                  {filtered.map((inc) => {
                    const isResolved = inc.status === "resolved";
                    return (
                      <tr key={inc.incident_id}>
                        <td>
                          <span className="inline-flex items-center gap-1.5 font-bold text-[var(--ink)]">
                            <Wrench className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
                            <Ltr>{inc.priority_score.toFixed(1)}</Ltr>
                          </span>
                          <div className="text-[11px] text-[var(--soft)]">
                            <Ltr>×{inc.occurrence_count}</Ltr> · <Ltr>{formatTimeLtr(inc.last_observed_at)}</Ltr>
                          </div>
                        </td>
                        <td>
                          <button
                            type="button"
                            onClick={() => onSelectNode(inc.node_id)}
                            className="cursor-pointer border-0 bg-transparent p-0 text-start font-semibold text-[var(--accent)] hover:underline"
                          >
                            <Ltr>{inc.node_id}</Ltr>
                          </button>
                          <div className="text-[12px] text-[var(--muted)]">{siteLabelHe(inc.site_id)}</div>
                        </td>
                        <td>
                          <div className="flex items-center gap-1.5">
                            <span className={`cg-pill ${severityPillClass(inc.severity)}`}>
                              {severityLabelHe(inc.severity)}
                            </span>
                            <span className="font-medium text-[var(--ink)]">
                              {healthCheckNameLabelHe(inc.check_name)}
                            </span>
                          </div>
                          <Ltr className="mt-0.5 block text-[11.5px] text-[var(--soft)]">{inc.reason_code}</Ltr>
                        </td>
                        <td className="whitespace-normal max-w-[360px] py-2.5">
                          <div className="text-[13px] leading-snug text-[var(--ink)]">
                            {renderMixedHebrew(inc.reason_he)}
                          </div>
                          {inc.recommended_action_he && (
                            <div className="mt-0.5 text-[12px] leading-snug text-[var(--muted)]">
                              {renderMixedHebrew(inc.recommended_action_he)}
                            </div>
                          )}
                          {inc.acknowledged_by && (
                            <div className="mt-1 text-[11.5px] text-[var(--soft)]">
                              אושר ע״י <Ltr>{inc.acknowledged_by}</Ltr> ב־<Ltr>{formatTimeLtr(inc.acknowledged_at)}</Ltr>
                            </div>
                          )}
                        </td>
                        <td>
                          <Ltr className="font-semibold text-[var(--good)]">
                            +{inc.recoverable_cpu_cores.toFixed(1)} cores
                          </Ltr>
                          <div className="text-[12px] text-[var(--muted)]">
                            <Ltr>+{inc.recoverable_ram_gb.toFixed(2)} GiB RAM</Ltr>
                          </div>
                        </td>
                        <td>
                          <span className={`cg-pill ${statusPillClass(inc.status)}`}>
                            {inc.status === "open" && <AlertTriangle className="h-3 w-3" aria-hidden="true" />}
                            {incidentStatusLabelHe(inc.status)}
                          </span>
                        </td>
                        <td className="end">
                          <div className="flex items-center justify-end gap-1.5">
                            {canOperate && !isResolved && inc.status === "open" && (
                              <Button
                                variant="secondary"
                                size="sm"
                                loading={busyKey === `ack-${inc.incident_id}`}
                                disabled={busyKey !== null}
                                onClick={() =>
                                  runAction(`ack-${inc.incident_id}`, () =>
                                    onAcknowledgeIncident(inc.incident_id)
                                  )
                                }
                              >
                                אשר טיפול
                              </Button>
                            )}
                            {canOperate && !isResolved && (
                              <Button
                                variant="primary"
                                size="sm"
                                loading={busyKey === `retest-${inc.node_id}`}
                                disabled={busyKey !== null}
                                icon={<RefreshCw className="h-3.5 w-3.5" />}
                                onClick={() =>
                                  runAction(`retest-${inc.node_id}`, () => onRetestNode(inc.node_id))
                                }
                              >
                                בדוק מחדש
                              </Button>
                            )}
                            {(!canOperate || isResolved) && (
                              <Button
                                variant="secondary"
                                size="sm"
                                onClick={() => onSelectNode(inc.node_id)}
                              >
                                פרטי עמדה
                              </Button>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <footer className="cg-source">
          <Info className="h-[15px] w-[15px] shrink-0" aria-hidden="true" />
          <span>
            {topologyDisclosureHe ||
              "תקלות מדורגות לפי דחיפות × קיבולת לשחזור × תחזית פניות. תיקון עמדה נסגר אוטומטית רק לאחר אימות Retest."}
          </span>
        </footer>
      </div>
    </div>
  );
};
