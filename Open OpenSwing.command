#!/bin/zsh
# Double-click to open the OpenSwing viewer.
cd "$(dirname "$0")"
if ! /usr/bin/curl -s -o /dev/null http://127.0.0.1:8765/viewer/; then
  LAB_QUIET=1 /usr/bin/python3 serve.py &
  sleep 1
fi
open http://127.0.0.1:8765/
wait
