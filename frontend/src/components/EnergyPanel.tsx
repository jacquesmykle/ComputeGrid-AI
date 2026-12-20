import React, { useEffect, useState } from "react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Building2, Info, Leaf, Shield, Sliders, Zap } from "lucide-react";
import {
  STATUS_META,
  formatTimeLtr,
  type EnergySnapshot,
  type NodeInfo,
  type OrgScaleSimulationResponse,
  type PolicySettings,
} from "../types";

interface EnergyPanelProps {
  nodes: NodeInfo[];
  energySnapshots: EnergySnapshot[];
  policy: PolicySettings;
  onUpdateTariff: (tariff: number) => Promise<any>;
  onSimulateOrgScale: (params: Record<string, number>) => Promise<OrgScaleSimulationResponse>;
}

export const EnergyPanel: React.FC<EnergyPanelProps> = ({
  nodes,
  energySnapshots,
  policy,
  onUpdateTariff,
  onSimulateOrgScale,
}) => {
  const [tariffInput, setTariffInput] = useState(policy.tariff_ils_per_kwh);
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

  const chartData = energySnapshots.map((s) => ({
    time: formatTimeLtr(s.timestamp),
    "הספק בסיס ללא ניהול (W)": Math.round(s.baseline_watts),
    "הספק מנוהל בפועל (W)": Math.round(s.actual_watts),
  }));

  const latest = energySnapshots[energySnapshots.length - 1];
  const rankedNodes = [...nodes].sort(
    (a, b) => b.efficiency_docs_per_wh - a.efficiency_docs_per_wh
  );

  return (
    <div className="space-y-6">
      {/* Live Power Timeline & Tariff Controls */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <Zap className="h-5 w-5 text-amber-400" />
            <div>
              <h2 className="text-base font-semibold text-slate-100">
                צריכת חשמל חיה — בסיס ללא ניהול מול אשכול מנוהל ComputeGrid
              </h2>
              <p className="text-xs text-slate-400">
                ניטור רציף בזמן אמת בוואט (W) והמרה מצטברת ל-kWh ולשקלים (₪).
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2 rounded-lg border border-slate-800 bg-slate-950 px-3 py-1.5 text-xs">
            <span className="text-slate-400">תעריף חשמל (₪/kWh):</span>
            <input
              type="number"
              step="0.01"
              min="0.10"
              max="5.00"
              value={tariffInput}
              onChange={(e) => setTariffInput(Number(e.target.value))}
              className="w-16 rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-center font-mono text-slate-100"
              dir="ltr"
            />
            <button
              type="button"
              onClick={() => onUpdateTariff(tariffInput)}
              className="rounded bg-blue-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-blue-500"
            >
              עדכן
            </button>
          </div>
        </div>

        <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
            <div className="text-xs text-slate-400">הספק נוכחי בפועל</div>
            <div className="mt-1 font-mono text-xl font-bold text-blue-400" dir="ltr">
              {Math.round(latest?.actual_watts || 0)}W
            </div>
          </div>
          <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
            <div className="text-xs text-slate-400">הספק בסיס (ללא שינה)</div>
            <div className="mt-1 font-mono text-xl font-bold text-amber-400" dir="ltr">
              {Math.round(latest?.baseline_watts || 0)}W
            </div>
          </div>
          <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
            <div className="text-xs text-slate-400">חיסכון אנרגיה מצטבר במחזור</div>
            <div className="mt-1 flex items-baseline gap-2">
              <span className="font-mono text-xl font-bold text-emerald-400" dir="ltr">
                {((latest?.cumulative_saved_kwh || 0) * 1000).toFixed(2)} Wh
              </span>
              <span className="font-mono text-xs text-emerald-300" dir="ltr">
                (₪{(latest?.cumulative_savings_ils || 0).toFixed(4)})
              </span>
            </div>
          </div>
        </div>

        <div className="mt-4 h-64 w-full rounded-lg border border-slate-800 bg-slate-950/60 p-3">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={chartData} margin={{ top: 10, right: 20, left: 0, bottom: 5 }}>
              <defs>
                <linearGradient id="baselineGrad" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor="#F59E0B" stopOpacity={0.35} />
                  <stop offset="95%" stopColor="#F59E0B" stopOpacity={0.02} />
                </linearGradient>
                <linearGradient id="actualGrad" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor="#3B82F6" stopOpacity={0.45} />
                  <stop offset="95%" stopColor="#3B82F6" stopOpacity={0.05} />
                </linearGradient>
              </defs>
              <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
              <XAxis dataKey="time" stroke="#94a3b8" fontSize={11} />
              <YAxis stroke="#94a3b8" fontSize={11} unit="W" />
              <Tooltip
                contentStyle={{
                  backgroundColor: "#0f172a",
                  borderColor: "#334155",
                  borderRadius: 8,
                  fontSize: 12,
                }}
              />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <Area
                type="monotone"
                dataKey="הספק בסיס ללא ניהול (W)"
                stroke="#F59E0B"
                fill="url(#baselineGrad)"
                strokeWidth={2}
              />
              <Area
                type="monotone"
                dataKey="הספק מנוהל בפועל (W)"
                stroke="#3B82F6"
                fill="url(#actualGrad)"
                strokeWidth={2}
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      </div>

      {/* Node Efficiency Ranking (docs/Wh) */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-5">
        <div className="mb-3 flex items-center gap-2">
          <Leaf className="h-5 w-5 text-emerald-400" />
          <div>
            <h3 className="text-base font-semibold text-slate-100">
              דירוג יעילות אנרגטית לעמדה (מסמכים לוואט-שעה — docs/Wh)
            </h3>
            <p className="text-xs text-slate-400">
              מדגים מדוע הסוכן מעדיף את WS-10 / WS-02 / WS-03 / WS-01 ומעביר את WS-06 המיושנת לשינה.
            </p>
          </div>
        </div>
        <div className="overflow-x-auto rounded-lg border border-slate-800">
          <table className="w-full text-start text-xs">
            <thead className="bg-slate-950 text-slate-400">
              <tr>
                <th className="px-3 py-2 text-start">עמדה</th>
                <th className="px-3 py-2 text-start">מצב</th>
                <th className="px-3 py-2 text-start">פרופיל יעילות</th>
                <th className="px-3 py-2 text-center">יעילות (docs/Wh)</th>
                <th className="px-3 py-2 text-center">Idle / Load / Sleep</th>
                <th className="px-3 py-2 text-center">הספק נוכחי</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {rankedNodes.map((n) => {
                const meta = STATUS_META[n.status] || STATUS_META.available;
                return (
                  <tr key={n.node_id} className="hover:bg-slate-800/30">
                    <td className="px-3 py-2.5">
                      <div className="flex items-center gap-2">
                        <span className="font-mono font-bold text-slate-100" dir="ltr">
                          {n.node_id}
                        </span>
                        <span className="text-slate-300">{n.display_name_he}</span>
                        {n.is_critical && <Shield className="h-3.5 w-3.5 text-amber-400" />}
                      </div>
                    </td>
                    <td className="px-3 py-2.5">
                      <span
                        className={`inline-flex items-center gap-1.5 rounded px-2 py-0.5 text-[11px] ${meta.bgClass} ${meta.textClass}`}
                      >
                        <span
                          className="h-2 w-2 rounded-full"
                          style={{ backgroundColor: meta.dotStyle }}
                        />
                        {meta.labelHe}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 text-slate-300" dir="ltr">
                      {n.efficiency_tier}
                    </td>
                    <td className="px-3 py-2.5 text-center font-mono font-bold text-emerald-300" dir="ltr">
                      {n.efficiency_docs_per_wh.toFixed(0)}
                    </td>
                    <td className="px-3 py-2.5 text-center font-mono text-slate-400" dir="ltr">
                      {n.idle_watts}W / {n.load_watts}W / {n.sleep_watts}W
                    </td>
                    <td className="px-3 py-2.5 text-center font-mono text-slate-100" dir="ltr">
                      {n.estimated_watts.toFixed(0)}W
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* Interactive Enterprise Scale Simulator */}
      <div className="rounded-xl border border-slate-800 bg-gradient-to-l from-slate-900 to-emerald-950/20 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <Building2 className="h-5 w-5 text-emerald-400" />
            <div>
              <h2 className="text-base font-semibold text-slate-100">
                סימולטור הרחבה ארגונית (Enterprise Scale Simulator)
              </h2>
              <p className="text-xs text-slate-400">
                השלכת תוצאות המעבדה לארגון שלם — ברירת מחדל: 20,000 תחנות עבודה ← 14.4M שעות ליבה בחודש.
              </p>
            </div>
          </div>
          <span className="inline-flex items-center gap-1 rounded bg-slate-800 px-2.5 py-1 text-xs text-slate-300">
            <Sliders className="h-3.5 w-3.5" />
            תעריף: <span dir="ltr">₪{policy.tariff_ils_per_kwh.toFixed(2)}/kWh</span>
          </span>
        </div>

        <div className="mt-5 grid grid-cols-1 gap-6 lg:grid-cols-12">
          {/* Sliders */}
          <div className="space-y-3.5 lg:col-span-6">
            <div>
              <div className="flex justify-between text-xs text-slate-300">
                <span>מספר תחנות עבודה בארגון</span>
                <span className="font-mono font-bold text-slate-100" dir="ltr">
                  {workstations.toLocaleString()}
                </span>
              </div>
              <input
                type="range"
                min={500}
                max={50000}
                step={500}
                value={workstations}
                onChange={(e) => setWorkstations(Number(e.target.value))}
                className="mt-1 w-full accent-emerald-500"
              />
            </div>

            <div>
              <div className="flex justify-between text-xs text-slate-300">
                <span>אחוז תחנות פנויות בשעות הערב/לילה</span>
                <span className="font-mono font-bold text-slate-100" dir="ltr">
                  {idlePercent}%
                </span>
              </div>
              <input
                type="range"
                min={20}
                max={90}
                step={5}
                value={idlePercent}
                onChange={(e) => setIdlePercent(Number(e.target.value))}
                className="mt-1 w-full accent-emerald-500"
              />
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <div className="flex justify-between text-xs text-slate-300">
                  <span>ליבות CPU פנויות לעמדה</span>
                  <span className="font-mono font-bold text-slate-100" dir="ltr">
                    {freeCores}
                  </span>
                </div>
                <input
                  type="range"
                  min={2}
                  max={16}
                  step={1}
                  value={freeCores}
                  onChange={(e) => setFreeCores(Number(e.target.value))}
                  className="mt-1 w-full accent-blue-500"
                />
              </div>
              <div>
                <div className="flex justify-between text-xs text-slate-300">
                  <span>שעות חוסר פעילות ביום</span>
                  <span className="font-mono font-bold text-slate-100" dir="ltr">
                    {idleHours}h
                  </span>
                </div>
                <input
                  type="range"
                  min={4}
                  max={16}
                  step={1}
                  value={idleHours}
                  onChange={(e) => setIdleHours(Number(e.target.value))}
                  className="mt-1 w-full accent-blue-500"
                />
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <div className="flex justify-between text-xs text-slate-300">
                  <span>הספק Idle ממוצע (W)</span>
                  <span className="font-mono text-slate-100" dir="ltr">
                    {idleWatts}W
                  </span>
                </div>
                <input
                  type="range"
                  min={20}
                  max={80}
                  step={2}
                  value={idleWatts}
                  onChange={(e) => setIdleWatts(Number(e.target.value))}
                  className="mt-1 w-full accent-amber-500"
                />
              </div>
              <div>
                <div className="flex justify-between text-xs text-slate-300">
                  <span>הספק שינה ממוצע (W)</span>
                  <span className="font-mono text-slate-100" dir="ltr">
                    {sleepWatts}W
                  </span>
                </div>
                <input
                  type="range"
                  min={1}
                  max={10}
                  step={1}
                  value={sleepWatts}
                  onChange={(e) => setSleepWatts(Number(e.target.value))}
                  className="mt-1 w-full accent-slate-400"
                />
              </div>
            </div>
          </div>

          {/* Projection Outputs */}
          <div className="grid grid-cols-2 gap-3 lg:col-span-6">
            <div className="rounded-xl border border-blue-500/30 bg-blue-500/10 p-4">
              <div className="text-xs text-blue-200">קיבולת מחשוב חודשית (30 יום)</div>
              <div className="mt-2 font-mono text-2xl font-bold text-blue-300" dir="ltr">
                {simResult ? `${simResult.monthly_core_hours_millions.toFixed(1)}M` : "14.4M"}
              </div>
              <div className="mt-1 text-[11px] text-slate-300">
                שעות ליבת CPU זמינות ({simResult?.total_free_cores.toLocaleString() || "48,000"} ליבות פנויות)
              </div>
            </div>

            <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-4">
              <div className="text-xs text-emerald-200">חיסכון כספי שנתי משוער</div>
              <div className="mt-2 font-mono text-2xl font-bold text-emerald-300" dir="ltr">
                ₪{simResult ? Math.round(simResult.annual_savings_ils).toLocaleString() : "—"}
              </div>
              <div className="mt-1 text-[11px] text-slate-300">
                חיסכון חודשי:{" "}
                <span dir="ltr">
                  ₪{simResult ? Math.round(simResult.monthly_savings_ils).toLocaleString() : "—"}
                </span>
              </div>
            </div>

            <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-4">
              <div className="text-xs text-slate-400">חיסכון חשמל יומי / חודשי</div>
              <div className="mt-1.5 font-mono text-lg font-bold text-slate-100" dir="ltr">
                {simResult ? `${Math.round(simResult.daily_kwh_saved).toLocaleString()} kWh/day` : "—"}
              </div>
              <div className="text-[11px] text-slate-400" dir="ltr">
                {simResult ? `${Math.round(simResult.monthly_kwh_saved).toLocaleString()} kWh/mo` : "—"}
              </div>
            </div>

            <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-4">
              <div className="text-xs text-slate-400">חיסכון חשמל שנתי</div>
              <div className="mt-1.5 font-mono text-lg font-bold text-emerald-300" dir="ltr">
                {simResult ? `${Math.round(simResult.annual_kwh_saved).toLocaleString()} kWh/yr` : "—"}
              </div>
              <div className="text-[11px] text-slate-400">
                עמדות פנויות:{" "}
                <span dir="ltr">{simResult?.available_workstations.toLocaleString() || "12,000"}</span>
              </div>
            </div>
          </div>
        </div>

        {/* Mandatory Theoretical Estimate Disclaimer */}
        <div className="mt-4 flex items-start gap-2 rounded-lg border border-slate-800 bg-slate-950/70 p-3 text-[11px] text-slate-400">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-slate-500" />
          <span>
            {simResult?.disclaimer_he ||
              "הערכה תיאורטית עליונה בלבד (לפני תקורות רשת, תזמון, חלונות תחזוקה ושונות חומרה)."}
          </span>
        </div>
      </div>
    </div>
  );
};
