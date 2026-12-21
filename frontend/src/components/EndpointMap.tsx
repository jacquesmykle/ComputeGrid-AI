import React, { useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  ChevronLeft,
  ChevronsUpDown,
  Info,
  LayoutGrid,
  List,
  Moon,
  Search,
  ShieldCheck,
} from "lucide-react";
import type { InitialCohort, NodeInfo, OperationalState, SiteInfo } from "../types";
import { ALL_INITIAL_COHORTS, ALL_OPERATIONAL_STATES } from "../types";
import {
  dataLabelHe,
  initialCohortLabelHe,
  nodeDisplayState,
  operationalStateLabelHe,
  performanceTierLabelHe,
  resolveOperationalState,
  shortStationDisplayName,
  siteLabelHe,
} from "../utils/hebrewFormat";
import { Ltr } from "./ui/Ltr";

interface EndpointMapProps {
  nodes: NodeInfo[];
  sites: SiteInfo[];
  siteScope: string;
  onChangeSiteScope: (scope: string) => void;
  onSelectNode: (nodeId: string) => void;
  topologyDisclosureHe?: string;
}

type StateFilterKey = "all" | OperationalState;
type CohortFilterKey = "all" | InitialCohort;
type SortKey = "node_id" | "site_id" | "status" | "cpu_percent" | "offered_cpu_cores" | "estimated_watts";

