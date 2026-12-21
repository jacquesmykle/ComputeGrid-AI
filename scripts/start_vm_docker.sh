#!/usr/bin/env bash
# ComputeGrid AI — ESXi Docker Launcher
# Modes:
#   single-host   (default — legacy docker-compose.yml rollback topology)
#   two-site-demo (single-host 2-site demo with PG + Redis + Prometheus + isolated Site A/B networks)
#   master        (VM 1: 192.168.2.210 Master VM — Caddy + FastAPI + PG + Redis + Prometheus + host Ollama)
#   site-a        (VM 2: clean cg-site-a VM — Site A Gateway + 10 Site A endpoint containers)
#   site-b        (VM 3: clean cg-site-b VM — Site B Gateway + 10 Site B endpoint containers)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

MODE="single-host"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --mode) MODE="$2"; shift 2 ;;
    *) echo "Unknown arg: $1"; exit 1 ;;
  esac
done

OLLAMA_MODEL="${OLLAMA_MODEL:-qwen2.5:7b}"

echo "=== ComputeGrid AI — Docker Startup (mode: ${MODE}) ==="

ensure_ollama() {
  if command -v ollama >/dev/null 2>&1; then
    if ! curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
      echo "[INFO] Starting Ollama service..."
      sudo systemctl start ollama || true
      sleep 2
    fi
    if curl -sf http://127.0.0.1:11434/api/tags | grep -q "$OLLAMA_MODEL"; then
      echo "[OK] Local Ollama model '$OLLAMA_MODEL' is ready."
    else
      echo "[WARN] Ollama model '$OLLAMA_MODEL' not cached locally; run 'ollama pull $OLLAMA_MODEL' if connected."
    fi
  else
    echo "[WARN] Ollama binary not found on host; backend will use [מצב תכנון מקומי גיבוי]."
  fi
}

case "$MODE" in
  single-host)
    ensure_ollama
    if [ ! -f "backend/static/index.html" ] || [ ! -f "data/synthetic_docs.json" ]; then
      python3 scripts/prepare_offline_bundle.py
    fi
    docker compose up -d --build
    ;;
  two-site-demo)
    ensure_ollama
    docker compose -f docker-compose.two-site-demo.yml up -d --build
    ;;
  master)
    ensure_ollama
    if [ ! -f ".env.master" ]; then
      echo "[ERROR] Missing .env.master. Copy .env.master.example -> .env.master and set real credentials." >&2
      exit 1
    fi
    docker compose --env-file .env.master -f docker-compose.master.yml up -d --build
    echo "[OK] Master VM live at https://${HTTPS_DOMAIN:-192-168-2-210.sslip.io}"
    echo "Export Caddy Root CA for Site VMs:"
    echo "  docker cp cg-proxy:/data/caddy/pki/authorities/local/root.crt ./master-root-ca.crt"
    ;;
  site-a)
    if [ ! -f ".env.site-a" ]; then
      echo "[ERROR] Missing .env.site-a. Copy .env.site-a.example -> .env.site-a and configure tokens." >&2
      exit 1
    fi
    docker compose --env-file .env.site-a -f docker-compose.site.yml --profile site-a up -d --build
    echo "[OK] Site A Gateway + 10 endpoints started."
    ;;
  site-b)
    if [ ! -f ".env.site-b" ]; then
      echo "[ERROR] Missing .env.site-b. Copy .env.site-b.example -> .env.site-b and configure tokens." >&2
      exit 1
    fi
    docker compose --env-file .env.site-b -f docker-compose.site.yml --profile site-b up -d --build
    echo "[OK] Site B Gateway + 10 endpoints started."
    ;;
  *)
    echo "[ERROR] Unknown mode '$MODE'. Use: single-host | two-site-demo | master | site-a | site-b" >&2
    exit 1
    ;;
esac
