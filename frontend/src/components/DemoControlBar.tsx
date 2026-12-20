import React, { useState } from "react";
import {
  AlertTriangle,
  BarChart3,
  FileBarChart2,
  FlaskConical,
  RotateCcw,
  UserCheck,
  Zap,
} from "lucide-react";
import type { NodeInfo, PolicySettings } from "../types";
import { Button } from "./ui/Button";
import { Ltr } from "./ui/Ltr";

interface DemoControlBarProps {
  visible: boolean;
  nodes: NodeInfo[];
  policy: PolicySettings;
  onResetLab: () => Promise<any>;
  onSimulateUserReturn: (nodeId: string) => Promise<any>;
  onSimulateNodeOffline: (nodeId: string) => Promise<any>;
  onTogglePowerCap: (capWatts: number | null) => Promise<any>;
  onRunBenchmark: () => Promise<any>;
  onOpenReport: () => Promise<any>;
}

/**
 * Restrained, single-row Judge Demo Command Strip (Linear/Datadog utility aesthetic).
 * Uses neutral surfaces with subtle semantic accents instead of loud multi-colored borders.
 */
export const DemoControlBar: React.FC<DemoControlBarProps> = ({
  visible,
  nodes,
  policy,
  onResetLab,
  onSimulateUserReturn,
  onSimulateNodeOffline,
  onTogglePowerCap,
  onRunBenchmark,
  onOpenReport,
}) => {
  const [busy, setBusy] = useState<string | null>(null);

  if (!visible) return null;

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
    <section
      aria-label="סרגל פקודות הדגמה לשופטים"
      className="flex flex-wrap items-center justify-between gap-2 rounded-[9px] border border-[var(--border-subtle)] bg-surface px-3 py-1.5"
    >
      <div className="hidden items-center gap-2 pe-1 text-xs font-medium text-ink-secondary 2xl:flex">
        <FlaskConical className="h-3.5 w-3.5 text-ink-muted" aria-hidden="true" />
        <span className="whitespace-nowrap">פקדי הדגמה</span>
      </div>

      <div className="flex flex-wrap items-center gap-1.5">
        <Button
          variant="subtle"
          size="xs"
          loading={busy === "reset"}
          disabled={busy !== null}
          onClick={() => run("reset", onResetLab)}
          icon={<RotateCcw className="h-3.5 w-3.5 text-[#10B981]" />}
        >
          איפוס מעבדה לבסיס <Ltr className="text-[11px] text-ink-muted">(6/3/1)</Ltr>
        </Button>

        <Button
          variant="subtle"
          size="xs"
          loading={busy === "user"}
          disabled={busy !== null}
          onClick={() => run("user", () => onSimulateUserReturn(pickTargetProcessingNode("WS-03")))}
          icon={<UserCheck className="h-3.5 w-3.5 text-[#F59E0B]" />}
        >
          הזרק חזרת משתמש
        </Button>

        <Button
          variant="subtle"
          size="xs"
          loading={busy === "offline"}
          disabled={busy !== null}
          onClick={() => run("offline", () => onSimulateNodeOffline(pickTargetProcessingNode("WS-04")))}
          icon={<AlertTriangle className="h-3.5 w-3.5 text-[#EF4444]" />}
        >
          הזרק נפילת עמדה
        </Button>

        <Button
          variant={powerCapActive ? "secondary" : "subtle"}
          size="xs"
          loading={busy === "cap"}
          disabled={busy !== null}
          onClick={() => run("cap", () => onTogglePowerCap(powerCapActive ? null : 320))}
          icon={<Zap className={`h-3.5 w-3.5 ${powerCapActive ? "text-[#F59E0B]" : "text-ink-muted"}`} />}
          className={powerCapActive ? "border-[rgba(245,158,11,0.45)] text-[#FCD34D]" : ""}
        >
          {powerCapActive ? (
            <>
              בטל מגבלת הספק (<Ltr>{Math.round(policy.max_cluster_power_watts!)}W</Ltr>)
            </>
          ) : (
            <>
              מגבלת הספק פתאומית (<Ltr>320W</Ltr>)
            </>
          )}
        </Button>

        <Button
          variant="subtle"
          size="xs"
          loading={busy === "bench"}
          disabled={busy !== null}
          onClick={() => run("bench", onRunBenchmark)}
          icon={<BarChart3 className="h-3.5 w-3.5 text-[#3B82F6]" />}
        >
          הרץ השוואת 3 מצבים
        </Button>

        <Button
          variant="secondary"
          size="xs"
          loading={busy === "report"}
          disabled={busy !== null}
          onClick={() => run("report", onOpenReport)}
          icon={<FileBarChart2 className="h-3.5 w-3.5 text-ink-primary" />}
        >
          הצג דוח מסכם
        </Button>
      </div>
    </section>
  );
};
