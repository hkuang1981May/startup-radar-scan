#!/bin/bash
# Daily 15-site Startup Radar scan on hykuang-ZERO, LOCAL Qwen only (hk-router model "local").
# Started by systemd user timer site-scan.timer at 06:00 America/Los_Angeles. flock: no overlapping runs.
# Hard deadline: SCAN_MINUTES (default 72) after start -> finishes by ~07:15. Usage: ./run_daily.sh [YYYY-MM-DD]
cd "$(dirname "$(readlink -f "$0")")"
export TZ=America/Los_Angeles PATH=/usr/local/bin:/usr/bin:/bin:$HOME/.local/bin
exec 9>run.lock
if ! flock -n 9; then echo "$(date '+%F %T %Z') another run holds run.lock, exiting" >> run.log; exit 0; fi
DATE=${1:-$(date +%F)}; START=$(date '+%F %T %Z')
export SCAN_DEADLINE=$(( $(date +%s) + ${SCAN_MINUTES:-72} * 60 - 90 ))
PY=.venv/bin/python
left() { echo $(( SCAN_DEADLINE - $(date +%s) )); }
{
echo "===== $START run_daily start date=$DATE deadline=$(date -d @$SCAN_DEADLINE '+%T')"
for i in $(seq 1 30); do   # wait (not fail) if the router is down/restarting
  c=$(curl -s -m 5 -o /dev/null -w '%{http_code}' http://127.0.0.1:4000/v1/models); [ "$c" != "000" ] && break
  echo "$(date '+%T') hk-router not reachable, waiting 30s"; sleep 30
done
rc=0
timeout -k 30 $(left) $PY scan.py --date "$DATE" || rc=$?
if [ $(left) -gt 300 ]; then timeout -k 30 $(left) $PY combined.py --date "$DATE" || rc=$?; else echo "skip combined: deadline"; rc=124; fi
if [ $(left) -gt 420 ]; then timeout -k 30 $(left) $PY deepnew.py --date "$DATE" --cap 20 || echo "deepnew rc=$?"; else echo "skip deepnew: deadline"; fi
$PY status.py --date "$DATE" --rc $rc --started "$START"
./make_sync_tar.sh
echo "===== $(date '+%F %T %Z') run_daily end rc=$rc"
} >> run.log 2>&1
