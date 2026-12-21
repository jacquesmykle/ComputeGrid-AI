# ComputeGrid AI — Two-Site Autonomous Compute & Energy Management

> *"Less Waste. More Compute."* / *"כשהארגון הולך לישון, כוח המחשוב שלו מתעורר."*

**ComputeGrid AI** is a 100% local, air-gap-ready autonomous compute and energy management platform organized as a **Master Control Plane + per-site Gateways + local-policy Endpoint Agents**. Every workstation enforces its own strict local policy before offering compute or shutting down:

1. **Protected (`מוגנות`):** Critical infrastructure (`WS-07`) and excluded organizational roles (`WS-08`, `MANAGER_ROLE`) are strictly **read-only** — never scheduled for compute, never locally shut down, and never included in schedule learning.
2. **Energy Saving (`חיסכון חשמל` — Weak PCs, e.g., `WS-05`, `WS-06`, `WS-09`):** Local privacy-preserving schedule learning + presence checks trigger a countdown warning and safe local simulated shutdown (`כבויה בהדמיה [סימולציה]`) after work hours. Weak endpoints never accept compute workloads.
3. **Compute Contribution (`עיבוד בלבד` — Capable PCs, e.g., `WS-01`..`WS-04`, `WS-10`):** When locally confirmed idle, capable workstations emit short-lived signed compute offers to their local **Site Gateway** and execute real local ONNX embeddings (`intfloat/multilingual-e5-small`, 384-dim vectors) with `<1s` local preemption (`״אני חוזר לעבוד״`) and durable per-document result storage.

---

## Architecture Highlights

- **Two-Site Hub-and-Spoke Topology:**
  - **Master Control Plane (`backend/app/`):** FastAPI + PostgreSQL 16 (or SQLite WAL in local dev) + Redis 7 outbox notifications + internal-only Prometheus `/metrics` + Caddy HTTPS (`TCP 443`, `80 -> 443`).
  - **Site Gateways (`site_gateway/`):** `SITE-A` (`אתר א׳`) and `SITE-B` (`אתר ב׳`) multiplex authenticated endpoint telemetry, offers, assignments, and high-priority cancellations over a single outbound WSS uplink (`/ws/gateway/{site_id}`), enforcing site membership and isolating internal endpoint networks.
  - **Endpoint Agents (`endpoint_agent/`):** Modular policy, hardware (cgroup v2 + host fallback, verified `0 GPU` in CPU labs), presence, privacy-preserving schedule learner (`Asia/Jerusalem` DST, 15-min coarse buckets), OS-user-scoped local reclaim IPC (`״אני חוזר לעבוד״`), safe `SimulatedPowerProvider` (physical shutdown/sleep hard-disabled in Docker/ESXi lab/dev/CI), and real ONNX `LocalEmbeddingWorker`.
- **RBAC & Security (`AUTH_MODE=enforced`):**
  - Hebrew RTL Login Screen supporting `viewer`, `operator`, and `admin` roles with no unrestricted role switcher, plus separate `gateway` and `endpoint` machine tokens / mTLS identities.
  - Latched Emergency Stop persists across restarts and requires **fresh administrator re-authentication** to release.
- **Repaired Financial & Accounting Engine (v2):**
  - Persistent interval-locked energy accounting (survives restarts; tariff changes apply prospectively only; outages lower `coverage_pct` rather than inventing savings).
  - Strict versioned `/api/energy/simulate` API separating weak-PC shutdown savings, strong-PC incremental compute electricity, infrastructure overhead, offered vs. useful core-hours, and negative net-electricity explanations.

---

## Quick Start (Local Windows Dev Lab)

### 1. Setup Virtual Environment & Offline Bundle
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt -r endpoint_agent\requirements.txt -r site_gateway\requirements.txt
.\.venv\Scripts\python.exe scripts\prepare_offline_bundle.py
```

### 2. Launch Local Two-Site Demo (`two_site_demo`)
Starts Master (`:8000`) + Site A Gateway (`:8101`) + Site B Gateway (`:8102`) + 10 site-scoped agents (`WS-01`..`WS-10`):
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_native_lab.ps1 -Topology two_site_demo -AuthMode enforced
```
Open **`http://127.0.0.1:8000`** and sign in with the printed ephemeral credentials (or credentials configured in your environment).
*(Legacy single-host mode remains available with default `-Topology local_native`.)*

### 3. Stop Local Lab Cleanly
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\stop_native_lab.ps1
```

### 4. Run Automated Checks & Tests
```powershell
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m bandit -c pyproject.toml -r backend/app endpoint_agent site_gateway data scripts -ll
```

---

## Deployment Targets (VMware ESXi)

1. **Single-Host Two-Site Demo (`docker-compose.two-site-demo.yml`):** Full local/single-host Docker Compose demo with PostgreSQL 16, Redis 7, internal Prometheus, Caddy HTTPS, and isolated `site_a_net` / `site_b_net` internal Docker networks.
2. **Production 3-VM ESXi Target (`DEPLOY_ESXI_GUIDE.md`):**
   - **Master VM (`192.168.2.210`):** `docker-compose.master.yml` preserving `https://192-168-2-210.sslip.io/`, Caddy TLS certs (`cg_caddy_data`), SQLite backup (`cg_sqlite_data`), and host Ollama (`qwen2.5:7b`).
   - **Clean Site A VM (`cg-site-a`):** Clean Ubuntu 24.04 VM running `docker-compose.site.yml --profile site-a` (Gateway + `WS-01`, `WS-02`, `WS-05`, `WS-07`, `WS-09`).
   - **Clean Site B VM (`cg-site-b`):** Clean Ubuntu 24.04 VM running `docker-compose.site.yml --profile site-b` (Gateway + `WS-03`, `WS-04`, `WS-06`, `WS-08`, `WS-10`).
3. **Air-Gapped Bundle Packaging:**
   ```powershell
   .\.venv\Scripts\python.exe scripts\prepare_offline_bundle.py --verify-offline-only
   .\.venv\Scripts\python.exe scripts\package_esxi_bundle.py
   ```
   Emits `dist/computegrid_esxi_bundle.tar.gz` and `dist/SHA256SUMS.txt` with zero secrets, zero DB files, and zero external CDN links.
