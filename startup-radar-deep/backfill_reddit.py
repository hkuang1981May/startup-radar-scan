#!/usr/bin/env python3
# Marks companies whose Reddit search was skipped (429) for regeneration. Run when pullpush recovers, then ./run.sh 99.
import json,glob,os
n=0
for f in glob.glob('pages/search__*'):
    s=json.load(open(f))
    if s.get('reddit_skipped') or any(a[0].startswith('Reddit') and ('失败' in a[2] or '限流' in a[2]) for a in s['attempts']):
        _,src,slug=os.path.basename(f)[:-5].split('__',2)
        mp=f'meta/{src}/{slug}.json'
        if os.path.exists(mp):
            m=json.load(open(mp)); m['v']=1; json.dump(m,open(mp,'w'),ensure_ascii=False,indent=1); os.remove(f); n+=1
print('marked',n)
