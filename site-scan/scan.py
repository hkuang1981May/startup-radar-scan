#!/usr/bin/env python3
"""Daily per-site scan of 15 public startup/revenue sites. Read-only: public pages / public JSON only, no login.
Writes out/sites/<site>/<DATE>.json with items + fetch status + diff vs previous file. Resumable (skips sites done today).
Usage: python scan.py [--date YYYY-MM-DD] [--only site1,site2] [--force]"""
import json, os, re, sys, time, argparse, glob, traceback, urllib.parse
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'lib'))
from common import *
from deep import http_get, parse

SITES = {  # key: (display name, entry url)
 'mszmj': ('闷声赚美金', 'https://mszmj.com/'),
 'vaqira': ('VAQIRA', 'https://vaqira.com/d/'),
 'neewp': ('NeewP', 'https://neewp.com/zh/revenue'),
 'stringers': ('Stringers 什么值得做', 'https://stringers.io/'),
 'komako': ('komako', 'https://komako.io/'),
 'indiehackers': ('Indie Hackers Products', 'https://www.indiehackers.com/products'),
 'bootstraparena': ('Bootstrap Arena', 'https://bootstraparena.com/'),
 'xfoundry': ('XFoundry', 'https://xfoundry.dev/'),
 'saasearch': ('SaaSearch', 'https://saasearch.io/'),
 'mrrsignal': ('MRRSignal', 'https://mrrsignal.com/'),
 'acquire': ('Acquire.com（公开列表）', 'https://acquire.com/'),
 'starterstory': ('Starter Story', 'https://www.starterstory.com/'),
 'betalist': ('BetaList', 'https://betalist.com/'),
 'uneed': ('Uneed', 'https://www.uneed.best/'),
 'hn-show': ('Show HN', 'https://news.ycombinator.com/show'),
}

def page_rec(url, r, via):
    return dict(url=url, final=r.get('final') or url, ok=bool(r.get('ok')), status=r.get('status'), err=r.get('err'), via=via)

def http_page(url):
    r = http_get(url, timeout=30)
    if not r['ok']: return r, None
    p = parse(r['html'])
    links = [(urllib.parse.urljoin(r.get('final') or url, h), t.strip()) for h, t in p.links]
    return r, dict(text=p.text(), links=links, html=r['html'], title=p.title)

_RENDER = {}
def render_page(url, scrolls=3):
    from render import render_many
    if url not in _RENDER: _RENDER.update(render_many([url], scrolls=scrolls))
    r = _RENDER[url]
    return r, (dict(text=r['text'], links=[tuple(x) for x in r['links']], html=r['html'], title=r['title']) if r['ok'] else None)

def get_page(url, mode='http', min_words=150, scrolls=3):
    """mode http -> falls back to headless render if blocked or thin. Returns (pagerec, content|None)."""
    if mode == 'http':
        r, c = http_page(url)
        if c and len(c['text'].split()) >= min_words: return page_rec(url, r, 'http'), c
        r2, c2 = render_page(url, scrolls)
        if c2 and len(c2['text'].split()) >= 20: return page_rec(url, r2, 'headless'), c2
        return page_rec(url, r if not r.get('ok') else r2, 'http+headless'), None
    r, c = render_page(url, scrolls)
    return page_rec(url, r, 'headless'), c

# ---------------- generic Qwen extraction with verbatim verification ----------------
EXTRACT_SYS = ('你是严谨的数据抽取程序。只从给你的网页可见文字里抽取，不得编造、翻译或改写。'
               '找不到的字段填 null。只输出一个 JSON 数组，不要任何解释。')
