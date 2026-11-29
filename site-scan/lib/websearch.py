"""Public web search step for deep reports (no keys, no login).
Routes: Google News RSS (+ article URL decode, then fetch the real article), Reddit via pullpush.io archive API,
Hacker News via Algolia API, App Store reviews RSS, cross-dataset revenue lookup from local Startup Radar JSONs.
Product Hunt / X / G2 / Capterra / IndieHackers / reddit.com block scripted access (403/login) -> recorded as unavailable."""
import json, re, time, html, os, threading, urllib.parse, urllib.request, urllib.error
from deep import http_get, parse, log

UA = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
PP = {'down_until': 0.0, 'fails': 0}
_gl = threading.Lock(); _last = {'g': 0.0, 'pp': 0.0, 'hn': 0.0}
def throttle(key, gap):
    with _gl:
        w = _last[key] + gap - time.time()
        if w > 0: time.sleep(w)
        _last[key] = time.time()

def raw_get(url, data=None, headers=None, timeout=20):
    h = {'User-Agent': UA, 'Accept-Language': 'en-US,en;q=0.9'}; h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(3_000_000).decode('utf-8', 'replace')

GENERIC = {'private enterprise', 'hidden business', 'pokey', 'app', 'ai'}
STORE = ('apps.apple.com', 'play.google.com', 'chromewebstore.google.com', 'chrome.google.com')

def ident(rec, site):
    name = re.sub(r'[（(].*?[）)]', '', rec['name']).strip()
    host = urllib.parse.urlparse(site).netloc.lower().replace('www.', '') if site else ''
    if any(s in host for s in STORE): host = ''
    root = host.split('.')[0] if host else ''
    return name, host, root

def relevant(text, name, host, root):
    """Strict: when we know the domain, the text must mention the domain (or its distinctive root).
    Only store-only apps (no own domain) fall back to the exact name plus an app-context word."""
    t = text.lower()
    if host:
        return host in t or (len(root) >= 6 and re.search(r'(?<![a-z0-9])' + re.escape(root) + r'(?![a-z0-9])', t) is not None)
    if name and len(name) >= 6 and name.lower() not in GENERIC and name.lower() in t and re.search(r'app store|google play|ios app|android app|iphone app|on the app', t): return True
    return False

def graw(url, **kw):
    for tr in range(4):
        throttle('g', 2.5)
        try: return raw_get(url, **kw)
        except urllib.error.HTTPError as e:
            if e.code != 429 or tr == 3: raise
            log(f'  google 429, backing off {60 * (tr + 1)}s'); time.sleep(60 * (tr + 1))

