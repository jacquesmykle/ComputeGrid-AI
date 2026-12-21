import { useCallback, useEffect, useRef, useState } from "react";
import type {
  AgentLogEntry,
  AuthUser,
  BenchmarkResponse,
  ComputeOfferInfo,
  CreateJobRequest,
  EnergySnapshot,
  Enterprise20kSimulationRequest,
  Enterprise20kSimulationResponse,
  ExecutorSpec,
  FinalEfficiencyReport,
  FinancialSimulationRequestV2,
  FleetSummaryV2,
  FleetV2Response,
  JobInfo,
  LabFaultRequest,
  MaintenanceIncident,
  NodeDetailResponse,
  NodeHealthDetail,
  NodeInfo,
  OrgScaleSimulationResponse,
  PersistedAccounting,
  PlacementComparisonRequest,
  PlacementComparisonResponse,
  PlannerStatus,
  PolicyAuditEntry,
  PolicySettings,
  PotentialSummary,
  PowerSummary,
  ServerAgentInfo,
  SiteInfo,
  ToastNotice,
  WorkloadDemandDetail,
  WorkloadDemandSummary,
  WorkloadOutputsResponse,
} from "../types";

export interface ClusterState {
  authMode: string;
  authChecking: boolean;
  authRequired: boolean;
  currentUser: AuthUser | null;
  labInjectorsEnabled: boolean;
  connected: boolean;
  loading: boolean;
  error: string | null;
  siteScope: string;
  deploymentTopology: string;
  topologyDisclosureHe: string;
  planner: PlannerStatus;
  policy: PolicySettings;
  sites: SiteInfo[];
  offers: ComputeOfferInfo[];
  powerSummary: PowerSummary | null;
  accounting: PersistedAccounting | null;
  nodes: NodeInfo[];
  jobs: JobInfo[];
  agentLogs: AgentLogEntry[];
  policyAudits: PolicyAuditEntry[];
  energySnapshots: EnergySnapshot[];
  latestBenchmark: BenchmarkResponse | null;
  finalReport: FinalEfficiencyReport | null;
  reportModalOpen: boolean;
  toasts: ToastNotice[];
  // V2 Control Plane State
  fleetSummaryV2: FleetSummaryV2 | null;
  registeredExecutors: Record<string, ExecutorSpec>;
  maintenanceIncidents: MaintenanceIncident[];
  maintenancePotential: PotentialSummary | null;
  demands: WorkloadDemandSummary[];
  serverAgents: ServerAgentInfo[];
}

const TOKEN_STORAGE_KEY = "cg-auth-token";

const DEFAULT_POLICY: PolicySettings = {
  kill_switch_active: false,
  kill_switch_latched_at: null,
  kill_switch_latched_by: null,
  emergency_stop_acks: {},
  lab_epoch: 1,
  policy_version: "2026.12.v2",
  max_cpu_percent: 80,
  max_cluster_power_watts: null,
  max_concurrent_chunks_per_node: 1,
  tariff_ils_per_kwh: 0.62,
  allow_real_os_sleep: false,
  allow_real_os_shutdown: false,
  updated_at: new Date().toISOString(),
};

const DEFAULT_PLANNER: PlannerStatus = {
  ollama_available: false,
  ollama_url: "http://127.0.0.1:11434",
  ollama_model: "qwen2.5:7b",
  active_mode: "deterministic_fallback",
  active_label_he: "מצב תכנון מקומי גיבוי",
};

function readStoredToken(): string | null {
  try {
    return sessionStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

function writeStoredToken(token: string | null): void {
  try {
    if (token) sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
    else sessionStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // ignore storage errors
  }
}

class HttpError extends Error {
  status: number;
  detail: string;
  body: Record<string, unknown> | null;
  constructor(status: number, detail: string, body: Record<string, unknown> | null = null) {
    super(detail || `HTTP ${status}`);
    this.status = status;
    this.detail = detail;
    this.body = body;
  }
}

async function fetchJson<T>(url: string, token: string | null, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init?.headers ? (init.headers as Record<string, string>) : {}),
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  const resp = await fetch(url, { ...init, headers });
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    let parsedBody: Record<string, unknown> | null = null;
    try {
      const parsed = await resp.json();
      if (parsed && typeof parsed === "object") {
        parsedBody = parsed as Record<string, unknown>;
      }
      if (typeof parsed?.reason_he === "string" && parsed.reason_he) detail = parsed.reason_he;
      else if (typeof parsed?.message_he === "string" && parsed.message_he) detail = parsed.message_he;
      else if (typeof parsed?.detail === "string") detail = parsed.detail;
      else if (parsed?.detail) detail = JSON.stringify(parsed.detail);
    } catch {
      const txt = await resp.text().catch(() => "");
      if (txt) detail = txt;
    }
    throw new HttpError(resp.status, detail, parsedBody);
  }
  return resp.json() as Promise<T>;
}