def qwen_extract(site, url, content, default_basis='未标注', hint='', max_chunks=4, chunk=9000):
    text = content['text']; tn = nz(text)
    chunks = [text[i:i+chunk] for i in range(0, min(len(text), chunk * max_chunks), chunk)]
    items, dropped, metric_nulled = [], 0, 0
    for ci, ch in enumerate(chunks):
        user = (f"网站：{SITES[site][0]}（{url}）第 {ci+1}/{len(chunks)} 段可见文字如下。{hint}\n"
                "请找出这段文字里列出的每一个产品/项目/挂牌条目（不要导航、分类名、广告位、文章标题、按钮文字、站点自己）。\n"
                "每个条目输出一个对象：\n"
                '{"name": "产品名，原样照抄", "one_liner": "页面上该产品的一句话介绍原文，照抄，不要翻译；没有就 null", '
                '"metric": "该条目的收入/MRR/ARR/售价/票数/排名等数字原文，照抄（含货币符号和单位）；没有就 null", '
                '"basis": "页面对这个数字的标注原文，例如 verified revenue / Stripe-verified / 自报 / estimated；没有就 null"}\n'
                "只输出 JSON 数组。\n\n=====\n" + ch)
        try:
            out, model, _ = qwen([{'role': 'system', 'content': EXTRACT_SYS}, {'role': 'user', 'content': user}], max_tokens=7000, temperature=0.2)
        except RouterAbort: raise
        except Exception as e:
            log(f'  [{site}] extract chunk {ci+1} failed: {e}'); continue
        arr = extract_json(out, '[') or []
        for it in arr:
            if not isinstance(it, dict): continue
            name = (it.get('name') or '').strip()
            if not name or nz(name) not in tn or len(name) > 120: dropped += 1; continue
            ol = (it.get('one_liner') or '') or None
            if ol and nz(ol) not in tn: ol = None
            met = (it.get('metric') or '') or None
            if met and nz(met) not in tn: met = None; metric_nulled += 1
            bas = (it.get('basis') or '') or None
            if bas and nz(bas) not in tn: bas = None
            items.append(dict(name=name, one_liner=ol, revenue_or_metric=met, metric_basis=basis_label(bas, default_basis) if met else '未标注',
                              basis_text=bas))
    # dedupe by name
    seen, uniq = set(), []
    for it in items:
        k = nz(it['name'])
        if k in seen: continue
        seen.add(k); uniq.append(it)
    attach_links(uniq, content['links'], url)
    return uniq, dict(llm_dropped_not_in_page=dropped, llm_metric_removed_not_verbatim=metric_nulled, chunks=len(chunks))

def attach_links(items, links, page_url):
    host = dom(page_url)
    for it in items:
        n = nz(it['name']); inner = ext = None
        if len(n) < 4: it['url'] = None; it['source_page_url'] = page_url; continue
        for h, t in links:
            if not h.startswith('http') or re.search(r'/(auth|sign-?in|sign-?up|login|join|register)\b|[?&]redirect=|/promotions/', h): continue
            tt = nz(t)
            if not tt or (n not in tt and not (len(tt) > 3 and tt in n)): continue
            if dom(h) == host or (host and dom(h) and dom(h).endswith(host)):
                inner = inner or h
            elif not re.search(r'twitter\.com|x\.com|facebook|linkedin|instagram|youtube|google\.com', h):
                ext = ext or h
        it['url'] = ext
        it['source_page_url'] = inner or page_url

