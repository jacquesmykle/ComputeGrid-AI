# ComputeGrid AI — VMware ESXi 3-VM Deployment & Migration Guide

Target Hypervisor: **`192.168.2.201` (`ESXi S2 WZP222208G2` / `Mador430-ESX-lab`)**
- **Live Master HTTPS URL (Preserved):** `https://192-168-2-210.sslip.io/` (and `https://192.168.2.210.nip.io`)
- **Security Note:** Never store ESXi, VM, database, or dashboard passwords in Git or transfer archives. Populate `.env.master`, `.env.site-a`, and `.env.site-b` interactively on each VM with `chmod 600`.
- **Physical Power Safety:** `ALLOW_REAL_OS_SHUTDOWN=false` and `ALLOW_REAL_OS_SLEEP=false` MUST remain hard-disabled across all ESXi VMs and containers.

---

## 1. Final 3-VM Architecture (Option 2)

| VM Name | Role | Recommended Sizing | Constrained Sizing | Network Ports |
| :--- | :--- | :--- | :--- | :--- |
| **`cg-lab-allinone` (`192.168.2.210`, VMID 46)** | **Master Server**: Caddy HTTPS, FastAPI Master (`AUTH_MODE=enforced`), PostgreSQL 16, Redis 7, internal Prometheus (`127.0.0.1:9090`), host Ollama (`qwen2.5:7b`), GitHub Actions runner (`cg-esxi-lab-210`) | `16 vCPU`, `48 GiB RAM`, `120 GB Thin SSD` | `8 vCPU`, `24 GiB RAM` | Inbound: `TCP 443`, `TCP 80` (redirect), `TCP 22` (SSH). Blocked externally: `8000`, `5432`, `6379`, `9090`, `11434`, `/metrics` (HTTP 403). |
| **`cg-site-a` (`192.168.2.211`, VMID 47, clean Ubuntu 24.04)** | **Site A (`אתר א׳`)**: Site A Gateway (`:8101` localhost) + 5 isolated endpoint containers (`WS-01`, `WS-02`, `WS-05`, `WS-07`, `WS-09`) | `8 vCPU`, `16 GiB RAM`, `60 GB Thin SSD` | `4 vCPU`, `8 GiB RAM` (set `AGENT_CAPABLE_CPUS=1.0`, `AGENT_CAPABLE_MEM=1280m`, `AGENT_WEAK_CPUS=0.5`, `AGENT_WEAK_MEM=1024m`) | Outbound ONLY: `TCP 443` (`wss://192-168-2-210.sslip.io/ws/gateway/SITE-A`). Inbound: `TCP 22` (SSH) only. |
| **`cg-site-b` (`192.168.2.212`, VMID 48, clean Ubuntu 24.04)** | **Site B (`אתר ב׳`)**: Site B Gateway (`:8102` localhost) + 5 isolated endpoint containers (`WS-03`, `WS-04`, `WS-06`, `WS-08`, `WS-10`) | `8 vCPU`, `16 GiB RAM`, `60 GB Thin SSD` | `4 vCPU`, `8 GiB RAM` (same constrained env overrides) | Outbound ONLY: `TCP 443` (`wss://192-168-2-210.sslip.io/ws/gateway/SITE-B`). Inbound: `TCP 22` (SSH) only. |

> **Why clean Ubuntu 24.04 VMs for `cg-site-a` and `cg-site-b`?**
> Provisioning fresh VMs avoids accidentally duplicating the Master's existing SQLite database, Caddy private keys, `.env` secrets, and GitHub Actions self-hosted runner registration (`cg-esxi-lab-210`).

---

## 2. Step-by-Step Deployment & Migration Runbook

### Phase A — Pre-Cutover Backup & Snapshot on Master (`192.168.2.210`)
1. Take an ESXi VM snapshot of `192.168.2.210` (e.g., `pre-two-site-cutover`) via ESXi UI.
2. SSH into `192.168.2.210` and create an ACID-consistent backup of the live SQLite database BEFORE touching any containers:
   ```bash
   cd /home/computegrid/ComputeGrid
   mkdir -p backups
   docker cp cg-backend:/app/db/computegrid.db ./backups/computegrid-legacy.db
   python3 -m backend.app.migrations.cli backup-sqlite \
     --source ./backups/computegrid-legacy.db \
     --dest ./backups/computegrid-consistent-$(date +%Y%m%d-%H%M).db
   ```
