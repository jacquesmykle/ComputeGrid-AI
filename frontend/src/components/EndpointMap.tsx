import React, { useEffect, useMemo, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  ChevronLeft,
  ChevronsUpDown,
  Hand,
  Info,
  LayoutGrid,
  List,
  Moon,
  Power,
  Search,
  ShieldCheck,
  Sun,
  TriangleAlert,
  UserRound,
} from "lucide-react";
import type { NodeDetailResponse, NodeInfo, SiteInfo } from "../types";
import { formatTimeLtr } from "../types";
import {
  type DisplayStateKey,
  hardwareClassLabelHe,
  nodeDisplayState,
  policyGroupLabelHe,
  presenceLabelHe,
  renderMixedHebrew,
  shortStationDisplayName,
  siteLabelHe,
} from "../utils/hebrewFormat";
import { Button } from "./ui/Button";
import { DialogShell } from "./ui/DialogShell";
import { Ltr } from "./ui/Ltr";

interface EndpointMapProps {
  nodes: NodeInfo[];
  sites: SiteInfo[];
  siteScope: string;
  onChangeSiteScope: (scope: string) => void;
  selectedNodeId: string | null;
  onSelectNode: (nodeId: string | null) => void;
  onFetchNodeDetail: (nodeId: string) => Promise<NodeDetailResponse>;
  onSimulateUserReturn: (nodeId: string) => Promise<any>;
  onTriggerLocalReclaim: (nodeId: string) => Promise<any>;
  onSetNodePresence: (nodeId: string, presence: "idle" | "active" | "logged_off") => Promise<any>;
  onSimulateNodeOffline: (nodeId: string) => Promise<any>;
  onSetNodePower: (nodeId: string, state: "sleep" | "wake" | "available") => Promise<any>;
  onSetNodeAvailable: (nodeId: string) => Promise<any>;
  isGatewayTopology: boolean;
  labControlsAllowed: boolean;
  topologyDisclosureHe?: string;
}

type StateFilterKey = "all" | DisplayStateKey;
type GroupFilterKey = "all" | "compute_only" | "energy_only" | "protected";
type SortKey = "node_id" | "site_id" | "status" | "cpu_percent" | "enforceable_cpu_cores" | "estimated_watts";

