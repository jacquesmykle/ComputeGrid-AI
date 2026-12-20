import React, { useEffect, useState } from "react";
import {
  ChevronDown,
  FlaskConical,
  Moon,
  OctagonPause,
  RefreshCw,
  Sun,
  X,
} from "lucide-react";
import { useClusterSocket } from "./hooks/useClusterSocket";
import { KpiOverview } from "./components/KpiOverview";
import { EndpointMap } from "./components/EndpointMap";
import { JobsPanel } from "./components/JobsPanel";
import { EnergyPanel } from "./components/EnergyPanel";
import { AgentLogPanel } from "./components/AgentLogPanel";
import { FinalReportModal } from "./components/FinalReportModal";
import { NewJobDialog } from "./components/NewJobDialog";
import { SimulationDialog } from "./components/SimulationDialog";
import { JobDetailDialog } from "./components/JobDetailDialog";
import { DialogShell } from "./components/ui/DialogShell";
import { Button } from "./components/ui/Button";
import { DashboardSkeleton } from "./components/ui/Skeleton";
import type { JobInfo } from "./types";

export type NavTab = "overview" | "nodes" | "jobs" | "energy" | "logs";

const NAV_ITEMS: Array<{ id: NavTab; label: string }> = [
  { id: "overview", label: "סקירה" },
  { id: "nodes", label: "עמדות" },
  { id: "jobs", label: "משימות" },
  { id: "energy", label: "אנרגיה" },
  { id: "logs", label: "יומן החלטות" },
];

const TAB_ORDER: NavTab[] = ["overview", "nodes", "jobs", "energy", "logs"];

function BrandMark() {
  return (
    <svg viewBox="0 0 32 32" aria-hidden="true" fill="currentColor">
      <rect width="9" height="9" x="0" y="1" rx="2" />
      <rect width="9" height="9" x="11" y="1" rx="2" />
      <rect width="8" height="8" x="23.1" y="1" rx="1.6" transform="rotate(14 27 5)" opacity=".68" />
      <rect width="9" height="9" x="0" y="12" rx="2" />
      <rect width="9" height="9" x="0" y="23" rx="2" />
      <rect width="9" height="9" x="11" y="23" rx="2" />
      <rect width="9" height="9" x="22" y="23" rx="2" />
      <rect width="9" height="9" x="22" y="12" rx="2" />
    </svg>
  );
}

