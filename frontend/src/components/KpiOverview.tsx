import React from "react";
import {
  ArrowDownRight,
  ArrowLeft,
  ArrowUpRight,
  Check,
  CheckCircle2,
  CircuitBoard,
  Clock,
  Cpu,
  FileText,
  Info,
  Loader2,
  Play,
  Plus,
  ShieldAlert,
  Workflow,
  XCircle,
  Zap,
} from "lucide-react";
import type { NavTab } from "../App";
import type { AgentLogEntry, EnergySnapshot, JobInfo, NodeInfo, PolicySettings } from "../types";
import { formatTimeLtr } from "../types";
import {
  renderMixedHebrew,
  summarizeDecision,
  topologyLabelHe,
} from "../utils/hebrewFormat";
import { Button } from "./ui/Button";
import { Ltr } from "./ui/Ltr";
import { PowerChart } from "./ui/PowerChart";

interface KpiOverviewProps {
  nodes: NodeInfo[];
  jobs: JobInfo[];
  energySnapshots: EnergySnapshot[];
  agentLogs: AgentLogEntry[];
  policy: PolicySettings;
  deploymentTopology: string;
  topologyDisclosureHe: string;
  onOpenNewJob: () => void;
  onNavigate: (tab: NavTab) => void;
  onSelectJob: (job: JobInfo) => void;
  onOpenDecision: (decisionId: number) => void;
}

function eventIcon(entry: AgentLogEntry) {
  if (entry.policy_verdict === "blocked") return ShieldAlert;
  const t = entry.event_type.toUpperCase();
  if (t.includes("POWER") || t.includes("ENERGY")) return Zap;
  if (t.includes("COMPLETED")) return Check;
  if (t.includes("PLAN_CREATED") || t.includes("PLAN_SUMMARY") || t.includes("GOAL")) return Play;
  if (t.includes("REPLAN") || t.includes("USER_RETURN") || t.includes("OFFLINE")) return Workflow;
  return FileText;
}

function statusRank(status: NodeInfo["status"]): number {
  switch (status) {
    case "processing":
      return 0;
    case "available":
      return 1;
    case "user_active":
      return 2;
    case "sleep":
      return 3;
    default:
      return 4;
  }
}

function stripColorClass(status: NodeInfo["status"]): string {
  switch (status) {
    case "processing":
      return "blue";
    case "available":
      return "ok";
    case "user_active":
      return "busy";
    case "sleep":
      return "idle";
    default:
      return "bad";
  }
}

function JobStatusCell({ status }: { status: JobInfo["status"] }) {
  if (status === "completed") {
    return (
      <span className="cg-status text-[var(--good)]">
        <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
        הושלמה
      </span>
    );
  }
  if (status === "running") {
    return (
      <span className="cg-status text-[var(--accent)]">
        <Loader2 className="h-4 w-4 shrink-0 animate-spin" aria-hidden="true" />
        בעיבוד
      </span>
    );
  }
  if (status === "queued") {
    return (
      <span className="cg-status text-[var(--muted)]">
        <Clock className="h-4 w-4 shrink-0" aria-hidden="true" />
        בהמתנה
      </span>
    );
  }
  return (
    <span className="cg-status text-[var(--bad)]">
      <XCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
      {status === "cancelled" ? "בוטלה" : "נכשלה"}
    </span>
  );
}

