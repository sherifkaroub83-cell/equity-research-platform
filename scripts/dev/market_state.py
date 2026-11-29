"""Facts / filings / runs / job items for a set of issuers: python scripts/dev/market_state.py <name filter> [label]"""
import json, os, sqlite3, sys
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
c = sqlite3.connect("file:" + os.path.join(ROOT, "data", "research.db").replace("\\", "/") + "?mode=ro", uri=True); c.row_factory = sqlite3.Row
q = sys.argv[1]
out = []
for r in c.execute("SELECT i.id, i.name, i.market FROM issuer i JOIN listing l ON l.issuer_id=i.id AND l.is_primary=1 WHERE i.market='EG' AND (i.name LIKE ? OR i.legal_name LIKE ?) GROUP BY i.id ORDER BY i.name", (f"%{q}%", f"%{q}%")):
    iid = r["id"]
    d = {"id": iid, "name": r["name"],
         "facts": c.execute("SELECT COUNT(*) FROM fin_fact WHERE issuer_id=?", (iid,)).fetchone()[0],
         "fact_keys_distinct": c.execute("SELECT COUNT(*) FROM (SELECT DISTINCT metric, period_end, duration, basis, doc_key FROM fin_fact WHERE issuer_id=?)", (iid,)).fetchone()[0],
         "filings": c.execute("SELECT COUNT(*) FROM filing WHERE issuer_id=?", (iid,)).fetchone()[0],
         "bars": c.execute("SELECT COUNT(*) FROM price_bar b JOIN listing l ON l.id=b.listing_id WHERE l.issuer_id=?", (iid,)).fetchone()[0],
         "quotes": c.execute("SELECT COUNT(*) FROM quote q JOIN listing l ON l.id=q.listing_id WHERE l.issuer_id=?", (iid,)).fetchone()[0],
         "people": c.execute("SELECT COUNT(*) FROM person_role WHERE issuer_id=?", (iid,)).fetchone()[0],
         "runs": c.execute("SELECT COUNT(*) FROM extraction_run WHERE issuer_id=?", (iid,)).fetchone()[0],
         "running_runs": c.execute("SELECT COUNT(*) FROM extraction_run WHERE issuer_id=? AND status='running'", (iid,)).fetchone()[0],
         "job_items": [dict(x) for x in c.execute("SELECT job_id, status, attempts FROM market_job_item WHERE issuer_id=? ORDER BY job_id", (iid,))]}
    out.append(d)
print(json.dumps({"label": sys.argv[2] if len(sys.argv) > 2 else "", "companies": out}, indent=1))
