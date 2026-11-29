#!/usr/bin/env python3
"""Cross-site daily digest written by LOCAL Qwen: out/sites/combined-<DATE>.md (+ out/sites/_meta/combined-<DATE>.json picks).
Post-check: every URL and $ amount in the Qwen text must appear in today's scraped data (or the cross-ref lines given to it)."""
import json, os, re, sys, time, glob, argparse
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'lib'))
from common import *
from deep import URL_RE, MONEY_RE, money_ok
from scan import SITES

CAPS = {'mszmj': 35, 'vaqira': 25, 'stringers': 35, 'indiehackers': 20, 'neewp': 20, 'bootstraparena': 15, 'saasearch': 15, 'xfoundry': 12,
        'starterstory': 12, 'acquire': 12, 'betalist': 12, 'uneed': 12, 'hn-show': 12, 'mrrsignal': 5, 'komako': 0}

def load_ref():
    p = os.path.join(REF, 'ref-latest.json')
    if not os.path.exists(p): return dict(entries=[], deep_reports=[], files={}, generated=None)
    return json.load(open(p))

def load_sites(date):
    out = {}
    for s in SITES:
        p = os.path.join(OUT, 'sites', s, f'{date}.json')
        if os.path.exists(p): out[s] = json.load(open(p))
    return out

def rank_score(site, it):
    e = it.get('extra') or {}
    if site == 'mszmj': return -(e.get('rev_30d') or 0)
    if site == 'hn-show':
        m = re.match(r'(\d+) points', it.get('revenue_or_metric') or ''); return -int(m.group(1)) if m else 0
    if site == 'stringers': return (0 if e.get('list') == '爆款单品' else 1, -(e.get('follow') or 0))
    return 0

