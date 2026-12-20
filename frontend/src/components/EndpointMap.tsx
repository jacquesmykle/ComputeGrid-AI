import React, { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowUpDown,
  Cpu,
  HardDrive,
  LayoutGrid,
  Moon,
  Power,
  Search,
  Shield,
  Sun,
  Table2,
  Thermometer,
  UserCheck,
  Zap,
} from "lucide-react";
import {
  STATUS_META,
  formatTimeLtr,
  type NodeDetailResponse,
  type NodeInfo,
  type NodeStatus,
} from "../types";
import { Badge, StatusBadge } from "./ui/Badge";
import { Button } from "./ui/Button";
import { DialogShell } from "./ui/DialogShell";
import { EmptyState } from "./ui/EmptyState";
import { Ltr } from "./ui/Ltr";

interface EndpointMapProps {
  nodes: NodeInfo[];
  selectedNodeId: string | null;
  onSelectNode: (nodeId: string | null) => void;
  onFetchNodeDetail: (nodeId: string) => Promise<NodeDetailResponse>;
  onSimulateUserReturn: (nodeId: string) => Promise<any>;
  onSimulateNodeOffline: (nodeId: string) => Promise<any>;
  onSetNodePower: (nodeId: string, target: "sleep" | "wake") => Promise<any>;
  onSetNodeAvailable: (nodeId: string) => Promise<any>;
}

type StatusFilter = "all" | NodeStatus;
type SortKey = "node_id" | "cpu_percent" | "estimated_watts" | "efficiency_docs_per_wh" | "total_docs_processed";

const FILTER_OPTIONS: Array<{ id: StatusFilter; label: string; color?: string }> = [
  { id: "all", label: "הכל" },
  { id: "processing", label: "מבצעת עיבוד", color: "#3B82F6" },
  { id: "available", label: "זמינה", color: "#10B981" },
  { id: "user_active", label: "בשימוש משתמש", color: "#F59E0B" },
  { id: "sleep", label: "שינה [סימולציה]", color: "#64748B" },
  { id: "offline", label: "תקלה", color: "#EF4444" },
];

