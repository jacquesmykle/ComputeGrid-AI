import React, { useEffect, useMemo, useState } from "react";
import {
  CheckCircle2,
  ChevronLeft,
  Info,
  RefreshCw,
  Search,
  Server,
  ShieldAlert,
} from "lucide-react";
import type {
  ServerAgentInfo,
  WorkloadDemandDetail,
  WorkloadDemandSummary,
  WorkloadOutputsResponse,
} from "../types";
import { ALL_TASK_TYPES, formatTimeLtr } from "../types";
import {
  dataLabelHe,
  demandStatusLabelHe,
  formatTypedOutputSummary,
  renderMixedHebrew,
  siteLabelHe,
  taskTypeLabelHe,
  unitLabelHe,
} from "../utils/hebrewFormat";
import { Button } from "./ui/Button";
import { DialogShell } from "./ui/DialogShell";
import { Ltr } from "./ui/Ltr";

interface ServerAgentPanelProps {
  serverAgents: ServerAgentInfo[];
  demands: WorkloadDemandSummary[];
  onFetchDemandDetail: (demandId: string) => Promise<WorkloadDemandDetail>;
  onFetchDemandOutputs: (demandId: string, limit?: number) => Promise<WorkloadOutputsResponse>;
  onRefresh: () => Promise<any>;
  topologyDisclosureHe?: string;
}

function demandStatusPillClass(status: string): string {
  if (status === "acknowledged" || status === "completed") return "ok";
  if (status === "running" || status === "queued" || status === "submitted") return "blue";
  if (status === "rejected" || status === "failed" || status === "cancelled") return "bad";
  return "";
}

