#!/usr/bin/env python3
"""Startup Radar deep reports: fetch public pages, have LOCAL Qwen (hk-router model=local) write a Chinese report,
post-check URLs and money amounts. Resumable: skips companies whose report exists.
Usage: python3 deep.py [--phase-max N] [--limit N] [--only source/slug] [--force]"""
import json, os, re, sys, time, ssl, gzip, zlib, argparse, threading, traceback
import urllib.request, urllib.error, urllib.parse
from html.parser import HTMLParser
from concurrent.futures import ThreadPoolExecutor

BASE = os.path.dirname(os.path.abspath(__file__))
REP = os.path.join(BASE, 'reports'); META = os.path.join(BASE, 'meta'); PAGES = os.path.join(BASE, 'pages')
ROUTER = 'http://127.0.0.1:4000/v1/chat/completions'
UA = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
LOCK = threading.Lock()

def log(*a):
    with LOCK:
        print(time.strftime('%Y-%m-%d %H:%M:%S'), *a, flush=True)

# ---------------- fetching ----------------
class Extract(HTMLParser):
    SKIP = {'script', 'style', 'noscript', 'svg', 'template', 'iframe'}
    BLOCK = {'p','div','li','h1','h2','h3','h4','h5','h6','tr','br','section','article','header','footer','td','th','ul','ol','table','main','nav','dd','dt'}
    def __init__(self):
        super().__init__(convert_charrefs=True); self.out=[]; self.skip=0; self.links=[]; self.cur=None; self.title=''; self.intitle=False; self.metadesc=''
    def handle_starttag(self, t, attrs):
        a = dict(attrs)
        if t in self.SKIP: self.skip += 1
        if t == 'title': self.intitle = True
        if t == 'meta' and (a.get('name') or a.get('property') or '').lower() in ('description','og:description') and a.get('content'):
            self.metadesc = self.metadesc or a['content']
        if t == 'a' and a.get('href'): self.cur = [a['href'], '']
        if t in self.BLOCK: self.out.append('\n')
        if t in ('h1','h2','h3'): self.out.append('## ')
    def handle_endtag(self, t):
        if t in self.SKIP and self.skip: self.skip -= 1
        if t == 'title': self.intitle = False
        if t == 'a' and self.cur: self.links.append(tuple(self.cur)); self.cur = None
        if t in self.BLOCK: self.out.append('\n')
    def handle_data(self, d):
        if self.intitle: self.title += d
        if self.skip: return
        self.out.append(d)
        if self.cur is not None: self.cur[1] += d
    def text(self):
        s = ''.join(self.out)
        s = re.sub(r'[ \t\r\f\v\u00a0]+', ' ', s)
        s = re.sub(r'\n\s*\n+', '\n', s)
        return '\n'.join(l.strip() for l in s.split('\n') if l.strip())

CTX = ssl.create_default_context()
def http_get(url, timeout=20, maxbytes=3_000_000):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'text/html,application/xhtml+xml,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.9,zh-CN;q=0.8', 'Accept-Encoding': 'gzip, deflate'})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
            raw = r.read(maxbytes); enc = r.headers.get('Content-Encoding', ''); ctype = r.headers.get('Content-Type', '')
            if 'gzip' in enc: raw = gzip.decompress(raw)
            elif 'deflate' in enc: raw = zlib.decompress(raw)
            cs = 'utf-8'; m = re.search(r'charset=([\w-]+)', ctype)
            if m: cs = m.group(1)
            if 'html' not in ctype and 'text' not in ctype and ctype: return dict(ok=False, url=url, final=r.geturl(), status=r.status, err=f'非HTML内容 {ctype}')
            return dict(ok=True, url=url, final=r.geturl(), status=r.status, html=raw.decode(cs, 'replace'))
    except urllib.error.HTTPError as e:
        return dict(ok=False, url=url, status=e.code, err=f'HTTP {e.code}')
    except Exception as e:
        return dict(ok=False, url=url, status=None, err=f'{type(e).__name__}: {str(e)[:120]}')

def parse(html):
    p = Extract()
    try: p.feed(html); p.close()
    except Exception: pass
    return p

def norm_site(u):
    if not u: return None
    u = u.strip()
    if not re.match(r'https?://', u): u = 'https://' + u
    return u

