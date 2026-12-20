import React, { useState } from "react";
import {
  AlertTriangle,
  BarChart3,
  ChevronDown,
  ChevronUp,
  FileBarChart2,
  FlaskConical,
  RotateCcw,
  UserCheck,
  Zap,
} from "lucide-react";
import type { NodeInfo, PolicySettings } from "../types";

interface DemoControlBarProps {
  nodes: NodeInfo[];
  policy: PolicySettings;
  onResetLab: () => Promise<any>;
  onSimulateUserReturn: (nodeId: string) => Promise<any>;
  onSimulateNodeOffline: (nodeId: string) => Promise<any>;
  onTogglePowerCap: (capWatts: number | null) => Promise<any>;
  onRunBenchmark: () => Promise<any>;
  onOpenReport: () => Promise<any>;
}

export const DemoControlBar: React.FC<DemoControlBarProps> = ({
  nodes,
  policy,
  onResetLab,
  onSimulateUserReturn,
  onSimulateNodeOffline,
  onTogglePowerCap,
  onRunBenchmark,
  onOpenReport,
}) => {
  const [expanded, setExpanded] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);

  const pickTargetProcessingNode = (preferred: string): string => {
    const pref = nodes.find((n) => n.node_id === preferred && n.status === "processing");
    if (pref) return pref.node_id;
    const anyProc = nodes.find((n) => n.status === "processing");
    if (anyProc) return anyProc.node_id;
    const anyAvail = nodes.find((n) => n.status === "available" && !n.is_critical);
    return anyAvail?.node_id || "WS-03";
  };

  const run = async (key: string, fn: () => Promise<any>) => {
    setBusy(key);
    try {
      await fn();
    } finally {
      setBusy(null);
    }
  };

  const powerCapActive = policy.max_cluster_power_watts !== null;

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/95 shadow-lg">
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="flex w-full items-center justify-between px-4 py-2.5 text-xs font-semibold text-slate-200 hover:bg-slate-800/40"
      >
        <div className="flex items-center gap-2">
          <FlaskConical className="h-4 w-4 text-blue-400" />
          <span>סרגל הדגמה מהיר לשופטים (Judge Demo Control Bar)</span>
          <span className="rounded bg-slate-800 px-2 py-0.5 text-[10px] font-normal text-slate-400">
            לחיצה אחת להזרקת תרחישי קצה
          </span>
        </div>
        {expanded ? <ChevronUp className="h-4 w-4 text-slate-400" /> : <ChevronDown className="h-4 w-4 text-slate-400" />}
      </button>

      {expanded && (
        <div className="flex flex-wrap items-center gap-2 border-t border-slate-800 px-4 py-3">
          <button
            type="button"
            disabled={busy !== null}
            onClick={() => run("reset", onResetLab)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-100 transition hover:bg-slate-700 disabled:opacity-50"
          >
            <RotateCcw className="h-3.5 w-3.5 text-emerald-400" />
            איפוס מעבדה לבסיס (6/3/1)
          </button>

          <button
            type="button"
            disabled={busy !== null}
            onClick={() =>
              run("user", () => onSimulateUserReturn(pickTargetProcessingNode("WS-03")))
            }
            className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/15 px-3 py-1.5 text-xs font-medium text-amber-200 transition hover:bg-amber-500/25 disabled:opacity-50"
          >
            <UserCheck className="h-3.5 w-3.5" />
            הזרק חזרת משתמש
          </button>

          <button
            type="button"
            disabled={busy !== null}
            onClick={() =>
              run("offline", () => onSimulateNodeOffline(pickTargetProcessingNode("WS-04")))
            }
            className="inline-flex items-center gap-1.5 rounded-lg border border-red-500/40 bg-red-500/15 px-3 py-1.5 text-xs font-medium text-red-200 transition hover:bg-red-500/25 disabled:opacity-50"
          >
            <AlertTriangle className="h-3.5 w-3.5" />
            הזרק נפילת עמדה
          </button>

          <button
            type="button"
            disabled={busy !== null}
            onClick={() => run("cap", () => onTogglePowerCap(powerCapActive ? null : 320))}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition disabled:opacity-50 ${
              powerCapActive
                ? "border-purple-400 bg-purple-600/30 text-purple-100"
                : "border-purple-500/40 bg-purple-500/15 text-purple-200 hover:bg-purple-500/25"
            }`}
          >
            <Zap className="h-3.5 w-3.5" />
            {powerCapActive
              ? `בטל מגבלת הספק (${Math.round(policy.max_cluster_power_watts!)}W)`
              : "הפעל מגבלת הספק פתאומית (320W)"}
          </button>

          <button
            type="button"
            disabled={busy !== null}
            onClick={() => run("bench", onRunBenchmark)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-500/40 bg-indigo-500/15 px-3 py-1.5 text-xs font-medium text-indigo-200 transition hover:bg-indigo-500/25 disabled:opacity-50"
          >
            <BarChart3 className="h-3.5 w-3.5" />
            הרץ השוואת 3 מצבים
          </button>

          <button
            type="button"
            disabled={busy !== null}
            onClick={() => run("report", onOpenReport)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3 py-1.5 text-xs font-medium text-emerald-200 transition hover:bg-emerald-500/25 disabled:opacity-50"
          >
            <FileBarChart2 className="h-3.5 w-3.5" />
            הצג דוח מסכם
          </button>
        </div>
      )}
    </div>
  );
};
