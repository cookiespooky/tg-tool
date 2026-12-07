#!/bin/bash
# Example macOS scheduler: run configurable bot commands once a minute.
#   schedulers/macos-answer.sh /path/to/storage
#   schedulers/macos-answer.sh /path/to/storage --remove
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
CODE="$(cd "$HERE/.." && pwd)"
export TG_TOOL_ROOT="${1:-${TG_TOOL_ROOT:-}}"
[ -n "$TG_TOOL_ROOT" ] || { echo "a storage folder is needed" >&2; exit 2; }
TG_TOOL_ROOT="$(cd "$TG_TOOL_ROOT" && pwd)"
LABEL="tg-tool.bot-answer"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/$LABEL.log"

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
if [ "${2:-}" = "--remove" ]; then
  rm -f "$PLIST"
  echo "job $LABEL removed"
  exit 0
fi

CONF_ENV=""
[ -n "${TG_TOOL_CONF:-}" ] && CONF_ENV="<key>TG_TOOL_CONF</key><string>$TG_TOOL_CONF</string>"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$CODE/bin/tg-tool</string>
    <string>bot</string>
    <string>answer</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>TG_TOOL_ROOT</key><string>$TG_TOOL_ROOT</string>
    $CONF_ENV
  </dict>
  <key>StartInterval</key><integer>60</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
PL
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "job $LABEL installed: once a minute, log — $LOG"
"$CODE/bin/tg-tool" bot answer || true
