import React, { useEffect, useMemo, useState } from "react";
import {
  ChevronDown,
  FlaskConical,
  LogOut,
  Moon,
  OctagonPause,
  RefreshCw,
  ShieldAlert,
  Sun,
  UserCheck,
  X,
} from "lucide-react";
import type { TaskType } from "./types";
import { useClusterSocket } from "./hooks/useClusterSocket";
import { LoginScreen } from "./components/LoginScreen";
import { KpiOverview } from "./components/KpiOverview";
import { EndpointMap } from "./components/EndpointMap";
import { MaintenanceBacklogPanel } from "./components/MaintenanceBacklogPanel";
import { JobsPanel } from "./components/JobsPanel";
import { ServerAgentPanel } from "./components/ServerAgentPanel";
import { EnergyPanel } from "./components/EnergyPanel";
import { AgentLogPanel } from "./components/AgentLogPanel";
import { NodeHealthDrawer } from "./components/NodeHealthDrawer";
import { FinalReportModal } from "./components/FinalReportModal";
import { NewJobDialog } from "./components/NewJobDialog";
import { SimulationDialog } from "./components/SimulationDialog";
import { JobDetailDialog } from "./components/JobDetailDialog";
import { DialogShell } from "./components/ui/DialogShell";
import { Button } from "./components/ui/Button";
import { Ltr } from "./components/ui/Ltr";
import { DashboardSkeleton } from "./components/ui/Skeleton";
import { roleLabelHe, siteLabelHe } from "./utils/hebrewFormat";

export type NavTab = "overview" | "nodes" | "maintenance" | "jobs" | "servers" | "energy" | "logs";

const NAV_ITEMS: Array<{ id: NavTab; label: string }> = [
  { id: "overview", label: "סקירה" },
  { id: "nodes", label: "עמדות" },
  { id: "maintenance", label: "תחזוקה" },
  { id: "jobs", label: "משימות" },
  { id: "servers", label: "שרתי DC" },
  { id: "energy", label: "אנרגיה" },
  { id: "logs", label: "יומן החלטות" },
];

