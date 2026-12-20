# ComputeGrid AI — Autonomous Compute & Energy Management

> *"Less Waste. More Compute."* / *"כשהארגון הולך לישון, כוח המחשוב שלו מתעורר."*

**ComputeGrid AI** is a 100% local, air-gap-ready autonomous compute and energy management platform. It monitors heterogeneous organizational workstations in real time and balances three policy-governed states:

1. **Compute (`מבצעת עיבוד` — Blue `#3B82F6`):** Pools idle workstations into a distributed CPU/GPU cluster running real local ONNX multilingual embeddings (`intfloat/multilingual-e5-small`) on synthetic Hebrew enterprise documents.
2. **Energy Saving (`מצב שינה [סימולציה]` — Gray `#64748B`):** Transitions unneeded or energy-inefficient idle workstations into low-power sleep states (transparently labeled `[סימולציה]` in virtual labs, with opt-in `ALLOW_REAL_OS_SLEEP=true` for designated standalone VMs/PCs).
3. **User & Operational Priority (`בשימוש משתמש` — Orange `#F59E0B`):** Preempts running compute in **<1 second** with zero data loss whenever a user returns, while permanently protecting critical infrastructure endpoints (`WS-07`).

---

## Architecture Highlights

- **Deterministic Operational Control Plane (`backend/app/engines/`):** Telemetry, chunk scheduling, `<1s` cooperative preemption, heartbeat failure recovery, power/cost accounting (`₪0.62/kWh`), Global Kill Switch (`השבתת חירום`), and immutable `PolicyAudit` logging are 100% deterministic code.
- **Strategic AI Orchestrator (`backend/app/agent_orchestrator/`):** Connects to local **Ollama** (`http://127.0.0.1:11434`, `qwen2.5:7b`, configurable to `qwen2.5:14b` or `3b`) via structured tool calling, with an automatic resilient deterministic Hebrew fallback (`[מצב תכנון מקומי גיבוי]`) so tests and live demos never stall.
- **Real Local ONNX Workers (`endpoint_agent/`):** Uses `fastembed` (`intfloat/multilingual-e5-small`, 384-dim normalized vectors) in 2-document micro-batches with `threading.Event` preemption checks and real `psutil` telemetry.
- **Hebrew (RTL) Enterprise Dashboard (`frontend/` → `backend/static/`):** React + TypeScript + Tailwind CSS + Recharts + self-hosted `@fontsource/heebo` with **zero external CDN requests** (served on `http://localhost:8000` in local dev, and over **HTTPS `TCP 443` + `wss://`** via Caddy on ESXi).

---

## Quick Start (Local Windows Dev Lab)

### 1. Setup Virtual Environment & Offline Bundle
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt -r endpoint_agent\requirements.txt
.\.venv\Scripts\python.exe scripts\prepare_offline_bundle.py
```

### 2. Launch Control Plane + 10 Local Workers (`WS-01`..`WS-10`)
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_native_lab.ps1
```
Open **`http://localhost:8000`** in your browser.

### 3. Stop Local Lab Cleanly
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\stop_native_lab.ps1
```

### 4. Run Automated Tests
```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

---

## Packaging & Deploying to VMware ESXi (`Mador430-ESX-lab`)

1. Build the single-file air-gapped transfer archive (`dist/computegrid_esxi_bundle.tar.gz`, ~131 MB including pre-cached ONNX weights, 500 synthetic Hebrew docs, and built frontend):
   ```powershell
   .\.venv\Scripts\python.exe scripts\package_esxi_bundle.py
   ```
2. Follow [DEPLOY_ESXI_GUIDE.md](DEPLOY_ESXI_GUIDE.md) for:
   - **Topology A (15-Min Fast-Start):** Single Ubuntu 24.04 VM (`16 vCPU`, `48 GB RAM`) running Docker Compose (`cg-proxy` Caddy HTTPS on `TCP 443` + `cg-backend` + 10 isolated worker containers) + host Ollama (`qwen2.5:7b`), accessible at `https://192-168-2-210.sslip.io` / `https://192.168.2.210.nip.io`, with automated GHCR CI/CD via `.github/workflows/pr-checks.yml` & `.github/workflows/deploy.yml` (`docker-compose.prod.yml`).
   - **Topology B (Multi-VM Showcase):** Separate `cg-controller` VM + 8–10 cloned Ubuntu 24.04 endpoint VMs configured via `scripts/install_endpoint_vm.sh`.

---

## Credibility & Privacy Safeguards

- **Real Local Inference Only:** Every processed document produces genuine 384-dim ONNX embeddings (`intfloat/multilingual-e5-small`).
- **Air-Gapped & Private:** Zero cloud LLM calls, zero external font/CSS/JS CDNs, synthetic Hebrew documents only (`synthetic: true`), whitelisted task types only (`rag_embeddings`, `doc_classification`).
- **Honest Lab Disclosures:** Virtual sleep modes are explicitly labeled `מצב שינה [סימולציה]`, single-host container/process topologies display an explicit CPU-core disclosure banner, and the Enterprise Scale Simulator (`20,000` endpoints → `14.4M` core-hours/month) clearly flags theoretical upper-bound assumptions.
