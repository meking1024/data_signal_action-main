#!/usr/bin/env bash
# Start the DSA web service in the background (macOS).
#
# Usage:
#   ./scripts/start-web-macos.sh
#   PYTHON_BIN=/path/to/python WEB_PORT=8000 ./scripts/start-web-macos.sh
#
# The process is detached from the launching session, so closing the terminal
# does not stop it. Stop it with ./scripts/stop-web-macos.sh.

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${WEB_PORT:-8000}"
LOG_DIR="$ROOT_DIR/logs"
PID_FILE="$LOG_DIR/web.pid"
LOG_FILE="$LOG_DIR/web.log"
MAX_LAUNCH_ATTEMPTS=6
mkdir -p "$LOG_DIR"

resolve_python() {
  if [[ -n "${PYTHON_BIN:-}" ]]; then
    echo "$PYTHON_BIN"
    return 0
  fi
  if [[ -x "$ROOT_DIR/.venv/bin/python" ]]; then
    echo "$ROOT_DIR/.venv/bin/python"
    return 0
  fi
  if [[ -x "$HOME/envlib/anconda3/anaconda3/envs/dsa-arm/bin/python" ]]; then
    echo "$HOME/envlib/anconda3/anaconda3/envs/dsa-arm/bin/python"
    return 0
  fi
  if command -v python3 >/dev/null 2>&1; then
    command -v python3
    return 0
  fi
  return 1
}

PYTHON="$(resolve_python)" || {
  echo "找不到可用的 python，请设置 PYTHON_BIN 后重试" >&2
  exit 1
}

existing_pid() {
  if [[ -f "$PID_FILE" ]]; then
    local pid
    pid="$(cat "$PID_FILE")"
    if [[ -n "$pid" ]] && ps -p "$pid" >/dev/null 2>&1; then
      echo "$pid"
      return 0
    fi
  fi
  ps -Ao pid,command | grep "main.py --serve-only" | grep -v grep | awk '{print $1}' | head -1
}

PORT_LISTENING() {
  lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1
}

HEALTHY() {
  curl -sS -m 3 "http://127.0.0.1:$PORT/api/health" 2>/dev/null | grep -q '"status":"ok"'
}

PID="$(existing_pid || true)"
if [[ -n "${PID:-}" ]]; then
  echo "服务已在运行 (PID $PID)，无需重复启动"
  exit 0
fi

launch_once() {
  "$PYTHON" - "$LOG_FILE" "$PYTHON" "$ROOT_DIR" <<'PY'
import subprocess
import sys

log_file, python_bin, cwd = sys.argv[1], sys.argv[2], sys.argv[3]
handle = open(log_file, "ab")
process = subprocess.Popen(
    [python_bin, "main.py", "--serve-only"],
    cwd=cwd,
    stdout=handle,
    stderr=handle,
    stdin=subprocess.DEVNULL,
    start_new_session=True,
)
print(process.pid)
PY
}

cd "$ROOT_DIR"

# 主源（本地 DuckDB）新鲜度提示：陈旧时 fetcher 会静默回退网络源，
# 启动时打一行提醒即可，不影响启动流程（D1 健康检查）。
"$PYTHON" "$ROOT_DIR/scripts/check-duckdb-freshness.py" 2>/dev/null || true

for attempt in $(seq 1 "$MAX_LAUNCH_ATTEMPTS"); do
  # A just-stopped instance can leave FIN_WAIT_2 sockets on the port; main.py's
  # bind probe has no SO_REUSEADDR, so wait for the listener to disappear.
  for _ in $(seq 1 10); do
    if ! PORT_LISTENING; then
      break
    fi
    sleep 1
  done

  NEW_PID="$(launch_once)"
  echo "$NEW_PID" > "$PID_FILE"
  if [[ "$attempt" -gt 1 ]]; then
    echo "第 $attempt 次启动尝试 (PID $NEW_PID)..."
  else
    echo "启动中 (PID $NEW_PID)，等待端口 $PORT 就绪..."
  fi

  for _ in $(seq 1 6); do
    sleep 3
    if HEALTHY; then
      echo "服务已就绪: http://127.0.0.1:$PORT (PID $NEW_PID)"
      exit 0
    fi
    if ! ps -p "$NEW_PID" >/dev/null 2>&1; then
      break
    fi
  done

  if ps -p "$NEW_PID" >/dev/null 2>&1; then
    echo "进程仍在启动中 (PID $NEW_PID)，但健康检查未通过，继续等待..."
    for _ in $(seq 1 20); do
      sleep 3
      if HEALTHY; then
        echo "服务已就绪: http://127.0.0.1:$PORT (PID $NEW_PID)"
        exit 0
      fi
    done
  fi

  if tail -30 "$LOG_FILE" | grep -q "FastAPI port is not available"; then
    echo "端口 $PORT 存在残留连接，${attempt}/${MAX_LAUNCH_ATTEMPTS} 次尝试失败，等待后重试..."
    sleep 10
    continue
  fi

  echo "启动失败，进程已退出。最近日志：" >&2
  tail -20 "$LOG_FILE" >&2
  rm -f "$PID_FILE"
  exit 1
done

echo "多次启动仍失败，请检查端口占用与 $LOG_FILE" >&2
lsof -nP -iTCP:"$PORT" >&2 || true
rm -f "$PID_FILE"
exit 1