# ---------------- site handlers: return (items, pages, notes) ----------------
def h_mszmj():
    pr, c = get_page('https://mszmj.com/data/')
    pages = [pr]
    if not c: return [], pages, {'reason': '数据页打不开'}
    js = [h for h, t in c['links'] if re.search(r'/dl/msi-dataset-\d{4}-\d\d-\d\d\.json$', h)]
    if not js: return [], pages, {'reason': '数据页上没找到 JSON 下载链接'}
    u = js[0]; r = http_get_json(u); pages.append(dict(url=u, ok=r is not None, status=200 if r else None, via='public-json'))
    if not r: return [], pages, {'reason': 'JSON 下载失败'}
    items = []
    for s in r.get('startups', []):
        if not s.get('name') or not s.get('rev_30d'): continue
        m = f"近30天收款 {fm(s['rev_30d'])}" + (f"; MRR {fm(s['mrr'])}" if s.get('mrr') else '') + (f"; 在售 要价 {fm(s['asking_price'])}" if s.get('for_sale') and s.get('asking_price') else '')
        items.append(dict(name=s['name'], url=s.get('website'), one_liner=(s.get('description') or None), revenue_or_metric=m, metric_basis='验证',
                          basis_text='站点说明：收入来自 TrustMRR 同步的 Stripe/RevenueCat 等后台真实收款', source_page_url=u,
                          extra=dict(rev_30d=s.get('rev_30d'), mrr=s.get('mrr'), founded=s.get('founded'), team_size=s.get('team_size'), funding=s.get('funding'), for_sale=s.get('for_sale'), markets=s.get('markets'))))
    return items, pages, {'dataset_generated': r.get('generated'), 'note': '只收 rev_30d>0 且有名字的条目（隐身产品不含）'}

def fm(v):
    try: return f'${float(v):,.0f}'
    except (TypeError, ValueError): return str(v)

def http_get_json(u):
    import subprocess
    p = subprocess.run(['curl', '-sL', '--compressed', '-m', '90', '-A', 'Mozilla/5.0 site-scan', u], capture_output=True)
    try: return json.loads(p.stdout)
    except Exception: return None

def h_vaqira():
    from bs4 import BeautifulSoup
    pr, c = get_page('https://vaqira.com/d/'); pages = [pr]
    if not c: return [], pages, {'reason': '首页打不开'}
    days = sorted({h for h, t in c['links'] if re.search(r'/d/\d{4}-\d\d-\d\d/?$', h)})
    u = days[-1] if days else 'https://vaqira.com/d/'
    r = http_get(u, timeout=30); pages.append(page_rec(u, r, 'http'))
    if not r['ok']: return [], pages, {'reason': f'日榜页打不开 {r.get("err")}'}
    soup = BeautifulSoup(r['html'], 'lxml'); items = []
    for li in soup.select('li.row'):
        g = lambda sel: (li.select_one(sel).get_text(' ', strip=True) if li.select_one(sel) else None)
        a = li.select_one('a.row-link'); ev = li.select_one('.pill a[href]'); amt = li.select_one('.amt')
        d = g('.dom')
        items.append(dict(name=g('.name'), url=('https://' + d) if d else None, one_liner=g('.one'),
                          revenue_or_metric=(g('.amt') + (f"（{amt.get('title')}）" if amt and amt.get('title') else '')) if amt else None,
                          metric_basis='自报', basis_text='站点说明：创始人公开的最新月度收入（每条附公开出处）',
                          source_page_url=urllib.parse.urljoin(u, a['href']) if a else u,
                          extra=dict(rank=li.get('data-rank'), category=li.get('data-cat'), change=g('.chg'), evidence=ev['href'] if ev else None)))
    return items, pages, {'day_page': u}

def h_stringers():
    pages, items = [], []
    for kind, u, cap in (('爆款单品', 'https://stringers.io/api/hot.json', 100), ('网页端在涨', 'https://stringers.io/api/web.json', 200), ('移动端在涨', 'https://stringers.io/api/apps.json', 120)):
        d = http_get_json(u); pages.append(dict(url=u, ok=d is not None, status=200 if d else None, via='public-json'))
        if not d: continue
        its = d.get('items', [])
        if kind == '移动端在涨': its = sorted(its, key=lambda x: -(x.get('follow') or 0))[:cap]
        for x in its[:cap]:
            met = x.get('revenue') or x.get('numbers') or x.get('growth')
            items.append(dict(name=x.get('name'), url=x.get('url'), one_liner=x.get('line') or x.get('what'), revenue_or_metric=met,
                              metric_basis=basis_label(x.get('revenue_basis'), '未标注') if x.get('revenue') else '未标注',
                              basis_text=x.get('revenue_basis') if x.get('revenue') else ('商店榜单/安装/评分等增长数据，不是收入' if met else None), source_page_url=u, extra=dict(list=kind, key=x.get('key'), follow=x.get('follow'), since=x.get('since') or x.get('release_date'))))
    note = {'note': '用站点 llms.txt 公布的免登录 JSON（hot/web/apps）；apps 只取 follow 分最高的 120 个。站点的 MCP 需要登录，没用。'}
    if not items: note['reason'] = '公开 JSON 都读不到'
    return items, pages, note

