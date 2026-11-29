"""Shared helpers for the site-scan pipeline. LLM = LOCAL Qwen only, via hk-router model "local" (curl --data @file)."""
import json, os, re, subprocess, time, tempfile, threading, urllib.parse
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(BASE, 'out'); WORK = os.path.join(BASE, 'work'); REF = os.path.join(BASE, 'ref')
ROUTER = 'http://127.0.0.1:4000/v1/chat/completions'
_L = threading.Lock()
def log(*a):
    with _L: print(time.strftime('%Y-%m-%d %H:%M:%S'), *a, flush=True)
def deadline():
    try: return float(os.environ.get('SCAN_DEADLINE', '0'))
    except ValueError: return 0.0
def time_left():
    d = deadline(); return (d - time.time()) if d else 1e9

class RouterAbort(SystemExit): pass

def qwen(messages, max_tokens=6000, temperature=0.3, tries=30):
    """POST to hk-router (model=local). Waits/retries when the GPU/router is busy. Aborts if a non-local backend answers."""
    os.makedirs(os.path.join(WORK, 'llm'), exist_ok=True)
    body = {'model': 'local', 'messages': messages, 'max_tokens': max_tokens, 'temperature': temperature}
    fd, path = tempfile.mkstemp(prefix='req-', suffix='.json', dir=os.path.join(WORK, 'llm')); os.close(fd)
    with open(path, 'w') as f: json.dump(body, f, ensure_ascii=False)
    hdr = path + '.hdr'; delay = 20
    try:
        for attempt in range(tries):
            if time_left() < 60: raise RuntimeError('deadline reached before LLM call finished')
            tmo = int(min(600, max(60, time_left() - 30)))
            p = subprocess.run(['curl', '-sS', '-m', str(tmo), '-D', hdr, '-H', 'Content-Type: application/json',
                                '--data', '@' + path, ROUTER], capture_output=True, text=True)
            err = None
            if p.returncode != 0: err = f'curl rc={p.returncode} {p.stderr.strip()[:200]}'
            else:
                h = open(hdr, errors='replace').read().lower() if os.path.exists(hdr) else ''
                code = re.findall(r'^http/[\d.]+ (\d+)', h, re.M)
                code = int(code[-1]) if code else 0
                if code != 200: err = f'HTTP {code} {p.stdout[:200]}'
                else:
                    try: data = json.loads(p.stdout)
                    except Exception as e: data = None; err = f'bad json {e}'
                    if data:
                        m = re.search(r'^x-route-backend:\s*(\S+)', h, re.M)
                        model = data.get('model', '')
                        if (m and m.group(1) != 'local') or not model.lower().startswith('qwen'):
                            raise RouterAbort(f'ABORT: router answered with non-local backend {m and m.group(1)} model={model}')
                        c = (data['choices'][0]['message'].get('content') or '')
                        c = re.sub(r'<think>.*?</think>', '', c, flags=re.S).strip()
                        if c: return c, model, data.get('usage', {})
                        err = 'empty content'
            log(f'  router busy/error (attempt {attempt+1}): {err}; retry in {delay}s')
            time.sleep(min(delay, max(1, time_left() - 60))); delay = min(delay * 2, 240)
        raise RuntimeError('router failed repeatedly')
    finally:
        for x in (path, hdr):
            try: os.remove(x)
            except OSError: pass

def dom(u):
    if not u: return None
    u = str(u).strip().lower()
    if not re.match(r'https?://', u): u = 'https://' + u
    d = re.sub(r'^https?://', '', u).split('/')[0].split('?')[0].split('#')[0]
    d = d[4:] if d.startswith('www.') else d
    return d or None

def nz(s):
    """normalize for verbatim checks: lowercase, drop all whitespace."""
    return re.sub(r'\s+', '', (s or '')).lower()

def basis_label(raw, default='未标注'):
    s = (raw or '').lower()
    if not s: return default
    if re.search(r'estimat|估算|推测|推断|range|comparable|projection|预估', s): return '估算'
    if re.search(r'self|自报|founder.?(report|share|said)|创始人公开|claimed', s): return '自报'
    if re.search(r'verif|stripe|核验|验证|实收|支付平台|payment|razorpay|revenuecat|paddle|lemon', s): return '验证'
    return default

def extract_json(s, kind='['):
    s = re.sub(r'```(?:json)?', '', s)
    a = s.find(kind); b = s.rfind(']' if kind == '[' else '}')
    if a < 0 or b <= a: return None
    try: return json.loads(s[a:b+1])
    except Exception:
        try: return json.loads(re.sub(r',\s*([\]}])', r'\1', s[a:b+1]))
        except Exception: return None
