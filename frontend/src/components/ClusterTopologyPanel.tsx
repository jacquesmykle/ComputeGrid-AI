import React, { useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  BarChart3,
  BrainCircuit,
  Cpu,
  Film,
  FlaskConical,
  Moon,
  Plus,
  Radio,
  Server,
  ShieldAlert,
  ShieldCheck,
  Terminal,
  Wrench,
  Zap,
} from "lucide-react";
import type { NavTab } from "../App";
import type {
  FleetSummaryV2,
  JobInfo,
  NodeInfo,
  OperationalState,
  PolicySettings,
  ServerAgentInfo,
  SiteInfo,
  SourceServerFamily,
  TaskType,
  WorkloadDemandSummary,
} from "../types";
import { ALL_OPERATIONAL_STATES } from "../types";
import {
  nodeDisplayState,
  operationalStateDotClass,
  operationalStateLabelHe,
  performanceTierLabelHe,
  resolveOperationalState,
  shortStationDisplayName,
  siteLabelHe,
  sourceServerFamilyLabelHe,
  topologyLabelHe,
  unitLabelHe,
} from "../utils/hebrewFormat";
import { Button } from "./ui/Button";
import { Ltr } from "./ui/Ltr";

interface ClusterTopologyPanelProps {
  connected: boolean;
  deploymentTopology: string;
  policy: PolicySettings;
  sites: SiteInfo[];
  nodes: NodeInfo[];
  jobs: JobInfo[];
  fleetSummaryV2: FleetSummaryV2 | null;
  demands: WorkloadDemandSummary[];
  serverAgents: ServerAgentInfo[];
  canOperate: boolean;
  onSelectNode: (nodeId: string) => void;
  onNavigate: (tab: NavTab) => void;
  onOpenNewJob: (taskType?: TaskType) => void;
}

const DC_SERVER_FAMILIES: Array<{
  family: SourceServerFamily;
  primaryTask: TaskType;
  tasks: TaskType[];
  subtitleHe: string;
  icon: React.ComponentType<any>;
}> = [
  {
    family: "ai_server",
    primaryTask: "rag_embeddings",
    tasks: ["rag_embeddings", "text_classification"],
    subtitleHe: "Embeddings וסיווג ONNX",
    icon: BrainCircuit,
  },
  {
    family: "monitoring_server",
    primaryTask: "log_analytics",
    tasks: ["log_analytics"],
    subtitleHe: "ניתוח יומני מערכת",
    icon: Activity,
  },
  {
    family: "video_server",
    primaryTask: "media_transcode",
    tasks: ["media_transcode"],
    subtitleHe: "קידוד ועיבוד מדיה",
    icon: Film,
  },
  {
    family: "analytics_server",
    primaryTask: "tabular_analytics",
    tasks: ["tabular_analytics"],
    subtitleHe: "אנליטיקה טבלאית",
    icon: BarChart3,
  },
  {
    family: "cicd_server",
    primaryTask: "ci_packaged_test",
    tasks: ["ci_packaged_test"],
    subtitleHe: "בדיקות CI ארוזות",
    icon: Terminal,
  },
  {
    family: "simulation_server",
    primaryTask: "numerical_simulation",
    tasks: ["numerical_simulation"],
    subtitleHe: "Monte Carlo נומרי",
    icon: FlaskConical,
  },
];