def h_komako():
    pr, c = get_page('https://komako.io/', min_words=1)
    if c and ('登录' in c['text'] or '验证码' in c['text']):
        return [], [pr], {'reason': '首页是登录页（手机号验证码登录的个人工作台），没有公开的产品列表；按规则不登录'}
    return [], [pr], {'reason': '没有公开的产品列表'}

def h_hn():
    ids = http_get_json('https://hacker-news.firebaseio.com/v0/showstories.json') or []
    pages = [dict(url='https://hacker-news.firebaseio.com/v0/showstories.json', ok=bool(ids), status=200 if ids else None, via='official-public-api')]
    items = []
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as ex:
        docs = list(ex.map(lambda i: http_get_json(f'https://hacker-news.firebaseio.com/v0/item/{i}.json'), ids[:80]))
    for d in docs:
        if not d or d.get('dead') or d.get('deleted'): continue
        t = d.get('title', ''); nm = re.sub(r'^Show HN:\s*', '', t)
        name, _, ol = nm.partition(' – ') if ' – ' in nm else nm.partition(' - ')
        items.append(dict(name=name.strip(), url=d.get('url'), one_liner=(ol.strip() or None), revenue_or_metric=f"{d.get('score', 0)} points, {d.get('descendants', 0)} comments",
                          metric_basis='未标注', basis_text='HN 投票数，不是收入', source_page_url=f"https://news.ycombinator.com/item?id={d['id']}", extra=dict(title=t, time=d.get('time'))))
    return items, pages, {'note': '用 HN 官方公开 API 读 Show HN 前 80 条'}

ACQ_CATS = ['ai-for-sale', 'saas-companies-for-sale', 'mobile-apps-for-sale', 'marketplaces-for-sale', 'newsletters-for-sale', 'content-websites-for-sale', 'shopify-apps-for-sale']
def h_acquire():
    from render import render_many
    urls = [f'https://acquire.com/{c}/' for c in ACQ_CATS]
    res = render_many(urls, wait_ms=3500, scrolls=2)
    pages, items = [], []
    for u in urls:
        r = res[u]; pages.append(page_rec(u, r, 'headless'))
        if not r['ok']: continue
        lines = [l.strip() for l in r['text'].split('\n') if l.strip()]
        for i, l in enumerate(lines):
            if l != 'Asking price' or i < 2 or i + 1 >= len(lines): continue
            head, typ = lines[i-1], lines[i-2]
            if not re.search(r'startup in ', typ, re.I): continue
            words = set(re.findall(r'[a-z0-9]+', head.lower()))
            link = None
            for h, t in r['links']:
                if 'app.acquire.com/startup/' in h:
                    sl = set(re.findall(r'[a-z0-9]+', h.split('/startup/')[1].split('?')[0].lower()))
                    if words and len(words & sl) >= max(2, int(len(words) * 0.6)): link = h.split('?')[0]; break
            items.append(dict(name=head[:120], url=None, one_liner=typ, revenue_or_metric=f'Asking price {lines[i+1]}', metric_basis='未标注',
                              basis_text='Acquire 公开页只显示要价和利润倍数（卖家挂牌数据，详情需登录）', source_page_url=link or u, extra=dict(category_page=u, anonymized=True)))
    note = {'note': 'Acquire 的挂牌都是匿名的；公开分类页每页只露出几条精选（要价 + 利润倍数），完整列表和详情要登录，按规则不登录。'}
    if not items: note['reason'] = '公开分类页没有露出挂牌条目'
    return items, pages, note

