import React from "react";
import { ArrowLeft, Info } from "lucide-react";
import type { NavTab } from "../App";
import type {
  FleetSummaryV2,
  JobInfo,
  NodeInfo,
  PolicySettings,
  ServerAgentInfo,
  SiteInfo,
  TaskType,
  WorkloadDemandSummary,
} from "../types";
import {
  renderMixedHebrew,
  siteLabelHe,
  taskTypeLabelHe,
  unitLabelHe,
} from "../utils/hebrewFormat";
import { ClusterTopologyPanel } from "./ClusterTopologyPanel";
import { Ltr } from "./ui/Ltr";

interface KpiOverviewProps {
  connected: boolean;
  nodes: NodeInfo[];
  sites: SiteInfo[];
  jobs: JobInfo[];
  policy: PolicySettings;
  deploymentTopology: string;
  topologyDisclosureHe: string;
  fleetSummaryV2: FleetSummaryV2 | null;
  demands: WorkloadDemandSummary[];
  serverAgents: ServerAgentInfo[];
  canOperate: boolean;
  onOpenNewJob: (taskType?: TaskType) => void;
  onNavigate: (tab: NavTab) => void;
  onSelectNode: (nodeId: string) => void;
  onSelectJob: (job: JobInfo) => void;
}

export const KpiOverview: React.FC<KpiOverviewProps> = ({
  connected,
  nodes,
  sites,
  jobs,
  policy,
  deploymentTopology,
  topologyDisclosureHe,
  fleetSummaryV2,
  demands,
  serverAgents,
  canOperate,
  onOpenNewJob,
  onNavigate,
  onSelectNode,
  onSelectJob,
}) => {
  const activeJob = jobs.find((j) => j.status === "running" || j.status === "queued");

  return (
    <div className="cg-page">
      <div className="cg-page-scroll">
        <div className="cg-wrap">
          {/* Compact Live Running / Queued Job Strip (shown only while a job is actively executing) */}
          {activeJob && (
            <section
              aria-label="משימה פעילה כעת"
              className="cg-panel mb-4 px-[var(--pad)] py-[14px]"
            >
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-2.5">
                  <span className="cg-status font-semibold text-[var(--accent)]">
                    <i
                      className={`cg-dot ${activeJob.status === "running" ? "blue" : "busy"}`}
                      aria-hidden="true"
                    />
                    {activeJob.status === "running" ? "בעיבוד כעת" : "ממתינה לעמדות"}
                  </span>
                  <span className="text-[15px] font-semibold text-[var(--ink)]">
                    {renderMixedHebrew(activeJob.title)}
                  </span>
                  <span className="cg-pill blue">{taskTypeLabelHe(activeJob.task_type)}</span>
                  <Ltr className="text-[12.5px] text-[var(--soft)]">{activeJob.id}</Ltr>
                </div>

                <div className="flex flex-wrap items-center gap-4 text-[13.5px] text-[var(--muted)]">
                  <span>
                    <Ltr className="font-semibold text-[var(--ink)]">
                      {activeJob.completed_docs} / {activeJob.total_docs}
                    </Ltr>{" "}
                    {unitLabelHe(activeJob.unit_label)} (<Ltr>{activeJob.progress_percent.toFixed(0)}%</Ltr>)
                  </span>
                  <Ltr>{activeJob.throughput_docs_per_sec.toFixed(1)}/s</Ltr>
                  {activeJob.eta_sec != null && (
                    <span>
                      ETA <Ltr>{Math.round(activeJob.eta_sec)}s</Ltr>
                    </span>
                  )}
                  <button
                    type="button"
                    className="cg-link text-[13px]"
                    onClick={() => onSelectJob(activeJob)}
                  >
                    פרטים
                    <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </div>
              </div>

              {activeJob.waiting_reason_he && (
                <div className="mt-1.5 text-[12.5px] text-[var(--warn)]">
                  {renderMixedHebrew(activeJob.waiting_reason_he)}
                </div>
              )}

              <div
                className="mt-2.5 h-[5px] w-full overflow-hidden rounded-full bg-[var(--track)]"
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
                <div className="mt-2 flex flex-wrap items-center gap-2 text-[12.5px] text-[var(--muted)]">
                  <span>עמדות משתתפות:</span>
                  <Ltr className="font-medium text-[var(--ink)]">
                    {activeJob.assigned_node_ids.join(", ")}
                  </Ltr>
                  {activeJob.selected_sites.length > 0 && (
                    <span>· {activeJob.selected_sites.map(siteLabelHe).join(", ")}</span>
                  )}
                </div>
              )}
            </section>
          )}

          {/* Primary Single-Focus 3-Column Topology: Main Server (L) | Site A & Site B (M) | DC Servers (R) */}
          <ClusterTopologyPanel
            connected={connected}
            deploymentTopology={deploymentTopology}
            policy={policy}
            sites={sites}
            nodes={nodes}
            jobs={jobs}
            fleetSummaryV2={fleetSummaryV2}
            demands={demands}
            serverAgents={serverAgents}
            canOperate={canOperate}
            onSelectNode={onSelectNode}
            onNavigate={onNavigate}
            onOpenNewJob={onOpenNewJob}
          />

          {/* Quiet Bottom Transparency Note */}
          <footer className="cg-source">
            <Info className="h-[15px] w-[15px] shrink-0" aria-hidden="true" />
            <span>
              {topologyDisclosureHe ||
                "אשכול שני אתרים (20 עמדות). העיבוד ובדיקות התקינות מתבצעים בפועל. ההספק וכיבוי העמדות החלשות פועלים במצב סימולציה בטוח."}
            </span>
          </footer>
        </div>
      </div>
    </div>
  );
};