SOCIAL = ('twitter.com','x.com','facebook.com','linkedin.com','instagram.com','youtube.com','tiktok.com','github.com','discord','reddit.com','producthunt.com','trustmrr.com','bizpeel.com','stripe.com','google.com','apple.com/legal','t.co','threads.net','medium.com','gravatar','vercel','cloudflare')

def discover_website(rec):
    """No website in data: only use a domain-looking company name (e.g. "Speel.co"). Marked as 推断 in the report.
    (TrustMRR detail pages of hidden/stealth listings carry other startups' websites, so they are NOT used.)"""
    m = re.search(r'\b([a-z0-9-]+\.(?:com|ai|io|co|app|so|dev|net|org|xyz|tools|me))\b', rec['name'].lower())
    return ('https://' + m.group(1), []) if m else (None, [])

PRICE_RE = re.compile(r'/pric|/plans?\b|/tarif|/preis|/upgrade|/premium', re.I)
FEAT_RE = re.compile(r'/features?\b|/product/?$|/how-it-works|/capabilit|/platform/?$', re.I)

FEAT_TXT = re.compile(r'^\s*(features?|how it works|product|platform|capabilities)\s*$', re.I)
PRICE_TXT = re.compile(r'^\s*(pricing|prices?|plans?( & pricing)?|plans and pricing|upgrade|premium|tarifs?|preise)\s*$', re.I)

def pick_link(base, links, rx, host):
    txtrx = PRICE_TXT if rx is PRICE_RE else FEAT_TXT
    path_hits, txt_hits = [], []
    for href, txt in links:
        if href.startswith(('mailto:', 'tel:', 'javascript:')) or href.startswith('#'): continue
        full = urllib.parse.urljoin(base, href).split('#')[0]
        pu = urllib.parse.urlparse(full)
        if pu.scheme not in ('http', 'https'): continue
        if pu.netloc.replace('www.', '') != host.replace('www.', ''): continue
        if pu.path in ('', '/'): continue
        if rx.search(pu.path): path_hits.append(full)
        elif txtrx.search(txt or ''): txt_hits.append(full)
    for hits in (path_hits, txt_hits):
        if hits: return min(hits, key=lambda u: (len(urllib.parse.urlparse(u).path), u))
    return None

def fetch_company(rec):
    """Returns dict with pages: list of {kind,url,ok,status,err,title,text}"""
    pages = []; disc = []
    site = norm_site(rec.get('website'))
    if not site:
        site, tried = discover_website(rec)
        for t in tried:
            pages.append(dict(kind='source-page(找官网)', url=t['url'], ok=t['ok'], status=t.get('status'), err=t.get('err'), text='', title=''))
    if not site:
        return dict(site=None, pages=pages)
    site_inferred = not norm_site(rec.get('website'))
    home = http_get(site)
    hp = None
    if home['ok']:
        hp = parse(home['html'])
        txt = hp.text()
        if hp.metadesc: txt = '[meta description] ' + hp.metadesc + '\n' + txt
        pages.append(dict(kind='首页', url=site, final=home.get('final'), ok=True, status=home['status'], title=hp.title.strip()[:200], text=txt))
    else:
        pages.append(dict(kind='首页', url=site, ok=False, status=home.get('status'), err=home.get('err'), text='', title=''))
    base = home.get('final') or site
    host = urllib.parse.urlparse(base).netloc
    is_store = any(s in host for s in ('apps.apple.com', 'play.google.com', 'chromewebstore', 'chrome.google.com'))
    if is_store:
        return dict(site=site, pages=pages, site_inferred=site_inferred)
    links = hp.links if hp else []
    root = f'{urllib.parse.urlparse(base).scheme}://{host}'
    for kind, rx, paths in (('定价页', PRICE_RE, ['/pricing']), ('功能页', FEAT_RE, ['/features'])):
        cand = pick_link(base, links, rx, host) if links else None
        cands = [cand] if cand else [root + p for p in paths]
        if not home['ok']: cands = cands[:1]
        got = False
        for u in cands:
            r = http_get(u)
            if r['ok']:
                p = parse(r['html']); t = p.text()
                # SPA fallbacks often return homepage for any path; detect identical text
                if hp and t[:2000] == hp.text()[:2000]:
                    pages.append(dict(kind=kind, url=u, ok=False, status=r['status'], err='返回内容与首页相同（单页应用回退，视为无此页）', text='', title=''))
                    continue
                pages.append(dict(kind=kind, url=u, final=r.get('final'), ok=True, status=r['status'], title=p.title.strip()[:200], text=t))
                got = True; break
            else:
                pages.append(dict(kind=kind, url=u, ok=False, status=r.get('status'), err=r.get('err'), text='', title=''))
    return dict(site=site, pages=pages, site_inferred=site_inferred)

