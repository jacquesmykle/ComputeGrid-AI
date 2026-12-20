# ComputeGrid AI — Complete System, Server & Data Guide

This document explains **what you see on the website**, **what is actually running on the server**, **where every number and piece of information comes from**, and **what is real execution vs. lab modeling/simulation**.

---

## 1. What ComputeGrid AI Is & How You Access It

**ComputeGrid AI** is a 100% local, air-gap-ready autonomous compute and energy management platform. It continuously evaluates organizational workstations and balances three policy-governed states:

1. **Compute (`בעיבוד` — Blue):** Pools idle workstations into a distributed cluster running **real local AI inference** (multilingual Hebrew RAG vector embeddings).
2. **Energy Saving (`בשינה [סימולציה]` — Gray):** Transitions unneeded or energy-inefficient idle workstations into low-power sleep states to reduce electricity waste.
3. **User & Operational Priority (`בשימוש` — Amber):** Immediately yields resources (`< 1 second`) with zero lost work whenever a user returns, while permanently protecting critical infrastructure workstations (`WS-07`).

### Live URLs & Network Access
- **Primary HTTPS URL:** `https://192-168-2-210.sslip.io`
- **Alternate HTTPS URL:** `https://192.168.2.210.nip.io` (and `https://192.168.2.210`)
- **Why it works without VPN on office Ethernet, and requires VPN externally:** `192-168-2-210.sslip.io` is a DNS alias pointing to the **private RFC 1918 IP `192.168.2.210`**. It is **not exposed to the public internet**. Devices on the `192.168.2.0/24` office/lab LAN reach it directly; remote devices must connect through the organization's **FortiClient IPsec VPN**.
- **HTTPS Certificates:** Because `192.168.2.210` is a private IP unreachable from public Certificate Authorities, Caddy uses its built-in air-gap-safe Local Root CA (`tls internal`, persisted in Docker volume `cg_caddy_data`). Importing Caddy's exported public root cert (`computegrid-root-ca.crt`) once on a presenter laptop removes all browser warnings.

---

## 2. What Is Running on the Server (`192.168.2.201` → `192.168.2.210`)

```mermaid
flowchart TB
    USER["Browser / Presenter Laptop<br/>https://192-168-2-210.sslip.io"] -->|"HTTPS TCP 443 + wss://<br/>(HTTP 80 -> 308 HTTPS)"| PROXY["cg-proxy (Caddy v2)<br/>TLS 1.3 + Security Headers<br/>Volume: cg_caddy_data"]

    subgraph ESXI["VMware ESXi Host (192.168.2.201 · 20C/40T · 128 GB RAM)"]
        subgraph VM["Ubuntu 24.04 LTS VM: cg-lab-allinone (192.168.2.210 · 16 vCPU · 48 GB RAM · 120 GB SSD)"]
            PROXY -->|"Internal Docker Bridge<br/>http://backend:8000"| BE["cg-backend (FastAPI + Uvicorn · non-root uid 10001)<br/>Serves React RTL UI + REST API + WebSocket Hub<br/>Engines: Policy · Compute · Energy · Benchmark · AI Orchestrator"]
            BE <-->|"SQLite WAL"| DB[("Volume: cg_sqlite_data<br/>/app/db/computegrid.db")]
            BE -->|"Docker Bridge -> Host :11434<br/>(Blocked on ens160 by UFW)"| OLLAMA["Host Ollama Service<br/>Local LLM: qwen2.5:7b (4.7 GB)<br/>Zero Cloud Calls"]
            BE <-->|"Internal WebSocket /ws/agent/{id}<br/>+ HTTP Heartbeat/Results"| WORKERS["10 Isolated Worker Containers<br/>cg-ws-01 .. cg-ws-10 (non-root uid 10001)<br/>fastembed ONNX (intfloat/multilingual-e5-small)"]
            WORKERS -.->|"Read-Only Mount"| CACHE[("./models_cache<br/>Pre-cached ONNX Weights")]
            RUNNER["systemd: cg-esxi-lab-210<br/>GitHub Actions Self-Hosted Runner<br/>Outbound HTTPS Only -> Pulls GHCR Images"] -.->|"Auto-Deploys on Green main CI"| BE
        end
    end
```

