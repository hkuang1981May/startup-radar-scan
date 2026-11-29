#!/usr/bin/env python3
"""ww_scan.py - One-off worldwide companion to trends_scan.py."""

import argparse
import json
import os
import sys
import urllib.parse
from datetime import datetime, timezone

import trends_scan as ts

# Geo code sets
MONEY_GEOS = ["US", "CA", "GB", "DE", "FR", "NL", "SE", "AU"]
ASIA_GEOS = ["IN", "ID", "PH", "PK", "VN", "BD", "TH", "JP", "KR", "CN"]
EMERGING_GEOS = ["BR", "MX", "NG", "EG", "TR"]
ASIA_SKEW_SET = {"IN", "ID", "PH", "PK", "VN", "BD", "TH", "JP", "KR", "CN", "MY", "LK", "NP", "MM", "KH"}


def build_explore_params(term, geo, timeframe):
    """Build the exact params string that trends_scan.explore_term uses."""
    req = {
        "comparisonItem": [{"keyword": term, "geo": geo, "time": timeframe}],
        "category": 0,
        "property": "",
    }
    return urllib.parse.urlencode({
        "hl": "en-US",
        "tz": "480",
        "req": json.dumps(req, separators=(",", ":")),
    })


def fetch_geo_map(http, term, geo, timeframe):
    """
    Re-fetch the explore response (cached) to get the GEO_MAP widget,
    then fetch the comparedgeo widget data.
    Returns a dict with geo_map_top10, money_geos, asia_geos, emerging_geos, top3_share.
    Raises on failure.
    """
    # Re-get the explore response with identical params (should be cached)
    params_str = build_explore_params(term, geo, timeframe)
    explore_url = "https://trends.google.com/trends/api/explore"
    explore_bytes = http.get(explore_url, params_str, need_cookies=True)

    # Parse the explore response to find widgets
    explore_text = explore_bytes.decode("utf-8")
    explore_data = json.loads(ts._strip_prefix(explore_text))
    widgets = explore_data.get("widgets", [])

    geo_map_widget = None
    for w in widgets:
        if w.get("id") == "GEO_MAP":
            geo_map_widget = w
            break

    if geo_map_widget is None:
        raise ValueError("GEO_MAP widget not found in explore response")

    # Build the comparedgeo request
    widget_req = geo_map_widget.get("request", {})
    widget_token = geo_map_widget.get("token", "")

    comparedgeo_params = urllib.parse.urlencode({
        "hl": "en-US",
        "tz": "480",
        "req": json.dumps(widget_req, separators=(",", ":")),
        "token": widget_token,
    })

    comparedgeo_url = "https://trends.google.com/trends/api/widgetdata/comparedgeo"
    geo_bytes = http.get(comparedgeo_url, comparedgeo_params, need_cookies=True)
    geo_text = geo_bytes.decode("utf-8")
    geo_data = json.loads(ts._strip_prefix(geo_text))

    # Parse default.geoMapData
    default_data = geo_data.get("default", {})
    geo_map_data = default_data.get("geoMapData", [])

    if not geo_map_data:
        raise ValueError("geoMapData is empty")

    # Build list of {geoCode, geoName, value}
    entries = []
    for item in geo_map_data:
        geo_code = item.get("geoCode", "")
        geo_name = item.get("geoName", "")
        value_list = item.get("value", [])
        value = value_list[0] if value_list else 0
        entries.append({"geoCode": geo_code, "geoName": geo_name, "value": value})

    # Sort by value descending
    entries.sort(key=lambda x: x["value"], reverse=True)

    # Top 10
    geo_map_top10 = entries[:10]

    # Top 3 geoCodes
    top3_share = [e["geoCode"] for e in entries[:3]]

    # Build lookup by geoCode
    geo_lookup = {e["geoCode"]: e["value"] for e in entries}

    # money_geos
    money_geos = {}
    for code in MONEY_GEOS:
        money_geos[code] = geo_lookup.get(code)

    # asia_geos
    asia_geos = {}
    for code in ASIA_GEOS:
        asia_geos[code] = geo_lookup.get(code)

    # emerging_geos
    emerging_geos = {}
    for code in EMERGING_GEOS:
        emerging_geos[code] = geo_lookup.get(code)

    return {
        "geo_map_top10": geo_map_top10,
        "money_geos": money_geos,
        "asia_geos": asia_geos,
        "emerging_geos": emerging_geos,
        "top3_share": top3_share,
    }


