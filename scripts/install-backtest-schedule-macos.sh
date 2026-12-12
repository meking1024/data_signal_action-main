#!/usr/bin/env bash
# 安装「每个交易日 19:30 强制回测」的 launchd 定时任务（macOS）
#
# 用法：
#   ./scripts/install-backtest-schedule-macos.sh
#   BACKTEST_HOUR=19 BACKTEST_MINUTE=30 ./scripts/install-backtest-schedule-macos.sh
#
# 说明：
#   - launchd 每天 19:30 触发 scripts/run-backtest-daily.sh
#   - 脚本内部用交易日历判断，非交易日自动跳过
#   - 日志：logs/backtest-schedule.log

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HOUR="${BACKTEST_HOUR:-19}"
MINUTE="${BACKTEST_MINUTE:-30}"
LABEL="com.daily-stock-analysis.backtest"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
SCRIPT="$ROOT_DIR/scripts/run-backtest-daily.sh"

if [[ ! -x "$SCRIPT" ]]; then
  chmod +x "$SCRIPT"
fi
mkdir -p "$HOME/Library/LaunchAgents" "$ROOT_DIR/logs"

cat > "$PLIST" <<PLIST_EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>$SCRIPT</string>
  </array>
  <key>WorkingDirectory</key>
  <string>$ROOT_DIR</string>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key>
    <integer>$HOUR</integer>
    <key>Minute</key>
    <integer>$MINUTE</integer>
  </dict>
  <key>StandardOutPath</key>
  <string>$ROOT_DIR/logs/backtest-launchd.out.log</string>
  <key>StandardErrorPath</key>
  <string>$ROOT_DIR/logs/backtest-launchd.err.log</string>
  <key>RunAtLoad</key>
  <false/>
</dict>
</plist>
PLIST_EOF

launchctl bootout "gui/$UID/$LABEL" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$UID" "$PLIST"
launchctl enable "gui/$UID/$LABEL"

echo "已安装定时任务：$LABEL"
echo "触发时间：每天 $HOUR:$(printf '%02d' "$MINUTE")（非交易日由脚本自动跳过）"
echo "查看状态：launchctl print gui/$UID/$LABEL | head -20"
echo "查看日志：tail -f $ROOT_DIR/logs/backtest-schedule.log"