### Exact Breakdown of Server Components

| Layer | Name / Location | Role |
| :--- | :--- | :--- |
| **Hypervisor** | `192.168.2.201` (VMware ESXi 7.0.3) | Bare-metal server hosting VM `cg-lab-allinone` (`VMID=46`) plus clean rollback snapshot `pre-demo-golden-https`. |
| **Guest OS** | `192.168.2.210` (Ubuntu Server 24.04 LTS) | `16 vCPU`, `48 GB RAM`, `120 GB Thin SSD`, UFW firewall active (`443/tcp`, `80/tcp`, `22/tcp` allowed; `8000/tcp` and external `11434/tcp` blocked). |
| **Local LLM** | Host `ollama.service` (`:11434`) | Runs **`qwen2.5:7b`** locally on CPU for Hebrew natural-language goal planning and structured tool calling. Kept warm in RAM; never sends data to external clouds. |
| **Reverse Proxy** | Container `cg-proxy` (`caddy:2.8-alpine`) | Terminates TLS 1.3 on `TCP 443`, redirects `TCP 80 → 443`, upgrades `/ws` to `wss://`, and forwards traffic to `cg-backend:8000`. |
| **Control Plane** | Container `cg-backend` (`ghcr.io/jacquesmykle/computegrid-backend`) | Non-root (`uid=10001`) Python 3.12 FastAPI app serving the compiled React RTL UI (`backend/static/`), REST API, WebSocket hub, deterministic engines, and AI Orchestrator. Bound only to `127.0.0.1:8000`. |
| **10 AI Workers** | Containers `cg-ws-01` .. `cg-ws-10` (`ghcr.io/jacquesmykle/computegrid-agent`) | 10 non-root (`uid=10001`) isolated Docker containers with per-node CPU/RAM limits running `endpoint_agent/agent.py` + `fastembed` ONNX (`intfloat/multilingual-e5-small`). |
| **Database** | Docker volume `cg_sqlite_data` (`/app/db/computegrid.db`) | Persistent SQLite database (WAL mode) storing `nodes`, `jobs`, `chunks`, `agent_logs`, `policy_audits`, `energy_snapshots`, `benchmark_runs`, and `system_policy_state`. |
| **CI/CD Runner** | `systemd` service `cg-esxi-lab-210` | GitHub Actions self-hosted runner connecting outbound-only over HTTPS (`443`) to GitHub. Automatically deploys pre-built GHCR images (`docker-compose.prod.yml`) whenever `CI Checks` passes on `main`. |

---

## 3. What Is 100% Real vs. What Is Modeled / Simulated

ComputeGrid AI is built for **strict transparency** — real compute and orchestration are never faked, and virtual lab approximations are explicitly labeled in the UI and reports.

