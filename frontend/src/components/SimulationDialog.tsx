import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Building2,
  ChartNoAxesColumn,
  Clock,
  Cpu,
  FileText,
  FlaskConical,
  Hand,
  Loader2,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  TriangleAlert,
  UserRound,
  Wifi,
  WifiOff,
  Zap,
} from "lucide-react";
import type {
  Enterprise20kSimulationRequest,
  Enterprise20kSimulationResponse,
  LabFaultRequest,
  NodeInfo,
  PlannerStatus,
  PolicySettings,
  SiteInfo,
} from "../types";
import { resolveOperationalState, siteLabelHe } from "../utils/hebrewFormat";
import { DialogShell } from "./ui/DialogShell";
import { Ltr } from "./ui/Ltr";

interface SimulationDialogProps {
  open: boolean;
  initialTab?: "lab" | "enterprise20k";
  onClose: () => void;
  nodes: NodeInfo[];
  sites: SiteInfo[];
  policy: PolicySettings;
  planner: PlannerStatus;
  isGatewayTopology: boolean;
  canRunLab: boolean;
  isAdmin: boolean;
  onResetLab: () => Promise<any>;
  onAdvanceClock: (minutes: number, siteId?: string) => Promise<any>;
  onSimulateUserReturn: (nodeId: string) => Promise<any>;
  onTriggerLocalReclaim: (nodeId: string) => Promise<any>;
  onSimulateNodeOffline: (nodeId: string) => Promise<any>;
  onDisconnectSite: (siteId: string) => Promise<any>;
  onReconnectSite: (siteId: string) => Promise<any>;
  onOverloadSite: (siteId: string, active: boolean) => Promise<any>;
  onInjectOrClearFault: (nodeId: string, req: LabFaultRequest) => Promise<any>;
  onToggleProtectedSession: (nodeId: string, active: boolean) => Promise<any>;
  onSetPowerCap: (watts: number) => Promise<void>;
  onClearPowerCap: () => Promise<void>;
  onRunBenchmark: () => Promise<any>;
  onOpenReport: () => Promise<any>;
  onSimulateEnterprise20k: (req: Enterprise20kSimulationRequest) => Promise<Enterprise20kSimulationResponse>;
}

