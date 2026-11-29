#!/usr/bin/env python3
"""trends_scan.py — daily Google Trends market-demand scan (stdlib only)."""

import argparse
import datetime
import http.cookiejar
import json
import os
import random
import re
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import hashlib

# ---------------------------------------------------------------------------
# Globals
# ---------------------------------------------------------------------------
USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
ACCEPT_LANGUAGE = "en-US"
TIMEOUT = 30
HT_NS = "https://trends.google.com/trending/rss"

explore_blocked = False
explore_blocked_reason = ""
explore_calls_ok = 0
explore_calls_failed = 0
http_429_count = 0
cached_hits = 0
llm_model_name = ""
llm_summary_text = ""
llm_filter_items = []
rss_errors = {}
explore_errors = []
geo_compare_errors = []

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def log(msg: str):
    ts = datetime.datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def sha1_hex(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()


def atomic_write(path: str, data: str):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(data)
    os.replace(tmp, path)


def atomic_write_json(path: str, obj):
    atomic_write(path, json.dumps(obj, ensure_ascii=False, indent=2))


def metrics(values: list) -> tuple:
    """Compute (wow_pct, mom_pct, avg90) from a list of values.
    Returns (None, None, None) if insufficient data."""
    if not values:
        return (None, None, None)
    wow = None
    mom = None
    if len(values) >= 14:
        last7 = statistics.mean(values[-7:])
        prev7 = statistics.mean(values[-14:-7])
        if prev7 != 0:
            wow = round((last7 - prev7) / prev7 * 100, 2)
    if len(values) >= 60:
        last30 = statistics.mean(values[-30:])
        prev30 = statistics.mean(values[-60:-30])
        if prev30 != 0:
            mom = round((last30 - prev30) / prev30 * 100, 2)
    avg = round(statistics.mean(values), 2)
    return (wow, mom, avg)


def _is_low_volume(zero_days: int, n_days: int, avg90) -> bool:
    """A row is low_volume if zero_days > 20% of n_days or avg90 < 5."""
    if n_days == 0:
        return True
    if zero_days > 0.2 * n_days:
        return True
    if avg90 is not None and avg90 < 5:
        return True
    return False


# ---------------------------------------------------------------------------
# HTTP layer
# ---------------------------------------------------------------------------

class TrendsHTTP:
    def __init__(self, cache_dir: str, sleep_seconds: list = None):
        self.cache_dir = cache_dir
        os.makedirs(self.cache_dir, exist_ok=True)
        self.cookie_jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.cookie_jar)
        )
        self.opener.addheaders = [
            ("User-Agent", USER_AGENT),
            ("Accept-Language", ACCEPT_LANGUAGE),
        ]
        self._cookies_fetched = False
        self.sleep_seconds = sleep_seconds or [1, 3]

    def _ensure_cookies(self):
        if self._cookies_fetched:
            return
        url = "https://trends.google.com/trends/?geo=US"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                                        "Accept-Language": ACCEPT_LANGUAGE})
            resp = self.opener.open(req, timeout=TIMEOUT)
            resp.read()
            log("Cookie fetch OK (NID)")
        except Exception as e:
            log(f"Cookie fetch warning: {e}")
        self._cookies_fetched = True

    def _cache_path(self, url: str, params: str) -> str:
        key = sha1_hex(url + params)
        return os.path.join(self.cache_dir, key)

    def get(self, url: str, params: str = "", need_cookies: bool = True) -> bytes:
        """GET with cache, 429 retry-once, and optional cookie bootstrap."""
        global cached_hits, http_429_count, explore_blocked, explore_blocked_reason

        if need_cookies:
            self._ensure_cookies()

        cp = self._cache_path(url, params)
        if os.path.isfile(cp):
            with open(cp, "rb") as f:
                data = f.read()
            cached_hits += 1
            log(f"CACHED {url}")
            return data

        # Polite delay before every non-cached Google request
        if need_cookies:
            time.sleep(random.uniform(self.sleep_seconds[0], self.sleep_seconds[1]))
        else:
            time.sleep(1)

        full_url = url + ("?" + params if params else "")
        for attempt in range(2):
            try:
                req = urllib.request.Request(full_url, headers={
                    "User-Agent": USER_AGENT,
                    "Accept-Language": ACCEPT_LANGUAGE,
                })
                resp = self.opener.open(req, timeout=TIMEOUT)
                data = resp.read()
                with open(cp, "wb") as f:
                    f.write(data)
                return data
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    http_429_count += 1
                    if attempt == 0:
                        log("429 received, sleeping 60s then retrying once…")
                        time.sleep(60)
                        continue
                    else:
                        explore_blocked = True
                        explore_blocked_reason = "HTTP 429 twice in a row"
                        log(f"BLOCKED: {explore_blocked_reason}")
                        raise
                else:
                    raise
            except Exception as e:
                raise
        raise RuntimeError("unreachable")

    def get_json(self, url: str, params: str = "", need_cookies: bool = True):
        raw = self.get(url, params, need_cookies=need_cookies)
        text = raw.decode("utf-8", errors="replace")
        # strip ")]}'" prefix
        idx = text.find("{")
        if idx == -1:
            idx = text.find("[")
        if idx > 0:
            text = text[idx:]
        return json.loads(text)


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def load_config(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    defaults = {
        "geos": ["US"],
        "anchor_geo": "US",
        "timeframe": "today 3-m",
        "sleep_seconds": [1, 3],
        "mover_threshold_pct": 15,
        "max_geo_compare_terms": 12,
        "groups": {"video": [], "software": []},
    }
    for k, v in defaults.items():
        cfg.setdefault(k, v)
    return cfg


# ---------------------------------------------------------------------------
# Step 1: RSS
# ---------------------------------------------------------------------------

def fetch_rss(http: TrendsHTTP, geos: list) -> dict:
    """Returns {geo: {"status": str, "items": [...]}}"""
    results = {}
    for geo in geos:
        url = f"https://trends.google.com/trending/rss?geo={geo}"
        try:
            raw = http.get(url, need_cookies=False)
            tree = ET.fromstring(raw)
            items = []
            for item in tree.iter("item"):
                title_el = item.find("title")
                traffic_el = item.find(f"{{{HT_NS}}}approx_traffic")
                pub_el = item.find("pubDate")
                news_items = item.findall(f"{{{HT_NS}}}news_item")
                news_titles = []
                for ni in news_items[:2]:
                    nt = ni.find(f"{{{HT_NS}}}news_item_title")
                    if nt is not None and nt.text:
                        news_titles.append(nt.text.strip())
                items.append({
                    "geo": geo,
                    "title": title_el.text.strip() if title_el is not None and title_el.text else "",
                    "traffic": traffic_el.text.strip() if traffic_el is not None and traffic_el.text else "",
                    "pubDate": pub_el.text.strip() if pub_el is not None and pub_el.text else "",
                    "news_titles": news_titles,
                })
            results[geo] = {"status": "ok", "item_count": len(items), "items": items}
            log(f"RSS {geo}: {len(items)} items")
        except Exception as e:
            results[geo] = {"status": f"error: {e}", "item_count": 0, "items": []}
            rss_errors[geo] = str(e)
            log(f"RSS {geo} FAILED: {e}")
    return results


# ---------------------------------------------------------------------------
# Step 2: LLM filter (local router via curl)
# ---------------------------------------------------------------------------

def _call_router(messages: list, max_tokens: int = 4000, temperature: float = 0.2) -> str:
    """Call local router via curl subprocess. Returns response text."""
    body = {
        "model": "local",
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    body_json = json.dumps(body, ensure_ascii=False)

    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8") as bf:
        bf.write(body_json)
        body_file = bf.name

    hdr_file = body_file + ".hdr"
    url = "http://127.0.0.1:4000/v1/chat/completions"
    cmd = [
        "curl", "-sS", "-m", "600",
        "-D", hdr_file,
        "-H", "Content-Type: application/json",
        "--data", f"@{body_file}",
        url,
    ]

    backoffs = [20, 40, 80, 160, 320, 640, 1280, 2560]
    last_err = ""
    for attempt, wait in enumerate(backoffs):
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=610)
            if proc.returncode != 0:
                last_err = f"curl rc={proc.returncode} stderr={proc.stderr[:300]}"
                log(f"Router attempt {attempt+1} failed: {last_err}")
                if attempt < len(backoffs) - 1:
                    time.sleep(wait)
                    continue
                raise RuntimeError(f"Router failed after {len(backoffs)} tries: {last_err}")

            # Read headers
            backend = ""
            try:
                with open(hdr_file, "r", encoding="utf-8") as hf:
                    for line in hf:
                        if line.lower().startswith("x-route-backend:"):
                            backend = line.split(":", 1)[1].strip()
            except Exception:
                pass

            resp_text = proc.stdout
            if not resp_text:
                last_err = "empty response body"
                log(f"Router attempt {attempt+1}: {last_err}")
                if attempt < len(backoffs) - 1:
                    time.sleep(wait)
                    continue
                raise RuntimeError(f"Router failed: {last_err}")

            try:
                resp = json.loads(resp_text)
            except json.JSONDecodeError:
                last_err = f"non-JSON response: {resp_text[:200]}"
                log(f"Router attempt {attempt+1}: {last_err}")
                if attempt < len(backoffs) - 1:
                    time.sleep(wait)
                    continue
                raise RuntimeError(f"Router failed: {last_err}")

            # Validate backend
            if backend and backend != "local":
                raise RuntimeError(f"ABORT: x-route-backend={backend} (must be 'local')")
            model = resp.get("model", "")
            if not model.startswith("qwen"):
                raise RuntimeError(f"ABORT: model={model} (must start with 'qwen')")

            global llm_model_name
            llm_model_name = model
            content = resp.get("choices", [{}])[0].get("message", {}).get("content", "")
            # Strip think tags
            content = re.sub(r"", "", content, flags=re.DOTALL).strip()
            return content

        except RuntimeError:
            raise
        except Exception as e:
            last_err = str(e)
            log(f"Router attempt {attempt+1} exception: {e}")
            if attempt < len(backoffs) - 1:
                time.sleep(wait)
            else:
                raise RuntimeError(f"Router failed after {len(backoffs)} tries: {last_err}")

    raise RuntimeError("unreachable")


def llm_filter_rss(rss_data: dict) -> list:
    """Filter RSS items via local LLM. Returns list of kept items."""
    all_items = []
    for geo, data in rss_data.items():
        for item in data.get("items", []):
            all_items.append(item)

    if not all_items:
        return []

    system_prompt = (
        "You are a market-signal filter. Keep ONLY items that could reasonably signal demand for "
        "software, apps, creator tools, AI products, devices-as-platforms, or startup products. "
        "DROP sports, celebrities, politics, weather, crime, breaking news, TV shows, games' match results. "
        "Return ONLY a JSON array of objects: "
        '{"geo":"...","title":"...","signal":"<=15 words why it is a software/product signal"}. '
        "Do not invent items. Only return items from the input."
    )

    # Build user message
    items_json = json.dumps(all_items, ensure_ascii=False)
    user_msg = f"Here are trending items. Filter them:\n{items_json}"

    # Chunk into batches of 80
    batch_size = 80
    kept = []
    for i in range(0, len(all_items), batch_size):
        batch = all_items[i:i + batch_size]
        batch_json = json.dumps(batch, ensure_ascii=False)
        user_msg = f"Here are trending items. Filter them:\n{batch_json}"
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_msg},
        ]
        try:
            content = _call_router(messages)
            # Parse leniently
            start = content.find("[")
            end = content.rfind("]")
            if start == -1 or end == -1:
                log(f"LLM filter batch {i//batch_size}: no JSON array found")
                continue
            arr_str = content[start:end + 1]
            # Remove trailing commas
            arr_str = re.sub(r",\s*]", "]", arr_str)
            arr_str = re.sub(r",\s*}", "}", arr_str)
            try:
                parsed = json.loads(arr_str)
            except json.JSONDecodeError:
                log(f"LLM filter batch {i//batch_size}: JSON parse failed")
                continue
            # Validate against input
            input_keys = {(it["geo"], it["title"]) for it in batch}
            for p in parsed:
                if isinstance(p, dict) and (p.get("geo"), p.get("title")) in input_keys:
                    kept.append(p)
        except Exception as e:
            log(f"LLM filter batch {i//batch_size} FAILED: {e}")
            continue

    log(f"LLM filter: {len(kept)} items kept out of {len(all_items)}")
    return kept


