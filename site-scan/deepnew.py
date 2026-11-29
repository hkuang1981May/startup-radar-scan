#!/usr/bin/env python3
"""Deep reports (existing deep.py pipeline, LOCAL Qwen) for new 值得做 picks from today's combined digest that have no deep report yet.
Cap per day (default 20). Output: out/deep-reports/<site>/<slug>.md (+ out/deep-reports/_meta/<site>/<slug>.json)."""
import json, os, re, sys, time, glob, argparse, shutil
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'lib'))
from common import *
import deep, websearch
from scan import SITES

def slugify(s):
    s = re.sub(r'[^a-z0-9]+', '-', (s or '').lower()).strip('-')
    return s[:60] or 'item'

def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--date', default=time.strftime('%Y-%m-%d')); ap.add_argument('--cap', type=int, default=20)
    ap.add_argument('--verdicts', default='值得做'); a = ap.parse_args(); date = a.date
    mp = os.path.join(OUT, 'sites', '_meta', f'combined-{date}.json')
    if not os.path.exists(mp): log('DEEP: no combined meta, nothing to do'); return
    picks = json.load(open(mp)).get('picks', [])
    ref = json.load(open(os.path.join(REF, 'ref-latest.json'))) if os.path.exists(os.path.join(REF, 'ref-latest.json')) else {'deep_reports': []}
    have_dom = {d['domain'] for d in ref['deep_reports'] if d.get('domain')} - {'apps.apple.com', 'play.google.com', 'github.com'}; have_name = {nz(d['name']) for d in ref['deep_reports'] if d.get('name')}
    for mf in glob.glob(os.path.join(OUT, 'deep-reports', '_meta', '*', '*.json')):
        m = json.load(open(mf)); 
        if dom(m.get('site')): have_dom.add(dom(m.get('site')))
        have_name.add(nz(m.get('name')))
    todo, skipped = [], []
    for p in picks:
        if (p.get('verdict') or '') not in a.verdicts.split(','): continue
        d = dom(p.get('url'))
        if d and re.search(r'^(apps\.apple\.com|play\.google\.com|github\.com)$', d): d = None  # store/repo hosts are shared, not a company id
        if (d and d in have_dom) or nz(p['name']) in have_name: skipped.append((p['name'], '已有深度报告')); continue
        if not p.get('url'): skipped.append((p['name'], '抓取数据里没有官网链接，跳过（不猜官网）')); continue
        todo.append(p)
    todo = todo[:a.cap]
    log(f'DEEP start todo={len(todo)} skipped={len(skipped)} {skipped}')
    WD = os.path.join(WORK, 'deepgen'); deep.REP = os.path.join(WD, 'reports'); deep.META = os.path.join(WD, 'meta'); deep.PAGES = os.path.join(WD, 'pages')
    os.makedirs(deep.PAGES, exist_ok=True)
    deep.format_search = websearch.format_search; deep.search_company = websearch.search_company
    websearch.build_xref(os.path.join(REF, 'xref-deep.json'))
    def revenue_line(rec):
        e = rec['entry']
        if e.get('revenue_or_metric'):
            return f"{e['revenue_or_metric']}（标注：{e.get('metric_basis') or '未标注'}，来源 {SITES[rec['source']][0]} {date} 抓取，按网站原文照抄）"
        return f"无数据（{SITES[rec['source']][0]} 没有给收入数字）"
    deep.revenue_line = revenue_line
    done = 0
    for i, p in enumerate(todo):
        if time_left() < 420: log('DEEP stop: deadline'); break
        slug = slugify(p['name'])
        rec = dict(source=p['site'], slug=slug, name=p['name'], website=p['url'], source_url=p.get('source_page_url'), verdict=p.get('verdict'),
                   phase=1, order=i, revenue_label_hint=p.get('metric_basis'),
                   entry=dict(site=SITES[p['site']][0], name=p['name'], one_liner=p.get('one_liner'), revenue_or_metric=p.get('revenue_or_metric'),
                              metric_basis=p.get('metric_basis'), website=p['url'], source_page_url=p.get('source_page_url'), combined_why=p.get('why'), also_in=p.get('in_ref')))
        try:
            f = deep.fetch_company(rec)
            try: f['search'] = websearch.search_company(rec, f.get('site'))
            except Exception as e: f['search'] = dict(items=[], attempts=[('搜索', '-', f'异常 {e}')], unavailable=[])
            m = deep.process(rec, f)
            src = os.path.join(deep.REP, rec['source'], slug + '.md'); txt = open(src).read()
            txt = txt.replace('数据集，2026-11-27 抓取，本次未重抓', f'站点 {date} 抓取（site-scan）')
            dst = os.path.join(OUT, 'deep-reports', rec['source'], slug + '.md'); os.makedirs(os.path.dirname(dst), exist_ok=True)
            open(dst, 'w').write(txt)
            md = os.path.join(OUT, 'deep-reports', '_meta', rec['source']); os.makedirs(md, exist_ok=True)
            shutil.copy(os.path.join(deep.META, rec['source'], slug + '.json'), os.path.join(md, slug + '.json'))
            done += 1
            log(f"DEEP DONE {done}/{len(todo)} {rec['source']}/{slug} {m['seconds']}s verdict={m['qwen'].get('结论')} badurl={len(m['bad_urls'])} badmoney={len(m['bad_money'])}")
        except SystemExit as e: log(f'DEEP abort: {e}'); raise
        except Exception as e: log(f"DEEP FAIL {rec['source']}/{slug}: {e}")
    # index of all site-scan deep reports
    rows = []
    for mf in sorted(glob.glob(os.path.join(OUT, 'deep-reports', '_meta', '*', '*.json'))):
        m = json.load(open(mf)); q = m.get('qwen') or {}
        rows.append(f"| {m.get('name')} | {m.get('source')} | {q.get('形态', '')} | {(q.get('收入') or '').replace('|', '/')}（{q.get('收入标注', '')}） | {q.get('结论', '')} | {m.get('done_at', '')[:10]} | [{m.get('slug')}]({m.get('source')}/{m.get('slug')}.md) |")
    open(os.path.join(OUT, 'deep-reports', 'site-scan-index.md'), 'w').write('# 15 站扫描新发现的深度报告\n\n本地 Qwen 生成；收入照抄各站原文并保留标注。\n\n| 公司 | 来源站 | 形态 | 收入（标注） | 结论（Qwen） | 日期 | 报告 |\n|---|---|---|---|---|---|---|\n' + '\n'.join(rows) + '\n') if rows else None
    log(f'DEEP ALL DONE new={done}')

if __name__ == '__main__': main()
