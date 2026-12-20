# ComputeGrid AI — VMware ESXi Lab Deployment Guide (`Mador430-ESX-lab`)

Target Hypervisor: **`192.168.2.201` (`ESXi S2 WZP222208G2` / `Mador430-ESX-lab`)**
- **Hardware Capacity:** CPU-only bare-metal ESXi (`47.9 GHz CPU`, `127.66 GB RAM`, `1 TB Storage`)
- **Network Access:** Remote access over organizational **FortiClient IPsec VPN**
- **Inbound HTTPS Access:** Entire application (Hebrew RTL Dashboard + REST API + `wss://` WebSocket) is served on **`TCP 443` (HTTPS)** with automatic `TCP 80 → 443` redirect via Caddy (`cg-proxy`) using `sslip.io` / `nip.io` hostnames (`https://192-168-2-210.sslip.io` / `https://192.168.2.210.nip.io`). FastAPI (`cg-backend`) is bound to `127.0.0.1:8000` only.
- **Security Note:** Never store ESXi or VM root passwords inside git-tracked files. Enter credentials interactively when connecting to the ESXi Web UI (`https://192.168.2.201/ui`) or SSH.

---

## 1. Pre-Deployment ESXi Cleanup (Reclaim ~950+ GB Storage)

1. Connect to the organizational **FortiClient IPsec VPN**.
2. Open the ESXi Web Client at `https://192.168.2.201/ui` and sign in interactively.
3. Verify the 4 unused powered-off legacy VMs (`win`, `UBUNTU`, `ubunto gui`, `windows2025`) are safe to remove, then right-click each → **Delete** to reclaim storage (~950+ GB free on datastore).
4. Upload an **Ubuntu Server 24.04 LTS** ISO to the datastore (`Storage -> Datastore browser -> Upload`).

---

## 2. Topology A — Fast-Start Single VM (Recommended 15-Minute Setup)

Runs the FastAPI Control Plane + 10 isolated Docker worker containers (`WS-01`..`WS-10`) + host **Ollama (`qwen2.5:7b`)** on one Ubuntu Server 24.04 VM.

### VM Sizing on `192.168.2.201`
- **Name:** `cg-lab-allinone`
- **CPU:** `16 vCPU`
- **RAM:** `48 GB`
- **Disk:** `120 GB` (Thin Provisioned SSD)
- **Network:** Lab VLAN / VM Network (note assigned static/DHCP IP, e.g., `192.168.2.210`)

### Setup Steps Inside the Ubuntu VM
```bash
# 1. Install Docker Engine + Compose + Python3
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 python3 python3-venv curl git
sudo usermod -aG docker $USER
newgrp docker

# 2. Install Local Ollama & Pull Hebrew-capable qwen2.5:7b (bound to localhost/docker bridge)
curl -fsSL https://ollama.com/install.sh | sh
ollama pull qwen2.5:7b
# Optional higher-accuracy model (fits easily in 48 GB RAM):
# ollama pull qwen2.5:14b

# Allow Docker containers on docker0 bridge to reach host Ollama while blocking external LAN:
sudo mkdir -p /etc/systemd/system/ollama.service.d
cat <<'EOF' | sudo tee /etc/systemd/system/ollama.service.d/override.conf
[Service]
Environment="OLLAMA_HOST=0.0.0.0:11434"
EOF
sudo systemctl daemon-reload && sudo systemctl restart ollama

# 3. Firewall: expose ONLY HTTPS 443 (+ HTTP 80 -> 443 redirect) + SSH 22; deny 11434 on external NIC!
EXT_IF=$(ip route show default | awk '{print $5}' | head -n1)
sudo ufw default deny incoming
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw allow in on docker0 to any port 11434 proto tcp
sudo ufw insert 1 deny in on "$EXT_IF" to any port 11434 proto tcp
sudo ufw --force enable
# Note: after `docker compose up -d`, also allow its bridge interface (`br-*`) to port 11434 if needed.

# 4. Copy repository + pre-cached offline bundle (`models_cache/`, `backend/static/`, `data/synthetic_docs.json`)
#    from your dev PC via scp/rsync into ~/ComputeGrid, then launch:
cd ~/ComputeGrid
cp .env.example .env
bash scripts/start_vm_docker.sh

# 5. (Optional, 1-time per presenter laptop) Export Caddy's PUBLIC Root CA cert for a zero-warning green padlock:
docker cp cg-proxy:/data/caddy/pki/authorities/local/root.crt ~/computegrid-root-ca.crt
# On Windows presenter PC (after copying computegrid-root-ca.crt):
#   certutil -addstore -user Root computegrid-root-ca.crt
```

> **Private IP TLS Note (`sslip.io` / `nip.io`):** Because `192.168.2.210` is a private RFC 1918 VPN address, Caddy uses its air-gap-safe `tls internal` Local Root CA to automatically mint TLS 1.3 leaf certificates for `192-168-2-210.sslip.io`, `192.168.2.210.nip.io`, and `192.168.2.210` (persisted in Docker volume `cg_caddy_data`). Importing the public Root CA cert once on a presenter laptop removes all browser certificate warnings.