export const ServerAgentPanel: React.FC<ServerAgentPanelProps> = ({
  serverAgents,
  demands,
  onFetchDemandDetail,
  onFetchDemandOutputs,
  onRefresh,
  topologyDisclosureHe,
}) => {
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [taskFilter, setTaskFilter] = useState<string>("all");
  const [query, setQuery] = useState("");
  const [refreshing, setRefreshing] = useState(false);

  // Demand Detail & Outputs Modal State
  const [selectedDemandId, setSelectedDemandId] = useState<string | null>(null);
  const [modalTab, setModalTab] = useState<"detail" | "outputs">("detail");
  const [detailState, setDetailState] = useState<{
    demandId: string | null;
    data: WorkloadDemandDetail | null;
    error: string | null;
  }>({ demandId: null, data: null, error: null });
  const [outputsState, setOutputsState] = useState<{
    demandId: string | null;
    data: WorkloadOutputsResponse | null;
    error: string | null;
  }>({ demandId: null, data: null, error: null });

  useEffect(() => {
    if (!selectedDemandId) return;
    let cancelled = false;
    onFetchDemandDetail(selectedDemandId)
      .then((res) => {
        if (!cancelled) setDetailState({ demandId: selectedDemandId, data: res, error: null });
      })
      .catch((err) => {
        if (!cancelled) {
          setDetailState({
            demandId: selectedDemandId,
            data: null,
            error: err instanceof Error ? err.message : "שגיאה בטעינת פרטי הדרישה.",
          });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [selectedDemandId, onFetchDemandDetail]);

  useEffect(() => {
    if (!selectedDemandId || modalTab !== "outputs") return;
    let cancelled = false;
    onFetchDemandOutputs(selectedDemandId, 200)
      .then((res) => {
        if (!cancelled) setOutputsState({ demandId: selectedDemandId, data: res, error: null });
      })
      .catch((err) => {
        if (!cancelled) {
          setOutputsState({
            demandId: selectedDemandId,
            data: null,
            error: err instanceof Error ? err.message : "לא נמצאו פלטים שמורים לדרישה זו.",
          });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [selectedDemandId, modalTab, onFetchDemandOutputs]);

  const detailLoading = Boolean(selectedDemandId && detailState.demandId !== selectedDemandId);
  const detailData = selectedDemandId && detailState.demandId === selectedDemandId ? detailState.data : null;
  const detailError = selectedDemandId && detailState.demandId === selectedDemandId ? detailState.error : null;

  const outputsLoading = Boolean(selectedDemandId && modalTab === "outputs" && outputsState.demandId !== selectedDemandId);
  const outputsData = selectedDemandId && outputsState.demandId === selectedDemandId ? outputsState.data : null;
  const outputsError = selectedDemandId && outputsState.demandId === selectedDemandId ? outputsState.error : null;

  const filteredDemands = useMemo(() => {
    const q = query.trim().toLowerCase();
    return demands.filter((d) => {
      if (statusFilter !== "all" && d.status !== statusFilter) return false;
      if (taskFilter !== "all" && d.task_type !== taskFilter) return false;
      if (!q) return true;
      return [
        d.demand_id,
        d.external_job_id,
        d.source_agent_id,
        d.source_app_id,
        d.task_type,
        taskTypeLabelHe(d.task_type),
        d.data_label,
        d.status,
      ]
        .join(" ")
        .toLowerCase()
        .includes(q);
    });
  }, [demands, statusFilter, taskFilter, query]);

  const handleRefresh = async () => {
    setRefreshing(true);
    try {
      await onRefresh();
    } finally {
      setRefreshing(false);
    }
  };

  return (
    <div className="cg-page">
      <div className="cg-page-body cg-wrap gap-3.5">
        {/* Pinned Live Server Agent Heartbeat Cards */}
        <section aria-label="סוכני שרתי DC מחוברים" className="shrink-0">
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
            {serverAgents.length === 0 ? (
              <div className="cg-panel col-span-full flex flex-wrap items-center justify-between gap-3 px-[var(--pad)] py-3.5 text-[13.5px] text-[var(--muted)]">
                <div className="flex items-center gap-2.5">
                  <Server className="h-4 w-4 text-[var(--soft)]" aria-hidden="true" />
                  <span>
                    ממתין לפעימת <Ltr>Server Agent</Ltr> משרתי היישומים ב-DC (כגון <Ltr>srv-agent-01 / DC-APP-01</Ltr>).
                  </span>
                </div>
                <Button
                  variant="secondary"
                  size="sm"
                  loading={refreshing}
                  icon={<RefreshCw className="h-3.5 w-3.5" />}
                  onClick={handleRefresh}
                >
                  בדיקה מחדש
                </Button>
              </div>
            ) : (
              serverAgents.map((sa) => {
                const online = sa.status === "online";
                const allowedSites = Array.isArray((sa.meta as any)?.allowed_sites)
                  ? ((sa.meta as any).allowed_sites as string[])
                  : [];
                return (
                  <div key={sa.agent_id} className="cg-panel px-4 py-3">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <Server className="h-4 w-4 shrink-0 text-[var(--accent)]" aria-hidden="true" />
                        <div className="min-w-0">
                          <Ltr className="block truncate text-[14px] font-semibold text-[var(--ink)]">
                            {sa.source_app_id}
                          </Ltr>
                          <Ltr className="block text-[11.5px] text-[var(--soft)]">{sa.agent_id}</Ltr>
                        </div>
                      </div>
                      <span className={`cg-pill ${online ? "ok" : "warn"}`}>
                        <i className={`cg-dot ${online ? "ok" : "busy"}`} aria-hidden="true" />
                        {online ? "מקוון" : sa.status}
                      </span>
                    </div>

                    <div className="mt-2.5 grid grid-cols-3 gap-2 rounded-[8px] bg-[var(--wash)] px-2.5 py-2 text-center text-[12px]">
                      <div>
                        <div className="text-[var(--soft)]">CPU / RAM</div>
                        <Ltr className="font-semibold text-[var(--ink)]">
                          {Math.round(sa.source_cpu_percent)}% / {Math.round(sa.source_ram_percent)}%
                        </Ltr>
                      </div>
                      <div>
                        <div className="text-[var(--soft)]">עומק תור</div>
                        <Ltr className="font-semibold text-[var(--ink)]">{sa.queue_depth}</Ltr>
                      </div>
                      <div>
                        <div className="text-[var(--soft)]">המתנה מרבית</div>
                        <Ltr className="font-semibold text-[var(--ink)]">{Math.round(sa.oldest_wait_sec)}s</Ltr>
                      </div>
                    </div>

                    <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11.5px] text-[var(--muted)]">
                      <span>
                        אתרים מותרים:{" "}
                        {allowedSites.length > 0 ? allowedSites.map(siteLabelHe).join(", ") : "כל האתרים"}
                      </span>
                      <span>
                        עודכן: <Ltr>{formatTimeLtr(sa.last_seen_at)}</Ltr>
                      </span>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </section>

        {/* Pinned Demands Panel (Fixed Toolbar + Sticky Table Headers + Scrollable Rows) */}
        <section className="cg-panel flex min-h-0 flex-1 flex-col overflow-hidden">
          <div className="cg-toolbox">
            <div className="flex flex-wrap items-center gap-2.5">
              <h2 className="cg-h2 me-1">דרישות עבודה משרתי DC</h2>

              <div className="cg-filters" role="group" aria-label="סינון לפי סטטוס דרישה">
                {(
                  [
                    { key: "all", label: "הכול" },
                    { key: "running", label: "בעיבוד" },
                    { key: "queued", label: "בתור" },
                    { key: "completed", label: "הושלמו" },
                    { key: "acknowledged", label: "אושרו במקור" },
                    { key: "rejected", label: "נדחו" },
                  ] as Array<{ key: string; label: string }>
                ).map((s) => (
                  <button
                    key={s.key}
                    type="button"
                    onClick={() => setStatusFilter(s.key)}
                    className={statusFilter === s.key ? "on" : ""}
                  >
                    {s.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <select
                value={taskFilter}
                onChange={(e) => setTaskFilter(e.target.value)}
                aria-label="סינון לפי סוג משימה"
                className="cg-input py-1.5 text-[13px]"
              >
                <option value="all">כל סוגי העומסים</option>
                {ALL_TASK_TYPES.map((t) => (
                  <option key={t} value={t}>
                    {taskTypeLabelHe(t)}
                  </option>
                ))}
              </select>

              <label className="cg-search">
                <Search className="h-[16px] w-[16px] shrink-0 text-[var(--soft)]" aria-hidden="true" />
                <input
                  type="search"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="חיפוש מזהה דרישה או שרת"
                  aria-label="חיפוש דרישה"
                />
              </label>

              <Button
                variant="secondary"
                size="sm"
                loading={refreshing}
                icon={<RefreshCw className="h-3.5 w-3.5" />}
                onClick={handleRefresh}
              >
                רענון
              </Button>
            </div>
          </div>

          {filteredDemands.length === 0 ? (
            <div className="flex flex-1 items-center justify-center border-t border-[var(--rule)] px-4 py-12 text-center text-[14.5px] text-[var(--muted)]">
              טרם נרשמו דרישות האצלה משרתי ה-DC בתצוגה הנוכחית.
            </div>
          ) : (
            <div className="cg-table-frame cg-table-scroll">
              <table className="cg-table" aria-label="דרישות האצלה משרתי DC">
                <thead>
                  <tr>
                    <th>מזהה דרישה ומקור</th>
                    <th>סוג עומס</th>
                    <th>יחידות וסיווג</th>
                    <th>סטטוס והתקדמות</th>
                    <th className="cg-hide-med">חתימת פלט (Digest)</th>
                    <th className="cg-hide-small">אישור במקור (ACK)</th>
                    <th aria-label="פרטים" />
                  </tr>
                </thead>
                <tbody>
                  {filteredDemands.map((d) => {
                    const pct = d.job?.progress_percent;
                    return (
                      <tr
                        key={d.demand_id}
                        className="cg-row-click"
                        onClick={() => {
                          setModalTab("detail");
                          setSelectedDemandId(d.demand_id);
                        }}
                      >
                        <td>
                          <Ltr className="block font-semibold text-[var(--ink)]">{d.demand_id}</Ltr>
                          <div className="text-[12px] text-[var(--muted)]">
                            <Ltr>{d.source_app_id}</Ltr> · <Ltr>{d.external_job_id}</Ltr>
                          </div>
                        </td>
                        <td>
                          <span className="font-medium text-[var(--ink)]">{taskTypeLabelHe(d.task_type)}</span>
                          <Ltr className="ms-1.5 text-[11.5px] text-[var(--soft)]">{d.executor_version}</Ltr>
                        </td>
                        <td>
                          <div>
                            <Ltr className="font-medium text-[var(--ink)]">{d.item_count}</Ltr>{" "}
                            <span className="text-[12.5px] text-[var(--muted)]">
                              {unitLabelHe(d.unit_label)}
                            </span>
                          </div>
                          <span className="cg-pill mt-0.5 text-[11px]">{dataLabelHe(d.data_label)}</span>
                        </td>
                        <td>
                          <div className="flex items-center gap-2">
                            <span className={`cg-pill ${demandStatusPillClass(d.status)}`}>
                              {demandStatusLabelHe(d.status)}
                            </span>
                            {pct != null && (
                              <Ltr className="text-[12.5px] font-medium text-[var(--muted)]">
                                {Math.round(pct)}%
                              </Ltr>
                            )}
                          </div>
                          {d.rejection_reason_he && (
                            <div className="mt-0.5 max-w-[260px] truncate text-[11.5px] text-[var(--bad)]">
                              {d.rejection_reason_he}
                            </div>
                          )}
                        </td>
                        <td className="cg-hide-med">
                          <Ltr className="text-[12.5px] text-[var(--muted)]">
                            {d.result_digest ? d.result_digest.slice(0, 16) : "—"}
                          </Ltr>
                        </td>
                        <td className="cg-hide-small">
                          {d.acknowledged_at ? (
                            <span className="cg-status text-[12.5px] text-[var(--good)]">
                              <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                              <Ltr>{formatTimeLtr(d.acknowledged_at)}</Ltr>
                            </span>
                          ) : (
                            <span className="text-[12.5px] text-[var(--soft)]">ממתין</span>
                          )}
                        </td>
                        <td className="end">
                          <ChevronLeft className="inline-block h-4 w-4 text-[var(--soft)]" aria-hidden="true" />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <footer className="cg-source">
          <Info className="h-[15px] w-[15px] shrink-0" aria-hidden="true" />
          <span>
            {topologyDisclosureHe ||
              "תצוגת קריאה בלבד של סוכני שרתי ה-DC ודרישות האצלת העומסים. אימות מכונה מופרד לחלוטין מ-JWT של הדפדפן."}
          </span>
        </footer>
      </div>

      {/* Demand Detail & Verified Outputs Modal */}
      <DialogShell
        open={Boolean(selectedDemandId)}
        onClose={() => setSelectedDemandId(null)}
        size="lg"
        title={
          <span>
            דרישת שרת DC · <Ltr>{selectedDemandId || ""}</Ltr>
          </span>
        }
        subtitle={
          detailData ? (
            <span>
              {taskTypeLabelHe(detailData.task_type)} ({detailData.executor_version}) ·{" "}
              <Ltr>{detailData.source_app_id}</Ltr>
            </span>
          ) : undefined
        }
      >
        <div className="sticky top-0 z-10 border-b border-[var(--rule)] bg-[var(--wash)] px-[24px] py-2.5">
          <div className="cg-seg" role="tablist">
            <button
              type="button"
              role="tab"
              aria-selected={modalTab === "detail"}
              className={modalTab === "detail" ? "on" : ""}
              onClick={() => setModalTab("detail")}
            >
              מקטעים ומסירה
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={modalTab === "outputs"}
              className={modalTab === "outputs" ? "on" : ""}
              onClick={() => setModalTab("outputs")}
            >
              פלטים מאומתים (Outputs)
            </button>
          </div>
        </div>

        <div className="px-[24px] py-[18px]">
          {modalTab === "detail" ? (
            detailLoading ? (
              <div className="py-10 text-center text-[14px] text-[var(--muted)]">טוען פרטי דרישה...</div>
            ) : detailError ? (
              <div className="rounded-[8px] border border-[var(--badline)] p-4 text-[14px] text-[var(--bad)]">
                {detailError}
              </div>
            ) : detailData ? (
              <div className="space-y-4">
                {detailData.rejection_reason_he && (
                  <div className="flex items-start gap-2 rounded-[8px] border border-[var(--badline)] bg-[color-mix(in_srgb,var(--bad)_6%,var(--paper))] px-3.5 py-2.5 text-[13.5px] text-[var(--bad)]">
                    <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>{renderMixedHebrew(detailData.rejection_reason_he)}</span>
                  </div>
                )}

                <div className="[&_.cg-pair]:py-[8px] [&_.cg-pair]:text-[13.5px]">
                  <div className="cg-pair">
                    <span>מזהה חיצוני / משימת Master</span>
                    <Ltr>
                      {detailData.external_job_id} · {detailData.job_id || "—"}
                    </Ltr>
                  </div>
                  <div className="cg-pair">
                    <span>סיווג מידע ומדיניות שמירה</span>
                    <span>
                      {dataLabelHe(detailData.data_label)} · <Ltr>{detailData.retention_policy}</Ltr>
                    </span>
                  </div>
                  <div className="cg-pair">
                    <span>חתימת קלט / פלט</span>
                    <Ltr className="text-[12.5px]">
                      in: {detailData.input_digest?.slice(0, 14) || "—"} · out:{" "}
                      {detailData.result_digest?.slice(0, 14) || "—"}
                    </Ltr>
                  </div>
                  <div className="cg-pair">
                    <span>נמסר / אושר במקור</span>
                    <Ltr>
                      {formatTimeLtr(detailData.delivered_at)} / {formatTimeLtr(detailData.acknowledged_at)}
                    </Ltr>
                  </div>
                </div>

                {detailData.chunks.length > 0 && (
                  <div>
                    <h3 className="cg-h3 mb-2">
                      מקטעי ביצוע (<Ltr>{detailData.chunks.length}</Ltr>)
                    </h3>
                    <div className="cg-table-frame cg-table-bounded rounded-[10px] border border-[var(--line)]">
                      <table className="cg-table" aria-label="מקטעי ביצוע של דרישת שרת">
                        <thead>
                          <tr>
                            <th>מקטע</th>
                            <th>עמדה ואתר</th>
                            <th>יחידות</th>
                            <th>סטטוס</th>
                            <th className="end">שחרור קלט (Purge)</th>
                          </tr>
                        </thead>
                        <tbody>
                          {detailData.chunks.map((c) => (
                            <tr key={c.id}>
                              <td>
                                <Ltr>#{c.chunk_index}</Ltr>
                              </td>
                              <td>
                                <Ltr>{c.assigned_node_id || "—"}</Ltr>
                                {c.assigned_site_id && (
                                  <span className="ms-1 text-[12px] text-[var(--muted)]">
                                    ({siteLabelHe(c.assigned_site_id)})
                                  </span>
                                )}
                              </td>
                              <td>
                                <Ltr>
                                  {c.completed_docs_in_chunk}/{c.doc_count}
                                </Ltr>
                              </td>
                              <td>
                                <Ltr>{c.status}</Ltr> (ניסיונות: <Ltr>{c.attempts}</Ltr>)
                              </td>
                              <td className="end">
                                <Ltr className="text-[12px] text-[var(--soft)]">
                                  {c.input_released_at ? formatTimeLtr(c.input_released_at) : "פעיל"}
                                </Ltr>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
              </div>
            ) : null
          ) : outputsLoading ? (
            <div className="py-10 text-center text-[14px] text-[var(--muted)]">טוען פלטים מאומתים...</div>
          ) : outputsError ? (
            <div className="rounded-[8px] border border-[var(--line)] bg-[var(--wash)] p-4 text-[14px] text-[var(--muted)]">
              {outputsError}
            </div>
          ) : outputsData ? (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-[var(--line)] bg-[var(--wash)] px-3.5 py-2 text-[13px]">
                <span>
                  פלטים מאומתים: <Ltr className="font-semibold text-[var(--ink)]">{outputsData.count}</Ltr>
                </span>
                <Ltr className="font-semibold text-[var(--good)]">
                  digest: {outputsData.result_digest || "—"}
                </Ltr>
              </div>
              <div className="cg-table-frame cg-table-bounded rounded-[10px] border border-[var(--line)]">
                <table className="cg-table" aria-label="פלטים מאומתים לדרישה">
                  <thead>
                    <tr>
                      <th>פריט</th>
                      <th>עמדה</th>
                      <th>תוצאה מאומתת</th>
                      <th className="end">חתימה</th>
                    </tr>
                  </thead>
                  <tbody>
                    {outputsData.outputs.map((item) => (
                      <tr key={item.item_id}>
                        <td>
                          <Ltr className="font-medium text-[var(--ink)]">{item.item_id}</Ltr>
                        </td>
                        <td>
                          <Ltr>{item.node_id || "—"}</Ltr>
                        </td>
                        <td className="text-[13px]">
                          <Ltr>{formatTypedOutputSummary(outputsData.task_type, item.output)}</Ltr>
                        </td>
                        <td className="end">
                          <Ltr className="text-[12px] text-[var(--soft)]">{item.output_digest.slice(0, 14)}</Ltr>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ) : null}

          <div className="mt-5 flex justify-end">
            <Button variant="secondary" onClick={() => setSelectedDemandId(null)}>
              סגירה
            </Button>
          </div>
        </div>
      </DialogShell>
    </div>
  );
};
