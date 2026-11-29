#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$(readlink -f "$0")")"
export TZ=America/Los_Angeles
export PATH=/usr/local/bin:/usr/bin:/bin:$HOME/.local/bin

# Locking
exec 200>run.lock
if ! flock -n 200; then
    echo "[$(date '+%F %T %Z')] run_daily.sh: lock held, skipping" >> run.log
    exit 0
fi

DATE=${1:-$(date +%F)}
shift || true

# Wait for local router (up to 30 * 30s)
ROUTER_UP=0
for i in $(seq 1 30); do
    code=$(curl -s -m 5 -o /dev/null -w '%{http_code}' http://127.0.0.1:4000/v1/models 2>/dev/null || echo "000")
    if [[ "$code" != "000" ]]; then
        ROUTER_UP=1
        break
    fi
    sleep 30
done

if [[ "$ROUTER_UP" -eq 0 ]]; then
    echo "[$(date '+%F %T %Z')] run_daily.sh: router not available after 30 retries" >> run.log
    exit 1
fi

echo "===== $(date '+%F %T %Z') run_daily start" >> run.log

# Run scan
rc=0
timeout -k 30 ${SCAN_MINUTES:-45}m python3 trends_scan.py --date "$DATE" "$@" >> run.log 2>&1 || rc=$?

# Mirror reports if possible
if [[ -f "reports/$DATE.md" ]]; then
    MIRROR_DIR="/workspace/startup-radar/trends"
    if [[ -d "$MIRROR_DIR" && -w "$MIRROR_DIR" ]]; then
        cp -f "reports/$DATE.md" "$MIRROR_DIR/" 2>/dev/null || true
        cp -f "reports/$DATE.json" "$MIRROR_DIR/" 2>/dev/null || true
    fi
    
    if [[ -n "${EXPORT_DIR:-}" ]]; then
        mkdir -p "$EXPORT_DIR" 2>/dev/null || true
        cp -f "reports/$DATE.md" "$EXPORT_DIR/" 2>/dev/null || true
        cp -f "reports/$DATE.json" "$EXPORT_DIR/" 2>/dev/null || true
    fi
fi

echo "===== $(date '+%F %T %Z') run_daily end rc=$rc" >> run.log
exit $rc
