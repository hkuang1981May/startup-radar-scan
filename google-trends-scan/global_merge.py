#!/usr/bin/env python3
"""global_merge.py - Merge US and WW Google Trends reports into global data."""

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional


def safe_get(d: Optional[Dict], key: str, default: Any = None) -> Any:
    """Safely get a value from a dict, handling None."""
    if d is None:
        return default
    return d.get(key, default)


def fmt_pct(val: Any) -> str:
    """Format a percentage value for display."""
    if val is None:
        return "-"
    try:
        return f"{val:.1f}%"
    except (TypeError, ValueError):
        return str(val)


def fmt_num(val: Any) -> str:
    """Format a number for display."""
    if val is None:
        return "-"
    try:
        if isinstance(val, float):
            return f"{val:.1f}"
        return str(val)
    except (TypeError, ValueError):
        return str(val)


def fmt_rising(rising_queries: Optional[List[Dict]], top_n: int = 3) -> str:
    """Format rising queries as 'query (fv)' strings, top N."""
    if not rising_queries:
        return "-"
    parts = []
    for rq in rising_queries[:top_n]:
        if rq is None:
            continue
        q = safe_get(rq, "query", "")
        fv = safe_get(rq, "formattedValue", "")
        if fv:
            parts.append(f"{q} ({fv})")
        else:
            parts.append(str(q))
    if not parts:
        return "-"
    return " | ".join(parts)


def compute_eu_vs_us(geo_compare: Optional[List[Dict]]) -> Optional[float]:
    """Compute mean rel_us of GB, DE, FR from chunk 0 of geo_compare."""
    if not geo_compare:
        return None
    # geo_compare is a list of entries, each with "geos" list
    # We need to find GB, DE, FR in chunk 0
    target_geos = {"GB", "DE", "FR"}
    rel_us_values = []
    for entry in geo_compare:
        if entry is None:
            continue
        geos = safe_get(entry, "geos", [])
        if not geos:
            continue
        for g in geos:
            if g is None:
                continue
            chunk = safe_get(g, "chunk", 0)
            if chunk != 0:
                continue
            geo = safe_get(g, "geo", "")
            if geo in target_geos:
                rel_us = safe_get(g, "rel_us", None)
                if rel_us is not None:
                    try:
                        rel_us_values.append(float(rel_us))
                    except (TypeError, ValueError):
                        pass
    if not rel_us_values:
        return None
    mean_val = sum(rel_us_values) / len(rel_us_values)
    return round(mean_val, 2)


