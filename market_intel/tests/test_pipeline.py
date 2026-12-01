import json
import sqlite3

import pytest

from conftest import cfg, page_html
from mi.pipeline import Pipeline, RunLocked
from mi.safety import UnsafeURL, check_url
from mi.tavily import Tavily
from mi.urlnorm import normalize

import httpx


def run(con, site, tmp_path, tav=None, kind="monitor", **kw):
    f = site.fetcher()
    return Pipeline(con, cfg(**kw), f, tav, data_dir=tmp_path, kind=kind).run()


def count(con, sql, *a):
    return con.execute(sql, a).fetchone()[0]


def test_urlnorm_drops_tracking_keeps_meaningful():
    assert normalize("HTTPS://Shop.Example.test:443/a?utm_source=x&b=2&a=1#frag") == "https://shop.example.test/a?a=1&b=2"
    assert normalize("/x", "https://a.test/y") == "https://a.test/x"


def test_ssrf_guard():
    for bad in ["http://127.0.0.1/", "http://169.254.169.254/latest", "file:///etc/passwd", "http://evil.test/"]:
        with pytest.raises(UnsafeURL):
            check_url(bad, ["127.0.0.1", "169.254.169.254"] if "evil" not in bad and "file" not in bad else ["x.test"])


# ---- Test 1: initial crawl ----
def test_1_baseline(con, site, tmp_path):
    s = run(con, site, tmp_path, kind="baseline")
    assert s["new"] == 3 and s["excluded"] == 1            # /login excluded WITH a reason
    assert count(con, "SELECT COUNT(*) FROM documents WHERE is_current=1") == 3
    assert count(con, "SELECT exclude_reason FROM source_pages WHERE url LIKE '%/login/'") is not None
    rec = con.execute("SELECT * FROM extracted_records WHERE record_type='vehicle'").fetchone()
    p = json.loads(rec["payload"])
    assert p["engine_displacement_cc"] == 1198 and "hybrid" in p["powertrain"] and p["fuel_tank_l"] == 36
    assert p["price"] is None and p["price_type"] == "not_published"      # never invent a price
    assert rec["source_url"].endswith("/models/zeta/")
    f = con.execute("SELECT * FROM dataset_files").fetchone()
    assert f["sha256"] and f["size"] > 0 and f["extraction_status"] == "ok" and "version one" in f["text"]


# ---- Test 2: unchanged run is (almost) free ----
def test_2_unchanged_skips_everything(con, site, tmp_path):
    run(con, site, tmp_path, kind="baseline")
    site.hits.clear(); site.heads.clear()
    s = run(con, site, tmp_path)
    assert site.hits == []                                  # not a single page/PDF body downloaded
    assert site.heads == ["/files/zeta.pdf"]               # only one cheap HEAD for the hint-less PDF
    assert s.get("new", 0) == 0 and s.get("updated", 0) == 0 and s["unchanged"] >= 4
    assert count(con, "SELECT COUNT(*) FROM documents") == 3
    assert count(con, "SELECT COUNT(*) FROM dataset_files") == 1


# ---- Test 3: changed content ----
def test_3_changed_content_versions_and_boilerplate_ignored(con, site, tmp_path):
    run(con, site, tmp_path, kind="baseline")
    # (a) only the menu/footer changes, source bumps lastmod -> fetched but NO new version
    site.pages["/about/"] = page_html("About", "We sell cars", menu="Home | Models | Contact | NEW MENU ITEM")
    site.lastmod["/about/"] = "2026-06-01T00:00:00+00:00"
    s = run(con, site, tmp_path)
    assert s.get("updated", 0) == 0 and count(con, "SELECT COUNT(*) FROM documents") == 3
    # (b) real content change
    site.pages["/about/"] = page_html("About", "We sell cars and trucks now")
    site.lastmod["/about/"] = "2026-07-01T00:00:00+00:00"
    s = run(con, site, tmp_path)
    assert s["updated"] == 1
    rows = con.execute("SELECT version,is_current,prev_version,change_summary FROM documents d JOIN source_pages p ON p.id=d.page_id "
                       "WHERE p.url LIKE '%/about/' ORDER BY version").fetchall()
    assert [(r["version"], r["is_current"]) for r in rows] == [(1, 0), (2, 1)]      # history preserved
    assert rows[1]["prev_version"] == 1
    assert json.loads(rows[1]["change_summary"])["added_count"] >= 1
    # only the changed page was fetched
    assert count(con, "SELECT COUNT(*) FROM content_blocks WHERE is_current=1") > 0