GENERIC = {  # site: [(url, mode, default_basis, hint, max_chunks)]
 'neewp': [('https://neewp.com/zh/revenue', 'http', '未标注', '这是一个收入榜。', 4)],
 'indiehackers': [('https://www.indiehackers.com/products', 'render', '未标注', '产品数据库里每个产品通常有月收入和 verified revenue 之类的标注，照抄到 metric 和 basis；顶部 Build Board 的条目也要抽，但它们的票数不要当 metric（填 null）。', 3)],
 'bootstraparena': [('https://bootstraparena.com/top/mrr', 'http', '未标注', '这是按 MRR 排的榜。', 3), ('https://bootstraparena.com/top/new', 'http', '未标注', '这是新上榜的产品。', 2)],
 'xfoundry': [('https://xfoundry.dev/', 'render', '未标注', '每个条目上方有两个字母的头像缩写（如 PR、LH），不要把缩写当 name；name 用缩写下面那行完整标题原文。列表里的 “$X-$Y MRR comparable” 是站点给的同类可比区间（估算），照抄到 metric，basis 填 comparable。', 3)],
 'saasearch': [('https://saasearch.io/?tab=today', 'http', '未标注', '这是今天新上的产品。评分（如 5.0(2)）和票数不要当 metric；只有 MRR、收入或 For Sale 要价才填 metric。', 2), ('https://saasearch.io/?tab=yesterday', 'http', '未标注', '这是昨天新上的产品。评分（如 5.0(2)）和票数不要当 metric；只有 MRR、收入或 For Sale 要价才填 metric。', 2), ('https://saasearch.io/?tab=acquire', 'http', '未标注', '这是挂牌出售的产品，For Sale 后面的金额是要价，照抄成 “For Sale $700k” 这样；评分不要当 metric。', 2)],
 'mrrsignal': [('https://mrrsignal.com/leaderboards', 'render', '未标注', '这是 MRR 榜。', 2)],
 'starterstory': [('https://www.starterstory.com/', 'render', '自报', '表格里每行是一个创业想法/项目，REVENUE 列是创始人在采访里说的收入；IDEA 列文字当 name。', 3)],
 'betalist': [('https://betalist.com/', 'http', '未标注', '这是新创业公司列表，大多没有数字。不要抽 SPONSOR/赞助位。', 2)],
 'uneed': [('https://www.uneed.best/', 'render', '未标注', '这是每日新产品发布榜，条目旁的数字是票数：metric 写成 “票数 108” 这种格式不行（必须原文），所以 metric 照抄数字，basis 填 null。', 2)],
}

def h_generic(site):
    pages, items, notes = [], [], {}
    for url, mode, db, hint, mc in GENERIC[site]:
        pr, c = get_page(url, mode); pages.append(pr)
        if not c:
            notes.setdefault('failed_pages', []).append(f"{url} → {pr.get('err') or pr.get('status')}"); continue
        its, st = qwen_extract(site, url, c, db, hint, max_chunks=mc)
        for it in its: it.setdefault('extra', {})['list_page'] = url
        items += its; notes[url] = st
    if not items:
        notes['reason'] = '; '.join(notes.get('failed_pages', [])) or '页面能打开但没有抽到可核实的产品条目'
    return items, pages, notes

HANDLERS = {'mszmj': h_mszmj, 'vaqira': h_vaqira, 'stringers': h_stringers, 'komako': h_komako, 'hn-show': h_hn, 'acquire': h_acquire}

def item_key(it):
    d = dom(it.get('url'))
    return d if d and not re.search(r'apps\.apple\.com|play\.google\.com|github\.com', d) else nz(it.get('name'))[:80]