export default function App() {
  const {
    state,
    setReportModalOpen,
    dismissToast,
    refreshState,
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
  const [selectedJob, setSelectedJob] = useState<JobInfo | null>(null);
  const [selectedDecisionId, setSelectedDecisionId] = useState<number | null>(null);
  const [newJobOpen, setNewJobOpen] = useState(false);
  const [simDialogOpen, setSimDialogOpen] = useState(false);
  const [killConfirmOpen, setKillConfirmOpen] = useState(false);
  const [killBusy, setKillBusy] = useState(false);

  const [tone, setTone] = useState<"light" | "dark">(() => {
    try {
      const saved = localStorage.getItem("cg-tone");
      if (saved === "dark" || saved === "light") return saved;
    } catch {
      // ignore storage errors
    }
    return "light";
  });

  useEffect(() => {
    document.documentElement.dataset.tone = tone;
    try {
      localStorage.setItem("cg-tone", tone);
    } catch {
      // ignore storage errors
    }
  }, [tone]);

  // Preserve keyboard shortcuts 1-5 for switching primary views when not typing in inputs or inside any open modal
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (
        newJobOpen ||
        simDialogOpen ||
        killConfirmOpen ||
        selectedJob ||
        selectedNodeId ||
        state.reportModalOpen ||
        document.querySelector('[role="dialog"]')
      ) {
        return;
      }
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      const idx = Number(e.key) - 1;
      if (idx >= 0 && idx < TAB_ORDER.length) {
        setActiveTab(TAB_ORDER[idx]);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [newJobOpen, simDialogOpen, killConfirmOpen, selectedJob, selectedNodeId, state.reportModalOpen]);

  const handleTogglePowerCap = async () => {
    if (state.policy.max_cluster_power_watts != null) {
      await updatePolicySettings({ clear_power_cap: true });
    } else {
      await updatePolicySettings({ max_cluster_power_watts: 320 });
    }
  };

  const handleConfirmKillSwitch = async () => {
    setKillBusy(true);
    try {
      await toggleKillSwitch(!state.policy.kill_switch_active);
      setKillConfirmOpen(false);
    } finally {
      setKillBusy(false);
    }
  };

  return (
    <div className="min-h-screen bg-[var(--bg)] pb-[56px] text-[var(--ink)]">
      {/* Quiet Horizontal RTL Top Header (70px, matching ComputeGrid-Reference.html) */}
      <header className="cg-top">
        <div className="cg-wrap cg-nav">
          <button
            type="button"
            onClick={() => setActiveTab("overview")}
            className="cg-brand cursor-pointer border-0 bg-transparent p-0"
            aria-label="ComputeGrid"
          >
            <BrandMark />
            <span dir="ltr">ComputeGrid</span>
          </button>

          <nav aria-label="ניווט ראשי" className="cg-navlinks">
            {NAV_ITEMS.map((item) => {
              const isActive = activeTab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setActiveTab(item.id)}
                  className={isActive ? "on" : ""}
                  aria-current={isActive ? "page" : undefined}
                >
                  {item.label}
                </button>
              );
            })}
          </nav>

          <div className="cg-act">
            <span
              className="cg-status text-[var(--muted)]"
              title={state.connected ? "חיבור WebSocket בזמן אמת פעיל" : "מנסה להתחבר מחדש לשרת"}
            >
              <i className={`cg-dot ${state.connected ? "ok" : "bad"}`} aria-hidden="true" />
              {state.connected ? "מחובר" : "מנותק"}
            </span>

            <span className="cg-inline-div" aria-hidden="true" />

            <button
              type="button"
              onClick={() => setSimDialogOpen(true)}
              className="cg-btn plain"
              aria-label="סימולציה ופקדי הדגמה"
            >
              <FlaskConical className="h-[17px] w-[17px]" aria-hidden="true" />
              <span>סימולציה</span>
              <ChevronDown className="h-[15px] w-[15px]" aria-hidden="true" />
            </button>

            <button
              type="button"
              onClick={() => setTone((t) => (t === "light" ? "dark" : "light"))}
              className="cg-round"
              title={tone === "light" ? "מעבר למצב כהה" : "מעבר למצב בהיר"}
              aria-label={tone === "light" ? "מעבר למצב כהה" : "מעבר למצב בהיר"}
            >
              {tone === "light" ? (
                <Moon className="h-[17px] w-[17px]" aria-hidden="true" />
              ) : (
                <Sun className="h-[17px] w-[17px]" aria-hidden="true" />
              )}
            </button>

            <button
              type="button"
              onClick={() => setKillConfirmOpen(true)}
              className={`cg-btn sm ${state.policy.kill_switch_active ? "red-solid" : "red"}`}
            >
              <OctagonPause className="h-[16px] w-[16px]" aria-hidden="true" />
              <span>{state.policy.kill_switch_active ? "עצירת חירום פעילה" : "עצירת חירום"}</span>
            </button>
          </div>
        </div>
      </header>

      {/* Main Centered Workspace (max-width: 1320px) */}
      <main className="cg-wrap">
        {/* Error / Disconnect Recovery Banner */}
        {state.error && (
          <div
            role="alert"
            className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-[10px] border border-[var(--badline)] bg-[var(--paper)] px-4 py-3 text-[14px] text-[var(--bad)]"
          >
            <span>{state.error}</span>
            <Button
              variant="secondary"
              size="sm"
              onClick={refreshState}
              icon={<RefreshCw className="h-4 w-4" />}
            >
              נסה שוב
            </Button>
          </div>
        )}

        {/* Active Kill Switch Notice Banner */}
        {state.policy.kill_switch_active && (
          <div
            role="status"
            className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-[10px] border border-[var(--badline)] bg-[color-mix(in_srgb,var(--bad)_7%,var(--paper))] px-4 py-3 text-[14px] text-[var(--bad)]"
          >
            <span className="font-medium">
              מצב עצירת חירום פעיל — כל משימות העיבוד הושבתו ופעולות הסוכן האוטונומי חסומות.
            </span>
            <Button variant="danger" size="sm" onClick={() => setKillConfirmOpen(true)}>
              שחרור עצירת חירום
            </Button>
          </div>
        )}

        {state.loading ? (
          <DashboardSkeleton />
        ) : (
          <>
            {activeTab === "overview" && (
              <KpiOverview
                nodes={state.nodes}
                jobs={state.jobs}
                energySnapshots={state.energySnapshots}
                agentLogs={state.agentLogs}
                policy={state.policy}
                deploymentTopology={state.deploymentTopology}
                topologyDisclosureHe={state.topologyDisclosureHe}
                onOpenNewJob={() => setNewJobOpen(true)}
                onNavigate={setActiveTab}
                onSelectJob={(job) => setSelectedJob(job)}
                onOpenDecision={(id) => {
                  setSelectedDecisionId(id);
                  setActiveTab("logs");
                }}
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
                onSetNodePower={setNodePower}
                onSetNodeAvailable={setNodeAvailable}
                topologyDisclosureHe={state.topologyDisclosureHe}
              />
            )}

            {activeTab === "jobs" && (
              <JobsPanel
                jobs={state.jobs}
                benchmark={state.latestBenchmark}
                onUpdatePriority={updateJobPriority}
                onRunBenchmark={() => runBenchmark(500, 90)}
                onOpenReport={(jobId) => openFinalReport(jobId)}
                onOpenNewJob={() => setNewJobOpen(true)}
                onSelectJob={(job) => setSelectedJob(job)}
                topologyDisclosureHe={state.topologyDisclosureHe}
              />
            )}

            {activeTab === "energy" && (
              <EnergyPanel
                nodes={state.nodes}
                energySnapshots={state.energySnapshots}
                policy={state.policy}
                onUpdateTariff={(tariff) => updatePolicySettings({ tariff_ils_per_kwh: tariff })}
                onSimulateOrgScale={simulateOrgScale}
                onSelectNode={(nodeId) => {
                  setSelectedNodeId(nodeId);
                  setActiveTab("nodes");
                }}
                topologyDisclosureHe={state.topologyDisclosureHe}
              />
            )}

            {activeTab === "logs" && (
              <AgentLogPanel
                agentLogs={state.agentLogs}
                policyAudits={state.policyAudits}
                initialSelectedDecisionId={selectedDecisionId}
                onClearInitialSelection={() => setSelectedDecisionId(null)}
                topologyDisclosureHe={state.topologyDisclosureHe}
              />
            )}
          </>
        )}
      </main>

      {/* Dialogs */}
      <NewJobDialog
        open={newJobOpen}
        onClose={() => setNewJobOpen(false)}
        planner={state.planner}
        killSwitchActive={state.policy.kill_switch_active}
        onSubmitGoal={submitGoal}
      />

      <SimulationDialog
        open={simDialogOpen}
        onClose={() => setSimDialogOpen(false)}
        nodes={state.nodes}
        policy={state.policy}
        planner={state.planner}
        onResetLab={resetLab}
        onSimulateUserReturn={simulateUserReturn}
        onSimulateNodeOffline={simulateNodeOffline}
        onTogglePowerCap={handleTogglePowerCap}
        onRunBenchmark={async () => {
          await runBenchmark(500, 90);
          setActiveTab("jobs");
        }}
        onOpenReport={() => openFinalReport()}
      />

      <JobDetailDialog
        job={selectedJob}
        onClose={() => setSelectedJob(null)}
        onOpenReport={(jobId) => openFinalReport(jobId)}
      />

      <DialogShell
        open={killConfirmOpen}
        onClose={() => setKillConfirmOpen(false)}
        title={state.policy.kill_switch_active ? "שחרור עצירת חירום" : "עצירת חירום"}
      >
        <div className="px-[24px] py-[22px]">
          <p className="text-[15px] leading-[1.7] text-[var(--muted)]">
            {state.policy.kill_switch_active
              ? "שחרור עצירת החירום יאפשר מחדש לסוכן האוטונומי לתזמן משימות ולהעביר עמדות פנויות למצב עיבוד או שינה בכפוף למדיניות הארגונית."
              : "הפעלת עצירת החירום תפסיק מיידית את כל משימות העיבוד הפעילות, תחזיר עמדות פעילות למצב זמין ותחסום כל פעולה אוטונומית חדשה עד לשחרור ידני."}
          </p>
          <div className="mt-[25px] flex flex-wrap items-center justify-between gap-2">
            <Button variant="secondary" onClick={() => setKillConfirmOpen(false)} disabled={killBusy}>
              ביטול
            </Button>
            <Button
              variant={state.policy.kill_switch_active ? "primary" : "danger-solid"}
              loading={killBusy}
              onClick={handleConfirmKillSwitch}
            >
              {state.policy.kill_switch_active ? "שחרור עצירת חירום" : "הפעל עצירת חירום"}
            </Button>
          </div>
        </div>
      </DialogShell>

      <FinalReportModal
        open={state.reportModalOpen}
        report={state.finalReport}
        onClose={() => setReportModalOpen(false)}
      />

      {/* Restrained Reference-Styled Toast Stack */}
      {state.toasts.length > 0 && (
        <div
          aria-live="polite"
          className="fixed bottom-5 left-5 z-40 flex max-w-md flex-col gap-2"
        >
          {state.toasts.map((toast) => {
            const accentBorder =
              toast.kind === "error"
                ? "border-[var(--badline)]"
                : toast.kind === "warning"
                  ? "border-[var(--busy)]"
                  : toast.kind === "success"
                    ? "border-[var(--ok)]"
                    : "border-[var(--line)]";
            return (
              <div
                key={toast.id}
                className={`animate-cg-fade flex items-start justify-between gap-3 rounded-[10px] border bg-[var(--paper)] px-4 py-3 text-[14px] text-[var(--ink)] shadow-popover ${accentBorder}`}
              >
                <span className="leading-snug">{toast.message}</span>
                <button
                  type="button"
                  onClick={() => dismissToast(toast.id)}
                  aria-label="סגירת התראה"
                  className="cg-round -me-1 -mt-1 h-7 w-7 shrink-0"
                >
                  <X className="h-4 w-4" aria-hidden="true" />
                </button>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
