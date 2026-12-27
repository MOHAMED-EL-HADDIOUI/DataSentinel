#!/usr/bin/env bash
# Build (optional) and restart the Next.js production server on port 3000.
# Usage: scripts/web-services.sh {start|stop|restart} [--build]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_DIR="${DATASENTINEL_LOG_DIR:-/data/tmp/opencode}"
PID_FILE="$LOG_DIR/web.pid"
mkdir -p "$LOG_DIR"
cd "$ROOT"

stop_server() {
  # Kill whatever is listening on port 3000 (works without lsof/fuser).
  local pids
  pids="$(ss -ltnp 2>/dev/null | awk '/:3000 / { while (match($0, /pid=[0-9]+/)) { print substr($0, RSTART+4, RLENGTH-4); $0 = substr($0, RSTART+RLENGTH) } }' | sort -u || true)"
  for pid in $pids; do kill "$pid" 2>/dev/null || true; done
  if [[ -f "$PID_FILE" ]]; then kill "$(cat "$PID_FILE")" 2>/dev/null || true; rm -f "$PID_FILE"; fi
  for _ in $(seq 1 20); do
    if ! ss -ltn 2>/dev/null | grep -F ':3000 ' >/dev/null; then return 0; fi
    sleep 0.25
  done
  for pid in $pids; do kill -9 "$pid" 2>/dev/null || true; done
}

cmd="${1:-restart}"
if [[ "${2:-}" == "--build" || "${3:-}" == "--build" ]]; then
  pnpm --filter web build
fi
if [[ "$cmd" == "stop" || "$cmd" == "restart" ]]; then stop_server; fi
if [[ "$cmd" == "start" || "$cmd" == "restart" ]]; then
  # Next.js standalone output needs static assets copied next to server.js.
  STANDALONE="apps/web/.next/standalone/apps/web"
  mkdir -p "$STANDALONE/.next" "$STANDALONE/public"
  rm -rf "$STANDALONE/.next/static"
  cp -R apps/web/.next/static "$STANDALONE/.next/static"
  cp -R apps/web/public/. "$STANDALONE/public/" 2>/dev/null || true
  nohup env PORT=3000 HOSTNAME=127.0.0.1 \
    DATASENTINEL_API_INTERNAL_URL="${DATASENTINEL_API_INTERNAL_URL:-http://127.0.0.1:8000}" \
    NEXT_PUBLIC_API_BASE_URL="${NEXT_PUBLIC_API_BASE_URL:-/api/backend}" \
    node "$STANDALONE/server.js" > "$LOG_DIR/web.log" 2>&1 &
  echo $! > "$PID_FILE"
  for _ in $(seq 1 40); do
    if curl -s -o /dev/null http://127.0.0.1:3000/login; then echo "web ready on :3000 (pid $(cat "$PID_FILE"))"; exit 0; fi
    sleep 0.25
  done
  echo "web did not become ready; see $LOG_DIR/web.log" >&2
  exit 1
fi