export const SimulationDialog: React.FC<SimulationDialogProps> = ({
  open,
  initialTab = "lab",
  onClose,
  nodes,
  sites,
  policy,
  planner,
  isGatewayTopology,
  canRunLab,
  isAdmin,
  onResetLab,
  onAdvanceClock,
  onSimulateUserReturn,
  onTriggerLocalReclaim,
  onSimulateNodeOffline,
  onDisconnectSite,
  onReconnectSite,
  onOverloadSite,
  onInjectOrClearFault,
  onToggleProtectedSession,
  onSetPowerCap,
  onClearPowerCap,
  onRunBenchmark,
  onOpenReport,
  onSimulateEnterprise20k,
}) => {
  const [tab, setTab] = useState<"lab" | "enterprise20k">(canRunLab ? initialTab : "enterprise20k");
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [selectedSiteId, setSelectedSiteId] = useState<string>("SITE-A");
  const [selectedNodeId, setSelectedNodeId] = useState<string>("");

  // Standalone 20,000-PC Enterprise Model State (Defaults match exact backend video breakdown)
  const [strongCnt, setStrongCnt] = useState<number>(8000);
  const [mediumCnt, setMediumCnt] = useState<number>(2500);
  const [weakCnt, setWeakCnt] = useState<number>(4000);
  const [protectedCnt, setProtectedCnt] = useState<number>(3000);
  const [faultyCnt, setFaultyCnt] = useState<number>(2500);
  const [repairRecoveryPct, setRepairRecoveryPct] = useState<number>(80);
  const [offSuccessPct, setOffSuccessPct] = useState<number>(65);
  const [availPct, setAvailPct] = useState<number>(55);
  const [utilPct, setUtilPct] = useState<number>(50);
  const [tariff20k, setTariff20k] = useState<number>(policy.tariff_ils_per_kwh);
  const [sim20kRes, setSim20kRes] = useState<Enterprise20kSimulationResponse | null>(null);
  const [sim20kLoading, setSim20kLoading] = useState<boolean>(false);
  const [sim20kError, setSim20kError] = useState<string | null>(null);
  const sim20kSeqRef = useRef<number>(0);

  const total20k = strongCnt + mediumCnt + weakCnt + protectedCnt + faultyCnt;

  useEffect(() => {
    if (!open || tab !== "enterprise20k") return;
    const seq = ++sim20kSeqRef.current;
    const timer = window.setTimeout(() => {
      setSim20kLoading(true);
      onSimulateEnterprise20k({
        total_workstations: total20k,
        healthy_strong_count: strongCnt,
        healthy_medium_count: mediumCnt,
        weak_count: weakCnt,
        protected_count: protectedCnt,
        faulty_repairable_count: faultyCnt,
        repair_recovery_fraction: repairRecoveryPct / 100,
        successful_off_fraction: offSuccessPct / 100,
        available_fraction: availPct / 100,
        utilized_fraction: utilPct / 100,
        tariff_ils_per_kwh: tariff20k,
      })
        .then((res) => {
          if (sim20kSeqRef.current === seq) {
            setSim20kRes(res);
            setSim20kLoading(false);
            setSim20kError(null);
          }
        })
        .catch((err) => {
          if (sim20kSeqRef.current === seq) {
            setSim20kLoading(false);
            setSim20kError(err instanceof Error ? err.message : "שגיאה בחישוב מודל 20,000 עמדות.");
          }
        });
    }, 150);
    return () => window.clearTimeout(timer);
  }, [
    open,
    tab,
    total20k,
    strongCnt,
    mediumCnt,
    weakCnt,
    protectedCnt,
    faultyCnt,
    repairRecoveryPct,
    offSuccessPct,
    availPct,
    utilPct,
    tariff20k,
    onSimulateEnterprise20k,
  ]);

  const nonProtectedNodes = useMemo(
    () => nodes.filter((n) => n.initial_cohort !== "protected" && !n.is_critical),
    [nodes]
  );

  const effectiveNodeId = useMemo(() => {
    if (selectedNodeId && nonProtectedNodes.some((n) => n.node_id === selectedNodeId)) {
      return selectedNodeId;
    }
    const processing = nonProtectedNodes.find((n) => resolveOperationalState(n) === "computing");
    if (processing) return processing.node_id;
    const offering = nonProtectedNodes.find((n) => n.offer_active || resolveOperationalState(n) === "compute_ready");
    return offering?.node_id ?? nonProtectedNodes[0]?.node_id ?? "WS-01";
  }, [selectedNodeId, nonProtectedNodes]);

  const effectiveNode = nonProtectedNodes.find((n) => n.node_id === effectiveNodeId) ?? null;
  const targetSite = sites.find((s) => s.site_id === selectedSiteId) ?? sites[0] ?? null;
  const sitePartitioned = Boolean(targetSite?.lab_partitioned);
  const siteConnected = Boolean(targetSite ? targetSite.gateway_connected && !sitePartitioned : true);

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

  const isTempProtected = effectiveNode ? resolveOperationalState(effectiveNode) === "protected" : false;

  const actions: Array<{
    key: string;
    label: string;
    icon: React.ComponentType<any>;
    disabled?: boolean;
    run: () => Promise<any>;
  }> = [
    {
      key: "reset",
      label: policy.kill_switch_active
        ? "איפוס מעבדה חסום (409) — יש לשחרר עצירת חירום קודם"
        : isGatewayTopology
          ? "איפוס מעבדת שני האתרים למצב בסיס (20 עמדות)"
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
      label: `״אני חוזר לעבוד״ — שחרור מקומי מיידי + צינון 300s (${effectiveNodeId})`,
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
      key: "inject-fault",
      label: `הזרקת תקלת חומרה תרמית בעמדה (${effectiveNodeId})`,
      icon: ShieldAlert,
      run: () =>
        onInjectOrClearFault(effectiveNodeId, {
          action: "inject",
          check_name: "cpu_health",
          severity: "critical",
          reason_code: "THERMAL_FAILURE",
          reason_he: "חריגת טמפרטורת מעבד ממושכת (94°C) — הוזרקה מלוח המעבדה",
          temperature_c: 94,
        }),
    },
    {
      key: "prot-session",
      label: isTempProtected
        ? `הסרת סשן משתמש מוגן זמני (${effectiveNodeId})`
        : `הצמדת סשן משתמש מוגן זמני (${effectiveNodeId})`,
      icon: ShieldCheck,
      run: () => onToggleProtectedSession(effectiveNodeId, !isTempProtected),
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
              ? `ניתוק שער מבוקר (Partition) — ${siteLabelHe(selectedSiteId)}`
              : `הסרת Partition וחיבור מחדש — ${siteLabelHe(selectedSiteId)} (ממתין ל-Handshake)`,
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

  const finMonthly = sim20kRes?.financial_projection?.monthly;
  const finAnnual = sim20kRes?.financial_projection?.annual;

  return (
    <DialogShell
      open={open}
      onClose={onClose}
      size="lg"
      title={tab === "lab" ? "פקדי מעבדה ותרחישי הדגמה" : "אומדן ארגוני 20,000 עמדות (הדגמה היפותטית)"}
    >
      {/* Sticky Tab Bar */}
      <div className="sticky top-0 z-10 border-b border-[var(--rule)] bg-[var(--wash)] px-[24px] py-2.5">
        <div className="cg-seg" role="tablist">
          {canRunLab && (
            <button
              type="button"
              role="tab"
              aria-selected={tab === "lab"}
              className={tab === "lab" ? "on" : ""}
              onClick={() => setTab("lab")}
            >
              <FlaskConical className="h-4 w-4" aria-hidden="true" />
              פקדי מעבדה (20 עמדות)
            </button>
          )}
          <button
            type="button"
            role="tab"
            aria-selected={tab === "enterprise20k"}
            className={tab === "enterprise20k" ? "on" : ""}
            onClick={() => setTab("enterprise20k")}
          >
            <Building2 className="h-4 w-4" aria-hidden="true" />
            אומדן ארגוני 20,000 עמדות (היפותטי)
          </button>
        </div>
      </div>

      {tab === "lab" && canRunLab ? (
        <div className="px-[24px] py-[18px]">
          <p className="text-[13px] text-[var(--muted)]">
            מעבדה מקומית בטוחה · <Ltr>ONNX + 6 Server Families</Ltr> · <Ltr>{plannerSummary}</Ltr> · כיבוי פיזי חסום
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
                      {siteLabelHe(s.site_id)} (
                      {s.lab_partitioned ? "Partition פעיל" : s.gateway_connected ? "מחובר" : "מנותק"})
                    </option>
                  ))}
                </select>
              </label>
            )}
            <label className="block text-[12px] text-[var(--muted)]">
              עמדת יעד (ללא עמדות מוגנות קבוע)
              <select
                value={effectiveNodeId}
                onChange={(e) => setSelectedNodeId(e.target.value)}
                className="cg-input mt-1 w-full py-1 text-[13px]"
              >
                {nonProtectedNodes.map((n) => (
                  <option key={n.node_id} value={n.node_id}>
                    {n.node_id} · {siteLabelHe(n.site_id)} ({resolveOperationalState(n)})
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div className="mt-[10px]">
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
      ) : (
        <div className="space-y-4 px-[24px] py-[18px]">
          {/* Mandatory Separation Disclosure Banner */}
          <div
            role="note"
            className="flex items-start gap-2.5 rounded-[10px] border border-[var(--busy)] bg-[color-mix(in_srgb,var(--busy)_9%,var(--paper))] px-3.5 py-2.5 text-[13px] text-[var(--warn)]"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <div>
              <strong>הדמיה היפותטית נפרדת מהמעבדה החיה</strong> — נתוני תרחיש 20,000 העמדות מנותקים לחלוטין
              מטלמטריית מעבדת 20 העמדות ואינם מוזרקים ל־DB (<Ltr>seeded_into_live_telemetry: false</Ltr>).
            </div>
          </div>

          {/* 5 Disjoint Cohort Inputs */}
          <div className="rounded-[10px] border border-[var(--rule)] bg-[var(--wash)] p-3.5">
            <div className="mb-2.5 flex items-center justify-between text-[13.5px]">
              <span className="font-semibold text-[var(--ink)]">
                5 קבוצות זרות (כשירות לעיבוד כעת:{" "}
                <Ltr className="text-[var(--good)]">{(strongCnt + mediumCnt).toLocaleString("en-US")}</Ltr>)
              </span>
              <span className="text-[var(--muted)]">
                סה״כ צי: <Ltr className="font-bold text-[var(--ink)]">{total20k.toLocaleString("en-US")}</Ltr>
              </span>
            </div>

            <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-5 text-[12px] text-[var(--muted)]">
              <label className="block">
                חזקות תקינות
                <input
                  type="number"
                  min={0}
                  max={250000}
                  value={strongCnt}
                  onChange={(e) => setStrongCnt(Math.max(0, Number(e.target.value) || 0))}
                  dir="ltr"
                  className="cg-input mt-1 w-full py-1 text-left"
                />
              </label>
              <label className="block">
                בינוניות תקינות
                <input
                  type="number"
                  min={0}
                  max={250000}
                  value={mediumCnt}
                  onChange={(e) => setMediumCnt(Math.max(0, Number(e.target.value) || 0))}
                  dir="ltr"
                  className="cg-input mt-1 w-full py-1 text-left"
                />
              </label>
              <label className="block">
                חלשות (חיסכון)
                <input
                  type="number"
                  min={0}
                  max={250000}
                  value={weakCnt}
                  onChange={(e) => setWeakCnt(Math.max(0, Number(e.target.value) || 0))}
                  dir="ltr"
                  className="cg-input mt-1 w-full py-1 text-left"
                />
              </label>
              <label className="block">
                מוגנות
                <input
                  type="number"
                  min={0}
                  max={250000}
                  value={protectedCnt}
                  onChange={(e) => setProtectedCnt(Math.max(0, Number(e.target.value) || 0))}
                  dir="ltr"
                  className="cg-input mt-1 w-full py-1 text-left"
                />
              </label>
              <label className="block">
                תקולות (לשחזור)
                <input
                  type="number"
                  min={0}
                  max={250000}
                  value={faultyCnt}
                  onChange={(e) => setFaultyCnt(Math.max(0, Number(e.target.value) || 0))}
                  dir="ltr"
                  className="cg-input mt-1 w-full py-1 text-left"
                />
              </label>
            </div>
          </div>

          {/* Sliders */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 rounded-[10px] border border-[var(--rule)] bg-[var(--paper)] p-3.5 text-[13px]">
            <label className="block">
              <div className="mb-1 flex justify-between">
                <span className="text-[var(--muted)]">שיעור שחזור עמדות תקולות</span>
                <Ltr className="font-semibold text-[var(--accent)]">{repairRecoveryPct}%</Ltr>
              </div>
              <input
                type="range"
                min={0}
                max={100}
                step={5}
                value={repairRecoveryPct}
                onChange={(e) => setRepairRecoveryPct(Number(e.target.value))}
                className="cg-slider w-full"
              />
            </label>

            <label className="block">
              <div className="mb-1 flex justify-between">
                <span className="text-[var(--muted)]">הצלחת כיבוי עמדות חלשות</span>
                <Ltr className="font-semibold text-[var(--ink)]">{offSuccessPct}%</Ltr>
              </div>
              <input
                type="range"
                min={0}
                max={100}
                step={5}
                value={offSuccessPct}
                onChange={(e) => setOffSuccessPct(Number(e.target.value))}
                className="cg-slider w-full"
              />
            </label>

            <label className="block">
              <div className="mb-1 flex justify-between">
                <span className="text-[var(--muted)]">זמינות / ניצולת / תעריף</span>
                <Ltr className="font-semibold text-[var(--ink)]">
                  {availPct}% · {utilPct}% · ₪{tariff20k.toFixed(2)}
                </Ltr>
              </div>
              <div className="grid grid-cols-3 gap-1.5">
                <input
                  type="range"
                  min={10}
                  max={100}
                  step={5}
                  value={availPct}
                  onChange={(e) => setAvailPct(Number(e.target.value))}
                  className="cg-slider w-full"
                  aria-label="אחוז זמינות"
                />
                <input
                  type="range"
                  min={10}
                  max={100}
                  step={5}
                  value={utilPct}
                  onChange={(e) => setUtilPct(Number(e.target.value))}
                  className="cg-slider w-full"
                  aria-label="אחוז ניצולת"
                />
                <input
                  type="number"
                  step="0.02"
                  min={0.1}
                  max={5}
                  value={tariff20k}
                  onChange={(e) => setTariff20k(Math.max(0.1, Number(e.target.value) || 0.62))}
                  dir="ltr"
                  className="cg-input py-0.5 text-left text-[12px]"
                  aria-label="תעריף חשמל"
                />
              </div>
            </label>
          </div>

          {sim20kError && (
            <div role="alert" className="rounded-[8px] border border-[var(--badline)] p-3 text-[13px] text-[var(--bad)]">
              {sim20kError}
            </div>
          )}

          {sim20kRes && (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              {/* Recoverable Potential Card */}
              <div className="rounded-[10px] border border-[var(--line)] bg-[var(--wash)] p-4 space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-[14px] font-semibold text-[var(--ink)]">פוטנציאל שחזור עמדות תקולות</span>
                  {sim20kLoading && <span className="text-[11.5px] text-[var(--soft)]">מחשב...</span>}
                </div>
                <div className="cg-pair py-1.5 text-[13.5px]">
                  <span>עמדות צפויות לשוב לכשירות</span>
                  <Ltr className="font-semibold text-[var(--good)]">
                    {sim20kRes.unhealthy_recoverable_potential.expected_recovered_workstations.toLocaleString("en-US")} /{" "}
                    {sim20kRes.unhealthy_recoverable_potential.unhealthy_workstations.toLocaleString("en-US")}
                  </Ltr>
                </div>
                <div className="cg-pair py-1.5 text-[13.5px]">
                  <span>ליבות CPU לשחזור</span>
                  <Ltr className="font-semibold text-[var(--accent)]">
                    +{sim20kRes.unhealthy_recoverable_potential.recoverable_cpu_cores.toLocaleString("en-US")} cores
                  </Ltr>
                </div>
                <div className="cg-pair py-1.5 text-[13.5px]">
                  <span>זיכרון RAM לשחזור</span>
                  <Ltr className="font-semibold text-[var(--ink)]">
                    +{sim20kRes.unhealthy_recoverable_potential.recoverable_ram_gib.toLocaleString("en-US")} GiB
                  </Ltr>
                </div>
                <div className="cg-pair py-1.5 text-[13.5px]">
                  <span>תוספת שעות ליבה חודשיות</span>
                  <Ltr className="font-semibold text-[var(--good)]">
                    +{sim20kRes.unhealthy_recoverable_potential.estimated_monthly_recoverable_core_hours.toLocaleString("en-US")} core-h
                  </Ltr>
                </div>
              </div>

              {/* Financial & Capacity Projection Card */}
              <div className="rounded-[10px] border border-[var(--line)] bg-[var(--wash)] p-4 space-y-2">
                <div className="text-[14px] font-semibold text-[var(--ink)]">תחזית חודשית ושנתית (מודל v2)</div>
                <div className="cg-pair py-1.5 text-[13.5px]">
                  <span>עמדות כשירות לעיבוד כעת</span>
                  <Ltr className="font-semibold text-[var(--ink)]">
                    {sim20kRes.fleet_composition.currently_qualified_compute.toLocaleString("en-US")}
                  </Ltr>
                </div>
                <div className="cg-pair py-1.5 text-[13.5px]">
                  <span>שעות ליבה שימושיות (חודשי)</span>
                  <Ltr className="font-semibold text-[var(--accent)]">
                    {(finMonthly?.useful_core_hours ?? 0).toLocaleString("en-US")} core-h
                  </Ltr>
                </div>
                <div className="cg-pair py-1.5 text-[13.5px]">
                  <span>מאזן חשמל חודשי נטו</span>
                  <Ltr
                    className={`font-bold ${
                      (finMonthly?.net_electricity_ils ?? 0) >= 0 ? "text-[var(--good)]" : "text-[var(--bad)]"
                    }`}
                  >
                    {(finMonthly?.net_electricity_ils ?? 0) >= 0 ? "" : "-"}₪
                    {Math.abs(finMonthly?.net_electricity_ils ?? 0).toLocaleString("en-US", {
                      minimumFractionDigits: 2,
                      maximumFractionDigits: 2,
                    })}
                  </Ltr>
                </div>
                <div className="cg-pair py-1.5 text-[13.5px]">
                  <span>מאזן חשמל שנתי נטו</span>
                  <Ltr
                    className={`font-bold ${
                      (finAnnual?.net_electricity_ils ?? 0) >= 0 ? "text-[var(--good)]" : "text-[var(--bad)]"
                    }`}
                  >
                    {(finAnnual?.net_electricity_ils ?? 0) >= 0 ? "" : "-"}₪
                    {Math.abs(finAnnual?.net_electricity_ils ?? 0).toLocaleString("en-US", {
                      minimumFractionDigits: 2,
                      maximumFractionDigits: 2,
                    })}
                  </Ltr>
                </div>
              </div>
            </div>
          )}

          {sim20kRes?.disclaimer_he && (
            <p className="text-[12.5px] leading-relaxed text-[var(--soft)]">{sim20kRes.disclaimer_he}</p>
          )}
        </div>
      )}
    </DialogShell>
  );
};
