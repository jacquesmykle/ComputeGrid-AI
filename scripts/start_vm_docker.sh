#!/usr/bin/env bash
# ComputeGrid AI — ESXi Topology A Launcher (Single Ubuntu 24.04 VM: Docker Compose + Host Ollama)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

OLLAMA_MODEL="${OLLAMA_MODEL:-qwen2.5:7b}"

echo "=== ComputeGrid AI — ESXi Topology A Startup ==="

# 1. Verify host Ollama service (bound to localhost / docker bridge only)
if command -v ollama >/dev/null 2>&1; then
  if ! curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
    echo "[INFO] Starting Ollama service..."
    sudo systemctl start ollama || true
    sleep 2
  fi
  if curl -sf http://127.0.0.1:11434/api/tags | grep -q "$OLLAMA_MODEL"; then
    echo "[OK] Local Ollama model '$OLLAMA_MODEL' is ready."
  else
    echo "[INFO] Pulling Ollama model '$OLLAMA_MODEL' (first run only)..."
    ollama pull "$OLLAMA_MODEL"
  fi
else
  echo "[WARN] Ollama binary not found on host; backend will automatically use [מצב תכנון מקומי גיבוי]."
fi

# 2. Verify offline artifacts (dataset, frontend static build, ONNX model cache)
if [ ! -f "backend/static/index.html" ] || [ ! -f "data/synthetic_docs.json" ]; then
  echo "[INFO] Preparing offline bundle (dataset + frontend + ONNX cache)..."
  python3 scripts/prepare_offline_bundle.py
fi

# 3. Launch Caddy HTTPS Proxy (:443 / :80 -> :443) + Control Plane + 10 isolated worker containers
echo "[INFO] Launching Docker Compose stack..."
docker compose up -d --build

VM_IP="${VM_LAN_IP:-$(hostname -I | awk '{print $1}')}"
HTTPS_HOST="${HTTPS_DOMAIN:-${VM_IP//./-}.sslip.io}"
ALT_HOST="${HTTPS_ALT_DOMAIN:-${VM_IP}.nip.io}"

echo ""
echo "=== ComputeGrid AI Topology A is LIVE ==="
echo "HTTPS Primary : https://${HTTPS_HOST}"
echo "HTTPS Alt     : https://${ALT_HOST} (or https://${VM_IP})"
echo "Export Root CA: docker cp cg-proxy:/data/caddy/pki/authorities/local/root.crt ./computegrid-root-ca.crt"
echo "Logs          : docker compose logs -f proxy backend"
echo "Stop          : docker compose down"