| Aspect | Real or Simulated? | Exact Explanation & Source |
| :--- | :--- | :--- |
| **AI Embeddings Compute (`500` Hebrew Docs)** | **100% REAL** | Every document in every chunk is genuinely tokenized and embedded into a **384-dimensional normalized float32 vector** by `fastembed` / ONNX Runtime (`intfloat/multilingual-e5-small`) inside `cg-ws-01`–`cg-ws-10`. Progress bars only advance when workers return real computed vector metadata. |
| **AI Strategic Orchestrator** | **100% REAL** | Connects to local **Ollama (`qwen2.5:7b`)** via native JSON tool calling (`get_cluster_state`, `estimate_plan`, `start_compute_job`, `set_node_power_state`, `reallocate_job`, `generate_efficiency_report`). If Ollama is unreachable, a deterministic Hebrew fallback planner (`[מצב תכנון מקומי גיבוי]`) takes over automatically. |
| **Distributed Scheduling & `<1s` Preemption** | **100% REAL** | `compute_engine.py` splits 500 docs into 34 chunks (15 docs/chunk), pushes them over live WebSockets to workers, and checks a `threading.Event` every 2-document micro-batch. Triggering "User Returned" genuinely interrupts inference in ~**8–50 ms**, preserves finished micro-batches, and requeues remaining docs to another worker with zero lost chunks. |
| **Policy Enforcement & Kill Switch** | **100% REAL (Deterministic)** | `policy_engine.py` deterministically gates every mutating action, blocks sleep/load on critical `WS-07`, enforces user priority and power caps, cancels jobs on Kill Switch, and writes immutable `policy_audits` rows to SQLite. |
| **The 10 Workstations (`WS-01`–`WS-10`)** | **Containerized Lab Topology (Modeled Hardware Profiles)** | Defined in `config/lab_nodes.json` and run as 10 isolated Docker containers on one physical ESXi VM (Topology A). This proves real distributed scheduling, preemption, and orchestration — it does **not** multiply physical host CPU cores (explicitly disclosed in the UI footer & reports). GPU badges on `WS-01`/`WS-04` are modeled profiles while real ONNX runs on CPU. |
| **Power Wattage (`W`), Energy (`Wh`) & Cost (`₪`)** | **Modeled from Live State & CPU Load** | Because virtual containers lack physical wall power meters, `energy_engine.py` calculates live wattage every 2 seconds from each node's real state and `psutil`/profile CPU utilization: `idle_watts + (load_watts - idle_watts) × (cpu% / 100)`, `sleep_watts` (`3–5 W`), `offline = 0 W`, priced at Israel's default tariff **`₪0.62 / kWh`** (editable in UI). |
| **Sleep / Wake States (`[סימולציה]`)** | **Simulated by Default (Opt-In Real OS Sleep)** | Virtual workers transition into simulated sleep (`power_mode_simulated: true`, explicitly labeled `[סימולציה]`) rather than suspending the Ubuntu ESXi host. An opt-in flag (`ALLOW_REAL_OS_SLEEP=true`) supports real `systemctl suspend` on designated standalone VMs/PCs. |
| **500 Hebrew Enterprise Documents** | **Synthetic Fixture Dataset** | Generated deterministically by `data/generate_dataset.py` into `data/synthetic_docs.json` (`synthetic: true`) across 6 organizational domains (InfoSec, Ops/Logistics, Engineering, HR, Procurement, IT Runbooks). Contains **zero real or confidential organizational data**. |
| **Enterprise Scale Simulator (`14.4M` core-hrs/mo)** | **Mathematical Projection** | Calculated by `POST /api/energy/simulate` from interactive sliders (default: `20,000` PCs × `60%` idle × `4` free cores × `10 h/day` × `30 days` = **`14.4M` CPU core-hours/month**). Explicitly displays a theoretical upper-bound disclaimer. |

---

## 4. What You See on Every Screen (and Where the Data Comes From)

All five screens hydrate once from `GET /api/state` and update continuously in real time over `wss://192-168-2-210.sslip.io/ws` (every 2 seconds for telemetry snapshots, and instantaneously on job, node, policy, or AI decision events).

### Top Navigation Bar (Shared Across All Screens)
- **`ComputeGrid` Brand & 5 Tabs:** `סקירה` (`1`), `עמדות` (`2`), `משימות` (`3`), `אנרגיה` (`4`), `יומן החלטות` (`5`).
- **`מחובר` (Green Dot):** Live state of the browser's `wss://` WebSocket connection.
- **`סימולציה` (Demo Controls Dialog):** Houses the 6 one-click judge/demo actions:
  1. `איפוס סביבת ההדגמה לבסיס (6/3/1)` → `POST /api/nodes/reset-lab`
  2. `הדמיית חזרת משתמש` → `POST /api/nodes/{id}/simulate/user-return`
  3. `הדמיית תקלה בעמדה` → `POST /api/nodes/{id}/simulate/offline`
  4. `הגבלת הספק פתאומית ל־320 W` / Remove Cap → `PUT /api/policy/settings`
  5. `השוואת שלושה מצבי הפעלה` → `POST /api/jobs/benchmark`
  6. `הצגת דוח יעילות מסכם` → `GET /api/agent/report`
