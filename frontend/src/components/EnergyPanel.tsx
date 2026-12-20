import React, { useEffect, useMemo, useState } from "react";
import {
  ArrowDown,
  ArrowDownRight,
  ArrowUpRight,
  Check,
  Info,
  Pause,
  Play,
  Settings2,
  ShieldCheck,
} from "lucide-react";
import type {
  EnergySnapshot,
  NodeInfo,
  OrgScaleSimulationResponse,
  PolicySettings,
} from "../types";
import { formatTimeLtr } from "../types";
import { nodeStatusMeta, shortStationDisplayName } from "../utils/hebrewFormat";
import { Button } from "./ui/Button";
import { DialogShell } from "./ui/DialogShell";
import { Ltr } from "./ui/Ltr";
import { PowerChart } from "./ui/PowerChart";

interface EnergyPanelProps {
  nodes: NodeInfo[];
  energySnapshots: EnergySnapshot[];
  policy: PolicySettings;
  onUpdateTariff: (tariff: number) => Promise<any>;
  onSimulateOrgScale: (params: Record<string, number>) => Promise<OrgScaleSimulationResponse>;
  onSelectNode: (nodeId: string) => void;
  topologyDisclosureHe?: string;
}

export const EnergyPanel: React.FC<EnergyPanelProps> = ({
  nodes,
  energySnapshots,
  policy,
  onUpdateTariff,
  onSimulateOrgScale,
  onSelectNode,
  topologyDisclosureHe,
}) => {
  const [chartPaused, setChartPaused] = useState(false);
  const [frozenSnapshots, setFrozenSnapshots] = useState<EnergySnapshot[]>([]);
  const [tariffDialogOpen, setTariffDialogOpen] = useState(false);
  const [tariffInput, setTariffInput] = useState(policy.tariff_ils_per_kwh.toFixed(2));
  const [savingTariff, setSavingTariff] = useState(false);

  // Enterprise Scale Simulator sliders (exact spec defaults: 20,000 / 60% / 4 / 10h = 14.4M core-hours/month)
  const [workstations, setWorkstations] = useState(20000);
  const [idleRatioPct, setIdleRatioPct] = useState(60);
  const [freeCoresPerNode, setFreeCoresPerNode] = useState(4);
  const [idleHoursPerDay, setIdleHoursPerDay] = useState(10);
  const [idleWattsPerNode, setIdleWattsPerNode] = useState(35);
  const [sleepWattsPerNode, setSleepWattsPerNode] = useState(4);
  const [orgSim, setOrgSim] = useState<OrgScaleSimulationResponse | null>(null);

  useEffect(() => {
    setTariffInput(policy.tariff_ils_per_kwh.toFixed(2));
  }, [policy.tariff_ils_per_kwh]);

  useEffect(() => {
    let cancelled = false;
    const timer = window.setTimeout(() => {
      onSimulateOrgScale({
        workstations,
        idle_ratio_pct: idleRatioPct,
        free_cores_per_node: freeCoresPerNode,
        idle_hours_per_day: idleHoursPerDay,
        idle_watts_per_node: idleWattsPerNode,
        sleep_watts_per_node: sleepWattsPerNode,
        tariff_ils_per_kwh: policy.tariff_ils_per_kwh,
      })
        .then((res) => {
          if (!cancelled) setOrgSim(res);
        })
        .catch(() => {
          // keep last valid projection on transient network error
        });
    }, 160);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [
    workstations,
    idleRatioPct,
    freeCoresPerNode,
    idleHoursPerDay,
    idleWattsPerNode,
    sleepWattsPerNode,
    policy.tariff_ils_per_kwh,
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
  const cumulativeSavedWh = (latestSnap?.cumulative_saved_kwh ?? 0) * 1000;
  const cumulativeSavingsIls = latestSnap?.cumulative_savings_ils ?? 0;
  const lastUpdated =
    latestSnap?.timestamp || nodes.map((n) => n.updated_at).sort().slice(-1)[0] || null;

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
      setTariffDialogOpen(false);
    } finally {
      setSavingTariff(false);
    }
  };

  return (
    <div>
      {/* Page Heading */}
      <div className="cg-title-row">
        <div>
          <h1 className="cg-h1">אנרגיה ויעילות</h1>
          <div className="cg-subtitle">
            <span>הספק בפועל מול הפעלה ללא ניהול</span>
            <i className="cg-divdot" aria-hidden="true" />
            <span>
              עודכן ב־<Ltr>{formatTimeLtr(lastUpdated)}</Ltr>
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <Button
            variant="secondary"
            icon={chartPaused ? <Play className="h-4 w-4" /> : <Pause className="h-4 w-4" />}
            onClick={togglePause}
          >
            {chartPaused ? "המשך עדכון" : "השהיית גרף"}
          </Button>
          <Button
            variant="secondary"
            icon={<Settings2 className="h-[18px] w-[18px]" />}
            onClick={() => setTariffDialogOpen(true)}
          >
            תעריף חשמל
          </Button>
        </div>
      </div>

      {/* Top Asymmetric Split: Cluster Power Chart + Cumulative Savings Card */}
      <div className="cg-split">
        <section className="cg-panel cg-figure-panel">
          <div className="cg-measure-hd">
            <h2 className="cg-h2">
              הספק האשכול
              {chartPaused && (
                <span className="ms-2 text-[13px] font-normal text-[var(--warn)]">(מושהה)</span>
              )}
            </h2>
            <div className="cg-key">
              <span>
                <i aria-hidden="true" />
                בפועל
              </span>
              <span>
                <i className="dashed" aria-hidden="true" />
                ללא ניהול <Ltr>{Math.round(baselineWatts)} W</Ltr>
              </span>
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
            <h2 className="cg-h2">חיסכון מצטבר</h2>
            <div className="cg-measures">
              <bdi className="cg-value" dir="ltr">
                {cumulativeSavedWh.toFixed(2)} <span className="cg-unit">Wh</span>
              </bdi>
            </div>
          </div>

          <div className="mt-3">
            <div className="cg-pair">
              <span>הפרש הספק נוכחי</span>
              <b className={wattsDiff >= 0 ? "text-[var(--good)]" : "text-[var(--warn)]"}>
                <Ltr>
                  {wattsDiff >= 0 ? `${Math.round(wattsDiff)} W` : `+${Math.round(Math.abs(wattsDiff))} W`}
                </Ltr>
              </b>
            </div>
            <div className="cg-pair">
              <span>הספק ללא ניהול</span>
              <Ltr>{Math.round(baselineWatts)} W</Ltr>
            </div>
            <div className="cg-pair">
              <span>תעריף לקוט״ש</span>
              <Ltr>₪{policy.tariff_ils_per_kwh.toFixed(2)}</Ltr>
            </div>
            <div className="cg-pair">
              <span>חיסכון בעלות</span>
              <Ltr>₪{cumulativeSavingsIls.toFixed(4)}</Ltr>
            </div>
          </div>
        </section>
      </div>

      {/* Node Efficiency Ranking Table */}
      <section className="cg-panel cg-gap-top">
        <div className="cg-panel-head">
          <h2 className="cg-h2">יעילות לפי עמדה</h2>
          <span className="cg-note">מסמכים לכל ואט־שעה</span>
        </div>

        <div className="cg-table-frame">
          <table className="cg-table" aria-label="דירוג יעילות לפי עמדה">
            <thead>
              <tr>
                <th>עמדה</th>
                <th>מצב</th>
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
                const sm = nodeStatusMeta(n.status);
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
                        {n.is_critical && (
                          <span className="inline-flex items-center gap-[5px] text-[13px] font-medium text-[var(--warn)]">
                            <ShieldCheck className="h-4 w-4" aria-hidden="true" />
                            קריטית
                          </span>
                        )}
                      </div>
                    </td>
                    <td>
                      <span className="cg-status">
                        <i className={`cg-dot ${sm.dotClass}`} aria-hidden="true" />
                        {sm.labelShort}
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

      {/* Enterprise Scale Simulator */}
      <section className="cg-panel cg-gap-top p-[var(--pad)]">
        <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-[var(--rule)] pb-4">
          <h2 className="cg-h2">סימולטור הרחבה ארגונית</h2>
          <span className="text-[13px] text-[var(--muted)]">
            הערכת פוטנציאל מחשוב וחיסכון חשמל בארגון גדול
          </span>
        </div>

        <div className="mt-6 grid grid-cols-1 gap-8 lg:grid-cols-2">
          {/* Sliders Column */}
          <div className="space-y-4">
            <label className="block">
              <div className="mb-1.5 flex items-center justify-between text-[14px]">
                <span className="text-[var(--muted)]">מספר עמדות בארגון</span>
                <Ltr className="font-semibold text-[var(--ink)]">
                  {workstations.toLocaleString("en-US")}
                </Ltr>
              </div>
              <input
                type="range"
                min={500}
                max={50000}
                step={500}
                value={workstations}
                onChange={(e) => setWorkstations(Number(e.target.value))}
                className="cg-slider w-full"
              />
            </label>

            <label className="block">
              <div className="mb-1.5 flex items-center justify-between text-[14px]">
                <span className="text-[var(--muted)]">אחוז עמדות פנויות</span>
                <Ltr className="font-semibold text-[var(--ink)]">{idleRatioPct}%</Ltr>
              </div>
              <input
                type="range"
                min={20}
                max={90}
                step={5}
                value={idleRatioPct}
                onChange={(e) => setIdleRatioPct(Number(e.target.value))}
                className="cg-slider w-full"
              />
            </label>

            <label className="block">
              <div className="mb-1.5 flex items-center justify-between text-[14px]">
                <span className="text-[var(--muted)]">ליבות פנויות בממוצע לעמדה</span>
                <Ltr className="font-semibold text-[var(--ink)]">{freeCoresPerNode}</Ltr>
              </div>
              <input
                type="range"
                min={2}
                max={16}
                step={1}
                value={freeCoresPerNode}
                onChange={(e) => setFreeCoresPerNode(Number(e.target.value))}
                className="cg-slider w-full"
              />
            </label>

            <label className="block">
              <div className="mb-1.5 flex items-center justify-between text-[14px]">
                <span className="text-[var(--muted)]">שעות חוסר פעילות ביממה</span>
                <Ltr className="font-semibold text-[var(--ink)]">{idleHoursPerDay} h</Ltr>
              </div>
              <input
                type="range"
                min={4}
                max={18}
                step={1}
                value={idleHoursPerDay}
                onChange={(e) => setIdleHoursPerDay(Number(e.target.value))}
                className="cg-slider w-full"
              />
            </label>

            <div className="grid grid-cols-2 gap-4">
              <label className="block">
                <div className="mb-1.5 flex items-center justify-between text-[13px]">
                  <span className="text-[var(--muted)]">הספק סרק</span>
                  <Ltr className="font-semibold text-[var(--ink)]">{idleWattsPerNode} W</Ltr>
                </div>
                <input
                  type="range"
                  min={15}
                  max={80}
                  step={1}
                  value={idleWattsPerNode}
                  onChange={(e) => setIdleWattsPerNode(Number(e.target.value))}
                  className="cg-slider w-full"
                />
              </label>

              <label className="block">
                <div className="mb-1.5 flex items-center justify-between text-[13px]">
                  <span className="text-[var(--muted)]">הספק שינה</span>
                  <Ltr className="font-semibold text-[var(--ink)]">{sleepWattsPerNode} W</Ltr>
                </div>
                <input
                  type="range"
                  min={1}
                  max={15}
                  step={1}
                  value={sleepWattsPerNode}
                  onChange={(e) => setSleepWattsPerNode(Number(e.target.value))}
                  className="cg-slider w-full"
                />
              </label>
            </div>
          </div>

          {/* Projection Summary Column */}
          <div className="flex flex-col justify-between rounded-[12px] border border-[var(--line)] bg-[var(--wash)] p-5">
            <div>
              <div className="text-[14px] text-[var(--muted)]">כושר מחשוב חודשי פנוי</div>
              <div className="mt-1 flex items-baseline gap-2.5">
                <bdi className="cg-value text-[36px]" dir="ltr">
                  {orgSim ? `${orgSim.monthly_core_hours_millions.toFixed(1)}M` : "14.4M"}
                </bdi>
                <span className="text-[15px] text-[var(--muted)]">שעות ליבה בחודש</span>
              </div>
            </div>

            <div className="mt-4">
              <div className="cg-pair">
                <span>עמדות זמינות במקביל</span>
                <Ltr>
                  {(orgSim?.available_workstations ?? Math.round((workstations * idleRatioPct) / 100)).toLocaleString(
                    "en-US"
                  )}
                </Ltr>
              </div>
              <div className="cg-pair">
                <span>ליבות פנויות זמינות</span>
                <Ltr>
                  {(
                    orgSim?.total_free_cores ??
                    Math.round((workstations * idleRatioPct) / 100) * freeCoresPerNode
                  ).toLocaleString("en-US")}
                </Ltr>
              </div>
              <div className="cg-pair">
                <span>חיסכון שנתי משוער באנרגיה</span>
                <Ltr>
                  {orgSim ? `${Math.round(orgSim.annual_kwh_saved).toLocaleString("en-US")} kWh` : "—"}
                </Ltr>
              </div>
              <div className="cg-pair">
                <span>חיסכון שנתי משוער בעלות</span>
                <b className="text-[var(--good)]">
                  <Ltr>
                    {orgSim ? `₪${Math.round(orgSim.annual_savings_ils).toLocaleString("en-US")}` : "—"}
                  </Ltr>
                </b>
              </div>
            </div>

            {orgSim?.disclaimer_he && (
              <p className="mt-4 border-t border-[var(--rule)] pt-3 text-[13px] leading-[1.55] text-[var(--soft)]">
                {orgSim.disclaimer_he}
              </p>
            )}
          </div>
        </div>
      </section>

      {/* Quiet Bottom Disclosure */}
      <footer className="cg-source">
        <Info className="h-[15px] w-[15px] shrink-0" aria-hidden="true" />
        <span>
          {topologyDisclosureHe ||
            "סביבת הדגמה מקומית. העיבוד מתבצע בפועל. נתוני העמדות, ההספק והמעבר למצב שינה מבוססים על סימולציה."}
        </span>
      </footer>

      {/* Tariff Settings Modal (matching ComputeGrid-Reference.html) */}
      <DialogShell
        open={tariffDialogOpen}
        onClose={() => setTariffDialogOpen(false)}
        title="תעריף חשמל"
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
            התעריף משמש לחישוב עלות למשימה, חיסכון מצטבר וסימולציית ההרחבה הארגונית.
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