export const ClusterTopologyPanel: React.FC<ClusterTopologyPanelProps> = ({
  connected,
  deploymentTopology,
  policy,
  sites,
  nodes,
  jobs,
  fleetSummaryV2,
  demands,
  serverAgents,
  canOperate,
  onSelectNode,
  onNavigate,
  onOpenNewJob,
}) => {
  const [highlightState, setHighlightState] = useState<OperationalState | null>(null);

  // Authoritative 7 disjoint operational state counts (prefer backend v2 summary; compute identically if hydrating)
  const opCounts = useMemo(() => {
    if (fleetSummaryV2?.operational_state_counts) {
      return fleetSummaryV2.operational_state_counts;
    }
    const counts: Record<OperationalState, number> = {
      compute_ready: 0,
      computing: 0,
      energy_saving: 0,
      unhealthy: 0,
      protected: 0,
      temporarily_busy: 0,
      unknown: 0,
    };
    for (const n of nodes) {
      counts[resolveOperationalState(n)] += 1;
    }
    return counts;
  }, [fleetSummaryV2, nodes]);

  const totalNodes = fleetSummaryV2?.total_nodes ?? nodes.length;
  const qualifiedNow =
    fleetSummaryV2?.qualified_compute_now ?? (opCounts.compute_ready + opCounts.computing);
  const offeredCoresNow =
    fleetSummaryV2?.capacity.offered_cpu_cores_now ??
    nodes
      .filter((n) => n.offer_active && n.connected)
      .reduce((acc, n) => acc + (n.offered_cpu_cores || 0), 0);
  const usableRamNow =
    fleetSummaryV2?.capacity.usable_ram_gb_now ??
    nodes
      .filter((n) => {
        const op = resolveOperationalState(n);
        return op === "compute_ready" || op === "computing";
      })
      .reduce((acc, n) => acc + (n.offer_active ? n.offered_ram_gb : n.enforceable_ram_gb), 0);

  const potential = fleetSummaryV2?.potential;
  const faultyCount = potential?.faulty_compute_nodes_count ?? opCounts.unhealthy;
  const lostCores = potential?.lost_potential_cpu_cores ?? 0;
  const lostRam = potential?.lost_potential_ram_gb ?? 0;
  const restoredCores = potential?.restored_potential_cpu_cores ?? 0;
  const openIncidentsCount = fleetSummaryV2?.maintenance_backlog_count ?? 0;

  // Group nodes stably by SITE-A and SITE-B
  const siteColumns = useMemo(() => {
    const orderedSiteIds =
      sites.length >= 2
        ? sites.map((s) => s.site_id).sort((a, b) => a.localeCompare(b))
        : ["SITE-A", "SITE-B"];

    return orderedSiteIds.slice(0, 2).map((sid) => {
      const siteMeta = sites.find((s) => s.site_id === sid) ?? null;
      const siteNodes = nodes
        .filter((n) => n.site_id === sid)
        .sort((a, b) => a.node_id.localeCompare(b.node_id));
      const siteWatts = siteNodes.reduce(
        (sum, n) => sum + (n.status === "offline" ? 0 : n.estimated_watts),
        0
      );
      const activeComputing = siteNodes.filter(
        (n) => resolveOperationalState(n) === "computing"
      ).length;
      const readyCount = siteNodes.filter(
        (n) => resolveOperationalState(n) === "compute_ready"
      ).length;
      return {
        siteId: sid,
        siteMeta,
        nodes: siteNodes,
        siteWatts,
        activeComputing,
        readyCount,
      };
    });
  }, [sites, nodes]);

  const activeJobs = useMemo(
    () => jobs.filter((j) => j.status === "running" || j.status === "queued"),
    [jobs]
  );
  const activeDemands = useMemo(
    () => demands.filter((d) => d.status === "submitted" || d.status === "queued" || d.status === "running"),
    [demands]
  );

  const isDcCallingMaster = activeDemands.length > 0 || activeJobs.length > 0;
  const isMasterUsingSites = opCounts.computing > 0;
  const activeSiteNames = siteColumns
    .filter((sc) => sc.activeComputing > 0)
    .map((sc) => siteLabelHe(sc.siteId));

  const primaryAgent = serverAgents[0] ?? null;

  return (
    <div className="space-y-3.5">
      {/* Architectural Flow Banner explaining DC Servers -> Main Server -> Sites */}
      <div className="cg-topo-flow" role="region" aria-label="זרימת עיבוד מבוזר באשכול">
        <div className={`cg-topo-flow-step ${isDcCallingMaster ? "active" : ""}`}>
          <span className={`cg-dot ${isDcCallingMaster ? "blue" : "idle"}`} aria-hidden="true" />
          <span>
            <strong>1. שרתי DC (ימין)</strong> מריצים עומסי AI ועיבוד ופונים ל<strong>שרת הראשי (שמאל)</strong> בעת צורך בכוח מחשוב נוסף
          </span>
        </div>

        <div className={`cg-topo-flow-step ${isMasterUsingSites ? "active" : ""}`}>
          <ArrowLeft className="h-4 w-4 shrink-0 text-[var(--soft)]" aria-hidden="true" />
          <span className={`cg-dot ${isMasterUsingSites ? "ok" : "idle"}`} aria-hidden="true" />
          <span>
            <strong>2. השרת הראשי (שמאל)</strong> מפעיל ומקצה מקטעים ל<strong>עמדות כשירות וזמינות באתרים (מרכז)</strong>
          </span>
        </div>
      </div>

      {/* Physical Left-to-Right 3-Column Stage: Main Server (Left) | Two Sites (Middle) | DC Servers (Right) */}
      <div className="cg-topo-stage">
        {/* ============================================================
            COLUMN 1 (PHYSICAL LEFT): MAIN SERVER (השרת הראשי)
           ============================================================ */}
        <section
          aria-label="השרת הראשי"
          className={`cg-topo-col ${policy.kill_switch_active ? "is-emergency" : ""}`}
        >
          <div className="cg-topo-col-head">
            <div className="flex items-center gap-2 min-w-0">
              <Server className="h-[18px] w-[18px] shrink-0 text-[var(--accent)]" aria-hidden="true" />
              <div className="min-w-0">
                <div className="truncate text-[15px] font-semibold text-[var(--ink)]">השרת הראשי</div>
                <Ltr className="block text-[11.5px] text-[var(--soft)]">Main Server · Master</Ltr>
              </div>
            </div>
            <span className={`cg-pill ${policy.kill_switch_active ? "bad" : connected ? "ok" : "bad"}`}>
              <i
                className={`cg-dot ${policy.kill_switch_active ? "bad" : connected ? "ok" : "bad"}`}
                aria-hidden="true"
              />
              {policy.kill_switch_active ? "עצירת חירום" : connected ? "פעיל" : "מנותק"}
            </span>
          </div>

          <div className="cg-topo-col-body">
            {/* Control Plane Meta */}
            <div className="rounded-[10px] border border-[var(--rule)] bg-[var(--wash)] px-3 py-2.5 text-[12.5px] text-[var(--muted)]">
              <div className="font-medium text-[var(--ink)]">{topologyLabelHe(deploymentTopology)}</div>
              <div className="mt-1 flex items-center justify-between">
                <span>מדיניות פעילה</span>
                <Ltr className="font-medium text-[var(--ink)]">
                  {policy.policy_version} · E{policy.lab_epoch}
                </Ltr>
              </div>
            </div>

            {/* Qualified Capacity Pool */}
            <div className="rounded-[10px] border border-[var(--rule)] bg-[var(--paper)] p-3 space-y-2">
              <div className="flex items-center justify-between text-[12.5px] text-[var(--muted)]">
                <span>עמדות כשירות לעיבוד</span>
                <Ltr className="text-[16px] font-bold text-[var(--good)]">
                  {qualifiedNow} / {totalNodes}
                </Ltr>
              </div>
              <div className="flex items-center justify-between text-[12.5px] text-[var(--muted)]">
                <span className="inline-flex items-center gap-1">
                  <Cpu className="h-3.5 w-3.5 text-[var(--soft)]" aria-hidden="true" />
                  ליבות מוצעות כעת
                </span>
                <Ltr className="font-semibold text-[var(--ink)]">{offeredCoresNow.toFixed(1)} cores</Ltr>
              </div>
              <div className="flex items-center justify-between text-[12.5px] text-[var(--muted)]">
                <span>זיכרון זמין לעיבוד</span>
                <Ltr className="font-semibold text-[var(--ink)]">{usableRamNow.toFixed(1)} GiB</Ltr>
              </div>
              <div className="flex items-center justify-between text-[12.5px] text-[var(--muted)]">
                <span>מאיצי GPU מאומתים</span>
                <Ltr className="font-medium text-[var(--soft)]">0 GPU</Ltr>
              </div>
            </div>

            {/* Live Dispatch State */}
            <button
              type="button"
              onClick={() => onNavigate("jobs")}
              className={`w-full rounded-[10px] border p-3 text-start transition-colors ${
                isMasterUsingSites
                  ? "border-[var(--blue)] bg-[var(--tint)]"
                  : "border-[var(--rule)] bg-[var(--wash)] hover:border-[var(--accent)]"
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="text-[12.5px] font-semibold text-[var(--ink)]">תזמון לעמדות האתרים</span>
                <Ltr className="text-[13px] font-bold text-[var(--accent)]">{activeJobs.length} פעילות</Ltr>
              </div>
              <div className="mt-1 text-[12px] text-[var(--muted)]">
                {isMasterUsingSites
                  ? `מקצה עיבוד כעת ב־${activeSiteNames.join(", ")} (${opCounts.computing} עמדות)`
                  : activeJobs.length > 0
                    ? "משימה בתור — ממתין להצעת עיבוד"
                    : "ממתין לפניית עומס משרתי ה-DC"}
              </div>
            </button>

            {/* Recoverable Capacity Potential Card (Links to Maintenance Backlog) */}
            <button
              type="button"
              onClick={() => onNavigate("maintenance")}
              className={`w-full rounded-[10px] border p-3 text-start transition-colors ${
                faultyCount > 0
                  ? "border-[var(--badline)] bg-[color-mix(in_srgb,var(--bad)_6%,var(--paper))] hover:border-[var(--bad)]"
                  : "border-[var(--rule)] bg-[var(--wash)] hover:border-[var(--accent)]"
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--ink)]">
                  <Wrench className="h-3.5 w-3.5 text-[var(--bad)]" aria-hidden="true" />
                  פוטנציאל להשבה
                </span>
                <span className={`cg-pill ${faultyCount > 0 ? "bad" : "ok"}`}>
                  {openIncidentsCount > 0 ? `${openIncidentsCount} תקלות` : "תקין"}
                </span>
              </div>
              <div className="mt-1.5 space-y-0.5 text-[12px] text-[var(--muted)]">
                <div>
                  עמדות תקולות: <Ltr className="font-semibold text-[var(--ink)]">{faultyCount}</Ltr> · אובדן:{" "}
                  <Ltr className="font-semibold text-[var(--bad)]">
                    {lostCores.toFixed(1)}C / {lostRam.toFixed(2)} GiB
                  </Ltr>
                </div>
                {restoredCores > 0 && (
                  <div className="text-[var(--good)]">
                    הושב לאחר תיקון: <Ltr>+{restoredCores.toFixed(1)}C</Ltr>
                    {(potential?.repaired_nodes_committed_outputs ?? 0) > 0 && (
                      <>
                        {" "}
                        (<Ltr>{potential?.repaired_nodes_committed_outputs}</Ltr> פלטים)
                      </>
                    )}
                  </div>
                )}
              </div>
            </button>

            <div className="mt-auto pt-1 space-y-2">
              {canOperate && (
                <Button
                  variant="primary"
                  size="sm"
                  className="w-full justify-center"
                  icon={<Plus className="h-4 w-4" />}
                  onClick={() => onOpenNewJob()}
                >
                  משימה חדשה
                </Button>
              )}
              <div className="flex items-center justify-center gap-1.5 text-[11.5px] text-[var(--soft)]">
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                <span>מתזמן מקטעים לאתר א׳ ואתר ב׳</span>
              </div>
            </div>
          </div>
        </section>

        {/* ============================================================
            COLUMN 2 (PHYSICAL MIDDLE): TWO SITES FRAME (10 PCs EACH)
           ============================================================ */}
        <section aria-label="שני אתרי העמדות" className="cg-topo-sites-outer">
          {/* Pinned 7-State Disjoint Legend & Quick Filter */}
          <div className="cg-topo-sites-legend">
            <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="סינון לפי 7 מצבי הפעלה זרים">
              <button
                type="button"
                onClick={() => setHighlightState(null)}
                className={`cg-pill cursor-pointer transition-colors ${highlightState === null ? "blue" : ""}`}
              >
                הכול (<Ltr>{totalNodes}</Ltr>)
              </button>
              {ALL_OPERATIONAL_STATES.map((st) => {
                const cnt = opCounts[st] ?? 0;
                const active = highlightState === st;
                const dot = operationalStateDotClass(st);
                return (
                  <button
                    key={st}
                    type="button"
                    onClick={() => setHighlightState((prev) => (prev === st ? null : st))}
                    className={`cg-pill cursor-pointer transition-colors ${active ? "blue" : ""}`}
                    title={
                      st === "energy_saving" && fleetSummaryV2?.energy_saving_substates
                        ? `זכאיות: ${fleetSummaryV2.energy_saving_substates.eligible}, ספירה לאחור: ${fleetSummaryV2.energy_saving_substates.countdown}, שינה: ${fleetSummaryV2.energy_saving_substates.asleep}, כבויות: ${fleetSummaryV2.energy_saving_substates.off}`
                        : undefined
                    }
                  >
                    <i className={`cg-dot ${dot}`} aria-hidden="true" />
                    <span>{operationalStateLabelHe(st)}</span>
                    <Ltr>{cnt}</Ltr>
                  </button>
                );
              })}
            </div>

            <button
              type="button"
              onClick={() => onNavigate("nodes")}
              className="cg-link text-[12.5px]"
            >
              טבלת עמדות מלאה
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>

          {/* Side-by-Side Site One (SITE-A) & Site Two (SITE-B) */}
          <div className="cg-topo-sites-grid">
            {siteColumns.map(({ siteId, siteMeta, nodes: siteNodes, siteWatts, activeComputing, readyCount }) => {
              const isPartitioned = Boolean(siteMeta?.lab_partitioned);
              const gwConnected = Boolean(siteMeta?.gateway_connected) && !isPartitioned;
              const gwMetrics = siteMeta?.gateway_metrics;
              const powerCap = siteMeta?.max_power_watts ?? 800;

              return (
                <div
                  key={siteId}
                  className={`cg-topo-site ${isPartitioned ? "is-partitioned" : ""}`}
                  aria-label={siteLabelHe(siteId)}
                >
                  {/* Pinned Site Header */}
                  <div className="cg-topo-site-head">
                    <div className="flex items-center gap-2 min-w-0">
                      <Radio
                        className={`h-4 w-4 shrink-0 ${gwConnected ? "text-[var(--ok)]" : "text-[var(--bad)]"}`}
                        aria-hidden="true"
                      />
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5">
                          <span className="truncate text-[14.5px] font-semibold text-[var(--ink)]">
                            {siteMeta?.display_name_he || siteLabelHe(siteId)}
                          </span>
                          <Ltr className="text-[11.5px] text-[var(--soft)]">{siteId}</Ltr>
                        </div>
                        <div className="flex flex-wrap items-center gap-2 text-[11.5px] text-[var(--muted)]">
                          <span>
                            עמדות: <Ltr>{gwMetrics ? gwMetrics.connected_agents : siteNodes.filter((n) => n.connected).length}/{siteNodes.length}</Ltr>
                          </span>
                          <span>·</span>
                          <span>
                            הצעות: <Ltr>{gwMetrics ? gwMetrics.active_offers : readyCount}</Ltr>
                          </span>
                          <span>·</span>
                          <Ltr>
                            {Math.round(siteWatts)}/{Math.round(powerCap)} W
                          </Ltr>
                        </div>
                      </div>
                    </div>

                    {isPartitioned ? (
                      <span className="cg-pill bad">מנותק במעבדה (Partition)</span>
                    ) : !gwConnected ? (
                      <span className="cg-pill bad">שער מנותק</span>
                    ) : activeComputing > 0 ? (
                      <span className="cg-pill blue">
                        <i className="cg-dot blue" aria-hidden="true" />
                        {activeComputing} בעיבוד
                      </span>
                    ) : (
                      <span className="cg-pill ok">
                        <i className="cg-dot ok" aria-hidden="true" />
                        שער מחובר
                      </span>
                    )}
                  </div>

                  {/* 10 Machine Boxes inside the Site */}
                  <div className="cg-topo-machines">
                    {siteNodes.length === 0 ? (
                      <div className="col-span-2 py-10 text-center text-[13px] text-[var(--muted)]">
                        אין עמדות רשומות באתר זה.
                      </div>
                    ) : (
                      siteNodes.map((n) => {
                        const op = resolveOperationalState(n);
                        const ds = nodeDisplayState(n);
                        const dimmed = highlightState !== null && highlightState !== op;
                        const faults = n.active_faults_count ?? 0;
                        const watts = n.status === "offline" ? 0 : Math.round(n.estimated_watts);

                        return (
                          <button
                            key={n.node_id}
                            type="button"
                            onClick={() => onSelectNode(n.node_id)}
                            className={`cg-topo-machine state-${op} ${dimmed ? "is-dimmed" : ""}`}
                            title={`${n.node_id} · ${n.display_name_he} · ${ds.labelFull}`}
                          >
                            <div className="flex items-center justify-between gap-1.5">
                              <span className="inline-flex items-center gap-1.5 min-w-0">
                                {op === "protected" ? (
                                  <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-[var(--warn)]" aria-hidden="true" />
                                ) : op === "unhealthy" ? (
                                  <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-[var(--bad)]" aria-hidden="true" />
                                ) : op === "energy_saving" ? (
                                  <Moon className="h-3.5 w-3.5 shrink-0 text-[var(--soft)]" aria-hidden="true" />
                                ) : (
                                  <i className={`cg-dot ${ds.dotClass}`} aria-hidden="true" />
                                )}
                                <Ltr className="text-[13px] font-bold text-[var(--ink)]">{n.node_id}</Ltr>
                              </span>

                              {faults > 0 ? (
                                <span className="rounded-[5px] bg-[color-mix(in_srgb,var(--bad)_15%,var(--paper))] px-1.5 py-0.5 text-[10.5px] font-bold text-[var(--bad)]">
                                  <Ltr>! {faults}</Ltr>
                                </span>
                              ) : (
                                <span className="text-[11px] text-[var(--soft)]">
                                  {performanceTierLabelHe(n.performance_tier)}
                                </span>
                              )}
                            </div>

                            <div className="truncate text-[12px] text-[var(--muted)]">
                              {shortStationDisplayName(n.display_name_he)}
                            </div>

                            <div className="flex items-center justify-between gap-1 text-[11px]">
                              <span
                                className={`truncate font-medium ${
                                  op === "unhealthy"
                                    ? "text-[var(--bad)]"
                                    : op === "computing"
                                      ? "text-[var(--accent)]"
                                      : op === "compute_ready"
                                        ? "text-[var(--good)]"
                                        : op === "protected"
                                          ? "text-[var(--warn)]"
                                          : "text-[var(--muted)]"
                                }`}
                              >
                                {ds.labelShort}
                              </span>
                              <Ltr className="shrink-0 text-[var(--soft)]">
                                {Math.round(n.cpu_percent)}% · {watts}W
                              </Ltr>
                            </div>
                          </button>
                        );
                      })
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </section>

        {/* ============================================================
            COLUMN 3 (PHYSICAL RIGHT): DC SERVERS (שרתי ה-DC)
           ============================================================ */}
        <section aria-label="שרתי הדאטה-סנטר" className="cg-topo-col">
          <div className="cg-topo-col-head">
            <div className="flex items-center gap-2 min-w-0">
              <Zap className="h-[18px] w-[18px] shrink-0 text-[var(--accent)]" aria-hidden="true" />
              <div className="min-w-0">
                <div className="truncate text-[15px] font-semibold text-[var(--ink)]">שרתי DC</div>
                <Ltr className="block text-[11.5px] text-[var(--soft)]">DC Enterprise Servers</Ltr>
              </div>
            </div>
            <button
              type="button"
              onClick={() => onNavigate("servers")}
              className="cg-link text-[12px]"
            >
              דרישות
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>

          <div className="cg-topo-col-body">
            {/* Live Server Agent Heartbeat Card */}
            <button
              type="button"
              onClick={() => onNavigate("servers")}
              className="w-full rounded-[10px] border border-[var(--line)] bg-[var(--wash)] p-2.5 text-start transition-colors hover:border-[var(--accent)]"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-[12px] font-semibold text-[var(--ink)]">
                  {primaryAgent ? primaryAgent.source_app_id : "Server Agent"}
                </span>
                <span className={`cg-pill ${primaryAgent?.status === "online" ? "ok" : ""}`}>
                  <i
                    className={`cg-dot ${primaryAgent?.status === "online" ? "ok" : "idle"}`}
                    aria-hidden="true"
                  />
                  {primaryAgent
                    ? primaryAgent.status === "online"
                      ? "מקוון"
                      : primaryAgent.status
                    : `${serverAgents.length} מקוונים`}
                </span>
              </div>
              {primaryAgent ? (
                <div className="mt-1.5 flex items-center justify-between text-[11.5px] text-[var(--muted)]">
                  <Ltr>
                    CPU {Math.round(primaryAgent.source_cpu_percent)}% · RAM {Math.round(primaryAgent.source_ram_percent)}%
                  </Ltr>
                  <span>
                    תור: <Ltr className="font-semibold text-[var(--ink)]">{primaryAgent.queue_depth}</Ltr>
                  </span>
                </div>
              ) : (
                <div className="mt-1 text-[11.5px] text-[var(--soft)]">
                  פונה לשרת הראשי בעת עומס · <Ltr>{demands.length}</Ltr> דרישות מתועדות
                </div>
              )}
            </button>

            {/* Stacked DC Server Family Boxes (matching sketch boxes on right) */}
            <div className="space-y-2">
              {DC_SERVER_FAMILIES.map((srv) => {
                const Icon = srv.icon;
                const activeForFamily =
                  activeJobs.some((j) => srv.tasks.includes(j.task_type as TaskType)) ||
                  activeDemands.some((d) => srv.tasks.includes(d.task_type as TaskType));

                const completedSummary = srv.tasks.reduce(
                  (acc, t) => {
                    const stat = fleetSummaryV2?.completed_work_by_type?.[t];
                    if (stat) {
                      acc.jobs += stat.jobs_completed;
                      acc.items += stat.items_completed;
                      if (!acc.unit) acc.unit = stat.unit_label;
                    }
                    return acc;
                  },
                  { jobs: 0, items: 0, unit: "" }
                );

                return (
                  <button
                    key={srv.family}
                    type="button"
                    onClick={() => (canOperate ? onOpenNewJob(srv.primaryTask) : onNavigate("servers"))}
                    className={`cg-topo-dc-box ${activeForFamily ? "is-active" : ""}`}
                    title={
                      canOperate
                        ? `לחץ לפתיחת משימת ${sourceServerFamilyLabelHe(srv.family)}`
                        : `צפייה בדרישות ${sourceServerFamilyLabelHe(srv.family)}`
                    }
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-[var(--ink)]">
                        <Icon
                          className={`h-4 w-4 shrink-0 ${
                            activeForFamily ? "text-[var(--accent)]" : "text-[var(--soft)]"
                          }`}
                          aria-hidden="true"
                        />
                        {sourceServerFamilyLabelHe(srv.family)}
                      </span>
                      {activeForFamily ? (
                        <span className="cg-pill blue text-[10.5px]">קורא לראשי</span>
                      ) : (
                        <span className="text-[11px] text-[var(--soft)]">
                          {completedSummary.items > 0 ? (
                            <>
                              <Ltr>{completedSummary.items}</Ltr> {unitLabelHe(completedSummary.unit)}
                            </>
                          ) : (
                            "זמין להאצלה"
                          )}
                        </span>
                      )}
                    </div>
                    <div className="flex items-center justify-between text-[11.5px] text-[var(--muted)]">
                      <span>{srv.subtitleHe}</span>
                      {completedSummary.jobs > 0 && (
                        <Ltr className="text-[11px] text-[var(--soft)]">{completedSummary.jobs} משימות</Ltr>
                      )}
                    </div>
                  </button>
                );
              })}
            </div>

            {policy.kill_switch_active && (
              <div className="mt-auto flex items-center gap-1.5 rounded-[8px] border border-[var(--badline)] bg-[color-mix(in_srgb,var(--bad)_7%,var(--paper))] px-2.5 py-2 text-[11.5px] text-[var(--bad)]">
                <ShieldAlert className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>האצלת עומסים מושהית בעצירת חירום</span>
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  );
};