- **Light / Dark Graphite Toggle:** Switches between the default Light theme and Graphite Dark theme (`localStorage`, zero server impact).
- **`עצירת חירום` (Emergency Stop / Kill Switch):** Safeguarded by a confirmation modal (`POST /api/policy/kill-switch`). Immediately halts all running compute, returns active workers to safe idle, blocks new AI actions, and logs a critical audit event.

---

### Screen 1 — `סקירה` (Cluster Overview)
Designed so an operator sees **power efficiency**, **available capacity**, **recent work**, and **latest AI decisions** at a glance:

1. **Header & `+ משימה חדשה` Button:**
   - Displays current topology (`סביבת Docker מקומית`) and exact clock time of the latest live telemetry snapshot.
   - Clicking **`+ משימה חדשה`** opens the Hebrew Natural-Language Goal modal (`POST /api/agent/goal`) with a 1-click 500-document demo preset, SLA target (default `90s`), and active local planner indicator (`Ollama · qwen2.5:7b`).
2. **Conditional Active Job Bar (Visible Only While Running):**
   - Appears cleanly above the grid while a job has `status === "running"`, showing live progress %, `completed / 500` docs, real measured `docs/s`, ETA, and assigned nodes.
3. **`הספק האשכול` (Cluster Power — Primary Chart Panel):**
   - **Data Source:** `energy_snapshots` table (recorded every 2 seconds by `energy_engine.py`).
   - **What It Shows:** Live actual cluster wattage (`W`, solid blue line + soft fill) vs. unmanaged baseline wattage (dashed gray line — what the 10 PCs would draw if left awake without ComputeGrid sleep management), plus exact percentage reduction (`% פחות מהספק הבסיס`).
4. **`מצב העמדות` (Workstations Capacity Panel):**
   - **Data Source:** `nodes` table updated via 2-second worker heartbeats.
   - **What It Shows:** Connected ratio (`10 / 10`), 10 color-coded status segments (Blue = processing, Green = available, Amber = user active, Gray = sleep, Red = offline), exact counts per state, and currently free CPU cores + available GPU profiles.
5. **`משימות אחרונות` (Recent Jobs Table):**
   - **Data Source:** Latest 4 rows from the `jobs` table. Clicking any row opens `פרטי משימה` (original Hebrew goal, chunk count, throughput, energy, disruptions handled, participating nodes, and full Efficiency Report trigger).
6. **`החלטות אחרונות` (Recent Decisions Timeline):**
   - **Data Source:** Latest 3 rows from `agent_logs`, summarized into crisp Hebrew headlines + outcomes with timestamps. Clicking any entry jumps straight to that exact decision in `יומן החלטות`.

---

### Screen 2 — `עמדות` (Workstations)
Full real-time inventory of all 10 heterogeneous endpoints (configured in `config/lab_nodes.json`), defaulting to an aligned sortable table (with search, status filter pills, and optional Card Grid view):

| Node ID | Hebrew Name | Baseline (`6/3/1`) | Specs (`vCPU / RAM / GPU`) | Wattage (`Idle / Load / Sleep`) | Efficiency Role |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`WS-01`** | עמדת הנדסה 01 | `available` (Green) | `8C / 32 GB` · Sim RTX A2000 | `38W / 135W / 4W` | High throughput |
| **`WS-02`** | עמדת פיתוח 02 | `available` (Green) | `8C / 16 GB` | `30W / 85W / 3W` | Best CPU `docs/Wh` |
| **`WS-03`** | עמדת אנליזה 03 | `available` (Green) | `6C / 16 GB` | `32W / 90W / 3W` | High efficiency |
| **`WS-04`** | עמדת מחקר 04 | `available` (Green) | `8C / 32 GB` · Sim RTX 3060 | `45W / 165W / 5W` | High throughput |
| **`WS-05`** | עמדת משרד 05 | `available` (Green) | `4C / 8 GB` | `35W / 95W / 4W` | Medium efficiency |
| **`WS-06`** | עמדת ארכיון 06 | `available` (Green) | `4C / 8 GB` | `48W / 120W / 5W` | Legacy inefficient PC (first to sleep!) |
| **`WS-07`** | עמדת שו"ב 07 (**קריטית**) | `user_active` (Amber) | `8C / 32 GB` | `40W / 110W / 4W` | **Protected (`is_critical=true`)** — Policy Engine blocks sleep & compute |
| **`WS-08`** | עמדת כספים 08 | `user_active` (Amber) | `4C / 16 GB` | `32W / 85W / 3W` | User active — zero compute intrusion |
| **`WS-09`** | עמדת משאבי אנוש 09 | `user_active` (Amber) | `4C / 8 GB` | `30W / 80W / 3W` | User active — zero compute intrusion |
| **`WS-10`** | עמדת גיבוי 10 | `sleep` (Gray `[סימולציה]`) | `8C / 16 GB` | `28W / 82W / 3W` | High efficiency reserve — autonomously woken by AI if SLA is at risk |

