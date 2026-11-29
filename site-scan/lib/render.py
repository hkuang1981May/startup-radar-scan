"""Headless render of a public page (no login, no clicks except scrolling). Returns dict(ok,status,final,title,text,links,html)."""
import sys, json, time
from playwright.sync_api import sync_playwright
UA = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
def render_many(urls, wait_ms=4000, scrolls=3, timeout=45000):
    out = {}
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        ctx = b.new_context(user_agent=UA, locale='en-US', viewport={'width': 1366, 'height': 900})
        for u in urls:
            pg = ctx.new_page()
            try:
                r = pg.goto(u, wait_until='domcontentloaded', timeout=timeout)
                pg.wait_for_timeout(wait_ms)
                for _ in range(scrolls):
                    pg.mouse.wheel(0, 6000); pg.wait_for_timeout(1200)
                text = pg.evaluate('document.body ? document.body.innerText : ""')
                links = pg.evaluate('Array.from(document.querySelectorAll("a[href]")).map(a=>[a.href,(a.innerText||"").trim().slice(0,300)])')
                out[u] = dict(ok=bool(r and r.status < 400), status=r.status if r else None, final=pg.url, title=pg.title(), text=text, links=links, html=pg.content())
            except Exception as e:
                out[u] = dict(ok=False, status=None, final=u, title='', text='', links=[], html='', err=f'{type(e).__name__}: {str(e)[:200]}')
            finally:
                pg.close()
        b.close()
    return out
if __name__ == '__main__':
    res = render_many(sys.argv[1:])
    for u, r in res.items():
        print('=====', u, r['status'], r['final'], r.get('err', ''), '|', r['title'][:100], '| words', len(r['text'].split()), 'links', len(r['links']))
        print(r['text'][:1800])
