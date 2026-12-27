#!/usr/bin/env bash
# start-tunnel.sh — Starts a same-origin Cloudflare HTTPS Tunnel for remote access to JARVIS
#
# Tunnels the Next.js UI proxy on port 3000 so auth cookies remain first-party
# (Secure; HttpOnly; SameSite=Lax) across Chrome, Safari, iOS, and Android.

set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if ! command -v cloudflared >/dev/null 2>&1; then
  echo "Error: cloudflared is not installed. Run: brew install cloudflared" >&2
  exit 1
fi

LOG_FILE="$(mktemp)"
SERVER_PID=""
TUNNEL_PID=""

cleanup() {
  echo ""
  echo "Stopping Cloudflare tunnel..."
  [[ -n "$TUNNEL_PID" ]] && kill "$TUNNEL_PID" 2>/dev/null || true
  if [[ -n "$SERVER_PID" ]]; then
    echo "Stopping JARVIS server process ($SERVER_PID)..."
    kill "$SERVER_PID" 2>/dev/null || true
  fi
  rm -f "$LOG_FILE"
  echo "Done."
}
trap cleanup INT TERM EXIT

echo "Starting Cloudflare HTTPS Tunnel..."
cloudflared tunnel --url http://localhost:3000 > "$LOG_FILE" 2>&1 &
TUNNEL_PID=$!

# Wait until trycloudflare URL appears
TUNNEL_URL=""
for _ in {1..30}; do
  TUNNEL_URL="$(grep -oE 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' "$LOG_FILE" | head -n 1 || true)"
  if [[ -n "$TUNNEL_URL" ]]; then
    break
  fi
  sleep 1
done

if [[ -z "$TUNNEL_URL" ]]; then
  echo "Error: Failed to obtain Cloudflare tunnel URL." >&2
  cat "$LOG_FILE" >&2
  exit 1
fi

# Start/restart JARVIS servers with the exact tunnel origin allowlisted for CSRF/CORS
echo "Starting JARVIS servers for $TUNNEL_URL ..."
JARVIS_WEB_ORIGIN="$TUNNEL_URL" ./start-mobile.sh &
SERVER_PID=$!

READY=0
for _ in {1..60}; do
  if curl -sf http://127.0.0.1:8000/health >/dev/null 2>&1 && curl -sf http://127.0.0.1:3000/login >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 1
done

if [[ "$READY" -ne 1 ]]; then
  echo "Error: JARVIS servers did not become ready in time." >&2
  exit 1
fi

echo ""
echo "========================================================"
echo "JARVIS Live HTTPS Link (works on any device/browser):"
echo "$TUNNEL_URL"
echo "========================================================"
echo ""
echo "Open this link on your phone, tablet, or computer and sign in with your User ID and password."
echo "Press Ctrl+C to terminate the tunnel and servers."

wait "$TUNNEL_PID"