# ---------------- prompt ----------------
LIMITS = {'首页': 7000, '定价页': 7000, '功能页': 4500}

def revenue_line(rec):
    e = rec['entry']; s = rec['source']; lbl = rec['revenue_label_hint']
    if s == 'trustmrr':
        return f"{e.get('rev') or '无数据'}（标注：{lbl}，来源 TrustMRR{'，收款渠道核验' if lbl=='核验' else ''}）"
    if s == 'bizpeel':
        p = e.get('bizpeel_project') or e
        parts = []
        if p.get('revenue30d') is not None: parts.append(f"近30天收入 ${p['revenue30d']:,.0f}（{ '核验' if p.get('revenueVerified') else '估算'}）")
        if p.get('mrr') is not None: parts.append(f"MRR ${p['mrr']:,.0f}（{ '核验' if p.get('mrrVerified') else '估算'}）")
        if p.get('rev30dNote'): parts.append(p['rev30dNote'])
        return ('；'.join(parts) or '无数据') + '（来源 BizPeel，核验/估算为 BizPeel 自己的标注）'
    if s == 'arrfounder':
        a = []
        if e.get('arr'): a.append(f"ARR ${e['arr']:,.0f}")
        if e.get('mrr'): a.append(f"MRR ${e['mrr']:,.0f}")
        return '，'.join(a) + '（标注：自报。创始人在 X 简介中自报、Arrfounder 抽取，未核验）'
    if s == 'columbus':
        return '无数据（Columbus 只有流量估算，没有收入数据）'
    return '无数据（Product Hunt 不提供收入）'

