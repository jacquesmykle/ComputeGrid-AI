import React, { useState } from "react";
import {
  Activity,
  Brain,
  Cpu,
  Info,
  LayoutDashboard,
  ListChecks,
  OctagonAlert,
  Server,
  Wifi,
  WifiOff,
  X,
  Zap,
} from "lucide-react";
import { useClusterSocket } from "./hooks/useClusterSocket";
import { KpiOverview } from "./components/KpiOverview";
import { EndpointMap } from "./components/EndpointMap";
import { JobsPanel } from "./components/JobsPanel";
import { EnergyPanel } from "./components/EnergyPanel";
import { AgentLogPanel } from "./components/AgentLogPanel";
import { DemoControlBar } from "./components/DemoControlBar";
import { FinalReportModal } from "./components/FinalReportModal";

type NavTab = "overview" | "nodes" | "jobs" | "energy" | "logs";

export default function App() {
  const {
    state,
    setReportModalOpen,
    dismissToast,
    submitGoal,
    resetLab,
    simulateUserReturn,
    simulateNodeOffline,
    setNodePower,
    setNodeAvailable,
    toggleKillSwitch,
    updatePolicySettings,
    updateJobPriority,
    runBenchmark,
    openFinalReport,
    fetchNodeDetail,
    simulateOrgScale,
  } = useClusterSocket();

  const [activeTab, setActiveTab] = useState<NavTab>("overview");
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);

  const handleSelectNode = (nodeId: string) => {
    setSelectedNodeId(nodeId);
    setActiveTab("nodes");
  };

  const navItems: Array<{ id: NavTab; label: string; icon: React.ReactNode; badge?: number }> = [
    { id: "overview", label: "סקירה מרכזית", icon: <LayoutDashboard className="h-4 w-4" /> },
    {
      id: "nodes",
      label: "מפת עמדות חיה",
      icon: <Server className="h-4 w-4" />,
      badge: state.nodes.length,
    },
    {
      id: "jobs",
      label: "ניהול משימות והשוואה",
      icon: <ListChecks className="h-4 w-4" />,
      badge: state.jobs.filter((j) => j.status === "running").length || undefined,
    },
    { id: "energy", label: "אנרגיה והתייעלות", icon: <Zap className="h-4 w-4" /> },
    {
      id: "logs",
      label: "יומן החלטות הסוכן",
      icon: <Brain className="h-4 w-4" />,
      badge: state.agentLogs.length || undefined,
    },
  ];

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      {/* Top Enterprise Control-Room Header */}
      <header className="sticky top-0 z-40 border-b border-slate-800 bg-slate-950/95 backdrop-blur-md">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          {/* Brand */}
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-blue-600 to-emerald-500 text-white shadow-md">
              <Cpu className="h-5 w-5" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-base font-bold tracking-tight text-slate-50">
                  ComputeGrid AI
                </h1>
                <span className="hidden rounded-full border border-blue-500/30 bg-blue-500/10 px-2.5 py-0.5 text-[11px] font-medium text-blue-300 sm:inline-block">
                  {state.planner.active_label_he}
                </span>
              </div>
              <p className="text-[11px] text-slate-400">
                כשהארגון הולך לישון, כוח המחשוב שלו מתעורר — ניהול מחשוב ואנרגיה אוטונומי
              </p>
            </div>
          </div>

          {/* Status & Global Kill Switch */}
          <div className="flex flex-wrap items-center gap-2.5">
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium ${
                state.connected
                  ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                  : "border-red-500/30 bg-red-500/10 text-red-300"
              }`}
            >
              {state.connected ? <Wifi className="h-3.5 w-3.5" /> : <WifiOff className="h-3.5 w-3.5" />}
              {state.connected ? "מחובר בזמן אמת" : "מתחבר מחדש..."}
            </span>

            <button
              type="button"
              onClick={() => toggleKillSwitch(!state.policy.kill_switch_active)}
              className={`inline-flex items-center gap-2 rounded-lg px-3.5 py-1.5 text-xs font-bold shadow-sm transition ${
                state.policy.kill_switch_active
                  ? "animate-pulse bg-red-600 text-white ring-2 ring-red-400 hover:bg-red-500"
                  : "border border-red-500/50 bg-red-500/15 text-red-200 hover:bg-red-600 hover:text-white"
              }`}
            >
              <OctagonAlert className="h-4 w-4" />
              {state.policy.kill_switch_active
                ? "השבתת חירום פעילה (לחץ לשחרור)"
                : "השבתת חירום (Kill Switch)"}
            </button>
          </div>
        </div>

        {/* Navigation Tabs */}
        <nav className="mx-auto flex max-w-7xl items-center gap-1 overflow-x-auto px-4 pb-2">
          {navItems.map((item) => {
            const active = activeTab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setActiveTab(item.id)}
                className={`inline-flex shrink-0 items-center gap-2 rounded-lg px-3.5 py-2 text-xs font-semibold transition ${
                  active
                    ? "bg-blue-600 text-white shadow-sm"
                    : "text-slate-400 hover:bg-slate-800/70 hover:text-slate-100"
                }`}
              >
                {item.icon}
                <span>{item.label}</span>
                {item.badge !== undefined && (
                  <span
                    className={`rounded-full px-1.5 py-0.5 font-mono text-[10px] ${
                      active ? "bg-white/20 text-white" : "bg-slate-800 text-slate-300"
                    }`}
                    dir="ltr"
                  >
                    {item.badge}
                  </span>
                )}
              </button>
            );
          })}
        </nav>
      </header>

      {/* Main Content */}
      <main className="mx-auto max-w-7xl space-y-5 px-4 py-5">
        {/* Honest Transparency Banner (Single-Host / Air-Gapped / Simulated Sleep) */}
        {state.topologyDisclosureHe && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-900/60 px-3.5 py-2 text-[11px] text-slate-400">
            <div className="flex items-center gap-2">
              <Info className="h-3.5 w-3.5 shrink-0 text-blue-400" />
              <span>{state.topologyDisclosureHe}</span>
            </div>
            <span className="inline-flex items-center gap-1.5 font-medium text-emerald-400">
              <Activity className="h-3.5 w-3.5" />
              100% מקומי (Air-Gapped) • עיבוד ONNX אמיתי • מצב שינה [סימולציה]
            </span>
          </div>
        )}

        {/* Collapsible 1-Click Judge Demo Control Bar */}
        <DemoControlBar
          nodes={state.nodes}
          policy={state.policy}
          onResetLab={resetLab}
          onSimulateUserReturn={simulateUserReturn}
          onSimulateNodeOffline={simulateNodeOffline}
          onTogglePowerCap={(cap) =>
            cap === null
              ? updatePolicySettings({ clear_power_cap: true })
              : updatePolicySettings({ max_cluster_power_watts: cap })
          }
          onRunBenchmark={() => runBenchmark(500, 90)}
          onOpenReport={() => openFinalReport()}
        />

        {/* Active Tab View */}
        {state.loading ? (
          <div className="rounded-xl border border-slate-800 bg-slate-900 p-12 text-center text-sm text-slate-400">
            טוען נתוני אשכול חיים...
          </div>
        ) : (
          <>
            {activeTab === "overview" && (
              <KpiOverview
                nodes={state.nodes}
                jobs={state.jobs}
                agentLogs={state.agentLogs}
                energySnapshots={state.energySnapshots}
                policy={state.policy}
                onSubmitGoal={submitGoal}
                onSelectNode={handleSelectNode}
                onNavigateTab={setActiveTab}
              />
            )}

            {activeTab === "nodes" && (
              <EndpointMap
                nodes={state.nodes}
                selectedNodeId={selectedNodeId}
                onSelectNode={setSelectedNodeId}
                onFetchNodeDetail={fetchNodeDetail}
                onSimulateUserReturn={simulateUserReturn}
                onSimulateNodeOffline={simulateNodeOffline}
                onSetNodePower={(id, target) => setNodePower(id, target)}
                onSetNodeAvailable={setNodeAvailable}
              />
            )}

            {activeTab === "jobs" && (
              <JobsPanel
                jobs={state.jobs}
                benchmark={state.latestBenchmark}
                onUpdatePriority={updateJobPriority}
                onRunBenchmark={runBenchmark}
                onOpenReport={openFinalReport}
              />
            )}

            {activeTab === "energy" && (
              <EnergyPanel
                nodes={state.nodes}
                energySnapshots={state.energySnapshots}
                policy={state.policy}
                onUpdateTariff={(tariff) => updatePolicySettings({ tariff_ils_per_kwh: tariff })}
                onSimulateOrgScale={simulateOrgScale}
              />
            )}

            {activeTab === "logs" && (
              <AgentLogPanel agentLogs={state.agentLogs} policyAudits={state.policyAudits} />
            )}
          </>
        )}
      </main>

      {/* Final Executive Efficiency Report Modal */}
      <FinalReportModal
        open={state.reportModalOpen}
        report={state.finalReport}
        onClose={() => setReportModalOpen(false)}
      />

      {/* Toast Notifications (bottom-start for RTL) */}
      <div className="fixed bottom-4 start-4 z-50 flex max-w-md flex-col gap-2">
        {state.toasts.map((t) => (
          <div
            key={t.id}
            className={`flex items-start justify-between gap-3 rounded-xl border px-4 py-3 text-xs shadow-xl backdrop-blur-md ${
              t.kind === "error"
                ? "border-red-500/50 bg-red-950/90 text-red-100"
                : t.kind === "warning"
                ? "border-amber-500/50 bg-amber-950/90 text-amber-100"
                : t.kind === "success"
                ? "border-emerald-500/50 bg-emerald-950/90 text-emerald-100"
                : "border-blue-500/50 bg-slate-900/95 text-slate-100"
            }`}
          >
            <span>{t.message}</span>
            <button
              type="button"
              onClick={() => dismissToast(t.id)}
              className="text-current opacity-70 hover:opacity-100"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        ))}
      </div>
    </div>
  );
}
