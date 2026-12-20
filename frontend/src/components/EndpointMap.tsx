import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  Cpu,
  HardDrive,
  Moon,
  Power,
  Shield,
  Sun,
  Thermometer,
  UserCheck,
  X,
  Zap,
} from "lucide-react";
import {
  STATUS_META,
  formatTimeLtr,
  type NodeDetailResponse,
  type NodeInfo,
  type NodeStatus,
} from "../types";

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

const LEGEND_ORDER: NodeStatus[] = ["processing", "available", "user_active", "sleep", "offline"];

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

  return (
    <div className="space-y-5">
      {/* Legend Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/80 px-4 py-3">
        <div>
          <h2 className="text-base font-semibold text-slate-100">מפת עמדות קצה חיה (10 תחנות עבודה)</h2>
          <p className="text-xs text-slate-400">
            לחץ על כל עמדה לפתיחת מגירת פרטים, היסטוריית מקטעים ופעולות הדגמה ישירות.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3 text-xs">
          {LEGEND_ORDER.map((st) => {
            const meta = STATUS_META[st];
            const count = nodes.filter((n) => n.status === st).length;
            return (
              <div key={st} className="inline-flex items-center gap-1.5 text-slate-300">
                <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: meta.dotStyle }} />
                <span>{meta.labelHe}</span>
                <span className="font-mono text-slate-500" dir="ltr">
                  ({count})
                </span>
              </div>
            );
          })}
        </div>
      </div>

      {/* 10-Node Grid */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
        {nodes.map((node) => {
          const meta = STATUS_META[node.status] || STATUS_META.available;
          const isSelected = node.node_id === selectedNodeId;
          return (
            <div
              key={node.node_id}
              onClick={() => onSelectNode(node.node_id)}
              role="button"
              tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") onSelectNode(node.node_id);
              }}
              className={`group relative cursor-pointer rounded-xl border p-4 transition-all hover:-translate-y-0.5 ${
                meta.bgClass
              } ${meta.borderClass} ${isSelected ? "ring-2 ring-blue-400" : ""}`}
            >
              {/* Top Row: ID + Status Dot + Critical Shield */}
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-sm font-bold text-slate-50" dir="ltr">
                      {node.node_id}
                    </span>
                    {node.is_critical && (
                      <span
                        title="עמדה קריטית מוגנת מדיניות"
                        className="inline-flex items-center gap-1 rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300"
                      >
                        <Shield className="h-3 w-3" />
                        קריטית
                      </span>
                    )}
                  </div>
                  <div className="mt-0.5 text-xs font-medium text-slate-200">{node.display_name_he}</div>
                </div>
                <span
                  className={`mt-1 h-3 w-3 shrink-0 rounded-full ${
                    node.status === "processing" ? "animate-pulse" : ""
                  }`}
                  style={{ backgroundColor: meta.dotStyle }}
                />
              </div>

              {/* Status Badge */}
              <div className="mt-3 flex flex-wrap items-center gap-1.5">
                <span
                  className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-semibold ${meta.borderClass} ${meta.textClass} bg-slate-950/60`}
                >
                  {node.status === "sleep" && node.power_mode_simulated
                    ? "מצב שינה [סימולציה]"
                    : meta.labelHe}
                </span>
                {node.gpu_profile && (
                  <span className="rounded bg-indigo-500/20 px-1.5 py-0.5 font-mono text-[10px] text-indigo-200" dir="ltr">
                    GPU
                  </span>
                )}
              </div>

              {/* Telemetry Bars */}
              <div className="mt-4 space-y-2 text-[11px]">
                <div>
                  <div className="flex justify-between text-slate-300">
                    <span>CPU</span>
                    <span className="font-mono" dir="ltr">
                      {node.cpu_percent.toFixed(0)}% ({node.cpu_cores}c)
                    </span>
                  </div>
                  <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-slate-950/70">
                    <div
                      className="h-full rounded-full transition-all duration-300"
                      style={{
                        width: `${Math.min(100, node.cpu_percent)}%`,
                        backgroundColor: meta.dotStyle,
                      }}
                    />
                  </div>
                </div>
                <div className="flex items-center justify-between text-slate-300">
                  <span className="flex items-center gap-1">
                    <Zap className="h-3 w-3 text-amber-400" />
                    הספק
                  </span>
                  <span className="font-mono font-semibold text-slate-100" dir="ltr">
                    {node.estimated_watts.toFixed(0)}W
                  </span>
                </div>
                <div className="flex items-center justify-between text-slate-400">
                  <span>יעילות אנרגטית</span>
                  <span className="font-mono text-emerald-300" dir="ltr">
                    {node.efficiency_docs_per_wh.toFixed(0)} docs/Wh
                  </span>
                </div>
              </div>

              {/* Active Chunk Footer */}
              <div className="mt-3 border-t border-slate-800/70 pt-2 text-[11px] text-slate-400">
                {node.active_chunk_id ? (
                  <div className="flex items-center justify-between">
                    <span>מקטע פעיל:</span>
                    <span className="font-mono text-blue-300" dir="ltr">
                      {node.active_chunk_id}
                    </span>
                  </div>
                ) : (
                  <div className="flex items-center justify-between">
                    <span>מסמכים שעובדו:</span>
                    <span className="font-mono text-slate-200" dir="ltr">
                      {node.total_docs_processed}
                    </span>
                  </div>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {/* RTL Slide-Over Node Drawer */}
      {selectedNode && (
        <div className="fixed inset-0 z-50 flex justify-end bg-black/60 backdrop-blur-xs">
          <div className="flex h-full w-full max-w-md flex-col border-s border-slate-800 bg-slate-950 shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
              <div>
                <div className="flex items-center gap-2">
                  <span className="font-mono text-lg font-bold text-slate-50" dir="ltr">
                    {selectedNode.node_id}
                  </span>
                  {selectedNode.is_critical && (
                    <span className="inline-flex items-center gap-1 rounded bg-amber-500/20 px-2 py-0.5 text-xs font-semibold text-amber-300">
                      <Shield className="h-3.5 w-3.5" />
                      עמדה קריטית מוגנת
                    </span>
                  )}
                </div>
                <p className="text-xs text-slate-400">{selectedNode.display_name_he}</p>
              </div>
              <button
                type="button"
                onClick={() => onSelectNode(null)}
                className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            <div className="flex-1 space-y-5 overflow-y-auto p-5">
              {/* Status & Hardware Specs */}
              <div className="grid grid-cols-2 gap-3 text-xs">
                <div className="rounded-lg border border-slate-800 bg-slate-900 p-3">
                  <div className="flex items-center gap-1.5 text-slate-400">
                    <Cpu className="h-3.5 w-3.5" />
                    מעבד וזיכרון
                  </div>
                  <div className="mt-1 font-mono text-sm font-semibold text-slate-100" dir="ltr">
                    {selectedNode.cpu_cores} vCPU / {selectedNode.ram_gb} GB RAM
                  </div>
                </div>
                <div className="rounded-lg border border-slate-800 bg-slate-900 p-3">
                  <div className="flex items-center gap-1.5 text-slate-400">
                    <Zap className="h-3.5 w-3.5 text-amber-400" />
                    פרופיל הספק
                  </div>
                  <div className="mt-1 font-mono text-sm font-semibold text-slate-100" dir="ltr">
                    {selectedNode.idle_watts}W / {selectedNode.load_watts}W / {selectedNode.sleep_watts}W
                  </div>
                </div>
                <div className="rounded-lg border border-slate-800 bg-slate-900 p-3">
                  <div className="flex items-center gap-1.5 text-slate-400">
                    <Thermometer className="h-3.5 w-3.5 text-rose-400" />
                    טמפרטורה וניצולת
                  </div>
                  <div className="mt-1 font-mono text-sm font-semibold text-slate-100" dir="ltr">
                    {selectedNode.temperature_c.toFixed(1)}°C | {selectedNode.cpu_percent.toFixed(0)}% CPU
                  </div>
                </div>
                <div className="rounded-lg border border-slate-800 bg-slate-900 p-3">
                  <div className="flex items-center gap-1.5 text-slate-400">
                    <HardDrive className="h-3.5 w-3.5 text-emerald-400" />
                    דירוג יעילות
                  </div>
                  <div className="mt-1 font-mono text-sm font-semibold text-emerald-300" dir="ltr">
                    {selectedNode.efficiency_docs_per_wh.toFixed(0)} docs/Wh
                  </div>
                </div>
              </div>

              {selectedNode.gpu_profile && (
                <div className="rounded-lg border border-indigo-500/30 bg-indigo-500/10 px-3 py-2 text-xs text-indigo-200">
                  פרופיל מאיץ: <span dir="ltr">{selectedNode.gpu_profile}</span>
                </div>
              )}

              {/* Direct Per-Node Demo Controls */}
              <div className="space-y-2">
                <h4 className="text-xs font-semibold text-slate-300">פקודות הדגמה ישירות לעמדה</h4>
                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    disabled={busyAction !== null}
                    onClick={() => runAction("user", () => onSimulateUserReturn(selectedNode.node_id))}
                    className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs font-medium text-amber-300 hover:bg-amber-500/20"
                  >
                    <UserCheck className="h-3.5 w-3.5" />
                    הזרק חזרת משתמש
                  </button>
                  <button
                    type="button"
                    disabled={busyAction !== null}
                    onClick={() => runAction("offline", () => onSimulateNodeOffline(selectedNode.node_id))}
                    className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs font-medium text-red-300 hover:bg-red-500/20"
                  >
                    <AlertTriangle className="h-3.5 w-3.5" />
                    הזרק נפילת עמדה
                  </button>
                  <button
                    type="button"
                    disabled={busyAction !== null}
                    onClick={() => runAction("sleep", () => onSetNodePower(selectedNode.node_id, "sleep"))}
                    className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700"
                  >
                    <Moon className="h-3.5 w-3.5" />
                    העבר לשינה [סימולציה]
                  </button>
                  <button
                    type="button"
                    disabled={busyAction !== null}
                    onClick={() =>
                      runAction("wake", () =>
                        selectedNode.status === "sleep"
                          ? onSetNodePower(selectedNode.node_id, "wake")
                          : onSetNodeAvailable(selectedNode.node_id)
                      )
                    }
                    className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-xs font-medium text-emerald-300 hover:bg-emerald-500/20"
                  >
                    {selectedNode.status === "sleep" ? (
                      <>
                        <Sun className="h-3.5 w-3.5" />
                        הער עמדה
                      </>
                    ) : (
                      <>
                        <Power className="h-3.5 w-3.5" />
                        החזר לזמינות
                      </>
                    )}
                  </button>
                </div>
              </div>

              {/* Recent Chunks Executed */}
              <div>
                <h4 className="mb-2 text-xs font-semibold text-slate-300">
                  מקטעי ONNX אחרונים שעובדו בעמדה
                </h4>
                {!detail || detail.recent_chunks.length === 0 ? (
                  <p className="rounded-lg border border-slate-800 bg-slate-900/50 p-3 text-xs text-slate-500">
                    עדיין לא הוקצו מקטעים לעמדה זו.
                  </p>
                ) : (
                  <div className="space-y-1.5">
                    {detail.recent_chunks.slice(0, 6).map((c) => (
                      <div
                        key={c.id}
                        className="flex items-center justify-between rounded-lg border border-slate-800 bg-slate-900 px-3 py-2 text-xs"
                      >
                        <span className="font-mono text-slate-200" dir="ltr">
                          {c.id}
                        </span>
                        <span className="text-slate-400">
                          {c.doc_count} מסמכים ({c.embedding_dim}-dim)
                        </span>
                        <span className="font-mono text-emerald-300" dir="ltr">
                          {c.processing_time_ms ? `${Math.round(c.processing_time_ms)}ms` : c.status}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Node Policy Audit Trail */}
              <div>
                <h4 className="mb-2 text-xs font-semibold text-slate-300">
                  היסטוריית בדיקות מדיניות לעמדה
                </h4>
                {!detail || detail.recent_audits.length === 0 ? (
                  <p className="rounded-lg border border-slate-800 bg-slate-900/50 p-3 text-xs text-slate-500">
                    אין אירועי מדיניות רשומים לעמדה זו.
                  </p>
                ) : (
                  <div className="space-y-1.5">
                    {detail.recent_audits.slice(0, 8).map((a) => (
                      <div
                        key={a.id}
                        className="rounded-lg border border-slate-800 bg-slate-900 p-2.5 text-xs"
                      >
                        <div className="flex items-center justify-between">
                          <span
                            className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                              a.verdict === "approved"
                                ? "bg-emerald-500/15 text-emerald-300"
                                : "bg-red-500/15 text-red-300"
                            }`}
                          >
                            {a.verdict === "approved" ? "אושר" : "נחסם"} — {a.action}
                          </span>
                          <span className="font-mono text-[10px] text-slate-500" dir="ltr">
                            {formatTimeLtr(a.timestamp)}
                          </span>
                        </div>
                        <p className="mt-1 text-[11px] text-slate-300">{a.reason_he}</p>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
