"""Dataset QA: failing rows are written to qa_rejects (kept for review) and excluded from exports; nothing is deleted."""
import csv
import json
from pathlib import Path

from mi.db import now

RANGES = {  # sanity bounds (value_num) per spec; outside => reject with reason
    "engine_displacement_cc": (600, 8000), "engine_displacement_l": (0.6, 8.0), "power_kw": (30, 800),
    "power_hp": (40, 1000), "torque_nm": (60, 1500), "airbags": (1, 14), "transmission_speeds": (4, 10),
    "seating_capacity": (2, 30), "fuel_tank_l": (20, 200), "battery_kwh": (5, 200), "range_km": (50, 1500),
    "display_inch": (3, 20), "wheel_inch": (13, 24),
}
PRICE_RANGE = (1_000_000, 150_000_000)   # brand-new passenger/commercial vehicle in LKR; outside => needs review, not deleted


def run_qa(con) -> dict:
    con.execute("DELETE FROM qa_rejects")
    n = {"spec_rejects": 0, "price_review": 0, "records_missing_provenance": 0}
    for r in con.execute("SELECT id,model_key,spec_key,value_num,source_url,page FROM vehicle_specs WHERE value_num IS NOT NULL"):
        lo_hi = RANGES.get(r["spec_key"])
        if lo_hi and not (lo_hi[0] <= r["value_num"] <= lo_hi[1]):
            con.execute("INSERT INTO qa_rejects(dataset,ref,reason,payload,ts) VALUES('vehicle_specs',?,?,?,?)",
                        (str(r["id"]), f"{r['spec_key']}={r['value_num']} outside {lo_hi}", json.dumps(dict(r)), now()))
            n["spec_rejects"] += 1
    for r in con.execute("SELECT id,model_key,amount_lkr,url,price_type FROM price_evidence WHERE amount_lkr IS NOT NULL"):
        if not (PRICE_RANGE[0] <= r["amount_lkr"] <= PRICE_RANGE[1]):
            con.execute("INSERT INTO qa_rejects(dataset,ref,reason,payload,ts) VALUES('price_evidence',?,?,?,?)",
                        (str(r["id"]), f"amount {r['amount_lkr']:.0f} outside plausible new-vehicle range", json.dumps(dict(r)), now()))
            n["price_review"] += 1
    n["records_missing_provenance"] = con.execute("SELECT COUNT(*) FROM extracted_records WHERE source_url IS NULL OR retrieved_at IS NULL").fetchone()[0]
    return n


def export_csv(con, out_dir) -> dict:
    """Plain inspection snapshots (not tied to any dashboard). Rejected rows are excluded."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    q = {
        "vehicle_specs": "SELECT s.model_key,s.spec_key,s.value_text,s.value_num,s.unit,s.page,s.confidence,s.source_url,s.snippet,s.extracted_at FROM vehicle_specs s "
                         "WHERE s.id NOT IN (SELECT ref FROM qa_rejects WHERE dataset='vehicle_specs') ORDER BY 1,2,6",
        "price_evidence": "SELECT model_key,price_type,amount_lkr,published_at,retrieved_at,url,snippet FROM price_evidence "
                          "WHERE id NOT IN (SELECT ref FROM qa_rejects WHERE dataset='price_evidence') ORDER BY 1,3",
        "vehicles": "SELECT payload,source_url,retrieved_at FROM extracted_records WHERE record_type='vehicle' AND is_current=1 ORDER BY source_url",
        "qa_rejects": "SELECT dataset,ref,reason,ts FROM qa_rejects",
    }
    counts = {}
    for name, sql in q.items():
        rows = con.execute(sql).fetchall()
        with open(out / f"{name}.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            if name == "vehicles":
                cols = list(json.loads(rows[0]["payload"]).keys()) if rows else []
                w.writerow(cols + ["retrieved_at"])
                for r in rows:
                    p = json.loads(r["payload"])
                    w.writerow([json.dumps(p[c]) if isinstance(p[c], (list, dict)) else p[c] for c in cols] + [r["retrieved_at"]])
            else:
                w.writerow(rows[0].keys() if rows else [])
                w.writerows([tuple(r) for r in rows])
        counts[name] = len(rows)
    return counts
