import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Hand,
  Moon,
  Power,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sun,
  TriangleAlert,
  UserRound,
  Wrench,
} from "lucide-react";
import type {
  HealthCheckName,
  HealthCheckStatus,
  HealthSeverity,
  LabFaultRequest,
  NodeDetailResponse,
  NodeHealthDetail,
  NodeInfo,
} from "../types";
import { ALL_HEALTH_CHECKS, formatTimeLtr } from "../types";
import {
  dataLabelHe,
  energySavingSubstateLabelHe,
  hardwareClassLabelHe,
  healthCheckNameLabelHe,
  healthCheckStatusLabelHe,
  incidentStatusLabelHe,
  initialCohortLabelHe,
  nodeDisplayState,
  performanceTierLabelHe,
  policyGroupLabelHe,
  presenceLabelHe,
  renderMixedHebrew,
  resolveOperationalState,
  severityLabelHe,
  shortStationDisplayName,
  siteLabelHe,
  taskTypeLabelHe,
} from "../utils/hebrewFormat";
import { Button } from "./ui/Button";
import { DialogShell } from "./ui/DialogShell";
import { Ltr } from "./ui/Ltr";

interface NodeHealthDrawerProps {
  node: NodeInfo | null;
  onClose: () => void;
  canOperate: boolean;
  labControlsAllowed: boolean;
  isGatewayTopology: boolean;
  onFetchNodeHealth: (nodeId: string) => Promise<NodeHealthDetail>;
  onFetchNodeDetail: (nodeId: string) => Promise<NodeDetailResponse>;
  onRetestNode: (nodeId: string) => Promise<any>;
  onAcknowledgeIncident: (incidentId: string, noteHe?: string) => Promise<any>;
  onInjectOrClearFault: (nodeId: string, req: LabFaultRequest) => Promise<any>;
  onToggleProtectedSession: (nodeId: string, active: boolean) => Promise<any>;
  onTriggerLocalReclaim: (nodeId: string) => Promise<any>;
  onSimulateUserReturn: (nodeId: string) => Promise<any>;
  onSetNodePresence: (nodeId: string, presence: "idle" | "active" | "logged_off") => Promise<any>;
  onSetNodeAvailable: (nodeId: string) => Promise<any>;
  onSetNodePower: (nodeId: string, state: "sleep" | "wake" | "available") => Promise<any>;
  onSimulateNodeOffline: (nodeId: string) => Promise<any>;
}

function checkStatusPillClass(status: HealthCheckStatus | string): string {
  if (status === "pass") return "ok";
  if (status === "fail") return "bad";
  if (status === "warn") return "warn";
  return "";
}