# ---------------------------------------------------------------------------
# Step 3: Explore per term
# ---------------------------------------------------------------------------

def _strip_prefix(text: str) -> str:
    idx = text.find("{")
    if idx == -1:
        idx = text.find("[")
    if idx > 0:
        text = text[idx:]
    return text


def explore_term(http: TrendsHTTP, term: str, geo: str, timeframe: str) -> dict:
    """Run explore for a single term. Returns metrics dict."""
    global explore_calls_ok, explore_calls_failed
    result = {
        "term": term,
        "geo": geo,
        "timeframe": timeframe,
        "wow_pct": None,
        "mom_pct": None,
        "avg90": None,
        "peak_day": None,
        "rising_queries": [],
        "top_queries": [],
        "rising_topics": [],
        "top_topics": [],
        "zero_days": 0,
        "n_days": 0,
        "low_volume": False,
        "error": None,
    }

    if explore_blocked:
        result["error"] = f"explore_blocked: {explore_blocked_reason}"
        return result

    # a) Explore call
    req_obj = {
        "comparisonItem": [{"keyword": term, "geo": geo, "time": timeframe}],
        "category": 0,
        "property": "",
    }
    params = urllib.parse.urlencode({
        "hl": "en-US",
        "tz": "480",
        "req": json.dumps(req_obj, separators=(",", ":")),
    })
    url = "https://trends.google.com/trends/api/explore"

    try:
        raw = http.get(url, params)
        text = raw.decode("utf-8", errors="replace")
        text = _strip_prefix(text)
        data = json.loads(text)
        widgets = data.get("widgets", [])
    except Exception as e:
        explore_calls_failed += 1
        result["error"] = f"explore: {e}"
        explore_errors.append({"term": term, "step": "explore", "error": str(e)})
        return result

    explore_calls_ok += 1

    # b) Fetch widget data
    for widget in widgets:
        wid = widget.get("id", "")
        token = widget.get("token", "")
        wreq = widget.get("request", {})

        if wid == "TIMESERIES":
            wparams = urllib.parse.urlencode({
                "hl": "en-US",
                "tz": "480",
                "req": json.dumps(wreq, separators=(",", ":")),
                "token": token,
            })
            wurl = "https://trends.google.com/trends/api/widgetdata/multiline"
            try:
                wraw = http.get(wurl, wparams)
                wtext = wraw.decode("utf-8", errors="replace")
                wtext = _strip_prefix(wtext)
                wdata = json.loads(wtext)
                timeline = wdata.get("default", {}).get("timelineData", [])
                # Drop last point (partial)
                if timeline:
                    timeline = timeline[:-1]

                # Keep EVERY point (including hasData=false with value 0)
                values = []
                zero_days = 0
                for pt in timeline:
                    has_data = pt.get("hasData", True)
                    if isinstance(has_data, list):
                        if has_data and not has_data[0]:
                            zero_days += 1
                        # value is always present; use value[0] (0 when hasData is false)
                        vals = pt.get("value", [0])
                        values.append(vals[0] if vals else 0)
                    else:
                        if not has_data:
                            zero_days += 1
                        vals = pt.get("value", [0])
                        values.append(vals[0] if vals else 0)

                n_days = len(values)
                result["zero_days"] = zero_days
                result["n_days"] = n_days

                if values:
                    wow, mom, avg = metrics(values)
                    result["wow_pct"] = wow
                    result["mom_pct"] = mom
                    result["avg90"] = avg
                    # Peak day
                    peak_idx = max(range(len(timeline)), key=lambda i: timeline[i].get("value", [0])[0])
                    peak_time = timeline[peak_idx].get("time", 0)
                    result["peak_day"] = datetime.datetime.fromtimestamp(int(peak_time), datetime.timezone.utc).strftime("%Y-%m-%d")

                # Determine low_volume
                low_vol = _is_low_volume(zero_days, n_days, result["avg90"])
                result["low_volume"] = low_vol
                if low_vol:
                    result["wow_pct"] = None
                    result["mom_pct"] = None
            except Exception as e:
                explore_errors.append({"term": term, "step": "TIMESERIES", "error": str(e)})

        elif wid == "RELATED_QUERIES":
            wparams = urllib.parse.urlencode({
                "hl": "en-US",
                "tz": "480",
                "req": json.dumps(wreq, separators=(",", ":")),
                "token": token,
            })
            wurl = "https://trends.google.com/trends/api/widgetdata/relatedsearches"
            try:
                wraw = http.get(wurl, wparams)
                wtext = wraw.decode("utf-8", errors="replace")
                wtext = _strip_prefix(wtext)
                wdata = json.loads(wtext)
                ranked = wdata.get("default", {}).get("rankedList", [])
                if len(ranked) >= 2:
                    # Top queries from rankedList[0]
                    top_keywords = ranked[0].get("rankedKeyword", [])
                    for kw in top_keywords[:5]:
                        result["top_queries"].append({"query": kw.get("query", ""), "formattedValue": kw.get("formattedValue", "")})
                    # Rising queries from rankedList[1]
                    rising_keywords = ranked[1].get("rankedKeyword", [])
                    for kw in rising_keywords[:10]:
                        result["rising_queries"].append({"query": kw.get("query", ""), "formattedValue": kw.get("formattedValue", "")})
                elif ranked:
                    # Fallback: only one list
                    keywords = ranked[0].get("rankedKeyword", [])
                    for kw in keywords[:5]:
                        result["top_queries"].append({"query": kw.get("query", ""), "formattedValue": kw.get("formattedValue", "")})
                    for kw in keywords[:10]:
                        fv = kw.get("formattedValue", "")
                        if "Breakout" in fv or "%" in fv:
                            result["rising_queries"].append({"query": kw.get("query", ""), "formattedValue": fv})
            except Exception as e:
                explore_errors.append({"term": term, "step": "RELATED_QUERIES", "error": str(e)})

        elif wid == "RELATED_TOPICS":
            wparams = urllib.parse.urlencode({
                "hl": "en-US",
                "tz": "480",
                "req": json.dumps(wreq, separators=(",", ":")),
                "token": token,
            })
            wurl = "https://trends.google.com/trends/api/widgetdata/relatedsearches"
            try:
                wraw = http.get(wurl, wparams)
                wtext = wraw.decode("utf-8", errors="replace")
                wtext = _strip_prefix(wtext)
                wdata = json.loads(wtext)
                ranked = wdata.get("default", {}).get("rankedList", [])
                if len(ranked) >= 2:
                    # Rising topics from rankedList[1]
                    rising_topics = ranked[1].get("rankedTopic", [])
                    for tp in rising_topics[:5]:
                        topic_info = tp.get("topic", {})
                        result["rising_topics"].append({
                            "title": topic_info.get("title", ""),
                            "type": topic_info.get("type", ""),
                            "formattedValue": tp.get("formattedValue", ""),
                        })
                elif ranked:
                    # Fallback: only one list
                    topics = ranked[0].get("rankedTopic", [])
                    for tp in topics[:5]:
                        fv = tp.get("formattedValue", "")
                        if "Breakout" in fv or "%" in fv:
                            topic_info = tp.get("topic", {})
                            result["rising_topics"].append({
                                "title": topic_info.get("title", ""),
                                "type": topic_info.get("type", ""),
                                "formattedValue": fv,
                            })
            except Exception as e:
                explore_errors.append({"term": term, "step": "RELATED_TOPICS", "error": str(e)})

    return result