def build_row(
    term: str,
    us_entry: Optional[Dict],
    ww_entry: Optional[Dict],
    ww_skipped: List[str],
) -> Dict[str, Any]:
    """Build a single merged row for a term."""
    # US fields
    us_avg90 = safe_get(us_entry, "avg90", None) if us_entry else None
    us_wow = safe_get(us_entry, "wow_pct", None) if us_entry else None
    us_mom = safe_get(us_entry, "mom_pct", None) if us_entry else None
    us_low = safe_get(us_entry, "low_volume", False) if us_entry else False
    us_rising = fmt_rising(safe_get(us_entry, "rising_queries", None) if us_entry else None)
    geo_compare = safe_get(us_entry, "geo_compare", None) if us_entry else None

    # WW fields
    ww_avg90 = safe_get(ww_entry, "avg90", None) if ww_entry else None
    ww_wow = safe_get(ww_entry, "wow_pct", None) if ww_entry else None
    ww_mom = safe_get(ww_entry, "mom_pct", None) if ww_entry else None
    ww_low = safe_get(ww_entry, "low_volume", False) if ww_entry else False
    ww_rising = fmt_rising(safe_get(ww_entry, "rising_queries", None) if ww_entry else None)

    # Top 3 geos from WW
    top3 = []
    if ww_entry:
        top3_share = safe_get(ww_entry, "top3_share", None)
        if top3_share and isinstance(top3_share, list):
            top3 = [str(g) for g in top3_share]
        else:
            # Fallback: try geo_map_top10
            geo_map_top10 = safe_get(ww_entry, "geo_map_top10", None)
            if geo_map_top10 and isinstance(geo_map_top10, list):
                for g in geo_map_top10[:3]:
                    if g is None:
                        continue
                    code = safe_get(g, "geoCode", "")
                    if code:
                        top3.append(str(code))

    # Asia skewed
    asia_skewed = safe_get(ww_entry, "asia_skewed", False) if ww_entry else False
    if not isinstance(asia_skewed, bool):
        asia_skewed = bool(asia_skewed)

    # Money max
    money_max = safe_get(ww_entry, "money_max", None) if ww_entry else None
    if money_max is not None:
        try:
            money_max = int(money_max)
        except (TypeError, ValueError):
            money_max = None

    # Money geos
    money_geos = safe_get(ww_entry, "money_geos", None) if ww_entry else None
    if money_geos is not None and not isinstance(money_geos, dict):
        money_geos = None

    # IN value
    in_val = None
    if ww_entry:
        asia_geos = safe_get(ww_entry, "asia_geos", None)
        if asia_geos and isinstance(asia_geos, dict):
            in_val = asia_geos.get("IN", None)

    # BR value
    br_val = None
    if ww_entry:
        emerging_geos = safe_get(ww_entry, "emerging_geos", None)
        if emerging_geos and isinstance(emerging_geos, dict):
            br_val = emerging_geos.get("BR", None)

    # Group
    group = None
    if us_entry:
        group = safe_get(us_entry, "group", None)
    if group is None and ww_entry:
        group = safe_get(ww_entry, "group", None)

    # Market class
    if money_max is None:
        market_class = "无数据"
    elif money_max >= 40:
        market_class = "钱市场强"
    elif money_max >= 15:
        market_class = "钱市场中"
    else:
        market_class = "钱市场冷"

    # hot_ww_cold_money
    hot_ww_cold_money = bool(asia_skewed) and (money_max is None or money_max < 25)

    # eu_vs_us
    eu_vs_us = compute_eu_vs_us(geo_compare)

    # ww_error
    ww_error = None
    if ww_entry:
        err = safe_get(ww_entry, "error", None)
        if err:
            ww_error = str(err)
        else:
            gme = safe_get(ww_entry, "geo_map_error", None)
            if gme:
                ww_error = str(gme)
    if ww_error is None and term in ww_skipped:
        ww_error = "skipped"

    return {
        "term": term,
        "group": group,
        "us_avg90": us_avg90,
        "us_wow": us_wow,
        "us_mom": us_mom,
        "us_low": us_low,
        "ww_avg90": ww_avg90,
        "ww_wow": ww_wow,
        "ww_mom": ww_mom,
        "ww_low": ww_low,
        "top3": top3,
        "asia_skewed": asia_skewed,
        "money_max": money_max,
        "money_geos": money_geos,
        "IN": in_val,
        "BR": br_val,
        "us_rising": us_rising,
        "ww_rising": ww_rising,
        "geo_compare": geo_compare,
        "ww_error": ww_error,
        "market_class": market_class,
        "hot_ww_cold_money": hot_ww_cold_money,
        "eu_vs_us": eu_vs_us,
    }