export const EndpointMap: React.FC<EndpointMapProps> = ({
  nodes,
  sites,
  siteScope,
  onChangeSiteScope,
  onSelectNode,
  topologyDisclosureHe,
}) => {
  const [stateFilter, setStateFilter] = useState<StateFilterKey>("all");
  const [cohortFilter, setCohortFilter] = useState<CohortFilterKey>("all");
  const [query, setQuery] = useState("");
  const [gridView, setGridView] = useState(false);
  const [sortKey, setSortKey] = useState<SortKey>("node_id");
  const [sortAsc, setSortAsc] = useState(true);

  const cohortCounts = useMemo(() => {
    const c: Record<CohortFilterKey, number> = {
      all: nodes.length,
      healthy_strong: 0,
      healthy_medium: 0,
      weak: 0,
      protected: 0,
      faulty: 0,
      unclassified: 0,
    };
    for (const n of nodes) {
      const coh = (n.initial_cohort as InitialCohort) || "unclassified";
      if (coh in c) c[coh] += 1;
      else c.unclassified += 1;
    }
    return c;
  }, [nodes]);

  const stateCounts = useMemo(() => {
    const c: Record<StateFilterKey, number> = {
      all: nodes.length,
      compute_ready: 0,
      computing: 0,
      energy_saving: 0,
      unhealthy: 0,
      protected: 0,
      temporarily_busy: 0,
      unknown: 0,
    };
    for (const n of nodes) {
      const k = resolveOperationalState(n);
      c[k] += 1;
    }
    return c;
  }, [nodes]);

  const filteredNodes = useMemo(() => {
    const q = query.trim().toLowerCase();
    return nodes
      .filter((n) => {
        if (cohortFilter !== "all" && (n.initial_cohort || "unclassified") !== cohortFilter) return false;
        if (stateFilter !== "all" && resolveOperationalState(n) !== stateFilter) return false;
        if (!q) return true;
        return (
          n.node_id.toLowerCase().includes(q) ||
          n.site_id.toLowerCase().includes(q) ||
          siteLabelHe(n.site_id).includes(q) ||
          n.display_name_he.toLowerCase().includes(q) ||
          operationalStateLabelHe(resolveOperationalState(n)).includes(q) ||
          initialCohortLabelHe(n.initial_cohort).includes(q)
        );
      })
      .sort((a, b) => {
        const dir = sortAsc ? 1 : -1;
        if (sortKey === "node_id") return a.node_id.localeCompare(b.node_id) * dir;
        if (sortKey === "site_id") return a.site_id.localeCompare(b.site_id) * dir;
        if (sortKey === "status") return (nodeDisplayState(a).rank - nodeDisplayState(b).rank) * dir;
        return ((a[sortKey] as number) - (b[sortKey] as number)) * dir;
      });
  }, [nodes, cohortFilter, stateFilter, query, sortKey, sortAsc]);

  const groupedBySite = useMemo(() => {
    const siteIds = Array.from(new Set(filteredNodes.map((n) => n.site_id))).sort((a, b) =>
      a.localeCompare(b)
    );
    return siteIds.map((sid) => ({
      siteId: sid,
      siteMeta: sites.find((s) => s.site_id === sid) ?? null,
      items: filteredNodes.filter((n) => n.site_id === sid),
    }));
  }, [filteredNodes, sites]);

  const handleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortAsc((prev) => !prev);
    } else {
      setSortKey(key);
      setSortAsc(key === "node_id" || key === "site_id" || key === "status");
    }
  };

  const renderSortIcon = (key: SortKey) => {
    if (sortKey !== key) return <ChevronsUpDown className="h-[13px] w-[13px] opacity-70" aria-hidden="true" />;
    return sortAsc ? (
      <ArrowUp className="h-[13px] w-[13px] text-[var(--accent)]" aria-hidden="true" />
    ) : (
      <ArrowDown className="h-[13px] w-[13px] text-[var(--accent)]" aria-hidden="true" />
    );
  };

  return (
    <div className="cg-page">
      <div className="cg-page-body cg-wrap">
        <section className="cg-panel flex min-h-0 flex-1 flex-col overflow-hidden">
          {/* Pinned Toolbar (Site Scope + Cohort + 7 Disjoint Operational States + Search + View Switch) */}
          <div className="cg-toolbox">
            <div className="flex flex-wrap items-center gap-2.5">
              {sites.length > 1 && (
                <div className="cg-seg" role="group" aria-label="סינון עמדות לפי אתר">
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

              <div className="cg-seg" role="group" aria-label="סינון לפי קבוצת בסיס">
                <button
                  type="button"
                  onClick={() => setCohortFilter("all")}
                  className={cohortFilter === "all" ? "on" : ""}
                >
                  כל הקבוצות (<Ltr>{cohortCounts.all}</Ltr>)
                </button>
                {ALL_INITIAL_COHORTS.map((coh) => (
                  <button
                    key={coh}
                    type="button"
                    onClick={() => setCohortFilter(coh)}
                    className={cohortFilter === coh ? "on" : ""}
                  >
                    {initialCohortLabelHe(coh)} (<Ltr>{cohortCounts[coh]}</Ltr>)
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
                  placeholder="חיפוש עמדה, אתר או מצב"
                  aria-label="חיפוש עמדה, אתר או מצב"
                />
              </label>

              <div className="cg-seg icons" role="group" aria-label="מצב תצוגה">
                <button
                  type="button"
                  className={!gridView ? "on" : ""}
                  onClick={() => setGridView(false)}
                  aria-label="טבלה"
                  title="תצוגת טבלה"
                >
                  <List className="h-4 w-4" aria-hidden="true" />
                </button>
                <button
                  type="button"
                  className={gridView ? "on" : ""}
                  onClick={() => setGridView(true)}
                  aria-label="כרטיסים לפי אתר"
                  title="תצוגת כרטיסים לפי אתר"
                >
                  <LayoutGrid className="h-4 w-4" aria-hidden="true" />
                </button>
              </div>
            </div>

            {/* Second Row: 7 Disjoint Operational State Pills */}
            <div className="cg-filters w-full border-t border-[var(--rule)] pt-2.5" role="group" aria-label="סינון לפי 7 מצבי הפעלה זרים">
              <button
                type="button"
                onClick={() => setStateFilter("all")}
                className={stateFilter === "all" ? "on" : ""}
              >
                <span>הכול</span>
                <Ltr>{stateCounts.all}</Ltr>
              </button>
              {ALL_OPERATIONAL_STATES.map((st) => (
                <button
                  key={st}
                  type="button"
                  onClick={() => setStateFilter(st)}
                  className={stateFilter === st ? "on" : ""}
                >
                  <span>{operationalStateLabelHe(st)}</span>
                  <Ltr>{stateCounts[st]}</Ltr>
                </button>
              ))}
            </div>
          </div>

          {filteredNodes.length === 0 ? (
            <div className="flex flex-1 items-center justify-center border-t border-[var(--rule)] px-4 py-12 text-[15px] text-[var(--muted)]">
              אין עמדות שתואמות לסינון או לחיפוש הנוכחי.
            </div>
          ) : gridView ? (
            <div className="min-h-0 flex-1 overflow-y-auto border-t border-[var(--rule)] px-[var(--pad)] py-4 space-y-5">
              {groupedBySite.map(({ siteId, siteMeta, items }) => (
                <div key={siteId} className="space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--rule)] pb-2">
                    <div className="flex items-center gap-2">
                      <h2 className="cg-h3">{siteMeta?.display_name_he || siteLabelHe(siteId)}</h2>
                      <Ltr className="text-[12.5px] text-[var(--soft)]">
                        {siteId} ({items.length})
                      </Ltr>
                    </div>
                    {siteMeta?.lab_partitioned ? (
                      <span className="cg-pill bad">מנותק במעבדה (Partition)</span>
                    ) : siteMeta ? (
                      <span className={`cg-pill ${siteMeta.gateway_connected ? "ok" : "bad"}`}>
                        {siteMeta.gateway_connected ? "שער מחובר" : "שער מנותק"}
                      </span>
                    ) : null}
                  </div>

                  <div className="grid gap-3 [grid-template-columns:repeat(auto-fill,minmax(230px,1fr))]">
                    {items.map((n) => {
                      const op = resolveOperationalState(n);
                      const ds = nodeDisplayState(n);
                      const watts = n.status === "offline" ? 0 : Math.round(n.estimated_watts);
                      const faults = n.active_faults_count ?? 0;

                      return (
                        <button
                          key={n.node_id}
                          type="button"
                          onClick={() => onSelectNode(n.node_id)}
                          className={`cg-node-card ${
                            op === "unhealthy"
                              ? "border-[var(--badline)] bg-[color-mix(in_srgb,var(--bad)_5%,var(--paper))]"
                              : ""
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="cg-station-name min-w-0 truncate">
                              {shortStationDisplayName(n.display_name_he)}
                            </span>
                            <Ltr className="cg-station-id shrink-0 text-end">{n.node_id}</Ltr>
                          </div>

                          <div className="flex flex-wrap items-center justify-between gap-2 text-[12.5px] text-[var(--muted)]">
                            <span>{performanceTierLabelHe(n.performance_tier)}</span>
                            <span>{dataLabelHe(n.data_clearance)}</span>
                          </div>

                          <div className="flex items-center justify-between gap-2">
                            <span className="cg-status text-[13.5px] text-[var(--ink)]">
                              {op === "protected" ? (
                                <ShieldCheck className="h-4 w-4 text-[var(--warn)]" aria-hidden="true" />
                              ) : op === "unhealthy" ? (
                                <AlertTriangle className="h-4 w-4 text-[var(--bad)]" aria-hidden="true" />
                              ) : op === "energy_saving" ? (
                                <Moon className="h-4 w-4 text-[var(--soft)]" aria-hidden="true" />
                              ) : (
                                <i className={`cg-dot ${ds.dotClass}`} aria-hidden="true" />
                              )}
                              {ds.labelShort}
                            </span>
                            {faults > 0 && <span className="cg-pill bad">{faults} תקלות</span>}
                          </div>

                          <div className="flex items-center justify-between text-[13px] text-[var(--muted)]">
                            <Ltr>CPU {Math.round(n.cpu_percent)}%</Ltr>
                            <Ltr className="font-medium text-[var(--ink)]">{watts} W</Ltr>
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className="cg-table-frame cg-table-scroll">
              <table className="cg-table" aria-label="רשימת 20 עמדות קצה">
                <thead>
                  <tr>
                    <th>
                      <button type="button" className="cg-sorter" onClick={() => handleSort("node_id")}>
                        עמדה {renderSortIcon("node_id")}
                      </button>
                    </th>
                    <th>
                      <button type="button" className="cg-sorter" onClick={() => handleSort("site_id")}>
                        אתר {renderSortIcon("site_id")}
                      </button>
                    </th>
                    <th>דרגה / סיווג</th>
                    <th>
                      <button type="button" className="cg-sorter" onClick={() => handleSort("status")}>
                        מצב תפעולי {renderSortIcon("status")}
                      </button>
                    </th>
                    <th>
                      <button type="button" className="cg-sorter" onClick={() => handleSort("cpu_percent")}>
                        מעבד {renderSortIcon("cpu_percent")}
                      </button>
                    </th>
                    <th>
                      <button
                        type="button"
                        className="cg-sorter"
                        onClick={() => handleSort("offered_cpu_cores")}
                      >
                        ליבות מוצעות {renderSortIcon("offered_cpu_cores")}
                      </button>
                    </th>
                    <th className="cg-hide-med">Scratch</th>
                    <th>
                      <button type="button" className="cg-sorter" onClick={() => handleSort("estimated_watts")}>
                        הספק {renderSortIcon("estimated_watts")}
                      </button>
                    </th>
                    <th aria-label="בדיקות תקינות" />
                  </tr>
                </thead>
                <tbody>
                  {filteredNodes.map((n) => {
                    const op = resolveOperationalState(n);
                    const ds = nodeDisplayState(n);
                    const cpuPct = Math.max(0, Math.min(100, Math.round(n.cpu_percent)));
                    const watts = n.status === "offline" ? 0 : Math.round(n.estimated_watts);
                    const faults = n.active_faults_count ?? 0;

                    return (
                      <tr
                        key={n.node_id}
                        className="cg-row-click"
                        onClick={() => onSelectNode(n.node_id)}
                      >
                        <td>
                          <div className="cg-station">
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                onSelectNode(n.node_id);
                              }}
                              className="cg-station-name cursor-pointer border-0 bg-transparent p-0 hover:text-[var(--accent)]"
                            >
                              {shortStationDisplayName(n.display_name_he)}
                            </button>
                            <Ltr className="cg-station-id">{n.node_id}</Ltr>
                            {op === "protected" && (
                              <span className="inline-flex items-center gap-[5px] text-[12.5px] font-medium text-[var(--warn)]">
                                <ShieldCheck className="h-4 w-4" aria-hidden="true" />
                                מוגנת
                              </span>
                            )}
                          </div>
                        </td>
                        <td>{siteLabelHe(n.site_id)}</td>
                        <td>
                          <span className="text-[13px] text-[var(--muted)]">
                            {performanceTierLabelHe(n.performance_tier)} · {dataLabelHe(n.data_clearance)}
                          </span>
                        </td>
                        <td>
                          <span
                            className={`cg-status ${
                              op === "unhealthy"
                                ? "font-semibold text-[var(--bad)]"
                                : op === "computing"
                                  ? "font-medium text-[var(--accent)]"
                                  : ""
                            }`}
                          >
                            {op === "unhealthy" ? (
                              <AlertTriangle className="h-4 w-4 text-[var(--bad)]" aria-hidden="true" />
                            ) : (
                              <i className={`cg-dot ${ds.dotClass}`} aria-hidden="true" />
                            )}
                            {ds.labelShort}
                            {faults > 0 && (
                              <span className="cg-pill bad text-[11px]">{faults}</span>
                            )}
                          </span>
                        </td>
                        <td>
                          <span className="cg-minibar">
                            <span className="cg-rail" aria-hidden="true">
                              <i style={{ width: `${cpuPct}%` }} />
                            </span>
                            <Ltr>{cpuPct}%</Ltr>
                          </span>
                        </td>
                        <td>
                          {n.offer_active ? (
                            <Ltr className="font-medium text-[var(--good)]">
                              {n.offered_cpu_cores.toFixed(1)}C / {n.offered_ram_gb.toFixed(1)}G
                            </Ltr>
                          ) : (
                            <Ltr className="text-[var(--muted)]">
                              0 ({n.enforceable_cpu_cores.toFixed(1)}C)
                            </Ltr>
                          )}
                        </td>
                        <td className="cg-hide-med">
                          <Ltr className={(n.scratch_free_gb ?? 10) < 0.5 ? "font-semibold text-[var(--bad)]" : "text-[var(--muted)]"}>
                            {(n.scratch_free_gb ?? 0).toFixed(2)} GiB
                          </Ltr>
                        </td>
                        <td>
                          <Ltr>{watts} W</Ltr>
                        </td>
                        <td className="end">
                          <ChevronLeft
                            className="inline-block h-4 w-4 text-[var(--soft)]"
                            aria-hidden="true"
                          />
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
              "סביבת 20 עמדות בשני אתרים. לחיצה על כל עמדה פותחת את מגירת 8 בדיקות התקינות, מפרט החומרה ובקרות Retest."}
          </span>
        </footer>
      </div>
    </div>
  );
};
