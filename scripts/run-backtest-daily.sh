#!/usr/bin/env bash
# 每个交易日 19:30 强制回测（macOS）
#
# 行为：
#   1. 服务未运行时自动启动（scripts/start-web-macos.sh）
#   2. 用项目交易日历判断今天是否为 A 股交易日，非交易日直接跳过
#   3. POST /api/v1/backtest/run {"force": true}，强制重算所有可回测记录
#
# 用法：
#   ./scripts/run-backtest-daily.sh            # 正常执行
#   ./scripts/run-backtest-daily.sh --dry-run  # 只打印判定结果，不触发回测
#   PYTHON_BIN=/path/to/python WEB_PORT=8000 ./scripts/run-backtest-daily.sh
#
# 定时安装：./scripts/install-backtest-schedule-macos.sh

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${WEB_PORT:-8000}"
BASE_URL="http://127.0.0.1:$PORT"
LOG_DIR="$ROOT_DIR/logs"
LOG_FILE="$LOG_DIR/backtest-schedule.log"
DRY_RUN=0
if [[ "${1:-}" == "--dry-run" ]]; then
  DRY_RUN=1
fi
mkdir -p "$LOG_DIR"

log() {
  printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" | tee -a "$LOG_FILE"
}

resolve_python() {
  if [[ -n "${PYTHON_BIN:-}" ]]; then echo "$PYTHON_BIN"; return 0; fi
  if [[ -x "$ROOT_DIR/.venv/bin/python" ]]; then echo "$ROOT_DIR/.venv/bin/python"; return 0; fi
  if [[ -x "$HOME/envlib/anconda3/anaconda3/envs/dsa-arm/bin/python" ]]; then
    echo "$HOME/envlib/anconda3/anaconda3/envs/dsa-arm/bin/python"; return 0
  fi
  if command -v python3 >/dev/null 2>&1; then command -v python3; return 0; fi
  return 1
}

PYTHON="$(resolve_python)" || {
  log "找不到可用 python，请设置 PYTHON_BIN"
  exit 1
}

is_trading_day() {
  ( cd "$ROOT_DIR" && "$PYTHON" - <<'PY'
import sys
sys.path.insert(0, ".")
try:
    from src.core.trading_calendar import build_market_phase_context
    ctx = build_market_phase_context(market="cn")
    print("1" if ctx.is_trading_day else "0")
except Exception:
    # 日历不可用时按工作日兜底，避免漏跑
    from datetime import datetime
    print("1" if datetime.now().weekday() < 5 else "0")
PY
  )
}

service_ok() {
  curl -s -m 5 "$BASE_URL/api/health" | grep -q '"status"[[:space:]]*:[[:space:]]*"ok"'
}

TRADING="$(is_trading_day)"
if [[ "$TRADING" != "1" ]]; then
  log "非交易日，跳过回测"
  exit 0
fi

if ! service_ok; then
  log "服务未运行，尝试启动"
  if [[ "$DRY_RUN" == "1" ]]; then
    log "[dry-run] 跳过实际启动"
    exit 0
  fi
  "$ROOT_DIR/scripts/start-web-macos.sh" >>"$LOG_FILE" 2>&1 || {
    log "服务启动失败，本次回测跳过"
    exit 1
  }
  for _ in $(seq 1 20); do
    sleep 3
    if service_ok; then break; fi
  done
  if ! service_ok; then
    log "服务启动后仍未就绪，本次回测跳过"
    exit 1
  fi
fi

if [[ "$DRY_RUN" == "1" ]]; then
  log "[dry-run] 交易日 + 服务就绪，将执行强制回测"
  exit 0
fi

log "开始强制回测"
START_TS=$(date +%s)
RESPONSE="$(curl -s -m 1800 -X POST "$BASE_URL/api/v1/backtest/run" \
  -H 'Content-Type: application/json' \
  -d '{"force": true, "limit": 2000}')" || {
  log "回测请求失败（curl 退出码 $?）"
  exit 1
}
END_TS=$(date +%s)
log "回测完成，耗时 $((END_TS - START_TS))s，响应：$RESPONSE"
