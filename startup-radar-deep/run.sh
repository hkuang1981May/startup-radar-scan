#!/bin/bash
# Resumable runner. Usage: ./run.sh [phase-max]   (1=priority batch, 99=everything). Skips finished reports.
cd "$(dirname "$0")"
if pgrep -f "python3 deep.py" >/dev/null; then echo "already running (pid $(pgrep -f 'python3 deep.py'))"; exit 0; fi
nohup python3 deep.py --phase-max "${1:-99}" >> run.log 2>&1 &
echo "started pid $! ; tail -f $(pwd)/run.log"
