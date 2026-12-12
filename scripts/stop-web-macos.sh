#!/usr/bin/env bash
# Stop the DSA web service (macOS).
#
# Usage:
#   ./scripts/stop-web-macos.sh
#
# Sends SIGTERM first and falls back to SIGKILL after the grace period.

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${WEB_PORT:-8000}"
PID_FILE="$ROOT_DIR/logs/web.pid"
GRACE_SECONDS="${STOP_GRACE_SECONDS:-15}"

collect_pids() {
  local pids=""
  if [[ -f "$PID_FILE" ]]; then
    local pid
    pid="$(cat "$PID_FILE")"
    if [[ -n "$pid" ]] && ps -p "$pid" >/dev/null 2>&1; then
      pids="$pid"
    fi
  fi
  local scanned
  scanned="$(ps -Ao pid,command | grep "main.py --serve-only" | grep -v grep | awk '{print $1}')"
  for pid in $scanned; do
    if [[ " $pids " != *" $pid "* ]]; then
      pids="${pids:+$pids }$pid"
    fi
  done
  echo "$pids"
}

PIDS="$(collect_pids)"
if [[ -z "${PIDS// /}" ]]; then
  echo "服务未在运行"
  rm -f "$PID_FILE"
  exit 0
fi

echo "停止服务 (PID: $PIDS)..."
for pid in $PIDS; do
  kill "$pid" 2>/dev/null || true
done

for _ in $(seq 1 "$GRACE_SECONDS"); do
  still=""
  for pid in $PIDS; do
    if ps -p "$pid" >/dev/null 2>&1; then
      still="$pid"
      break
    fi
  done
  if [[ -z "$still" ]]; then
    break
  fi
  sleep 1
done

for pid in $PIDS; do
  if ps -p "$pid" >/dev/null 2>&1; then
    echo "PID $pid 未在 ${GRACE_SECONDS}s 内退出，强制终止"
    kill -9 "$pid" 2>/dev/null || true
  fi
done

sleep 2
rm -f "$PID_FILE"

if curl -sS -m 3 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
  echo "端口 $PORT 仍有响应，请手工检查" >&2
  exit 1
fi

echo "服务已停止，端口 $PORT 已释放"
