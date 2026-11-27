"""Per-stage timing of extraction runs: python evidence/run_timings.py <run_id> [<run_id> ...]"""
import sqlite3
import sys
from datetime import datetime

c = sqlite3.connect("data/research.db")
f = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))
for rid in sys.argv[1:]:
    r = c.execute("SELECT r.started_at, r.finished_at, r.status, r.scope, i.name FROM extraction_run r LEFT JOIN issuer i ON i.id=r.issuer_id WHERE r.id=?", (rid,)).fetchone()
    if not r or not r[1]:
        print(rid, "not finished")
        continue
    print(f"== {r[4]} [{r[3]}] {rid}: total {(f(r[1]) - f(r[0])).total_seconds():.0f}s ({r[2]})")
    for st, pr, s, e, status in c.execute("SELECT stage, provider, started_at, finished_at, status FROM run_step WHERE run_id=? ORDER BY seq", (rid,)):
        if s and e:
            print(f"   {st:10} {str(pr):15} {(f(e) - f(s)).total_seconds():6.0f}s  {status}")
