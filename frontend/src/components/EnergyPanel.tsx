import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowDown,
  ArrowDownRight,
  ArrowUpRight,
  Building2,
  Check,
  CheckCircle2,
  CloudOff,
  Info,
  Pause,
  Play,
  Scale,
  Settings2,
  ShieldCheck,
} from "lucide-react";
import type {
  EnergySnapshot,
  FinancialSimulationRequestV2,
  NodeInfo,
  OrgScaleSimulationResponse,
  PersistedAccounting,
  PlacementComparisonRequest,
  PlacementComparisonResponse,
  PolicySettings,
  SiteInfo,
  TaskType,
} from "../types";
import { ALL_TASK_TYPES } from "../types";
import {
  nodeDisplayState,
  policyGroupLabelHe,
  renderMixedHebrew,
  resolveOperationalState,
  shortStationDisplayName,
  siteLabelHe,
  taskTypeLabelHe,
} from "../utils/hebrewFormat";
import { Button } from "./ui/Button";
import { DialogShell } from "./ui/DialogShell";
import { Ltr } from "./ui/Ltr";
import { PowerChart } from "./ui/PowerChart";

interface EnergyPanelProps {
  nodes: NodeInfo[];
  sites: SiteInfo[];
  siteScope: string;
  onChangeSiteScope: (scope: string) => void;
  energySnapshots: EnergySnapshot[];
  accounting: PersistedAccounting | null;
  policy: PolicySettings;
  isAdmin: boolean;
  onUpdateTariff: (tariff: number) => Promise<any>;
  onSimulateOrgScale: (params: FinancialSimulationRequestV2) => Promise<OrgScaleSimulationResponse>;
  onComparePlacements: (params: PlacementComparisonRequest) => Promise<PlacementComparisonResponse>;
  onOpenEnterprise20k: () => void;
  onSelectNode: (nodeId: string) => void;
  topologyDisclosureHe?: string;
}

type PeriodTab = "daily" | "monthly" | "annual";

const PRESETS: Record<
  "lab_20" | "fleet_100" | "hypothetical_20k",
  {
    label: string;
    isHypothetical: boolean;
    weak: number;
    strong: number;
    protectedCount: number;
    unclassified: number;
    infraKwh: number;
  }
> = {
  lab_20: {
    label: "מעבדה (20)",
    isHypothetical: false,
    weak: 3,
    strong: 12,
    protectedCount: 2,
    unclassified: 3,
    infraKwh: 2.4,
  },
  fleet_100: {
    label: "תרחיש 100 עמדות",
    isHypothetical: true,
    weak: 60,
    strong: 30,
    protectedCount: 10,
    unclassified: 0,
    infraKwh: 11.6,
  },
  hypothetical_20k: {
    label: "תרחיש 20,000 היפותטי",
    isHypothetical: true,
    weak: 4000,
    strong: 10500,
    protectedCount: 3000,
    unclassified: 2500,
    infraKwh: 420,
  },
};

