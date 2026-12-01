"""Monitoring report + discovery audit (all derived from the DB)."""
import json
from datetime import datetime, timedelta, timezone


def source_report(con, name=None) -> str:
    out = []
    q = "SELECT * FROM sources" + (" WHERE name=?" if name else "")
    for s in con.execute(q, (name,) if name else ()):
        sid = s["id"]
        pages = {r["status"]: r["n"] for r in con.execute("SELECT status,COUNT(*) n FROM source_pages WHERE source_id=? GROUP BY status", (sid,))}
        docs = con.execute("SELECT COUNT(*) n FROM documents d JOIN source_pages p ON p.id=d.page_id WHERE p.source_id=?", (sid,)).fetchone()["n"]
        cur = con.execute("SELECT COUNT(*) n FROM documents d JOIN source_pages p ON p.id=d.page_id WHERE p.source_id=? AND d.is_current=1", (sid,)).fetchone()["n"]
        aliases = con.execute("SELECT COUNT(*) n FROM document_aliases a JOIN source_pages p ON p.id=a.page_id WHERE p.source_id=?", (sid,)).fetchone()["n"]
        files = con.execute("SELECT COUNT(*) n, COUNT(DISTINCT source_url) u FROM dataset_files WHERE source_id=?", (sid,)).fetchone()
        recs = con.execute("SELECT COUNT(*) n FROM extracted_records WHERE source_id=? AND is_current=1", (sid,)).fetchone()["n"]
        last = con.execute("SELECT * FROM runs WHERE source_id=? ORDER BY id DESC LIMIT 1", (sid,)).fetchone()
        nxt = None
        if s["last_checked_at"]:
            nxt = (datetime.strptime(s["last_checked_at"], "%Y-%m-%dT%H:%M:%SZ") + timedelta(minutes=s["interval_min"])).strftime("%Y-%m-%dT%H:%M:%SZ")
        out += [f"## {s['name']}  ({s['base_url']})",
                f"- status: {last['status'] if last else 'never run'} | last checked: {s['last_checked_at']} | last success: {s['last_success_at']} | next run (if scheduled): {nxt}",
                f"- pages by status: {pages} | documents: {docs} versions ({cur} current), duplicate-aliased pages: {aliases}",
                f"- files: {files['u']} urls / {files['n']} versions | structured records (current): {recs}"]
        runs = con.execute("SELECT * FROM runs WHERE source_id=? ORDER BY id DESC LIMIT 5", (sid,)).fetchall()
        out.append("\n| run | kind | status | new | updated | unchanged | dup | failed | removed | files new/upd | http reqs | tavily calls | credits |\n|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for r in reversed(runs):
            st = json.loads(r["stats_json"] or "{}")
            g = lambda k: st.get(k, 0)
            out.append(f"| {r['id']} | {r['kind']} | {r['status']} | {g('new')} | {g('updated')} | {g('unchanged')} | {g('skipped_dup')} | {g('failed')} | {g('removed')} | {g('new_file')}/{g('updated_file')} | {g('http_requests')} | {g('tavily_calls')} | {g('tavily_credits')} |")
        t = con.execute("SELECT endpoint, COUNT(*) n, COALESCE(SUM(credits),0) c, SUM(1-ok) f FROM api_calls GROUP BY endpoint").fetchall()
        out.append("\nTavily usage (all runs): " + (", ".join(f"{x['endpoint']}: {x['n']} calls, {x['c']} credits, {x['f']} failed" for x in t) or "none"))
        out.append("")
    return "\n".join(out)


def audit(con, source_id, totals=None) -> str:
    """Completeness audit: discovery-method overlap, gaps and exclusions."""
    rows = con.execute("SELECT url,kind,discovered_via,status,exclude_reason FROM source_pages WHERE source_id=?", (source_id,)).fetchall()
    n = len(rows)
    only = {}
    for r in rows:
        only.setdefault(r["discovered_via"], []).append(r["url"])
    out = [f"Registered html pages: {n}", "By discovery method(s):"]
    out += [f"  - {k}: {len(v)}" for k, v in sorted(only.items())]
    out.append("By kind: " + str({r["kind"]: r["n"] for r in con.execute("SELECT kind,COUNT(*) n FROM source_pages WHERE source_id=? GROUP BY kind", (source_id,))}))
    if totals:
        out.append(f"WP REST reported totals: {totals}")
    gaps = [r["url"] for r in rows if "," not in (r["discovered_via"] or "") and r["status"] != "excluded"]
    out.append(f"Found by only ONE method (verify manually): {len(gaps)}")
    out += [f"    {u}" for u in gaps[:25]]
    ex = [(r["url"], r["exclude_reason"]) for r in rows if r["status"] == "excluded"]
    out.append(f"Explicitly excluded (with reasons): {len(ex)}")
    out += [f"    {u}  <- {why}" for u, why in ex[:25]]
    return "\n".join(out)
