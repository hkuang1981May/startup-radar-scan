#!/bin/bash
# Restarts deep.py if it died before finishing (no cron). Stops itself when run.log ends with ALL DONE.
cd "$(dirname "$0")"
while true; do
  sleep 300
  tail -1 run.log | grep -q "ALL DONE" && exit 0
  pgrep -f "python3 deep.py" >/dev/null || { echo "$(date) watchdog restart" >> run.log; ./run.sh 99 >/dev/null; }
done