const TAB_ORDER: NavTab[] = ["overview", "nodes", "maintenance", "jobs", "servers", "energy", "logs"];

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
    setSiteScope,
    setReportModalOpen,
    dismissToast,
    login,
    logout,
    refreshState,
    refreshV2Panels,
    submitGoal,
    createJob,
    fetchNodeHealth,
    retestNode,
    acknowledgeIncident,
    injectOrClearFault,
    toggleProtectedSession,
    fetchJobOutputs,
    fetchDemandDetail,
    fetchDemandOutputs,
    comparePlacements,
    simulateEnterprise20k,
    resetLab,
    simulateUserReturn,
    triggerLocalReclaim,
    setNodePresence,
    simulateNodeOffline,
    setNodePower,
    setNodeAvailable,
    advanceLabClock,
    disconnectSite,
    reconnectSite,
    overloadSite,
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
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [newJobOpen, setNewJobOpen] = useState(false);
  const [newJobInitialTaskType, setNewJobInitialTaskType] = useState<TaskType | null>(null);
  const [simDialogOpen, setSimDialogOpen] = useState(false);
  const [simDialogInitialTab, setSimDialogInitialTab] = useState<"lab" | "enterprise20k">("lab");
  const [killConfirmOpen, setKillConfirmOpen] = useState(false);
  const [killBusy, setKillBusy] = useState(false);
  const [reauthUsername, setReauthUsername] = useState("admin");
  const [reauthPassword, setReauthPassword] = useState("");
  const [reauthError, setReauthError] = useState<string | null>(null);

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

  // Live lookups so drawers & modals never freeze on stale snapshots
  const selectedNode = useMemo(
    () => (selectedNodeId ? state.nodes.find((n) => n.node_id === selectedNodeId) ?? null : null),
    [state.nodes, selectedNodeId]
  );

  const selectedJob = useMemo(
    () => (selectedJobId ? state.jobs.find((j) => j.id === selectedJobId) ?? null : null),
    [state.jobs, selectedJobId]
  );

  // Keyboard shortcuts 1-7 when not typing or inside any open modal/drawer
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (state.authRequired || state.authChecking) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (
        newJobOpen ||
        simDialogOpen ||
        killConfirmOpen ||
        selectedJobId ||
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
  }, [
    state.authRequired,
    state.authChecking,
    newJobOpen,
    simDialogOpen,
    killConfirmOpen,
    selectedJobId,
    selectedNodeId,
    state.reportModalOpen,
  ]);

  const userRole = state.currentUser?.role ?? "viewer";
  const canOperate = userRole === "operator" || userRole === "admin";
  const isAdmin = userRole === "admin";
  const canRunLab = state.labInjectorsEnabled && canOperate;
  const isGatewayTopology =
    state.deploymentTopology === "two_site_demo" || state.deploymentTopology === "esxi_two_site";

  const openIncidentsBadge =
    state.fleetSummaryV2?.maintenance_backlog_count ??
    state.maintenanceIncidents.filter((i) => i.status !== "resolved").length;

  const activeDemandsBadge = state.demands.filter(
    (d) => d.status === "submitted" || d.status === "queued" || d.status === "running"
  ).length;

  const handleOpenNewJob = (taskType?: TaskType) => {
    setNewJobInitialTaskType(taskType ?? null);
    setNewJobOpen(true);
  };

  const handleOpenSimDialog = (initial: "lab" | "enterprise20k") => {
    setSimDialogInitialTab(initial);
    setSimDialogOpen(true);
  };

  const handleTogglePowerCap = async (watts = 320) => {
    if (state.policy.max_cluster_power_watts != null && state.policy.max_cluster_power_watts === watts) {
      await updatePolicySettings({ clear_power_cap: true });
    } else {
      await updatePolicySettings({ max_cluster_power_watts: watts });
    }
  };

  const handleClearPowerCap = async () => {
    await updatePolicySettings({ clear_power_cap: true });
  };

  const openKillDialog = () => {
    setReauthError(null);
    setReauthPassword("");
    setReauthUsername(state.currentUser?.role === "admin" ? state.currentUser.username : "admin");
    setKillConfirmOpen(true);
  };

  const handleConfirmKillSwitch = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const activating = !state.policy.kill_switch_active;
    if (!activating && state.authMode === "enforced") {
      if (!isAdmin) {
        setReauthError("שחרור עצירת חירום מותר למנהל מערכת (admin) בלבד.");
        return;
      }
      if (!reauthUsername.trim() || !reauthPassword) {
        setReauthError("נדרש אימות מנהל מחדש (שם משתמש וסיסמת מנהל) לפני שחרור עצירת החירום.");
        return;
      }
    }
    setKillBusy(true);
    setReauthError(null);
    try {
      const res = await toggleKillSwitch(
        activating,
        !activating && state.authMode === "enforced"
          ? { admin_username: reauthUsername.trim(), admin_password: reauthPassword }
          : undefined
      );
      if (res.ok) {
        setReauthPassword("");
        setKillConfirmOpen(false);
      } else {
        setReauthError(res.error || "שחרור עצירת החירום נחסם.");
      }
    } finally {
      setKillBusy(false);
    }
  };

  if (state.authChecking) {
    return (
      <div className="cg-app-shell">
        <main className="cg-main">
          <DashboardSkeleton />
        </main>
      </div>
    );
  }

  if (state.authRequired) {
    return (
      <LoginScreen
        tone={tone}
        onToggleTone={() => setTone((t) => (t === "light" ? "dark" : "light"))}
        deploymentTopology={state.deploymentTopology}
        onLogin={login}
      />
    );
  }

  const emergencyAckEntries = Object.entries(state.policy.emergency_stop_acks || {});

  return (
    <div className="cg-app-shell">
      {/* Always-Pinned Horizontal RTL Top Header */}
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
                  <span>{item.label}</span>
                  {item.id === "maintenance" && openIncidentsBadge > 0 && (
                    <span className="cg-nav-badge" aria-label={`${openIncidentsBadge} תקלות פתוחות`}>
                      <Ltr>{openIncidentsBadge}</Ltr>
                    </span>
                  )}
                  {item.id === "servers" && activeDemandsBadge > 0 && (
                    <span className="cg-nav-badge blue" aria-label={`${activeDemandsBadge} דרישות פעילות`}>
                      <Ltr>{activeDemandsBadge}</Ltr>
                    </span>
                  )}
                </button>
              );
            })}
          </nav>

          <div className="cg-act">
            <span
              className="cg-status text-[var(--muted)]"
              title={state.connected ? "חיבור WebSocket מהדפדפן לשרת פעיל" : "מנסה להתחבר מחדש לשרת"}
            >
              <i className={`cg-dot ${state.connected ? "ok" : "bad"}`} aria-hidden="true" />
              {state.connected ? "מחובר" : "מנותק"}
            </span>

            <span className="cg-inline-div" aria-hidden="true" />
            <button
              type="button"
              onClick={() => handleOpenSimDialog(canRunLab ? "lab" : "enterprise20k")}
              className="cg-btn plain"
              aria-label="סימולציה ופקדי מעבדה"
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

            {state.currentUser && (
              <span
                className="hidden items-center gap-1.5 rounded-[8px] border border-[var(--line)] bg-[var(--wash)] px-2.5 py-1 text-[12px] text-[var(--muted)] min-[1420px]:inline-flex"
                title={`מחובר כ-${state.currentUser.username} (${state.currentUser.role})`}
              >
                <UserCheck className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
                <Ltr className="font-medium text-[var(--ink)]">{state.currentUser.username}</Ltr>
                <span>· {roleLabelHe(state.currentUser.role)}</span>
              </span>
            )}

            {state.authMode === "enforced" && (
              <button
                type="button"
                onClick={() => void logout()}
                className="cg-round"
                title="התנתקות מהמערכת"
                aria-label="התנתקות מהמערכת"
              >
                <LogOut className="h-[16px] w-[16px]" aria-hidden="true" />
              </button>
            )}

            {canOperate && (
              <button
                type="button"
                onClick={openKillDialog}
                className={`cg-btn sm ${state.policy.kill_switch_active ? "red-solid" : "red"}`}
              >
                <OctagonPause className="h-[16px] w-[16px]" aria-hidden="true" />
                <span>{state.policy.kill_switch_active ? "עצירת חירום פעילה" : "עצירת חירום"}</span>
              </button>
            )}
          </div>
        </div>
      </header>

      {/* Pinned Critical Banners (Error / Latched Emergency Stop) */}
      {(state.error || state.policy.kill_switch_active) && (
        <div className="shrink-0 bg-[var(--bg)]">
          <div className="cg-wrap">
            {state.error && (
              <div
                role="alert"
                className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-[10px] border border-[var(--badline)] bg-[var(--paper)] px-4 py-2.5 text-[14px] text-[var(--bad)]"
              >
                <span>{state.error}</span>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => void refreshState()}
                  icon={<RefreshCw className="h-4 w-4" />}
                >
                  נסה שוב
                </Button>
              </div>
            )}

            {state.policy.kill_switch_active && (
              <div
                role="status"
                className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-[10px] border border-[var(--badline)] bg-[color-mix(in_srgb,var(--bad)_7%,var(--paper))] px-4 py-2.5 text-[14px] text-[var(--bad)]"
              >
                <div className="space-y-1">
                  <div className="flex items-center gap-2 font-semibold">
                    <ShieldAlert className="h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>
                      עצירת חירום ננעלה — כל משימות העיבוד הופסקו והצעות העיבוד בוטלו עד לשחרור מאומת של מנהל מערכת.
                    </span>
                  </div>
                  {emergencyAckEntries.length > 0 && (
                    <div className="flex flex-wrap items-center gap-3 text-[13px]">
                      <span>סטטוס שערים:</span>
                      {emergencyAckEntries.map(([sid, ack]) => {
                        const label =
                          ack?.status === "acknowledged"
                            ? "אושר"
                            : ack?.status === "unconfirmed_unreachable" || ack?.status === "unverified_disconnected"
                              ? "לא אומתה (מנותק)"
                              : "התבקשה עצירה";
                        return (
                          <span key={sid} className="rounded-[6px] border border-[var(--badline)] px-2 py-0.5">
                            {siteLabelHe(sid)}: {label}
                          </span>
                        );
                      })}
                    </div>
                  )}
                </div>
                {isAdmin && (
                  <Button variant="danger" size="sm" onClick={openKillDialog}>
                    שחרור עצירת חירום
                  </Button>
                )}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Main Viewport Workspace (Each page pins its info headers & scrolls cleanly with hidden scrollbars) */}
      <main className="cg-main">
        {state.loading ? (
          <DashboardSkeleton />
        ) : (
          <>
            {activeTab === "overview" && (
              <KpiOverview
                connected={state.connected}
                nodes={state.nodes}
                sites={state.sites}
                jobs={state.jobs}
                policy={state.policy}
                deploymentTopology={state.deploymentTopology}
                topologyDisclosureHe={state.topologyDisclosureHe}
                fleetSummaryV2={state.fleetSummaryV2}
                demands={state.demands}
                serverAgents={state.serverAgents}
                canOperate={canOperate}
                onOpenNewJob={handleOpenNewJob}
                onNavigate={setActiveTab}
                onSelectNode={setSelectedNodeId}
                onSelectJob={(job) => setSelectedJobId(job.id)}
              />
            )}

            {activeTab === "nodes" && (
              <EndpointMap
                nodes={state.nodes}
                sites={state.sites}
                siteScope={state.siteScope}
                onChangeSiteScope={setSiteScope}
                onSelectNode={setSelectedNodeId}
                topologyDisclosureHe={state.topologyDisclosureHe}
              />
            )}

            {activeTab === "maintenance" && (
              <MaintenanceBacklogPanel
                incidents={state.maintenanceIncidents}
                potential={state.maintenancePotential ?? state.fleetSummaryV2?.potential ?? null}
                sites={state.sites}
                siteScope={state.siteScope}
                onChangeSiteScope={setSiteScope}
                canOperate={canOperate}
                onSelectNode={setSelectedNodeId}
                onAcknowledgeIncident={acknowledgeIncident}
                onRetestNode={retestNode}
                onRefresh={() => refreshV2Panels()}
                topologyDisclosureHe={state.topologyDisclosureHe}
              />
            )}

            {activeTab === "jobs" && (
              <JobsPanel
                jobs={state.jobs}
                benchmark={state.latestBenchmark}
                fleetSummaryV2={state.fleetSummaryV2}
                canOperate={canOperate}
                onUpdatePriority={updateJobPriority}
                onRunBenchmark={() => runBenchmark(500, 90)}
                onOpenReport={(jobId) => openFinalReport(jobId)}
                onOpenNewJob={() => handleOpenNewJob()}
                onSelectJob={(job) => setSelectedJobId(job.id)}
                topologyDisclosureHe={state.topologyDisclosureHe}
              />
            )}

            {activeTab === "servers" && (
              <ServerAgentPanel
                serverAgents={state.serverAgents}
                demands={state.demands}
                onFetchDemandDetail={fetchDemandDetail}
                onFetchDemandOutputs={fetchDemandOutputs}
                onRefresh={() => refreshV2Panels()}
                topologyDisclosureHe={state.topologyDisclosureHe}
              />
            )}

            {activeTab === "energy" && (
              <EnergyPanel
                nodes={state.nodes}
                sites={state.sites}
                siteScope={state.siteScope}
                onChangeSiteScope={setSiteScope}
                energySnapshots={state.energySnapshots}
                accounting={state.accounting}
                policy={state.policy}
                isAdmin={isAdmin}
                onUpdateTariff={(tariff) => updatePolicySettings({ tariff_ils_per_kwh: tariff })}
                onSimulateOrgScale={simulateOrgScale}
                onComparePlacements={comparePlacements}
                onOpenEnterprise20k={() => handleOpenSimDialog("enterprise20k")}
                onSelectNode={setSelectedNodeId}
                topologyDisclosureHe={state.topologyDisclosureHe}
              />
            )}

            {activeTab === "logs" && (
              <AgentLogPanel
                agentLogs={state.agentLogs}
                policyAudits={state.policyAudits}
                sites={state.sites}
                siteScope={state.siteScope}
                onChangeSiteScope={setSiteScope}
                topologyDisclosureHe={state.topologyDisclosureHe}
              />
            )}
          </>
        )}
      </main>

      {/* Shared Global 8-Check Workstation Health Drawer */}
      <NodeHealthDrawer
        node={selectedNode}
        onClose={() => setSelectedNodeId(null)}
        canOperate={canOperate}
        labControlsAllowed={canRunLab}
        isGatewayTopology={isGatewayTopology}
        onFetchNodeHealth={fetchNodeHealth}
        onFetchNodeDetail={fetchNodeDetail}
        onRetestNode={retestNode}
        onAcknowledgeIncident={acknowledgeIncident}
        onInjectOrClearFault={injectOrClearFault}
        onToggleProtectedSession={toggleProtectedSession}
        onTriggerLocalReclaim={triggerLocalReclaim}
        onSimulateUserReturn={simulateUserReturn}
        onSetNodePresence={setNodePresence}
        onSetNodeAvailable={setNodeAvailable}
        onSetNodePower={setNodePower}
        onSimulateNodeOffline={simulateNodeOffline}
      />

      {/* Dialogs (keyed on open state so initialTaskType / initialTab initialize cleanly without effect cascades) */}
      <NewJobDialog
        key={newJobOpen ? `job-open-${newJobInitialTaskType ?? "default"}` : "job-closed"}
        open={newJobOpen}
        onClose={() => {
          setNewJobOpen(false);
          setNewJobInitialTaskType(null);
        }}
        initialTaskType={newJobInitialTaskType}
        planner={state.planner}
        sites={state.sites}
        nodes={state.nodes}
        registeredExecutors={state.registeredExecutors}
        killSwitchActive={state.policy.kill_switch_active}
        onSubmitGoal={submitGoal}
        onCreateJob={createJob}
      />

      <SimulationDialog
        key={simDialogOpen ? `sim-open-${simDialogInitialTab}` : "sim-closed"}
        open={simDialogOpen}
        initialTab={simDialogInitialTab}
        onClose={() => setSimDialogOpen(false)}
        nodes={state.nodes}
        sites={state.sites}
        policy={state.policy}
        planner={state.planner}
        isGatewayTopology={isGatewayTopology}
        canRunLab={canRunLab}
        isAdmin={isAdmin}
        onResetLab={resetLab}
        onAdvanceClock={advanceLabClock}
        onSimulateUserReturn={simulateUserReturn}
        onTriggerLocalReclaim={triggerLocalReclaim}
        onSimulateNodeOffline={simulateNodeOffline}
        onDisconnectSite={disconnectSite}
        onReconnectSite={reconnectSite}
        onOverloadSite={overloadSite}
        onInjectOrClearFault={injectOrClearFault}
        onToggleProtectedSession={toggleProtectedSession}
        onSetPowerCap={handleTogglePowerCap}
        onClearPowerCap={handleClearPowerCap}
        onRunBenchmark={async () => {
          await runBenchmark(500, 90);
          setActiveTab("jobs");
        }}
        onOpenReport={() => openFinalReport()}
        onSimulateEnterprise20k={simulateEnterprise20k}
      />

      <JobDetailDialog
        job={selectedJob}
        onClose={() => setSelectedJobId(null)}
        onOpenReport={(jobId) => openFinalReport(jobId)}
        onFetchJobOutputs={fetchJobOutputs}
      />

      <DialogShell
        open={killConfirmOpen}
        onClose={() => setKillConfirmOpen(false)}
        title={state.policy.kill_switch_active ? "שחרור עצירת חירום" : "עצירת חירום"}
      >
        <form onSubmit={handleConfirmKillSwitch} className="px-[24px] py-[22px]">
          <p className="text-[15px] leading-[1.7] text-[var(--muted)]">
            {state.policy.kill_switch_active
              ? "שחרור עצירת החירום יתיר מחדש הקצאת משימות לעמדות בעלות הצעת עיבוד פעילה. הפעולה נרשמת ביומן הביקורת ודורשת אימות מנהל מערכת מחדש."
              : "הפעלת עצירת החירום תנעל את המערכת בבסיס הנתונים, תבטל משימות פעילות והצעות עיבוד, ותשלח בקשת עצירה מיידית לכל שערי האתרים."}
          </p>

          {emergencyAckEntries.length > 0 && state.policy.kill_switch_active && (
            <div className="mt-4 rounded-[8px] border border-[var(--line)] bg-[var(--wash)] p-3 text-[13px]">
              <div className="mb-1.5 font-medium text-[var(--ink)]">סטטוס אישור עצירה לפי אתר</div>
              {emergencyAckEntries.map(([sid, ack]) => (
                <div key={sid} className="flex items-center justify-between py-0.5 text-[var(--muted)]">
                  <span>{siteLabelHe(sid)}</span>
                  <span className="font-medium text-[var(--ink)]">
                    {ack?.status === "acknowledged"
                      ? "אושר"
                      : ack?.status === "unconfirmed_unreachable" || ack?.status === "unverified_disconnected"
                        ? "לא אומתה (שער מנותק)"
                        : "התבקשה עצירה"}
                  </span>
                </div>
              ))}
            </div>
          )}

          {state.policy.kill_switch_active && state.authMode === "enforced" && (
            <div className="mt-4 space-y-3 rounded-[10px] border border-[var(--line)] bg-[var(--wash)] p-4">
              <div className="text-[13px] font-semibold text-[var(--ink)]">אימות מנהל מערכת מחדש (חובה)</div>
              <label className="block text-[13px] text-[var(--muted)]">
                שם משתמש מנהל
                <input
                  type="text"
                  value={reauthUsername}
                  onChange={(e) => setReauthUsername(e.target.value)}
                  disabled={killBusy || !isAdmin}
                  dir="ltr"
                  className="cg-input mt-1 block w-full py-1.5 text-left"
                />
              </label>
              <label className="block text-[13px] text-[var(--muted)]">
                סיסמת מנהל
                <input
                  type="password"
                  value={reauthPassword}
                  onChange={(e) => setReauthPassword(e.target.value)}
                  disabled={killBusy || !isAdmin}
                  dir="ltr"
                  placeholder="••••••••"
                  className="cg-input mt-1 block w-full py-1.5 text-left"
                />
              </label>
            </div>
          )}

          {reauthError && (
            <p role="alert" className="mt-3 text-[14px] text-[var(--bad)]">
              {reauthError}
            </p>
          )}

          <div className="mt-[25px] flex flex-wrap items-center justify-between gap-2">
            <Button variant="secondary" onClick={() => setKillConfirmOpen(false)} disabled={killBusy}>
              ביטול
            </Button>
            <Button
              type="submit"
              variant={state.policy.kill_switch_active ? "primary" : "danger-solid"}
              loading={killBusy}
              disabled={state.policy.kill_switch_active && state.authMode === "enforced" && !isAdmin}
            >
              {state.policy.kill_switch_active ? "אימות ושחרור עצירת חירום" : "הפעל עצירת חירום"}
            </Button>
          </div>
        </form>
      </DialogShell>

      <FinalReportModal
        open={state.reportModalOpen}
        report={state.finalReport}
        onClose={() => setReportModalOpen(false)}
      />

      {/* Toast Stack */}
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
