#!/bin/bash
# Run ON the Oracle server:  bash webapp/deploy/install_on_server.sh https://your-page.vercel.app
# Creates the password file (never printed), installs and starts the dashboard service.
set -euo pipefail
ORIGIN="${1:?usage: $0 https://your-page.vercel.app}"
[[ "$ORIGIN" =~ ^https://[A-Za-z0-9.-]+$ ]] || { echo "bad origin"; exit 1; }
ENVF="$HOME/.stockdash.env"
if [ ! -f "$ENVF" ]; then
  umask 077
  printf 'DASHBOARD_PASSWORD=%s\nDASHBOARD_HOST=127.0.0.1\nRESTART_CMD=sudo systemctl restart stockbot\n' \
    "$(openssl rand -base64 24 | tr -d '/+=')" > "$ENVF"
fi
grep -v '^DASHBOARD_ALLOWED_ORIGIN=' "$ENVF" > "$ENVF.tmp" || true
echo "DASHBOARD_ALLOWED_ORIGIN=$ORIGIN" >> "$ENVF.tmp" && mv "$ENVF.tmp" "$ENVF" && chmod 600 "$ENVF"
sudo cp "$(dirname "$0")/stockdash.service" /etc/systemd/system/stockdash.service
sudo systemctl daemon-reload && sudo systemctl enable --now stockdash && sudo systemctl restart stockdash
sleep 2; systemctl is-active stockdash
echo "Password is in $ENVF (read it with: grep DASHBOARD_PASSWORD $ENVF)"
