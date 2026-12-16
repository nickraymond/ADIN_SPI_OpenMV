#!/bin/bash
# Runs on the bench Pi: run_power.sh <board_script.py> [label]
# Logs the INA3221 while the board script runs; board lines are stamped with the same Pi monotonic clock.
# Env: PORT (board by-id path), CH (1), OUT (~/bench_power), MPREMOTE, PY, MAX_S (3600)
set -euo pipefail
SCRIPT=${1:?usage: run_power.sh <board_script.py> [label]}
LABEL=${2:-$(basename "$SCRIPT" .py)}
HERE=$(cd "$(dirname "$0")" && pwd)
VENV=$HOME/nereus-camera-test-rig/.venv/bin
MPREMOTE=${MPREMOTE:-$VENV/mpremote}; PY=${PY:-$VENV/python}; CH=${CH:-1}
if [ -z "${PORT:-}" ]; then
  shopt -s nullglob
  P=(/dev/serial/by-id/usb-MicroPython_* /dev/serial/by-id/usb-OpenMV_*)
  [ ${#P[@]} -eq 1 ] || { echo "run_power: ${#P[@]} OpenMV boards found; set PORT=/dev/serial/by-id/..." >&2; exit 1; }
  PORT=${P[0]}
fi
case "$PORT" in *Spotter*) echo "run_power: $PORT is the Spotter, not a camera" >&2; exit 1;; esac
if [ -e "$PORT" ] && fuser -s "$PORT" 2>/dev/null; then
  echo "run_power: $PORT is in use; ask its owner, do not kill it" >&2; exit 1
fi
RUN=${OUT:-$HOME/bench_power}/$(date -u +%Y%m%dT%H%M%SZ)_$LABEL
mkdir -p "$RUN"; cp "$SCRIPT" "$RUN/"
"$PY" "$HERE/log_power.py" --ch "$CH" --out "$RUN/power.csv" 2> "$RUN/logger.log" &
LOG=$!
trap 'kill $LOG 2>/dev/null || true' EXIT
sleep 5
kill -0 $LOG 2>/dev/null || { cat "$RUN/logger.log" >&2; exit 1; }
set +e
timeout "${MAX_S:-3600}" "$MPREMOTE" connect "$PORT" run "$SCRIPT" 2>&1 | "$PY" -u -c '
import sys, time
for line in sys.stdin:
    print("%.4f %s" % (time.monotonic(), line.rstrip()), flush=True)' | tee "$RUN/markers.txt"
RC=${PIPESTATUS[0]}
set -e
sleep 1
kill $LOG 2>/dev/null || true
wait $LOG || true
trap - EXIT
cat "$RUN/logger.log"
echo "run_power: board script rc=$RC, files in $RUN"
exit "$RC"