# ---- Test 4: new page ----
def test_4_new_page_registered_once(con, site, tmp_path):
    run(con, site, tmp_path, kind="baseline")
    site.pages["/news/"] = page_html("News", "Fresh announcement from the shop")
    s1 = run(con, site, tmp_path)
    s2 = run(con, site, tmp_path)
    assert s1["new"] == 1 and s2.get("new", 0) == 0
    assert count(con, "SELECT COUNT(*) FROM source_pages WHERE url LIKE '%/news/'") == 1
    assert count(con, "SELECT COUNT(*) FROM documents d JOIN source_pages p ON p.id=d.page_id WHERE p.url LIKE '%/news/'") == 1


# ---- Test 5: duplicate content at different URLs + revert case ----
def test_5_duplicate_content_alias_and_promotion(con, site, tmp_path):
    site.pages["/a/"] = page_html("Same", "Identical body text for the duplicate test case")
    site.pages["/b/"] = page_html("Same", "Identical body text for the duplicate test case")
    s = run(con, site, tmp_path, kind="baseline")
    assert s["skipped_dup"] == 1
    assert count(con, "SELECT COUNT(*) FROM documents WHERE title='Same'") == 1
    al = con.execute("SELECT p.url FROM document_aliases a JOIN source_pages p ON p.id=a.page_id").fetchone()
    assert al["url"].endswith("/b/")                                     # provenance kept for the duplicate URL
    # canonical page changes -> the alias page must not lose its content
    site.pages["/a/"] = page_html("Same", "A is now different text entirely for this page")
    site.lastmod["/a/"] = "2026-08-01T00:00:00+00:00"
    run(con, site, tmp_path)
    b = con.execute("SELECT d.is_current FROM documents d JOIN source_pages p ON p.id=d.page_id WHERE p.url LIKE '%/b/'").fetchall()
    assert [r[0] for r in b] == [1]                                      # /b/ was promoted to its own current doc
    assert count(con, "SELECT COUNT(*) FROM document_aliases") == 0


def test_5b_revert_A_B_A_does_not_collide(con, site, tmp_path):
    run(con, site, tmp_path, kind="baseline")
    for i, body in enumerate(["We sell trucks", "We sell cars"], start=1):      # B then back to original-ish A
        site.pages["/about/"] = page_html("About", body)
        site.lastmod["/about/"] = f"2026-09-0{i}T00:00:00+00:00"
        run(con, site, tmp_path)
    site.pages["/about/"] = page_html("About", "We sell cars")      # same as v1 content -> revert
    site.pages["/about/"] = page_html("About", "We sell cars")
    versions = con.execute("SELECT version,content_hash FROM documents d JOIN source_pages p ON p.id=d.page_id WHERE p.url LIKE '%/about/' ORDER BY version").fetchall()
    assert len(versions) == 3 and versions[0]["content_hash"] == versions[2]["content_hash"]   # A,B,A all stored


