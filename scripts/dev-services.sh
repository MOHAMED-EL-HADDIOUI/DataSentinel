#!/usr/bin/env bash
# Local development helper: start/stop/restart API, Celery worker and beat.
# Usage: scripts/dev-services.sh {start|stop|restart} [api|worker|beat|all]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_DIR="${DATASENTINEL_LOG_DIR:-/data/tmp/opencode}"
PID_DIR="$LOG_DIR/pids"
mkdir -p "$LOG_DIR" "$PID_DIR"
cd "$ROOT"

stop_one() {
  local name="$1"
  if [[ -f "$PID_DIR/$name.pid" ]]; then
    local pid
    pid="$(cat "$PID_DIR/$name.pid")"
    if kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
      for _ in $(seq 1 20); do kill -0 "$pid" 2>/dev/null || break; sleep 0.25; done
      kill -9 "$pid" 2>/dev/null || true
    fi
    rm -f "$PID_DIR/$name.pid"
  fi
}

start_one() {
  local name="$1"
  case "$name" in
    api)
      nohup .venv/bin/uvicorn datasentinel_api.main:create_app --factory --host 127.0.0.1 --port 8000 \
        > "$LOG_DIR/api.log" 2>&1 &
      echo $! > "$PID_DIR/api.pid" ;;
    worker)
      nohup .venv/bin/celery -A datasentinel_worker.celery_app:celery_app worker \
        -Q datasentinel --loglevel=INFO --concurrency=2 > "$LOG_DIR/worker.log" 2>&1 &
      echo $! > "$PID_DIR/worker.pid" ;;
    beat)
      nohup .venv/bin/celery -A datasentinel_worker.celery_app:celery_app beat \
        --loglevel=INFO --schedule="$LOG_DIR/celerybeat-schedule" > "$LOG_DIR/beat.log" 2>&1 &
      echo $! > "$PID_DIR/beat.pid" ;;
  esac
}

cmd="${1:-restart}"
target="${2:-all}"
names=()
if [[ "$target" == "all" ]]; then names=(api worker beat); else names=("$target"); fi

if [[ "$cmd" == "stop" || "$cmd" == "restart" ]]; then
  for n in "${names[@]}"; do stop_one "$n"; done
fi
if [[ "$cmd" == "start" || "$cmd" == "restart" ]]; then
  for n in "${names[@]}"; do start_one "$n"; done
  sleep 2
fi
if [[ "$cmd" == "restart" || "$cmd" == "start" ]]; then
  for n in "${names[@]}"; do
    echo "$n: pid $(cat "$PID_DIR/$n.pid") log $LOG_DIR/$n.log"
  done
fi
