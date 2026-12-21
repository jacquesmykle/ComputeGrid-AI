# ComputeGrid AI — System Architecture, Policy & Transparency Guide

This document explains the **two-site hub-and-spoke architecture**, **endpoint-first local policy enforcement**, **RBAC & safety guarantees**, and **what is real execution vs. lab modeling/simulation**.

---

## 1. Two-Site Architecture Overview

```mermaid
flowchart TB
    USER["Operator / Admin Browser<br/>https://192-168-2-210.sslip.io<br/>Hebrew RTL Login (AUTH_MODE=enforced)"] -->|"HTTPS 443 + wss:///ws"| PROXY["cg-proxy (Caddy v2)<br/>TLS 1.3 · Blocks external /metrics<br/>Preserved Volume: cg_caddy_data"]

    subgraph MASTER_VM["VM 1: Master Server (192.168.2.210 · Ubuntu 24.04)"]
        PROXY --> BE["cg-backend (FastAPI Master)<br/>Scheduler · Policy · Compute · Energy v2 · Auth RBAC · Outbox"]
        BE <--> PG[("cg-postgres (PostgreSQL 16)<br/>Migrations · DocumentResult · EnergyInterval")]
        BE <--> REDIS[("cg-redis (Redis 7)<br/>Dispatch Stream")]
        BE --> OLLAMA["Host Ollama :11434 (qwen2.5:7b)<br/>Deterministic Hebrew Fallback"]
        PROM["cg-prometheus (127.0.0.1:9090)<br/>Internal /metrics scrape"] --> BE
    end

    subgraph SITE_A_VM["VM 2: Clean cg-site-a (192.168.2.211 · Ubuntu 24.04 · 8 vCPU / 16 GiB)"]
        GWA["cg-gateway-SITE-A (:8101)<br/>Multiplexed WSS Uplink + Offer Cache"] -->|"Outbound WSS 443<br/>/ws/gateway/SITE-A"| PROXY
        A_AGENTS["Isolated site_local_net (internal)<br/>WS-01, WS-02 (compute_only)<br/>WS-05, WS-09 (energy_only)<br/>WS-07 (protected · critical)"] <--> GWA
    end

    subgraph SITE_B_VM["VM 3: Clean cg-site-b (192.168.2.212 · Ubuntu 24.04 · 8 vCPU / 16 GiB)"]
        GWB["cg-gateway-SITE-B (:8102)<br/>Multiplexed WSS Uplink + Offer Cache"] -->|"Outbound WSS 443<br/>/ws/gateway/SITE-B"| PROXY
        B_AGENTS["Isolated site_local_net (internal)<br/>WS-03, WS-04, WS-10 (compute_only)<br/>WS-06 (energy_only)<br/>WS-08 (protected · MANAGER_ROLE)"] <--> GWB
    end
```

### Strict Two-Site Inventory (`config/two_site_inventory.json`)

| Site | Node ID | Policy Group | Hardware Class | Initial State | Protection / Role |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **אתר א׳ (`SITE-A`)** | `WS-01`, `WS-02` | `compute_only` | `capable` | `available` | Active compute donors (offer-gated) |
| **אתר א׳ (`SITE-A`)** | `WS-05`, `WS-09` | `energy_only` | `weak` | `available` / `user_active` | Weak PCs — local evening shutdown only; never compute |
| **אתר א׳ (`SITE-A`)** | `WS-07` | `protected` | `capable` | `user_active` | **Protected (`is_critical=true`)** — strictly read-only |
| **אתר ב׳ (`SITE-B`)** | `WS-03`, `WS-04`, `WS-10` | `compute_only` | `capable` | `available` / reserve | Capable compute donors (offer-gated) |
| **אתר ב׳ (`SITE-B`)** | `WS-06` | `energy_only` | `weak` | `available` | Weak PC — local evening shutdown only; never compute |
| **אתר ב׳ (`SITE-B`)** | `WS-08` | `protected` | `weak` | `user_active` | **Protected (`MANAGER_ROLE`, `is_critical=false`)** — strictly read-only |

---

## 2. Core Engineering & Safety Invariants