Clicking any workstation opens its **Detail Modal** (`GET /api/nodes/{id}`), showing live telemetry, direct per-node demo controls (`חזרת משתמש`, `העבר לשינה / הער`, `החזר לזמינות`, `הדמיית תקלה`), and expandable recent processed chunks & policy audit history.

---

### Screen 3 — `משימות` (Jobs & 3-Mode Benchmark)
1. **Active Work vs. Job History:** Running jobs appear at the top with a live progress bar and priority control (`PATCH /api/jobs/{id}/priority`); completed jobs appear in `היסטוריית משימות` with exact docs, throughput (`docs/s`), energy (`Wh`), finish time, and a **`דוח`** button opening the executive **`דוח יעילות מסכם`** modal (with JSON download and Print export).
2. **`השוואת מצבי הפעלה` (3-Mode Benchmark):** Compares the same 500-document workload across three strategies (`benchmark_engine.py`, anchored in real measured worker throughput & preemption latency):
   - **ללא ניהול (Unmanaged):** Single machine computes while idle machines stay awake wasting power.
   - **אוטומציה קבועה (Rule-Based):** Naive static distribution across all idle PCs (including inefficient `WS-06`), without dynamic SLA replanning or proactive power shedding.
   - **סוכן AI אוטונומי (ComputeGrid AI):** Picks highest `docs/Wh` workstations, sleeps inefficient nodes, preempts in `<1s`, replans autonomously (`0` human interventions), and sleeps idle nodes upon completion.

---

### Screen 4 — `אנרגיה` (Energy, Efficiency & Enterprise Simulator)
1. **Cluster Power Chart + `השהיית גרף` (Pause/Resume) + `תעריף חשמל`:** Live actual vs. baseline wattage with optional `320 W` Power Cap reference line and configurable electricity rate (`₪0.62/kWh` default, persisted in `system_policy_state`).
2. **`חיסכון מצטבר` (Cumulative Savings Card):** Displays cumulative saved `Wh`, live wattage delta (`W`), unmanaged baseline (`W`), active tariff (`₪/kWh`), and cumulative savings (`₪`) computed from `energy_snapshots`.
3. **`יעילות לפי עמדה` (Efficiency Ranking):** Ranks all 10 workstations descending by **`docs/Wh`** (documents embedded per watt-hour) — visually proving why the AI Orchestrator prefers `WS-10` (`492`) and `WS-02` (`487`) over legacy `WS-06` (`135`).
4. **`סימולטור הרחבה ארגונית` (Enterprise Scale Simulator):** Interactive sliders calling `POST /api/energy/simulate` to project monthly free CPU core-hours (`14.4M` at default `20,000` endpoints) and annual `kWh` & `₪` savings, with a mandatory theoretical-estimate disclaimer.

---

### Screen 5 — `יומן החלטות` (Decisions & Policy Audit)
A Master-Detail observability console (`agent_logs` + `policy_audits`) split into two switchable views:
1. **`החלטות הסוכן` (AI Agent Decisions):** Every strategic action taken by the AI Orchestrator (`GOAL_SUBMITTED`, `PLAN_CREATED`, `ENERGY_OPTIMIZATION`, `REPLAN_EXECUTED`, `POWER_CAP_CHANGED`, `JOB_COMPLETED`, `KILL_SWITCH`) with a human-readable Hebrew reading pane (**מה קרה** / **שיקולים** / **החלטה ותוצאה**) plus expandable **`פרטים טכניים`** showing the verbatim JSON event, tool name, arguments, and planner mode.
2. **`ביקורת מדיניות` (Immutable Policy Audit Log):** Every single deterministic `approved` (`אושר`) and `blocked` (`נחסם`) verdict from `policy_engine.py` — for example, attempting to sleep critical `WS-07` writes an immutable `CRITICAL_NODE_PROTECTED` audit row here.

