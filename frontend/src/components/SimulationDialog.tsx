import React, { useState } from "react";
import {
  ChartNoAxesColumn,
  FileText,
  Loader2,
  RotateCcw,
  TriangleAlert,
  UserRound,
  Zap,
} from "lucide-react";
import type { NodeInfo, PlannerStatus, PolicySettings } from "../types";
import { DialogShell } from "./ui/DialogShell";
import { Ltr } from "./ui/Ltr";

interface SimulationDialogProps {
  open: boolean;
  onClose: () => void;
  nodes: NodeInfo[];
  policy: PolicySettings;
  planner: PlannerStatus;
  onResetLab: () => Promise<void>;
  onSimulateUserReturn: (nodeId: string) => Promise<any>;
  onSimulateNodeOffline: (nodeId: string) => Promise<any>;
  onTogglePowerCap: () => Promise<void>;
  onRunBenchmark: () => Promise<any>;
  onOpenReport: () => Promise<any>;
}

export const SimulationDialog: React.FC<SimulationDialogProps> = ({
  open,
  onClose,
  nodes,
  policy,
  planner,
  onResetLab,
  onSimulateUserReturn,
  onSimulateNodeOffline,
  onTogglePowerCap,
  onRunBenchmark,
  onOpenReport,
}) => {
  const [busyKey, setBusyKey] = useState<string | null>(null);

  const pickTargetNode = () => {
    const processing = nodes.find((n) => n.status === "processing" && !n.is_critical);
    if (processing) return processing.node_id;
    const ws03 = nodes.find((n) => n.node_id === "WS-03" && n.status === "available");
    if (ws03) return ws03.node_id;
    const avail = nodes.find((n) => n.status === "available" && !n.is_critical);
    return avail?.node_id ?? "WS-03";
  };

  const pickOfflineNode = () => {
    const processing = nodes.find(
      (n) => n.status === "processing" && !n.is_critical && n.node_id !== "WS-03"
    );
    if (processing) return processing.node_id;
    const ws04 = nodes.find(
      (n) => n.node_id === "WS-04" && (n.status === "available" || n.status === "processing")
    );
    if (ws04) return ws04.node_id;
    const avail = nodes.find((n) => n.status === "available" && !n.is_critical);
    return avail?.node_id ?? "WS-04";
  };

  const runAction = async (key: string, fn: () => Promise<any>, closeAfter = true) => {
    setBusyKey(key);
    try {
      await fn();
      if (closeAfter) onClose();
    } finally {
      setBusyKey(null);
    }
  };

  const targetReturnNode = pickTargetNode();
  const targetOfflineNode = pickOfflineNode();
  const powerCapActive = policy.max_cluster_power_watts != null;
  const plannerSummary = planner.ollama_available
    ? `Ollama · ${planner.ollama_model}`
    : planner.active_label_he;

  const actions = [
    {
      key: "reset",
      label: "איפוס סביבת ההדגמה לבסיס (6/3/1)",
      icon: RotateCcw,
      run: () => onResetLab(),
    },
    {
      key: "user-return",
      label: `הדמיית חזרת משתמש (${targetReturnNode})`,
      icon: UserRound,
      run: () => onSimulateUserReturn(targetReturnNode),
    },
    {
      key: "offline",
      label: `הדמיית תקלה בעמדה (${targetOfflineNode})`,
      icon: TriangleAlert,
      run: () => onSimulateNodeOffline(targetOfflineNode),
    },
    {
      key: "power-cap",
      label: powerCapActive
        ? `הסרת מגבלת ההספק (${policy.max_cluster_power_watts} W)`
        : "הגבלת הספק פתאומית ל־320 W",
      icon: Zap,
      run: () => onTogglePowerCap(),
    },
    {
      key: "benchmark",
      label: "השוואת שלושה מצבי הפעלה",
      icon: ChartNoAxesColumn,
      run: () => onRunBenchmark(),
    },
    {
      key: "report",
      label: "הצגת דוח יעילות מסכם",
      icon: FileText,
      run: () => onOpenReport(),
    },
  ];

  return (
    <DialogShell open={open} onClose={onClose} title="פקדי הדגמה וסימולציה">
      <div className="px-[24px] py-[22px]">
        <p className="text-[14px] text-[var(--muted)]">
          סימולציה מקומית · <Ltr>ONNX</Ltr> · <Ltr>{plannerSummary}</Ltr>
        </p>

        <div className="mt-[12px]">
          {actions.map((item) => {
            const Icon = item.icon;
            const isBusy = busyKey === item.key;
            return (
              <button
                key={item.key}
                type="button"
                disabled={busyKey !== null}
                onClick={() => runAction(item.key, item.run)}
                className="cg-list-action"
              >
                {isBusy ? (
                  <Loader2 className="h-[18px] w-[18px] shrink-0 animate-spin text-[var(--accent)]" aria-hidden="true" />
                ) : (
                  <Icon className="h-[18px] w-[18px] shrink-0 text-[var(--soft)]" aria-hidden="true" />
                )}
                <span>{item.label}</span>
              </button>
            );
          })}
        </div>
      </div>
    </DialogShell>
  );
};
