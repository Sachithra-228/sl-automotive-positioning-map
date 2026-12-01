# market_intel — generic incremental web-data collector

Collects accurate, versioned data from websites into SQLite (`data/mi.sqlite`, git-ignored). First source: Toyota Lanka.
Chatbot/RAG is **out of scope**; `content_blocks` stores heading-level, hashed, chunk-ready text so RAG can be added later.

## How it keeps cost and noise low
1. **Free discovery**: sitemap → WordPress REST (every post type, paginated, + PDF media) → RSS. Tavily Map only if configured.
2. **Hints decide what to fetch** (sitemap `lastmod`, REST `modified`, ETag/304, HEAD size) — **content SHA-256 decides if it changed**.
3. Only the page's **main content** is hashed (menus/footers ignored), so boilerplate edits never create versions.
4. Unchanged run ⇒ zero page downloads (one cheap HEAD per hint-less file). Every `verify_interval_hours` pages are re-fetched anyway as a safety net.
5. **Tavily** (optional, `TAVILY_API_KEY`) is a batched fallback only for pages that return thin/JS-only content; every call + credits (`include_usage`) is logged in `api_calls`.

## Run
```bash
cd market_intel
pip install -r requirements.txt
set PYTHONPATH=src            # PowerShell: $env:PYTHONPATH="src"
python -m mi baseline         # first crawl (polite: 1.5 s/request)
python -m mi monitor          # incremental run
python -m mi report           # per-run counts + Tavily usage
python -m mi audit            # completeness audit: single-method URLs, exclusions + reasons
python -m mi schedule         # loop every interval_min (default 180); run under a service/Task Scheduler
python -m pytest tests -q     # 13 tests on a fake site (no network)
```
Copy `.env.example` to `.env` to add a Tavily key (never commit it).

## Add another website
Copy `config/sources/toyota_lk.yaml`, change `name`, `base_url`, `allowed_domains`, `discovery` (e.g. `[sitemap, rss]`,
`tavily_map` if the site has none), `exclude_patterns`, `category_rules`. Custom extractors go in `src/mi/extract.py`.

## Database (SQLite, unique constraints make ingestion idempotent)
`sources` · `source_pages` (UQ source+url; hints, etag, hash, status, miss_count) · `documents` (UQ page+version; history kept, `change_summary` diff)
· `document_aliases` (same content at another URL → provenance kept, no duplicate doc) · `content_blocks` · `dataset_files` (UQ url+sha256, versions)
· `extracted_records` (validated JSON; price/price_type/observed_at; never invented) · `runs` (unique active-run lock, stale-lock recovery)
· `url_events` (every URL gets an outcome + reason) · `api_calls` (Tavily usage).

## Safety
Domain allowlist, SSRF block (private/loopback/link-local, re-checked on every redirect), robots.txt, per-host delay, timeouts,
retry with exponential backoff (5xx/timeouts only), failed fetches never overwrite the last good version.
