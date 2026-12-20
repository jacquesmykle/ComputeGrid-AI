import React, { useEffect, useState } from "react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  Legend,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Building2, Info, Leaf, Pause, Play, Shield, Sliders, Zap } from "lucide-react";
import {
  formatTimeLtr,
  type EnergySnapshot,
  type NodeInfo,
  type OrgScaleSimulationResponse,
  type PolicySettings,
} from "../types";
import { StatusBadge } from "./ui/Badge";
import { Button } from "./ui/Button";
import { Ltr } from "./ui/Ltr";

interface EnergyPanelProps {
  nodes: NodeInfo[];
  energySnapshots: EnergySnapshot[];
  policy: PolicySettings;
  onUpdateTariff: (tariff: number) => Promise<any>;
  onSimulateOrgScale: (params: Record<string, number>) => Promise<OrgScaleSimulationResponse>;
}

const PowerTooltip: React.FC<any> = ({ active, payload, label }) => {
  if (!active || !payload || payload.length === 0) return null;
  return (
    <div
      dir="rtl"
      className="rounded-[8px] border border-[var(--border-default)] bg-elevated px-3 py-2 text-xs shadow-popover"
    >
      <div className="mb-1.5 flex items-center justify-between gap-4 text-[11px] text-ink-muted">
        <span>שעה</span>
        <Ltr mono className="text-ink-primary">
          {label}
        </Ltr>
      </div>
      <div className="space-y-1">
        {payload.map((entry: any) => (
          <div key={entry.dataKey} className="flex items-center justify-between gap-4">
            <span className="flex items-center gap-1.5 text-ink-secondary">
              <span className="h-2 w-2 rounded-full" style={{ backgroundColor: entry.color }} />
              {entry.name}
            </span>
            <Ltr mono className="font-semibold text-ink-primary">
              {entry.value}W
            </Ltr>
          </div>
        ))}
      </div>
    </div>
  );
};