export const NodeHealthDrawer: React.FC<NodeHealthDrawerProps> = ({
  node,
  onClose,
  canOperate,
  labControlsAllowed,
  isGatewayTopology,
  onFetchNodeHealth,
  onFetchNodeDetail,
  onRetestNode,
  onAcknowledgeIncident,
  onInjectOrClearFault,
  onToggleProtectedSession,
  onTriggerLocalReclaim,
  onSimulateUserReturn,
  onSetNodePresence,
  onSetNodeAvailable,
  onSetNodePower,
  onSimulateNodeOffline,
}) => {
  const [healthState, setHealthState] = useState<{ nodeId: string | null; data: NodeHealthDetail | null }>({
    nodeId: null,
    data: null,
  });
  const [detailState, setDetailState] = useState<{ nodeId: string | null; data: NodeDetailResponse | null }>({
    nodeId: null,
    data: null,
  });
  const [refreshTick, setRefreshTick] = useState(0);
  const [busyKey, setBusyKey] = useState<string | null>(null);

  // Lab Fault Injector Form State
  const [faultCheck, setFaultCheck] = useState<HealthCheckName>("cpu_health");
  const [faultSeverity, setFaultSeverity] = useState<Exclude<HealthSeverity, "info">>("high");
  const [faultReasonHe, setFaultReasonHe] = useState("תקלת מעבדה מוזרקת לבדיקת מנוע התקינות");
  const [clearAutoRetest, setClearAutoRetest] = useState(false);

  const nodeId = node?.node_id ?? null;

  useEffect(() => {
    if (!nodeId) return;
    let cancelled = false;
    Promise.allSettled([onFetchNodeHealth(nodeId), onFetchNodeDetail(nodeId)]).then(([hRes, dRes]) => {
      if (cancelled) return;
      if (hRes.status === "fulfilled") {
        setHealthState({ nodeId, data: hRes.value });
      } else {
        setHealthState({ nodeId, data: null });
      }
      if (dRes.status === "fulfilled") {
        setDetailState({ nodeId, data: dRes.value });
      } else {
        setDetailState({ nodeId, data: null });
      }
    });
    return () => {
      cancelled = true;
    };
  }, [nodeId, refreshTick, onFetchNodeHealth, onFetchNodeDetail]);

  if (!node) return null;

  const health = healthState.nodeId === node.node_id ? healthState.data : null;
  const detail = detailState.nodeId === node.node_id ? detailState.data : null;
  const loading = healthState.nodeId !== node.node_id;

  const ds = nodeDisplayState(node);
  const op = resolveOperationalState(node);
  const isPermanentlyProtected =
    node.initial_cohort === "protected" || node.is_critical || (node.policy_group === "protected" && Boolean(node.protection_reason));
  const isTempProtectedSession = !isPermanentlyProtected && op === "protected";
  const watts = node.status === "offline" ? 0 : Math.round(node.estimated_watts);

  const runAction = async (key: string, fn: () => Promise<any>) => {
    setBusyKey(key);
    try {
      await fn();
      setRefreshTick((t) => t + 1);
    } finally {
      setBusyKey(null);
    }
  };

  const checksByName = new Map((health?.checks || []).map((c) => [c.check_name, c]));
  const orderedChecks = ALL_HEALTH_CHECKS.map((cname) => checksByName.get(cname) ?? null).filter(Boolean);
  const remainingChecks = (health?.checks || []).filter(
    (c) => !ALL_HEALTH_CHECKS.includes(c.check_name as HealthCheckName)
  );
  const displayedChecks = [...orderedChecks, ...remainingChecks];
  const openIncidents = (health?.incidents || []).filter((i) => i.status !== "resolved");

  const hwInv = (health?.hardware_inventory || {}) as Record<string, any>;
  const dirCtx = (health?.directory_context || {}) as Record<string, any>;
  const supportedExecs = node.supported_executors || [];

  return (
    <DialogShell
      open={Boolean(node)}
      onClose={onClose}
      variant="drawer"
      size="lg"
      title={
        <span>
          {shortStationDisplayName(node.display_name_he)} · <Ltr>{node.node_id}</Ltr>
        </span>
      }
      subtitle={
        <span>
          {siteLabelHe(node.site_id)} · {initialCohortLabelHe(node.initial_cohort)} ·{" "}
          {performanceTierLabelHe(node.performance_tier)}
        </span>
      }
      headerActions={
        <Button
          variant="secondary"
          size="sm"
          icon={<RefreshCw className="h-3.5 w-3.5" />}
          onClick={() => setRefreshTick((t) => t + 1)}
          disabled={busyKey !== null}
        >
          רענון
        </Button>
      }
    >
      <div className="space-y-5 px-[22px] py-[18px]">
        {/* Shutdown Countdown Warning */}
        {node.shutdown_warning_he && (
          <div
            role="alert"
            className="rounded-[8px] border border-[var(--busy)] bg-[var(--wash)] px-3.5 py-2.5 text-[13.5px] text-[var(--warn)]"
          >
            {renderMixedHebrew(node.shutdown_warning_he)}
          </div>
        )}

        {/* Top Status Badges */}
        <div className="flex flex-wrap items-center gap-2">
          <span className={`cg-pill ${ds.dotClass === "bad" ? "bad" : ds.dotClass === "blue" ? "blue" : ds.dotClass === "ok" ? "ok" : ds.dotClass === "busy" ? "warn" : ""}`}>
            <i className={`cg-dot ${ds.dotClass}`} aria-hidden="true" />
            {ds.labelFull}
          </span>
          {op === "energy_saving" && node.energy_saving_substate && node.energy_saving_substate !== "none" && (
            <span className="cg-pill">{energySavingSubstateLabelHe(node.energy_saving_substate)}</span>
          )}
          <span className="cg-pill">סיווג מידע: {dataLabelHe(node.data_clearance)}</span>
          {node.last_retest_at && (
            <span className="cg-pill">
              בדיקה אחרונה: <Ltr>{formatTimeLtr(node.last_retest_at)}</Ltr>
            </span>
          )}
        </div>

        {/* Core Capacity & Telemetry Pairs */}
        <div className="rounded-[10px] border border-[var(--line)] bg-[var(--wash)] px-4 py-1 [&_.cg-pair]:py-[8px] [&_.cg-pair]:text-[13.5px]">
          <div className="cg-pair">
            <span>קבוצת מדיניות ונוכחות</span>
            <span>
              {policyGroupLabelHe(node.policy_group)} · {presenceLabelHe(node.presence_state)}
            </span>
          </div>
          <div className="cg-pair">
            <span>מגבלות אכיפות (מול מידול)</span>
            <Ltr>
              {node.enforceable_cpu_cores.toFixed(1)} CPU / {node.enforceable_ram_gb.toFixed(1)} GiB (
              {node.cpu_cores}C / {node.ram_gb}GB)
            </Ltr>
          </div>
          <div className="cg-pair">
            <span>הצעת עיבוד מקומית</span>
            {node.offer_active ? (
              <span className="font-medium text-[var(--good)]">
                פעילה (<Ltr>{node.offered_cpu_cores.toFixed(1)}C / {node.offered_ram_gb.toFixed(1)} GiB</Ltr> · עד{" "}
                <Ltr>{formatTimeLtr(node.offer_expires_at)}</Ltr>)
              </span>
            ) : (
              <span className="text-[var(--muted)]">לא מוצעת כעת</span>
            )}
          </div>
          <div className="cg-pair">
            <span>שטח Scratch פנוי / רשת</span>
            <Ltr>
              {(node.scratch_free_gb ?? 0).toFixed(2)} GiB · {Math.round(node.network_speed_mbps ?? 0)} Mbps
            </Ltr>
          </div>
          <div className="cg-pair">
            <span>מאיצי GPU מאומתים</span>
            <span>
              <Ltr className="font-medium text-[var(--ink)]">{node.verified_gpu_count} GPU</Ltr>
              {node.modeled_gpu_label && (
                <span className="text-[12px] text-[var(--soft)]">
                  {" "}
                  (פרופיל מידול בלבד: <Ltr>{node.modeled_gpu_label}</Ltr>)
                </span>
              )}
            </span>
          </div>
          <div className="cg-pair">
            <span>ניצול מעבד / טמפרטורה / הספק</span>
            <Ltr>
              {Math.round(node.cpu_percent)}% · {Math.round(node.temperature_c)}°C · {watts} W
            </Ltr>
          </div>
          <div className="cg-pair">
            <span>תחזית זמינות (Forecast)</span>
            <span>
              <Ltr>{String(health?.availability_forecast?.confidence_band || node.schedule_confidence_band)}</Ltr>
              {health?.availability_forecast?.expected_idle_horizon_hours != null && (
                <>
                  {" "}
                  · <Ltr>{String(health.availability_forecast.expected_idle_horizon_hours)}h</Ltr>
                </>
              )}
            </span>
          </div>
        </div>

        {/* 8-Check Non-Invasive Health Engine Matrix */}
        <section aria-label="8 בדיקות תקינות מקומיות" className="space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="cg-h3 flex items-center gap-2">
              <Wrench className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
              בדיקות תקינות עמדה (8 בדיקות)
            </h3>
            {canOperate && !isPermanentlyProtected && (
              <Button
                variant="primary"
                size="sm"
                loading={busyKey === "retest"}
                disabled={busyKey !== null}
                icon={<RefreshCw className="h-3.5 w-3.5" />}
                onClick={() => runAction("retest", () => onRetestNode(node.node_id))}
              >
                הפעל בדיקת תקינות מחדש (Retest)
              </Button>
            )}
          </div>

          {loading ? (
            <div className="rounded-[10px] border border-[var(--rule)] bg-[var(--wash)] px-4 py-6 text-center text-[13.5px] text-[var(--muted)]">
              טוען דוח 8 בדיקות תקינות...
            </div>
          ) : displayedChecks.length === 0 ? (
            <div className="rounded-[10px] border border-[var(--rule)] bg-[var(--wash)] px-4 py-5 text-center text-[13.5px] text-[var(--muted)]">
              {isPermanentlyProtected
                ? "עמדה מוגנת — פועלת במצב Zero-Touch מינימלי ללא בדיקות עיבוד פולשניות."
                : "טרם התקבל דוח 8 בדיקות מהסוכן."}
            </div>
          ) : (
            <div className="divide-y divide-[var(--rule)] rounded-[10px] border border-[var(--line)] bg-[var(--paper)]">
              {displayedChecks.map((chk) => {
                if (!chk) return null;
                const isFail = chk.status === "fail";
                return (
                  <div
                    key={chk.check_name}
                    className={`px-3.5 py-2.5 ${
                      isFail ? "bg-[color-mix(in_srgb,var(--bad)_5%,var(--paper))]" : ""
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        {isFail ? (
                          <AlertTriangle className="h-4 w-4 shrink-0 text-[var(--bad)]" aria-hidden="true" />
                        ) : chk.status === "pass" ? (
                          <CheckCircle2 className="h-4 w-4 shrink-0 text-[var(--ok)]" aria-hidden="true" />
                        ) : (
                          <i className="cg-dot idle" aria-hidden="true" />
                        )}
                        <span className="text-[13.5px] font-semibold text-[var(--ink)]">
                          {healthCheckNameLabelHe(chk.check_name)}
                        </span>
                        <Ltr className="text-[11.5px] text-[var(--soft)]">{chk.check_name}</Ltr>
                      </div>

                      <div className="flex items-center gap-1.5">
                        <span className={`cg-pill ${checkStatusPillClass(chk.status)}`}>
                          {healthCheckStatusLabelHe(chk.status)}
                        </span>
                        {chk.observed_at && (
                          <Ltr className="text-[11.5px] text-[var(--soft)]">{formatTimeLtr(chk.observed_at)}</Ltr>
                        )}
                      </div>
                    </div>

                    {chk.reason_he && (
                      <div className="mt-1 text-[12.5px] leading-snug text-[var(--muted)]">
                        {renderMixedHebrew(chk.reason_he)}
                      </div>
                    )}
                    {chk.safe_remediation_he && (
                      <div className="mt-1 text-[12px] text-[var(--accent)]">
                        פעולה מומלצת: {renderMixedHebrew(chk.safe_remediation_he)}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </section>

        {/* Open Maintenance Incidents for this Node */}
        {openIncidents.length > 0 && (
          <section aria-label="תקלות תחזוקה פתוחות לעמדה" className="space-y-2">
            <h3 className="cg-h3">תקלות תחזוקה פתוחות (<Ltr>{openIncidents.length}</Ltr>)</h3>
            <div className="space-y-2">
              {openIncidents.map((inc) => (
                <div
                  key={inc.incident_id}
                  className="rounded-[10px] border border-[var(--badline)] bg-[color-mix(in_srgb,var(--bad)_5%,var(--paper))] p-3 text-[13px]"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="cg-pill bad">{severityLabelHe(inc.severity)}</span>
                      <span className="font-semibold text-[var(--ink)]">
                        {healthCheckNameLabelHe(inc.check_name)}
                      </span>
                      <Ltr className="text-[11.5px] text-[var(--soft)]">ציון {inc.priority_score}</Ltr>
                    </div>
                    <span className="cg-pill">{incidentStatusLabelHe(inc.status)}</span>
                  </div>
                  <p className="mt-1.5 text-[var(--muted)]">{renderMixedHebrew(inc.reason_he)}</p>
                  <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[12px] text-[var(--soft)]">
                      קיבולת לשחזור: <Ltr>+{inc.recoverable_cpu_cores}C / +{inc.recoverable_ram_gb} GiB</Ltr>
                    </span>
                    {canOperate && inc.status === "open" && (
                      <Button
                        variant="secondary"
                        size="sm"
                        loading={busyKey === `ack-${inc.incident_id}`}
                        disabled={busyKey !== null}
                        onClick={() =>
                          runAction(`ack-${inc.incident_id}`, () => onAcknowledgeIncident(inc.incident_id))
                        }
                      >
                        אשר טיפול (תיעוד בלבד)
                      </Button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </section>
        )}

        {/* Protected Station Notice OR Lab Controls */}
        {isPermanentlyProtected ? (
          <div className="flex items-start gap-2.5 rounded-[10px] border border-[var(--line)] bg-[var(--wash)] px-3.5 py-3 text-[13.5px] text-[var(--warn)]">
            <ShieldCheck className="mt-0.5 h-[18px] w-[18px] shrink-0" aria-hidden="true" />
            <span>
              עמדה מוגנת קבוע (<Ltr>{node.protection_reason || "PROTECTED_ROLE"}</Ltr>) — לקריאה בלבד.
              אין פעולות עיבוד, כיבוי, בדיקה מחדש או הזרקות מעבדה זמינות לעמדה זו.
            </span>
          </div>
        ) : (
          labControlsAllowed && (
            <section className="space-y-4 rounded-[10px] border border-[var(--line)] bg-[var(--wash)] p-3.5">
              <div className="text-[13px] font-semibold text-[var(--ink)]">
                בקרות מעבדה לעמדה (מוגבלות לסביבת מעבדה)
              </div>

              {/* Lab Fault Injection / Clear */}
              <div className="space-y-2.5 rounded-[8px] border border-[var(--rule)] bg-[var(--paper)] p-3">
                <div className="text-[12.5px] font-medium text-[var(--muted)]">הזרקת / ניקוי תקלת תקינות</div>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <label className="block text-[12px] text-[var(--muted)]">
                    בדיקת יעד
                    <select
                      value={faultCheck}
                      onChange={(e) => setFaultCheck(e.target.value as HealthCheckName)}
                      className="cg-input mt-1 w-full py-1 text-[12.5px]"
                    >
                      {ALL_HEALTH_CHECKS.map((ck) => (
                        <option key={ck} value={ck}>
                          {healthCheckNameLabelHe(ck)} ({ck})
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="block text-[12px] text-[var(--muted)]">
                    חומרה
                    <select
                      value={faultSeverity}
                      onChange={(e) => setFaultSeverity(e.target.value as Exclude<HealthSeverity, "info">)}
                      className="cg-input mt-1 w-full py-1 text-[12.5px]"
                    >
                      <option value="critical">קריטי (critical)</option>
                      <option value="high">גבוה (high)</option>
                      <option value="medium">בינוני (medium)</option>
                      <option value="low">נמוך (low)</option>
                    </select>
                  </label>
                </div>
                <input
                  type="text"
                  value={faultReasonHe}
                  onChange={(e) => setFaultReasonHe(e.target.value)}
                  placeholder="סיבת התקלה בעברית"
                  className="cg-input w-full py-1.5 text-[12.5px]"
                />
                <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                  <label className="inline-flex items-center gap-2 text-[12px] text-[var(--muted)]">
                    <input
                      type="checkbox"
                      checked={clearAutoRetest}
                      onChange={(e) => setClearAutoRetest(e.target.checked)}
                    />
                    <span>הפעל Retest אוטומטי בעת ניקוי</span>
                  </label>
                  <div className="flex flex-wrap gap-2">
                    <Button
                      variant="danger"
                      size="sm"
                      loading={busyKey === "fault-inject"}
                      disabled={busyKey !== null}
                      icon={<ShieldAlert className="h-3.5 w-3.5" />}
                      onClick={() =>
                        runAction("fault-inject", () =>
                          onInjectOrClearFault(node.node_id, {
                            action: "inject",
                            check_name: faultCheck,
                            severity: faultSeverity,
                            reason_code: `LAB_${faultCheck.toUpperCase()}_FAULT`,
                            reason_he: faultReasonHe || "תקלת מעבדה מוזרקת",
                          })
                        )
                      }
                    >
                      הזרק תקלה
                    </Button>
                    <Button
                      variant="secondary"
                      size="sm"
                      loading={busyKey === "fault-clear"}
                      disabled={busyKey !== null}
                      onClick={() =>
                        runAction("fault-clear", () =>
                          onInjectOrClearFault(node.node_id, {
                            action: "clear",
                            check_name: faultCheck,
                            auto_retest: clearAutoRetest,
                          })
                        )
                      }
                    >
                      נקה תקלה
                    </Button>
                  </div>
                </div>
              </div>

              {/* Temporary Protected Session & Presence / Reclaim Buttons */}
              <div className="flex flex-wrap gap-2">
                <Button
                  variant={isTempProtectedSession ? "primary" : "secondary"}
                  size="sm"
                  loading={busyKey === "prot-session"}
                  disabled={busyKey !== null}
                  icon={<ShieldCheck className="h-3.5 w-3.5" />}
                  onClick={() =>
                    runAction("prot-session", () =>
                      onToggleProtectedSession(node.node_id, !isTempProtectedSession)
                    )
                  }
                >
                  {isTempProtectedSession ? "הסר סשן מוגן זמני" : "סשן מוגן זמני"}
                </Button>

                <Button
                  variant="secondary"
                  size="sm"
                  loading={busyKey === "reclaim"}
                  disabled={busyKey !== null}
                  icon={<Hand className="h-3.5 w-3.5" />}
                  onClick={() => runAction("reclaim", () => onTriggerLocalReclaim(node.node_id))}
                >
                  אני חוזר לעבוד
                </Button>

                <Button
                  variant="secondary"
                  size="sm"
                  loading={busyKey === "user"}
                  disabled={busyKey !== null}
                  icon={<UserRound className="h-3.5 w-3.5" />}
                  onClick={() => runAction("user", () => onSimulateUserReturn(node.node_id))}
                >
                  חזרת משתמש
                </Button>

                <Button
                  variant="secondary"
                  size="sm"
                  loading={busyKey === "idle"}
                  disabled={busyKey !== null}
                  icon={<Power className="h-3.5 w-3.5" />}
                  onClick={() =>
                    runAction("idle", () =>
                      isGatewayTopology
                        ? onSetNodePresence(node.node_id, "idle")
                        : onSetNodeAvailable(node.node_id)
                    )
                  }
                >
                  סמן כפנויה (Idle)
                </Button>

                {!isGatewayTopology && (
                  <Button
                    variant="secondary"
                    size="sm"
                    loading={busyKey === "sleep"}
                    disabled={busyKey !== null}
                    icon={node.status === "sleep" ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
                    onClick={() =>
                      runAction("sleep", () =>
                        onSetNodePower(node.node_id, node.status === "sleep" ? "wake" : "sleep")
                      )
                    }
                  >
                    {node.status === "sleep" ? "הער עמדה" : "שינה [סימולציה]"}
                  </Button>
                )}

                <Button
                  variant="danger"
                  size="sm"
                  loading={busyKey === "offline"}
                  disabled={busyKey !== null}
                  icon={<TriangleAlert className="h-3.5 w-3.5" />}
                  onClick={() => runAction("offline", () => onSimulateNodeOffline(node.node_id))}
                >
                  הדמיית ניתוק
                </Button>
              </div>
            </section>
          )
        )}

        {/* Last Local Decision */}
        {node.last_decision_reason_he && (
          <div className="rounded-[8px] border border-[var(--line)] bg-[var(--wash)] px-3.5 py-2.5 text-[13px] text-[var(--muted)]">
            <div className="font-medium text-[var(--ink)]">
              החלטה מקומית אחרונה {node.last_decision_code && <Ltr>({node.last_decision_code})</Ltr>}
            </div>
            <div className="mt-0.5">{renderMixedHebrew(node.last_decision_reason_he)}</div>
          </div>
        )}

        {/* Supported Executors */}
        {supportedExecs.length > 0 && (
          <div>
            <div className="mb-1.5 text-[12.5px] font-semibold text-[var(--muted)]">
              סוגי עומסים נתמכים בעמדה (<Ltr>{supportedExecs.length}</Ltr>)
            </div>
            <div className="flex flex-wrap gap-1.5">
              {supportedExecs.map((ex) => (
                <span key={ex} className="cg-pill">
                  {taskTypeLabelHe(ex)}
                </span>
              ))}
            </div>
          </div>
        )}

        {/* Expandable Hardware Inventory & Directory Context */}
        <details className="cg-details mt-0">
          <summary>מפרט חומרה והקשר ספרייה (Directory Context)</summary>
          <div className="mt-3 space-y-3 text-[13px]">
            <div className="rounded-[8px] border border-[var(--rule)] bg-[var(--wash)] p-3">
              <div className="mb-1.5 font-semibold text-[var(--ink)]">חומרה מאומתת</div>
              <div className="space-y-1 text-[var(--muted)]">
                <div>סיווג חומרה: {hardwareClassLabelHe(node.hardware_class)}</div>
                <div>
                  מעבד / זיכרון: <Ltr>{node.cpu_cores} cores / {node.ram_gb} GB</Ltr> (אכיף:{" "}
                  <Ltr>{node.enforceable_cpu_cores}C / {node.enforceable_ram_gb} GiB</Ltr>)
                </div>
                <div>
                  GPU מאומתים: <Ltr>{node.verified_gpu_count}</Ltr>
                </div>
                {Object.keys(hwInv).length > 0 && (
                  <pre className="cg-pre mt-2 text-[12px]">{JSON.stringify(hwInv, null, 2)}</pre>
                )}
              </div>
            </div>

            {Object.keys(dirCtx).length > 0 && (
              <div className="rounded-[8px] border border-[var(--rule)] bg-[var(--wash)] p-3">
                <div className="mb-1.5 font-semibold text-[var(--ink)]">הקשר Active Directory / OU</div>
                <pre className="cg-pre mt-1 text-[12px]">{JSON.stringify(dirCtx, null, 2)}</pre>
              </div>
            )}
          </div>
        </details>

        {/* Expandable Chunks & Audits */}
        <details className="cg-details mt-0">
          <summary>
            מקטעים וביקורת מדיניות לעמדה{" "}
            {detail ? `(${detail.recent_chunks.length} מקטעים · ${detail.recent_audits.length} בדיקות)` : ""}
          </summary>

          <div className="mt-3 space-y-4 text-[13px]">
            {detail && detail.recent_chunks.length > 0 && (
              <div>
                <div className="mb-1.5 font-semibold text-[var(--ink)]">מקטעים אחרונים</div>
                <div className="space-y-1.5">
                  {detail.recent_chunks.slice(0, 6).map((ch) => (
                    <div
                      key={ch.id}
                      className="flex items-center justify-between rounded-[6px] bg-[var(--wash)] px-3 py-2"
                    >
                      <Ltr className="font-medium text-[var(--ink)]">{ch.job_id}</Ltr>
                      <span className="text-[var(--muted)]">
                        <Ltr>{ch.doc_count}</Ltr> יחידות
                      </span>
                      <Ltr className="text-[var(--soft)]">
                        {ch.processing_time_ms ? `${Math.round(ch.processing_time_ms)} ms` : ch.status}
                      </Ltr>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {detail && detail.recent_audits.length > 0 && (
              <div>
                <div className="mb-1.5 font-semibold text-[var(--ink)]">בדיקות מדיניות אחרונות</div>
                <div className="space-y-1.5">
                  {detail.recent_audits.slice(0, 6).map((au) => (
                    <div
                      key={au.id}
                      className="flex items-center justify-between gap-2 rounded-[6px] bg-[var(--wash)] px-3 py-2"
                    >
                      <span className="truncate text-[var(--ink)]">{au.reason_he}</span>
                      <span
                        className={`shrink-0 font-medium ${
                          au.verdict === "approved" ? "text-[var(--good)]" : "text-[var(--bad)]"
                        }`}
                      >
                        {au.verdict === "approved" ? "אושר" : "נחסם"}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {detail && detail.recent_chunks.length === 0 && detail.recent_audits.length === 0 && (
              <p className="text-[var(--muted)]">טרם נרשמה היסטוריית מקטעים או ביקורת לעמדה זו.</p>
            )}
          </div>
        </details>
      </div>
    </DialogShell>
  );
};
