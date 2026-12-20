import React, { useEffect, useState } from "react";
import {
  Activity,
  Brain,
  Cpu,
  FlaskConical,
  Info,
  LayoutDashboard,
  ListChecks,
  Menu,
  OctagonAlert,
  PanelRightClose,
  PanelRightOpen,
  RefreshCw,
  Server,
  ShieldCheck,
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
import { Button } from "./components/ui/Button";
import { Ltr } from "./components/ui/Ltr";
import { DashboardSkeleton } from "./components/ui/Skeleton";

export type NavTab = "overview" | "nodes" | "jobs" | "energy" | "logs";

const TAB_META: Record<NavTab, { title: string; subtitle: string; shortcut: string }> = {
  overview: {
    title: "סקירה מרכזית",
    subtitle: "שליטה אסטרטגית, תזמור מטרות בשפה טבעית ותמונת מצב אשכול חיה",
    shortcut: "1",
  },
  nodes: {
    title: "מפת עמדות חיה",
    subtitle: "ניטור בזמן אמת, סינון, טבלת טלמטריה ופעולות ישירות לכל עמדה",
    shortcut: "2",
  },
  jobs: {
    title: "ניהול משימות והשוואה",
    subtitle: "מעקב מקטעי ONNX Embeddings, עדיפויות והשוואת 3 מצבי הפעלה",
    shortcut: "3",
  },
  energy: {
    title: "אנרגיה והתייעלות",
    subtitle: "צריכת הספק חיה מול בסיס, דירוג docs/Wh וסימולטור הרחבה ארגונית",
    shortcut: "4",
  },
  logs: {
    title: "יומן החלטות הסוכן",
    subtitle: "ציר החלטות אוטונומי ויומן ביקורת מדיניות בלתי ניתן לשינוי",
    shortcut: "5",
  },
};

const TAB_ORDER: NavTab[] = ["overview", "nodes", "jobs", "energy", "logs"];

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
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [demoBarVisible, setDemoBarVisible] = useState(true);
  const [disclosureOpen, setDisclosureOpen] = useState(false);

  // Power-user keyboard navigation (keys 1-5 switch views when not typing in form fields)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      const idx = Number(e.key) - 1;
      if (idx >= 0 && idx < TAB_ORDER.length) {
        setActiveTab(TAB_ORDER[idx]);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const handleSelectNode = (nodeId: string) => {
    setSelectedNodeId(nodeId);
    setActiveTab("nodes");
  };

  const runningJobsCount = state.jobs.filter((j) => j.status === "running").length;
  const activeJob = state.jobs.find((j) => j.status === "running");
  const latestSnap = state.energySnapshots[state.energySnapshots.length - 1];
  const liveWatts =
    latestSnap?.actual_watts ??
    state.nodes.reduce((acc, n) => acc + (n.status === "offline" ? 0 : n.estimated_watts), 0);
  const baselineWatts =
    latestSnap?.baseline_watts ??
    state.nodes.reduce(
      (acc, n) => acc + (n.status === "offline" ? 0 : Math.max(n.idle_watts, n.estimated_watts)),
      0
    );
  const savedWatts = Math.max(0, baselineWatts - liveWatts);

  const navItems: Array<{
    id: NavTab;
    label: string;
    icon: React.ReactNode;
    badge?: number;
    shortcut: string;
  }> = [
    {
      id: "overview",
      label: "סקירה מרכזית",
      icon: <LayoutDashboard className="h-4 w-4" />,
      shortcut: "1",
    },
    {
      id: "nodes",
      label: "מפת עמדות חיה",
      icon: <Server className="h-4 w-4" />,
      badge: state.nodes.length,
      shortcut: "2",
    },
    {
      id: "jobs",
      label: "ניהול משימות והשוואה",
      icon: <ListChecks className="h-4 w-4" />,
      badge: runningJobsCount || undefined,
      shortcut: "3",
    },
    {
      id: "energy",
      label: "אנרגיה והתייעלות",
      icon: <Zap className="h-4 w-4" />,
      shortcut: "4",
    },
    {
      id: "logs",
      label: "יומן החלטות הסוכן",
      icon: <Brain className="h-4 w-4" />,
      badge: state.agentLogs.length || undefined,
      shortcut: "5",
    },
  ];

  const renderSidebarContent = (collapsed: boolean) => (
    <div className="flex h-full flex-col">
      {/* Brand Row */}
      <div className="flex h-[52px] shrink-0 items-center justify-between border-b border-[var(--border-subtle)] px-3.5">
        <div className="flex min-w-0 items-center gap-2.5">
          <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[7px] border border-[var(--border-default)] bg-elevated text-ink-primary">
            <Cpu className="h-4 w-4" aria-hidden="true" />
          </div>
          {!collapsed && (
            <div className="min-w-0">
              <div className="flex items-center gap-1.5">
                <span className="truncate text-[13px] font-semibold tracking-tight text-ink-primary">
                  ComputeGrid
                </span>
                <span className="rounded bg-subtle px-1 py-0.5 font-mono text-[10px] font-medium text-ink-secondary">
                  AI
                </span>
              </div>
              <p className="truncate text-[10px] text-ink-muted">ניהול מחשוב ואנרגיה</p>
            </div>
          )}
        </div>
        <button
          type="button"
          onClick={() => setSidebarCollapsed((c) => !c)}
          aria-label={collapsed ? "הרחב תפריט צד" : "כווץ תפריט צד"}
          className="hidden h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-[6px] text-ink-muted transition-colors hover:bg-elevated hover:text-ink-primary lg:inline-flex"
        >
          {collapsed ? (
            <PanelRightOpen className="h-3.5 w-3.5" aria-hidden="true" />
          ) : (
            <PanelRightClose className="h-3.5 w-3.5" aria-hidden="true" />
          )}
        </button>
      </div>

      {/* Primary Navigation */}
      <nav aria-label="ניווט ראשי" className="flex-1 space-y-1 overflow-y-auto px-2.5 py-3">
        {navItems.map((item) => {
          const active = activeTab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              title={collapsed ? item.label : undefined}
              aria-current={active ? "page" : undefined}
              onClick={() => {
                setActiveTab(item.id);
                setMobileMenuOpen(false);
              }}
              className={`group flex w-full cursor-pointer items-center justify-between gap-2 rounded-[7px] border px-2.5 py-2 text-[13px] transition-colors duration-150 ${
                active
                  ? "border-[var(--border-default)] bg-elevated font-medium text-ink-primary"
                  : "border-transparent text-ink-secondary hover:bg-surface hover:text-ink-primary"
              }`}
            >
              <span className="flex min-w-0 items-center gap-2.5">
                <span
                  className={`shrink-0 ${
                    active ? "text-[#3B82F6]" : "text-ink-muted group-hover:text-ink-secondary"
                  }`}
                  aria-hidden="true"
                >
                  {item.icon}
                </span>
                {!collapsed && <span className="truncate">{item.label}</span>}
              </span>
              {!collapsed && (
                <span className="flex shrink-0 items-center gap-1.5">
                  {item.badge !== undefined && (
                    <Ltr className="rounded bg-subtle px-1.5 py-0.5 font-mono text-[10px] text-ink-secondary">
                      {item.badge}
                    </Ltr>
                  )}
                  <kbd className="hidden rounded border border-[var(--border-subtle)] px-1 font-mono text-[10px] text-ink-faint xl:inline-block">
                    {item.shortcut}
                  </kbd>
                </span>
              )}
            </button>
          );
        })}
      </nav>

      {/* Pinned Operational Footer */}
      <div className="space-y-2.5 border-t border-[var(--border-subtle)] p-3">
        {!collapsed && (
          <div className="space-y-1.5 rounded-[8px] border border-[var(--border-subtle)] bg-surface px-2.5 py-2 text-[11px]">
            <div className="flex items-center justify-between gap-2">
              <span className="flex items-center gap-1.5 text-ink-secondary">
                <span
                  className={`h-2 w-2 rounded-full ${
                    state.connected ? "bg-[#10B981]" : "bg-[#EF4444]"
                  }`}
                  aria-hidden="true"
                />
                {state.connected ? "מחובר בזמן אמת" : "מתחבר מחדש..."}
              </span>
              <Ltr mono className="text-[10px] text-ink-muted">
                WS
              </Ltr>
            </div>
            <div className="flex items-center justify-between gap-1.5 border-t border-[var(--border-subtle)] pt-1.5">
              <span className="truncate text-ink-muted">מנוע תכנון:</span>
              <span
                className={`truncate font-medium ${
                  state.planner.ollama_available ? "text-[#93C5FD]" : "text-ink-secondary"
                }`}
                title={state.planner.active_label_he}
              >
                {state.planner.active_label_he}
              </span>
            </div>
          </div>
        )}

        {/* Global Kill Switch */}
        <button
          type="button"
          onClick={() => toggleKillSwitch(!state.policy.kill_switch_active)}
          title={
            state.policy.kill_switch_active
              ? "השבתת חירום פעילה — לחץ לשחרור"
              : "השבתת חירום (Kill Switch)"
          }
          className={`flex w-full cursor-pointer items-center justify-center gap-2 rounded-[8px] border px-2.5 py-2 text-xs font-semibold transition-colors duration-150 ${
            state.policy.kill_switch_active
              ? "border-[#EF4444] bg-[#DC2626] text-white hover:bg-[#B91C1C]"
              : "border-[rgba(239,68,68,0.34)] bg-[rgba(239,68,68,0.10)] text-[#FCA5A5] hover:border-[#EF4444] hover:bg-[#DC2626] hover:text-white"
          }`}
        >
          <OctagonAlert className="h-4 w-4 shrink-0" aria-hidden="true" />
          {!collapsed && (
            <span className="truncate">
              {state.policy.kill_switch_active
                ? "השבתת חירום פעילה (שחרר)"
                : "השבתת חירום (Kill Switch)"}
            </span>
          )}
        </button>
      </div>
    </div>
  );

  const currentMeta = TAB_META[activeTab];

  return (
    <div className="flex min-h-screen bg-canvas text-ink-primary">
      {/* Desktop Fixed RTL Sidebar (Right side in RTL) */}
      <aside
        className={`hidden shrink-0 border-e border-[var(--border-subtle)] bg-sidebar transition-[width] duration-200 ease-expo lg:block ${
          sidebarCollapsed ? "w-[64px]" : "w-[232px]"
        }`}
      >
        <div className="sticky top-0 h-screen">{renderSidebarContent(sidebarCollapsed)}</div>
      </aside>

      {/* Mobile Navigation Drawer */}
      {mobileMenuOpen && (
        <div
          className="fixed inset-0 z-50 flex justify-start bg-black/70 backdrop-blur-[2px] lg:hidden"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) setMobileMenuOpen(false);
          }}
        >
          <div className="h-full w-[256px] border-e border-[var(--border-default)] bg-sidebar shadow-dialog">
            {renderSidebarContent(false)}
          </div>
        </div>
      )}

      {/* Main Content Area */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Slim 52px Top Utility Bar */}
        <header className="sticky top-0 z-30 flex h-[52px] shrink-0 items-center justify-between gap-3 border-b border-[var(--border-subtle)] bg-canvas/90 px-4 backdrop-blur-md lg:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <button
              type="button"
              aria-label="פתח תפריט ניווט"
              onClick={() => setMobileMenuOpen(true)}
              className="inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-[7px] border border-[var(--border-subtle)] bg-surface text-ink-secondary hover:text-ink-primary lg:hidden"
            >
              <Menu className="h-4 w-4" aria-hidden="true" />
            </button>
            <div className="min-w-0">
              <div className="flex items-center gap-2.5">
                <h1 className="truncate text-[14px] font-semibold text-ink-primary">
                  {currentMeta.title}
                </h1>
                {activeJob && (
                  <button
                    type="button"
                    onClick={() => setActiveTab("jobs")}
                    className="hidden cursor-pointer items-center gap-1.5 rounded-full border border-[var(--status-processing-border)] bg-[var(--status-processing-bg)] px-2.5 py-0.5 text-[11px] font-medium text-[#93C5FD] transition hover:brightness-110 sm:inline-flex"
                  >
                    <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[#3B82F6]" />
                    <span>עיבוד פעיל</span>
                    <Ltr mono>{activeJob.progress_percent.toFixed(0)}%</Ltr>
                  </button>
                )}
              </div>
              <p className="hidden truncate text-[11px] text-ink-muted md:block">
                {currentMeta.subtitle}
              </p>
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-2">
            {/* Live Power Readout */}
            <div
              className="hidden h-8 items-center gap-2 rounded-[7px] border border-[var(--border-subtle)] bg-surface px-3 text-xs sm:flex"
              title="צריכת הספק חיה של האשכול לעומת בסיס ללא שינה"
            >
              <Zap className="h-3.5 w-3.5 shrink-0 text-[#F59E0B]" aria-hidden="true" />
              <Ltr mono className="font-semibold text-ink-primary">
                {Math.round(liveWatts)}W
              </Ltr>
              {savedWatts > 0 && (
                <>
                  <span className="h-3 w-px bg-[var(--border-default)]" aria-hidden="true" />
                  <Ltr mono className="text-[11px] font-medium text-[#34D399]">
                    -{Math.round(savedWatts)}W
                  </Ltr>
                </>
              )}
            </div>

            {/* Compact Air-Gap & Topology Disclosure Toggle */}
            <button
              type="button"
              onClick={() => setDisclosureOpen((v) => !v)}
              aria-expanded={disclosureOpen}
              className={`inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-[7px] border px-2.5 text-[11px] font-medium transition-colors ${
                disclosureOpen
                  ? "border-[var(--border-strong)] bg-elevated text-ink-primary"
                  : "border-[var(--border-subtle)] bg-surface text-ink-secondary hover:border-[var(--border-default)] hover:text-ink-primary"
              }`}
            >
              <ShieldCheck className="h-3.5 w-3.5 text-[#10B981]" aria-hidden="true" />
              <span className="hidden xl:inline">100% מקומי • ONNX • [סימולציה]</span>
              <span className="xl:hidden">שקיפות</span>
            </button>

            {/* Demo Strip Toggle */}
            <button
              type="button"
              onClick={() => setDemoBarVisible((v) => !v)}
              aria-pressed={demoBarVisible}
              className={`inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-[7px] border px-2.5 text-[11px] font-medium transition-colors ${
                demoBarVisible
                  ? "border-[var(--accent-primary-border)] bg-[var(--accent-primary-subtle)] text-[#93C5FD]"
                  : "border-[var(--border-subtle)] bg-surface text-ink-secondary hover:border-[var(--border-default)] hover:text-ink-primary"
              }`}
            >
              <FlaskConical className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="hidden sm:inline">פקדי הדגמה</span>
            </button>
          </div>
        </header>

        {/* Main Scrollable Workspace */}
        <main className="mx-auto w-full max-w-[1680px] flex-1 space-y-4 px-4 py-4 lg:px-6 lg:py-5">
          {/* Expandable Credibility & Single-Host Disclosure */}
          {disclosureOpen && state.topologyDisclosureHe && (
            <div className="animate-cg-fade flex items-start justify-between gap-3 rounded-[9px] border border-[var(--border-default)] bg-elevated px-3.5 py-2.5 text-xs text-ink-secondary">
              <div className="flex items-start gap-2.5">
                <Info className="mt-0.5 h-4 w-4 shrink-0 text-[#3B82F6]" aria-hidden="true" />
                <div className="space-y-1">
                  <p className="text-ink-primary">{state.topologyDisclosureHe}</p>
                  <p className="text-[11px] text-ink-muted">
                    אפס קריאות ענן או CDN חיצוני • מסמכים סינתטיים בלבד • מצב שינה במעבדה מסומן [סימולציה] (נתמכת שינת OS אמיתית במכונות ייעודיות דרך <Ltr mono>ALLOW_REAL_OS_SLEEP=true</Ltr>).
                  </p>
                </div>
              </div>
              <button
                type="button"
                aria-label="סגור הודעת שקיפות"
                onClick={() => setDisclosureOpen(false)}
                className="cursor-pointer rounded p-1 text-ink-muted hover:bg-subtle hover:text-ink-primary"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          )}

          {/* Connection Error / Offline Recovery Banner */}
          {state.error && (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-3 rounded-[9px] border border-[var(--status-offline-border)] bg-[var(--status-offline-bg)] px-4 py-2.5 text-xs text-[#FCA5A5]"
            >
              <div className="flex items-center gap-2">
                <Activity className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{state.error}</span>
              </div>
              <Button
                variant="secondary"
                size="xs"
                onClick={refreshState}
                icon={<RefreshCw className="h-3.5 w-3.5" />}
              >
                נסה להתחבר מחדש
              </Button>
            </div>
          )}

          {/* Compact Judge Demo Command Strip */}
          <DemoControlBar
            visible={demoBarVisible}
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

          {/* Active Screen */}
          {state.loading ? (
            <DashboardSkeleton />
          ) : (
            <div className="animate-cg-fade">
              {activeTab === "overview" && (
                <KpiOverview
                  nodes={state.nodes}
                  jobs={state.jobs}
                  agentLogs={state.agentLogs}
                  energySnapshots={state.energySnapshots}
                  policy={state.policy}
                  planner={state.planner}
                  topologyDisclosureHe={state.topologyDisclosureHe}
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
                  onNavigateToOverview={() => setActiveTab("overview")}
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
                <AgentLogPanel
                  agentLogs={state.agentLogs}
                  policyAudits={state.policyAudits}
                  onNavigateToOverview={() => setActiveTab("overview")}
                />
              )}
            </div>
          )}
        </main>
      </div>

      {/* Final Executive Efficiency Report Modal */}
      <FinalReportModal
        open={state.reportModalOpen}
        report={state.finalReport}
        onClose={() => setReportModalOpen(false)}
      />

      {/* Accessible Live Toast Stack (bottom-end = bottom-left in RTL) */}
      <div
        aria-live="polite"
        aria-atomic="false"
        className="pointer-events-none fixed bottom-4 end-4 z-50 flex w-full max-w-sm flex-col gap-2"
      >
        {state.toasts.map((t) => {
          const accent =
            t.kind === "error"
              ? "#EF4444"
              : t.kind === "warning"
              ? "#F59E0B"
              : t.kind === "success"
              ? "#10B981"
              : "#3B82F6";
          return (
            <div
              key={t.id}
              className="animate-cg-fade pointer-events-auto flex items-start justify-between gap-3 rounded-[9px] border border-[var(--border-default)] bg-elevated px-3.5 py-2.5 text-xs text-ink-primary shadow-popover"
            >
              <div className="flex items-start gap-2.5">
                <span
                  className="mt-1 h-2 w-2 shrink-0 rounded-full"
                  style={{ backgroundColor: accent }}
                  aria-hidden="true"
                />
                <span className="leading-relaxed">{t.message}</span>
              </div>
              <button
                type="button"
                aria-label="סגור התראה"
                onClick={() => dismissToast(t.id)}
                className="shrink-0 cursor-pointer rounded p-0.5 text-ink-muted hover:bg-subtle hover:text-ink-primary"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          );
        })}
      </div>
    </div>
  );
}