def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--date', default=time.strftime('%Y-%m-%d')); a = ap.parse_args(); date = a.date
    sites = load_sites(date); ref = load_ref()
    rdom, rname = {}, {}
    for e in ref['entries']:
        if e.get('domain'): rdom.setdefault(e['domain'], []).append(e)
        if e.get('name') and len(nz(e['name'])) >= 5: rname.setdefault(nz(e['name']), []).append(e)
    deep_dom = {d['domain'] for d in ref['deep_reports'] if d.get('domain')}; deep_name = {nz(d['name']) for d in ref['deep_reports'] if d.get('name')}
    deep_by = {}
    for d in ref['deep_reports']:
        if d.get('domain'): deep_by[d['domain']] = d
        if d.get('name'): deep_by.setdefault(nz(d['name']), d)
    # group across sites
    name2dom = {}
    for s, f in sites.items():
        for it in f['items']:
            d = dom(it.get('url'))
            if d and not re.search(r'apps\.apple|play\.google|github\.com', d): name2dom.setdefault(nz(it['name']), d)
    groups = {}
    for s, f in sites.items():
        for it in f['items']:
            d = dom(it.get('url'))
            if d and re.search(r'apps\.apple|play\.google|github\.com', d): d = None
            gk = d or name2dom.get(nz(it['name'])) or ('name:' + nz(it['name']))
            it['_gk'] = gk; groups.setdefault(gk, []).append((s, it))
    def refs_for(gk, it):
        r = list(rdom.get(gk, [])) if not gk.startswith('name:') else []
        if not r and len(nz(it['name'])) >= 5: r = list(rname.get(nz(it['name']), []))
        return r
    def in_deep(gk, it): return (not gk.startswith('name:') and gk in deep_dom) or nz(it['name']) in deep_name
    multi = []
    for gk, lst in groups.items():
        ss = sorted({s for s, _ in lst})
        rr = refs_for(gk, lst[0][1])
        if len(ss) >= 2: multi.append((gk, lst, ss, rr))
    multi.sort(key=lambda x: (-len(x[2]), -len(x[3])))
    # candidate pool (new today; on a baseline day: each site's top items)
    cand = []; cid = 0
    for s, f in sites.items():
        d = f.get('diff') or {}
        its = f['items']
        if d.get('baseline') is False: its = [it for it in its if it['key'] in set(d.get('new', []))]
        its = sorted(its, key=lambda it: rank_score(s, it))
        if s == 'mszmj': its = [it for it in its if not refs_for(it['_gk'], it) and not (it.get('extra') or {}).get('funding')]
        n = 0
        for it in its:
            if n >= CAPS.get(s, 10): break
            if in_deep(it['_gk'], it): continue
            cid += 1; n += 1
            cand.append(dict(id=f'C{cid}', site=s, it=it, refs=refs_for(it['_gk'], it), nsites=len({x for x, _ in groups[it['_gk']]})))
    # digest text for Qwen (no URLs given, so it has none to copy)
    L = [f'日期：{date}（太平洋时间）。今天扫描了 {len(sites)} 个站。', '', '## 各站抓取情况']
    for s, f in sites.items():
        d = f.get('diff') or {}
        dd = '基线（第一次抓）' if d.get('baseline') else (f"新增 {len(d.get('new', []))}，消失 {len(d.get('removed', []))}，数字变化 {len(d.get('metric_changed', []))}" if d.get('baseline') is False else '无差异数据')
        L.append(f"- {SITES[s][0]}：{f['status']}，{f['count']} 条，{dd}" + (f"，失败原因：{f['fail_reason']}" if f.get('fail_reason') else ''))
    L += ['', '## 在两个以上站同时出现的产品（程序按域名/名称匹配）']
    for gk, lst, ss, rr in multi[:40]:
        it = lst[0][1]
        mets = '；'.join(f"{SITES[s][0]}: {x.get('revenue_or_metric') or '无数字'}（{x.get('metric_basis')}）" for s, x in lst[:4])
        L.append(f"- {it['name']}（{gk.replace('name:', '')}）出现在 {len(ss)} 站：{mets}" + (f"；已有数据：{'、'.join(sorted({e['source'] for e in rr}))}" if rr else ''))
    L += ['', '## 候选新发现（每条有编号；已有深度报告的公司已排除）']
    for c in cand:
        it = c['it']; ol = (it.get('one_liner') or '')[:90]
        rr = c['refs']; rtxt = ('；已在：' + '、'.join(sorted({f"{e['source']}({e.get('rev') or '无收入'})" for e in rr}))) if rr else '；已有数据里没有'
        L.append(f"- [{c['id']}] [{SITES[c['site']][0]}] {it['name']} | {ol} | {it.get('revenue_or_metric') or '无数字'}（{it.get('metric_basis')}）| 出现在 {c['nsites']} 站{rtxt}")
    digest = '\n'.join(L)
    os.makedirs(os.path.join(OUT, 'sites', '_meta'), exist_ok=True)
    open(os.path.join(WORK, f'combined-digest-{date}.txt'), 'w').write(digest)
    sysmsg = ('你是严谨的中文创业雷达分析师，读者是一个想找“一个人能做、能赚钱”的小产品方向的独立开发者。只根据给你的数据写，'
              '铁律：1. 不编任何数字、链接、产品名；数字只能照抄数据里的原文并保留它的标注（验证/自报/估算/未标注）。2. 正文不要写任何网址。'
              '3. 推断的内容在句尾标“（推断）”。4. HN 票数、BetaList/Uneed 票数不是收入，不能说成收入。5. 不要开场白和套话。')
    user = digest + '''

请写今天的创业雷达综合日报（中文 Markdown），严格用这些二级标题：
## 今日要点
（3-5 条）
## 多站同时出现的产品
（挑最值得说的，说明在哪几个站、各站数字和标注、和已有数据的关系）
## 同一方向扎堆冒出的赚钱产品
（把候选里方向相近、都有收入数字的产品归成 2-5 个方向，每个方向列出产品名和数字；只有票数没有收入的单独说明）
## 最适合一个人做的新发现
（从候选里挑 5-10 个，每个写：产品名 [编号]、做什么、数字（标注）、为什么一个人能做、怎么切入（推断））
## 和已有数据的交叉比对
（哪些在 TrustMRR/BizPeel/Columbus/ARR Founder/Product Hunt 里已经有、数字是否一致；哪些是全新的）
## 风险和数据缺口
（打不开的站、只有自报或估算数字的地方）

最后单独输出一个 ```json 代码块：{"picks": [{"id": "候选编号", "verdict": "值得做/可以试/不建议", "why": "一句话"}]}，picks 就是“最适合一个人做的新发现”里的那些，编号必须来自候选列表。'''
    msgs = [{'role': 'system', 'content': sysmsg}, {'role': 'user', 'content': user}]
    content, model, usage = qwen(msgs, max_tokens=7000, temperature=0.4)
    corpus = digest + '\n' + '\n'.join(json.dumps(f, ensure_ascii=False) for f in sites.values())
    nums = set(re.findall(r'\d+(?:\.\d+)?', corpus.replace(',', '')))
    allowed = set()
    for f in sites.values():
        for p in f['pages']: allowed |= {p.get('url'), p.get('final')}
        for it in f['items']: allowed |= {it.get('url'), it.get('source_page_url')}
    alln = {re.sub(r'^https?://(www\.)?', '', u).rstrip('/') for u in allowed if u}
    def check(txt):
        bu = [u for u in set(URL_RE.findall(txt)) if re.sub(r'^https?://(www\.)?', '', u).rstrip('/.') not in alln]
        bm = [m.group(0).strip() for m in MONEY_RE.finditer(txt) if not money_ok(m.group(1), m.group(2), nums, corpus)]
        cids = {c['id'] for c in cand}
        bid = [x for x in set(re.findall(r'\bC\d+\b', txt)) if x not in cids]
        return sorted(set(bu)), sorted(set(bm)), sorted(bid)
    def split(c):
        m = list(re.finditer(r'```json\s*(\{.*?\})\s*```', c, re.S)); meta = {}
        if m:
            try: meta = json.loads(m[-1].group(1))
            except Exception: meta = extract_json(m[-1].group(1), '{') or {}
            c = c[:m[-1].start()].rstrip()
        return c, meta
    body, meta = split(content); bu, bm, bid = check(content); retried = False
    if bu or bm or bid:
        fb = ('上一版有未核实内容，请修正后完整重写（格式不变，包括最后的 json 块）：\n' + (f'- 删掉这些网址：{bu}\n' if bu else '')
              + (f'- 这些金额在数据里找不到，删掉或改成数据原文里的金额：{bm}\n' if bm else '') + (f'- 这些编号不在候选列表里：{bid}\n' if bid else ''))
        c2, model, _ = qwen(msgs + [{'role': 'assistant', 'content': content}, {'role': 'user', 'content': fb}], max_tokens=7000, temperature=0.3)
        retried = True; b2, m2 = split(c2); bu2, bm2, bid2 = check(c2)
        if len(bu2) + len(bm2) + len(bid2) <= len(bu) + len(bm) + len(bid): body, meta, bu, bm, bid = b2, (m2 or meta), bu2, bm2, bid2
    for u in bu: body = body.replace(u, '[链接已移除：不在抓取数据里]')
    for b in sorted(bm, key=len, reverse=True): body = re.sub(re.escape(b) + r'(?![\d.,])', b + '（⚠️未在抓取数据里核到）', body)
    if not (meta.get('picks') or []):
        sec = body.split('## 最适合一个人做的新发现', 1)[-1].split('\n## ', 1)[0] if '## 最适合一个人做的新发现' in body else ''
        ids = list(dict.fromkeys(re.findall(r'\bC\d+\b', sec)))
        log(f'  picks json missing; ids in section: {ids}; asking Qwen for the json only')
        try:
            c3, _, _ = qwen(msgs + [{'role': 'assistant', 'content': body}, {'role': 'user', 'content':
                '只输出一个 ```json 代码块，不要别的文字：{"picks": [{"id": "候选编号", "verdict": "值得做/可以试/不建议", "why": "一句话"}]}，picks 就是你上面“最适合一个人做的新发现”里的那些产品' + (f'（编号：{ids}）' if ids else '') + '。'}], max_tokens=2000, temperature=0.2)
            meta = extract_json(c3, '{') or {}
        except RouterAbort: raise
        except Exception as e: log(f'  picks follow-up failed: {e}')
        if not (meta.get('picks') or []) and ids: meta = {'picks': [{'id': i, 'verdict': None, 'why': '（模型没给结论）'} for i in ids]}
    cmap = {c['id']: c for c in cand}
    picks = []
    for p in (meta.get('picks') or []):
        c = cmap.get(str(p.get('id', '')).strip())
        if not c: continue
        it = c['it']
        picks.append(dict(id=c['id'], site=c['site'], name=it['name'], url=it.get('url'), source_page_url=it.get('source_page_url'), one_liner=it.get('one_liner'),
                          revenue_or_metric=it.get('revenue_or_metric'), metric_basis=it.get('metric_basis'), verdict=p.get('verdict'), why=p.get('why'),
                          in_ref=sorted({e['source'] for e in c['refs']})))
    # appendix (program-generated, real links only)
    A = ['', '---', '', '## 附：新发现的链接（程序从抓取数据生成）', '', '| 编号 | 产品 | 站 | 数字（标注） | 官网 | 来源页 | Qwen 结论 |', '|---|---|---|---|---|---|---|']
    for p in picks:
        A.append(f"| {p['id']} | {p['name']} | {SITES[p['site']][0]} | {(p['revenue_or_metric'] or '无').replace('|', '/')}（{p['metric_basis']}） | {p['url'] or '无'} | {p['source_page_url'] or '无'} | {p.get('verdict') or ''} |")
    A += ['', '## 附：多站重合清单（程序匹配，前 30）', '']
    for gk, lst, ss, rr in multi[:30]:
        A.append(f"- {lst[0][1]['name']}（{gk.replace('name:', '')}）：" + '；'.join(f"{SITES[s][0]} {x.get('revenue_or_metric') or '无数字'}（{x.get('metric_basis')}）" for s, x in lst[:5])
                 + (f"；已有数据：{'、'.join(sorted({e['source'] for e in rr}))}" if rr else '') + (f"；已有深度报告：{deep_by[gk]['path']}" if gk in deep_by else ''))
    A += ['', '## 附：各站抓取情况', '', '| 站 | 状态 | 条数 | 差异 | 失败原因 |', '|---|---|---|---|---|']
    for s in SITES:
        f = sites.get(s)
        if not f: A.append(f'| {SITES[s][0]} | 未运行 | 0 | - | 今天没跑到 |'); continue
        d = f.get('diff') or {}
        dd = '基线' if d.get('baseline') else (f"+{len(d.get('new', []))} / -{len(d.get('removed', []))} / 变{len(d.get('metric_changed', []))}" if d.get('baseline') is False else '-')
        A.append(f"| {SITES[s][0]} | {f['status']} | {f['count']} | {dd} | {(f.get('fail_reason') or '').replace('|', '/')} |")
    A += ['', '## 自动校验', '']
    A.append('- 链接和金额校验通过。' if not bu and not bm else (f"- 已移除未核实链接：{bu}\n" if bu else '') + (f"- 未在抓取数据里核到的金额（正文已标 ⚠️）：{bm}" if bm else ''))
    if bid: A.append(f'- 正文里有不存在的候选编号：{bid}')
    if retried: A.append('- 第一版有未核实内容，已让模型重写一次。')
    A.append(f"- 交叉比对用的已有数据：{ref.get('files')}（box 上生成于 {ref.get('generated')}），已有深度报告 {len(ref['deep_reports'])} 份。")
    head = (f"# 创业雷达 · 15 站综合日报 {date}\n\n> 由 hykuang-ZERO 本地 {model} 生成（{time.strftime('%Y-%m-%d %H:%M')} PT）。数字均照抄各站原文并保留标注；"
            f"“推断”是模型判断。候选 {len(cand)} 个，多站重合 {len(multi)} 个。\n\n")
    md = head + body.strip() + '\n' + '\n'.join(A) + '\n'
    p = os.path.join(OUT, 'sites', f'combined-{date}.md')
    open(p + '.tmp', 'w').write(md); os.replace(p + '.tmp', p)
    json.dump(dict(date=date, model=model, picks=picks, multi_site=[dict(key=gk, sites=ss, names=[x['name'] for _, x in lst], in_ref=sorted({e['source'] for e in rr})) for gk, lst, ss, rr in multi],
                   candidates=len(cand), bad_urls=bu, bad_money=bm, retried=retried, usage=usage), open(os.path.join(OUT, 'sites', '_meta', f'combined-{date}.json'), 'w'), ensure_ascii=False, indent=1)
    log(f'COMBINED DONE picks={len(picks)} multi={len(multi)} cand={len(cand)} badurl={len(bu)} badmoney={len(bm)} retried={retried}')

if __name__ == '__main__': main()
