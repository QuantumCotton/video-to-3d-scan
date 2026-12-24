#!/bin/bash
# Parses logs/pipeline.log into a status JSON every 45 s and pushes it if STATUS_TARGET (user@host:/path) is set.
RUN="${RUN:-$HOME/scan}"
LOG=$RUN/logs/pipeline.log
OUT="${OUT:-/tmp/scan-status.json}"
RUNNER_START=${RUNNER_START:-$(stat -c %Y $RUN/runner.sh 2>/dev/null || date +%s)}

while true; do
  STAGE=$(cat $RUN/CURRENT_STAGE 2>/dev/null || echo "idle")
  TS=$(stat -c %Y $LOG 2>/dev/null || echo 0)
  NOW=$(date +%s)
  STALL=$(( NOW - TS ))

  # progress % from the latest densify/depth-map progress line (last carriage-return chunk)
  PCT=""
  LASTPROG=$(tr '\r' '\n' < "$LOG" 2>/dev/null | grep -oE '(depth-maps|Delaunay|Refine|texture|Selecting|Preparing)[^0-9]*[0-9.]+ ?%' | tail -1)
  if [ -n "$LASTPROG" ]; then
    PCT=$(echo "$LASTPROG" | grep -oE '[0-9.]+ ?%' | tail -1)
  fi

  DONE=""
  grep -q "GEOMETRY PIPELINE COMPLETE" "$LOG" && DONE="yes"
  FAIL=$(grep -c "FATAL" "$LOG" 2>/dev/null)

  # overall percent: stage weights (S0 5, S1 60, S2 10, S3 15, S4 10)
  case "$STAGE" in
    S0-interface)  OV=3 ;;
    S1-densify-RL2) OV=8 ;;
    S2-delaunay)   OV=68 ;;
    S3-refine)     OV=78 ;;
    S4-texture)    OV=93 ;;
    DONE-geometry) OV=100 ;;
    *) OV=0 ;;
  esac
  # add within-stage progress for densify
  if [ "$STAGE" = "S1-densify-RL2" ] && [ -n "$PCT" ]; then
    OV=$(python3 -c "print(int(8 + min(60, float('$PCT'.strip('%')) * 0.6)))")
  fi

  python3 - "$OUT" "$STAGE" "$OV" "$PCT" "$STALL" "$DONE" "$FAIL" <<'PYEOF'
import json, os, sys, time
out, stage, ov, pct, stall, done, fail = sys.argv[1:8]
data = {
  "run": os.environ.get("RUN_NAME", "scan"),
  "stage": stage,
  "overall_pct": int(ov or 0),
  "stage_pct": pct or "",
  "stall_s": int(stall),
  "done": done == "yes",
  "fatal": int(fail or 0),
  "updated": int(time.time()),
}
json.dump(data, open(out, "w"))
PYEOF
  if [ -n "${STATUS_TARGET:-}" ]; then scp -q -o ConnectTimeout=10 "$OUT" "$STATUS_TARGET" 2>/dev/null; fi
  [ "$DONE" = "yes" ] && break
  sleep 45
done
