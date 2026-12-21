import React, { useMemo, useState } from "react";
import {
  ChartNoAxesColumn,
  Clock,
  Cpu,
  FileText,
  Hand,
  Loader2,
  RotateCcw,
  TriangleAlert,
  UserRound,
  Wifi,
  WifiOff,
  Zap,
} from "lucide-react";
import type { NodeInfo, PlannerStatus, PolicySettings, SiteInfo } from "../types";
import { siteLabelHe } from "../utils/hebrewFormat";
import { DialogShell } from "./ui/DialogShell";
import { Ltr } from "./ui/Ltr";

interface SimulationDialogProps {
  open: boolean;
  onClose: () => void;
  nodes: NodeInfo[];
  sites: SiteInfo[];
  policy: PolicySettings;
  planner: PlannerStatus;
  isGatewayTopology: boolean;
  isAdmin: boolean;
  onResetLab: () => Promise<any>;
  onAdvanceClock: (minutes: number, siteId?: string) => Promise<any>;
  onSimulateUserReturn: (nodeId: string) => Promise<any>;
  onTriggerLocalReclaim: (nodeId: string) => Promise<any>;
  onSimulateNodeOffline: (nodeId: string) => Promise<any>;
  onDisconnectSite: (siteId: string) => Promise<any>;
  onReconnectSite: (siteId: string) => Promise<any>;
  onOverloadSite: (siteId: string, active: boolean) => Promise<any>;
  onSetPowerCap: (watts: number) => Promise<void>;
  onClearPowerCap: () => Promise<void>;
  onRunBenchmark: () => Promise<any>;
  onOpenReport: () => Promise<any>;
}

