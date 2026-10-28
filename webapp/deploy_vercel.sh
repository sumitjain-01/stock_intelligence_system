#!/bin/bash
# Publish the dashboard PAGE (webapp/public) to Vercel. Data stays on the Oracle server.
# Usage: ./webapp/deploy_vercel.sh https://desk.example.com[:8443]
# First time only: run `npx vercel login` in Terminal (opens a browser).
set -euo pipefail
API="${1:-}"
if [[ ! "$API" =~ ^https://[A-Za-z0-9.-]+(:[0-9]+)?$ ]]; then
  echo "Give the data server address, e.g.  $0 https://desk.example.com:8443"; exit 1
fi
SRC="$(cd "$(dirname "$0")" && pwd)/public"
DEST="$HOME/.vercel-sites/sambhavna-desk"        # stable folder so Vercel keeps the same project
mkdir -p "$DEST"
rsync -a --delete --exclude '.vercel' "$SRC"/ "$DEST"/
echo "window.DASH_API = \"$API\";" > "$DEST/config.js"
cat > "$DEST/vercel.json" <<JSON
{
  "cleanUrls": true,
  "headers": [{
    "source": "/(.*)",
    "headers": [
      {"key": "Content-Security-Policy", "value": "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self' $API; frame-ancestors 'none'"},
      {"key": "X-Frame-Options", "value": "DENY"},
      {"key": "X-Content-Type-Options", "value": "nosniff"},
      {"key": "Referrer-Policy", "value": "no-referrer"},
      {"key": "X-Robots-Tag", "value": "noindex, nofollow"}
    ]
  }]
}
JSON
cd "$DEST"
npx --yes vercel@latest deploy --prod --yes
