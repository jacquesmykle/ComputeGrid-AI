import React, { useEffect, useMemo, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  ChevronLeft,
  ChevronsUpDown,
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
import type { NodeDetailResponse, NodeInfo } from "../types";
import { formatTimeLtr } from "../types";
import { nodeStatusMeta, shortStationDisplayName } from "../utils/hebrewFormat";
import { Button } from "./ui/Button";
import { DialogShell } from "./ui/DialogShell";
import { Ltr } from "./ui/Ltr";

interface EndpointMapProps {
  nodes: NodeInfo[];
  selectedNodeId: string | null;
  onSelectNode: (nodeId: string | null) => void;
  onFetchNodeDetail: (nodeId: string) => Promise<NodeDetailResponse>;
  onSimulateUserReturn: (nodeId: string) => Promise<any>;
  onSimulateNodeOffline: (nodeId: string) => Promise<any>;
  onSetNodePower: (nodeId: string, state: "sleep" | "wake" | "available") => Promise<any>;
  onSetNodeAvailable: (nodeId: string) => Promise<any>;
  topologyDisclosureHe?: string;
}

type FilterKey = "all" | "available" | "user_active" | "sleep" | "processing" | "offline";
type SortKey = "node_id" | "status" | "cpu_percent" | "cpu_cores" | "estimated_watts" | "efficiency_docs_per_wh";

export const EndpointMap: React.FC<EndpointMapProps> = ({
  nodes,
  selectedNodeId,
  onSelectNode,
  onFetchNodeDetail,
  onSimulateUserReturn,
  onSimulateNodeOffline,
  onSetNodePower,
  onSetNodeAvailable,
  topologyDisclosureHe,
}) => {
  const [filter, setFilter] = useState<FilterKey>("all");
  const [query, setQuery] = useState("");
  const [gridView, setGridView] = useState(false); // Reference defaults to aligned sortable table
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
  }, [selectedNodeId, nodes, detailRefreshTick, onFetchNodeDetail]);

  const detail = selectedNodeId && detailState.nodeId === selectedNodeId ? detailState.data : null;
  const loadingDetail = Boolean(selectedNodeId && detailState.nodeId !== selectedNodeId);

  const counts = useMemo(() => {
    const c = { all: nodes.length, available: 0, user_active: 0, sleep: 0, processing: 0, offline: 0 };
    for (const n of nodes) {
      const k = nodeStatusMeta(n.status).filterKey;
      c[k] += 1;
    }
    return c;
  }, [nodes]);

  const filteredNodes = useMemo(() => {
    const q = query.trim().toLowerCase();
    return nodes
      .filter((n) => {
        if (filter !== "all" && nodeStatusMeta(n.status).filterKey !== filter) return false;
        if (!q) return true;
        return (
          n.node_id.toLowerCase().includes(q) ||
          n.display_name_he.toLowerCase().includes(q) ||
          shortStationDisplayName(n.display_name_he).toLowerCase().includes(q)
        );
      })
      .sort((a, b) => {
        const dir = sortAsc ? 1 : -1;
        if (sortKey === "node_id") return a.node_id.localeCompare(b.node_id) * dir;
        if (sortKey === "status") return a.status.localeCompare(b.status) * dir;
        return ((a[sortKey] as number) - (b[sortKey] as number)) * dir;
      });
  }, [nodes, filter, query, sortKey, sortAsc]);

  const handleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortAsc((prev) => !prev);
    } else {
      setSortKey(key);
      setSortAsc(key === "node_id" || key === "status");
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
  const freeCores = nodes
    .filter((n) => n.status === "available")
    .reduce((sum, n) => sum + n.cpu_cores, 0);
  const lastUpdated = nodes.map((n) => n.updated_at).sort().slice(-1)[0] || null;

  const filterOptions: Array<{ key: FilterKey; label: string; count: number }> = [
    { key: "all", label: "הכול", count: counts.all },
    { key: "available", label: "זמינות", count: counts.available },
    { key: "user_active", label: "בשימוש", count: counts.user_active },
    { key: "sleep", label: "בשינה", count: counts.sleep },
    { key: "processing", label: "בעיבוד", count: counts.processing },
    ...(counts.offline > 0 ? [{ key: "offline" as FilterKey, label: "תקלה", count: counts.offline }] : []),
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
      {/* Page Heading */}
      <div className="cg-title-row">
        <div>
          <h1 className="cg-h1">עמדות</h1>
          <div className="cg-subtitle">
            <span>{connectedCount} עמדות מחוברות</span>
            <i className="cg-divdot" aria-hidden="true" />
            <span>{freeCores} ליבות פנויות</span>
            <i className="cg-divdot" aria-hidden="true" />
            <span>
              עודכן ב־<Ltr>{formatTimeLtr(lastUpdated)}</Ltr>
            </span>
          </div>
        </div>
      </div>

      {/* Main Workstations Panel */}
      <section className="cg-panel">
        <div className="cg-toolbox">
          <div className="cg-filters" role="group" aria-label="סינון לפי מצב עמדה">
            {filterOptions.map((opt) => (
              <button
                key={opt.key}
                type="button"
                onClick={() => setFilter(opt.key)}
                className={filter === opt.key ? "on" : ""}
              >
                <span>{opt.label}</span>
                <Ltr>{opt.count}</Ltr>
              </button>
            ))}
          </div>

          <div className="flex flex-wrap items-center gap-[10px]">
            <label className="cg-search">
              <Search className="h-[17px] w-[17px] shrink-0 text-[var(--soft)]" aria-hidden="true" />
              <input
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="חיפוש עמדה"
                aria-label="חיפוש עמדה"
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
              const sm = nodeStatusMeta(n.status);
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
                    {n.is_critical && (
                      <span className="inline-flex items-center gap-1 text-[13px] font-medium text-[var(--warn)]">
                        <ShieldCheck className="h-4 w-4" aria-hidden="true" />
                        קריטית
                      </span>
                    )}
                  </div>

                  <span className="cg-status text-[var(--ink)]">
                    <i className={`cg-dot ${sm.dotClass}`} aria-hidden="true" />
                    {sm.labelShort}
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
                    <button type="button" className="cg-sorter" onClick={() => handleSort("cpu_cores")}>
                      ליבות {renderSortIcon("cpu_cores")}
                    </button>
                  </th>
                  <th>
                    <Ltr>GPU</Ltr>
                  </th>
                  <th>
                    <button type="button" className="cg-sorter" onClick={() => handleSort("estimated_watts")}>
                      הספק {renderSortIcon("estimated_watts")}
                    </button>
                  </th>
                  <th>
                    <button
                      type="button"
                      className="cg-sorter"
                      onClick={() => handleSort("efficiency_docs_per_wh")}
                    >
                      <span>
                        יעילות (<Ltr>docs/Wh</Ltr>)
                      </span>
                      {renderSortIcon("efficiency_docs_per_wh")}
                    </button>
                  </th>
                  <th aria-label="פרטים" />
                </tr>
              </thead>
              <tbody>
                {filteredNodes.map((n) => {
                  const sm = nodeStatusMeta(n.status);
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
                          {n.is_critical && (
                            <span className="inline-flex items-center gap-[5px] text-[13px] font-medium text-[var(--warn)]">
                              <ShieldCheck className="h-4 w-4" aria-hidden="true" />
                              קריטית
                            </span>
                          )}
                        </div>
                      </td>
                      <td>
                        <span className="cg-status">
                          <i className={`cg-dot ${sm.dotClass}`} aria-hidden="true" />
                          {sm.labelShort}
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
                        <Ltr>{n.cpu_cores}</Ltr>
                      </td>
                      <td>
                        {n.gpu_profile ? (
                          <span>כן</span>
                        ) : (
                          <span className="text-[var(--muted)]">—</span>
                        )}
                      </td>
                      <td>
                        <Ltr>{watts} W</Ltr>
                      </td>
                      <td>
                        <Ltr>{Math.round(n.efficiency_docs_per_wh)}</Ltr>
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
            "סביבת הדגמה מקומית. העיבוד מתבצע בפועל. נתוני העמדות, ההספק והמעבר למצב שינה מבוססים על סימולציה."}
        </span>
      </footer>

      {/* Node Detail Modal (matching ComputeGrid-Reference.html 570px dialog) */}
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
        subtitle={selectedNode?.display_name_he}
      >
        {selectedNode && (() => {
          const sm = nodeStatusMeta(selectedNode.status);
          const watts = selectedNode.status === "offline" ? 0 : Math.round(selectedNode.estimated_watts);
          return (
            <div className="px-[24px] py-[18px]">
              <div className="[&_.cg-pair]:py-[9px]">
                <div className="cg-pair">
                  <span>מצב נוכחי</span>
                  <span className="cg-status font-medium">
                    <i className={`cg-dot ${sm.dotClass}`} aria-hidden="true" />
                    {sm.labelFull}
                  </span>
                </div>
                <div className="cg-pair">
                  <span>ניצול מעבד</span>
                  <Ltr>{Math.round(selectedNode.cpu_percent)}%</Ltr>
                </div>
                <div className="cg-pair">
                  <span>זיכרון RAM</span>
                  <Ltr>
                    {selectedNode.ram_gb} GB · {Math.round(selectedNode.ram_percent)}%
                  </Ltr>
                </div>
                <div className="cg-pair">
                  <span>ליבות מעבד</span>
                  <Ltr>{selectedNode.cpu_cores}</Ltr>
                </div>
                <div className="cg-pair">
                  <span>כרטיס גרפי</span>
                  <span>{selectedNode.gpu_profile ? <Ltr>{selectedNode.gpu_profile}</Ltr> : "—"}</span>
                </div>
                <div className="cg-pair">
                  <span>הספק נוכחי</span>
                  <Ltr>{watts} W</Ltr>
                </div>
                <div className="cg-pair">
                  <span>יעילות אנרגטית</span>
                  <Ltr>{Math.round(selectedNode.efficiency_docs_per_wh)} docs/Wh</Ltr>
                </div>
                <div className="cg-pair">
                  <span>מסמכים שעובדו</span>
                  <Ltr>{selectedNode.total_docs_processed}</Ltr>
                </div>
              </div>

              {selectedNode.is_critical && (
                <div className="mt-4 flex items-center gap-2.5 rounded-[8px] border border-[var(--line)] bg-[var(--wash)] px-3.5 py-2.5 text-[14px] text-[var(--warn)]">
                  <ShieldCheck className="h-[18px] w-[18px] shrink-0" aria-hidden="true" />
                  <span>עמדה קריטית המוגנת ממדיניות שינה ועיבוד עומס גבוה.</span>
                </div>
              )}

              {/* Direct Operational Controls */}
              <div className="mt-5 border-t border-[var(--rule)] pt-4">
                <div className="mb-3 text-[13px] font-medium text-[var(--muted)]">
                  פעולות ובדיקות מדיניות לעמדה
                </div>
                <div className="flex flex-wrap gap-2">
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
                    loading={busyAction === "sleep"}
                    disabled={busyAction !== null}
                    icon={selectedNode.status === "sleep" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
                    onClick={() =>
                      runNodeAction("sleep", () =>
                        onSetNodePower(
                          selectedNode.node_id,
                          selectedNode.status === "sleep" ? "wake" : "sleep"
                        )
                      )
                    }
                  >
                    {selectedNode.status === "sleep" ? "הער עמדה" : "העבר לשינה [סימולציה]"}
                  </Button>

                  {selectedNode.status !== "available" && (
                    <Button
                      variant="secondary"
                      size="sm"
                      loading={busyAction === "avail"}
                      disabled={busyAction !== null}
                      icon={<Power className="h-4 w-4" />}
                      onClick={() => runNodeAction("avail", () => onSetNodeAvailable(selectedNode.node_id))}
                    >
                      החזר לזמינות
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
                    הדמיית תקלה
                  </Button>
                </div>
              </div>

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