def identify_movers(all_results: list, threshold: float, max_terms: int) -> list:
    movers = []
    for r in all_results:
        if r.get("error"):
            continue
        # Exclude low_volume terms unless they have a "Breakout" rising query
        if r.get("low_volume"):
            has_breakout = any("Breakout" in q.get("formattedValue", "") for q in r.get("rising_queries", []))
            if not has_breakout:
                continue
        wow = abs(r.get("wow_pct") or 0)
        mom = abs(r.get("mom_pct") or 0)
        has_breakout = any("Breakout" in q.get("formattedValue", "") for q in r.get("rising_queries", []))
        if wow >= threshold or mom >= threshold or has_breakout:
            movers.append(r)
    movers.sort(key=lambda x: max(abs(x.get("wow_pct") or 0), abs(x.get("mom_pct") or 0)), reverse=True)
    return movers[:max_terms]


# ---------------------------------------------------------------------------
# Step 4: Geo compare
# ---------------------------------------------------------------------------

def geo_compare(http: TrendsHTTP, movers: list, geos: list, anchor: str, timeframe: str) -> list:
    """For each mover, compare across geos in chunks of 5 (anchor first)."""
    global explore_calls_ok, explore_calls_failed
    results = []
    if not movers:
        return results

    # Build chunks: anchor + up to 4 others
    others = [g for g in geos if g != anchor]
    chunks = []
    for i in range(0, len(others), 4):
        chunk = [anchor] + others[i:i + 4]
        chunks.append(chunk)

    for mover in movers:
        term = mover["term"]
        mover_geo_results = []
        for chunk_idx, chunk in enumerate(chunks):
            if explore_blocked:
                break
            req_obj = {
                "comparisonItem": [{"keyword": term, "geo": g, "time": timeframe} for g in chunk],
                "category": 0,
                "property": "",
            }
            params = urllib.parse.urlencode({
                "hl": "en-US",
                "tz": "480",
                "req": json.dumps(req_obj, separators=(",", ":")),
            })
            url = "https://trends.google.com/trends/api/explore"
            try:
                raw = http.get(url, params)
                text = raw.decode("utf-8", errors="replace")
                text = _strip_prefix(text)
                data = json.loads(text)
                widgets = data.get("widgets", [])
                explore_calls_ok += 1
            except Exception as e:
                explore_calls_failed += 1
                geo_compare_errors.append({"term": term, "chunk": chunk, "error": str(e)})
                continue

            for widget in widgets:
                if widget.get("id") != "TIMESERIES":
                    continue
                token = widget.get("token", "")
                wreq = widget.get("request", {})
                wparams = urllib.parse.urlencode({
                    "hl": "en-US",
                    "tz": "480",
                    "req": json.dumps(wreq, separators=(",", ":")),
                    "token": token,
                })
                wurl = "https://trends.google.com/trends/api/widgetdata/multiline"
                try:
                    wraw = http.get(wurl, wparams)
                    wtext = wraw.decode("utf-8", errors="replace")
                    wtext = _strip_prefix(wtext)
                    wdata = json.loads(wtext)
                    timeline = wdata.get("default", {}).get("timelineData", [])
                    if timeline:
                        timeline = timeline[:-1]
                    # Each point: value is list with one per geo in chunk
                    n_geos = len(chunk)
                    geo_values = [[] for _ in range(n_geos)]
                    geo_zero_days = [0] * n_geos
                    for pt in timeline:
                        has_data = pt.get("hasData", True)
                        vals = pt.get("value", [])
                        if isinstance(has_data, list):
                            for gi in range(min(n_geos, len(has_data))):
                                if not has_data[gi]:
                                    geo_zero_days[gi] += 1
                                if gi < len(vals):
                                    geo_values[gi].append(vals[gi])
                                else:
                                    geo_values[gi].append(0)
                        else:
                            if not has_data:
                                for gi in range(n_geos):
                                    geo_zero_days[gi] += 1
                            for gi in range(min(n_geos, len(vals))):
                                geo_values[gi].append(vals[gi])
                            for gi in range(len(vals), n_geos):
                                geo_values[gi].append(0)

                    # Compute per-geo metrics and relative to anchor for THIS chunk only
                    anchor_avg = None
                    chunk_results = []
                    for gi, g in enumerate(chunk):
                        vals = geo_values[gi]
                        if not vals:
                            continue
                        wow, mom, avg90 = metrics(vals)
                        n_days = len(vals)
                        zero_days = geo_zero_days[gi]
                        low_vol = _is_low_volume(zero_days, n_days, avg90)
                        if low_vol:
                            wow = None
                            mom = None
                        if g == anchor:
                            anchor_avg = avg90
                        chunk_results.append({
                            "geo": g,
                            "avg90": avg90,
                            "wow_pct": wow,
                            "mom_pct": mom,
                            "zero_days": zero_days,
                            "n_days": n_days,
                            "low_volume": low_vol,
                            "chunk": chunk_idx,
                        })

                    # Compute relative to anchor for this chunk
                    if anchor_avg and anchor_avg > 0:
                        for gr in chunk_results:
                            if gr["geo"] == anchor:
                                gr["rel_us"] = 1.0
                            else:
                                gr["rel_us"] = round(gr["avg90"] / anchor_avg, 3)

                    # For chunks after the first, skip the anchor row in output
                    if chunk_idx > 0:
                        chunk_results = [gr for gr in chunk_results if gr["geo"] != anchor]

                    mover_geo_results.extend(chunk_results)
                except Exception as e:
                    geo_compare_errors.append({"term": term, "chunk": chunk, "step": "TIMESERIES", "error": str(e)})

        results.append({"term": term, "geos": mover_geo_results})
    return results