# ---- Test 6: failures ----
def test_6_failures_keep_previous_version(con, site, tmp_path):
    run(con, site, tmp_path, kind="baseline")
    before = con.execute("SELECT id,content_hash FROM documents WHERE is_current=1 ORDER BY id").fetchall()
    for mode in ("timeout", 500, 404):
        site.fail["/about/"] = mode
        site.lastmod["/about/"] = f"2026-10-0{1 if mode == 'timeout' else 2 if mode == 500 else 3}T00:00:00+00:00"
        site.hits.clear()
        s = run(con, site, tmp_path)
        assert s["failed"] >= 1
    after = con.execute("SELECT id,content_hash FROM documents WHERE is_current=1 ORDER BY id").fetchall()
    assert [tuple(r) for r in before] == [tuple(r) for r in after]       # previous version intact
    p = con.execute("SELECT status,consecutive_failures FROM source_pages WHERE url LIKE '%/about/'").fetchone()
    assert p["consecutive_failures"] >= 1
    # retry with exponential backoff: 5xx/timeouts are attempted 3x within one fetch
    site.fail["/about/"] = "timeout"
    site.hits.clear()
    run(con, site, tmp_path)
    assert site.hits.count("/about/") == 3
    # recovery
    del site.fail["/about/"]
    s = run(con, site, tmp_path)
    assert count(con, "SELECT consecutive_failures FROM source_pages WHERE url LIKE '%/about/'") == 0


def test_removed_only_after_threshold(con, site, tmp_path):
    run(con, site, tmp_path, kind="baseline")
    del site.pages["/about/"]
    for _ in range(2):
        run(con, site, tmp_path)
    assert count(con, "SELECT status FROM source_pages WHERE url LIKE '%/about/'") == "active"
    run(con, site, tmp_path)
    assert count(con, "SELECT status FROM source_pages WHERE url LIKE '%/about/'") == "removed"
    assert count(con, "SELECT COUNT(*) FROM documents WHERE is_current=1 AND page_id IN (SELECT id FROM source_pages WHERE url LIKE '%/about/')") == 1  # history kept


def test_changed_pdf_versioned(con, site, tmp_path):
    from conftest import make_pdf
    run(con, site, tmp_path, kind="baseline", verify_interval_hours=0)
    site.pdfs["/files/zeta.pdf"] = make_pdf("ZETA brochure version TWO")
    run(con, site, tmp_path, verify_interval_hours=0)
    rows = con.execute("SELECT version,is_current FROM dataset_files ORDER BY version").fetchall()
    assert [(r[0], r[1]) for r in rows] == [(1, 0), (2, 1)]


def test_run_lock_prevents_concurrent_runs(con, site, tmp_path):
    p1 = Pipeline(con, cfg(), site.fetcher(), data_dir=tmp_path)
    p1.sid = p1._source_id()
    p1._acquire()
    with pytest.raises(RunLocked):
        run(con, site, tmp_path)


def test_tavily_fallback_batched_and_usage_logged(con, site, tmp_path):
    site.pages["/js/"] = "<html><body><main><h1>JS</h1><div id=app></div></main></body></html>"   # thin page
    calls = []

    def handler(req):
        body = json.loads(req.content)
        calls.append(body)
        return httpx.Response(200, json={"results": [{"url": u, "raw_content": "Dealer list: Colombo branch, Kandy branch. " * 8} for u in body["urls"]],
                                         "usage": {"credits": 1}})
    tav = Tavily(con, api_key="test", transport=httpx.MockTransport(handler), base="https://api.tavily.test")
    s = run(con, site, tmp_path, tav=tav, kind="baseline", min_chars=60)
    assert len(calls) == 1 and calls[0]["urls"] == [HOST_JS] and calls[0]["include_usage"] is True
    assert s["tavily_calls"] == 1 and s["tavily_credits"] == 1
    assert "Dealer list" in con.execute("SELECT cleaned_text FROM documents WHERE title='JS'").fetchone()[0]
    # unchanged second run: Tavily not called again
    run(con, site, tmp_path, tav=tav, min_chars=60)
    assert len(calls) == 1


HOST_JS = "https://shop.example.test/js/"