3. Export Caddy's public Root CA certificate so `cg-site-a` and `cg-site-b` trust `https://192-168-2-210.sslip.io`:
   ```bash
   docker cp cg-proxy:/data/caddy/pki/authorities/local/root.crt ./master-root-ca.crt
   ```

### Phase B — Configure & Start Master (`192.168.2.210`)
1. Pull the approved release commit (or extract `computegrid_esxi_bundle.tar.gz` and verify `sha256sum -c SHA256SUMS.txt`).
2. Create `.env.master` from `.env.master.example` with unique strong passwords & tokens (`openssl rand -hex 32`) and lock permissions (`chmod 600 .env.master`).
3. Start PostgreSQL 16 + Redis 7 first and run a **dry-run migration check**, then apply the SQLite → PostgreSQL import:
   ```bash
   docker compose --env-file .env.master -f docker-compose.master.yml up -d postgres redis
   # Wait for postgres healthy, then dry-run import verification:
   source .env.master
   python3 -m backend.app.migrations.cli import-sqlite-to-pg \
     --sqlite ./backups/computegrid-legacy.db \
     --target-url "postgresql+asyncpg://computegrid:${POSTGRES_PASSWORD}@127.0.0.1:5432/computegrid" \
     --dry-run
   ```
   *(If importing from inside Docker network, run the CLI inside `cg-backend` pointing at `@postgres:5432/computegrid`.)*
4. Cut over Master containers (preserving existing `cg_caddy_data`, `cg_caddy_config`, and `cg_sqlite_data` volumes!):
   ```bash
   # Stop old single-host worker containers without deleting volumes
   docker compose -f docker-compose.prod.yml down --remove-orphans
   bash scripts/start_vm_docker.sh --mode master
   ```
5. Verify Master health & external `/metrics` denial:
   ```bash
   curl --cacert ./master-root-ca.crt https://192-168-2-210.sslip.io/api/health
   # Expect JSON: {"status":"ok","deployment_topology":"esxi_two_site","auth_mode":"enforced",...}
   curl -I --cacert ./master-root-ca.crt https://192-168-2-210.sslip.io/metrics
   # Expect: HTTP/2 403
   ```

### Phase C — Provision Clean `cg-site-a` and `cg-site-b` Ubuntu 24.04 VMs
On **each** clean Ubuntu 24.04 VM (`cg-site-a` and `cg-site-b`):
1. Install Docker Engine + Compose v2 and lock down UFW (SSH only inbound; outbound 443 allowed):
   ```bash
   sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 curl ca-certificates
   sudo usermod -aG docker "$USER" && newgrp docker
   sudo ufw default deny incoming && sudo ufw default allow outgoing
   sudo ufw allow 22/tcp && sudo ufw --force enable
   ```
2. Copy the release archive (`computegrid_esxi_bundle.tar.gz` + `SHA256SUMS.txt`) and `master-root-ca.crt` to the VM:
   ```bash
   sha256sum -c SHA256SUMS.txt
   tar -xzf computegrid_esxi_bundle.tar.gz
   cd ComputeGrid
   mkdir -p certs
   cp ~/master-root-ca.crt ./certs/master-root-ca.crt
   ```
3. Configure site env file and start:
   - On **`cg-site-a`**:
     ```bash
     cp .env.site-a.example .env.site-a && chmod 600 .env.site-a
     # Edit .env.site-a: set GATEWAY_TOKEN (matching Master SITE-A) and ENDPOINT_TOKEN
     bash scripts/start_vm_docker.sh --mode site-a
     curl -s http://127.0.0.1:8101/readyz
     ```
   - On **`cg-site-b`**:
     ```bash
     cp .env.site-b.example .env.site-b && chmod 600 .env.site-b
     # Edit .env.site-b: set GATEWAY_TOKEN (matching Master SITE-B) and ENDPOINT_TOKEN
     bash scripts/start_vm_docker.sh --mode site-b
     curl -s http://127.0.0.1:8102/readyz
     ```

### Phase D — Automated Three-VM CI/CD Deployments (GitHub Actions)
Every push to `main` runs `CI Checks` (`.github/workflows/pr-checks.yml`) followed by `Build, Push & Deploy` (`.github/workflows/deploy.yml`):
1. Builds & pushes immutable commit-SHA + `latest` images to GHCR (`computegrid-backend`, `computegrid-agent`, `computegrid-gateway`).
2. On the self-hosted runner (`cg-esxi-lab-210`), auto-detects `.env.master`, rolls out `docker-compose.master.yml`, verifies `/api/health`, and runs `python -m backend.app.migrations.cli upgrade`.
3. Iterates `.site_deploy_targets` (`192.168.2.211` `site-a` and `192.168.2.212` `site-b`) over SSH using `/home/computegrid/.ssh/site_deploy_ed25519`, pulls matching SHA images, updates `docker-compose.site.yml`, and verifies each Site Gateway's `/readyz`.

