#!/usr/bin/env bash
# ComputeGrid AI — ESXi Topology B Endpoint Installer (Ubuntu 24.04 Cloned Endpoint VMs)
# Installs endpoint_agent as a resilient systemd service (`computegrid-agent.service`).
#
# Usage:
#   sudo bash scripts/install_endpoint_vm.sh --node-id WS-01 --controller-url http://192.168.2.210:8000
set -euo pipefail

NODE_ID=""
CONTROLLER_URL=""
INSTALL_DIR="/opt/computegrid"
ALLOW_REAL_OS_SLEEP="false"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --node-id) NODE_ID="$2"; shift 2 ;;
    --controller-url) CONTROLLER_URL="$2"; shift 2 ;;
    --install-dir) INSTALL_DIR="$2"; shift 2 ;;
    --allow-real-os-sleep) ALLOW_REAL_OS_SLEEP="true"; shift 1 ;;
    *) echo "Unknown arg: $1"; exit 1 ;;
  esac
done

if [[ -z "$NODE_ID" || -z "$CONTROLLER_URL" ]]; then
  echo "Usage: sudo $0 --node-id WS-01 --controller-url http://<controller-ip>:8000"
  exit 1
fi

REPO_SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "=== Installing ComputeGrid AI Endpoint Agent ($NODE_ID) ==="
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

cat <<EOF | sudo tee /etc/systemd/system/computegrid-agent.service >/dev/null
[Unit]
Description=ComputeGrid AI Endpoint Agent (${NODE_ID})
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=${INSTALL_DIR}
Environment=PYTHONPATH=${INSTALL_DIR}
Environment=NODE_ID=${NODE_ID}
Environment=CONTROLLER_URL=${CONTROLLER_URL}
Environment=MODEL_CACHE_DIR=${INSTALL_DIR}/models_cache
Environment=LAB_NODES_PATH=${INSTALL_DIR}/config/lab_nodes.json
Environment=ALLOW_REAL_OS_SLEEP=${ALLOW_REAL_OS_SLEEP}
Environment=ONNX_INTRA_OP_THREADS=2
ExecStart=${INSTALL_DIR}/.venv/bin/python -m endpoint_agent.agent --preload-model
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now computegrid-agent.service
sudo systemctl status computegrid-agent.service --no-pager

echo ""
echo "[OK] Endpoint $NODE_ID installed and connected to $CONTROLLER_URL"
