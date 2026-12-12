#!/usr/bin/env bash
# 卸载「每个交易日 19:30 强制回测」的 launchd 定时任务（macOS）
#
# 用法：./scripts/uninstall-backtest-schedule-macos.sh

set -euo pipefail

LABEL="com.daily-stock-analysis.backtest"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

launchctl bootout "gui/$UID/$LABEL" >/dev/null 2>&1 || true
if [[ -f "$PLIST" ]]; then
  rm -f "$PLIST"
  echo "已删除：$PLIST"
else
  echo "未找到 plist：$PLIST"
fi
echo "定时任务已停止（服务本身不受影响）"