def gnews_decode(link):
    aid = link.split('/articles/')[1].split('?')[0]
    pg = graw('https://news.google.com/rss/articles/' + aid)
    sg = re.search(r'data-n-a-sg="([^"]+)"', pg); ts = re.search(r'data-n-a-ts="([^"]+)"', pg)
    if not (sg and ts): return None
    req = [["Fbv4je", json.dumps(["garturlreq", [["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1, None, None, None, None, None, 0, 1], "X", "X", 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0], aid, int(ts.group(1)), sg.group(1)])]]
    r = graw('https://news.google.com/_/DotsSplashUi/data/batchexecute', data=('f.req=' + urllib.parse.quote(json.dumps([req]))).encode(),
                headers={'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8'})
    m = re.search(r'garturlres\\",\\"(.*?)\\"', r)
    return m.group(1) if m else None

def gnews(q, n=8):
    x = graw('https://news.google.com/rss/search?q=' + urllib.parse.quote(q) + '&hl=en-US&gl=US&ceid=US:en')
    out = []
    for it in re.findall(r'<item>(.*?)</item>', x, re.S)[:n]:
        t = re.search(r'<title>(.*?)</title>', it, re.S); l = re.search(r'<link>(.*?)</link>', it); d = re.search(r'<pubDate>(.*?)</pubDate>', it)
        if t and l: out.append(dict(title=html.unescape(t.group(1)), link=l.group(1), date=d.group(1) if d else ''))
    return out

def search_company(rec, site, budget_chars=15000):
    name, host, root = ident(rec, site)
    res = dict(items=[], attempts=[], unavailable=['Product Hunt 评论（403）', 'X/Twitter（需登录）', 'G2/Capterra（反爬）', 'IndieHackers 搜索（410）', 'reddit.com 直连（403，改用 pullpush 存档）'])
    if not host and (not name or name.lower() in GENERIC or rec['name'].startswith('Private Enterprise')):
        res['attempts'].append(('搜索', '-', '跳过：没有官网也没有可区分的名称（隐身/匿名挂牌）'))
        return res
    key = f'"{host}"' if host else f'"{name}"'
    used = 0
    # 1) News / press / interviews / funding via Google News, then fetch the real article
    queries = [key, f'"{name}" (revenue OR MRR OR ARR OR raises OR funding OR acquired OR founder)', f'"{name}" review']
    seen = set(); arts = []
    for q in queries:
        try:
            r = gnews(q); res['attempts'].append(('Google News 搜索', q, f'{len(r)} 条'))
            for it in r:
                if it['title'] in seen: continue
                seen.add(it['title'])
                if q == key or (name and name.lower() in it['title'].lower()) or (host and host in it['title'].lower()): arts.append(it)
        except Exception as e:
            res['attempts'].append(('Google News 搜索', q, f'失败 {type(e).__name__}: {str(e)[:80]}'))
    for it in arts[:4]:
        if used > budget_chars * 0.55 or sum(1 for i in res['items'] if i['kind'] == '新闻') >= 3: break
        try: real = gnews_decode(it['link'])
        except Exception as e: real = None; res['attempts'].append(('新闻解链', it['title'][:60], f'失败 {e}'))
        if not real: continue
        r = http_get(real)
        if not r['ok']:
            res['attempts'].append(('新闻正文', real, r.get('err'))); continue
        txt = parse(r['html']).text()
        if not relevant(txt, name, host, root):
            res['attempts'].append(('新闻正文', real, '已打开但正文没提到该产品，丢弃')); continue
        low = txt.lower(); pos = [p for p in (low.find(name.lower()) if name else -1, low.find(host) if host else -1) if p >= 0]
        idx = max(0, min(pos) - 600) if pos else 0
        snip = txt[idx: idx + 3000]
        res['items'].append(dict(kind='新闻', url=real, title=it['title'], date=it['date'], text=snip)); used += len(snip)
    # 2) Reddit via pullpush archive
    if host or (name and len(name) >= 6):
        for kind, ep in (('Reddit帖子', 'submission'), ('Reddit评论', 'comment')):
            q = host or name
            if time.time() < PP['down_until']:
                res['attempts'].append(('Reddit 存档搜索(pullpush)', f'{ep}: {q}', '限流未搜索（pullpush 429，熔断中，待补搜）')); res['reddit_skipped'] = True; continue
            try:
                pu = f'https://api.pullpush.io/reddit/search/{ep}/?q={urllib.parse.quote(q)}&size=8&sort=desc&sort_type=created_utc'
                throttle('pp', 5.0)
                try: data = json.loads(raw_get(pu))['data']; PP['fails'] = 0
                except urllib.error.HTTPError as he:
                    if he.code == 429:
                        PP['fails'] += 1
                        if PP['fails'] >= 2: PP['down_until'] = time.time() + 900; PP['fails'] = 0; log('  pullpush 429 x2: Reddit search paused 15 min')
                        res['reddit_skipped'] = True
                        res['attempts'].append(('Reddit 存档搜索(pullpush)', f'{ep}: {q}', '限流未搜索（HTTP 429，待补搜）')); continue
                    raise
                res['attempts'].append(('Reddit 存档搜索(pullpush)', f'{ep}: {q}', f'{len(data)} 条'))
                k = 0
                for d in data:
                    body = (d.get('title', '') + '\n' + (d.get('selftext') or d.get('body') or '')).strip()
                    if not body or body in ('[removed]', '[deleted]') or not relevant(body, name, host, root): continue
                    link = 'https://www.reddit.com' + d['permalink'] if d.get('permalink') else None
                    if not link or any(i['url'] == link for i in res['items']): continue
                    when = time.strftime('%Y-%m-%d', time.gmtime(d.get('created_utc', 0)))
                    snip = body[:900]; res['items'].append(dict(kind=kind, url=link, title=f"r/{d.get('subreddit')} {when}", text=snip, via='pullpush.io 存档')); used += len(snip); k += 1
                    if k >= 3 or used > budget_chars * 0.8: break
            except Exception as e:
                res['attempts'].append(('Reddit 存档搜索(pullpush)', f'{ep}: {q}', f'失败 {type(e).__name__}: {str(e)[:80]}'))
    # 3) Hacker News
    if host or (name and len(name) >= 6):
        q = host or name
        try:
            throttle('hn', 0.5)
            hits = json.loads(raw_get('https://hn.algolia.com/api/v1/search?hitsPerPage=8&query=' + urllib.parse.quote(q)))['hits']
            res['attempts'].append(('Hacker News 搜索(Algolia)', q, f'{len(hits)} 条'))
            k = 0
            for h in hits:
                body = html.unescape(re.sub('<[^>]+>', ' ', (h.get('title') or '') + '\n' + (h.get('story_text') or h.get('comment_text') or '') + ' ' + (h.get('url') or '')))
                if not relevant(body, name, host, root): continue
                snip = re.sub(r'\s+', ' ', body)[:800]
                res['items'].append(dict(kind='Hacker News', url=f"https://news.ycombinator.com/item?id={h['objectID']}", title=(h.get('created_at') or '')[:10], text=snip)); used += len(snip); k += 1
                if k >= 3: break
        except Exception as e:
            res['attempts'].append(('Hacker News 搜索(Algolia)', q, f'失败 {e}'))
    # 4) App Store reviews
    ids = set(re.findall(r'apps\.apple\.com/[^\s"\']*?/id(\d+)', (site or '') + ' ' + json.dumps(rec['entry'])))
    for aid in list(ids)[:1]:
        u = f'https://itunes.apple.com/us/rss/customerreviews/id={aid}/sortby=mostrecent/json'
        try:
            d = json.loads(raw_get(u)); ents = d.get('feed', {}).get('entry', [])
            if isinstance(ents, dict): ents = [ents]
            revs = [e for e in ents if 'im:rating' in e]
            lines = [f"[{e['im:rating']['label']}星] {e.get('title', {}).get('label', '')}: {e.get('content', {}).get('label', '')[:300]}" for e in revs[:10]]
            res['attempts'].append(('App Store 评论 RSS', u, f'{len(revs)} 条'))
            if lines: res['items'].append(dict(kind='App Store 评论', url=u, title=f'App id {aid} 最新评论（美区）', text='\n'.join(lines)))
            lk = json.loads(raw_get(f'https://itunes.apple.com/lookup?id={aid}&country=us'))
            if lk.get('results'):
                a = lk['results'][0]
                res['items'].append(dict(kind='App Store 元数据', url=f'https://itunes.apple.com/lookup?id={aid}&country=us', title=a.get('trackName', ''),
                    text=f"评分 {a.get('averageUserRating')}（{a.get('userRatingCount')} 个评分），价格 {a.get('formattedPrice')}，版本 {a.get('version')}，最近更新 {a.get('currentVersionReleaseDate', '')[:10]}，开发者 {a.get('artistName')}，类目 {a.get('primaryGenreName')}"))
        except Exception as e:
            res['attempts'].append(('App Store 评论 RSS', u, f'失败 {e}'))
    # 5) Cross-dataset revenue signals (local Startup Radar data, all public pages scraped 2026-11-27)
    for x in XREF.get(host, []) if host else []:
        if x['source_url'] == rec.get('source_url'): continue
        res['items'].append(dict(kind='跨数据集收入', url=x['source_url'], title=x['label'], text=x['text']))
    return res

# ---------- cross-dataset domain index ----------
XREF = {}
def build_xref(base=os.path.expanduser('~/Work/qwen-dev/site-scan/ref/xref-deep.json')):
    global XREF
    if os.path.exists(base): XREF = json.load(open(base))

def format_search(res):
    blocks = []
    for i in res['items']:
        via = f"（经 {i['via']} 读取）" if i.get('via') else ''
        blocks.append(f"### [{i['kind']}] {i['url']}{via}\n{i.get('title', '')} {i.get('date', '')}\n{i['text']}")
    note = '\n\n【注意】Reddit 搜索因接口限流没有执行，不能据此判断 Reddit 上没有讨论；用户评价里如无其它来源，请写“无公开信息（Reddit 未搜到/未执行）”。' if res.get('reddit_skipped') else ''
    return ('\n\n'.join(blocks) if blocks else '（没有找到相关的公开搜索结果）') + note