1. **Endpoint-First Local Policy:** Every endpoint agent independently resolves `policy_group`, `hardware_class`, live presence, local user overrides (`״אני חוזר לעבוד״`), thermal/RAM/CPU vetoes, and privacy-preserving 15-minute bucket schedule forecasts — even when Master and Gateway are completely unreachable.
2. **Offer-Driven Compute Only:** In gateway topologies (`two_site_demo`, `esxi_two_site`), Master never dispatches work to a node without a fresh, unexpired `ComputeOffer` from a `compute_only` capable workstation. Remote power commands (`sleep`/`shutdown`) from Master or AI Orchestrator are rejected (`REMOTE_POWER_CONTROL_DISABLED`).
3. **Physical Power Safety:** Both `ALLOW_REAL_OS_SHUTDOWN` and `ALLOW_REAL_OS_SLEEP` are hard-disabled (`false`) in Docker, ESXi lab VMs, local dev, and CI. All local shutdown transitions execute via `SimulatedPowerProvider` and are visibly labeled `כבויה בהדמיה [סימולציה]`.
4. **Durable Per-Document Results & Idempotency:** Workers compute real 384-dim normalized ONNX vectors (`intfloat/multilingual-e5-small`) and return per-document embeddings. Master persists each vector to its writable embeddings output directory (`cg_embeddings_data:/app/embeddings_output` in Docker; `data/embeddings_output/` natively) and commits unique `(job_id, doc_id)` rows in `document_results` BEFORE advancing progress counters. Partial chunk interruptions (e.g., 4/15 docs done before `״אני חוזר לעבוד״`) commit the 4 completed docs and dispatch only the remaining 11 `doc_ids`.
5. **Authentication & Latched Emergency Stop:**
   - Live environments enforce `AUTH_MODE=enforced` with a Hebrew RTL login screen and role-scoped permissions (`viewer`, `operator`, `admin`), separate `gateway` and `endpoint` machine tokens, and no unrestricted role switcher.
   - Emergency Stop latches durably in `system_policy_state`, tracks per-site acknowledgements (`אושר` / `לא אומתה`), refuses to clear on lab resets, and requires **fresh administrator re-authentication** to release.
6. **Honest Energy Accounting & Financial Modeling (v2):**
   - Live energy accounting persists locked `EnergyInterval` records with tariff snapshots and `coverage_pct` (disconnected sites are marked unknown instead of fabricating savings).
   - Running distributed compute adds electricity load above idle; net electricity savings are positive only when weak-PC shutdown savings exceed extra compute electricity + infrastructure overhead. When net electricity is negative, the UI displays it clearly in red with an explicit explanation.

---

## 3. What Is 100% Real vs. Modeled / Simulated

| Component | Real or Simulated | Disclosure |
| :--- | :--- | :--- |
| **ONNX Embeddings (`intfloat/multilingual-e5-small`)** | **100% Real** | Genuine 384-dim float32 normalized vectors written per-document to disk and indexed in DB. |
| **Site Gateways, WSS Multiplexing, Offers, Leases & Failover** | **100% Real** | Separate gateway services enforce site membership, bounded buffering, lease expiry, and automatic failover across `SITE-A` and `SITE-B`. |
| **Local Preemption (`״אני חוזר לעבוד״`)** | **100% Real** | `threading.Event` cancels inference between 2-doc micro-batches locally in `<1s` without waiting for network or LLM. |
| **RBAC, Admin Re-Auth, Audit Trail & Migrations** | **100% Real** | HMAC-SHA256 signed sessions, strict role guards, immutable `PolicyAudit`, versioned schema migrations. |
| **Workstation Wattage (`W`), Cost (`₪`) & Local Shutdown** | **Modeled / Simulated** | Container/VM lab has no wall power meters; wattage is modeled from live state & CPU load, tariff `₪0.62/kWh` is an editable example default, and shutdown uses `SimulatedPowerProvider`. |
| **GPU Acceleration** | **0 Verified GPUs in CPU Lab** | Hardware probe reports `verified_gpu_count = 0`; any workstation profile GPU label is explicitly labeled as modeled metadata only. |
| **Enterprise Scale Simulator** | **Mathematical Model (v2)** | Disjoint fleet projection with explicit hypothetical banner and zero hidden multipliers. |
