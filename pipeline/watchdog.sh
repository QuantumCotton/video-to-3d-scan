#!/bin/bash
# Pipeline watchdog: stall detection (20 min without log writes) + bounded restart from checkpoint + alerts.
# Alerts go through an "alert.sh <message>" hook placed next to this script (not included — wire your own).
# Run from cron every 5 minutes. It only acts while a stage is marked in CURRENT_STAGE.
RUN="${RUN:-$HOME/scan}"
LOG=$RUN/logs/pipeline.log
STATE="$RUN/watchdog.state"
[ -f $STATE ] || echo "restarts=0" > $STATE
. $STATE

STALL_LIMIT=1200   # 20 min no log-writes = stuck
RESTARTS_MAX=3

# only act while pipeline is in flight
[ -f $RUN/CURRENT_STAGE ] || exit 0

NOW=$(date +%s)
TS=$(stat -c %Y $LOG 2>/dev/null || echo $NOW)
AGE=$(( NOW - TS ))

grep -q "GEOMETRY PIPELINE COMPLETE" "$LOG" && exit 0

if [ $AGE -gt $STALL_LIMIT ]; then
  if [ "$restarts" -ge "$RESTARTS_MAX" ]; then
    "$RUN/alert.sh" "🚨 Pipeline: stalled >20min and restart budget ($RESTARTS_MAX) exhausted. Stage: $(cat $RUN/CURRENT_STAGE 2>/dev/null). Needs a human."
    echo "restarts=$((restarts+1)) alerted_stall=yes" > $STATE
    exit 0
  fi
  # kill stuck densify exec + relaunch runner (checkpoints make it resume)
  "$RUN/alert.sh" "🔁 Pipeline stalled (${AGE}s quiet, stage $(cat $RUN/CURRENT_STAGE 2>/dev/null)). Restarting from checkpoint (attempt $((restarts+1))/$RESTARTS_MAX)."
  pkill -f "DensifyPointCloud|RefineMesh|TextureMesh|DelaunayMesh|InterfaceCOLMAP" 2>/dev/null
  echo "restarts=$((restarts+1)) last_restart=$NOW" > $STATE
  RUNNER_START=$(date +%s) nohup bash $RUN/runner.sh >> $RUN/logs/pipeline.log 2>&1 &
fi

# OOM / crash detection: runner.sh not running but stage still marked
if ! pgrep -f "$RUN/runner.sh" >/dev/null 2>&1; then
  if [ "$restarts" -lt "$RESTARTS_MAX" ]; then
    "$RUN/alert.sh" "🔁 Pipeline runner died (stage $(cat $RUN/CURRENT_STAGE 2>/dev/null)). Relaunching from checkpoint (attempt $((restarts+1))/$RESTARTS_MAX)."
    echo "restarts=$((restarts+1)) last_restart=$NOW" > $STATE
    RUNNER_START=$(date +%s) nohup bash $RUN/runner.sh >> $RUN/logs/pipeline.log 2>&1 &
  fi
fi
