"""CLI:  python -m mi {baseline|monitor|report|audit|schedule} --source config/sources/toyota_lk.yaml"""
import argparse
import os
import sys
import time
from pathlib import Path

from mi import report
from mi.config import load_source
from mi.db import connect
from mi.http import Fetcher
from mi.pipeline import Pipeline, RunLocked
from mi.tavily import Tavily

ROOT = Path(__file__).resolve().parents[2]  # market_intel/


def load_env():
    env = ROOT / ".env"
    if env.exists():
        for ln in env.read_text(encoding="utf-8").splitlines():
            if "=" in ln and not ln.lstrip().startswith("#"):
                k, v = ln.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def run_once(cfg, db_path, kind):
    con = connect(db_path)
    ua = os.environ.get("MI_USER_AGENT", "SandboxMarketIntelBot/0.1")
    f = Fetcher(cfg["allowed_domains"], ua, cfg["min_delay"], cfg["timeout"], cfg["retries"])
    tav = Tavily(con)
    try:
        stats = Pipeline(con, cfg, f, tav if tav.enabled else None, data_dir=Path(db_path).parent, kind=kind).run()
    finally:
        f.close()
    return con, stats


def main(argv=None):
    load_env()
    ap = argparse.ArgumentParser(prog="mi")
    ap.add_argument("cmd", choices=["baseline", "monitor", "report", "audit", "schedule", "specs", "prices", "qa"])
    ap.add_argument("--source", default=str(ROOT / "config/sources/toyota_lk.yaml"))
    ap.add_argument("--db", default=str(ROOT / "data/mi.sqlite"))
    a = ap.parse_args(argv)
    cfg = load_source(a.source)
    if a.cmd in ("baseline", "monitor"):
        try:
            con, stats = run_once(cfg, a.db, a.cmd)
        except RunLocked as e:
            print(f"skipped: {e}")
            return 2
        print(stats)
        print(report.source_report(con, cfg["name"]))
    elif a.cmd == "report":
        print(report.source_report(connect(a.db), cfg["name"]))
    elif a.cmd == "specs":
        from mi.datasets.specs import build_specs
        con = connect(a.db)
        sid = con.execute("SELECT id FROM sources WHERE name=?", (cfg["name"],)).fetchone()["id"]
        print(build_specs(con, sid, aliases=cfg.get("model_aliases")))
    elif a.cmd == "prices":
        import json as _j
        from mi.datasets.prices import search_prices
        from mi.datasets.specs import slug
        con = connect(a.db)
        sid = con.execute("SELECT id FROM sources WHERE name=?", (cfg["name"],)).fetchone()["id"]
        models = []
        for r in con.execute("SELECT payload FROM extracted_records WHERE source_id=? AND record_type='vehicle' AND is_current=1", (sid,)):
            p = _j.loads(r["payload"])
            name = f"{p.get('brand') or ''} {p.get('model') or ''}".replace(" - ", " ").replace("(", "").replace(")", "")
            models.append((slug(f"{p.get('brand') or ''} {p.get('model') or ''}"), " ".join(name.split())))
        tav = Tavily(con)
        if not tav.enabled:
            print("TAVILY_API_KEY not set"); return 1
        print(search_prices(con, tav, sid, models, cfg["allowed_domains"][0], official_patterns=cfg.get("official_url_patterns", [])))
    elif a.cmd == "qa":
        from mi.datasets.qa import run_qa, export_csv
        con = connect(a.db)
        print(run_qa(con))
        print(export_csv(con, ROOT / "exports"))
    elif a.cmd == "audit":
        con = connect(a.db)
        sid = con.execute("SELECT id FROM sources WHERE name=?", (cfg["name"],)).fetchone()["id"]
        print(report.audit(con, sid))
    elif a.cmd == "schedule":
        print(f"scheduling {cfg['name']} every {cfg['interval_min']} min (Ctrl+C to stop)")
        while True:
            try:
                _, stats = run_once(cfg, a.db, "monitor")
                print(time.strftime("%F %T"), stats)
            except RunLocked as e:
                print("skip:", e)
            except Exception as e:  # keep the loop alive; the failure is in runs/url_events
                print("run failed:", type(e).__name__, e, file=sys.stderr)
            time.sleep(cfg["interval_min"] * 60)
    return 0
