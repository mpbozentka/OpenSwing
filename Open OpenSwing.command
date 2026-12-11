#!/bin/zsh
# Double-click to open the OpenSwing viewer.
cd "$(dirname "$0")" || exit 1

URL="http://127.0.0.1:8765/"
HEALTH_URL="http://127.0.0.1:8765/api/swings"
LOG="/tmp/openswing-launch.log"

if /usr/bin/curl -fsS -o /dev/null "$HEALTH_URL"; then
  open "$URL"
  exit 0
fi

: > "$LOG"
LAB_QUIET=1 /usr/bin/python3 serve.py 2>"$LOG" &
SERVER_PID=$!

READY=0
for i in {1..40}; do
  if /usr/bin/curl -fsS -o /dev/null "$HEALTH_URL"; then
    READY=1
    break
  fi
  if ! kill -0 "$SERVER_PID" 2>/dev/null; then
    break
  fi
  sleep 0.25
done

if (( READY == 1 )); then
  open "$URL"
  wait "$SERVER_PID"
  exit $?
fi

if kill -0 "$SERVER_PID" 2>/dev/null; then
  kill "$SERVER_PID" 2>/dev/null
fi

if grep -qiE "address already in use|errno 48" "$LOG" 2>/dev/null; then
  echo "OpenSwing could not start because another program is already using port 8765."
  echo "Close that program, or start OpenSwing on another port with:"
  echo "  python3 serve.py --port 8766"
else
  echo "OpenSwing could not start. Startup output was saved to $LOG:"
  if [[ -s "$LOG" ]]; then
    cat "$LOG"
  else
    echo "The server did not respond within 10 seconds."
  fi
fi
exit 1
