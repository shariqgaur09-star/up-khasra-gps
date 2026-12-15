#!/usr/bin/env bash
# One-time setup of UP Khasra GPS on a fresh Ubuntu server (e.g. Oracle Cloud Always Free,
# Ampere A1). Installs Docker and Caddy, writes .env with random secrets, starts the stack
# and serves it over HTTPS with a free Let's Encrypt certificate.
#
# Usage (from the cloned repository):
#   sudo ./scripts/server-setup.sh khasra.example.duckdns.org you@example.com
# The domain must already point at this server's public IP, and ports 80/443 must be open.
set -euo pipefail

DOMAIN="${1:?usage: server-setup.sh <domain> <email-for-letsencrypt>}"
EMAIL="${2:?usage: server-setup.sh <domain> <email-for-letsencrypt>}"
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
APP_USER="${SUDO_USER:-$USER}"

[ "$(id -u)" -eq 0 ] || { echo "Run with sudo" >&2; exit 1; }

echo "==> Installing Docker, Caddy and tools"
apt-get update -y
apt-get install -y ca-certificates curl gnupg git make openssl debian-keyring debian-archive-keyring apt-transport-https
if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sh
fi
usermod -aG docker "$APP_USER" || true
if ! command -v caddy >/dev/null; then
  curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -y && apt-get install -y caddy
fi

echo "==> Opening ports 80/443 in the host firewall (Oracle images ship restrictive iptables)"
for port in 80 443; do
  iptables -C INPUT -p tcp --dport "$port" -j ACCEPT 2>/dev/null \
    || iptables -I INPUT 6 -m state --state NEW -p tcp --dport "$port" -j ACCEPT
done
if command -v netfilter-persistent >/dev/null; then netfilter-persistent save; fi

echo "==> Swap (helps image processing on small machines)"
if ! swapon --show | grep -q /swapfile; then
  fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

cd "$REPO_DIR"
if [ ! -f .env ]; then
  echo "==> Writing .env with random secrets"
  rnd() { openssl rand -hex "$1"; }
  cp .env.example .env
  set_env() { sed -i "s|^$1=.*|$1=$2|" .env; }
  set_env ENVIRONMENT production
  set_env POSTGRES_PASSWORD "$(rnd 24)"
  set_env SECRET_KEY "$(rnd 32)"
  set_env MINIO_ROOT_PASSWORD "$(rnd 24)"
  set_env CORS_ORIGINS "'[\"https://$DOMAIN\"]'"
  set_env TLS_HOSTNAMES "$DOMAIN"
  chmod 600 .env
  chown "$APP_USER" .env
else
  echo "==> Keeping existing .env"
fi

echo "==> Building and starting the stack (first build takes 10-20 minutes)"
docker compose up -d --build --wait

echo "==> Configuring Caddy (HTTPS -> app on 127.0.0.1:8080)"
cat > /etc/caddy/Caddyfile <<EOF
{
  email $EMAIL
}
$DOMAIN {
  encode gzip
  reverse_proxy 127.0.0.1:8080
}
EOF
systemctl reload caddy || systemctl restart caddy

cat <<EOF

Done. Open https://$DOMAIN
Next:
  1. Create an administrator:
       docker compose run --rm migrate python -m app.cli create-user \\
         --email you@example.com --name "Your Name" --role super_admin
  2. Restore your data (optional):  ./scripts/restore.sh <backup-dir>
  3. Nightly backup (optional):     (crontab -l; echo "0 2 * * * cd $REPO_DIR && make backup") | crontab -
EOF
