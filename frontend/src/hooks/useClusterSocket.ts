import { useCallback, useEffect, useRef, useState } from "react";
import type {
  AgentLogEntry,
  BenchmarkResponse,
  EnergySnapshot,
  FinalEfficiencyReport,
  JobInfo,
  NodeDetailResponse,
  NodeInfo,
  OrgScaleSimulationResponse,
  PlannerStatus,
  PolicyAuditEntry,
  PolicySettings,
  ToastNotice,
} from "../types";

export interface ClusterState {
  connected: boolean;
  loading: boolean;
  error: string | null;
  deploymentTopology: string;
  topologyDisclosureHe: string;
  planner: PlannerStatus;
  policy: PolicySettings;
  nodes: NodeInfo[];
  jobs: JobInfo[];
  agentLogs: AgentLogEntry[];
  policyAudits: PolicyAuditEntry[];
  energySnapshots: EnergySnapshot[];
  latestBenchmark: BenchmarkResponse | null;
  finalReport: FinalEfficiencyReport | null;
  reportModalOpen: boolean;
  toasts: ToastNotice[];
}

const DEFAULT_POLICY: PolicySettings = {
  kill_switch_active: false,
  max_cpu_percent: 80,
  max_cluster_power_watts: null,
  max_concurrent_chunks_per_node: 1,
  tariff_ils_per_kwh: 0.62,
  allow_real_os_sleep: false,
  updated_at: new Date().toISOString(),
};

const DEFAULT_PLANNER: PlannerStatus = {
  ollama_available: false,
  ollama_url: "http://127.0.0.1:11434",
  ollama_model: "qwen2.5:7b",
  active_mode: "deterministic_fallback",
  active_label_he: "מצב תכנון מקומי גיבוי",
};

async function apiJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
    ...init,
  });
  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(text || `HTTP ${resp.status}`);
  }
  return resp.json() as Promise<T>;
}

