#!/usr/bin/env python3
"""Write out/STATUS for the day's run."""
import json, os, sys, time, argparse
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'lib'))
from common import OUT
from scan import SITES
ap = argparse.ArgumentParser(); ap.add_argument('--date', required=True); ap.add_argument('--rc', default='0'); ap.add_argument('--started', default=''); a = ap.parse_args()
rows, ok, fail = [], 0, 0
for s in SITES:
    p = os.path.join(OUT, 'sites', s, f'{a.date}.json')
    if not os.path.exists(p): rows.append(f'{s}\tmissing\t0\t今天没跑到'); fail += 1; continue
    f = json.load(open(p)); good = f['status'] in ('ok', 'partial'); ok += good; fail += (not good)
    rows.append(f"{s}\t{f['status']}\t{f['count']}\t{f.get('fail_reason') or ''}")
comb = os.path.exists(os.path.join(OUT, 'sites', f'combined-{a.date}.md'))
deep = len([1 for d in os.listdir(os.path.join(OUT, 'deep-reports', '_meta')) for f in os.listdir(os.path.join(OUT, 'deep-reports', '_meta', d))
            if json.load(open(os.path.join(OUT, 'deep-reports', '_meta', d, f))).get('done_at', '').startswith(a.date)]) if os.path.isdir(os.path.join(OUT, 'deep-reports', '_meta')) else 0
state = 'DONE' if comb and ok >= 8 and str(a.rc) == '0' else 'FAILED'
txt = (f"date={a.date}\nstate={state}\nfinished_at={time.strftime('%Y-%m-%d %H:%M:%S %Z')}\nstarted_at={a.started}\nexit_code={a.rc}\n"
       f"sites_ok={ok}\nsites_fail={fail}\ncombined={'yes' if comb else 'no'}\nnew_deep_reports={deep}\n\nsite\tstatus\titems\tfail_reason\n" + '\n'.join(rows) + '\n')
open(os.path.join(OUT, 'STATUS'), 'w').write(txt); print(txt)
