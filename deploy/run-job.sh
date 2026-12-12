#!/usr/bin/env bash
# Runs a scheduled job, logs to logs/<job>.log, and sends a Telegram alert to
# ALERT_CHAT_ID (from .env) when it fails.
#
#   run-job.sh daily     fetch tomorrow, dbt build, source freshness
#   run-job.sh monthly   fetch next month, dbt build
set -uo pipefail
cd "$(dirname "$0")/.."

job=${1:?usage: run-job.sh daily|monthly}
mkdir -p logs
log="logs/$job.log"
env_value() { grep -E "^$1=" .env | head -1 | cut -d= -f2-; }
run() { uv run --no-sync --env-file .env "$@"; }
# Same lock file the bot uses around its own dbt builds.
dbt_locked() { flock /tmp/prayer-dbt.lock uv run --no-sync --env-file .env dbt "$@"; }

{
  echo "=== $(date -Is) $job"
  rc=0
  case "$job" in
    daily)
      run prayer-reminder fetch-daily || rc=1
      dbt_locked build || rc=1
      dbt_locked source freshness || rc=1
      ;;
    monthly)
      run prayer-reminder fetch-monthly || rc=1
      dbt_locked build || rc=1
      ;;
    *) echo "unknown job: $job"; rc=2 ;;
  esac
  echo "=== $(date -Is) $job exit $rc"
  exit $rc
} >>"$log" 2>&1
rc=$?

chat=$(env_value ALERT_CHAT_ID)
token=$(env_value TELEGRAM_BOT_TOKEN)
if [ "$rc" -ne 0 ] && [ -n "$chat" ] && [ -n "$token" ]; then
  curl -sS -m 20 -o /dev/null "https://api.telegram.org/bot${token}/sendMessage" \
    --data-urlencode "chat_id=${chat}" \
    --data-urlencode "text=⚠️ ${job} job failed (exit ${rc}) on $(hostname)
$(grep -E 'ERROR|FAIL|Error' "$log" | tail -n 8)

Full log: /opt/prayer/app/${log}"
fi
exit "$rc"