export const SimulationDialog: React.FC<SimulationDialogProps> = ({
  open,
  onClose,
  nodes,
  sites,
  policy,
  planner,
  isGatewayTopology,
  isAdmin,
  onResetLab,
  onAdvanceClock,
  onSimulateUserReturn,
  onTriggerLocalReclaim,
  onSimulateNodeOffline,
  onDisconnectSite,
  onReconnectSite,
  onOverloadSite,
  onSetPowerCap,
  onClearPowerCap,
  onRunBenchmark,
  onOpenReport,
}) => {
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [selectedSiteId, setSelectedSiteId] = useState<string>("SITE-A");
  const [selectedNodeId, setSelectedNodeId] = useState<string>("");

  const nonProtectedNodes = useMemo(
    () => nodes.filter((n) => n.policy_group !== "protected" && !n.is_critical),
    [nodes]
  );

  const effectiveNodeId = useMemo(() => {
    if (selectedNodeId && nonProtectedNodes.some((n) => n.node_id === selectedNodeId)) {
      return selectedNodeId;
    }
    const processing = nonProtectedNodes.find((n) => n.status === "processing");
    if (processing) return processing.node_id;
    const offering = nonProtectedNodes.find((n) => n.offer_active || n.status === "available");
    return offering?.node_id ?? nonProtectedNodes[0]?.node_id ?? "WS-01";
  }, [selectedNodeId, nonProtectedNodes]);

  const targetSite = sites.find((s) => s.site_id === selectedSiteId) ?? sites[0] ?? null;
  const siteConnected = targetSite ? targetSite.gateway_connected : true;

  const runAction = async (key: string, fn: () => Promise<any>, closeAfter = true) => {
    setBusyKey(key);
    try {
      await fn();
      if (closeAfter) onClose();
    } finally {
      setBusyKey(null);
    }
  };

  const powerCapActive = policy.max_cluster_power_watts != null;
  const plannerSummary = planner.ollama_available
    ? `Ollama · ${planner.ollama_model}`
    : planner.active_label_he;

  const actions: Array<{
    key: string;
    label: string;
    icon: React.ComponentType<any>;
    disabled?: boolean;
    run: () => Promise<any>;
  }> = [
    {
      key: "reset",
      label: isGatewayTopology
        ? "איפוס מעבדת שני האתרים למצב בסיס (ללא איפוס עצירת חירום)"
        : "איפוס סביבת ההדגמה לבסיס",
      icon: RotateCcw,
      disabled: policy.kill_switch_active,
      run: () => onResetLab(),
    },
    {
      key: "clock",
      label: `קידום שעון ערב (+60 דקות) — כיבוי מקומי לעמדות חלשות (${siteLabelHe(selectedSiteId)})`,
      icon: Clock,
      run: () => onAdvanceClock(60, selectedSiteId),
    },
    {
      key: "local-reclaim",
      label: `״אני חוזר לעבוד״ — שחרור מקומי מיידי (${effectiveNodeId})`,
      icon: Hand,
      run: () => onTriggerLocalReclaim(effectiveNodeId),
    },
    {
      key: "user-return",
      label: `הדמיית חזרת משתמש (${effectiveNodeId})`,
      icon: UserRound,
      run: () => onSimulateUserReturn(effectiveNodeId),
    },
    {
      key: "offline",
      label: `הדמיית איבוד קשר בעמדה (${effectiveNodeId})`,
      icon: TriangleAlert,
      run: () => onSimulateNodeOffline(effectiveNodeId),
    },
    ...(sites.length > 0
      ? [
          {
            key: "site-partition",
            label: siteConnected
              ? `ניתוק שער ${siteLabelHe(selectedSiteId)} (בדיקת Failover לאתר הפעיל)`
              : `חיבור מחדש של שער ${siteLabelHe(selectedSiteId)}`,
            icon: siteConnected ? WifiOff : Wifi,
            run: () =>
              siteConnected ? onDisconnectSite(selectedSiteId) : onReconnectSite(selectedSiteId),
          },
          {
            key: "site-overload",
            label: `הזרקת עומס CPU גבוה בעמדות העיבוד של ${siteLabelHe(selectedSiteId)}`,
            icon: Cpu,
            run: () => onOverloadSite(selectedSiteId, true),
          },
        ]
      : []),
    ...(isAdmin
      ? [
          {
            key: "power-cap-320",
            label: powerCapActive
              ? `הסרת מגבלת ההספק (${policy.max_cluster_power_watts} W)`
              : "הגבלת הספק אשכולית ל־320 W",
            icon: Zap,
            run: () => (powerCapActive ? onClearPowerCap() : onSetPowerCap(320)),
          },
          {
            key: "power-cap-50",
            label: "בדיקת תקרת הספק בלתי אפשרית (50 W — משהה עיבוד ללא כיבוי עמדות)",
            icon: Zap,
            run: () => onSetPowerCap(50),
          },
        ]
      : []),
    {
      key: "benchmark",
      label: "השוואת שלושה מצבי הפעלה (מודל השוואתי)",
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
    <DialogShell open={open} onClose={onClose} title="פקדי מעבדה ותרחישי הדגמה">
      <div className="px-[24px] py-[20px]">
        <p className="text-[13px] text-[var(--muted)]">
          מעבדה מקומית בטוחה · <Ltr>ONNX</Ltr> · <Ltr>{plannerSummary}</Ltr> · כיבוי פיזי חסום
        </p>

        {/* Site & Workstation Pickers */}
        <div className="mt-3 grid grid-cols-1 gap-2.5 rounded-[10px] border border-[var(--rule)] bg-[var(--wash)] p-3 sm:grid-cols-2">
          {sites.length > 0 && (
            <label className="block text-[12px] text-[var(--muted)]">
              אתר יעד לתרחישים
              <select
                value={selectedSiteId}
                onChange={(e) => setSelectedSiteId(e.target.value)}
                className="cg-input mt-1 w-full py-1 text-[13px]"
              >
                {sites.map((s) => (
                  <option key={s.site_id} value={s.site_id}>
                    {siteLabelHe(s.site_id)} ({s.gateway_connected ? "מחובר" : "מנותק"})
                  </option>
                ))}
              </select>
            </label>
          )}
          <label className="block text-[12px] text-[var(--muted)]">
            עמדת יעד (ללא עמדות מוגנות)
            <select
              value={effectiveNodeId}
              onChange={(e) => setSelectedNodeId(e.target.value)}
              className="cg-input mt-1 w-full py-1 text-[13px]"
            >
              {nonProtectedNodes.map((n) => (
                <option key={n.node_id} value={n.node_id}>
                  {n.node_id} · {siteLabelHe(n.site_id)} ({n.policy_group})
                </option>
              ))}
            </select>
          </label>
        </div>

        <div className="mt-[12px]">
          {actions.map((item) => {
            const Icon = item.icon;
            const isBusy = busyKey === item.key;
            return (
              <button
                key={item.key}
                type="button"
                disabled={busyKey !== null || Boolean(item.disabled)}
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