export const EnergyPanel: React.FC<EnergyPanelProps> = ({
  nodes,
  energySnapshots,
  policy,
  onUpdateTariff,
  onSimulateOrgScale,
}) => {
  const [tariffInput, setTariffInput] = useState(policy.tariff_ils_per_kwh);
  const [savingTariff, setSavingTariff] = useState(false);
  const [paused, setPaused] = useState(false);
  const [frozenSnapshots, setFrozenSnapshots] = useState<EnergySnapshot[] | null>(null);

  const [workstations, setWorkstations] = useState(20000);
  const [idlePercent, setIdlePercent] = useState(60);
  const [freeCores, setFreeCores] = useState(4);
  const [idleHours, setIdleHours] = useState(10);
  const [idleWatts, setIdleWatts] = useState(38);
  const [sleepWatts, setSleepWatts] = useState(4);
  const [simResult, setSimResult] = useState<OrgScaleSimulationResponse | null>(null);

  useEffect(() => {
    setTariffInput(policy.tariff_ils_per_kwh);
  }, [policy.tariff_ils_per_kwh]);

  useEffect(() => {
    let cancelled = false;
    onSimulateOrgScale({
      workstations,
      idle_percent: idlePercent,
      free_cores_per_machine: freeCores,
      idle_hours_per_day: idleHours,
      idle_watts: idleWatts,
      sleep_watts: sleepWatts,
      tariff_ils_per_kwh: policy.tariff_ils_per_kwh,
      days_per_month: 30,
    })
      .then((res) => {
        if (!cancelled) setSimResult(res);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [
    workstations,
    idlePercent,
    freeCores,
    idleHours,
    idleWatts,
    sleepWatts,
    policy.tariff_ils_per_kwh,
    onSimulateOrgScale,
  ]);

  const handleTogglePause = () => {
    if (!paused) {
      setFrozenSnapshots(energySnapshots);
      setPaused(true);
    } else {
      setFrozenSnapshots(null);
      setPaused(false);
    }
  };

  const handleSaveTariff = async () => {
    if (Number.isNaN(tariffInput) || tariffInput < 0.05) return;
    setSavingTariff(true);
    try {
      await onUpdateTariff(tariffInput);
    } finally {
      setSavingTariff(false);
    }
  };

  const displaySnapshots = paused && frozenSnapshots ? frozenSnapshots : energySnapshots;
  const chartData = displaySnapshots.map((s) => ({
    time: formatTimeLtr(s.timestamp),
    "הספק בסיס ללא ניהול": Math.round(s.baseline_watts),
    "הספק מנוהל בפועל": Math.round(s.actual_watts),
  }));

  const latest = displaySnapshots[displaySnapshots.length - 1];
  const rankedNodes = [...nodes].sort(
    (a, b) => b.efficiency_docs_per_wh - a.efficiency_docs_per_wh
  );
  const maxEff = Math.max(1, ...rankedNodes.map((n) => n.efficiency_docs_per_wh));

  return (
    <div className="space-y-5">
      {/* Live Power Telemetry (Grafana-grade streaming panel) */}
      <section aria-label="טלמטריית צריכת חשמל חיה" className="panel overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-subtle)] px-4 py-3">
          <div className="flex items-center gap-2.5">
            <Zap className="h-4 w-4 text-[#F59E0B]" aria-hidden="true" />
            <div>
              <h2 className="text-[13px] font-semibold text-ink-primary">
                צריכת חשמל חיה — בסיס ללא ניהול מול אשכול מנוהל
              </h2>
              <p className="text-[11px] text-ink-muted">
                ניטור רציף בוואט (W) בכיוון זמן כרונולוגי (משמאל לימין) עם המרה ל-Wh ול-₪.
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="subtle"
              size="xs"
              onClick={handleTogglePause}
              icon={paused ? <Play className="h-3 w-3 text-[#10B981]" /> : <Pause className="h-3 w-3" />}
            >
              {paused ? "המשך עדכון חי" : "השהה גרף"}
            </Button>

            <div className="flex items-center gap-1.5 rounded-[7px] border border-[var(--border-default)] bg-canvas px-2.5 py-1 text-xs">
              <label htmlFor="tariff-input" className="text-[11px] text-ink-muted">
                תעריף (₪/kWh):
              </label>
              <input
                id="tariff-input"
                type="number"
                step="0.01"
                min="0.10"
                max="5.00"
                value={tariffInput}
                onChange={(e) => setTariffInput(Number(e.target.value))}
                className="h-6 w-14 rounded bg-surface px-1.5 text-center font-mono text-xs text-ink-primary tabular focus:outline-none"
                dir="ltr"
              />
              <Button variant="primary" size="xs" loading={savingTariff} onClick={handleSaveTariff}>
                עדכן
              </Button>
            </div>
          </div>
        </div>

        {/* Hairline 3-Metric Strip */}
        <div className="grid grid-cols-1 divide-y divide-[var(--border-subtle)] border-b border-[var(--border-subtle)] sm:grid-cols-3 sm:divide-x sm:divide-x-reverse sm:divide-y-0">
          <div className="px-4 py-3">
            <div className="text-[11px] text-ink-muted">הספק נוכחי בפועל</div>
            <Ltr mono className="mt-1 text-xl font-semibold text-[#60A5FA]">
              {Math.round(latest?.actual_watts || 0)}W
            </Ltr>
          </div>
          <div className="px-4 py-3">
            <div className="text-[11px] text-ink-muted">הספק בסיס (ללא ניהול שינה)</div>
            <Ltr mono className="mt-1 text-xl font-semibold text-[#FCD34D]">
              {Math.round(latest?.baseline_watts || 0)}W
            </Ltr>
          </div>
          <div className="px-4 py-3">
            <div className="text-[11px] text-ink-muted">חיסכון אנרגיה מצטבר במחזור</div>
            <div className="mt-1 flex items-baseline gap-2">
              <Ltr mono className="text-xl font-semibold text-[#34D399]">
                {((latest?.cumulative_saved_kwh || 0) * 1000).toFixed(2)} Wh
              </Ltr>
              <Ltr mono className="text-xs text-ink-secondary">
                (₪{(latest?.cumulative_savings_ils || 0).toFixed(4)})
              </Ltr>
            </div>
          </div>
        </div>

        {/* Chronological Streaming Chart (strictly dir="ltr" with RTL Hebrew tooltip) */}
        <div className="p-4">
          <div
            dir="ltr"
            className="h-64 w-full rounded-[9px] border border-[var(--border-subtle)] bg-canvas p-3"
          >
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={chartData} margin={{ top: 10, right: 16, left: 0, bottom: 4 }}>
                <defs>
                  <linearGradient id="cgBaselineFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#F59E0B" stopOpacity={0.18} />
                    <stop offset="95%" stopColor="#F59E0B" stopOpacity={0.0} />
                  </linearGradient>
                  <linearGradient id="cgActualFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#3B82F6" stopOpacity={0.26} />
                    <stop offset="95%" stopColor="#3B82F6" stopOpacity={0.0} />
                  </linearGradient>
                </defs>
                <CartesianGrid
                  vertical={false}
                  stroke="rgba(255,255,255,0.055)"
                  strokeDasharray="3 3"
                />
                <XAxis
                  dataKey="time"
                  stroke="#7C8396"
                  tick={{ fill: "#7C8396", fontSize: 11 }}
                  axisLine={{ stroke: "rgba(255,255,255,0.08)" }}
                  tickLine={false}
                />
                <YAxis
                  stroke="#7C8396"
                  tick={{ fill: "#7C8396", fontSize: 11 }}
                  axisLine={false}
                  tickLine={false}
                  unit="W"
                />
                <Tooltip content={<PowerTooltip />} />
                <Legend wrapperStyle={{ fontSize: 11, color: "#A6ACB8" }} />
                {policy.max_cluster_power_watts !== null && (
                  <ReferenceLine
                    y={policy.max_cluster_power_watts}
                    stroke="#EF4444"
                    strokeDasharray="4 4"
                    label={{
                      value: `Cap ${Math.round(policy.max_cluster_power_watts)}W`,
                      fill: "#FCA5A5",
                      fontSize: 11,
                      position: "insideTopRight",
                    }}
                  />
                )}
                <Area
                  type="monotone"
                  dataKey="הספק בסיס ללא ניהול"
                  stroke="#F59E0B"
                  fill="url(#cgBaselineFill)"
                  strokeWidth={1.75}
                  isAnimationActive={false}
                />
                <Area
                  type="monotone"
                  dataKey="הספק מנוהל בפועל"
                  stroke="#3B82F6"
                  fill="url(#cgActualFill)"
                  strokeWidth={2}
                  isAnimationActive={false}
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </div>
      </section>

      {/* Node Efficiency Ranking Table */}
      <section aria-label="דירוג יעילות אנרגטית לעמדה" className="panel overflow-hidden">
        <div className="flex items-center gap-2.5 border-b border-[var(--border-subtle)] px-4 py-3">
          <Leaf className="h-4 w-4 text-[#10B981]" aria-hidden="true" />
          <div>
            <h3 className="text-[13px] font-semibold text-ink-primary">
              דירוג יעילות אנרגטית לעמדה (מסמכים לוואט-שעה — docs/Wh)
            </h3>
            <p className="text-[11px] text-ink-muted">
              בסיס הבחירה האסטרטגית של הסוכן: תעדוף עמדות יעילות והשהיית עמדות בזבזניות (כגון WS-06).
            </p>
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-start text-xs">
            <thead className="border-b border-[var(--border-subtle)] bg-canvas/80 text-[11px] font-medium text-ink-muted">
              <tr>
                <th className="px-4 py-2.5 text-start">עמדה</th>
                <th className="px-4 py-2.5 text-start">מצב</th>
                <th className="px-4 py-2.5 text-start">פרופיל יעילות</th>
                <th className="px-4 py-2.5 text-start">יעילות (docs/Wh)</th>
                <th className="px-4 py-2.5 text-center">Idle / Load / Sleep</th>
                <th className="px-4 py-2.5 text-center">הספק נוכחי</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {rankedNodes.map((n) => {
                const pct = Math.min(100, Math.round((n.efficiency_docs_per_wh / maxEff) * 100));
                return (
                  <tr key={n.node_id} className="transition-colors hover:bg-elevated">
                    <td className="px-4 py-2.5">
                      <div className="flex items-center gap-2">
                        <Ltr mono className="font-semibold text-ink-primary">
                          {n.node_id}
                        </Ltr>
                        <span className="text-ink-secondary">{n.display_name_he}</span>
                        {n.is_critical && (
                          <Shield className="h-3.5 w-3.5 text-[#F59E0B]" aria-label="קריטית" />
                        )}
                      </div>
                    </td>
                    <td className="px-4 py-2.5">
                      <StatusBadge status={n.status} simulatedSleep={n.power_mode_simulated} compact />
                    </td>
                    <td className="px-4 py-2.5 text-ink-secondary">
                      <Ltr>{n.efficiency_tier}</Ltr>
                    </td>
                    <td className="px-4 py-2.5">
                      <div className="flex items-center gap-2.5">
                        <Ltr mono className="w-10 font-semibold text-[#34D399]">
                          {Math.round(n.efficiency_docs_per_wh)}
                        </Ltr>
                        <div className="h-1.5 w-24 overflow-hidden rounded-full bg-subtle">
                          <div
                            className="h-full rounded-full bg-[#10B981]"
                            style={{ width: `${pct}%` }}
                          />
                        </div>
                      </div>
                    </td>
                    <td className="px-4 py-2.5 text-center">
                      <Ltr mono className="text-ink-muted">
                        {n.idle_watts}W / {n.load_watts}W / {n.sleep_watts}W
                      </Ltr>
                    </td>
                    <td className="px-4 py-2.5 text-center">
                      <Ltr mono className="font-medium text-ink-primary">
                        {Math.round(n.estimated_watts)}W
                      </Ltr>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      {/* Interactive Enterprise Scale Simulator (Restrained Carbon Surface, Zero Gradient Wash) */}
      <section aria-label="סימולטור הרחבה ארגונית" className="panel overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4 py-3">
          <div className="flex items-center gap-2.5">
            <Building2 className="h-4 w-4 text-[#10B981]" aria-hidden="true" />
            <div>
              <h2 className="text-[13px] font-semibold text-ink-primary">
                סימולטור הרחבה ארגונית (Enterprise Scale Simulator)
              </h2>
              <p className="text-[11px] text-ink-muted">
                השלכה לארגון שלם — ברירת מחדל: 20,000 תחנות עבודה ← 14.4M שעות ליבת CPU בחודש.
              </p>
            </div>
          </div>
          <span className="inline-flex items-center gap-1.5 rounded-[6px] border border-[var(--border-subtle)] bg-canvas px-2.5 py-1 text-[11px] text-ink-secondary">
            <Sliders className="h-3 w-3 text-ink-muted" aria-hidden="true" />
            תעריף: <Ltr mono>₪{policy.tariff_ils_per_kwh.toFixed(2)}/kWh</Ltr>
          </span>
        </div>

        <div className="grid grid-cols-1 gap-6 p-4 lg:grid-cols-12">
          {/* Controls */}
          <div className="space-y-4 lg:col-span-6">
            <div>
              <div className="mb-1.5 flex items-center justify-between text-xs">
                <label htmlFor="sim-ws" className="text-ink-secondary">
                  מספר תחנות עבודה בארגון
                </label>
                <Ltr mono className="font-semibold text-ink-primary">
                  {workstations.toLocaleString()}
                </Ltr>
              </div>
              <input
                id="sim-ws"
                type="range"
                min={500}
                max={50000}
                step={500}
                value={workstations}
                onChange={(e) => setWorkstations(Number(e.target.value))}
                className="cg-slider w-full"
              />
            </div>

            <div>
              <div className="mb-1.5 flex items-center justify-between text-xs">
                <label htmlFor="sim-idle" className="text-ink-secondary">
                  אחוז תחנות פנויות בשעות ערב/לילה
                </label>
                <Ltr mono className="font-semibold text-ink-primary">
                  {idlePercent}%
                </Ltr>
              </div>
              <input
                id="sim-idle"
                type="range"
                min={20}
                max={90}
                step={5}
                value={idlePercent}
                onChange={(e) => setIdlePercent(Number(e.target.value))}
                className="cg-slider w-full"
              />
            </div>

            <div className="grid grid-cols-2 gap-4">
              <div>
                <div className="mb-1.5 flex items-center justify-between text-xs">
                  <label htmlFor="sim-cores" className="text-ink-secondary">
                    ליבות פנויות לעמדה
                  </label>
                  <Ltr mono className="font-semibold text-ink-primary">
                    {freeCores}
                  </Ltr>
                </div>
                <input
                  id="sim-cores"
                  type="range"
                  min={2}
                  max={16}
                  step={1}
                  value={freeCores}
                  onChange={(e) => setFreeCores(Number(e.target.value))}
                  className="cg-slider w-full"
                />
              </div>
              <div>
                <div className="mb-1.5 flex items-center justify-between text-xs">
                  <label htmlFor="sim-hours" className="text-ink-secondary">
                    שעות פנויות ביום
                  </label>
                  <Ltr mono className="font-semibold text-ink-primary">
                    {idleHours}h
                  </Ltr>
                </div>
                <input
                  id="sim-hours"
                  type="range"
                  min={4}
                  max={16}
                  step={1}
                  value={idleHours}
                  onChange={(e) => setIdleHours(Number(e.target.value))}
                  className="cg-slider w-full"
                />
              </div>
            </div>

            <div className="grid grid-cols-2 gap-4">
              <div>
                <div className="mb-1.5 flex items-center justify-between text-xs">
                  <label htmlFor="sim-iw" className="text-ink-secondary">
                    הספק Idle ממוצע
                  </label>
                  <Ltr mono className="text-ink-primary">
                    {idleWatts}W
                  </Ltr>
                </div>
                <input
                  id="sim-iw"
                  type="range"
                  min={20}
                  max={80}
                  step={2}
                  value={idleWatts}
                  onChange={(e) => setIdleWatts(Number(e.target.value))}
                  className="cg-slider w-full"
                />
              </div>
              <div>
                <div className="mb-1.5 flex items-center justify-between text-xs">
                  <label htmlFor="sim-sw" className="text-ink-secondary">
                    הספק שינה ממוצע
                  </label>
                  <Ltr mono className="text-ink-primary">
                    {sleepWatts}W
                  </Ltr>
                </div>
                <input
                  id="sim-sw"
                  type="range"
                  min={1}
                  max={10}
                  step={1}
                  value={sleepWatts}
                  onChange={(e) => setSleepWatts(Number(e.target.value))}
                  className="cg-slider w-full"
                />
              </div>
            </div>
          </div>

          {/* Unified 2x2 Hairline Output Matrix */}
          <div className="grid grid-cols-2 divide-x divide-y divide-x-reverse divide-[var(--border-subtle)] overflow-hidden rounded-[9px] border border-[var(--border-subtle)] bg-canvas lg:col-span-6">
            <div className="p-4">
              <div className="text-[11px] text-ink-muted">קיבולת מחשוב חודשית (30 יום)</div>
              <Ltr mono className="mt-1.5 text-2xl font-semibold text-[#60A5FA]">
                {simResult ? `${simResult.monthly_core_hours_millions.toFixed(1)}M` : "14.4M"}
              </Ltr>
              <div className="mt-1 text-[11px] text-ink-secondary">
                שעות ליבת CPU (<Ltr mono>{simResult?.total_free_cores.toLocaleString() || "48,000"}</Ltr> ליבות)
              </div>
            </div>

            <div className="p-4">
              <div className="text-[11px] text-ink-muted">חיסכון כספי שנתי משוער</div>
              <Ltr mono className="mt-1.5 text-2xl font-semibold text-[#34D399]">
                ₪{simResult ? Math.round(simResult.annual_savings_ils).toLocaleString() : "—"}
              </Ltr>
              <div className="mt-1 text-[11px] text-ink-secondary">
                חודשי:{" "}
                <Ltr mono>
                  ₪{simResult ? Math.round(simResult.monthly_savings_ils).toLocaleString() : "—"}
                </Ltr>
              </div>
            </div>

            <div className="p-4">
              <div className="text-[11px] text-ink-muted">חיסכון חשמל יומי / חודשי</div>
              <Ltr mono className="mt-1.5 text-lg font-semibold text-ink-primary">
                {simResult ? `${Math.round(simResult.daily_kwh_saved).toLocaleString()} kWh/d` : "—"}
              </Ltr>
              <div className="mt-0.5 text-[11px] text-ink-muted">
                <Ltr mono>
                  {simResult ? `${Math.round(simResult.monthly_kwh_saved).toLocaleString()} kWh/mo` : "—"}
                </Ltr>
              </div>
            </div>

            <div className="p-4">
              <div className="text-[11px] text-ink-muted">חיסכון חשמל שנתי</div>
              <Ltr mono className="mt-1.5 text-lg font-semibold text-[#34D399]">
                {simResult ? `${Math.round(simResult.annual_kwh_saved).toLocaleString()} kWh/yr` : "—"}
              </Ltr>
              <div className="mt-0.5 text-[11px] text-ink-muted">
                עמדות פנויות:{" "}
                <Ltr mono>{simResult?.available_workstations.toLocaleString() || "12,000"}</Ltr>
              </div>
            </div>
          </div>
        </div>

        <div className="flex items-start gap-2 border-t border-[var(--border-subtle)] bg-canvas/60 px-4 py-2.5 text-[11px] text-ink-muted">
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-faint" aria-hidden="true" />
          <span>
            {simResult?.disclaimer_he ||
              "הערכה תיאורטית עליונה בלבד (לפני תקורות רשת, תזמון, חלונות תחזוקה ושונות חומרה)."}
          </span>
        </div>
      </section>
    </div>
  );
};