def build_messages(rec, fetched):
    entry = json.dumps(rec['entry'], ensure_ascii=False)
    if len(entry) > 7000: entry = entry[:7000] + '…(截断)'
    blocks = []
    for p in fetched['pages']:
        if p['ok'] and p['text']:
            lim = LIMITS.get(p['kind'], 3000)
            t = p['text'][:lim] + ('\n…(截断)' if len(p['text']) > lim else '')
            blocks.append(f"### {p['kind']} {p['url']}\n标题: {p.get('title','')}\n{t}")
    failed = [f"{p['kind']} {p['url']} → {p.get('err')}" for p in fetched['pages'] if not p['ok']]
    pagetext = '\n\n'.join(blocks) if blocks else '（没有成功打开任何官网页面）'
    sysmsg = ("你是严谨的中文创业调研分析师。只根据给你的【原数据】和【抓取到的网页文本】写报告。\n"
        "铁律：\n1. 不得编造任何数字、价格、链接、引言、客户名或团队信息。\n"
        "2. 定价只能照抄网页文本里出现的价格（原币种原数字，写明档位名）；网页里没有价格就写“官网抓取页面未显示价格”，可补充原数据里的价格并注明“来自原数据”。\n"
        "3. 收入只能用我给的【收入】这一行，保留它的标注（核验/自报/估算/无数据），不要换算出新数字。\n"
        "4. 凡是从页面推断而不是页面明说的内容（技术栈、获客方式、竞品等），在句尾标“（推断）”。竞品可以写你知道的知名同类产品名，但必须标“（推断）”，不要给竞品写价格或链接。\n"
        "5. 【新闻报道】【用户评价】【收入线索】三节里每一条都必须在句末用括号附上它来自的网址，网址只能从【搜索结果】各条标题里的网址原样复制；其他小节不要写网址。来源列表由程序自动附加。\n"
        "6. 官网上的客户推荐语/证言不是独立评价：写进【用户评价】时必须标“（官网推荐语，非独立评价）”。\n"
        "6b. 搜索结果可能有同名但无关的内容，和这家公司无关的就忽略。某一节找不到相关内容就写“无公开信息”。\n"
        "7. 收入线索里每个数字都要写标注：核验（收款渠道核验，如 TrustMRR、BizPeel 核验）/ 自报（创始人自己说的、Arrfounder）/ 估算（媒体或第三方估计、BizPeel 估算、流量数据）。\n"
        "8. 不要写开场白和总结套话，直接按格式输出。")
    user = f"""公司：{rec['name']}
数据来源：{rec['source']}（{rec.get('source_url') or '无'}）
官网：{fetched.get('site') or '未知'}{'（原数据没有官网，此地址由公司名推断，可能不是同一家，请在报告里注明）' if fetched.get('site_inferred') else ''}
原数据结论：{rec.get('verdict') or '无'}
【收入】{revenue_line(rec)}

【原数据】
{entry}

【抓取到的网页文本】
{pagetext}

【打不开的页面】
{chr(10).join(failed) if failed else '无'}

【搜索结果】（新闻用 Google News 搜索后打开原文；Reddit 用 pullpush 存档；另有 Hacker News、App Store 评论、其它数据集里同域名的收入记录）
{format_search(fetched.get('search') or {'items': []})}

请用中文 Markdown 输出，严格使用以下二级标题，顺序不变：
## 做什么
## 形态
（手机 / 网页 / 服务端 / 桌面 / 浏览器插件，可多选，说明依据）
## 定价
## 收入
## 获客方式
## 变现方式
## 竞品
## 大概技术栈
## 一两个人能不能做
（能 / 难 / 不能，并说明原因）
## 2-4周MVP
（按周列出第一版要做的功能）
## 新闻报道
（媒体报道、采访、融资/收购消息，每条附网址；没有就写“无公开信息”）
## 用户评价
（分“正面”和“负面”列出，每条附网址；没有就写“无公开信息”）
## 收入线索
（除【收入】那一行外，搜索里出现的收入/MRR/ARR/融资数字，每条写：数字、标注（核验/自报/估算）、网址；没有就写“无公开信息”）
## 潜力
（市场趋势、增长空间、护城河；推断的内容标“（推断）”）
## 风险
## 结论
（第一行只写：值得做 / 可以试 / 不建议 三选一，后面一两句理由）

最后单独输出一个 ```json 代码块，字段：{{"形态": "...", "定价摘要": "不超过40字，只用网页或原数据里的价格", "收入": "照抄【收入】的数字部分，没有就写无数据", "收入标注": "核验/自报/估算/无数据", "结论": "值得做/可以试/不建议"}}"""
    return [{'role': 'system', 'content': sysmsg}, {'role': 'user', 'content': user}]

# ---------------- LLM ----------------
def call_qwen(messages, max_tokens=5000):
    body = json.dumps({'model': 'local', 'messages': messages, 'max_tokens': max_tokens, 'temperature': 0.3}).encode()
    delay = 30
    for attempt in range(40):
        req = urllib.request.Request(ROUTER, data=body, headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=660) as r:
                hdr = {k.lower(): v for k, v in r.headers.items()}
                data = json.loads(r.read())
            model = data.get('model', '')
            if hdr.get('x-route-backend', 'local') != 'local' or not model.startswith('qwen'):
                raise SystemExit(f'ABORT: router answered with non-local backend {hdr.get("x-route-backend")} model={model}')
            content = data['choices'][0]['message'].get('content') or ''
            content = re.sub(r'<think>.*?</think>', '', content, flags=re.S).strip()
            if not content:
                raise RuntimeError('empty content')
            return content, model, data.get('usage', {})
        except SystemExit: raise
        except Exception as e:
            msg = str(e)
            if isinstance(e, urllib.error.HTTPError):
                try: msg = f'HTTP {e.code} ' + e.read()[:300].decode('utf-8', 'replace')
                except Exception: pass
            log(f'  router error (attempt {attempt+1}): {msg[:300]}; wait {delay}s')
            time.sleep(delay); delay = min(delay * 2, 300)
    raise RuntimeError('router failed 40 times')

# ---------------- post-check ----------------
URL_RE = re.compile(r'https?://[^\s\)\]\}>"\'，。；、）“”‘’*`]+')
MONEY_RE = re.compile(r'(?:US\$|\$|＄|€|£|¥|￥|INR\s?|EUR\s?)\s?(\d[\d,]*(?:\.\d+)?)\s*([kKmM万亿]?)')

