#!/usr/bin/env bash
# One-command setup for StockSense on an Oracle Cloud Always Free Ubuntu (ARM64) VM.
set -euo pipefail

echo "==> Installing Docker & Git..."
sudo apt-get update -y
sudo apt-get install -y ca-certificates curl git ufw
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER" || true
fi

echo "==> Opening ports 80, 443, and 8000 (Oracle iptables + UFW)..."
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 8000 -j ACCEPT || true
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT || true
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT || true
sudo netfilter-persistent save 2>/dev/null || true

APP_DIR="${HOME}/StockSense"
if [ ! -d "$APP_DIR" ]; then
  git clone https://github.com/LAKSHYA-cmd-tech/StockSense.git "$APP_DIR"
else
  git -C "$APP_DIR" pull --ff-only
fi
cd "$APP_DIR"

if [ ! -f .env ]; then
  cp .env.example .env
  ADMIN_TOK=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
  PG_PASS=$(python3 -c "import secrets; print(secrets.token_urlsafe(24))")
  sed -i "s|^ADMIN_TOKEN=.*|ADMIN_TOKEN=${ADMIN_TOK}|" .env
  sed -i "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=${PG_PASS}|" .env
  echo "CONTINUOUS_LEARN_HOURS=4" >> .env
  echo "==> Created .env with random ADMIN_TOKEN and POSTGRES_PASSWORD."
fi

echo "==> Starting PostgreSQL, FastAPI, and Continuous-Learning Worker..."
sudo docker compose up -d --build

PUBLIC_IP=$(curl -fsSL https://checkip.amazonaws.com || hostname -I | awk '{print $1}')
echo ""
echo "========================================================="
echo " StockSense is booting at: http://${PUBLIC_IP}:8000"
echo " Check logs:  cd ~/StockSense && sudo docker compose logs -f"
echo " Admin token: grep ADMIN_TOKEN ~/StockSense/.env"
echo "========================================================="