---

## 5. End-to-End Flow When You Submit a Goal

```mermaid
sequenceDiagram
    participant UI as Hebrew RTL Dashboard
    participant API as FastAPI (cg-backend)
    participant AI as AI Orchestrator + Ollama (qwen2.5:7b)
    participant POL as Deterministic Policy Engine
    participant CMP as Compute Engine + SQLite WAL
    participant W as ONNX Workers (WS-01..WS-10)

    UI->>API: POST /api/agent/goal ("עבד 500 מסמכים...")
    API->>AI: Inspect live cluster & docs/Wh efficiency
    AI->>POL: Validate start_job & sleep inefficient WS-06
    POL-->>AI: Approved (immutable PolicyAudit logged)
    AI->>CMP: Create job (34 chunks x 15 docs) & dispatch
    CMP->>W: Push ASSIGN_CHUNK via WebSocket /ws/agent/{id}
    W->>W: Run real fastembed ONNX (384-dim embeddings, 2-doc micro-batches)
    W-->>CMP: POST chunk results + measured ms & vector norm
    CMP-->>UI: Broadcast live job_updated, node_updated, energy_snapshot over wss://
    Note over UI,W: Mid-flight "User Returned" -> PREEMPT_CHUNK (<50ms) -> AI wakes WS-10 & replans
    CMP->>AI: JOB_COMPLETED (500/500)
    AI->>POL: Sleep idle non-critical nodes (WS-07 stays protected)
    AI-->>UI: Broadcast Final Efficiency Report Modal
```

---

## 6. Quick Q&A Cheat Sheet (Common Questions About the Site)

- **"Is this dummy data?"**
  No. The AI embeddings (`384`-dim ONNX vectors on 500 Hebrew documents), Ollama `qwen2.5:7b` planning, distributed chunk scheduling, `<1s` preemption (`~9 ms` measured), Policy Engine blocks, SQLite persistence, and live WebSocket telemetry are **100% real**. Only the workstation hardware/wattage profiles, virtual sleep states (`[סימולציה]`), synthetic Hebrew document text, and 20,000-PC enterprise projection are modeled for a safe single-VM lab.
- **"Why does it say `מצב שינה [סימולציה]`?"**
  Because the 10 endpoints run as Docker containers inside one ESXi VM — putting the host VM to sleep would shut down the entire lab. The `[סימולציה]` label guarantees complete honesty while supporting real OS suspend (`ALLOW_REAL_OS_SLEEP=true`) on standalone machines.
- **"Does any data leave our network to OpenAI / Google / external CDNs?"**
  **Zero.** Both the LLM (`Ollama qwen2.5:7b`) and embedding model (`intfloat/multilingual-e5-small`) run 100% locally on `192.168.2.210`. All fonts (`Heebo`), scripts, and styles are self-hosted (`0` external CDN requests verified in CI and browser QA).
- **"Why did `WS-07` refuse to go to sleep?"**
  `WS-07` (`עמדת שו"ב 07`) is marked `is_critical: true`. Even if an AI agent or operator attempts to sleep it or dispatch compute to it, the deterministic **Policy Engine** hard-blocks the action (`CRITICAL_NODE_PROTECTED`) and records it in `ביקורת מדיניות`.
- **"How do updates get to the live server?"**
  Pushing to `main` on GitHub automatically runs **CI Checks** (Ruff, Bandit, `pip-audit`, `pytest`, ESLint, `npm audit`, Vite build, Trivy security scan). Only when all checks pass green does **Build, Push & Deploy** publish fresh GHCR images and automatically deploy them onto `192.168.2.210` via the self-hosted runner (`cg-esxi-lab-210`).
