"""Market page speed: what the market page asks the server for, and that the faster paths return the same answers.
Run:  python -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import db, server   # noqa: E402


class MarketPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._path = db.DB_PATH
        db.DB_PATH = os.path.join(tempfile.mkdtemp(), "market-page.db")
        db._local.con = None
        db.init()
        con = db.conn()
        t = db.now_iso()
        con.execute("INSERT OR IGNORE INTO market(code,name,currency,timezone) VALUES('US','USA','USD','America/New_York')")
        con.execute("INSERT OR IGNORE INTO exchange(code,market,name,short) VALUES('US-NYSE','US','NYSE','NYSE')")
        # 30 issuers: some with figures, some with quotes (old and current sessions), one without a quote
        for i in range(1, 31):
            iid = f"US-{i:04d}"
            con.execute("INSERT INTO issuer(id,market,name,kind,created_at,updated_at) VALUES(?,?,?,'operating',?,?)", (iid, "US", f"Company {chr(65 + i % 26)}{i:02d}" + (" Bank" if i % 7 == 0 else ""), t, t))
            con.execute("INSERT INTO listing(id,issuer_id,exchange_code,ticker,name,currency,roster_key,first_seen,last_seen,is_primary) VALUES(?,?,?,?,?,?,?,?,?,1)",
                        (i, iid, "US-NYSE", f"T{i:02d}", f"Company {i}", "USD", f"k{i}", t, t))
            if i % 3 == 0:
                for k, metric in enumerate(("revenue", "netProfit")):
                    con.execute("""INSERT INTO fin_fact(issuer_id,metric,period_end,duration,value,currency,basis,doc_key,ocr,comparative,extracted_at,first_seen,last_confirmed,method)
                                   VALUES(?,?,?,?,?,?,'consolidated',?,0,0,?,?,?,'test')""", (iid, metric, "2026-09-30", "9M", 100.0 + k, "USD", f"d{i}", t, t, t))
            if i != 30:
                td = "2026-11-27" if i % 4 else "2026-11-20"
                con.execute("""INSERT INTO quote_latest(listing_id,price,prev_close,change,change_pct,currency,trade_date,obs_time,obs_inferred,quote_type,provider,retrieved_at)
                               VALUES(?,?,?,?,?,'USD',?,?,0,'session close','test',?)""", (i, 10 + i, 10.0, i, (i - 15) * 1.5 if i % 5 else None, td, td + "T21:00:00Z", t))
        con.commit()

    @classmethod
    def tearDownClass(cls):
        db._local.con = None
        db.DB_PATH = cls._path

    def reference(self, q=None, sort="default"):
        """The single-query directory used before the two-phase rewrite: the ordering and totals must not change."""
        w, args = server.dir_where("US", q)
        order = server.DIR_SORTS[sort].replace("(facts>0)", "((SELECT COUNT(*) FROM fin_fact f WHERE f.issuer_id=i.id)>0)")
        rows = db.rows(f"""SELECT i.id, CASE WHEN ql.trade_date IS NULL THEN 0 WHEN ql.trade_date < {server.stale_case()} THEN 1 ELSE 0 END stale
                           FROM issuer i JOIN listing l ON l.issuer_id=i.id LEFT JOIN quote_latest ql ON ql.listing_id=l.id WHERE {w} GROUP BY i.id ORDER BY {order}""", args)
        return [r["id"] for r in rows]

    def test_two_phase_directory_same_order_totals_and_pages(self):
        for sort in ("default", "change_desc", "change_asc", "name", "price_desc"):
            for q in (None, "bank"):
                ref = self.reference(q, sort)
                got, off = [], 0
                while True:
                    r = server.directory("US", q, 7, off, sort=sort)
                    self.assertEqual(r["total"], len(ref), (sort, q))
                    if not r["rows"]:
                        break
                    got += [x["id"] for x in r["rows"]]
                    off += len(r["rows"])
                self.assertEqual(got, ref, (sort, q))                       # pages join up: no repeats, no gaps
        r = server.directory("US", None, 5, 0, sort="default")
        self.assertTrue(all(x["facts"] > 0 for x in r["rows"]))              # per-company figures still present
        self.assertIn("qstate", r["rows"][0])

    def test_market_payload_is_slim_and_coverage_is_separate(self):
        m = json.loads(server.api_market("US").body)
        self.assertNotIn("recent_discoveries", m)
        self.assertNotIn("coverage", m)
        self.assertEqual(m["directory_total"], 30)
        cov = json.loads(server.api_market_coverage("US").body)
        self.assertEqual(cov["verified"], 10)

    def test_coverage_counts_cached_until_data_changes(self):
        server._cov_cache.clear()
        calls = []
        real = server._coverage_counts
        with mock.patch.object(server, "_coverage_counts", lambda mk: calls.append(mk) or real(mk)):
            server.coverage_counts("US"); server.coverage_counts("US")
            self.assertEqual(len(calls), 1)                                  # second call served from the cache
            con = db.conn()
            con.execute("INSERT INTO filing(issuer_id,provider,title,url,first_seen,last_seen) VALUES('US-0001','test','x','u',?,?)", (db.now_iso(), db.now_iso()))
            con.commit()
            server._cov_cache["US"] = (server._cov_cache["US"][0], server._cov_cache["US"][1] - 120, server._cov_cache["US"][2])
            server.coverage_counts("US")
            self.assertEqual(len(calls), 2)                                  # new filing: recounted (outside the 60 s floor)

    def test_first_quotes_call_ships_no_quotes(self):
        d = json.loads(server.api_market_quotes("US", None).body)
        self.assertEqual(d["quotes"], [])
        self.assertTrue(d["now"])
        d = json.loads(server.api_market_quotes("US", "2000-01-01T00:00:00Z").body)
        self.assertEqual(len(d["quotes"]), 29)                               # with a time: the changes since then

    def test_roster_panel_gets_a_summary_not_the_full_report(self):
        con = db.conn()
        rep = {"sources": [{"source": "x", "ok": True}], "notes": [], "added": [{"name": f"n{i}"} for i in range(500)], "updated": [], "unmatched": [{}] * 3,
               "status_changes": [], "missing": {"US-NYSE": [{}] * 4}, "primaries_fixed": 0, "counts": {}}
        con.execute("INSERT INTO roster_check(market,trigger,started_at,finished_at,ok,report) VALUES('US','test',?,?,1,?)", (db.now_iso(), db.now_iso(), json.dumps(rep)))
        con.commit()
        d = json.loads(server.api_roster("US").body)
        r = d["last"]["report"]
        self.assertEqual((r["added"], r["unmatched"], r["missing"]), ({"n": 500}, {"n": 3}, {"US-NYSE": {"n": 4}}))
        self.assertEqual(r["sources"][0]["source"], "x")
        full = json.loads(server.api_roster_check(d["last"]["id"]).body)
        self.assertEqual(len(full["report"]["added"]), 500)                  # the drawer still reads everything


if __name__ == "__main__":
    unittest.main()