def num_forms(s):
    s = s.replace(',', '')
    out = {s}
    try:
        f = float(s); out |= {f'{f:g}', f'{f:.2f}', f'{f:.1f}', str(int(f)) if f == int(f) else s}
    except ValueError: pass
    return out

def money_ok(numstr, suffix, corpus_nums, corpus_flat):
    raw = numstr.replace(',', '')
    try: v = float(raw)
    except ValueError: return False
    mult = {'k': 1e3, 'K': 1e3, 'm': 1e6, 'M': 1e6, '万': 1e4, '亿': 1e8}.get(suffix, 1)
    if suffix and (numstr + suffix) in corpus_flat or (suffix and (numstr + suffix.lower()) in corpus_flat.lower()): return True
    if not suffix and any(f in corpus_nums for f in num_forms(raw)): return True
    val = v * mult
    for n in corpus_nums_float(corpus_nums):
        if n > 0 and abs(n - val) / max(n, 1) <= (0.06 if mult > 1 else 0.005): return True
    return False

_cache = {}
def corpus_nums_float(nums):
    k = id(nums)
    if k not in _cache:
        out = []
        for n in nums:
            try: out.append(float(n))
            except ValueError: pass
        _cache.clear(); _cache[k] = out
    return _cache[k]

def post_check(report, rec, fetched):
    sitems = (fetched.get('search') or {}).get('items', [])
    corpus = json.dumps(rec['entry'], ensure_ascii=False) + '\n' + revenue_line(rec) + '\n' + '\n'.join(p.get('text', '') for p in fetched['pages']) + '\n' + '\n'.join(i.get('title', '') + '\n' + i.get('text', '') for i in sitems)
    corpus_flat = corpus
    nums = set(re.findall(r'\d+(?:\.\d+)?', corpus.replace(',', '')))
    allowed_urls = {p['url'] for p in fetched['pages']} | {p.get('final') for p in fetched['pages'] if p.get('final')}
    allowed_urls |= set(URL_RE.findall(json.dumps(rec['entry'], ensure_ascii=False)))
    allowed_urls |= {i['url'] for i in sitems}
    if rec.get('source_url'): allowed_urls.add(rec['source_url'])
    if fetched.get('site'): allowed_urls.add(fetched['site'])
    allowed_norm = {re.sub(r'^https?://(www\.)?', '', u).rstrip('/') for u in allowed_urls if u}
    bad_urls, bad_money = [], []
    for u in set(URL_RE.findall(report)):
        if re.sub(r'^https?://(www\.)?', '', u).rstrip('/.') not in allowed_norm: bad_urls.append(u)
    for m in MONEY_RE.finditer(report):
        if not money_ok(m.group(1), m.group(2), nums, corpus_flat): bad_money.append(m.group(0).strip())
    low = re.sub(r'\s+', ' ', corpus.lower())
    bad_q = []
    for q in re.findall(r'[“"]([^“”"\n]{12,200})[”"]', report):
        if re.search(r'[A-Za-z]{3}', q) and re.sub(r'\s+', ' ', q.lower()).strip() not in low: bad_q.append(q)
    QUOTES_SEEN[0] = sorted(set(bad_q))
    return sorted(set(bad_urls)), sorted(set(bad_money))

QUOTES_SEEN = [[]]

def apply_flags(report, bad_urls, bad_money):
    for u in bad_urls: report = report.replace(u, '[链接已移除：不在抓取或原数据里]')
    for b in sorted(bad_money, key=len, reverse=True):
        report = re.sub(re.escape(b) + r'(?![\d.,])', b + '（⚠️未在原文核到）', report)
    return report

# ---------------- main per company ----------------
def split_json(content):
    m = list(re.finditer(r'```json\s*(\{.*?\})\s*```', content, re.S))
    meta = {}
    if m:
        try: meta = json.loads(m[-1].group(1))
        except Exception: meta = {}
        content = content[:m[-1].start()].rstrip()
    return content, meta