export const EndpointMap: React.FC<EndpointMapProps> = ({
  nodes,
  selectedNodeId,
  onSelectNode,
  onFetchNodeDetail,
  onSimulateUserReturn,
  onSimulateNodeOffline,
  onSetNodePower,
  onSetNodeAvailable,
}) => {
  const [detail, setDetail] = useState<NodeDetailResponse | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [search, setSearch] = useState("");
  const [viewMode, setViewMode] = useState<"grid" | "table">("grid");
  const [sortKey, setSortKey] = useState<SortKey>("node_id");
  const [sortAsc, setSortAsc] = useState(true);

  const selectedNode = nodes.find((n) => n.node_id === selectedNodeId) || null;

  useEffect(() => {
    if (!selectedNodeId) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    onFetchNodeDetail(selectedNodeId)
      .then((d) => {
        if (!cancelled) setDetail(d);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [selectedNodeId, nodes, onFetchNodeDetail]);

  const filteredNodes = useMemo(() => {
    const q = search.trim().toLowerCase();
    const list = nodes.filter((n) => {
      if (statusFilter !== "all") {
        if (statusFilter === "offline") {
          if (n.status !== "offline" && n.status !== "error") return false;
        } else if (n.status !== statusFilter) {
          return false;
        }
      }
      if (!q) return true;
      return (
        n.node_id.toLowerCase().includes(q) ||
        n.display_name_he.toLowerCase().includes(q) ||
        n.efficiency_tier.toLowerCase().includes(q)
      );
    });

    return [...list].sort((a, b) => {
      const av = a[sortKey];
      const bv = b[sortKey];
      const cmp =
        typeof av === "string" && typeof bv === "string"
          ? av.localeCompare(bv)
          : Number(av) - Number(bv);
      return sortAsc ? cmp : -cmp;
    });
  }, [nodes, statusFilter, search, sortKey, sortAsc]);

  const toggleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortAsc((v) => !v);
    } else {
      setSortKey(key);
      setSortAsc(key === "node_id");
    }
  };

  const runAction = async (key: string, fn: () => Promise<any>) => {
    setBusyAction(key);
    try {
      await fn();
      if (selectedNodeId) {
        const refreshed = await onFetchNodeDetail(selectedNodeId);
        setDetail(refreshed);
      }
    } finally {
      setBusyAction(null);
    }
  };

  const countFor = (id: StatusFilter) => {
    if (id === "all") return nodes.length;
    if (id === "offline") return nodes.filter((n) => n.status === "offline" || n.status === "error").length;
    return nodes.filter((n) => n.status === id).length;
  };

  return (
    <div className="space-y-4">
      {/* Filter, Search & View-Switcher Toolbar */}
      <div className="panel flex flex-wrap items-center justify-between gap-3 px-4 py-3">
        <div className="flex flex-wrap items-center gap-1.5">
          {FILTER_OPTIONS.map((opt) => {
            const active = statusFilter === opt.id;
            const count = countFor(opt.id);
            return (
              <button
                key={opt.id}
                type="button"
                onClick={() => setStatusFilter(opt.id)}
                className={`inline-flex cursor-pointer items-center gap-1.5 rounded-[7px] border px-2.5 py-1 text-xs font-medium transition-colors ${
                  active
                    ? "border-[var(--border-strong)] bg-elevated text-ink-primary"
                    : "border-transparent text-ink-secondary hover:bg-canvas hover:text-ink-primary"
                }`}
              >
                {opt.color && (
                  <span
                    className="h-2 w-2 rounded-full"
                    style={{ backgroundColor: opt.color }}
                    aria-hidden="true"
                  />
                )}
                <span>{opt.label}</span>
                <Ltr mono className="text-[11px] text-ink-muted">
                  {count}
                </Ltr>
              </button>
            );
          })}
        </div>

        <div className="flex items-center gap-2">
          <div className="relative">
            <Search
              className="pointer-events-none absolute top-1/2 start-2.5 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted"
              aria-hidden="true"
            />
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="חיפוש עמדה (WS-01...)"
              aria-label="חיפוש עמדה לפי מזהה או שם"
              className="h-8 w-48 rounded-[7px] border border-[var(--border-default)] bg-canvas pe-3 ps-8 text-xs text-ink-primary placeholder-ink-faint focus:border-[#3B82F6] focus:outline-none"
            />
          </div>

          <div
            className="inline-flex rounded-[7px] border border-[var(--border-default)] bg-canvas p-0.5"
            role="group"
            aria-label="מצב תצוגה"
          >
            <button
              type="button"
              onClick={() => setViewMode("grid")}
              aria-pressed={viewMode === "grid"}
              className={`inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-[5px] px-2.5 text-xs font-medium transition-colors ${
                viewMode === "grid"
                  ? "bg-elevated text-ink-primary"
                  : "text-ink-muted hover:text-ink-primary"
              }`}
            >
              <LayoutGrid className="h-3.5 w-3.5" aria-hidden="true" />
              כרטיסים
            </button>
            <button
              type="button"
              onClick={() => setViewMode("table")}
              aria-pressed={viewMode === "table"}
              className={`inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-[5px] px-2.5 text-xs font-medium transition-colors ${
                viewMode === "table"
                  ? "bg-elevated text-ink-primary"
                  : "text-ink-muted hover:text-ink-primary"
              }`}
            >
              <Table2 className="h-3.5 w-3.5" aria-hidden="true" />
              טבלה
            </button>
          </div>
        </div>
      </div>

      {/* Empty Filter Match */}
      {filteredNodes.length === 0 ? (
        <EmptyState
          icon={<Search className="h-4 w-4" />}
          title="לא נמצאו עמדות תואמות לסינון"
          description="נקה את שדה החיפוש או החזר את הסינון ל'הכל' כדי לראות את כל 10 תחנות העבודה באשכול."
          action={
            <Button
              variant="secondary"
              size="xs"
              onClick={() => {
                setStatusFilter("all");
                setSearch("");
              }}
            >
              איפוס סינון
            </Button>
          }
        />
      ) : viewMode === "grid" ? (
        /* Refined 10-Node Carbon Grid (No full-card neon washes) */
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
          {filteredNodes.map((node) => {
            const meta = STATUS_META[node.status] || STATUS_META.available;
            const isSelected = node.node_id === selectedNodeId;
            return (
              <button
                key={node.node_id}
                type="button"
                onClick={() => onSelectNode(node.node_id)}
                className={`group flex cursor-pointer flex-col rounded-[10px] border bg-surface p-4 text-start transition-colors duration-150 hover:border-[var(--border-strong)] hover:bg-elevated ${
                  isSelected
                    ? "border-[#3B82F6] ring-1 ring-[#3B82F6]/40"
                    : "border-[var(--border-subtle)]"
                }`}
              >
                {/* Header */}
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <Ltr mono className="text-[13px] font-semibold text-ink-primary">
                        {node.node_id}
                      </Ltr>
                      {node.is_critical && (
                        <Badge tone="warning">
                          <Shield className="me-1 inline h-3 w-3" aria-hidden="true" />
                          קריטית
                        </Badge>
                      )}
                    </div>
                    <div className="mt-0.5 truncate text-xs text-ink-secondary">
                      {node.display_name_he}
                    </div>
                  </div>
                  <span
                    className={`mt-1 h-2.5 w-2.5 shrink-0 rounded-full ${
                      node.status === "processing" ? "animate-pulse" : ""
                    }`}
                    style={{ backgroundColor: meta.hex }}
                    aria-hidden="true"
                  />
                </div>

                {/* Status & GPU */}
                <div className="mt-3 flex flex-wrap items-center gap-1.5">
                  <StatusBadge
                    status={node.status}
                    simulatedSleep={node.power_mode_simulated}
                    compact
                  />
                  {node.gpu_profile && <Badge tone="neutral">GPU</Badge>}
                </div>

                {/* Telemetry */}
                <div className="mt-4 space-y-2.5 text-xs">
                  <div>
                    <div className="flex items-center justify-between text-[11px]">
                      <span className="text-ink-muted">מעבד</span>
                      <Ltr mono className="text-ink-secondary">
                        {Math.round(node.cpu_percent)}% · {node.cpu_cores}c
                      </Ltr>
                    </div>
                    <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-subtle">
                      <div
                        className="h-full rounded-full transition-[width] duration-300"
                        style={{
                          width: `${Math.min(100, node.cpu_percent)}%`,
                          backgroundColor: meta.hex,
                        }}
                      />
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-2 border-t border-[var(--border-subtle)] pt-2.5 text-[11px]">
                    <div>
                      <span className="block text-ink-muted">הספק חי</span>
                      <Ltr mono className="mt-0.5 font-semibold text-ink-primary">
                        {Math.round(node.estimated_watts)}W
                      </Ltr>
                    </div>
                    <div className="text-end">
                      <span className="block text-ink-muted">יעילות</span>
                      <Ltr mono className="mt-0.5 font-semibold text-[#34D399]">
                        {Math.round(node.efficiency_docs_per_wh)} d/Wh
                      </Ltr>
                    </div>
                  </div>
                </div>

                {/* Active Chunk / Processed Docs Footer */}
                <div className="mt-3 flex items-center justify-between border-t border-[var(--border-subtle)] pt-2.5 text-[11px] text-ink-muted">
                  {node.active_chunk_id ? (
                    <>
                      <span>מקטע פעיל</span>
                      <Ltr mono className="text-[#93C5FD]">
                        {node.active_chunk_id}
                      </Ltr>
                    </>
                  ) : (
                    <>
                      <span>מסמכים שעובדו</span>
                      <Ltr mono className="text-ink-secondary">
                        {node.total_docs_processed}
                      </Ltr>
                    </>
                  )}
                </div>
              </button>
            );
          })}
        </div>
      ) : (
        /* High-Density Datadog-Style Sortable Telemetry Table */
        <div className="panel overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-start text-xs">
              <thead className="border-b border-[var(--border-subtle)] bg-canvas/80 text-[11px] font-medium text-ink-muted">
                <tr>
                  <th className="px-4 py-2.5 text-start" aria-sort={sortKey === "node_id" ? (sortAsc ? "ascending" : "descending") : "none"}>
                    <button
                      type="button"
                      onClick={() => toggleSort("node_id")}
                      className="inline-flex cursor-pointer items-center gap-1 hover:text-ink-primary"
                    >
                      עמדה
                      <ArrowUpDown className="h-3 w-3" />
                    </button>
                  </th>
                  <th className="px-4 py-2.5 text-start">מצב</th>
                  <th className="px-4 py-2.5 text-start">חומרה</th>
                  <th className="px-4 py-2.5 text-center" aria-sort={sortKey === "cpu_percent" ? (sortAsc ? "ascending" : "descending") : "none"}>
                    <button
                      type="button"
                      onClick={() => toggleSort("cpu_percent")}
                      className="inline-flex cursor-pointer items-center gap-1 hover:text-ink-primary"
                    >
                      CPU
                      <ArrowUpDown className="h-3 w-3" />
                    </button>
                  </th>
                  <th className="px-4 py-2.5 text-center">RAM</th>
                  <th className="px-4 py-2.5 text-center" aria-sort={sortKey === "estimated_watts" ? (sortAsc ? "ascending" : "descending") : "none"}>
                    <button
                      type="button"
                      onClick={() => toggleSort("estimated_watts")}
                      className="inline-flex cursor-pointer items-center gap-1 hover:text-ink-primary"
                    >
                      הספק
                      <ArrowUpDown className="h-3 w-3" />
                    </button>
                  </th>
                  <th className="px-4 py-2.5 text-center" aria-sort={sortKey === "efficiency_docs_per_wh" ? (sortAsc ? "ascending" : "descending") : "none"}>
                    <button
                      type="button"
                      onClick={() => toggleSort("efficiency_docs_per_wh")}
                      className="inline-flex cursor-pointer items-center gap-1 hover:text-ink-primary"
                    >
                      יעילות (docs/Wh)
                      <ArrowUpDown className="h-3 w-3" />
                    </button>
                  </th>
                  <th className="px-4 py-2.5 text-center" aria-sort={sortKey === "total_docs_processed" ? (sortAsc ? "ascending" : "descending") : "none"}>
                    <button
                      type="button"
                      onClick={() => toggleSort("total_docs_processed")}
                      className="inline-flex cursor-pointer items-center gap-1 hover:text-ink-primary"
                    >
                      מסמכים
                      <ArrowUpDown className="h-3 w-3" />
                    </button>
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {filteredNodes.map((node) => (
                  <tr
                    key={node.node_id}
                    onClick={() => onSelectNode(node.node_id)}
                    className="cursor-pointer transition-colors hover:bg-elevated"
                  >
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-2">
                        <Ltr mono className="font-semibold text-ink-primary">
                          {node.node_id}
                        </Ltr>
                        <span className="text-ink-secondary">{node.display_name_he}</span>
                        {node.is_critical && (
                          <Shield className="h-3.5 w-3.5 text-[#F59E0B]" aria-label="קריטית" />
                        )}
                      </div>
                    </td>
                    <td className="px-4 py-3">
                      <StatusBadge
                        status={node.status}
                        simulatedSleep={node.power_mode_simulated}
                      />
                    </td>
                    <td className="px-4 py-3 text-ink-secondary">
                      <Ltr mono>
                        {node.cpu_cores}c / {node.ram_gb}GB
                      </Ltr>
                      {node.gpu_profile && (
                        <span className="ms-1.5 text-[10px] text-ink-muted">· GPU</span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-center">
                      <Ltr mono className="text-ink-primary">
                        {Math.round(node.cpu_percent)}%
                      </Ltr>
                    </td>
                    <td className="px-4 py-3 text-center">
                      <Ltr mono className="text-ink-secondary">
                        {Math.round(node.ram_percent)}%
                      </Ltr>
                    </td>
                    <td className="px-4 py-3 text-center">
                      <Ltr mono className="font-medium text-ink-primary">
                        {Math.round(node.estimated_watts)}W
                      </Ltr>
                    </td>
                    <td className="px-4 py-3 text-center">
                      <Ltr mono className="font-semibold text-[#34D399]">
                        {Math.round(node.efficiency_docs_per_wh)}
                      </Ltr>
                    </td>
                    <td className="px-4 py-3 text-center">
                      <Ltr mono className="text-ink-primary">
                        {node.total_docs_processed}
                      </Ltr>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Accessible RTL Slide-Over Node Drawer */}
      <DialogShell
        open={selectedNode !== null}
        onClose={() => onSelectNode(null)}
        variant="drawer"
        title={
          selectedNode ? (
            <div className="flex items-center gap-2">
              <Ltr mono className="text-base font-bold text-ink-primary">
                {selectedNode.node_id}
              </Ltr>
              <StatusBadge
                status={selectedNode.status}
                simulatedSleep={selectedNode.power_mode_simulated}
                compact
              />
              {selectedNode.is_critical && (
                <Badge tone="warning">
                  <Shield className="me-1 inline h-3 w-3" />
                  עמדה קריטית מוגנת
                </Badge>
              )}
            </div>
          ) : null
        }
        subtitle={selectedNode?.display_name_he}
      >
        {selectedNode && (
          <div className="space-y-5 p-5">
            {/* Hardware Spec Hairline Grid */}
            <div className="grid grid-cols-2 divide-x divide-y divide-x-reverse divide-[var(--border-subtle)] overflow-hidden rounded-[9px] border border-[var(--border-subtle)] bg-canvas text-xs">
              <div className="p-3">
                <div className="flex items-center gap-1.5 text-[11px] text-ink-muted">
                  <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
                  מעבד וזיכרון
                </div>
                <Ltr mono className="mt-1 font-semibold text-ink-primary">
                  {selectedNode.cpu_cores} vCPU · {selectedNode.ram_gb} GB
                </Ltr>
              </div>
              <div className="p-3">
                <div className="flex items-center gap-1.5 text-[11px] text-ink-muted">
                  <Zap className="h-3.5 w-3.5" aria-hidden="true" />
                  פרופיל הספק
                </div>
                <Ltr mono className="mt-1 font-semibold text-ink-primary">
                  {selectedNode.idle_watts}/{selectedNode.load_watts}/{selectedNode.sleep_watts}W
                </Ltr>
              </div>
              <div className="p-3">
                <div className="flex items-center gap-1.5 text-[11px] text-ink-muted">
                  <Thermometer className="h-3.5 w-3.5" aria-hidden="true" />
                  טמפרטורה ו-CPU
                </div>
                <Ltr mono className="mt-1 font-semibold text-ink-primary">
                  {selectedNode.temperature_c.toFixed(1)}°C · {Math.round(selectedNode.cpu_percent)}%
                </Ltr>
              </div>
              <div className="p-3">
                <div className="flex items-center gap-1.5 text-[11px] text-ink-muted">
                  <HardDrive className="h-3.5 w-3.5" aria-hidden="true" />
                  דירוג יעילות
                </div>
                <Ltr mono className="mt-1 font-semibold text-[#34D399]">
                  {Math.round(selectedNode.efficiency_docs_per_wh)} docs/Wh
                </Ltr>
              </div>
            </div>

            {selectedNode.gpu_profile && (
              <div className="rounded-[8px] border border-[var(--border-default)] bg-elevated px-3 py-2 text-xs text-ink-secondary">
                פרופיל מאיץ: <Ltr mono className="text-ink-primary">{selectedNode.gpu_profile}</Ltr>
              </div>
            )}

            {/* Direct Per-Node Actions */}
            <div className="space-y-2">
              <h4 className="text-xs font-semibold text-ink-secondary">פקודות הדגמה ישירות לעמדה</h4>
              <div className="grid grid-cols-2 gap-2">
                <Button
                  variant="secondary"
                  size="sm"
                  loading={busyAction === "user"}
                  disabled={busyAction !== null}
                  onClick={() => runAction("user", () => onSimulateUserReturn(selectedNode.node_id))}
                  icon={<UserCheck className="h-3.5 w-3.5 text-[#F59E0B]" />}
                >
                  הזרק חזרת משתמש
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  loading={busyAction === "offline"}
                  disabled={busyAction !== null}
                  onClick={() => runAction("offline", () => onSimulateNodeOffline(selectedNode.node_id))}
                  icon={<AlertTriangle className="h-3.5 w-3.5 text-[#EF4444]" />}
                >
                  הזרק נפילת עמדה
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  loading={busyAction === "sleep"}
                  disabled={busyAction !== null}
                  onClick={() => runAction("sleep", () => onSetNodePower(selectedNode.node_id, "sleep"))}
                  icon={<Moon className="h-3.5 w-3.5 text-[#94A3B8]" />}
                >
                  העבר לשינה [סימולציה]
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  loading={busyAction === "wake"}
                  disabled={busyAction !== null}
                  onClick={() =>
                    runAction("wake", () =>
                      selectedNode.status === "sleep"
                        ? onSetNodePower(selectedNode.node_id, "wake")
                        : onSetNodeAvailable(selectedNode.node_id)
                    )
                  }
                  icon={
                    selectedNode.status === "sleep" ? (
                      <Sun className="h-3.5 w-3.5 text-[#10B981]" />
                    ) : (
                      <Power className="h-3.5 w-3.5 text-[#10B981]" />
                    )
                  }
                >
                  {selectedNode.status === "sleep" ? "הער עמדה" : "החזר לזמינות"}
                </Button>
              </div>
            </div>

            {/* Recent ONNX Chunks */}
            <div className="space-y-2">
              <h4 className="text-xs font-semibold text-ink-secondary">
                מקטעי ONNX אחרונים שעובדו בעמדה
              </h4>
              {!detail || detail.recent_chunks.length === 0 ? (
                <p className="rounded-[8px] border border-[var(--border-subtle)] bg-canvas px-3 py-3 text-xs text-ink-muted">
                  טרם הוקצו מקטעי עיבוד לעמדה זו.
                </p>
              ) : (
                <div className="divide-y divide-[var(--border-subtle)] rounded-[8px] border border-[var(--border-subtle)] bg-canvas">
                  {detail.recent_chunks.slice(0, 6).map((c) => (
                    <div
                      key={c.id}
                      className="flex items-center justify-between gap-2 px-3 py-2 text-xs"
                    >
                      <Ltr mono className="text-ink-primary">
                        {c.id}
                      </Ltr>
                      <span className="text-ink-muted">
                        <Ltr mono>{c.doc_count}</Ltr> מסמכים · <Ltr mono>{c.embedding_dim}d</Ltr>
                      </span>
                      <Ltr mono className="text-[#34D399]">
                        {c.processing_time_ms ? `${Math.round(c.processing_time_ms)}ms` : c.status}
                      </Ltr>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Node Policy Audit Trail */}
            <div className="space-y-2">
              <h4 className="text-xs font-semibold text-ink-secondary">
                היסטוריית בדיקות מדיניות לעמדה
              </h4>
              {!detail || detail.recent_audits.length === 0 ? (
                <p className="rounded-[8px] border border-[var(--border-subtle)] bg-canvas px-3 py-3 text-xs text-ink-muted">
                  אין רשומות מדיניות לעמדה זו.
                </p>
              ) : (
                <div className="divide-y divide-[var(--border-subtle)] rounded-[8px] border border-[var(--border-subtle)] bg-canvas">
                  {detail.recent_audits.slice(0, 8).map((a) => (
                    <div key={a.id} className="space-y-1 px-3 py-2.5 text-xs">
                      <div className="flex items-center justify-between gap-2">
                        <Badge tone={a.verdict === "approved" ? "success" : "danger"}>
                          {a.verdict === "approved" ? "אושר" : "נחסם"} · {a.action}
                        </Badge>
                        <Ltr mono className="text-[10px] text-ink-faint">
                          {formatTimeLtr(a.timestamp)}
                        </Ltr>
                      </div>
                      <p className="text-[11px] leading-relaxed text-ink-secondary">{a.reason_he}</p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}
      </DialogShell>
    </div>
  );
};
