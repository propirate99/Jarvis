#!/usr/bin/env bash
# start-mobile.sh — JARVIS Mobile Mode
#
# Exposes the Next.js UI to the LAN while keeping FastAPI bound to loopback.
#
# Usage:  ./start-mobile.sh
# Stop :  Ctrl+C  (both servers are terminated cleanly)

set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ── Sanity checks ─────────────────────────────────────────────────────────────
if [[ ! -d "$ROOT/backend/app" || ! -d "$ROOT/frontend/app" ]]; then
  echo "ERROR: JARVIS project folders not found at: $ROOT" >&2
  exit 1
fi
if [[ ! -x "$ROOT/backend/.venv/bin/uvicorn" ]]; then
  echo "ERROR: Backend venv not found. Run install.sh (or install-mobile.sh) first." >&2
  exit 1
fi
if [[ ! -x "$ROOT/frontend/node_modules/.bin/next" ]]; then
  echo "ERROR: Frontend node_modules not found. Run 'npm install' inside frontend/ first." >&2
  exit 1
fi
if [[ -z "${JARVIS_API_TOKEN:-}" ]]; then
  if ! command -v openssl >/dev/null 2>&1; then
    echo "ERROR: openssl is required to generate the backend access key." >&2
    exit 1
  fi
  JARVIS_API_TOKEN="$(openssl rand -hex 32)"
fi
if [[ ${#JARVIS_API_TOKEN} -lt 32 ]]; then
  echo "ERROR: JARVIS_API_TOKEN must contain at least 32 characters." >&2
  exit 1
fi
export JARVIS_API_TOKEN

# ── Detect Mac's LAN IP (try en0 → en1 → en2) ────────────────────────────────
WIFI_IP=""
for IFACE in en0 en1 en2; do
  WIFI_IP="$(ipconfig getifaddr "$IFACE" 2>/dev/null || true)"
  [[ -n "$WIFI_IP" ]] && break
done
if [[ -z "$WIFI_IP" ]]; then
  echo "ERROR: Could not detect Mac's Wi-Fi IP. Connect to Wi-Fi and try again." >&2
  exit 1
fi

WEB_ORIGIN="http://${WIFI_IP}:3000"

# ── Automatically clear stale processes on ports 8000 & 3000 ─────────────────
for PORT in 8000 3000; do
  if command -v lsof >/dev/null 2>&1 && lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "Stopping stale process on port $PORT..."
    lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t | xargs kill -TERM 2>/dev/null || true
    sleep 1
    if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
      lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t | xargs kill -9 2>/dev/null || true
      sleep 0.5
    fi
  fi
done

# ── Write .env.local so Next.js knows which backend URL to proxy ───────────────
ENV_FILE="$ROOT/frontend/.env.local"
mkdir -p "$(dirname "$ENV_FILE")"
TMP_ENV="$(mktemp)"
trap 'rm -f "$TMP_ENV"' EXIT
[[ -f "$ENV_FILE" ]] && grep -Ev '^JARVIS_BACKEND_URL=' "$ENV_FILE" >"$TMP_ENV" || true
printf 'JARVIS_BACKEND_URL=http://127.0.0.1:8000\n' >>"$TMP_ENV"
mv "$TMP_ENV" "$ENV_FILE"

# ── Clean previous build artifacts & stale caches ────────────────────────────
echo "Cleaning stale frontend cache..."
rm -rf "$ROOT/frontend/.next" "$ROOT/frontend/out"

# ── Pre-build frontend for instant hydration (eliminates Turbopack dev lag) ──
echo "Building optimized frontend assets..."
(
  cd "$ROOT/frontend"
  unset NEXT_PUBLIC_API_URL NEXT_PUBLIC_JARVIS_API_URL NEXT_PUBLIC_JARVIS_API
  ./node_modules/.bin/next build
)

# ── Cleanup handler ────────────────────────────────────────────────────────────
cleanup() {
  echo ""
  echo "Stopping JARVIS servers..."
  [[ -n "${FRONTEND_PID:-}" ]] && kill "$FRONTEND_PID" 2>/dev/null || true
  [[ -n "${BACKEND_PID:-}" ]]  && kill "$BACKEND_PID"  2>/dev/null || true
  [[ -n "${FRONTEND_PID:-}" ]] && wait "$FRONTEND_PID" 2>/dev/null || true
  [[ -n "${BACKEND_PID:-}" ]]  && wait "$BACKEND_PID"  2>/dev/null || true
  echo "Done."
}
trap cleanup INT TERM EXIT

# ── Start banner ──────────────────────────────────────────────────────────────
echo ""
echo "╔══════════════════════════════════════════════════════╗"
echo "║              JARVIS  —  MOBILE MODE                 ║"
echo "╠══════════════════════════════════════════════════════╣"
printf "║  Mac Wi-Fi IP   : %-34s ║\n" "$WIFI_IP"
printf "║  Mobile Browser : %-34s ║\n" "$WEB_ORIGIN"
printf "║  Local Mac Web  : %-34s ║\n" "http://localhost:3000"
echo "╠══════════════════════════════════════════════════════╣"
echo "║  On phone: same Wi-Fi -> open Mobile Browser URL   ║"
echo "║  Backend API is loopback-only; use the UI proxy     ║"
echo "║  Press Ctrl+C here to stop all servers cleanly      ║"
echo "╚══════════════════════════════════════════════════════╝"
echo ""
printf 'JARVIS access key (enter in the browser prompt; keep private):\n%s\n\n' "$JARVIS_API_TOKEN"

# ── Start FastAPI backend on loopback; mobile clients use the Next.js proxy ───
(
  cd "$ROOT/backend"
  exec .venv/bin/uvicorn app.main:app \
    --host 127.0.0.1 \
    --port 8000
) &
BACKEND_PID=$!

# ── Start Next.js frontend in production mode (instant hydration on phones) ──
(
  cd "$ROOT/frontend"
  unset NEXT_PUBLIC_API_URL NEXT_PUBLIC_JARVIS_API_URL NEXT_PUBLIC_JARVIS_API
  exec ./node_modules/.bin/next start --hostname 0.0.0.0 --port 3000
) &
FRONTEND_PID=$!

# ── Keep alive — exit if either server crashes ────────────────────────────────
while kill -0 "$BACKEND_PID" 2>/dev/null && kill -0 "$FRONTEND_PID" 2>/dev/null; do
  sleep 2
done

echo "One of the JARVIS servers exited unexpectedly." >&2
exit 1