def sources_md(rec, fetched):
    lines = ['## 来源（程序自动生成）', '']
    if rec.get('source_url'): lines.append(f"- 原数据：{rec['source_url']}（{rec['source']} 数据集，2026-11-27 抓取，本次未重抓）")
    ok = [p for p in fetched['pages'] if p['ok']]; bad = [p for p in fetched['pages'] if not p['ok']]
    for p in ok:
        extra = f"（跳转到 {p['final']}）" if p.get('final') and p['final'].rstrip('/') != p['url'].rstrip('/') else ''
        lines.append(f"- 已打开 {p['kind']}：{p['url']}{extra}")
    if not fetched.get('site'): lines.append('- 原数据里没有官网地址，也没能从公开来源页找到，只能根据原数据写，内容可信度较低。')
    if bad:
        lines.append(''); lines.append('打不开 / 无效的页面：')
        for p in bad: lines.append(f"- {p['kind']}：{p['url']} → {p.get('err')}")
    s = fetched.get('search')
    if s is not None:
        lines += ['', '网络搜索（已打开并读到内容的结果）：']
        if s['items']:
            for i in s['items']: lines.append(f"- [{i['kind']}] {i['url']}" + (f"（经 {i['via']} 读取）" if i.get('via') else ''))
        else: lines.append('- 无相关结果')
        lines += ['', '搜索记录：'] + [f"- {a[0]}：{a[1]} → {a[2]}" for a in s['attempts']]
        lines.append('- 无法程序化读取的渠道：' + '、'.join(s.get('unavailable', [])))
    return '\n'.join(lines)