# ---------------------------------------------------------------------------
# Step 5: LLM summary
# ---------------------------------------------------------------------------

def llm_summary(all_explored: list, rss_kept: list, geo_comp: list) -> str:
    if not all_explored and not rss_kept:
        return ""
    compact = {
        "all_explored": [
            {
                "term": m["term"],
                "group": m.get("group", ""),
                "wow_pct": m.get("wow_pct"),
                "mom_pct": m.get("mom_pct"),
                "avg90": m.get("avg90"),
                "zero_days": m.get("zero_days", 0),
                "n_days": m.get("n_days", 0),
                "low_volume": m.get("low_volume", False),
                "rising_queries": m.get("rising_queries", [])[:3],
            }
            for m in all_explored
        ],
        "rss_kept": rss_kept[:20],
        "geo_compare": geo_comp[:5],
    }
    system_prompt = (
        "You are a market analyst. Based ONLY on the JSON data provided, write 5-8 bullet points in Chinese. "
        "Cover: what is rising in video/editing vs broader software; US/CA vs Europe (GB DE FR NL SE) trends; "
        "and 2-3 '可以做什么' (what can be done) product ideas for a small team building software (not marketing advice). "
        "IMPORTANT: All values are Google relative interest indices (0-100), NOT search volumes. Never call them 搜索量. "
        "Low avg90 terms (< 5) are noisy and should be treated with caution. "
        "Terms marked low_volume=true have too many zero-data days; IGNORE them for trend claims. "
        "Do NOT invent numbers — only cite numbers present in the JSON. "
        "Use 【模型解读】 tag for your analysis."
    )
    user_msg = f"Data:\n{json.dumps(compact, ensure_ascii=False)}"
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_msg},
    ]
    try:
        text = _call_router(messages, max_tokens=2000, temperature=0.3)
        # Replace "搜索量" with "搜索热度指数"
        text = text.replace("搜索量", "搜索热度指数")
        # Remove any duplicated leading "【模型解读】" line
        lines = text.split("\n")
        while lines and lines[0].strip() == "【模型解读】":
            lines.pop(0)
        text = "\n".join(lines).strip()
        return text
    except Exception as e:
        log(f"LLM summary failed: {e}")
        return f"(LLM summary failed: {e})"


