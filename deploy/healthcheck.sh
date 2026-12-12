#!/usr/bin/env bash
# Run from cron every 5 minutes. The bot touches logs/sender.heartbeat after
# every successful sender run (once a minute). If it is older than MAX_AGE
# seconds, the bot is down, hung, or can't reach the database.
# Sends one Telegram alert when that starts and one when it recovers.
#
#   healthcheck.sh [MAX_AGE_SECONDS]   (default 300)
set -uo pipefail
cd "$(dirname "$0")/.."

max_age=${1:-300}
heartbeat=logs/sender.heartbeat
state_file=logs/health.state
env_value() { grep -E "^$1=" .env | head -1 | cut -d= -f2-; }

now=$(date +%s)
last=$(stat -c %Y "$heartbeat" 2>/dev/null || echo 0)
age=$((now - last))
status=up
[ "$age" -gt "$max_age" ] && status=down
previous=$(cat "$state_file" 2>/dev/null || echo up)
mkdir -p logs
echo "$status" > "$state_file"
[ "$status" = "$previous" ] && exit 0

if [ "$status" = down ]; then
  if [ "$last" -eq 0 ]; then since="never"; else since="$((age / 60)) min ago"; fi
  text="🔴 Prayer bot is DOWN on $(hostname): the reminder sender last ran ${since}.
Service: $(systemctl is-active prayer-bot)
Check: journalctl -u prayer-bot -n 50"
else
  text="🟢 Prayer bot is back up: the reminder sender is running again."
fi
echo "$(date -Is) $status" >> logs/health.log

chat=$(env_value ALERT_CHAT_ID)
token=$(env_value TELEGRAM_BOT_TOKEN)
[ -n "$chat" ] && [ -n "$token" ] && curl -sS -m 20 -o /dev/null \
  "https://api.telegram.org/bot${token}/sendMessage" \
  --data-urlencode "chat_id=${chat}" --data-urlencode "text=${text}"
exit 0