def main():
    parser = argparse.ArgumentParser(description="Worldwide trends scan companion")
    parser.add_argument("--config", default="watchlist.json", help="Path to config JSON")
    parser.add_argument("--date", default="2026-11-29-ww", help="Date label for cache/output")
    parser.add_argument("--max-terms", type=int, default=None, help="Max terms to process (debug)")
    parser.add_argument("--timeframe", default=None, help="Timeframe override (e.g. today 1-m)")
    args = parser.parse_args()

    # Load config
    try:
        config = ts.load_config(args.config)
    except Exception as e:
        ts.log(f"FATAL: Could not load config: {e}")
        sys.exit(1)

    # Determine timeframe
    timeframe = args.timeframe or config.get("timeframe", "today 1-m")

    # Determine sleep_seconds
    sleep_seconds = config.get("sleep_seconds", [4, 8])
    if isinstance(sleep_seconds, list):
        # Use the first value or average; trends_scan expects a number
        sleep_val = sleep_seconds[0] if sleep_seconds else 4
    else:
        sleep_val = sleep_seconds

    # Setup directories
    cache_dir = os.path.join("cache", args.date)
    os.makedirs(cache_dir, exist_ok=True)
    reports_dir = "reports"
    os.makedirs(reports_dir, exist_ok=True)
    output_path = os.path.join(reports_dir, f"{args.date}.json")

    # Create HTTP client
    http = ts.TrendsHTTP(cache_dir, [sleep_val, sleep_val])

    # Collect terms from config groups
    groups = config.get("groups", {})
    terms = []
    for group_name in ["video", "software"]:
        group_terms = groups.get(group_name, [])
        for t in group_terms:
            terms.append((t, group_name))

    if args.max_terms is not None:
        terms = terms[:args.max_terms]

    ts.log(f"Processing {len(terms)} terms with timeframe '{timeframe}'")

    results = []
    skipped = []

    for term, group in terms:
        # Check if blocked
        if ts.explore_blocked:
            ts.log(f"Skipping {term} (explore blocked)")
            skipped.append(term)
            continue

        ts.log(f"Processing: {term} (group: {group})")

        # Step 2: explore_term
        try:
            r = ts.explore_term(http, term, "", timeframe)
        except Exception as e:
            ts.log(f"ERROR exploring {term}: {e}")
            r = {
                "term": term,
                "geo": "",
                "timeframe": timeframe,
                "error": str(e),
            }
            r["group"] = group
            results.append(r)
            if ts.explore_blocked:
                ts.log(f"Explore blocked during {term}, stopping")
                break
            continue

        r["group"] = group

        # Step 3: fetch geo map data
        try:
            geo_info = fetch_geo_map(http, term, "", timeframe)
            r.update(geo_info)
        except Exception as e:
            ts.log(f"ERROR fetching geo map for {term}: {e}")
            r["geo_map_error"] = str(e)
            if ts.explore_blocked:
                ts.log(f"Explore blocked during geo map fetch for {term}, stopping")
                results.append(r)
                break
            results.append(r)
            continue

        # Step 4: Derived flags
        top3 = r.get("top3_share", [])
        asia_count = sum(1 for code in top3 if code in ASIA_SKEW_SET)
        r["asia_skewed"] = asia_count >= 2

        money_geos = r.get("money_geos", {})
        money_values = [v for v in money_geos.values() if v is not None]
        r["money_max"] = max(money_values) if money_values else None

        results.append(r)

        # Check if blocked after this term
        if ts.explore_blocked:
            ts.log(f"Explore blocked after {term}, stopping")
            break

    # Build output
    generated_at = datetime.now(timezone.utc).isoformat()
    output = {
        "date": args.date,
        "generated_at": generated_at,
        "timeframe": timeframe,
        "geo": "WORLDWIDE",
        "results": results,
        "skipped": skipped,
        "endpoint_status": {
            "explore_calls_ok": ts.explore_calls_ok,
            "explore_calls_failed": ts.explore_calls_failed,
            "http_429_count": ts.http_429_count,
            "cached_hits": ts.cached_hits,
            "explore_blocked": ts.explore_blocked,
            "explore_blocked_reason": ts.explore_blocked_reason,
        },
        "errors": ts.explore_errors,
    }

    # Write JSON
    try:
        ts.atomic_write_json(output_path, output)
        ts.log(f"Output written to {output_path}")
    except Exception as e:
        ts.log(f"FATAL: Could not write output: {e}")
        sys.exit(1)

    # Exit code
    if ts.explore_blocked:
        ts.log("Completed but explore was blocked")
        sys.exit(2)
    else:
        ts.log("Completed successfully")
        sys.exit(0)


if __name__ == "__main__":
    main()