export function useClusterSocket() {
  const [connected, setConnected] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [deploymentTopology, setDeploymentTopology] = useState("local_native");
  const [topologyDisclosureHe, setTopologyDisclosureHe] = useState("");
  const [planner, setPlanner] = useState<PlannerStatus>(DEFAULT_PLANNER);
  const [policy, setPolicy] = useState<PolicySettings>(DEFAULT_POLICY);
  const [nodes, setNodes] = useState<NodeInfo[]>([]);
  const [jobs, setJobs] = useState<JobInfo[]>([]);
  const [agentLogs, setAgentLogs] = useState<AgentLogEntry[]>([]);
  const [policyAudits, setPolicyAudits] = useState<PolicyAuditEntry[]>([]);
  const [energySnapshots, setEnergySnapshots] = useState<EnergySnapshot[]>([]);
  const [latestBenchmark, setLatestBenchmark] = useState<BenchmarkResponse | null>(null);
  const [finalReport, setFinalReport] = useState<FinalEfficiencyReport | null>(null);
  const [reportModalOpen, setReportModalOpen] = useState(false);
  const [toasts, setToasts] = useState<ToastNotice[]>([]);

  const toastSeq = useRef(1);

  const pushToast = useCallback((kind: ToastNotice["kind"], message: string) => {
    const id = toastSeq.current++;
    setToasts((prev) => [...prev.slice(-3), { id, kind, message }]);
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 5200);
  }, []);

  const dismissToast = useCallback((id: number) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const refreshState = useCallback(async () => {
    try {
      const data = await apiJson<any>("/api/state");
      setError(null);
      setDeploymentTopology(data.deployment_topology || "local_native");
      setTopologyDisclosureHe(data.topology_disclosure_he || "");
      if (data.planner) setPlanner(data.planner);
      if (data.policy) setPolicy(data.policy);
      setNodes(data.nodes || []);
      setJobs(data.jobs || []);
      setAgentLogs(data.agent_logs || []);
      setPolicyAudits(data.policy_audits || []);
      setEnergySnapshots(data.energy_snapshots || []);
      if (data.latest_benchmark) setLatestBenchmark(data.latest_benchmark);
    } catch {
      setError("לא ניתן להתחבר לשרת הבקרה. ודא שהמערכת פעילה ונסה שוב.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const initialFetch = window.setTimeout(() => {
      void refreshState();
    }, 0);

    let ws: WebSocket | null = null;
    let reconnectTimer: number | null = null;
    let pingTimer: number | null = null;
    let disposed = false;

    const connect = () => {
      if (disposed) return;
      const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
      const wsUrl = `${protocol}//${window.location.host}/ws`;
      ws = new WebSocket(wsUrl);

      ws.onopen = () => {
        setConnected(true);
        setError(null);
        refreshState();
        pingTimer = window.setInterval(() => {
          if (ws && ws.readyState === WebSocket.OPEN) {
            ws.send("ping");
          }
        }, 15000);
      };

      ws.onclose = () => {
        setConnected(false);
        if (pingTimer) window.clearInterval(pingTimer);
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
          const { type, payload } = msg;
          if (type === "node_updated" && payload) {
            setNodes((prev) => {
              const idx = prev.findIndex((n) => n.node_id === payload.node_id);
              if (idx === -1) return [...prev, payload].sort((a, b) => a.node_id.localeCompare(b.node_id));
              const next = [...prev];
              next[idx] = payload;
              return next;
            });
          } else if (type === "job_updated" && payload) {
            setJobs((prev) => {
              const idx = prev.findIndex((j) => j.id === payload.id);
              if (idx === -1) return [payload, ...prev].slice(0, 30);
              const next = [...prev];
              next[idx] = payload;
              return next;
            });
          } else if (type === "agent_log" && payload) {
            setAgentLogs((prev) => {
              if (prev.some((l) => l.id === payload.id)) return prev;
              return [...prev, payload].slice(-120);
            });
          } else if (type === "policy_audit" && payload) {
            setPolicyAudits((prev) => {
              if (prev.some((a) => a.id === payload.id)) return prev;
              return [payload, ...prev].slice(0, 120);
            });
          } else if (type === "policy_updated" && payload) {
            setPolicy(payload);
          } else if (type === "energy_snapshot" && payload) {
            setEnergySnapshots((prev) => [...prev, payload].slice(-90));
          } else if (type === "benchmark_completed" && payload) {
            setLatestBenchmark(payload);
          } else if (type === "final_report" && payload) {
            setFinalReport(payload);
            setReportModalOpen(true);
            pushToast("success", "המשימה הושלמה בהצלחה! דוח ההתייעלות המסכם מוכן.");
          }
        } catch {
          // ignore non-JSON pong frames
        }
      };
    };

    connect();
    return () => {
      disposed = true;
      window.clearTimeout(initialFetch);
      if (reconnectTimer) window.clearTimeout(reconnectTimer);
      if (pingTimer) window.clearInterval(pingTimer);
      ws?.close();
    };
  }, [refreshState, pushToast]);

  const submitGoal = useCallback(
    async (goalTextHe: string, opts?: { docCount?: number; deadlineSec?: number; powerCapWatts?: number | null }) => {
      try {
        const res = await apiJson<any>("/api/agent/goal", {
          method: "POST",
          body: JSON.stringify({
            goal_text_he: goalTextHe,
            doc_count: opts?.docCount,
            deadline_sec: opts?.deadlineSec,
            power_cap_watts: opts?.powerCapWatts ?? undefined,
          }),
        });
        if (!res.ok) {
          pushToast("error", res.reason_he || "הפעולה נחסמה על ידי מנוע המדיניות");
        } else {
          pushToast(
            "success",
            `הסוכן תכנן ושיגר משימה (${res.job?.id || ""}) על ${res.job?.assigned_node_ids?.length || 0} עמדות`
          );
        }
        return res;
      } catch {
        pushToast("error", "שגיאת תקשורת בעת שיגור המטרה. בדוק את חיבור השרת ונסה שוב.");
        return { ok: false };
      }
    },
    [pushToast]
  );

  const resetLab = useCallback(async () => {
    try {
      const res = await apiJson<any>("/api/nodes/reset-lab", { method: "POST" });
      setReportModalOpen(false);
      await refreshState();
      pushToast("info", res.message_he || "המעבדה אופסה למצב הבסיס (6/3/1)");
    } catch {
      pushToast("error", "איפוס המעבדה נכשל. בדוק חיבור לשרת.");
    }
  }, [refreshState, pushToast]);

  const simulateUserReturn = useCallback(
    async (nodeId: string) => {
      try {
        const res = await apiJson<any>(`/api/nodes/${nodeId}/simulate/user-return`, { method: "POST" });
        pushToast(
          "warning",
          `משתמש חזר לעמדה ${nodeId} — העיבוד הופסק תוך ${Math.round(res.preemption_latency_ms || 0)}ms והמקטע הוחזר לתור.`
        );
        return res;
      } catch {
        pushToast("error", `הזרקת חזרת משתמש ב-${nodeId} נכשלה.`);
      }
    },
    [pushToast]
  );

  const simulateNodeOffline = useCallback(
    async (nodeId: string) => {
      try {
        const res = await apiJson<any>(`/api/nodes/${nodeId}/simulate/offline`, { method: "POST" });
        pushToast("error", `הוזרקה נפילת עמדה ב-${nodeId} — הסוכן מתכנן מחדש ומקצה מקטעים מחדש.`);
        return res;
      } catch {
        pushToast("error", `הזרקת נפילת עמדה ב-${nodeId} נכשלה.`);
      }
    },
    [pushToast]
  );

  const setNodePower = useCallback(
    async (nodeId: string, targetState: "sleep" | "wake" | "available", reason?: string) => {
      try {
        const res = await apiJson<any>(`/api/nodes/${nodeId}/power`, {
          method: "POST",
          body: JSON.stringify({
            target_state: targetState,
            reason:
              reason ||
              (targetState === "sleep" ? "העברה ידנית לשינה מלוח הבקרה" : "הערה ידנית מלוח הבקרה"),
          }),
        });
        if (!res.ok) {
          pushToast("error", res.reason_he || `מנוע המדיניות חסם את הפעולה על ${nodeId}`);
        } else {
          pushToast(
            "info",
            targetState === "sleep"
              ? `${nodeId} הועברה למצב שינה [סימולציה]`
              : `${nodeId} הוערה וזמינה לעיבוד`
          );
        }
        return res;
      } catch {
        pushToast("error", `שינוי מצב חשמל בעמדה ${nodeId} נכשל.`);
      }
    },
    [pushToast]
  );

  const setNodeAvailable = useCallback(
    async (nodeId: string) => {
      try {
        await apiJson<any>(`/api/nodes/${nodeId}/simulate/available`, { method: "POST" });
        pushToast("success", `העמדה ${nodeId} הוחזרה למצב זמין לעיבוד`);
      } catch {
        pushToast("error", `החזרת העמדה ${nodeId} לזמינות נכשלה.`);
      }
    },
    [pushToast]
  );

  const toggleKillSwitch = useCallback(
    async (active: boolean) => {
      try {
        const res = await apiJson<any>("/api/policy/kill-switch", {
          method: "POST",
          body: JSON.stringify({
            active,
            reason: active ? "הפעלת השבתת חירום מלוח הבקרה" : "שחרור השבתת חירום מלוח הבקרה",
          }),
        });
        pushToast(
          active ? "error" : "success",
          active
            ? `הופעלה השבתת חירום — בוטלו ${res.cancelled_jobs} משימות פעילות ונחסמו כל פעולות הסוכן.`
            : "השבתת החירום בוטלה — המערכת כשירה להפעלה."
        );
        return res;
      } catch {
        pushToast("error", "עדכון מתג השבתת החירום נכשל.");
      }
    },
    [pushToast]
  );

  const updatePolicySettings = useCallback(
    async (patch: {
      max_cluster_power_watts?: number;
      clear_power_cap?: boolean;
      tariff_ils_per_kwh?: number;
      max_cpu_percent?: number;
    }) => {
      try {
        const res = await apiJson<PolicySettings>("/api/policy/settings", {
          method: "PUT",
          body: JSON.stringify(patch),
        });
        setPolicy(res);
        if (patch.clear_power_cap) {
          pushToast("info", "מגבלת ההספק האשכולית הוסרה.");
        } else if (patch.max_cluster_power_watts) {
          pushToast(
            "warning",
            `הופעלה מגבלת הספק פתאומית של ${patch.max_cluster_power_watts}W — הסוכן מתכנן מחדש.`
          );
        } else if (patch.tariff_ils_per_kwh) {
          pushToast("info", `תעריף החשמל עודכן ל-₪${patch.tariff_ils_per_kwh.toFixed(2)} לקוט"ש.`);
        }
        return res;
      } catch {
        pushToast("error", "עדכון הגדרות המדיניות נכשל.");
      }
    },
    [pushToast]
  );

  const updateJobPriority = useCallback(
    async (jobId: string, priority: JobInfo["priority"]) => {
      try {
        await apiJson<any>(`/api/jobs/${jobId}/priority`, {
          method: "PATCH",
          body: JSON.stringify({ priority }),
        });
        pushToast("info", `עדיפות המשימה ${jobId} עודכנה.`);
      } catch {
        pushToast("error", `עדכון עדיפות למשימה ${jobId} נכשל.`);
      }
    },
    [pushToast]
  );

  const runBenchmark = useCallback(
    async (docCount = 500, deadlineSec = 90) => {
      try {
        const res = await apiJson<BenchmarkResponse>("/api/jobs/benchmark", {
          method: "POST",
          body: JSON.stringify({ doc_count: docCount, deadline_sec: deadlineSec }),
        });
        setLatestBenchmark(res);
        pushToast("success", "הושלמה השוואת 3 מצבים (ללא ניהול / חוקים קבועים / סוכן AI אוטונומי)");
        return res;
      } catch {
        pushToast("error", "הרצת השוואת 3 המצבים נכשלה.");
      }
    },
    [pushToast]
  );

  const openFinalReport = useCallback(
    async (jobId?: string) => {
      try {
        const url = jobId
          ? `/api/agent/report?job_id=${encodeURIComponent(jobId)}`
          : "/api/agent/report";
        const report = await apiJson<FinalEfficiencyReport>(url);
        setFinalReport(report);
        setReportModalOpen(true);
        return report;
      } catch {
        pushToast("error", "טעינת הדוח המסכם נכשלה.");
      }
    },
    [pushToast]
  );

  const fetchNodeDetail = useCallback(async (nodeId: string) => {
    return apiJson<NodeDetailResponse>(`/api/nodes/${nodeId}`);
  }, []);

  const simulateOrgScale = useCallback(async (params: Record<string, number>) => {
    return apiJson<OrgScaleSimulationResponse>("/api/energy/simulate", {
      method: "POST",
      body: JSON.stringify(params),
    });
  }, []);

  return {
    state: {
      connected,
      loading,
      error,
      deploymentTopology,
      topologyDisclosureHe,
      planner,
      policy,
      nodes,
      jobs,
      agentLogs,
      policyAudits,
      energySnapshots,
      latestBenchmark,
      finalReport,
      reportModalOpen,
      toasts,
    } satisfies ClusterState,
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
  };
}
