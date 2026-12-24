#!/bin/bash
# Render proof on a virtual display — real browser, real time, no debugging protocol, no GPU.
# Usage: xvfb_render_proof.sh <dir containing index.html> [out.png]
# Judges "did it paint" by screenshot size: an empty shell is small, a rendered scene is a big colourful PNG.
set -e
pkill -f "[X]vfb :93" 2>/dev/null || true
Xvfb :93 -screen 0 1680x945x24 >/tmp/xvfb93.log 2>&1 &
XPID=$!
sleep 2
export DISPLAY=:93
DIR="${1:?usage: xvfb_render_proof.sh <dir-with-index.html> [out.png]}"
OUT="${2:-/tmp/render_proof_xvfb.png}"
cd "$DIR"
(python3 -m http.server 8131 --bind 127.0.0.1 >/dev/null 2>&1 &) 
sleep 1
chromium-browser --no-sandbox --disable-gpu --enable-unsafe-swiftshader \
  --window-size=1680,945 --window-position=0,0 --start-fullscreen \
  --user-data-dir=/tmp/chrome-profile-93 \
  "http://127.0.0.1:8131/index.html" >/tmp/chrome93.log 2>&1 &
CPID=$!
# wait in REAL time for parse (up to ~3 min), polling the window title via xdotool
for i in $(seq 1 36); do
  sleep 5
  TITLE=$(xdotool getactivewindow getwindowname 2>/dev/null || echo "?")
  echo "t=$((i*5))s title=$TITLE"
  # chromium tab title changes only on <title>; our stamp is in-DOM — use pixel change check instead
  import -window root /tmp/probe_frame.png 2>/dev/null || true
  if [ -s /tmp/probe_frame.png ]; then
    SZ=$(stat -c%s /tmp/probe_frame.png)
    echo "  frame bytes: $SZ"
    # a rendered scene frame is a big colorful PNG; the empty shell is tiny/dark
    if [ "$SZ" -gt 120000 ]; then echo "FRAME LOOKS FULL — capturing final"; break; fi
  fi
done
sleep 4
import -window root $OUT
echo "=== final ==="
ls -la $OUT
kill $CPID $XPID 2>/dev/null || true
pkill -f "[h]ttp.server 8131" 2>/dev/null || true
true
