#!/usr/bin/env bash
# ComputeGrid AI — Standalone Ubuntu Endpoint Agent Installer (`computegrid-agent.service`)
# Supports both Site Gateway mode (`--gateway-url` + `--site-id`) and legacy direct mode (`--controller-url`).
# Physical OS shutdown & sleep remain DISABLED by default.
#
# Usage:
#   sudo bash scripts/install_endpoint_vm.sh --node-id WS-01 --site-id SITE-A --gateway-url http://10.0.10.2:8101 --endpoint-token <token>
set -euo pipefail

NODE_ID=""
SITE_ID="SITE-A"
CONTROLLER_URL=""
GATEWAY_URL=""
ENDPOINT_TOKEN=""
INSTALL_DIR="/opt/computegrid"
ALLOW_REAL_OS_SLEEP="false"
ALLOW_REAL_OS_SHUTDOWN="false"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --node-id) NODE_ID="$2"; shift 2 ;;
    --site-id) SITE_ID="$2"; shift 2 ;;
    --controller-url) CONTROLLER_URL="$2"; shift 2 ;;
    --gateway-url) GATEWAY_URL="$2"; shift 2 ;;
    --endpoint-token) ENDPOINT_TOKEN="$2"; shift 2 ;;
    --install-dir) INSTALL_DIR="$2"; shift 2 ;;
    --allow-real-os-sleep) ALLOW_REAL_OS_SLEEP="true"; shift 1 ;;
    --allow-real-os-shutdown) ALLOW_REAL_OS_SHUTDOWN="true"; shift 1 ;;
    *) echo "Unknown arg: $1"; exit 1 ;;
  esac
done

if [[ -z "$NODE_ID" || ( -z "$GATEWAY_URL" && -z "$CONTROLLER_URL" ) ]]; then
  echo "Usage: sudo $0 --node-id WS-01 [--site-id SITE-A --gateway-url http://<gw>:8101 | --controller-url http://<master>:8000]"
  exit 1
fi

REPO_SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "=== Installing ComputeGrid AI Endpoint Agent (${NODE_ID} @ ${SITE_ID}) ==="
sudo apt-get update -y
sudo apt-get install -y python3-venv python3-pip rsync

sudo mkdir -p "$INSTALL_DIR"
sudo rsync -a --exclude '.venv' --exclude 'frontend/node_modules' \
  "$REPO_SRC/endpoint_agent" \
  "$REPO_SRC/config" \
  "$INSTALL_DIR/"

if [ -d "$REPO_SRC/models_cache" ]; then
  sudo rsync -a "$REPO_SRC/models_cache" "$INSTALL_DIR/"
else
  sudo mkdir -p "$INSTALL_DIR/models_cache"
fi

if [ ! -d "$INSTALL_DIR/.venv" ]; then
  sudo python3 -m venv "$INSTALL_DIR/.venv"
fi

sudo "$INSTALL_DIR/.venv/bin/pip" install --upgrade pip
sudo "$INSTALL_DIR/.venv/bin/pip" install -r "$INSTALL_DIR/endpoint_agent/requirements.txt"

ENV_LINES="Environment=PYTHONPATH=${INSTALL_DIR}
Environment=NODE_ID=${NODE_ID}
Environment=SITE_ID=${SITE_ID}
Environment=MODEL_CACHE_DIR=${INSTALL_DIR}/models_cache
Environment=LAB_NODES_PATH=${INSTALL_DIR}/config/two_site_inventory.json
Environment=ALLOW_REAL_OS_SLEEP=${ALLOW_REAL_OS_SLEEP}
Environment=ALLOW_REAL_OS_SHUTDOWN=${ALLOW_REAL_OS_SHUTDOWN}
Environment=ONNX_INTRA_OP_THREADS=2"

if [[ -n "$GATEWAY_URL" ]]; then
  ENV_LINES="${ENV_LINES}
Environment=GATEWAY_URL=${GATEWAY_URL}"
else
  ENV_LINES="${ENV_LINES}
Environment=CONTROLLER_URL=${CONTROLLER_URL}"
fi

if [[ -n "$ENDPOINT_TOKEN" ]]; then
  ENV_LINES="${ENV_LINES}
Environment=ENDPOINT_TOKEN=${ENDPOINT_TOKEN}"
fi

cat <<EOF | sudo tee /etc/systemd/system/computegrid-agent.service >/dev/null
[Unit]
Description=ComputeGrid AI Endpoint Agent (${NODE_ID} @ ${SITE_ID})
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=${INSTALL_DIR}
${ENV_LINES}
ExecStart=${INSTALL_DIR}/.venv/bin/python -m endpoint_agent.agent --preload-model --enable-local-ipc
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now computegrid-agent.service
sudo systemctl status computegrid-agent.service --no-pager

echo ""
echo "[OK] Endpoint ${NODE_ID} (${SITE_ID}) installed."
