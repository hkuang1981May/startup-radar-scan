#!/usr/bin/env python3
"""List companies whose pages failed to fetch (for a later browser pass). Writes failures.md / failures.json"""
import json,glob
out=[]
for f in glob.glob('meta/*/*.json'):
    m=json.load(open(f))
    hp=[x for x in m['failed'] if x[0]=='首页']
    nosite=not m['site']
    pricing_missing=not any(True for _ in [0]) 
    if hp or nosite or m['pages_ok']==0 or m['failed']:
        out.append(dict(source=m['source'],slug=m['slug'],name=m['name'],site=m['site'],
            level='no-site' if nosite else ('homepage-failed' if hp else 'subpage-failed'),failed=m['failed'],order=m['order']))
out.sort(key=lambda x:({'no-site':0,'homepage-failed':1,'subpage-failed':2}[x['level']],x['order']))
json.dump(out,open('failures.json','w'),ensure_ascii=False,indent=1)
L=['# 抓取失败清单（供之后浏览器补抓）','']
import collections
c=collections.Counter(x['level'] for x in out); L.append(f"共 {len(out)} 家：{dict(c)}。no-site=原数据没有官网；homepage-failed=首页打不开；subpage-failed=首页开了，但定价/功能页打不开（多数只是站点没有这个路径，404）。",'') if False else None
L.append(f"共 {len(out)} 家：{dict(c)}。no-site=原数据没有官网；homepage-failed=首页打不开；subpage-failed=首页打开了，但定价/功能页 404 或无效（多数只是站点没有这个路径）。"); L.append('')
L.append('| 来源 | 公司 | 级别 | 官网 | 失败页面 |'); L.append('|---|---|---|---|---|')
for x in out:
    L.append(f"| {x['source']} | {x['name']} | {x['level']} | {x['site'] or ''} | "+'；'.join(f"{a[0]} {a[2]}" for a in x['failed']).replace('|','/')+' |')
open('failures.md','w').write('\n'.join(L)+'\n')
print(len(out),dict(c))
