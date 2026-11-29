# Startup Radar (personal research source)

This is a personal, non-commercial research toolkit that Hangyu Kuang runs only on his home computer. It is published here so Reddit can review the source as part of a Data API access request. It is not a product, a hosted service, or a dataset.

## What it does

The scripts scan public product and startup directories, Google Trends (for personal research), and — when permitted — public Reddit posts and comments about software products. Results are written as private local notes on the same home computer. Local language-model calls, when used, go to a router on `127.0.0.1` (a machine-local service). This package does not include fetched pages, reports, caches, or any Reddit content.

## Reddit use (read-only)

Toward Reddit, this toolkit is read-only:

- It does not post, comment, vote, or send messages.
- It does not redistribute, sell, or publish Reddit data.
- It does not use Reddit content to train a model.

Current deep-research code can look up public Reddit posts and comments through the pullpush.io archive API because reddit.com often blocks unauthenticated scripted access (HTTP 403). There are no Reddit credentials, tokens, client ids, or client secrets in this source. If official Data API access is granted, the intended use remains the same: read public posts and comments about software products, write private local notes, and stay within the free rate limits.

## Layout

```
startup-radar-src/
  README.md                 This file
  LICENSE                   Review / personal-source notice
  google-trends-scan/       Daily Google Trends demand scan
  site-scan/                Daily scan of 15 public startup/revenue directories
  startup-radar-deep/       Deeper per-company public-web research
```

### `google-trends-scan/`

- `trends_scan.py` — core daily scanner (Python standard library).
- `ww_scan.py` / `global_merge.py` — optional worldwide / merge helpers.
- `run_daily.sh` — daily entry point. Waits for the local model router, then runs the scan.
- `watchlist.json` — live classification: regions and term groups.
- `watchlist-ww.json` — shorter term list used for a one-off worldwide run.
- `categories.md` — human-readable documentation of those term groups.
- `README.md` — operator notes for the Trends pipeline (Chinese).

Reports, caches, and logs are not included in this package.

### `site-scan/`

- `scan.py` — read-only crawl of 15 public directories (see `SITES.md`).
- `combined.py` — cross-site daily digest written by the local model.
- `deepnew.py` — deeper research for newly seen products.
- `status.py` — writes a local run status file.
- `run_daily.sh` — daily entry point.
- `lib/websearch.py`, `lib/render.py`, `lib/common.py`, `lib/deep.py` — shared helpers.

Virtualenvs, output folders, work caches, probe HTML, and tarballs are not included. The local `make_sync_tar.sh` helper (used only to archive private local outputs) is also omitted.

### `startup-radar-deep/`

- `deep.py` / `websearch.py` — per-company public-page fetch and public-web search (Google News, pullpush Reddit archive, Hacker News, App Store review RSS).
- `backfill_reddit.py` — marks companies whose Reddit archive search was skipped because of HTTP 429, so they can be retried later.
- `failures.py` — lists public pages that failed to fetch.
- `run.sh`, `watchdog.sh`, `progress.sh` — local runners.

Fetched pages, company report dumps, manifests, logs, and tarballs are not included.

## Classification and watchlists

Google Trends terms are grouped in `google-trends-scan/watchlist.json`:

- `groups.video` — video editors, short-form editing, captions, and AI video tools.
- `groups.software` — broader software demand, including AI tools and productivity terms.

Regions are limited to the United States, Canada, and a short list of European geos (US, CA, GB, DE, FR, NL, SE). The site-scan source list is the `SITES` map in `site-scan/scan.py`, documented in `site-scan/SITES.md`.

## Secrets and configuration

This package contains no API keys, tokens, passwords, cookies, client ids, or client secrets. Optional local paths default to generic home-directory examples such as `~/Work/qwen-dev/...`. A local LLM router is expected at `http://127.0.0.1:4000` when model steps are enabled; those calls do not require a cloud API key in this source. If you run the scripts yourself, point them at your own local paths and services. Do not commit credentials.