# ---------------------------------------------------------------------------
# Report generation
# ---------------------------------------------------------------------------

def generate_report(cfg: dict, date_str: str, rss_data: dict, rss_kept: list,
                    all_explore: list, movers: list, geo_comp: list) -> str:
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = []
    lines.append(f"# Google Trends 市场需求扫描 — {date_str}")
    lines.append(f"\n生成时间：{now}")
    lines.append(f"Explore 时间范围: {cfg.get('timeframe', 'N/A')}, 基准地区: {cfg.get('anchor_geo', 'N/A')}")
    if llm_model_name:
        lines.append(f"模型：{llm_model_name}")
    lines.append("")

    # Endpoint status table
    lines.append("## 端点状态")
    lines.append("")
    lines.append("| 端点 | 状态 |")
    lines.append("|------|------|")
    for geo, data in rss_data.items():
        lines.append(f"| RSS {geo} | {data['status']} ({data['item_count']} items) |")
    lines.append(f"| Explore OK | {explore_calls_ok} |")
    lines.append(f"| Explore Failed | {explore_calls_failed} |")
    lines.append(f"| HTTP 429 | {http_429_count} |")
    lines.append(f"| Cached Hits | {cached_hits} |")
    if explore_blocked:
        lines.append(f"| **Explore BLOCKED** | {explore_blocked_reason} |")
    lines.append("")

    # LLM summary
    if llm_summary_text:
        lines.append("## 模型解读摘要 【模型解读】")
        lines.append("")
        lines.append(llm_summary_text)
        lines.append("")

    # Video table
    def _term_table(terms: list, title: str):
        lines.append(f"## {title}")
        lines.append("")
        if not terms:
            lines.append("（无数据）")
            lines.append("")
            return
        lines.append("| 词 | 近7天 vs 前7天 % | 近30天 vs 前30天 % | 90天均值 | 峰值日 | 上升相关搜索 (top 3) | 数据量 |")
        lines.append("|----|-----------------|-------------------|---------|--------|---------------------|--------|")
        # Sort: non-low-volume first by wow desc, then low-volume rows
        non_low = [t for t in terms if not t.get("low_volume")]
        low = [t for t in terms if t.get("low_volume")]
        non_low.sort(key=lambda x: x.get("wow_pct") or 0, reverse=True)
        low.sort(key=lambda x: x.get("wow_pct") or 0, reverse=True)
        sorted_terms = non_low + low
        for t in sorted_terms:
            wow = t.get("wow_pct")
            mom = t.get("mom_pct")
            avg = t.get("avg90")
            peak_day = t.get("peak_day", "-")
            rising = t.get("rising_queries", [])[:3]
            rising_str = "; ".join(f"{r['query']} ({r['formattedValue']})" for r in rising) if rising else "-"
            wow_s = f"{wow}%" if wow is not None else "-"
            mom_s = f"{mom}%" if mom is not None else "-"
            avg_s = str(avg) if avg is not None else "-"
            vol_s = "低量" if t.get("low_volume") else "ok"
            lines.append(f"| {t['term']} | {wow_s} | {mom_s} | {avg_s} | {peak_day} | {rising_str} | {vol_s} |")
        lines.append("")
        lines.append("> 数据来源：【Google Trends Explore 非官方接口，相对指数0-100】")
        lines.append("")

    video_terms = [t for t in all_explore if t.get("group") == "video"]
    software_terms = [t for t in all_explore if t.get("group") == "software"]

    _term_table(video_terms, "视频/剪辑需求")
    _term_table(software_terms, "更广的软件需求")

    # Geo compare
    lines.append("## 动量词的地区对比")
    lines.append("")
    if not geo_comp:
        lines.append("（无动量词或地区对比数据）")
        lines.append("")
    else:
        for gc in geo_comp:
            lines.append(f"### {gc['term']}")
            lines.append("")
            lines.append("| 地区 | 相对US的90天热度 | wow % | mom % | 对比组 |")
            lines.append("|------|----------------|-------|-------|--------|")
            for gr in gc.get("geos", []):
                rel = gr.get("rel_us", "-")
                wow = gr.get("wow_pct")
                mom = gr.get("mom_pct")
                chunk = gr.get("chunk", "-")
                if gr.get("low_volume"):
                    wow_s = "低量"
                    mom_s = "低量"
                else:
                    wow_s = f"{wow}%" if wow is not None else "-"
                    mom_s = f"{mom}%" if mom is not None else "-"
                lines.append(f"| {gr['geo']} | {rel} | {wow_s} | {mom_s} | {chunk} |")
            lines.append("")
            lines.append("> 注意：相对值仅在同一个对比组（chunk）内可比。不同 chunk 的 0-100 标尺独立。")
            lines.append("> 数据来源：【Google Trends Explore 非官方接口，相对指数0-100】")
            lines.append("")

    # RSS filtered
    lines.append("## RSS 每日热搜筛选 【模型筛选】")
    lines.append("")

    # Per-geo table: geo | 总条数 | 保留条数 | 前5条原始热搜 (title + traffic, joined by "; ") 【官方 RSS】
    lines.append("| 地区 | 总条数 | 保留条数 | 前5条原始热搜 【官方 RSS】 |")
    lines.append("|------|--------|----------|---------------------------|")
    for geo in cfg.get("geos", []):
        geo_total = rss_data.get(geo, {}).get("item_count", 0)
        geo_kept = [k for k in rss_kept if k.get("geo") == geo]
        geo_items = rss_data.get(geo, {}).get("items", [])
        top5 = geo_items[:5]
        top5_str = "; ".join(f"{it['title']} ({it['traffic']})" for it in top5) if top5 else "-"
        lines.append(f"| {geo} | {geo_total} | {len(geo_kept)} | {top5_str} |")
    lines.append("")

    # List kept items
    total_kept = len(rss_kept)
    if total_kept <= 3:
        lines.append("今天的每日热搜几乎全是体育/新闻，对产品方向没有信号。")
        lines.append("")
    else:
        for geo in cfg.get("geos", []):
            geo_kept = [k for k in rss_kept if k.get("geo") == geo]
            if not geo_kept:
                continue
            lines.append(f"### {geo}（共 {rss_data.get(geo, {}).get('item_count', 0)} 条，保留 {len(geo_kept)} 条）")
            lines.append("")
            lines.append("| 标题 | 流量 | 信号 |")
            lines.append("|------|------|------|")
            for k in geo_kept:
                traffic = next((it["traffic"] for it in rss_data.get(geo, {}).get("items", []) if it["title"] == k["title"]), "")
                lines.append(f"| {k['title']} | {traffic} 【官方 RSS】 | {k.get('signal', '')} |")
            lines.append("")

    # Explore errors section
    if explore_errors or geo_compare_errors:
        lines.append("## Explore 错误")
        lines.append("")
        if explore_errors:
            lines.append("### Explore 错误")
            lines.append("")
            for err in explore_errors:
                lines.append(f"- 词: {err.get('term', '?')}, 步骤: {err.get('step', '?')}, 错误: {err.get('error', '?')}")
            lines.append("")
        if geo_compare_errors:
            lines.append("### Geo Compare 错误")
            lines.append("")
            for err in geo_compare_errors:
                lines.append(f"- 词: {err.get('term', '?')}, chunk: {err.get('chunk', '?')}, 步骤: {err.get('step', '?')}, 错误: {err.get('error', '?')}")
            lines.append("")

    # Notes
    lines.append("## 说明")
    lines.append("")
    lines.append("- 所有 Explore 数值为 Google 相对指数（0-100），**不是**绝对搜索量。")
    lines.append("- Explore 接口为非官方，可能随时变更或返回 429。")
    lines.append("- 亚洲地区有意排除（配置中未包含）。")
    lines.append("- RSS 流量为 Google 官方近似值。")
    lines.append("- LLM 筛选和解读仅使用本地模型，不经过云端。")
    lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Daily Google Trends market-demand scan")
    parser.add_argument("--date", default=datetime.date.today().isoformat(), help="Date (YYYY-MM-DD), default today")
    parser.add_argument("--skip-explore", action="store_true", help="Skip Explore calls")
    parser.add_argument("--skip-llm", action="store_true", help="Skip LLM calls")
    parser.add_argument("--max-terms", type=int, default=None, help="Max terms per group (debug)")
    parser.add_argument("--config", default=None, help="Path to watchlist.json")
    args = parser.parse_args()

    script_dir = os.path.dirname(os.path.abspath(__file__))
    config_path = args.config or os.path.join(script_dir, "watchlist.json")
    if not os.path.isfile(config_path):
        print(f"ERROR: config not found: {config_path}", file=sys.stderr)
        sys.exit(1)

    cfg = load_config(config_path)
    date_str = args.date
    reports_dir = os.path.join(script_dir, "reports")
    cache_dir = os.path.join(script_dir, "cache", date_str)

    log(f"Config loaded: {config_path}")
    log(f"Geos: {cfg['geos']}, anchor: {cfg['anchor_geo']}, timeframe: {cfg['timeframe']}")

    http = TrendsHTTP(cache_dir, sleep_seconds=cfg.get("sleep_seconds", [1, 3]))

    # Step 1: RSS
    log("=== Step 1: RSS ===")
    rss_data = fetch_rss(http, cfg["geos"])

    # Step 2: LLM filter
    rss_kept = []
    if not args.skip_llm:
        log("=== Step 2: LLM filter ===")
        rss_kept = llm_filter_rss(rss_data)
    else:
        log("=== Step 2: LLM filter SKIPPED ===")

    # Step 3: Explore
    all_explore = []
    movers = []
    geo_comp = []
    if not args.skip_explore:
        log("=== Step 3: Explore ===")
        groups = cfg.get("groups", {})
        for group_name, terms in groups.items():
            if args.max_terms:
                terms = terms[:args.max_terms]
            for term in terms:
                if explore_blocked:
                    log(f"Explore blocked, skipping {term}")
                    break
                log(f"Exploring: {term} (group={group_name})")
                result = explore_term(http, term, cfg["anchor_geo"], cfg["timeframe"])
                result["group"] = group_name
                all_explore.append(result)

        # Identify movers
        log("Identifying movers…")
        movers = identify_movers(all_explore, cfg["mover_threshold_pct"], cfg["max_geo_compare_terms"])
        log(f"Movers: {[m['term'] for m in movers]}")

        # Step 4: Geo compare
        log("=== Step 4: Geo compare ===")
        if movers:
            geo_comp = geo_compare(http, movers, cfg["geos"], cfg["anchor_geo"], cfg["timeframe"])
    else:
        log("=== Step 3-4: Explore SKIPPED ===")

    # Step 5: LLM summary
    if not args.skip_llm:
        log("=== Step 5: LLM summary ===")
        global llm_summary_text
        llm_summary_text = llm_summary(all_explore, rss_kept, geo_comp)
    else:
        log("=== Step 5: LLM summary SKIPPED ===")

    # Generate report
    log("Generating report…")
    report_md = generate_report(cfg, date_str, rss_data, rss_kept, all_explore, movers, geo_comp)
    report_path = os.path.join(reports_dir, f"{date_str}.md")
    atomic_write(report_path, report_md)
    log(f"Report written: {report_path}")

    # JSON output
    json_data = {
        "date": date_str,
        "generated_at": datetime.datetime.now().isoformat(),
        "config": {k: v for k, v in cfg.items() if k != "groups"},
        "groups": cfg.get("groups", {}),
        "llm_model": llm_model_name,
        "endpoint_status": {
            "rss": {g: {"status": d["status"], "item_count": d["item_count"]} for g, d in rss_data.items()},
            "explore_calls_ok": explore_calls_ok,
            "explore_calls_failed": explore_calls_failed,
            "http_429_count": http_429_count,
            "cached_hits": cached_hits,
            "explore_blocked": explore_blocked,
            "explore_blocked_reason": explore_blocked_reason,
        },
        "rss_kept": rss_kept,
        "explore_results": all_explore,
        "movers": movers,
        "geo_compare": geo_comp,
        "llm_summary_text": llm_summary_text,
        "errors": {
            "rss": rss_errors,
            "explore": explore_errors,
            "geo_compare": geo_compare_errors,
        },
    }
    json_path = os.path.join(reports_dir, f"{date_str}.json")
    atomic_write_json(json_path, json_data)
    log(f"JSON written: {json_path}")

    # Exit code
    if explore_blocked:
        log("Exit code 2: report written but explore was blocked")
        sys.exit(2)
    log("Exit code 0: success")
    sys.exit(0)


if __name__ == "__main__":
    main()
