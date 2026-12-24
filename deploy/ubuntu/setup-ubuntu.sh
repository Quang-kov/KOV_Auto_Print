#!/usr/bin/env bash
# Setup 1 lenh cho KiotViet Auto Print Broker 24/7 tren Ubuntu 20.04/22.04/24.04
# Cach chay:
#   sudo KOV_MCP_TOKEN="<token_khop_ElevenLabs>" bash deploy/ubuntu/setup-ubuntu.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="/var/lib/kov-autoprint"
SERVICE_USER="${SUDO_USER:-$(whoami)}"
TOKEN="${KOV_MCP_TOKEN:-}"

if [ -z "$TOKEN" ]; then
  echo "LOI: Can truyen bien KOV_MCP_TOKEN (khop voi Workspace Secret tren ElevenLabs)."
  echo "Vi du: sudo KOV_MCP_TOKEN=\"<your-secret-token>\" bash deploy/ubuntu/setup-ubuntu.sh"
  exit 1
fi

echo "==> 1. Cai Python venv & thu vien..."
apt-get update -qq
apt-get install -y -qq python3-venv python3-pip >/dev/null

python3 -m venv "$APP_DIR/.venv-ubuntu"
"$APP_DIR/.venv-ubuntu/bin/pip" install --upgrade pip -q
"$APP_DIR/.venv-ubuntu/bin/pip" install -q uvicorn starlette "mcp>=1.2.0,<2.0.0" pydantic pydantic-settings httpx cryptography

echo "==> 2. Tao thu muc du lieu & file .env..."
mkdir -p "$DATA_DIR"
chown -R "$SERVICE_USER:$SERVICE_USER" "$DATA_DIR"
cat > "$DATA_DIR/broker.env" <<EOF
KOV_MCP_TOKEN=$TOKEN
KOV_DATA_DIR=$DATA_DIR
KOV_HOST=0.0.0.0
KOV_PORT=8790
KOV_MULTI_CLIENT=1
EOF
chmod 600 "$DATA_DIR/broker.env"
chown "$SERVICE_USER:$SERVICE_USER" "$DATA_DIR/broker.env"

echo "==> 3. Tao systemd service chay 24/7 (tu khoi dong lai khi reboot)..."
cat > /etc/systemd/system/kov-autoprint.service <<EOF
[Unit]
Description=KiotViet Auto Print 24/7 Broker
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$SERVICE_USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$DATA_DIR/broker.env
ExecStart=$APP_DIR/.venv-ubuntu/bin/python $APP_DIR/deploy/ubuntu/run_ubuntu_broker.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now kov-autoprint.service
sleep 2
curl -fsS http://127.0.0.1:8790/health && echo ""
echo "==> HOAN TAT! Broker dang chay 24/7 tai cong 8790."
echo "    Xem log: journalctl -u kov-autoprint -f"