export const EndpointMap: React.FC<EndpointMapProps> = ({
  nodes,
  sites,
  siteScope,
  onChangeSiteScope,
  selectedNodeId,
  onSelectNode,
  onFetchNodeDetail,
  onSimulateUserReturn,
  onTriggerLocalReclaim,
  onSetNodePresence,
  onSimulateNodeOffline,
  onSetNodePower,
  onSetNodeAvailable,
  isGatewayTopology,
  labControlsAllowed,
  topologyDisclosureHe,
}) => {
  const [stateFilter, setStateFilter] = useState<StateFilterKey>("all");
  const [groupFilter, setGroupFilter] = useState<GroupFilterKey>("all");
  const [query, setQuery] = useState("");
  const [gridView, setGridView] = useState(false);
  const [sortKey, setSortKey] = useState<SortKey>("node_id");
  const [sortAsc, setSortAsc] = useState(true);
  const [detailState, setDetailState] = useState<{
    nodeId: string | null;
    data: NodeDetailResponse | null;
  }>({ nodeId: null, data: null });
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [detailRefreshTick, setDetailRefreshTick] = useState(0);

  const selectedNode = useMemo(
    () => nodes.find((n) => n.node_id === selectedNodeId) ?? null,
    [nodes, selectedNodeId]
  );

  // FIXED: Never depend on the `nodes` array here — only fetch when the opened node ID or explicit action tick changes!
  useEffect(() => {
    if (!selectedNodeId) return;
    let cancelled = false;
    onFetchNodeDetail(selectedNodeId)
      .then((res) => {
        if (!cancelled) setDetailState({ nodeId: selectedNodeId, data: res });
      })
      .catch(() => {
        if (!cancelled) setDetailState({ nodeId: selectedNodeId, data: null });
      });
    return () => {
      cancelled = true;
    };
  }, [selectedNodeId, detailRefreshTick, onFetchNodeDetail]);

  const detail = selectedNodeId && detailState.nodeId === selectedNodeId ? detailState.data : null;
  const loadingDetail = Boolean(selectedNodeId && detailState.nodeId !== selectedNodeId);

  const groupCounts = useMemo(() => {
    const c = { all: nodes.length, compute_only: 0, energy_only: 0, protected: 0 };
    for (const n of nodes) {
      if (n.policy_group === "compute_only") c.compute_only += 1;
      else if (n.policy_group === "energy_only") c.energy_only += 1;
      else if (n.policy_group === "protected" || n.is_critical) c.protected += 1;
    }
    return c;
  }, [nodes]);

  const stateCounts = useMemo(() => {
    const c: Record<StateFilterKey, number> = {
      all: nodes.length,
      available: 0,
      processing: 0,
      shutdown_pending: 0,
      user_active: 0,
      protected: 0,
      simulated_off: 0,
      offline: 0,
    };
    for (const n of nodes) {
      const k = nodeDisplayState(n).key;
      c[k] += 1;
    }
    return c;
  }, [nodes]);

  const filteredNodes = useMemo(() => {
    const q = query.trim().toLowerCase();
    return nodes
      .filter((n) => {
        if (groupFilter !== "all") {
          const isProt = n.policy_group === "protected" || n.is_critical;
          if (groupFilter === "protected" && !isProt) return false;
          if (groupFilter !== "protected" && n.policy_group !== groupFilter) return false;
        }
        if (stateFilter !== "all" && nodeDisplayState(n).key !== stateFilter) return false;
        if (!q) return true;
        return (
          n.node_id.toLowerCase().includes(q) ||
          n.site_id.toLowerCase().includes(q) ||
          siteLabelHe(n.site_id).includes(q) ||
          n.display_name_he.toLowerCase().includes(q) ||
          policyGroupLabelHe(n.policy_group).includes(q)
        );
      })
      .sort((a, b) => {
        const dir = sortAsc ? 1 : -1;
        if (sortKey === "node_id") return a.node_id.localeCompare(b.node_id) * dir;
        if (sortKey === "site_id") return a.site_id.localeCompare(b.site_id) * dir;
        if (sortKey === "status") return (nodeDisplayState(a).rank - nodeDisplayState(b).rank) * dir;
        return ((a[sortKey] as number) - (b[sortKey] as number)) * dir;
      });
  }, [nodes, groupFilter, stateFilter, query, sortKey, sortAsc]);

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

  const connectedCount = nodes.filter((n) => n.connected).length;
  const offeredCores = nodes
    .filter((n) => n.offer_active && n.connected)
    .reduce((sum, n) => sum + (n.offered_cpu_cores || n.enforceable_cpu_cores || 0), 0);
  const lastUpdated = nodes.map((n) => n.updated_at).sort().slice(-1)[0] || null;

  const groupOptions: Array<{ key: GroupFilterKey; label: string; count: number }> = [
    { key: "all", label: "כל הקבוצות", count: groupCounts.all },
    { key: "compute_only", label: "עיבוד בלבד", count: groupCounts.compute_only },
    { key: "energy_only", label: "חיסכון חשמל", count: groupCounts.energy_only },
    { key: "protected", label: "מוגנות", count: groupCounts.protected },
  ];

  const stateOptions: Array<{ key: StateFilterKey; label: string; count: number }> = [
    { key: "all", label: "הכול", count: stateCounts.all },
    { key: "available", label: "זמינות", count: stateCounts.available },
    ...(stateCounts.processing > 0 ? [{ key: "processing" as StateFilterKey, label: "בעיבוד", count: stateCounts.processing }] : []),
    ...(stateCounts.shutdown_pending > 0
      ? [{ key: "shutdown_pending" as StateFilterKey, label: "ממתינות לכיבוי", count: stateCounts.shutdown_pending }]
      : []),
    { key: "user_active", label: "בשימוש", count: stateCounts.user_active },
    { key: "protected", label: "מוגנות", count: stateCounts.protected },
    { key: "simulated_off", label: "כבויות בהדמיה", count: stateCounts.simulated_off },
    ...(stateCounts.offline > 0 ? [{ key: "offline" as StateFilterKey, label: "הקשר נותק", count: stateCounts.offline }] : []),
  ];

  const runNodeAction = async (key: string, fn: () => Promise<any>) => {
    setBusyAction(key);
    try {
      await fn();
      setDetailRefreshTick((t) => t + 1);
    } finally {
      setBusyAction(null);
    }
  };

  return (
    <div>
      {/* Page Heading & Site Filter */}
      <div className="cg-title-row">
        <div>
          <h1 className="cg-h1">עמדות</h1>
          <div className="cg-subtitle">
            <span>{connectedCount} עמדות מחוברות</span>
            <i className="cg-divdot" aria-hidden="true" />
            <span>
              <Ltr>{offeredCores.toFixed(1)}</Ltr> ליבות מוצעות
            </span>
            <i className="cg-divdot" aria-hidden="true" />
            <span>
              עודכן ב־<Ltr>{formatTimeLtr(lastUpdated)}</Ltr>
            </span>
          </div>
        </div>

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
      </div>

      {/* Main Workstations Panel */}
      <section className="cg-panel">
        <div className="cg-toolbox flex-wrap">
          <div className="flex flex-wrap items-center gap-3">
            <div className="cg-seg" role="group" aria-label="סינון לפי קבוצת מדיניות">
              {groupOptions.map((g) => (
                <button
                  key={g.key}
                  type="button"
                  onClick={() => setGroupFilter(g.key)}
                  className={groupFilter === g.key ? "on" : ""}
                >
                  {g.label} (<Ltr>{g.count}</Ltr>)
                </button>
              ))}
            </div>

            <div className="cg-filters" role="group" aria-label="סינון לפי מצב עמדה">
              {stateOptions.map((opt) => (
                <button
                  key={opt.key}
                  type="button"
                  onClick={() => setStateFilter(opt.key)}
                  className={stateFilter === opt.key ? "on" : ""}
                >
                  <span>{opt.label}</span>
                  <Ltr>{opt.count}</Ltr>
                </button>
              ))}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-[10px]">
            <label className="cg-search">
              <Search className="h-[17px] w-[17px] shrink-0 text-[var(--soft)]" aria-hidden="true" />
              <input
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="חיפוש עמדה או אתר"
                aria-label="חיפוש עמדה או אתר"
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
                aria-label="כרטיסים"
                title="תצוגת כרטיסים"
              >
                <LayoutGrid className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
          </div>
        </div>

        {filteredNodes.length === 0 ? (
          <div className="border-t border-[var(--rule)] px-4 py-12 text-center text-[15px] text-[var(--muted)]">
            אין עמדות שתואמות לסינון או לחיפוש הנוכחי.
          </div>
        ) : gridView ? (
          <div className="cg-viewgrid border-t border-[var(--rule)] pt-5">
            {filteredNodes.map((n) => {
              const ds = nodeDisplayState(n);
              const isProt = n.policy_group === "protected" || n.is_critical;
              const watts = n.status === "offline" ? 0 : Math.round(n.estimated_watts);
              return (
                <button
                  key={n.node_id}
                  type="button"
                  onClick={() => onSelectNode(n.node_id)}
                  className="cg-node-card"
                >
                  <div className="cg-station">
                    <span className="cg-station-name">{shortStationDisplayName(n.display_name_he)}</span>
                    <Ltr className="cg-station-id">{n.node_id}</Ltr>
                    {isProt && (
                      <span className="inline-flex items-center gap-1 text-[12px] font-medium text-[var(--warn)]">
                        <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                        מוגנת
                      </span>
                    )}
                  </div>

                  <div className="flex items-center justify-between text-[13px] text-[var(--muted)]">
                    <span>{siteLabelHe(n.site_id)}</span>
                    <span>{policyGroupLabelHe(n.policy_group)}</span>
                  </div>

                  <span className="cg-status text-[var(--ink)]">
                    <i className={`cg-dot ${ds.dotClass}`} aria-hidden="true" />
                    {ds.labelShort}
                  </span>

                  <div className="flex items-center justify-between text-[14px] text-[var(--muted)]">
                    <Ltr>CPU {Math.round(n.cpu_percent)}%</Ltr>
                    <Ltr className="font-medium text-[var(--ink)]">{watts} W</Ltr>
                  </div>
                </button>
              );
            })}
          </div>
        ) : (
          <div className="cg-table-frame">
            <table className="cg-table" aria-label="רשימת עמדות">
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
                  <th>קבוצת מדיניות</th>
                  <th>
                    <button type="button" className="cg-sorter" onClick={() => handleSort("status")}>
                      מצב {renderSortIcon("status")}
                    </button>
                  </th>
                  <th>
                    <button type="button" className="cg-sorter" onClick={() => handleSort("cpu_percent")}>
                      ניצול מעבד {renderSortIcon("cpu_percent")}
                    </button>
                  </th>
                  <th>
                    <button
                      type="button"
                      className="cg-sorter"
                      onClick={() => handleSort("enforceable_cpu_cores")}
                    >
                      ליבות זמינות {renderSortIcon("enforceable_cpu_cores")}
                    </button>
                  </th>
                  <th>
                    <button type="button" className="cg-sorter" onClick={() => handleSort("estimated_watts")}>
                      הספק {renderSortIcon("estimated_watts")}
                    </button>
                  </th>
                  <th aria-label="פרטים" />
                </tr>
              </thead>
              <tbody>
                {filteredNodes.map((n) => {
                  const ds = nodeDisplayState(n);
                  const isProt = n.policy_group === "protected" || n.is_critical;
                  const cpuPct = Math.max(0, Math.min(100, Math.round(n.cpu_percent)));
                  const watts = n.status === "offline" ? 0 : Math.round(n.estimated_watts);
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
                          {isProt && (
                            <span className="inline-flex items-center gap-[5px] text-[13px] font-medium text-[var(--warn)]">
                              <ShieldCheck className="h-4 w-4" aria-hidden="true" />
                              מוגנת
                            </span>
                          )}
                        </div>
                      </td>
                      <td>{siteLabelHe(n.site_id)}</td>
                      <td>
                        <span className="text-[13px] text-[var(--muted)]">
                          {policyGroupLabelHe(n.policy_group)}
                        </span>
                      </td>
                      <td>
                        <span className="cg-status">
                          <i className={`cg-dot ${ds.dotClass}`} aria-hidden="true" />
                          {ds.labelShort}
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
                            {(n.offered_cpu_cores || n.enforceable_cpu_cores).toFixed(1)}
                          </Ltr>
                        ) : (
                          <Ltr className="text-[var(--muted)]">
                            {n.enforceable_cpu_cores.toFixed(1)} ({n.cpu_cores})
                          </Ltr>
                        )}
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

      {/* Quiet Bottom Disclosure */}
      <footer className="cg-source">
        <Info className="h-[15px] w-[15px] shrink-0" aria-hidden="true" />
        <span>
          {topologyDisclosureHe ||
            "סביבת הדגמה מקומית. העיבוד מתבצע בפועל. נתוני ההספק והכיבוי המקומי פועלים במצב סימולציה."}
        </span>
      </footer>

      {/* Station Detail Dialog */}
      <DialogShell
        open={Boolean(selectedNode)}
        onClose={() => onSelectNode(null)}
        title={
          selectedNode ? (
            <span>
              {shortStationDisplayName(selectedNode.display_name_he)} · <Ltr>{selectedNode.node_id}</Ltr>
            </span>
          ) : (
            ""
          )
        }
        subtitle={
          selectedNode ? (
            <span>
              {siteLabelHe(selectedNode.site_id)} · {policyGroupLabelHe(selectedNode.policy_group)}
            </span>
          ) : undefined
        }
      >
        {selectedNode && (() => {
          const ds = nodeDisplayState(selectedNode);
          const isProtected = selectedNode.policy_group === "protected" || selectedNode.is_critical;
          const watts = selectedNode.status === "offline" ? 0 : Math.round(selectedNode.estimated_watts);
          return (
            <div className="px-[24px] py-[18px]">
              {selectedNode.shutdown_warning_he && (
                <div
                  role="alert"
                  className="mb-4 rounded-[8px] border border-[var(--busy)] bg-[var(--wash)] px-3.5 py-2.5 text-[14px] text-[var(--warn)]"
                >
                  {renderMixedHebrew(selectedNode.shutdown_warning_he)}
                </div>
              )}

              <div className="[&_.cg-pair]:py-[8px]">
                <div className="cg-pair">
                  <span>מצב תפעולי</span>
                  <span className="cg-status font-medium">
                    <i className={`cg-dot ${ds.dotClass}`} aria-hidden="true" />
                    {ds.labelFull}
                  </span>
                </div>
                <div className="cg-pair">
                  <span>אתר וקבוצת מדיניות</span>
                  <span>
                    {siteLabelHe(selectedNode.site_id)} · {policyGroupLabelHe(selectedNode.policy_group)}
                  </span>
                </div>
                <div className="cg-pair">
                  <span>סיווג חומרה ונוכחות</span>
                  <span>
                    {hardwareClassLabelHe(selectedNode.hardware_class)} · {presenceLabelHe(selectedNode.presence_state)}
                  </span>
                </div>
                <div className="cg-pair">
                  <span>מגבלות אכיפות (מול פרופיל מידול)</span>
                  <Ltr>
                    {selectedNode.enforceable_cpu_cores.toFixed(1)} CPU / {selectedNode.enforceable_ram_gb.toFixed(1)} GiB (
                    {selectedNode.cpu_cores}C / {selectedNode.ram_gb}GB)
                  </Ltr>
                </div>
                <div className="cg-pair">
                  <span>מאיצי GPU</span>
                  <span>
                    <Ltr>{selectedNode.verified_gpu_count} GPU</Ltr> מאומתים
                    {selectedNode.modeled_gpu_label && (
                      <span className="text-[12px] text-[var(--soft)]">
                        {" "}
                        (פרופיל מידול: <Ltr>{selectedNode.modeled_gpu_label}</Ltr>)
                      </span>
                    )}
                  </span>
                </div>
                <div className="cg-pair">
                  <span>הצעת עיבוד מקומית</span>
                  <span>
                    {selectedNode.offer_active ? (
                      <span className="font-medium text-[var(--good)]">
                        פעילה (<Ltr>{selectedNode.offered_cpu_cores.toFixed(1)} CPU</Ltr> · תפוגה{" "}
                        <Ltr>{formatTimeLtr(selectedNode.offer_expires_at)}</Ltr>)
                      </span>
                    ) : (
                      <span className="text-[var(--muted)]">לא מוצעת כעת</span>
                    )}
                  </span>
                </div>
                <div className="cg-pair">
                  <span>ביטחון לוח זמנים / עקיפה מקומית</span>
                  <span>
                    <Ltr>{selectedNode.schedule_confidence_band}</Ltr>
                    {selectedNode.local_override_state && (
                      <>
                        {" "}
                        · <Ltr>{selectedNode.local_override_state}</Ltr>
                      </>
                    )}
                  </span>
                </div>
                <div className="cg-pair">
                  <span>ניצול מעבד / הספק (מודל)</span>
                  <Ltr>
                    {Math.round(selectedNode.cpu_percent)}% · {watts} W
                  </Ltr>
                </div>
                <div className="cg-pair">
                  <span>מסמכים שעובדו</span>
                  <Ltr>{selectedNode.total_docs_processed}</Ltr>
                </div>
              </div>

              {selectedNode.last_decision_reason_he && (
                <div className="mt-3 rounded-[8px] border border-[var(--line)] bg-[var(--wash)] px-3.5 py-2.5 text-[13px] text-[var(--muted)]">
                  <div className="font-medium text-[var(--ink)]">
                    החלטה מקומית אחרונה{" "}
                    {selectedNode.last_decision_code && <Ltr>({selectedNode.last_decision_code})</Ltr>}
                  </div>
                  <div className="mt-0.5">{renderMixedHebrew(selectedNode.last_decision_reason_he)}</div>
                </div>
              )}

              {/* Protected workstations are STRICTLY READ-ONLY */}
              {isProtected ? (
                <div className="mt-4 flex items-center gap-2.5 rounded-[8px] border border-[var(--line)] bg-[var(--wash)] px-3.5 py-2.5 text-[14px] text-[var(--warn)]">
                  <ShieldCheck className="h-[18px] w-[18px] shrink-0" aria-hidden="true" />
                  <span>
                    עמדה מוגנת ({selectedNode.protection_reason || "CRITICAL_OR_PROTECTED_ROLE"}) — לקריאה בלבד.
                    אין פעולות עיבוד, כיבוי או עקיפה זמינות לעמדה זו.
                  </span>
                </div>
              ) : (
                labControlsAllowed && (
                  <div className="mt-5 border-t border-[var(--rule)] pt-4">
                    <div className="mb-3 text-[13px] font-medium text-[var(--muted)]">
                      בקרות מעבדה לעמדה (מוגבלות לסביבת מעבדה)
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <Button
                        variant="primary"
                        size="sm"
                        loading={busyAction === "reclaim"}
                        disabled={busyAction !== null}
                        icon={<Hand className="h-4 w-4" />}
                        onClick={() => runNodeAction("reclaim", () => onTriggerLocalReclaim(selectedNode.node_id))}
                      >
                        אני חוזר לעבוד
                      </Button>

                      <Button
                        variant="secondary"
                        size="sm"
                        loading={busyAction === "user"}
                        disabled={busyAction !== null}
                        icon={<UserRound className="h-4 w-4" />}
                        onClick={() => runNodeAction("user", () => onSimulateUserReturn(selectedNode.node_id))}
                      >
                        חזרת משתמש
                      </Button>

                      <Button
                        variant="secondary"
                        size="sm"
                        loading={busyAction === "idle"}
                        disabled={busyAction !== null}
                        icon={<Power className="h-4 w-4" />}
                        onClick={() =>
                          runNodeAction("idle", () =>
                            isGatewayTopology
                              ? onSetNodePresence(selectedNode.node_id, "idle")
                              : onSetNodeAvailable(selectedNode.node_id)
                          )
                        }
                      >
                        סמן כפנויה (Idle)
                      </Button>

                      {!isGatewayTopology && (
                        <Button
                          variant="secondary"
                          size="sm"
                          loading={busyAction === "sleep"}
                          disabled={busyAction !== null}
                          icon={
                            selectedNode.status === "sleep" ? (
                              <Sun className="h-4 w-4" />
                            ) : (
                              <Moon className="h-4 w-4" />
                            )
                          }
                          onClick={() =>
                            runNodeAction("sleep", () =>
                              onSetNodePower(
                                selectedNode.node_id,
                                selectedNode.status === "sleep" ? "wake" : "sleep"
                              )
                            )
                          }
                        >
                          {selectedNode.status === "sleep" ? "הער עמדה" : "שינה [סימולציה]"}
                        </Button>
                      )}

                      <Button
                        variant="danger"
                        size="sm"
                        loading={busyAction === "offline"}
                        disabled={busyAction !== null}
                        icon={<TriangleAlert className="h-4 w-4" />}
                        onClick={() => runNodeAction("offline", () => onSimulateNodeOffline(selectedNode.node_id))}
                      >
                        הדמיית ניתוק
                      </Button>
                    </div>
                  </div>
                )
              )}

              {/* Expandable Technical Details: Recent Chunks & Policy Audits */}
              <details className="cg-details">
                <summary>
                  מקטעים וביקורת מדיניות לעמדה{" "}
                  {loadingDetail
                    ? "(טוען...)"
                    : detail
                      ? `(${detail.recent_chunks.length} מקטעים · ${detail.recent_audits.length} בדיקות)`
                      : ""}
                </summary>

                <div className="mt-3 space-y-4 text-[13px]">
                  {detail && detail.recent_chunks.length > 0 && (
                    <div>
                      <div className="mb-1.5 font-semibold text-[var(--ink)]">מקטעים אחרונים</div>
                      <div className="space-y-1.5">
                        {detail.recent_chunks.slice(0, 5).map((ch) => (
                          <div
                            key={ch.id}
                            className="flex items-center justify-between rounded-[6px] bg-[var(--wash)] px-3 py-2"
                          >
                            <Ltr className="font-medium text-[var(--ink)]">{ch.job_id}</Ltr>
                            <span className="text-[var(--muted)]">
                              <Ltr>{ch.doc_count}</Ltr> מסמכים · <Ltr>{ch.embedding_dim}d</Ltr>
                            </span>
                            <Ltr className="text-[var(--soft)]">
                              {ch.processing_time_ms ? `${Math.round(ch.processing_time_ms)} ms` : ch.status}
                            </Ltr>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {detail && detail.recent_audits.length > 0 && (
                    <div>
                      <div className="mb-1.5 font-semibold text-[var(--ink)]">בדיקות מדיניות אחרונות</div>
                      <div className="space-y-1.5">
                        {detail.recent_audits.slice(0, 5).map((au) => (
                          <div
                            key={au.id}
                            className="flex items-center justify-between gap-2 rounded-[6px] bg-[var(--wash)] px-3 py-2"
                          >
                            <span className="truncate text-[var(--ink)]">{au.reason_he}</span>
                            <span
                              className={`shrink-0 font-medium ${
                                au.verdict === "approved" ? "text-[var(--good)]" : "text-[var(--bad)]"
                              }`}
                            >
                              {au.verdict === "approved" ? "אושר" : "נחסם"}
                            </span>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {detail && detail.recent_chunks.length === 0 && detail.recent_audits.length === 0 && (
                    <p className="text-[var(--muted)]">טרם נרשמה היסטוריית מקטעים או ביקורת לעמדה זו.</p>
                  )}
                </div>
              </details>
            </div>
          );
        })()}
      </DialogShell>
    </div>
  );
};