export function useClusterSocket() {
  const [authMode, setAuthMode] = useState<string>("enforced");
  const [authChecking, setAuthChecking] = useState<boolean>(true);
  const [authRequired, setAuthRequired] = useState<boolean>(false);
  const [authToken, setAuthToken] = useState<string | null>(() => readStoredToken());
  const [currentUser, setCurrentUser] = useState<AuthUser | null>(null);
  const [labInjectorsEnabled, setLabInjectorsEnabled] = useState<boolean>(true);

  const [siteScope, setSiteScope] = useState<string>("ALL");
  const [connected, setConnected] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [deploymentTopology, setDeploymentTopology] = useState("local_native");
  const [topologyDisclosureHe, setTopologyDisclosureHe] = useState("");
  const [planner, setPlanner] = useState<PlannerStatus>(DEFAULT_PLANNER);
  const [policy, setPolicy] = useState<PolicySettings>(DEFAULT_POLICY);
  const [sites, setSites] = useState<SiteInfo[]>([]);
  const [offers, setOffers] = useState<ComputeOfferInfo[]>([]);
  const [powerSummary, setPowerSummary] = useState<PowerSummary | null>(null);
  const [accounting, setAccounting] = useState<PersistedAccounting | null>(null);
  const [nodes, setNodes] = useState<NodeInfo[]>([]);
  const [jobs, setJobs] = useState<JobInfo[]>([]);
  const [agentLogs, setAgentLogs] = useState<AgentLogEntry[]>([]);
  const [policyAudits, setPolicyAudits] = useState<PolicyAuditEntry[]>([]);
  const [energySnapshots, setEnergySnapshots] = useState<EnergySnapshot[]>([]);
  const [latestBenchmark, setLatestBenchmark] = useState<BenchmarkResponse | null>(null);
  const [finalReport, setFinalReport] = useState<FinalEfficiencyReport | null>(null);
  const [reportModalOpen, setReportModalOpen] = useState(false);
  const [toasts, setToasts] = useState<ToastNotice[]>([]);

  // V2 Control Plane State
  const [fleetSummaryV2, setFleetSummaryV2] = useState<FleetSummaryV2 | null>(null);
  const [registeredExecutors, setRegisteredExecutors] = useState<Record<string, ExecutorSpec>>({});
  const [maintenanceIncidents, setMaintenanceIncidents] = useState<MaintenanceIncident[]>([]);
  const [maintenancePotential, setMaintenancePotential] = useState<PotentialSummary | null>(null);
  const [demands, setDemands] = useState<WorkloadDemandSummary[]>([]);
  const [serverAgents, setServerAgents] = useState<ServerAgentInfo[]>([]);

  const toastSeq = useRef(1);
  const lastWsSeq = useRef<number>(0);
  const siteScopeRef = useRef<string>(siteScope);
  const v2RefreshTimerRef = useRef<number | null>(null);

  useEffect(() => {
    siteScopeRef.current = siteScope;
  }, [siteScope]);

  const pushToast = useCallback((kind: ToastNotice["kind"], message: string) => {
    const id = toastSeq.current++;
    setToasts((prev) => [...prev.slice(-3), { id, kind, message }]);
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 5600);
  }, []);

  const dismissToast = useCallback((id: number) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const handleUnauthorized = useCallback(() => {
    writeStoredToken(null);
    setAuthToken(null);
    setCurrentUser(null);
    setConnected(false);
    setAuthRequired(true);
  }, []);

  const apiCall = useCallback(
    async <T,>(url: string, init?: RequestInit): Promise<T> => {
      try {
        return await fetchJson<T>(url, authToken, init);
      } catch (err) {
        if (err instanceof HttpError && err.status === 401 && authMode === "enforced") {
          handleUnauthorized();
        }
        throw err;
      }
    },
    [authToken, authMode, handleUnauthorized]
  );

  // Step 1: Bootstrap auth config & session check
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const cfg = await fetchJson<{
          auth_mode: string;
          lab_injectors_enabled: boolean;
          deployment_topology: string;
        }>("/api/auth/config", null);
        if (cancelled) return;
        setAuthMode(cfg.auth_mode || "enforced");
        setLabInjectorsEnabled(Boolean(cfg.lab_injectors_enabled));
        setDeploymentTopology(cfg.deployment_topology || "local_native");

        const existingToken = readStoredToken();
        if (cfg.auth_mode === "enforced" && !existingToken) {
          setAuthRequired(true);
          setLoading(false);
          setAuthChecking(false);
          return;
        }
        try {
          const me = await fetchJson<AuthUser>("/api/auth/me", existingToken);
          if (cancelled) return;
          setCurrentUser(me);
          setAuthRequired(false);
        } catch {
          if (cancelled) return;
          if (cfg.auth_mode === "enforced") {
            writeStoredToken(null);
            setAuthToken(null);
            setAuthRequired(true);
            setLoading(false);
          }
        }
      } catch {
        if (!cancelled) {
          setError("לא ניתן להתחבר לשרת הבקרה. ודא שהמערכת פעילה ונסה שוב.");
          setLoading(false);
        }
      } finally {
        if (!cancelled) setAuthChecking(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const refreshV2Panels = useCallback(
    async (explicitScope?: string) => {
      if (authChecking || authRequired) return;
      const scope = explicitScope ?? siteScopeRef.current;
      const qs = encodeURIComponent(scope);
      const [fleetRes, incRes, demRes, saRes] = await Promise.allSettled([
        apiCall<FleetV2Response>(`/api/v2/fleet?site_id=${qs}`),
        apiCall<{ count: number; potential: PotentialSummary; incidents: MaintenanceIncident[] }>(
          `/api/v2/maintenance/incidents?site_id=${qs}`
        ),
        apiCall<{ count: number; demands: WorkloadDemandSummary[] }>("/api/v2/demands?limit=50"),
        apiCall<{ count: number; server_agents: ServerAgentInfo[] }>("/api/v2/server-agents"),
      ]);
      if (fleetRes.status === "fulfilled" && fleetRes.value) {
        if (fleetRes.value.summary) setFleetSummaryV2(fleetRes.value.summary);
        if (fleetRes.value.registered_executors) setRegisteredExecutors(fleetRes.value.registered_executors);
      }
      if (incRes.status === "fulfilled" && incRes.value) {
        setMaintenanceIncidents(incRes.value.incidents || []);
        if (incRes.value.potential) setMaintenancePotential(incRes.value.potential);
      }
      if (demRes.status === "fulfilled" && demRes.value) {
        setDemands(demRes.value.demands || []);
      }
      if (saRes.status === "fulfilled" && saRes.value) {
        setServerAgents(saRes.value.server_agents || []);
      }
    },
    [apiCall, authChecking, authRequired]
  );

  const scheduleV2Refresh = useCallback(() => {
    if (v2RefreshTimerRef.current !== null) return;
    v2RefreshTimerRef.current = window.setTimeout(() => {
      v2RefreshTimerRef.current = null;
      void refreshV2Panels();
    }, 2200);
  }, [refreshV2Panels]);

  useEffect(() => {
    return () => {
      if (v2RefreshTimerRef.current !== null) {
        window.clearTimeout(v2RefreshTimerRef.current);
      }
    };
  }, []);

  const refreshState = useCallback(
    async (explicitScope?: string) => {
      if (authChecking || authRequired) return;
      const scope = explicitScope ?? siteScopeRef.current;
      try {
        const data = await apiCall<any>(`/api/state?site_id=${encodeURIComponent(scope)}`);
        setError(null);
        if (typeof data.seq === "number") lastWsSeq.current = data.seq;
        if (data.auth_mode) setAuthMode(data.auth_mode);
        if (typeof data.lab_injectors_enabled === "boolean") setLabInjectorsEnabled(data.lab_injectors_enabled);
        setDeploymentTopology(data.deployment_topology || "local_native");
        setTopologyDisclosureHe(data.topology_disclosure_he || "");
        if (data.planner) setPlanner(data.planner);
        if (data.policy) setPolicy(data.policy);
        if (data.power_summary) setPowerSummary(data.power_summary);
        if (data.accounting) setAccounting(data.accounting);
        setSites(data.sites || []);
        setOffers(data.offers || []);
        setNodes(data.nodes || []);
        setJobs(data.jobs || []);
        setAgentLogs(data.agent_logs || []);
        setPolicyAudits(data.policy_audits || []);
        setEnergySnapshots(data.energy_snapshots || []);
        if (data.latest_benchmark) setLatestBenchmark(data.latest_benchmark);
        void refreshV2Panels(scope);
      } catch (err) {
        if (!(err instanceof HttpError && err.status === 401)) {
          setError("לא ניתן להתחבר לשרת הבקרה. ודא שהמערכת פעילה ונסה שוב.");
        }
      } finally {
        setLoading(false);
      }
    },
    [apiCall, authChecking, authRequired, refreshV2Panels]
  );

  // Re-fetch scoped state whenever siteScope changes
  useEffect(() => {
    if (!authChecking && !authRequired) {
      void refreshState(siteScope);
    }
  }, [siteScope, authChecking, authRequired, refreshState]);

  // Low-frequency background poll for Server Agents & Demands (no dedicated WS event)
  useEffect(() => {
    if (authChecking || authRequired) return;
    const interval = window.setInterval(() => {
      void refreshV2Panels();
    }, 12000);
    return () => window.clearInterval(interval);
  }, [authChecking, authRequired, refreshV2Panels]);

  // Step 2: Authenticated WebSocket lifecycle with sequence gap detection
  useEffect(() => {
    if (authChecking || authRequired) return;

    let ws: WebSocket | null = null;
    let reconnectTimer: number | null = null;
    let pingTimer: number | null = null;
    let disposed = false;

    const connect = () => {
      if (disposed) return;
      const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
      const qs = authToken ? `?token=${encodeURIComponent(authToken)}` : "";
      const wsUrl = `${protocol}//${window.location.host}/ws${qs}`;
      ws = new WebSocket(wsUrl);

      ws.onopen = () => {
        setConnected(true);
        setError(null);
        void refreshState();
        pingTimer = window.setInterval(() => {
          if (ws && ws.readyState === WebSocket.OPEN) {
            ws.send("ping");
          }
        }, 15000);
      };

      ws.onclose = (ev) => {
        setConnected(false);
        if (pingTimer) window.clearInterval(pingTimer);
        if (ev.code === 4401 && authMode === "enforced") {
          handleUnauthorized();
          return;
        }
        if (!disposed) {
          reconnectTimer = window.setTimeout(connect, 2000);
        }
      };

      ws.onerror = () => {
        ws?.close();
      };

      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          const { type, payload, seq } = msg;
          if (typeof seq === "number" && type !== "pong") {
            if (seq <= lastWsSeq.current) {
              return;
            }
            if (lastWsSeq.current > 0 && seq > lastWsSeq.current + 1) {
              lastWsSeq.current = seq;
              void refreshState();
              return;
            }
            lastWsSeq.current = seq;
          }

          if (type === "node_updated" && payload) {
            const scope = siteScopeRef.current;
            if (scope === "ALL" || payload.site_id === scope) {
              setNodes((prev) => {
                const idx = prev.findIndex((n) => n.node_id === payload.node_id);
                if (idx === -1) return [...prev, payload].sort((a, b) => a.node_id.localeCompare(b.node_id));
                const next = [...prev];
                next[idx] = payload;
                return next;
              });
            }
            scheduleV2Refresh();
          } else if (type === "site_updated" && payload) {
            setSites((prev) => {
              const idx = prev.findIndex((s) => s.site_id === payload.site_id);
              if (idx === -1) return [...prev, payload].sort((a, b) => a.site_id.localeCompare(b.site_id));
              const next = [...prev];
              next[idx] = payload;
              return next;
            });
            scheduleV2Refresh();
          } else if (type === "job_updated" && payload) {
            setJobs((prev) => {
              const idx = prev.findIndex((j) => j.id === payload.id);
              if (idx === -1) return [payload, ...prev].slice(0, 30);
              const next = [...prev];
              next[idx] = payload;
              return next;
            });
            scheduleV2Refresh();
          } else if (type === "agent_log" && payload) {
            const scope = siteScopeRef.current;
            if (scope === "ALL" || !payload.site_id || payload.site_id === scope) {
              setAgentLogs((prev) => {
                if (prev.some((l) => l.id === payload.id)) return prev;
                return [...prev, payload].slice(-120);
              });
            }
          } else if (type === "policy_audit" && payload) {
            const scope = siteScopeRef.current;
            if (scope === "ALL" || !payload.site_id || payload.site_id === scope) {
              setPolicyAudits((prev) => {
                if (prev.some((a) => a.id === payload.id)) return prev;
                return [payload, ...prev].slice(0, 120);
              });
            }
          } else if ((type === "policy_updated" || type === "emergency_stop_updated") && payload) {
            setPolicy(payload);
          } else if (type === "energy_snapshot" && payload) {
            const scope = siteScopeRef.current;
            if ((payload.site_id || "ALL") === scope) {
              setEnergySnapshots((prev) => [...prev, payload].slice(-90));
            }
          } else if (type === "benchmark_completed" && payload) {
            setLatestBenchmark(payload);
          } else if (type === "power_event" && payload) {
            if (payload.reason_he) {
              pushToast("info", `${payload.node_id || ""}: ${payload.reason_he}`);
            }
            scheduleV2Refresh();
          } else if (type === "final_report" && payload) {
            setFinalReport(payload);
            setReportModalOpen(true);
            pushToast("success", "המשימה הושלמה בהצלחה! דוח ההתייעלות המסכם מוכן.");
            scheduleV2Refresh();
          }
        } catch {
          // ignore non-JSON pong frames
        }
      };
    };

    connect();
    return () => {
      disposed = true;
      if (reconnectTimer) window.clearTimeout(reconnectTimer);
      if (pingTimer) window.clearInterval(pingTimer);
      ws?.close();
    };
  }, [authChecking, authRequired, authToken, authMode, refreshState, scheduleV2Refresh, pushToast, handleUnauthorized]);

  // ============================================================================
  // Auth Actions
  // ============================================================================

  const login = useCallback(async (username: string, password: string) => {
    try {
      const res = await fetchJson<{ access_token: string; user: AuthUser }>("/api/auth/login", null, {
        method: "POST",
        body: JSON.stringify({ username, password }),
      });
      writeStoredToken(res.access_token);
      setAuthToken(res.access_token);
      setCurrentUser(res.user);
      setLabInjectorsEnabled(res.user.lab_injectors_enabled);
      setAuthRequired(false);
      setLoading(true);
      return { ok: true };
    } catch (err) {
      return { ok: false, error: err instanceof Error ? err.message : "שגיאת התחברות." };
    }
  }, []);

  const logout = useCallback(async () => {
    try {
      await apiCall("/api/auth/logout", { method: "POST" });
    } catch {
      // ignore logout error
    }
    writeStoredToken(null);
    setAuthToken(null);
    setCurrentUser(null);
    setConnected(false);
    if (authMode === "enforced") {
      setAuthRequired(true);
    }
  }, [apiCall, authMode]);

  // ============================================================================
  // Job Creation (Natural-Language Goal + Structured Multi-Workload V2)
  // ============================================================================

  const submitGoal = useCallback(
    async (
      goalTextHe: string,
      opts?: { docCount?: number; deadlineSec?: number; powerCapWatts?: number | null; allowedSites?: string[] | null }
    ) => {
      try {
        const body: Record<string, unknown> = { goal_text_he: goalTextHe };
        if (opts?.docCount !== undefined) body.doc_count = opts.docCount;
        if (opts?.deadlineSec !== undefined) body.deadline_sec = opts.deadlineSec;
        if (opts?.powerCapWatts !== undefined && opts?.powerCapWatts !== null) body.power_cap_watts = opts.powerCapWatts;
        if (opts?.allowedSites && opts.allowedSites.length > 0) body.allowed_sites = opts.allowedSites;

        const res = await apiCall<any>("/api/agent/goal", {
          method: "POST",
          body: JSON.stringify(body),
        });
        if (!res.ok) {
          pushToast("warning", res.reason_he || "הפעולה נחסמה על ידי מנוע המדיניות");
        } else {
          pushToast(
            "success",
            `הסוכן תכנן ושיגר משימה (${res.job?.id || ""}) · ${res.job?.total_docs || 0} יחידות`
          );
          scheduleV2Refresh();
        }
        return res;
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : "שגיאת תקשורת בעת שיגור המטרה.");
        return { ok: false, reason_he: err instanceof Error ? err.message : "שגיאת תקשורת" };
      }
    },
    [apiCall, pushToast, scheduleV2Refresh]
  );

  const createJob = useCallback(
    async (req: CreateJobRequest) => {
      try {
        const res = await apiCall<any>("/api/jobs", {
          method: "POST",
          body: JSON.stringify(req),
        });
        if (!res.ok) {
          pushToast("warning", res.reason_he || "המשימה נחסמה על ידי מנוע המדיניות.");
        } else {
          pushToast(
            "success",
            `נפתחה משימת ${res.job?.task_type || req.task_type || "עיבוד"} (${res.job?.id || ""}) · ${res.job?.total_docs || req.doc_count || 0} יחידות`
          );
          scheduleV2Refresh();
        }
        return res;
      } catch (err) {
        const msg = err instanceof Error ? err.message : "יצירת המשימה נכשלה.";
        pushToast("error", msg);
        return { ok: false, verdict: "blocked", reason_he: msg };
      }
    },
    [apiCall, pushToast, scheduleV2Refresh]
  );

  // ============================================================================
  // V2 Health, Maintenance, Retest & Lab Fault / Protected-Session Controls
  // ============================================================================

  const fetchNodeHealth = useCallback(
    async (nodeId: string) => {
      return apiCall<NodeHealthDetail>(`/api/v2/nodes/${encodeURIComponent(nodeId)}/health`);
    },
    [apiCall]
  );

  const retestNode = useCallback(
    async (nodeId: string) => {
      try {
        const res = await apiCall<{
          ok: boolean;
          request_id: string;
          command_status: string;
          agent_confirmed: boolean;
          retesting_incident_ids: string[];
          node_health: NodeHealthDetail;
        }>(`/api/v2/nodes/${encodeURIComponent(nodeId)}/retest`, {
          method: "POST",
          body: JSON.stringify({}),
        });
        if (res.agent_confirmed) {
          pushToast("success", `בדיקת תקינות מחודשת בעמדה ${nodeId} הושלמה ואומתה ע״י הסוכן.`);
        } else if (res.ok) {
          pushToast("info", `נשלחה בקשת בדיקה מחדש ל-${nodeId} (סטטוס: ${res.command_status}).`);
        } else {
          pushToast("warning", `בדיקת תקינות בעמדה ${nodeId} לא אושרה (${res.command_status}).`);
        }
        void refreshV2Panels();
        return res;
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : `הפעלת בדיקה מחדש ב-${nodeId} נכשלה.`);
        return null;
      }
    },
    [apiCall, pushToast, refreshV2Panels]
  );

  const acknowledgeIncident = useCallback(
    async (incidentId: string, noteHe?: string) => {
      try {
        const res = await apiCall<{ ok: boolean; incident: MaintenanceIncident }>(
          `/api/v2/maintenance/incidents/${encodeURIComponent(incidentId)}/acknowledge`,
          {
            method: "POST",
            body: JSON.stringify(noteHe ? { note_he: noteHe } : {}),
          }
        );
        pushToast("info", `תקלה ${incidentId} אושרה לטיפול (תיעוד בלבד — ללא עקיפת בדיקת תקינות).`);
        void refreshV2Panels();
        return res;
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : `אישור התקלה ${incidentId} נכשל.`);
        return null;
      }
    },
    [apiCall, pushToast, refreshV2Panels]
  );

  const injectOrClearFault = useCallback(
    async (nodeId: string, req: LabFaultRequest) => {
      try {
        const res = await apiCall<{
          ok: boolean;
          request_id: string;
          status: string;
          agent_confirmed: boolean;
          node_health: NodeHealthDetail;
        }>(`/api/v2/lab/nodes/${encodeURIComponent(nodeId)}/fault`, {
          method: "POST",
          body: JSON.stringify(req),
        });
        if (req.action === "inject") {
          pushToast(
            "warning",
            `הוזרקה תקלה (${req.check_name || "health"}) בעמדה ${nodeId} · סטטוס סוכן: ${res.status}.`
          );
        } else {
          pushToast(
            "info",
            req.auto_retest
              ? `תקלה נוקתה ונבדקה מחדש בעמדה ${nodeId} (${res.status}).`
              : `תנאי התקלה נוקה בסוכן ${nodeId} — יש להפעיל ״בדיקת תקינות מחדש״ לאימות חזרה לעיבוד.`
          );
        }
        void refreshV2Panels();
        return res;
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : `פעולת תקלה בעמדה ${nodeId} נכשלה.`);
        return null;
      }
    },
    [apiCall, pushToast, refreshV2Panels]
  );

  const toggleProtectedSession = useCallback(
    async (nodeId: string, active: boolean) => {
      try {
        const res = await apiCall<{
          ok: boolean;
          request_id: string;
          status: string;
          agent_confirmed: boolean;
          node: NodeInfo;
        }>(`/api/v2/lab/nodes/${encodeURIComponent(nodeId)}/protected-session`, {
          method: "POST",
          body: JSON.stringify({ active }),
        });
        pushToast(
          "info",
          active
            ? `סשן משתמש מוגן זמני הופעל בעמדה ${nodeId} (${res.status}).`
            : `סשן משתמש מוגן זמני הוסר מעמדה ${nodeId} (${res.status}).`
        );
        void refreshV2Panels();
        return res;
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : `עדכון סשן מוגן בעמדה ${nodeId} נכשל.`);
        return null;
      }
    },
    [apiCall, pushToast, refreshV2Panels]
  );

  // ============================================================================
  // V2 Job Outputs, Demands, Placement Compare & 20k Enterprise Sim
  // ============================================================================

  const fetchJobOutputs = useCallback(
    async (jobId: string, limit = 200) => {
      return apiCall<WorkloadOutputsResponse>(
        `/api/v2/jobs/${encodeURIComponent(jobId)}/outputs?limit=${limit}`
      );
    },
    [apiCall]
  );

  const fetchDemandDetail = useCallback(
    async (demandId: string) => {
      return apiCall<WorkloadDemandDetail>(`/api/v2/demands/${encodeURIComponent(demandId)}`);
    },
    [apiCall]
  );

  const fetchDemandOutputs = useCallback(
    async (demandId: string, limit = 200) => {
      return apiCall<WorkloadOutputsResponse>(
        `/api/v2/demands/${encodeURIComponent(demandId)}/outputs?limit=${limit}`
      );
    },
    [apiCall]
  );

  const comparePlacements = useCallback(
    async (req: PlacementComparisonRequest) => {
      return apiCall<PlacementComparisonResponse>("/api/v2/energy/compare", {
        method: "POST",
        body: JSON.stringify(req),
      });
    },
    [apiCall]
  );

  const simulateEnterprise20k = useCallback(
    async (req: Enterprise20kSimulationRequest) => {
      return apiCall<Enterprise20kSimulationResponse>("/api/v2/simulations/enterprise-20k", {
        method: "POST",
        body: JSON.stringify(req),
      });
    },
    [apiCall]
  );

  // ============================================================================
  // Hardened Lab & Cluster Controls
  // ============================================================================

  const resetLab = useCallback(async () => {
    try {
      const res = await apiCall<any>("/api/nodes/reset-lab", { method: "POST" });
      if (!res.ok) {
        pushToast("error", res.reason_he || "איפוס המעבדה נחסם.");
        return res;
      }
      setReportModalOpen(false);
      await refreshState();
      pushToast("info", res.message_he || "סביבת המעבדה אופסה בהצלחה.");
      return res;
    } catch (err) {
      if (err instanceof HttpError && err.status === 409) {
        pushToast(
          "error",
          err.detail || "לא ניתן לאפס מעבדה בזמן שעצירת חירום נעולה — יש לשחרר עצירת חירום באימות מנהל קודם."
        );
        return { ok: false, reason_he: err.detail };
      }
      pushToast("error", err instanceof Error ? err.message : "איפוס המעבדה נכשל.");
      return { ok: false };
    }
  }, [apiCall, refreshState, pushToast]);

  const simulateUserReturn = useCallback(
    async (nodeId: string) => {
      try {
        const res = await apiCall<any>(`/api/nodes/${nodeId}/simulate/user-return`, { method: "POST" });
        pushToast(
          "warning",
          `משתמש חזר לעמדה ${nodeId} — העיבוד הופסק תוך ${Math.round(res.preemption_latency_ms || 0)}ms והמקטע הוחזר לתור.`
        );
        return res;
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : `הזרקת חזרת משתמש ב-${nodeId} נכשלה.`);
      }
    },
    [apiCall, pushToast]
  );

  const triggerLocalReclaim = useCallback(
    async (nodeId: string) => {
      try {
        const res = await apiCall<any>(`/api/lab/nodes/${nodeId}/local-reclaim`, { method: "POST" });
        const cd = res?.cooldown_sec ?? 300;
        pushToast(
          "warning",
          `הופעל שחרור מקומי ״אני חוזר לעבוד״ בעמדה ${nodeId} (תקופת צינון ${cd} שנ׳).`
        );
        return res;
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : `שחרור מקומי בעמדה ${nodeId} נכשל.`);
      }
    },
    [apiCall, pushToast]
  );

  const setNodePresence = useCallback(
    async (nodeId: string, presenceState: "idle" | "active" | "logged_off") => {
      try {
        const res = await apiCall<any>(`/api/lab/nodes/${nodeId}/presence`, {
          method: "POST",
          body: JSON.stringify({ presence_state: presenceState }),
        });
        const suffix = res?.command_status
          ? ` (${res.agent_confirmed ? "אושר ע״י הסוכן" : res.command_status})`
          : "";
        pushToast("info", `מצב נוכחות בעמדה ${nodeId} עודכן ל-${presenceState}${suffix}.`);
        return res;
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : `עדכון נוכחות בעמדה ${nodeId} נכשל.`);
      }
    },
    [apiCall, pushToast]
  );

  const simulateNodeOffline = useCallback(
    async (nodeId: string) => {
      try {
        const res = await apiCall<any>(`/api/nodes/${nodeId}/simulate/offline`, { method: "POST" });
        pushToast("error", `הוזרק איבוד קשר בעמדה ${nodeId} — המקטעים הוחזרו להקצאה מחדש.`);
        return res;
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : `הזרקת תקלה ב-${nodeId} נכשלה.`);
      }
    },
    [apiCall, pushToast]
  );

  const setNodePower = useCallback(
    async (nodeId: string, targetState: "sleep" | "wake" | "available", reason?: string) => {
      try {
        const res = await apiCall<any>(`/api/nodes/${nodeId}/power`, {
          method: "POST",
          body: JSON.stringify({
            target_state: targetState,
            reason:
              reason || (targetState === "sleep" ? "בקשת שינה מלוח הבקרה" : "הערה ידנית מלוח הבקרה"),
          }),
        });
        if (!res.ok) {
          pushToast("error", res.reason_he || `מנוע המדיניות חסם את הפעולה על ${nodeId}`);
        } else {
          pushToast(
            "info",
            targetState === "sleep"
              ? `${nodeId} הועברה למצב כבוי בהדמיה [סימולציה]`
              : `${nodeId} הוחזרה למצב פעיל`
          );
        }
        return res;
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : `שינוי מצב חשמל בעמדה ${nodeId} נכשל.`);
      }
    },
    [apiCall, pushToast]
  );

  const setNodeAvailable = useCallback(
    async (nodeId: string) => {
      try {
        const res = await apiCall<any>(`/api/nodes/${nodeId}/simulate/available`, { method: "POST" });
        const suffix = res?.command_status
          ? ` (${res.agent_confirmed ? "אושר ע״י הסוכן" : res.command_status})`
          : "";
        pushToast("success", `העמדה ${nodeId} סומנה כפנויה${suffix}.`);
        return res;
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : `החזרת העמדה ${nodeId} נכשלה.`);
      }
    },
    [apiCall, pushToast]
  );

  const advanceLabClock = useCallback(
    async (minutes = 60, targetSiteId?: string) => {
      try {
        const res = await apiCall<any>("/api/lab/clock/advance", {
          method: "POST",
          body: JSON.stringify({
            minutes,
            site_id: targetSiteId || "ALL",
            trigger_evening_evaluation: true,
          }),
        });
        const targetedCount = (res.targeted_nodes || res.affected_energy_only_nodes || []).length;
        const confirmedCount = (res.confirmed_nodes || []).length;
        pushToast(
          "info",
          res.agent_owned
            ? `פקודת קידום שעון (+${minutes} דק׳) נשלחה ל-${targetedCount} עמדות (${confirmedCount} אישרו ביצוע מקומי).`
            : `שעון ההדמיה קודם ב-${minutes} דקות (${targetedCount} עמדות חיסכון חשמל הוערכו).`
        );
        return res;
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : "קידום שעון המעבדה נכשל.");
      }
    },
    [apiCall, pushToast]
  );

  const disconnectSite = useCallback(
    async (siteId: string, ttlSec = 120) => {
      try {
        const res = await apiCall<any>(`/api/lab/sites/${encodeURIComponent(siteId)}/disconnect`, {
          method: "POST",
          body: JSON.stringify({ ttl_sec: ttlSec }),
        });
        pushToast("error", `הופעל ניתוק מבוקר ומתמשך (Partition) לשער ${siteId} — העומס מנותב לאתר הפעיל.`);
        return res;
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : `ניתוק האתר ${siteId} נכשל.`);
      }
    },
    [apiCall, pushToast]
  );

  const reconnectSite = useCallback(
    async (siteId: string) => {
      try {
        const res = await apiCall<any>(`/api/lab/sites/${encodeURIComponent(siteId)}/reconnect`, {
          method: "POST",
        });
        if (res?.awaiting_real_handshake) {
          pushToast("info", `הוסר ה-Partition של ${siteId} — ממתין ל-handshake אמיתי משער האתר ורישום מחודש.`);
        } else {
          pushToast("success", `שער האתר ${siteId} חובר מחדש.`);
        }
        return res;
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : `חיבור מחדש של האתר ${siteId} נכשל.`);
      }
    },
    [apiCall, pushToast]
  );

  const overloadSite = useCallback(
    async (siteId: string, active: boolean) => {
      try {
        const res = await apiCall<any>(`/api/lab/sites/${encodeURIComponent(siteId)}/overload`, {
          method: "POST",
          body: JSON.stringify({ active }),
        });
        pushToast(
          "warning",
          active ? `הוזרק עומס CPU גבוה בעמדות ${siteId}.` : `עומס ה-CPU ב-${siteId} שוחרר.`
        );
        return res;
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : `עדכון עומס ב-${siteId} נכשל.`);
      }
    },
    [apiCall, pushToast]
  );

  const toggleKillSwitch = useCallback(
    async (
      active: boolean,
      reauth?: { admin_username: string; admin_password: string }
    ): Promise<{ ok: boolean; error?: string }> => {
      try {
        const body: Record<string, unknown> = {
          active,
          reason: active ? "הפעלת עצירת חירום מלוח הבקרה" : "שחרור עצירת חירום לאחר אימות מנהל",
        };
        if (!active && reauth) {
          body.admin_username = reauth.admin_username;
          body.admin_password = reauth.admin_password;
        }
        const res = await apiCall<any>("/api/policy/kill-switch", {
          method: "POST",
          body: JSON.stringify(body),
        });
        pushToast(
          active ? "error" : "success",
          active
            ? `התבקשה עצירת חירום — בוטלו ${res.cancelled_jobs} משימות פעילות ונחסמו הצעות העיבוד.`
            : "עצירת החירום שוחררה לאחר אימות מנהל מערכת."
        );
        return { ok: true };
      } catch (err) {
        const msg = err instanceof Error ? err.message : "עדכון מתג עצירת החירום נכשל.";
        pushToast("error", msg);
        return { ok: false, error: msg };
      }
    },
    [apiCall, pushToast]
  );

  const updatePolicySettings = useCallback(
    async (patch: {
      max_cluster_power_watts?: number;
      clear_power_cap?: boolean;
      tariff_ils_per_kwh?: number;
      max_cpu_percent?: number;
    }) => {
      try {
        const res = await apiCall<PolicySettings>("/api/policy/settings", {
          method: "PUT",
          body: JSON.stringify(patch),
        });
        setPolicy(res);
        if (patch.clear_power_cap) {
          pushToast("info", "מגבלת ההספק האשכולית הוסרה.");
        } else if (patch.max_cluster_power_watts != null) {
          pushToast(
            "warning",
            `הופעלה מגבלת הספק של ${patch.max_cluster_power_watts}W — העיבוד מותאם או מושהה ללא כיבוי עמדות.`
          );
        } else if (patch.tariff_ils_per_kwh != null) {
          pushToast(
            "info",
            `תעריף החשמל עודכן ל-₪${patch.tariff_ils_per_kwh.toFixed(2)} לקוט״ש (חל על מרווחים עתידיים בלבד).`
          );
        }
        return res;
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : "עדכון הגדרות המדיניות נכשל.");
      }
    },
    [apiCall, pushToast]
  );

  const updateJobPriority = useCallback(
    async (jobId: string, priority: JobInfo["priority"]) => {
      try {
        await apiCall<any>(`/api/jobs/${jobId}/priority`, {
          method: "PATCH",
          body: JSON.stringify({ priority }),
        });
        pushToast("info", `עדיפות המשימה ${jobId} עודכנה.`);
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : `עדכון עדיפות למשימה ${jobId} נכשל.`);
      }
    },
    [apiCall, pushToast]
  );

  const runBenchmark = useCallback(
    async (docCount = 500, deadlineSec = 90) => {
      try {
        const res = await apiCall<BenchmarkResponse>("/api/jobs/benchmark", {
          method: "POST",
          body: JSON.stringify({ doc_count: docCount, deadline_sec: deadlineSec }),
        });
        setLatestBenchmark(res);
        pushToast("success", "הושלמה השוואת 3 מצבים (מודל השוואתי + מדדי עצירה מדודים)");
        return res;
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : "הרצת השוואת 3 המצבים נכשלה.");
      }
    },
    [apiCall, pushToast]
  );

  const openFinalReport = useCallback(
    async (jobId?: string) => {
      try {
        const params = new URLSearchParams();
        if (jobId) params.set("job_id", jobId);
        params.set("site_scope", siteScopeRef.current);
        const report = await apiCall<FinalEfficiencyReport>(`/api/agent/report?${params.toString()}`);
        setFinalReport(report);
        setReportModalOpen(true);
        return report;
      } catch (err) {
        pushToast("error", err instanceof Error ? err.message : "טעינת הדוח המסכם נכשלה.");
      }
    },
    [apiCall, pushToast]
  );

  const fetchNodeDetail = useCallback(
    async (nodeId: string) => {
      return apiCall<NodeDetailResponse>(`/api/nodes/${encodeURIComponent(nodeId)}`);
    },
    [apiCall]
  );

  const simulateOrgScale = useCallback(
    async (params: FinancialSimulationRequestV2) => {
      return apiCall<OrgScaleSimulationResponse>("/api/energy/simulate", {
        method: "POST",
        body: JSON.stringify(params),
      });
    },
    [apiCall]
  );

  return {
    state: {
      authMode,
      authChecking,
      authRequired,
      currentUser,
      labInjectorsEnabled,
      connected,
      loading,
      error,
      siteScope,
      deploymentTopology,
      topologyDisclosureHe,
      planner,
      policy,
      sites,
      offers,
      powerSummary,
      accounting,
      nodes,
      jobs,
      agentLogs,
      policyAudits,
      energySnapshots,
      latestBenchmark,
      finalReport,
      reportModalOpen,
      toasts,
      fleetSummaryV2,
      registeredExecutors,
      maintenanceIncidents,
      maintenancePotential,
      demands,
      serverAgents,
    } satisfies ClusterState,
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
  };
}