def load_json(path: str) -> Optional[Dict]:
    """Load a JSON file, returning None on failure."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError) as e:
        print(f"Warning: Could not load {path}: {e}", file=sys.stderr)
        return None


def get_us_terms(us_data: Optional[Dict]) -> List[str]:
    """Extract terms from US data in order."""
    if not us_data:
        return []
    terms = []
    explore_results = safe_get(us_data, "explore_results", None)
    if explore_results and isinstance(explore_results, list):
        for entry in explore_results:
            if entry is None:
                continue
            t = safe_get(entry, "term", None)
            if t:
                terms.append(str(t))
    return terms


def get_ww_terms(ww_data: Optional[Dict]) -> List[str]:
    """Extract terms from WW data in order."""
    if not ww_data:
        return []
    terms = []
    results = safe_get(ww_data, "results", None)
    if results and isinstance(results, list):
        for entry in results:
            if entry is None:
                continue
            t = safe_get(entry, "term", None)
            if t:
                terms.append(str(t))
    return terms


def get_us_entry(us_data: Optional[Dict], term: str) -> Optional[Dict]:
    """Find US entry for a term."""
    if not us_data:
        return None
    explore_results = safe_get(us_data, "explore_results", None)
    if explore_results and isinstance(explore_results, list):
        for entry in explore_results:
            if entry is None:
                continue
            if safe_get(entry, "term", None) == term:
                return entry
    return None


def get_ww_entry(ww_data: Optional[Dict], term: str) -> Optional[Dict]:
    """Find WW entry for a term."""
    if not ww_data:
        return None
    results = safe_get(ww_data, "results", None)
    if results and isinstance(results, list):
        for entry in results:
            if entry is None:
                continue
            if safe_get(entry, "term", None) == term:
                return entry
    return None


def get_ww_skipped(ww_data: Optional[Dict]) -> List[str]:
    """Get skipped terms from WW data."""
    if not ww_data:
        return []
    skipped = safe_get(ww_data, "skipped", None)
    if skipped and isinstance(skipped, list):
        return [str(s) for s in skipped]
    return []


def get_ww_endpoint_status(ww_data: Optional[Dict]) -> Any:
    """Get endpoint status from WW data."""
    if not ww_data:
        return None
    return safe_get(ww_data, "endpoint_status", None)


def format_cell(val: Any, is_low: bool = False) -> str:
    """Format a cell value for markdown table."""
    if is_low:
        return "低量"
    if val is None:
        return "-"
    return str(val)


def format_pct_cell(val: Any, is_low: bool = False) -> str:
    """Format a percentage cell for markdown table."""
    if is_low:
        return "低量"
    if val is None:
        return "-"
    try:
        return f"{float(val):.1f}%"
    except (TypeError, ValueError):
        return str(val)


def format_num_cell(val: Any, is_low: bool = False) -> str:
    """Format a number cell for markdown table."""
    if is_low:
        return "低量"
    if val is None:
        return "-"
    try:
        v = float(val)
        if v == int(v):
            return str(int(v))
        return f"{v:.1f}"
    except (TypeError, ValueError):
        return str(val)


def format_top3(top3: List[str]) -> str:
    """Format top3 list for display."""
    if not top3:
        return "-"
    return ", ".join(top3)


def format_money_max(money_max: Any) -> str:
    """Format money_max for display."""
    if money_max is None:
        return "-"
    try:
        return str(int(money_max))
    except (TypeError, ValueError):
        return str(money_max)


def format_bool(val: Any) -> str:
    """Format boolean for display."""
    if val is None:
        return "-"
    return "是" if val else "否"


def generate_markdown(rows: List[Dict[str, Any]]) -> str:
    """Generate the markdown output."""
    lines = []
    lines.append("# 全球合并报告")
    lines.append("")
    lines.append("> 注：geo map 数值为 Google 地区兴趣指数（该国搜索量占比，最高国家=100），**不是搜索量**。")
    lines.append("")

    # Split rows by group
    group_a_terms = set()
    group_b_terms = set()
    for row in rows:
        g = row.get("group")
        if g is None:
            continue
        g_str = str(g).lower()
        if "视频" in g_str or "剪辑" in g_str or "video" in g_str or "edit" in g_str:
            group_a_terms.add(row["term"])
        elif "软件" in g_str or "software" in g_str or "app" in g_str:
            group_b_terms.add(row["term"])

    # If no group info, put all in Table A
    if not group_a_terms and not group_b_terms:
        group_a_terms = {row["term"] for row in rows}

    def write_table(title: str, terms: set, rows: List[Dict[str, Any]]) -> None:
        filtered = [r for r in rows if r["term"] in terms]
        if not filtered:
            return
        lines.append(f"## {title}")
        lines.append("")
        header = "| 词 | 美国90天均值 | 美国7天变化 | 全球90天均值 | 全球7天变化 | 全球前三国家 | 钱市场最高(US/CA/欧/AU) | IN | 判断(market_class) | 亚洲主导? |"
        sep = "|---|---|---|---|---|---|---|---|---|---|"
        lines.append(header)
        lines.append(sep)
        for r in filtered:
            term = r.get("term", "")
            us_avg90 = format_num_cell(r.get("us_avg90"), r.get("us_low", False))
            us_wow = format_pct_cell(r.get("us_wow"), r.get("us_low", False))
            ww_avg90 = format_num_cell(r.get("ww_avg90"), r.get("ww_low", False))
            ww_wow = format_pct_cell(r.get("ww_wow"), r.get("ww_low", False))
            top3 = format_top3(r.get("top3", []))
            money_max = format_money_max(r.get("money_max"))
            in_val = r.get("IN")
            in_str = format_num_cell(in_val) if in_val is not None else "-"
            market_class = r.get("market_class", "-")
            asia_skewed = format_bool(r.get("asia_skewed"))
            lines.append(f"| {term} | {us_avg90} | {us_wow} | {ww_avg90} | {ww_wow} | {top3} | {money_max} | {in_str} | {market_class} | {asia_skewed} |")
        lines.append("")
        lines.append("来源：【Google Trends Explore 非官方接口，相对指数0-100】；国家值为地区相对热度（第一名=100），不是搜索量")
        lines.append("")

    write_table("表A：全球 vs 美国 · 视频/剪辑", group_a_terms, rows)
    write_table("表B：全球 vs 美国 · 更广软件", group_b_terms, rows)

    # Table C: hot_ww_cold_money
    lines.append("## 表C：全球热、钱市场冷（不按这个需求做）")
    lines.append("")
    header_c = "| 词 | 全球前三 | 钱市场最高 | IN |"
    sep_c = "|---|---|---|---|"
    lines.append(header_c)
    lines.append(sep_c)
    c_rows = [r for r in rows if r.get("hot_ww_cold_money")]
    if not c_rows:
        lines.append("| - | - | - | - |")
    else:
        for r in c_rows:
            term = r.get("term", "")
            top3 = format_top3(r.get("top3", []))
            money_max = format_money_max(r.get("money_max"))
            in_val = r.get("IN")
            in_str = format_num_cell(in_val) if in_val is not None else "-"
            lines.append(f"| {term} | {top3} | {money_max} | {in_str} |")
    lines.append("")

    # Table D: ww_rising
    lines.append("## 表D：全球上升相关搜索（非美国口径）")
    lines.append("")
    header_d = "| 词 | 全球上升相关搜索 |"
    sep_d = "|---|---|"
    lines.append(header_d)
    lines.append(sep_d)
    d_rows = [r for r in rows if r.get("ww_rising") and r["ww_rising"] != "-"]
    if not d_rows:
        lines.append("| - | - |")
    else:
        for r in d_rows:
            term = r.get("term", "")
            ww_rising = r.get("ww_rising", "-")
            lines.append(f"| {term} | {ww_rising} |")
    lines.append("")

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Merge US and WW Google Trends reports.")
    parser.add_argument("--us", default="reports/2026-11-29.json", help="US report JSON path")
    parser.add_argument("--ww", default="reports/2026-11-29-ww.json", help="WW report JSON path")
    parser.add_argument("--out-json", default="reports/2026-11-29-global-data.json", help="Output JSON path")
    parser.add_argument("--out-md", default="reports/2026-11-29-global-tables.md", help="Output markdown path")
    args = parser.parse_args()

    # Load data
    us_data = load_json(args.us)
    ww_data = load_json(args.ww)

    # Get terms in order: US first, then WW-only
    us_terms = get_us_terms(us_data)
    ww_terms = get_ww_terms(ww_data)
    ww_skipped = get_ww_skipped(ww_data)

    # Union of terms, US order first
    all_terms = list(us_terms)
    for t in ww_terms:
        if t not in all_terms:
            all_terms.append(t)
    # Also add skipped terms if not already present
    for t in ww_skipped:
        if t not in all_terms:
            all_terms.append(t)

    # Build rows
    rows = []
    for term in all_terms:
        us_entry = get_us_entry(us_data, term)
        ww_entry = get_ww_entry(ww_data, term)
        row = build_row(term, us_entry, ww_entry, ww_skipped)
        rows.append(row)

    # Endpoint status
    endpoint_status = get_ww_endpoint_status(ww_data)

    # Notes
    notes = [
        "geo map 数值为 Google 地区兴趣指数（该国搜索量占比，最高国家=100），不是搜索量。",
        "来源：Google Trends Explore 非官方接口，相对指数 0-100。",
    ]

    # Output JSON
    output = {
        "rows": rows,
        "ww_endpoint_status": endpoint_status,
        "notes": notes,
    }

    # Ensure output directories exist
    out_json_dir = os.path.dirname(args.out_json)
    if out_json_dir:
        os.makedirs(out_json_dir, exist_ok=True)
    out_md_dir = os.path.dirname(args.out_md)
    if out_md_dir:
        os.makedirs(out_md_dir, exist_ok=True)

    with open(args.out_json, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    # Generate and write markdown
    md_content = generate_markdown(rows)
    with open(args.out_md, "w", encoding="utf-8") as f:
        f.write(md_content)

    print(f"Row count: {len(rows)}")


if __name__ == "__main__":
    main()