### Automated CI/CD via GitHub Actions & GHCR (`docker-compose.prod.yml`)
Every push or merged PR on `main` automatically runs:
1. **`CI Checks` (`.github/workflows/pr-checks.yml`):** Ruff lint & format, Bandit (`-ll`), `pip-audit`, `pytest`, ESLint (React Hooks + Security), `npm audit`, Vite build, and Trivy (`secret,misconfig`, `HIGH,CRITICAL`).
2. **`Build, Push & Deploy` (`.github/workflows/deploy.yml`):** Once `CI Checks` succeeds on `main`, builds & pushes `ghcr.io/<owner>/computegrid-backend` and `ghcr.io/<owner>/computegrid-agent` on `ubuntu-latest`, then deploys via the self-hosted GitHub Actions runner on `192.168.2.210` (`docker compose -f docker-compose.prod.yml pull && up -d`) with zero inbound SSH ports exposed.

> **Transparency Note:** Topology A sets `DEPLOYMENT_TOPOLOGY=esxi_docker_single_host` so the dashboard transparently discloses that 10 Docker containers on a single host demonstrate real distributed scheduling, `<1s` preemption, and orchestration—not multiplying physical CPU cores.

---

## 3. Topology B — Showcase True Multi-VM Lab (Optional Upgrade)

Demonstrates true separate virtual machines on `192.168.2.201`:
1. **`cg-controller` VM:** Ubuntu 24.04 LTS (`12–16 vCPU`, `32 GB RAM`, `100 GB Thin SSD`).
   - Run FastAPI Control Plane (`DEPLOYMENT_TOPOLOGY=esxi_multi_vm`) + local Ollama (`127.0.0.1:11434`, `qwen2.5:7b`).
   - Open `TCP 8000` in UFW (`sudo ufw allow 8000/tcp`).
2. **8–10 Cloned Endpoint VMs (`cg-ws-01` .. `cg-ws-10`):** Ubuntu 24.04 LTS (`2–4 vCPU`, `4–8 GB RAM`, `25 GB Thin SSD` each).
   - Clone from a single base template VM, then run on each VM:
     ```bash
     sudo bash scripts/install_endpoint_vm.sh \
       --node-id WS-01 \
       --controller-url http://<cg-controller-ip>:8000
     ```
   - To enable real OS suspend (`systemctl suspend`) on a designated standalone non-critical VM (optional), pass `--allow-real-os-sleep` and toggle `ALLOW_REAL_OS_SLEEP=true` on the controller.

---

## 4. Air-Gapped / Offline Bundle Transfer

Prepare everything on an internet-connected PC before copying to the ESXi lab:
```powershell
.\.venv\Scripts\python.exe scripts\prepare_offline_bundle.py
```
This caches `intfloat/multilingual-e5-small` into `models_cache/`, generates `data/synthetic_docs.json`, builds `frontend/` into `backend/static/` (with self-hosted `@fontsource/heebo`), and verifies zero external CDN requests.

---

## 5. Exact 7-Step Live Judge Demo Script (`https://192-168-2-210.sslip.io`)

1. **מצב בסיס (Baseline):** Confirm 10 endpoints — 6 Green (`WS-01`..`WS-06`), 3 Orange (`WS-07` with critical shield, `WS-08`, `WS-09`), 1 Gray (`WS-10` `[סימולציה]`).
2. **מטרה בעברית:** On **סקירה מרכזית**, click **טען תרחיש הדגמה (500 מסמכים)** and submit:
   > *"עבד 500 מסמכים, צור עבורם Embeddings, סיים את המשימה בזמן שהוגדר וצמצם ככל האפשר את צריכת החשמל, ללא פגיעה בעבודת המשתמשים."*
3. **עיבוד מבוזר אמיתי:** Watch efficient nodes turn **Blue (`#3B82F6`)**, legacy `WS-06` transition to **Gray (`מצב שינה [סימולציה]`)**, CPU/Watts climb, and the Hebrew AI Decision Log populate in real time.
4. **הזרקת חזרת משתמש:** Click **הזרק חזרת משתמש** in the Demo Control Bar → active node (`WS-03`) turns **Orange (`#F59E0B`)** within `<1s`, ONNX micro-batch halts, and unfinished chunk requeues cleanly.
5. **תכנון מחדש אוטונומי:** Watch the AI Agent log **`תכנון מחדש`**, wake high-efficiency `WS-10` from Gray → Green → Blue under Policy Engine `אושר`, and reallocate chunks. *(Optionally click **הפעל מגבלת הספק פתאומית (320W)** or try sleeping critical `WS-07` in its drawer to prove Policy Engine `נחסם` protection!)*
6. **סיום וחיסכון באנרגיה:** At `500/500`, unneeded non-critical idle nodes automatically enter `מצב שינה [סימולציה]` while `WS-07` and `user_active` nodes remain protected.
7. **דוח התייעלות מסכם:** Inspect the Final Report Modal (`0` human interventions, measured throughput/energy/₪ savings, and `14.4M` core-hours/month enterprise projection), plus the **3-Mode Benchmark** in **ניהול משימות והשוואה**.
