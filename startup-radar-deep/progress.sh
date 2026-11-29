#!/bin/bash
cd "$(dirname "$0")"
pgrep -f "python3 deep.py" >/dev/null && echo "RUNNING pid $(pgrep -f 'python3 deep.py')" || echo "NOT RUNNING"
for s in trustmrr bizpeel producthunt columbus arrfounder; do printf "%-12s %s\n" $s "$(ls reports/$s 2>/dev/null | grep -c '\.md$')"; done
echo "total $(find reports -name '*.md' | wc -l) / $(python3 -c "import json;print(len(json.load(open('manifest.json'))))")"
grep -c FAIL run.log | sed 's/^/FAIL lines: /'; tail -3 run.log