### Phase E — Instant Rollback Plan
Because `cg_caddy_data`, `cg_caddy_config`, and `cg_sqlite_data` are never removed, `/home/computegrid/backups/computegrid_pre_migration.db` and `computegrid_pg_post_cutover.sql.gz` are preserved, and `docker-compose.prod.yml` is untouched:
```bash
# On 192.168.2.210:
docker compose --env-file .env.master -f docker-compose.master.yml down
docker compose -f docker-compose.prod.yml up -d
```
And if needed, revert the ESXi VM snapshot `pre-two-site-migration` (id `8`) on `cg-lab-allinone` and power off `cg-site-a` / `cg-site-b`.

---

## 3. Air-Gapped / Offline Verification
1. **Connected preparation:** `python3 scripts/prepare_offline_bundle.py` (caches ONNX weights, generates synthetic docs, builds frontend, audits 0 CDNs).
2. **Offline cold-start proof:** `python3 scripts/prepare_offline_bundle.py --verify-offline-only` (verifies `OFFLINE_STRICT=true` cold start with zero downloads).
3. **Integrity-checked bundle:** `python3 scripts/package_esxi_bundle.py` → `dist/computegrid_esxi_bundle.tar.gz` + `dist/SHA256SUMS.txt`.

---

## 4. תסריט הצגה קצר בעברית (7 שלבים)

1. **הזדהות מאובטחת (`AUTH_MODE=enforced`):** פותחים `https://192-168-2-210.sslip.io/`, מתחברים במסך הכניסה בעברית כ־`admin` (או `operator`) ומציגים הרשאות מופרדות ללא מחליף תפקידים חופשי.
2. **תמונת שני אתרים (סקירה + עמדות):** מראים את שני השערים (`שער אתר א׳: מחובר`, `שער אתר ב׳: מחובר`), מסננים בין `כל האתרים` / `אתר א׳` / `אתר ב׳`, ופותחים את `WS-07` (`קריטית`) ו־`WS-08` (`תפקיד מנהל`) כדי להראות שהן **מוגנות לקריאה בלבד**.
3. **חיסכון מקומי לעמדות חלשות:** מתפריט `סימולציה` מקדמים שעון ערב (`+60 דקות`) — עמדות חלשות (`WS-05`, `WS-06`) נכנסות לספירה לאחור ועוברות ל־`כבויה בהדמיה [סימולציה]`, בזמן שעמדות מוגנות וחזקות אינן כבות.
4. **משימת ONNX אמיתית בשפה טבעית:** לוחצים `משימה חדשה`, מקלידים `"עבד 120 מסמכים תוך 60 שניות"` (מראים את הפענוח החי ללא עקיפה כפויה) או טוענים דוגמת 500 מסמכים — רק עמדות `compute_only` עם הצעה מקומית פעילה מקבלות עבודה ומפיקות וקטורי 384 ממדים אמיתיים.
5. **שחרור מקומי `<1s` + Failover בין אתרים:** מפעילים `״אני חוזר לעבוד״` בעמדה פעילה (העצירה המקומית מתועדת במילישניות ללא איבוד מסמכים שנשמרו) ומנתקים את `שער אתר א׳` כדי להראות העברה אוטומטית מלאה ל־`אתר ב׳`.
6. **סימולטור פיננסי שקוף (v2):** בלשונית `אנרגיה` מציגים את תרחיש 100 העמדות (`+₪99.20/חודש` חיסכון נטו), ואז מאפסים כיבוי עמדות חלשות ל־`0%` כדי להוכיח שקיפות מלאה: עיבוד בלבד ללא כיבוי חלשות מציג **עלות חשמל שלילית (`-₪56.30`)** באדום עם הסבר מפורש.
7. **עצירת חירום ננעלת ודוח מסכם:** מפעילים `עצירת חירום` (מציגים אישור שערים ואימות מנהל מחדש לשחרור), ולסיום פותחים את `דוח יעילות מסכם` ומייצאים `JSON` / הדפסה מאותה תמונת מצב בלתי משתנה.