export const KpiOverview: React.FC<KpiOverviewProps> = ({
  nodes,
  jobs,
  energySnapshots,
  agentLogs,
  policy,
  deploymentTopology,
  topologyDisclosureHe,
  onOpenNewJob,
  onNavigate,
  onSelectJob,
  onOpenDecision,
}) => {
  const totalNodes = nodes.length;
  const connectedNodes = nodes.filter((n) => n.connected).length;
  const processingNodes = nodes.filter((n) => n.status === "processing").length;
  const availableNodes = nodes.filter((n) => n.status === "available").length;
  const userActiveNodes = nodes.filter((n) => n.status === "user_active").length;
  const sleepNodes = nodes.filter((n) => n.status === "sleep").length;
  const offlineNodes = nodes.filter((n) => n.status === "offline" || n.status === "error").length;

  const freeCores = nodes
    .filter((n) => n.status === "available")
    .reduce((sum, n) => sum + n.cpu_cores, 0);

  const availableGpus = nodes.filter((n) => n.status === "available" && Boolean(n.gpu_profile)).length;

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

  const wattsDelta = baselineWatts - actualWatts;
  const savingsPct = baselineWatts > 0 ? (wattsDelta / baselineWatts) * 100 : 0;

  const lastUpdateIso =
    latestSnap?.timestamp ||
    nodes.map((n) => n.updated_at).sort().slice(-1)[0] ||
    null;

  const activeJob = jobs.find((j) => j.status === "running");
  const recentJobs = jobs.slice(0, 4);
  const recentDecisions = [...agentLogs].reverse().slice(0, 3);
  const sortedStripNodes = [...nodes].sort(
    (a, b) => statusRank(a.status) - statusRank(b.status) || a.node_id.localeCompare(b.node_id)
  );

  const statusRows: Array<{ key: string; dot: string; label: string; count: number }> = [
    ...(processingNodes > 0
      ? [{ key: "processing", dot: "blue", label: "מבצעות עיבוד", count: processingNodes }]
      : []),
    { key: "available", dot: "ok", label: "זמינות לעיבוד", count: availableNodes },
    { key: "user_active", dot: "busy", label: "בשימוש העובדים", count: userActiveNodes },
    { key: "sleep", dot: "idle", label: "במצב שינה", count: sleepNodes },
    ...(offlineNodes > 0
      ? [{ key: "offline", dot: "bad", label: "תקלה או ניתוק", count: offlineNodes }]
      : []),
  ];

  return (
    <div>
      {/* Page Title & Primary Action */}
      <div className="cg-title-row">
        <div>
          <h1 className="cg-h1">סקירת האשכול</h1>
          <div className="cg-subtitle">
            <span>{topologyLabelHe(deploymentTopology)}</span>
            <i className="cg-divdot" aria-hidden="true" />
            <span>
              עודכן ב־<Ltr>{formatTimeLtr(lastUpdateIso)}</Ltr>
            </span>
          </div>
        </div>

        <div className="flex items-center gap-3">
          <Button
            variant="primary"
            icon={<Plus className="h-[18px] w-[18px]" />}
            onClick={onOpenNewJob}
          >
            משימה חדשה
          </Button>
        </div>
      </div>

      {/* Live Running Job Progress Strip — shown ONLY while work is actively executing */}
      {activeJob && (
        <section
          aria-label="משימה פעילה כעת"
          className="cg-panel mb-[var(--g)] px-[var(--pad)] py-[18px]"
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-3">
              <span className="cg-status font-semibold text-[var(--accent)]">
                <i className="cg-dot blue" aria-hidden="true" />
                בעיבוד כעת
              </span>
              <span className="text-[15px] font-semibold text-[var(--ink)]">
                {renderMixedHebrew(activeJob.title)}
              </span>
              <span className="text-[13px] text-[var(--soft)]">
                <Ltr>{activeJob.id}</Ltr>
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-4 text-[14px] text-[var(--muted)]">
              <span>
                <Ltr className="font-semibold text-[var(--ink)]">
                  {activeJob.completed_docs} / {activeJob.total_docs}
                </Ltr>{" "}
                מסמכים (<Ltr>{activeJob.progress_percent.toFixed(0)}%</Ltr>)
              </span>
              <Ltr>{activeJob.throughput_docs_per_sec.toFixed(1)} docs/s</Ltr>
              {activeJob.eta_sec != null && (
                <span>
                  זמן משוער: <Ltr>{Math.round(activeJob.eta_sec)}s</Ltr>
                </span>
              )}
            </div>
          </div>

          <div
            className="mt-3 h-[6px] w-full overflow-hidden rounded-full bg-[var(--track)]"
            role="progressbar"
            aria-valuenow={Math.round(activeJob.progress_percent)}
            aria-valuemin={0}
            aria-valuemax={100}
          >
            <div
              className="h-full rounded-full bg-[var(--blue)] transition-all duration-300"
              style={{ width: `${Math.min(100, Math.max(2, activeJob.progress_percent))}%` }}
            />
          </div>

          {activeJob.assigned_node_ids.length > 0 && (
            <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-[13px] text-[var(--muted)]">
              <span>
                עמדות משתתפות: <Ltr>{activeJob.assigned_node_ids.join(", ")}</Ltr>
              </span>
              <button
                type="button"
                className="cg-link text-[13px]"
                onClick={() => onSelectJob(activeJob)}
              >
                פרטי המשימה
                <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          )}
        </section>
      )}

      {/* Top Asymmetric Split: Cluster Power (Primary 2.07fr) + Workstations Capacity (1fr) */}
      <div className="cg-split">
        <section className="cg-panel cg-figure-panel">
          <div className="cg-measure-hd">
            <h2 className="cg-h2">הספק האשכול</h2>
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
            snapshots={energySnapshots}
            powerCapWatts={policy.max_cluster_power_watts}
          />
        </section>

        <section className="cg-panel cg-capacity">
          <div className="flex items-center justify-between gap-4">
            <h2 className="cg-h2">מצב העמדות</h2>
            <button type="button" className="cg-link" onClick={() => onNavigate("nodes")}>
              לכל העמדות
              <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>

          <div className="cg-measures">
            <bdi className="cg-value" dir="ltr">
              {connectedNodes}
              <span className="cg-unit"> / {totalNodes}</span>
            </bdi>
            <span className="cg-note">עמדות מחוברות</span>
          </div>

          <div
            className="cg-strip"
            style={{
              gridTemplateColumns: `repeat(${Math.max(sortedStripNodes.length, 1)}, 1fr)`,
            }}
            aria-label="התפלגות מצבי העמדות"
          >
            {sortedStripNodes.map((n) => (
              <span
                key={n.node_id}
                className={stripColorClass(n.status)}
                title={`${n.node_id} · ${n.display_name_he}`}
              />
            ))}
          </div>

          <div className="cg-caplist">
            {statusRows.map((row) => (
              <div key={row.key} className="cg-caplist-row">
                <span className="cg-status">
                  <i className={`cg-dot ${row.dot}`} aria-hidden="true" />
                  {row.label}
                </span>
                <b>{row.count}</b>
              </div>
            ))}
          </div>

          <footer className="cg-capacity-footer">
            <span>
              <Cpu aria-hidden="true" />
              <Ltr>{freeCores}</Ltr> ליבות פנויות
            </span>
            <span>
              <CircuitBoard aria-hidden="true" />
              <Ltr>{availableGpus} GPU</Ltr> {availableGpus === 1 ? "זמין" : "זמינים"}
            </span>
          </footer>
        </section>
      </div>

      {/* Bottom Asymmetric Split: Recent Jobs (Primary 2.07fr) + Recent Decisions (1fr) */}
      <div className="cg-split cg-gap-top">
        <section className="cg-panel">
          <div className="cg-panel-head">
            <h2 className="cg-h2">משימות אחרונות</h2>
            <button type="button" className="cg-link" onClick={() => onNavigate("jobs")}>
              לכל המשימות
              <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>

          {recentJobs.length === 0 ? (
            <div className="border-t border-[var(--rule)] px-[var(--pad)] py-10 text-center text-[14px] text-[var(--muted)]">
              טרם הורצו משימות עיבוד באשכול. לחץ על ״משימה חדשה״ כדי להתחיל.
            </div>
          ) : (
            <div className="cg-table-frame">
              <table className="cg-table jobshort" aria-label="משימות אחרונות">
                <thead>
                  <tr>
                    <th>משימה</th>
                    <th>מצב</th>
                    <th className="cg-hide-small">מסמכים</th>
                    <th className="cg-hide-med">קצב עיבוד</th>
                    <th className="end">סיום</th>
                  </tr>
                </thead>
                <tbody>
                  {recentJobs.map((job) => (
                    <tr
                      key={job.id}
                      className="cg-row-click"
                      onClick={() => onSelectJob(job)}
                    >
                      <td className="font-medium text-[var(--ink)]">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            onSelectJob(job);
                          }}
                          className="cursor-pointer border-0 bg-transparent p-0 text-start font-medium text-inherit hover:text-[var(--accent)]"
                        >
                          {renderMixedHebrew(job.title)}
                        </button>
                      </td>
                      <td>
                        <JobStatusCell status={job.status} />
                      </td>
                      <td className="cg-hide-small">
                        <Ltr>
                          {job.completed_docs} / {job.total_docs}
                        </Ltr>
                      </td>
                      <td className="cg-hide-med">
                        <Ltr>{job.throughput_docs_per_sec.toFixed(1)} docs/s</Ltr>
                      </td>
                      <td className="end">
                        <Ltr>{formatTimeLtr(job.completed_at || job.started_at || job.created_at)}</Ltr>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="cg-panel">
          <div className="cg-panel-head">
            <h2 className="cg-h2">החלטות אחרונות</h2>
            <button type="button" className="cg-link" onClick={() => onNavigate("logs")}>
              ליומן המלא
              <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>

          {recentDecisions.length === 0 ? (
            <div className="px-[var(--pad)] pb-8 pt-2 text-center text-[14px] text-[var(--muted)]">
              טרם נרשמו החלטות אוטונומיות של הסוכן.
            </div>
          ) : (
            <div className="cg-timeline">
              {recentDecisions.map((entry) => {
                const Icon = eventIcon(entry);
                const summary = summarizeDecision(entry);
                return (
                  <button
                    key={entry.id}
                    type="button"
                    onClick={() => onOpenDecision(entry.id)}
                    className="cg-event"
                  >
                    <span className="cg-event-disc" aria-hidden="true">
                      <Icon className="h-4 w-4" />
                    </span>
                    <span className="cg-event-body">
                      <span className="cg-event-title">{renderMixedHebrew(summary.title)}</span>
                      <span className="cg-event-desc">{renderMixedHebrew(summary.detail)}</span>
                    </span>
                    <time dir="ltr" className="cg-event-time">
                      {formatTimeLtr(entry.timestamp).slice(0, 5)}
                    </time>
                  </button>
                );
              })}
            </div>
          )}
        </section>
      </div>

      {/* Quiet Bottom Transparency Note */}
      <footer className="cg-source">
        <Info className="h-[15px] w-[15px] shrink-0" aria-hidden="true" />
        <span>
          {topologyDisclosureHe ||
            "סביבת הדגמה מקומית. העיבוד מתבצע בפועל. נתוני העמדות, ההספק והמעבר למצב שינה מבוססים על סימולציה."}
        </span>
      </footer>
    </div>
  );
};