export const EnergyPanel: React.FC<EnergyPanelProps> = ({
  nodes,
  sites,
  siteScope,
  onChangeSiteScope,
  energySnapshots,
  accounting,
  policy,
  isAdmin,
  onUpdateTariff,
  onSimulateOrgScale,
  onComparePlacements,
  onOpenEnterprise20k,
  onSelectNode,
  topologyDisclosureHe,
}) => {
  const [chartPaused, setChartPaused] = useState(false);
  const [frozenSnapshots, setFrozenSnapshots] = useState<EnergySnapshot[]>([]);
  const [tariffDialogOpen, setTariffDialogOpen] = useState(false);
  const [tariffInput, setTariffInput] = useState(policy.tariff_ils_per_kwh.toFixed(2));
  const [savingTariff, setSavingTariff] = useState(false);

  // V2 Placement Energy Comparator State
  const [cmpTaskType, setCmpTaskType] = useState<TaskType>("rag_embeddings");
  const [cmpItemCount, setCmpItemCount] = useState<number>(200);
  const [cmpCoreHours, setCmpCoreHours] = useState<number>(10);
  const [cmpOnPremPue, setCmpOnPremPue] = useState<number>(1.55);
  const [cmpCloudAllowed, setCmpCloudAllowed] = useState<boolean>(false);
  const [cmpResult, setCmpResult] = useState<PlacementComparisonResponse | null>(null);
  const [cmpLoading, setCmpLoading] = useState<boolean>(false);
  const [cmpError, setCmpError] = useState<string | null>(null);
  const cmpSeqRef = useRef<number>(0);

  // V2 Disjoint Simulator State
  const [presetKey, setPresetKey] = useState<string>("fleet_100");
  const [isHypothetical, setIsHypothetical] = useState<boolean>(true);
  const [weakCount, setWeakCount] = useState<number>(60);
  const [strongCount, setStrongCount] = useState<number>(30);
  const [protectedCount, setProtectedCount] = useState<number>(10);
  const [unclassifiedCount, setUnclassifiedCount] = useState<number>(0);

  // Weak PC local shutdown assumptions
  const [successfulOffPct, setSuccessfulOffPct] = useState<number>(50);
  const [hoursOff, setHoursOff] = useState<number>(10);
  const [baselineWeakW, setBaselineWeakW] = useState<number>(40);
  const [offW, setOffW] = useState<number>(2);

  // Strong PC compute donor assumptions
  const [availablePct, setAvailablePct] = useState<number>(50);
  const [idleWindowHours, setIdleWindowHours] = useState<number>(8);
  const [offeredCoresPerPc, setOfferedCoresPerPc] = useState<number>(4);
  const [utilizedPct, setUtilizedPct] = useState<number>(50);
  const [usefulPct, setUsefulPct] = useState<number>(90);
  const [computeW, setComputeW] = useState<number>(100);
  const [donorBaselineW, setDonorBaselineW] = useState<number>(40);

  // Advanced assumptions (local to simulator — NEVER mutates live policy)
  const [daysPerMonth, setDaysPerMonth] = useState<number>(22);
  const [addedInfraKwh, setAddedInfraKwh] = useState<number>(11.6);
  const [simTariff, setSimTariff] = useState<number>(policy.tariff_ils_per_kwh);
  const [displacedUnits, setDisplacedUnits] = useState<number>(0);
  const [marginalRateIls, setMarginalRateIls] = useState<number>(0);
  const [otherCostsIls, setOtherCostsIls] = useState<number>(0);

  const [periodTab, setPeriodTab] = useState<PeriodTab>("monthly");
  const [orgSim, setOrgSim] = useState<OrgScaleSimulationResponse | null>(null);
  const [simStale, setSimStale] = useState<boolean>(false);
  const [simError, setSimError] = useState<string | null>(null);
  const reqSeqRef = useRef<number>(0);

  const totalWorkstations = weakCount + strongCount + protectedCount + unclassifiedCount;

  // Live debounced Placement Compare (/api/v2/energy/compare)
  useEffect(() => {
    const seq = ++cmpSeqRef.current;
    const timer = window.setTimeout(() => {
      setCmpLoading(true);
      onComparePlacements({
        task_type: cmpTaskType,
        item_count: Math.max(1, cmpItemCount),
        useful_core_hours: Math.max(0.5, cmpCoreHours),
        tariff_ils_per_kwh: policy.tariff_ils_per_kwh,
        on_prem_pue: cmpOnPremPue,
        data_transfer_allowed_to_cloud: cmpCloudAllowed,
      })
        .then((res) => {
          if (cmpSeqRef.current === seq) {
            setCmpResult(res);
            setCmpLoading(false);
            setCmpError(null);
          }
        })
        .catch((err) => {
          if (cmpSeqRef.current === seq) {
            setCmpLoading(false);
            setCmpError(err instanceof Error ? err.message : "שגיאה בחישוב השוואת המיקומים.");
          }
        });
    }, 150);
    return () => window.clearTimeout(timer);
  }, [
    cmpTaskType,
    cmpItemCount,
    cmpCoreHours,
    cmpOnPremPue,
    cmpCloudAllowed,
    policy.tariff_ils_per_kwh,
    onComparePlacements,
  ]);

  const applyPreset = (key: keyof typeof PRESETS) => {
    const p = PRESETS[key];
    setPresetKey(key);
    setIsHypothetical(p.isHypothetical);
    setWeakCount(p.weak);
    setStrongCount(p.strong);
    setProtectedCount(p.protectedCount);
    setUnclassifiedCount(p.unclassified);
    setAddedInfraKwh(p.infraKwh);
  };

  useEffect(() => {
    const mySeq = ++reqSeqRef.current;
    const timer = window.setTimeout(() => {
      setSimStale(true);
      const payload: FinancialSimulationRequestV2 = {
        schema_version: "v2",
        scenario_preset: presetKey,
        is_hypothetical: isHypothetical,
        total_workstations: totalWorkstations,
        eligible_weak_count: weakCount,
        protected_count: protectedCount,
        eligible_strong_count: strongCount,
        unclassified_count: unclassifiedCount,
        days: daysPerMonth,
        months_per_year: 12,
        successful_off_fraction: successfulOffPct / 100,
        hours_off: hoursOff,
        baseline_weak_w: baselineWeakW,
        off_w: Math.min(offW, baselineWeakW),
        available_fraction: availablePct / 100,
        idle_window_hours: idleWindowHours,
        offered_cores_per_pc: offeredCoresPerPc,
        usable_ram_gib_per_pc: 8,
        utilized_fraction: utilizedPct / 100,
        useful_fraction: usefulPct / 100,
        compute_w: Math.max(computeW, donorBaselineW),
        donor_baseline_w: donorBaselineW,
        verified_gpu_hours: 0,
        added_infrastructure_kwh: addedInfraKwh,
        tariff_ils_per_kwh: simTariff,
        displaced_equivalent_units: displacedUnits,
        validated_marginal_rate_ils: marginalRateIls,
        other_incremental_costs_ils: otherCostsIls,
      };
      onSimulateOrgScale(payload)
        .then((res) => {
          if (reqSeqRef.current === mySeq) {
            setOrgSim(res);
            setSimStale(false);
            setSimError(null);
          }
        })
        .catch((err) => {
          if (reqSeqRef.current === mySeq) {
            setSimStale(false);
            setSimError(err instanceof Error ? err.message : "שגיאה בחישוב הסימולציה.");
          }
        });
    }, 150);
    return () => {
      window.clearTimeout(timer);
    };
  }, [
    presetKey,
    isHypothetical,
    totalWorkstations,
    weakCount,
    protectedCount,
    strongCount,
    unclassifiedCount,
    daysPerMonth,
    successfulOffPct,
    hoursOff,
    baselineWeakW,
    offW,
    availablePct,
    idleWindowHours,
    offeredCoresPerPc,
    utilizedPct,
    usefulPct,
    computeW,
    donorBaselineW,
    addedInfraKwh,
    simTariff,
    displacedUnits,
    marginalRateIls,
    otherCostsIls,
    onSimulateOrgScale,
  ]);

  const displayedSnapshots = chartPaused ? frozenSnapshots : energySnapshots;

  const togglePause = () => {
    if (!chartPaused) {
      setFrozenSnapshots(energySnapshots);
      setChartPaused(true);
    } else {
      setChartPaused(false);
    }
  };

  const latestSnap = energySnapshots[energySnapshots.length - 1];
  const actualWatts =
    latestSnap?.actual_watts ??
    nodes.reduce((sum, n) => sum + (n.status === "offline" ? 0 : n.estimated_watts), 0);
  const baselineWatts =
    latestSnap?.baseline_watts ??
    nodes.reduce(
      (sum, n) => sum + (n.status === "user_active" ? n.estimated_watts : n.idle_watts),
      0
    );

  const wattsDiff = baselineWatts - actualWatts;
  const savingsPct = baselineWatts > 0 ? (wattsDiff / baselineWatts) * 100 : 0;
  const netSavedKwh = accounting?.net_saved_kwh ?? latestSnap?.cumulative_saved_kwh ?? 0;
  const netIls = accounting?.net_electricity_ils ?? latestSnap?.cumulative_savings_ils ?? 0;
  const grossShutdownKwh = accounting?.gross_shutdown_saved_kwh ?? 0;
  const extraComputeKwh = accounting?.extra_compute_kwh ?? 0;
  const coveragePct = accounting?.avg_coverage_pct ?? latestSnap?.coverage_pct ?? 100;

  const rankedNodes = useMemo(
    () => [...nodes].sort((a, b) => b.efficiency_docs_per_wh - a.efficiency_docs_per_wh),
    [nodes]
  );
  const maxEff = Math.max(500, ...rankedNodes.map((n) => n.efficiency_docs_per_wh));

  const handleSaveTariff = async (e: React.FormEvent) => {
    e.preventDefault();
    const parsed = parseFloat(tariffInput);
    if (!Number.isFinite(parsed) || parsed <= 0) return;
    setSavingTariff(true);
    try {
      await onUpdateTariff(parsed);
      setSimTariff(parsed);
      setTariffDialogOpen(false);
    } finally {
      setSavingTariff(false);
    }
  };

  const activePeriod =
    periodTab === "daily"
      ? orgSim?.daily
      : periodTab === "annual"
        ? orgSim?.annual
        : orgSim?.monthly;

  return (
    <div className="cg-page">
      <div className="cg-page-scroll">
        <div className="cg-wrap">
          {/* Compact Inline Scope & 20k Model Trigger Bar (No Redundant Page Header) */}
          <div className="mb-3.5 flex flex-wrap items-center justify-between gap-2.5">
            {sites.length > 1 ? (
              <div className="cg-seg" role="group" aria-label="סינון אנרגיה לפי אתר">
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
            ) : (
              <div />
            )}

            <Button
              variant="secondary"
              size="sm"
              icon={<Building2 className="h-4 w-4" />}
              onClick={onOpenEnterprise20k}
            >
              אומדן ארגוני 20,000 עמדות (היפותטי)
            </Button>
          </div>

          {/* Top Asymmetric Split: Cluster Power Chart + Interval-Locked Accounting Card */}
          <div className="cg-split">
            <section className="cg-panel cg-figure-panel">
              <div className="cg-measure-hd">
                <h2 className="cg-h2">
                  הספק האשכול ({siteLabelHe(siteScope)})
                  {chartPaused && (
                    <span className="ms-2 text-[13px] font-normal text-[var(--warn)]">(מושהה)</span>
                  )}
                </h2>
                <div className="flex flex-wrap items-center gap-3">
                  <div className="cg-key mt-0">
                    <span>
                      <i aria-hidden="true" />
                      בפועל (מודל)
                    </span>
                    <span>
                      <i className="dashed" aria-hidden="true" />
                      ללא ניהול <Ltr>{Math.round(baselineWatts)} W</Ltr>
                    </span>
                  </div>
                  <Button
                    variant="secondary"
                    size="sm"
                    icon={chartPaused ? <Play className="h-3.5 w-3.5" /> : <Pause className="h-3.5 w-3.5" />}
                    onClick={togglePause}
                  >
                    {chartPaused ? "המשך עדכון" : "השהיית גרף"}
                  </Button>
                </div>
              </div>

              <div className="cg-measures">
                <bdi className="cg-value" dir="ltr">
                  {Math.round(actualWatts)} <span className="cg-unit">W</span>
                </bdi>

                <div className="flex items-center gap-[9px]">
                  {baselineWatts > 0 && savingsPct > 0.2 ? (
                    <>
                      <span className="cg-tick">
                        <ArrowDownRight className="h-[17px] w-[17px]" aria-hidden="true" />
                        {savingsPct.toFixed(1)}%
                      </span>
                      <span className="cg-note">פחות מהספק הבסיס</span>
                    </>
                  ) : baselineWatts > 0 && savingsPct < -0.2 ? (
                    <>
                      <span className="cg-tick warn">
                        <ArrowUpRight className="h-[17px] w-[17px]" aria-hidden="true" />
                        {Math.abs(savingsPct).toFixed(1)}%
                      </span>
                      <span className="cg-note">מעל הספק הבסיס</span>
                    </>
                  ) : (
                    <span className="cg-note">זהה להספק הבסיס</span>
                  )}
                </div>
              </div>

              <PowerChart
                snapshots={displayedSnapshots}
                powerCapWatts={policy.max_cluster_power_watts}
              />
            </section>

            <section className="cg-panel flex flex-col justify-between px-[var(--pad)] py-[23px]">
              <div>
                <div className="flex items-center justify-between gap-2">
                  <h2 className="cg-h2">מאזן חשמל נטו מצטבר</h2>
                  {isAdmin && (
                    <Button
                      variant="secondary"
                      size="sm"
                      icon={<Settings2 className="h-4 w-4" />}
                      onClick={() => {
                        setTariffInput(policy.tariff_ils_per_kwh.toFixed(2));
                        setTariffDialogOpen(true);
                      }}
                    >
                      תעריף חשמל
                    </Button>
                  )}
                </div>
                <div className="cg-measures">
                  <bdi
                    className={`cg-value ${netIls < 0 ? "text-[var(--bad)]" : ""}`}
                    dir="ltr"
                  >
                    {netIls >= 0 ? "" : "-"}₪{Math.abs(netIls).toFixed(4)}
                  </bdi>
                </div>
              </div>

              <div className="mt-3">
                <div className="cg-pair">
                  <span>חיסכון גולמי מכיבוי עמדות חלשות</span>
                  <Ltr className="text-[var(--good)]">+{grossShutdownKwh.toFixed(4)} kWh</Ltr>
                </div>
                <div className="cg-pair">
                  <span>תוספת חשמל מעיבוד מבוזר</span>
                  <Ltr className="text-[var(--warn)]">-{extraComputeKwh.toFixed(4)} kWh</Ltr>
                </div>
                <div className="cg-pair">
                  <span>חיסכון נטו באנרגיה</span>
                  <b className={netSavedKwh >= 0 ? "text-[var(--good)]" : "text-[var(--bad)]"}>
                    <Ltr>{netSavedKwh.toFixed(4)} kWh</Ltr>
                  </b>
                </div>
                <div className="cg-pair">
                  <span>כיסוי מדידה / תעריף דוגמה</span>
                  <Ltr>
                    {coveragePct.toFixed(0)}% · ₪{policy.tariff_ils_per_kwh.toFixed(2)}/kWh
                  </Ltr>
                </div>
              </div>
            </section>
          </div>

          {/* V2 Placement Energy Comparator (/api/v2/energy/compare) */}
          <section className="cg-panel cg-gap-top p-[var(--pad)]">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--rule)] pb-4">
              <div>
                <h2 className="cg-h2 flex items-center gap-2">
                  <Scale className="h-5 w-5 text-[var(--accent)]" aria-hidden="true" />
                  השוואת מיקום הרצה (שרת DC מול ComputeGrid מול שעות שפל מול ענן)
                </h2>
                <p className="mt-0.5 text-[13px] text-[var(--muted)]">
                  השוואה שקופה תחת הנחות מפורשות כולל אכיפת מקומיות נתונים (<Ltr>Data Locality</Ltr>).
                </p>
              </div>
              {cmpLoading && <span className="text-[12.5px] text-[var(--soft)]">מחשב...</span>}
            </div>

            <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-5">
              <label className="block text-[12.5px] text-[var(--muted)]">
                סוג עומס
                <select
                  value={cmpTaskType}
                  onChange={(e) => setCmpTaskType(e.target.value as TaskType)}
                  className="cg-input mt-1 w-full py-1.5 text-[13px]"
                >
                  {ALL_TASK_TYPES.map((t) => (
                    <option key={t} value={t}>
                      {taskTypeLabelHe(t)}
                    </option>
                  ))}
                </select>
              </label>

              <label className="block text-[12.5px] text-[var(--muted)]">
                שעות ליבה שימושיות
                <input
                  type="number"
                  step="1"
                  min={1}
                  max={10000}
                  value={cmpCoreHours}
                  onChange={(e) => setCmpCoreHours(Math.max(1, Number(e.target.value) || 10))}
                  dir="ltr"
                  className="cg-input mt-1 w-full py-1.5 text-left"
                />
              </label>

              <label className="block text-[12.5px] text-[var(--muted)]">
                כמות יחידות
                <input
                  type="number"
                  min={1}
                  max={50000}
                  value={cmpItemCount}
                  onChange={(e) => setCmpItemCount(Math.max(1, Number(e.target.value) || 100))}
                  dir="ltr"
                  className="cg-input mt-1 w-full py-1.5 text-left"
                />
              </label>

              <label className="block text-[12.5px] text-[var(--muted)]">
                PUE שרת מקומי
                <input
                  type="number"
                  step="0.05"
                  min={1.0}
                  max={3.0}
                  value={cmpOnPremPue}
                  onChange={(e) => setCmpOnPremPue(Math.max(1.0, Math.min(3.0, Number(e.target.value) || 1.55)))}
                  dir="ltr"
                  className="cg-input mt-1 w-full py-1.5 text-left"
                />
              </label>

              <label className="flex flex-col justify-between rounded-[8px] border border-[var(--rule)] bg-[var(--wash)] px-3 py-2 text-[12.5px] text-[var(--ink)]">
                <span>העברת מידע לענן</span>
                <span className="mt-1 inline-flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={cmpCloudAllowed}
                    onChange={(e) => setCmpCloudAllowed(e.target.checked)}
                  />
                  <span className="text-[12px] text-[var(--muted)]">
                    {cmpCloudAllowed ? "מותר במדיניות" : "חסום (מקומיות)"}
                  </span>
                </span>
              </label>
            </div>

            {cmpError && (
              <div role="alert" className="mt-3 rounded-[8px] border border-[var(--badline)] p-3 text-[13px] text-[var(--bad)]">
                {cmpError}
              </div>
            )}

            {cmpResult && (
              <div className="mt-4 space-y-3">
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
                  {/* 1. On-Prem Server */}
                  <div
                    className={`rounded-[10px] border p-3.5 ${
                      cmpResult.recommended_decision === "keep_local"
                        ? "border-[var(--accent)] bg-[var(--tint)]"
                        : "border-[var(--line)] bg-[var(--wash)]"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[13px] font-semibold text-[var(--ink)]">שרת מקומי (DC)</span>
                      {cmpResult.recommended_decision === "keep_local" && (
                        <span className="cg-pill blue text-[11px]">מומלץ</span>
                      )}
                    </div>
                    <div className="mt-2 text-[22px] font-bold text-[var(--ink)]">
                      <Ltr>₪{cmpResult.on_prem_server.estimated_cost_ils.toFixed(3)}</Ltr>
                    </div>
                    <div className="mt-0.5 text-[12.5px] text-[var(--muted)]">
                      <Ltr>{cmpResult.on_prem_server.estimated_kwh.toFixed(3)} kWh</Ltr> (כולל PUE)
                    </div>
                  </div>

                  {/* 2. ComputeGrid Endpoint Offload */}
                  <div
                    className={`rounded-[10px] border p-3.5 ${
                      cmpResult.recommended_decision === "offload_computegrid"
                        ? "border-[var(--ok)] bg-[color-mix(in_srgb,var(--ok)_7%,var(--paper))]"
                        : "border-[var(--line)] bg-[var(--wash)]"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[13px] font-semibold text-[var(--ink)]">עמדות ComputeGrid</span>
                      {cmpResult.recommended_decision === "offload_computegrid" ? (
                        <span className="cg-pill ok text-[11px]">
                          <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                          מומלץ
                        </span>
                      ) : !cmpResult.endpoint_offload.feasible ? (
                        <span className="cg-pill bad text-[11px]">אין תורמות</span>
                      ) : null}
                    </div>
                    <div className="mt-2 text-[22px] font-bold text-[var(--good)]">
                      <Ltr>₪{cmpResult.endpoint_offload.estimated_cost_ils.toFixed(3)}</Ltr>
                    </div>
                    <div className="mt-0.5 text-[12.5px] text-[var(--muted)]">
                      <Ltr>{cmpResult.endpoint_offload.estimated_kwh.toFixed(3)} kWh</Ltr> · חיסכון:{" "}
                      <Ltr
                        className={
                          cmpResult.endpoint_offload.net_saved_kwh_vs_on_prem >= 0
                            ? "font-semibold text-[var(--good)]"
                            : "font-semibold text-[var(--bad)]"
                        }
                      >
                        {cmpResult.endpoint_offload.net_saved_kwh_vs_on_prem >= 0 ? "+" : ""}
                        {cmpResult.endpoint_offload.net_saved_kwh_vs_on_prem.toFixed(3)} kWh
                      </Ltr>
                    </div>
                    {cmpResult.endpoint_offload.selected_nodes.length > 0 && (
                      <div className="mt-1.5 truncate text-[11.5px] text-[var(--soft)]">
                        מועמדות: <Ltr>{cmpResult.endpoint_offload.selected_nodes.join(", ")}</Ltr>
                      </div>
                    )}
                  </div>

                  {/* 3. Defer to Off-Peak */}
                  <div className="rounded-[10px] border border-[var(--line)] bg-[var(--wash)] p-3.5">
                    <div className="text-[13px] font-semibold text-[var(--ink)]">דחייה לשעות שפל</div>
                    <div className="mt-2 text-[22px] font-bold text-[var(--ink)]">
                      {cmpResult.defer_to_offpeak.estimated_cost_ils != null ? (
                        <Ltr>₪{cmpResult.defer_to_offpeak.estimated_cost_ils.toFixed(3)}</Ltr>
                      ) : (
                        "—"
                      )}
                    </div>
                    <div className="mt-0.5 text-[12.5px] text-[var(--muted)]">
                      תעריף שפל: <Ltr>₪{cmpResult.defer_to_offpeak.offpeak_tariff_ils_per_kwh.toFixed(2)}/kWh</Ltr>
                    </div>
                  </div>

                  {/* 4. Cloud (Data Locality Enforced!) */}
                  <div
                    className={`rounded-[10px] border p-3.5 ${
                      !cmpResult.cloud.allowed
                        ? "border-[var(--badline)] bg-[color-mix(in_srgb,var(--bad)_5%,var(--paper))]"
                        : "border-[var(--line)] bg-[var(--wash)]"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[13px] font-semibold text-[var(--ink)]">ענן חיצוני (Cloud)</span>
                      {!cmpResult.cloud.allowed && (
                        <span className="cg-pill bad text-[11px]">
                          <CloudOff className="h-3 w-3" aria-hidden="true" />
                          חסום
                        </span>
                      )}
                    </div>
                    {cmpResult.cloud.allowed && cmpResult.cloud.estimated_cost_ils != null ? (
                      <>
                        <div className="mt-2 text-[22px] font-bold text-[var(--ink)]">
                          <Ltr>₪{cmpResult.cloud.estimated_cost_ils.toFixed(3)}</Ltr>
                        </div>
                        <div className="mt-0.5 text-[12px] text-[var(--muted)]">
                          עיבוד <Ltr>₪{cmpResult.cloud.compute_cost_ils?.toFixed(2)}</Ltr> + Egress{" "}
                          <Ltr>₪{cmpResult.cloud.egress_cost_ils?.toFixed(2)}</Ltr>
                        </div>
                      </>
                    ) : (
                      <div className="mt-2 text-[12.5px] leading-snug text-[var(--bad)]">
                        חסום עקב מקומיות נתונים (<Ltr>{cmpResult.cloud.reason_code}</Ltr>)
                      </div>
                    )}
                  </div>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-[var(--rule)] bg-[var(--wash)] px-3.5 py-2.5 text-[13px]">
                  <span className="text-[var(--ink)]">{renderMixedHebrew(cmpResult.reason_he)}</span>
                  <Ltr className="text-[11.5px] text-[var(--soft)]">{cmpResult.formula}</Ltr>
                </div>
              </div>
            )}
          </section>

          {/* Node Efficiency Ranking Table (Pinned Header + Sticky Table Column Headers) */}
          <section className="cg-panel cg-gap-top overflow-hidden">
            <div className="cg-panel-head">
              <h2 className="cg-h2">יעילות ומצב אנרגטי לפי עמדה</h2>
              <span className="cg-note">מסמכים לכל ואט־שעה (פרופיל מידול)</span>
            </div>

            <div className="cg-table-frame cg-table-bounded">
              <table className="cg-table" aria-label="דירוג יעילות לפי עמדה">
                <thead>
                  <tr>
                    <th>עמדה</th>
                    <th>אתר וקבוצה</th>
                    <th>מצב תפעולי</th>
                    <th>
                      <span className="inline-flex items-center gap-1.5">
                        יעילות <Ltr>docs/Wh</Ltr>
                        <ArrowDown className="h-[13px] w-[13px] text-[var(--accent)]" aria-hidden="true" />
                      </span>
                    </th>
                    <th>ניצול מעבד</th>
                    <th className="end">הספק נוכחי</th>
                  </tr>
                </thead>
                <tbody>
                  {rankedNodes.map((n) => {
                    const op = resolveOperationalState(n);
                    const ds = nodeDisplayState(n);
                    const isProt = op === "protected";
                    const effPct = Math.min(100, Math.round((n.efficiency_docs_per_wh / maxEff) * 100));
                    const watts = n.status === "offline" ? 0 : Math.round(n.estimated_watts);
                    return (
                      <tr
                        key={n.node_id}
                        className="cg-row-click"
                        onClick={() => onSelectNode(n.node_id)}
                      >
                        <td>
                          <div className="cg-station">
                            <span className="cg-station-name">{shortStationDisplayName(n.display_name_he)}</span>
                            <Ltr className="cg-station-id">{n.node_id}</Ltr>
                            {isProt && (
                              <span className="inline-flex items-center gap-[5px] text-[13px] font-medium text-[var(--warn)]">
                                <ShieldCheck className="h-4 w-4" aria-hidden="true" />
                                מוגנת
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="text-[13px] text-[var(--muted)]">
                          {siteLabelHe(n.site_id)} · {policyGroupLabelHe(n.policy_group)}
                        </td>
                        <td>
                          <span className={`cg-status ${op === "unhealthy" ? "font-medium text-[var(--bad)]" : ""}`}>
                            <i className={`cg-dot ${ds.dotClass}`} aria-hidden="true" />
                            {ds.labelShort}
                          </span>
                        </td>
                        <td>
                          <div className="cg-minibar">
                            <span className="cg-rail" aria-hidden="true">
                              <i style={{ width: `${effPct}%` }} />
                            </span>
                            <Ltr>{Math.round(n.efficiency_docs_per_wh)}</Ltr>
                          </div>
                        </td>
                        <td>
                          <Ltr>{Math.round(n.cpu_percent)}%</Ltr>
                        </td>
                        <td className="end">
                          <Ltr>{watts} W</Ltr>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>

          {/* Repaired v2 Disjoint Financial & Capacity Simulator */}
          <section className="cg-panel cg-gap-top p-[var(--pad)]">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--rule)] pb-4">
              <div>
                <h2 className="cg-h2">סימולטור קיבולת וחיסכון נטו (מודל מפריד v2)</h2>
                <p className="mt-0.5 text-[13px] text-[var(--muted)]">
                  חישוב מופרד ללא כפילויות: עמדות חלשות לכיבוי, עמדות חזקות לעיבוד ועמדות מוגנות. הסימולטור אינו משנה את המדיניות החיה.
                </p>
              </div>

              <div className="cg-seg" role="group" aria-label="תבניות תרחיש מהירות">
                {(Object.keys(PRESETS) as Array<keyof typeof PRESETS>).map((k) => (
                  <button
                    key={k}
                    type="button"
                    onClick={() => applyPreset(k)}
                    className={presetKey === k ? "on" : ""}
                  >
                    {PRESETS[k].label}
                  </button>
                ))}
              </div>
            </div>

            <div className="mt-6 grid grid-cols-1 gap-8 lg:grid-cols-2">
              {/* 3 Compact Input Groups */}
              <div className="space-y-5">
                <div className="rounded-[10px] border border-[var(--rule)] bg-[var(--wash)] p-4">
                  <div className="mb-3 flex items-center justify-between">
                    <span className="text-[14px] font-semibold text-[var(--ink)]">1. הרכב צי העמדות (קבוצות זרות)</span>
                    <span className="text-[13px] text-[var(--muted)]">
                      סה״כ <Ltr className="font-semibold text-[var(--ink)]">{totalWorkstations.toLocaleString("en-US")}</Ltr>
                    </span>
                  </div>
                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                    <label className="block text-[12px] text-[var(--muted)]">
                      חלשות (כיבוי)
                      <input
                        type="number"
                        min={0}
                        max={250000}
                        value={weakCount}
                        onChange={(e) => {
                          setPresetKey("custom");
                          setWeakCount(Math.max(0, Number(e.target.value) || 0));
                        }}
                        dir="ltr"
                        className="cg-input mt-1 w-full py-1.5 text-left"
                      />
                    </label>
                    <label className="block text-[12px] text-[var(--muted)]">
                      כשירות (עיבוד)
                      <input
                        type="number"
                        min={0}
                        max={250000}
                        value={strongCount}
                        onChange={(e) => {
                          setPresetKey("custom");
                          setStrongCount(Math.max(0, Number(e.target.value) || 0));
                        }}
                        dir="ltr"
                        className="cg-input mt-1 w-full py-1.5 text-left"
                      />
                    </label>
                    <label className="block text-[12px] text-[var(--muted)]">
                      מוגנות
                      <input
                        type="number"
                        min={0}
                        max={250000}
                        value={protectedCount}
                        onChange={(e) => {
                          setPresetKey("custom");
                          setProtectedCount(Math.max(0, Number(e.target.value) || 0));
                        }}
                        dir="ltr"
                        className="cg-input mt-1 w-full py-1.5 text-left"
                      />
                    </label>
                    <label className="block text-[12px] text-[var(--muted)]">
                      תקולות / אחר
                      <input
                        type="number"
                        min={0}
                        max={250000}
                        value={unclassifiedCount}
                        onChange={(e) => {
                          setPresetKey("custom");
                          setUnclassifiedCount(Math.max(0, Number(e.target.value) || 0));
                        }}
                        dir="ltr"
                        className="cg-input mt-1 w-full py-1.5 text-left"
                      />
                    </label>
                  </div>
                </div>

                <div className="rounded-[10px] border border-[var(--rule)] bg-[var(--wash)] p-4 space-y-3">
                  <div className="text-[14px] font-semibold text-[var(--ink)]">2. כיבוי מקומי לעמדות חלשות</div>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <label className="block">
                      <div className="mb-1 flex justify-between text-[13px]">
                        <span className="text-[var(--muted)]">שיעור הצלחת כיבוי</span>
                        <Ltr className="font-semibold text-[var(--ink)]">{successfulOffPct}%</Ltr>
                      </div>
                      <input
                        type="range"
                        min={0}
                        max={100}
                        step={5}
                        value={successfulOffPct}
                        onChange={(e) => setSuccessfulOffPct(Number(e.target.value))}
                        className="cg-slider w-full"
                      />
                    </label>
                    <label className="block">
                      <div className="mb-1 flex justify-between text-[13px]">
                        <span className="text-[var(--muted)]">שעות כיבוי ליום</span>
                        <Ltr className="font-semibold text-[var(--ink)]">{hoursOff} h</Ltr>
                      </div>
                      <input
                        type="range"
                        min={0}
                        max={18}
                        step={1}
                        value={hoursOff}
                        onChange={(e) => setHoursOff(Number(e.target.value))}
                        className="cg-slider w-full"
                      />
                    </label>
                    <label className="block">
                      <div className="mb-1 flex justify-between text-[13px]">
                        <span className="text-[var(--muted)]">הספק סרק בסיס</span>
                        <Ltr className="font-semibold text-[var(--ink)]">{baselineWeakW} W</Ltr>
                      </div>
                      <input
                        type="range"
                        min={10}
                        max={100}
                        step={2}
                        value={baselineWeakW}
                        onChange={(e) => setBaselineWeakW(Number(e.target.value))}
                        className="cg-slider w-full"
                      />
                    </label>
                    <label className="block">
                      <div className="mb-1 flex justify-between text-[13px]">
                        <span className="text-[var(--muted)]">הספק במצב כבוי</span>
                        <Ltr className="font-semibold text-[var(--ink)]">{Math.min(offW, baselineWeakW)} W</Ltr>
                      </div>
                      <input
                        type="range"
                        min={0}
                        max={20}
                        step={1}
                        value={offW}
                        onChange={(e) => setOffW(Number(e.target.value))}
                        className="cg-slider w-full"
                      />
                    </label>
                  </div>
                </div>

                <div className="rounded-[10px] border border-[var(--rule)] bg-[var(--wash)] p-4 space-y-3">
                  <div className="text-[14px] font-semibold text-[var(--ink)]">3. תרומת מחשוב בעמדות חזקות</div>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <label className="block">
                      <div className="mb-1 flex justify-between text-[13px]">
                        <span className="text-[var(--muted)]">זמינות עמדות חזקות</span>
                        <Ltr className="font-semibold text-[var(--ink)]">{availablePct}%</Ltr>
                      </div>
                      <input
                        type="range"
                        min={0}
                        max={100}
                        step={5}
                        value={availablePct}
                        onChange={(e) => setAvailablePct(Number(e.target.value))}
                        className="cg-slider w-full"
                      />
                    </label>
                    <label className="block">
                      <div className="mb-1 flex justify-between text-[13px]">
                        <span className="text-[var(--muted)]">ניצולת עבודה בפועל</span>
                        <Ltr className="font-semibold text-[var(--ink)]">{utilizedPct}%</Ltr>
                      </div>
                      <input
                        type="range"
                        min={0}
                        max={100}
                        step={5}
                        value={utilizedPct}
                        onChange={(e) => setUtilizedPct(Number(e.target.value))}
                        className="cg-slider w-full"
                      />
                    </label>
                    <label className="block">
                      <div className="mb-1 flex justify-between text-[13px]">
                        <span className="text-[var(--muted)]">חלון פנוי ביום / ליבות לעמדה</span>
                        <Ltr className="font-semibold text-[var(--ink)]">
                          {idleWindowHours}h · {offeredCoresPerPc}C
                        </Ltr>
                      </div>
                      <div className="grid grid-cols-2 gap-2">
                        <input
                          type="range"
                          min={1}
                          max={16}
                          step={1}
                          value={idleWindowHours}
                          onChange={(e) => setIdleWindowHours(Number(e.target.value))}
                          className="cg-slider w-full"
                          aria-label="חלון פנוי בשעות"
                        />
                        <input
                          type="range"
                          min={1}
                          max={16}
                          step={1}
                          value={offeredCoresPerPc}
                          onChange={(e) => setOfferedCoresPerPc(Number(e.target.value))}
                          className="cg-slider w-full"
                          aria-label="ליבות מוצעות לעמדה"
                        />
                      </div>
                    </label>
                    <label className="block">
                      <div className="mb-1 flex justify-between text-[13px]">
                        <span className="text-[var(--muted)]">הספק בעיבוד / סרק (תורמת)</span>
                        <Ltr className="font-semibold text-[var(--ink)]">
                          {Math.max(computeW, donorBaselineW)}W / {donorBaselineW}W
                        </Ltr>
                      </div>
                      <div className="grid grid-cols-2 gap-2">
                        <input
                          type="range"
                          min={40}
                          max={250}
                          step={5}
                          value={computeW}
                          onChange={(e) => setComputeW(Number(e.target.value))}
                          className="cg-slider w-full"
                          aria-label="הספק בעיבוד"
                        />
                        <input
                          type="range"
                          min={20}
                          max={120}
                          step={5}
                          value={donorBaselineW}
                          onChange={(e) => setDonorBaselineW(Number(e.target.value))}
                          className="cg-slider w-full"
                          aria-label="הספק בסיס תורמת"
                        />
                      </div>
                    </label>
                  </div>
                </div>

                <details className="cg-details mt-0">
                  <summary>הנחות מתקדמות (תקורת שער/שרת, ימי עבודה, עלויות נוספות ותעריף סימולציה)</summary>
                  <div className="mt-3 grid grid-cols-2 gap-3 text-[13px] sm:grid-cols-3">
                    <label className="block text-[var(--muted)]">
                      תקורת תשתית (<Ltr>kWh</Ltr>/חודש)
                      <input
                        type="number"
                        step="0.2"
                        min={0}
                        value={addedInfraKwh}
                        onChange={(e) => setAddedInfraKwh(Math.max(0, Number(e.target.value) || 0))}
                        dir="ltr"
                        className="cg-input mt-1 w-full py-1 text-left"
                      />
                    </label>
                    <label className="block text-[var(--muted)]">
                      ימי עבודה בחודש
                      <input
                        type="number"
                        min={1}
                        max={31}
                        value={daysPerMonth}
                        onChange={(e) => setDaysPerMonth(Math.max(1, Math.min(31, Number(e.target.value) || 22)))}
                        dir="ltr"
                        className="cg-input mt-1 w-full py-1 text-left"
                      />
                    </label>
                    <label className="block text-[var(--muted)]">
                      יעילות שימושית (<Ltr>%</Ltr>)
                      <input
                        type="number"
                        min={10}
                        max={100}
                        value={usefulPct}
                        onChange={(e) => setUsefulPct(Math.max(10, Math.min(100, Number(e.target.value) || 90)))}
                        dir="ltr"
                        className="cg-input mt-1 w-full py-1 text-left"
                      />
                    </label>
                    <label className="block text-[var(--muted)]">
                      תעריף סימולציה (<Ltr>₪/kWh</Ltr>)
                      <input
                        type="number"
                        step="0.01"
                        min={0.05}
                        max={20}
                        value={simTariff}
                        onChange={(e) => setSimTariff(Math.max(0.05, Number(e.target.value) || 0.62))}
                        dir="ltr"
                        className="cg-input mt-1 w-full py-1 text-left"
                      />
                    </label>
                    <label className="block text-[var(--muted)]">
                      יחידות מחשוב חלופיות
                      <input
                        type="number"
                        min={0}
                        value={displacedUnits}
                        onChange={(e) => setDisplacedUnits(Math.max(0, Number(e.target.value) || 0))}
                        dir="ltr"
                        className="cg-input mt-1 w-full py-1 text-left"
                      />
                    </label>
                    <label className="block text-[var(--muted)]">
                      תעריף שולי מאומת (<Ltr>₪</Ltr>)
                      <input
                        type="number"
                        step="0.01"
                        min={0}
                        value={marginalRateIls}
                        onChange={(e) => setMarginalRateIls(Math.max(0, Number(e.target.value) || 0))}
                        dir="ltr"
                        className="cg-input mt-1 w-full py-1 text-left"
                      />
                    </label>
                    <label className="block text-[var(--muted)]">
                      עלויות תוספתיות (<Ltr>₪</Ltr>/חודש)
                      <input
                        type="number"
                        step="1"
                        min={0}
                        value={otherCostsIls}
                        onChange={(e) => setOtherCostsIls(Math.max(0, Number(e.target.value) || 0))}
                        dir="ltr"
                        className="cg-input mt-1 w-full py-1 text-left"
                      />
                    </label>
                  </div>
                </details>
              </div>

              {/* Transparent Outputs Column */}
              <div className="flex flex-col justify-between rounded-[12px] border border-[var(--line)] bg-[var(--wash)] p-5">
                <div>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[14px] font-medium text-[var(--muted)]">
                      תוצאות סימולציה {simStale && "(מחשב...)"}
                    </span>
                    <div className="cg-seg" role="group" aria-label="תקופת הצגה">
                      {(
                        [
                          { k: "daily", l: "יומי" },
                          { k: "monthly", l: "חודשי" },
                          { k: "annual", l: "שנתי" },
                        ] as Array<{ k: PeriodTab; l: string }>
                      ).map((t) => (
                        <button
                          key={t.k}
                          type="button"
                          onClick={() => setPeriodTab(t.k)}
                          className={periodTab === t.k ? "on" : ""}
                        >
                          {t.l}
                        </button>
                      ))}
                    </div>
                  </div>

                  {simError && (
                    <div
                      role="alert"
                      className="mt-3 rounded-[8px] border border-[var(--badline)] bg-[var(--paper)] px-3 py-2 text-[13px] text-[var(--bad)]"
                    >
                      {simError}
                    </div>
                  )}

                  <div className="mt-4 flex flex-wrap items-baseline justify-between gap-2">
                    <div>
                      <div className="text-[13px] text-[var(--muted)]">
                        מאזן חשמל נטו ({periodTab === "daily" ? "יומי" : periodTab === "annual" ? "שנתי" : "חודשי"})
                      </div>
                      <bdi
                        className={`cg-value text-[34px] ${
                          (activePeriod?.net_electricity_ils ?? 0) < 0 ? "text-[var(--bad)]" : "text-[var(--good)]"
                        }`}
                        dir="ltr"
                      >
                        {activePeriod
                          ? `${activePeriod.net_electricity_ils >= 0 ? "" : "-"}₪${Math.abs(
                              activePeriod.net_electricity_ils
                            ).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
                          : "—"}
                      </bdi>
                    </div>

                    <div className="text-left" dir="ltr">
                      <div className="text-[12px] text-[var(--muted)]" dir="rtl">
                        אנרגיה נטו
                      </div>
                      <div className="text-[18px] font-semibold text-[var(--ink)]">
                        {activePeriod ? `${activePeriod.net_saved_kwh.toLocaleString("en-US")} kWh` : "—"}
                      </div>
                    </div>
                  </div>

                  {orgSim?.negative_net_explanation_he && (
                    <div className="mt-3 flex items-start gap-2 rounded-[8px] border border-[var(--badline)] bg-[var(--paper)] px-3 py-2 text-[13px] text-[var(--bad)]">
                      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                      <span>{orgSim.negative_net_explanation_he}</span>
                    </div>
                  )}
                </div>

                <div className="mt-4">
                  <div className="cg-pair">
                    <span>חיסכון גולמי מכיבוי עמדות חלשות</span>
                    <Ltr className="text-[var(--good)]">
                      {activePeriod ? `+${activePeriod.gross_saved_kwh.toLocaleString("en-US")} kWh` : "—"}
                    </Ltr>
                  </div>
                  <div className="cg-pair">
                    <span>תוספת חשמל מעיבוד בעמדות חזקות</span>
                    <Ltr className="text-[var(--warn)]">
                      {activePeriod ? `-${activePeriod.extra_compute_kwh.toLocaleString("en-US")} kWh` : "—"}
                    </Ltr>
                  </div>
                  <div className="cg-pair">
                    <span>תקורת תשתית שער/שרת</span>
                    <Ltr>
                      {activePeriod ? `-${activePeriod.added_infrastructure_kwh.toLocaleString("en-US")} kWh` : "—"}
                    </Ltr>
                  </div>
                  <div className="cg-pair">
                    <span>שעות ליבה מוצעות / שימושיות בפועל</span>
                    <Ltr className="font-medium text-[var(--ink)]">
                      {activePeriod
                        ? `${activePeriod.offered_core_hours.toLocaleString("en-US")} / ${activePeriod.useful_core_hours.toLocaleString("en-US")}`
                        : "—"}
                    </Ltr>
                  </div>
                  <div className="cg-pair">
                    <span>שעות GPU מאומתות</span>
                    <Ltr>{activePeriod ? `${activePeriod.verified_gpu_hours} GPU-h` : "0 GPU-h"}</Ltr>
                  </div>
                  <div className="cg-pair">
                    <span>תועלת כלכלית נטו כוללת</span>
                    <b
                      className={
                        (activePeriod?.net_benefit_ils ?? 0) >= 0 ? "text-[var(--good)]" : "text-[var(--bad)]"
                      }
                    >
                      <Ltr>
                        {activePeriod
                          ? `${activePeriod.net_benefit_ils >= 0 ? "" : "-"}₪${Math.abs(
                              activePeriod.net_benefit_ils
                            ).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
                          : "—"}
                      </Ltr>
                    </b>
                  </div>
                </div>

                {orgSim && (
                  <div className="mt-4 space-y-1 border-t border-[var(--rule)] pt-3 text-[12.5px] leading-[1.55] text-[var(--soft)]">
                    <p>{orgSim.tariff_note_he}</p>
                    <p>{orgSim.disclaimer_he}</p>
                  </div>
                )}
              </div>
            </div>
          </section>

          <footer className="cg-source">
            <Info className="h-[15px] w-[15px] shrink-0" aria-hidden="true" />
            <span>
              {topologyDisclosureHe ||
                "סביבת הדגמה מקומית. העיבוד מתבצע בפועל. נתוני ההספק וכיבוי העמדות מבוססים על סימולציה."}
            </span>
          </footer>
        </div>
      </div>

      {/* Tariff Settings Modal */}
      <DialogShell
        open={tariffDialogOpen}
        onClose={() => setTariffDialogOpen(false)}
        title="תעריף חשמל (מנהל מערכת)"
      >
        <form onSubmit={handleSaveTariff} className="px-[24px] py-[22px]">
          <div className="flex flex-wrap items-center gap-[15px]">
            <label className="flex items-center gap-[10px] text-[15px] text-[var(--ink)]">
              <span>מחיר לקוט״ש בשקלים</span>
              <input
                type="number"
                step="0.01"
                min="0.05"
                max="10"
                value={tariffInput}
                onChange={(e) => setTariffInput(e.target.value)}
                dir="ltr"
                className="cg-input w-[110px] py-[7px]"
              />
            </label>
          </div>
          <p className="mt-3 text-[13px] text-[var(--muted)]">
            עדכון התעריף חל על מרווחי מדידה עתידיים בלבד ואינו משכתב נתונים היסטוריים שנשמרו.
          </p>
          <div className="mt-[25px] flex flex-wrap items-center justify-between gap-[9px]">
            <Button variant="secondary" onClick={() => setTariffDialogOpen(false)} disabled={savingTariff}>
              ביטול
            </Button>
            <Button
              type="submit"
              variant="primary"
              loading={savingTariff}
              icon={<Check className="h-4 w-4" />}
            >
              עדכון תעריף
            </Button>
          </div>
        </form>
      </DialogShell>
    </div>
  );
};