def process(rec, fetched):
    t0 = time.time()
    msgs = build_messages(rec, fetched)
    content, model, usage = call_qwen(msgs)
    body, meta = split_json(content)
    bad_u, bad_m = post_check(content, rec, fetched)
    retried = False
    if bad_u or bad_m:
        fb = ('你上一版报告里有未核实的内容，请修正后完整重写（格式不变，包括最后的 json 块）：\n'
              + (f"- 这些链接不在抓取页或原数据里，删掉：{bad_u}\n" if bad_u else '')
              + (f"- 这些金额在网页文本和原数据里找不到，删掉或改成原文里出现的金额：{bad_m}\n" if bad_m else ''))
        content2, model, usage2 = call_qwen(msgs + [{'role': 'assistant', 'content': content}, {'role': 'user', 'content': fb}])
        retried = True
        b2, m2 = split_json(content2); bu2, bm2 = post_check(content2, rec, fetched)
        if len(bu2) + len(bm2) <= len(bad_u) + len(bad_m):
            body, meta, bad_u, bad_m, content = b2, m2 or meta, bu2, bm2, content2
    body = apply_flags(body, bad_u, bad_m)
    post_check(body, rec, fetched); bad_q = QUOTES_SEEN[0]
    for q in bad_q: body = body.replace(q, q + '（⚠️原文未逐字找到）', 1)
    for k in ('定价摘要', '收入'):
        if isinstance(meta.get(k), str): meta[k] = apply_flags(meta[k], bad_u, bad_m)
    nok = sum(1 for p in fetched['pages'] if p['ok']); nbad = sum(1 for p in fetched['pages'] if not p['ok'])
    head = (f"# {rec['name']}\n\n"
            f"> 来源：{rec['source']} · 原数据结论：{rec.get('verdict') or '无'} · 官网：{fetched.get('site') or '未知'}{'（由公司名推断，原数据无官网）' if fetched.get('site_inferred') else ''} · "
            f"报告由本地 {model} 生成（{time.strftime('%Y-%m-%d %H:%M')} PT）· 抓取页面 成功 {nok} / 失败 {nbad}\n")
    check = ['## 自动校验', '']
    if not bad_u and not bad_m: check.append('- 链接和金额校验通过：报告里的链接都在抓取页或原数据里，金额都能在网页文本或原数据里找到。')
    else:
        if bad_u: check.append(f"- 已移除的未核实链接：{', '.join(bad_u)}")
        if bad_m: check.append(f"- 未能在原文核到的金额（已在正文标 ⚠️）：{', '.join(bad_m)}")
    if bad_q: check.append(f"- 引号里的英文原话有 {len(bad_q)} 处没在抓取文本里逐字找到（已标 ⚠️，可能是模型改写）")
    if retried: check.append('- 第一版有未核实内容，已让模型重写一次。')
    report = head + '\n' + body.strip() + '\n\n' + sources_md(rec, fetched) + '\n\n' + '\n'.join(check) + '\n'
    os.makedirs(os.path.join(REP, rec['source']), exist_ok=True); os.makedirs(os.path.join(META, rec['source']), exist_ok=True)
    m = dict(source=rec['source'], slug=rec['slug'], name=rec['name'], order=rec['order'], phase=rec['phase'], site=fetched.get('site'),
             data_verdict=rec.get('verdict'), qwen=meta, model=model, pages_ok=nok, pages_failed=nbad,
             failed=[(p['kind'], p['url'], p.get('err')) for p in fetched['pages'] if not p['ok']],
             bad_urls=bad_u, bad_money=bad_m, bad_quotes=bad_q, retried=retried, seconds=round(time.time() - t0, 1), usage=usage,
             v=2, search_items=len((fetched.get('search') or {}).get('items', [])), revenue_line=revenue_line(rec), done_at=time.strftime('%Y-%m-%d %H:%M:%S'))
    path = os.path.join(REP, rec['source'], rec['slug'] + '.md')
    with open(path + '.tmp', 'w') as f: f.write(report)
    with open(os.path.join(META, rec['source'], rec['slug'] + '.json'), 'w') as f: json.dump(m, f, ensure_ascii=False, indent=1)
    os.replace(path + '.tmp', path)
    return m

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--phase-max', type=int, default=99); ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--only', default=''); ap.add_argument('--force', action='store_true')
    a = ap.parse_args()
    recs = json.load(open(os.path.join(BASE, 'manifest.json')))
    recs = [r for r in recs if r['phase'] <= a.phase_max]
    if a.only: recs = [r for r in recs if f"{r['source']}/{r['slug']}" in a.only.split(',')]
    def is_done(r):
        mp = os.path.join(META, r['source'], r['slug'] + '.json')
        if not os.path.exists(os.path.join(REP, r['source'], r['slug'] + '.md')) or not os.path.exists(mp): return False
        try: return json.load(open(mp)).get('v', 1) >= 2
        except Exception: return False
    todo = [r for r in recs if a.force or not is_done(r)]
    if a.limit: todo = todo[:a.limit]
    build_xref(os.path.join(BASE, 'xref.json'))
    log(f'START todo={len(todo)} of {len(recs)}')
    os.makedirs(PAGES, exist_ok=True)
    def fetch_cached(r):
        cp = os.path.join(PAGES, f"{r['source']}__{r['slug']}.json")
        if os.path.exists(cp):
            try: return json.load(open(cp))
            except Exception: pass
        try: f = fetch_company(r)
        except Exception as e: f = dict(site=r.get('website'), pages=[dict(kind='首页', url=r.get('website') or '', ok=False, err=f'抓取异常 {e}', text='')])
        json.dump(f, open(cp, 'w'), ensure_ascii=False)
        return f
    def fetch_all(r):
        f = fetch_cached(r)
        sp = os.path.join(PAGES, f"search__{r['source']}__{r['slug']}.json")
        s = None
        if os.path.exists(sp):
            try: s = json.load(open(sp))
            except Exception: s = None
        if s is None:
            try: s = search_company(r, f.get('site'))
            except Exception as e: s = dict(items=[], attempts=[('搜索', '-', f'异常 {e}')], unavailable=[])
            json.dump(s, open(sp, 'w'), ensure_ascii=False)
        f['search'] = s
        return f
    ex = ThreadPoolExecutor(4)
    futs = [None] * len(todo); AHEAD = 6
    for i in range(min(AHEAD, len(todo))): futs[i] = ex.submit(fetch_all, todo[i])
    done = 0; t_start = time.time()
    for i, r in enumerate(todo):
        if i + AHEAD < len(todo): futs[i + AHEAD] = ex.submit(fetch_all, todo[i + AHEAD])
        try:
            fetched = futs[i].result()
            m = process(r, fetched)
            done += 1
            log(f"DONE {done}/{len(todo)} {r['source']}/{r['slug']} {m['seconds']}s pages ok={m['pages_ok']} fail={m['pages_failed']} "
                f"verdict={m['qwen'].get('结论')} badurl={len(m['bad_urls'])} badmoney={len(m['bad_money'])} avg={(time.time()-t_start)/done:.1f}s")
        except SystemExit as e:
            log(str(e)); sys.exit(2)
        except Exception as e:
            log(f"FAIL {r['source']}/{r['slug']}: {e}"); traceback.print_exc()
    log('ALL DONE')

if __name__ == '__main__':
    from websearch import format_search, search_company, build_xref
    import deep as _d  # same module objects for websearch
    main()