def diff_prev(site, date, items):
    prevs = sorted(f for f in glob.glob(os.path.join(OUT, 'sites', site, '*.json')) if os.path.basename(f)[:10] < date)
    if not prevs: return dict(baseline=True, prev_date=None, new=[], removed=[], metric_changed=[])
    prev = json.load(open(prevs[-1]))
    if prev.get('status') == 'fail':  # compare against last successful file
        ok = [f for f in prevs if json.load(open(f)).get('status') != 'fail']
        if not ok: return dict(baseline=True, prev_date=None, new=[], removed=[], metric_changed=[], note='之前都是抓取失败，本次当基线')
        prev = json.load(open(ok[-1]))
    pm = {it['key']: it for it in prev.get('items', [])}; cm = {it['key']: it for it in items}
    new = [k for k in cm if k not in pm]; removed = [k for k in pm if k not in cm]
    ch = [dict(key=k, name=cm[k]['name'], old=pm[k].get('revenue_or_metric'), new=cm[k].get('revenue_or_metric'))
          for k in cm if k in pm and (pm[k].get('revenue_or_metric') or '') != (cm[k].get('revenue_or_metric') or '')]
    return dict(baseline=False, prev_date=prev.get('date'), new=new, removed=removed, metric_changed=ch)

def scan_site(site, date, force=False):
    path = os.path.join(OUT, 'sites', site, f'{date}.json')
    if os.path.exists(path) and not force:
        try:
            if json.load(open(path)).get('status') in ('ok', 'partial'): log(f'[{site}] already done today, skip'); return
        except Exception: pass
    t0 = time.time(); log(f'[{site}] scanning')
    try:
        items, pages, notes = (HANDLERS[site]() if site in HANDLERS else h_generic(site))
    except RouterAbort: raise
    except Exception as e:
        traceback.print_exc(); items, pages, notes = [], [], {'reason': f'程序异常 {type(e).__name__}: {str(e)[:200]}'}
    for it in items: it['key'] = item_key(it)
    seen, uniq = set(), []
    for it in items:
        if it['key'] in seen: continue
        seen.add(it['key']); uniq.append(it)
    items = uniq
    ok_pages = sum(1 for p in pages if p.get('ok'))
    status = 'ok' if items and ok_pages == len(pages) else ('partial' if items else 'fail')
    res = dict(site=site, site_name=SITES[site][0], entry_url=SITES[site][1], date=date, scanned_at=time.strftime('%Y-%m-%d %H:%M:%S %Z'),
               status=status, fail_reason=notes.get('reason') if status != 'ok' else None, pages=pages, count=len(items),
               fields_note='revenue_or_metric 为页面/接口原文照抄；metric_basis 按网站自己的标注归为 验证/自报/估算/未标注；Qwen 抽取的条目已逐字核对页面文字，核不到的名字已丢弃、核不到的数字已置空',
               notes=notes, items=items, seconds=round(time.time() - t0, 1))
    res['diff'] = diff_prev(site, date, items) if status != 'fail' else dict(baseline=None, note='本次抓取失败，不做差异')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + '.tmp', 'w') as f: json.dump(res, f, ensure_ascii=False, indent=1)
    os.replace(path + '.tmp', path)
    d = res['diff']
    log(f"[{site}] {status} items={len(items)} pages_ok={ok_pages}/{len(pages)} {res['seconds']}s "
        f"{'baseline' if d.get('baseline') else 'new=%d removed=%d changed=%d' % (len(d.get('new', [])), len(d.get('removed', [])), len(d.get('metric_changed', []))) if d.get('baseline') is not None else ''} {res['fail_reason'] or ''}")

if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('--date', default=time.strftime('%Y-%m-%d'))
    ap.add_argument('--only', default=''); ap.add_argument('--force', action='store_true'); a = ap.parse_args()
    sites = [s for s in SITES if not a.only or s in a.only.split(',')]
    for s in sites:
        if time_left() < 300: log(f'[{s}] skipped: deadline'); continue
        scan_site(s, a.date, a.force)
    log('SCAN DONE')
