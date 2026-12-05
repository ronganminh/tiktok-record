#!/usr/bin/env bash
# Trigger Kaggle Save Version for all 5 shards via Docker container (safe with flock).
# Crontab: 0 0,12 * * * /home/nduythanh/apps/tiktok-kaggle-manager/cron_trigger.sh
set -u
DIR="$(cd "$(dirname "$0")" && pwd)"
LOG="$DIR/data/cron.log"
LOCK="$DIR/data/.cron.lock"
mkdir -p "$DIR/data"

exec 9>"$LOCK"
flock -n 9 || { echo "$(date '+%F %T') previous cron run still active, skipped" >> "$LOG"; exit 0; }

{
  echo "===== $(date '+%F %T') CRON TRIGGER START ====="
  docker exec tiktok-kaggle-manager python3 /app/trigger_kaggle.py --all --source cron
  echo "===== $(date '+%F %T') CRON TRIGGER DONE (exit $?) ====="
} >> "$LOG" 2>&1
