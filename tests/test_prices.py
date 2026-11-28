"""Price service, trading calendars and directory sorting - offline tests on a temporary database.
Run:  python -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import db, extract, prices, providers, tradingcal   # noqa: E402


def ts(s):
    return int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp())


def spark(meta_time, price, bars, cur="USD", off=0):
    return {"meta": {"regularMarketTime": ts(meta_time) if meta_time else None, "regularMarketPrice": price, "gmtoffset": off, "currency": cur},
            "timestamp": [ts(d + "T15:00:00") for d, _ in bars], "indicators": {"quote": [{"close": [c for _, c in bars]}]}}


class Calendar(unittest.TestCase):
    def test_weekends_hours_holidays(self):
        cairo = ZoneInfo("Africa/Cairo")
        self.assertEqual(tradingcal.status("EG-EGX", datetime(2026, 11, 28, 11, 0, tzinfo=cairo))["state"], "closed")    # Saturday
        self.assertEqual(tradingcal.status("EG-EGX", datetime(2026, 11, 29, 11, 0, tzinfo=cairo))["state"], "open")      # Sunday session
        self.assertEqual(tradingcal.status("EG-EGX", datetime(2026, 11, 29, 9, 0, tzinfo=cairo))["state"], "pre-open")
        ny = ZoneInfo("America/New_York")
        self.assertIn("Thanksgiving", tradingcal.status("US-NYSE", datetime(2026, 11, 26, 11, 0, tzinfo=ny))["label"])
        self.assertEqual(tradingcal.session("US-NYSE", datetime(2026, 11, 27).date())[1].hour, 13)                      # early close

    def test_stale_cutoff_open_vs_closed(self):
        ny = ZoneInfo("America/New_York")
        # Monday 30 Nov while open: Friday's close is still current; after the close only Monday is
        self.assertEqual(tradingcal.stale_cutoff("US-NYSE", datetime(2026, 11, 30, 11, 0, tzinfo=ny)), "2026-11-27")
        self.assertEqual(tradingcal.stale_cutoff("US-NYSE", datetime(2026, 11, 30, 17, 0, tzinfo=ny)), "2026-11-30")


class Parsing(unittest.TestCase):
    def test_spark_previous_session_close(self):
        q, why = prices.parse_spark(spark("2026-11-27T18:00:01", 358.54, [("2026-11-24", 354.07), ("2026-11-25", 355.58), ("2026-11-27", 358.54)]), "US-NYSE")
        self.assertEqual(q["trade_date"], "2026-11-27")
        self.assertEqual(q["prev_close"], 355.58)                    # Thanksgiving skipped: previous session, not previous day
        self.assertAlmostEqual(q["change_pct"], (358.54 - 355.58) / 355.58 * 100)
        self.assertEqual(q["obs_inferred"], 0)

    def test_spark_stale_headline_uses_dated_daily_close(self):
        # Yahoo Egypt: the headline price is from 2024, the daily series is current
        q, why = prices.parse_spark(spark("2024-07-23T20:00:00", 81.2, [("2026-11-24", 126.47), ("2026-11-25", 126.0), ("2026-11-26", 124.25)], "EGP"), "EG-EGX")
        self.assertEqual((q["price"], q["trade_date"], q["prev_close"], q["obs_inferred"]), (124.25, "2026-11-26", 126.0, 1))
        self.assertEqual(q["quote_type"], "end-of-day (daily bar)")

    def test_zero_or_missing_previous_close_gives_unknown_change(self):
        q, _ = prices.parse_spark(spark("2026-11-27T18:00:00", 5.0, [("2026-11-25", 0.0), ("2026-11-27", 5.0)]), "US-NYSE")
        self.assertIsNone(q["change_pct"])
        q, _ = prices.parse_spark(spark("2026-11-27T18:00:00", 5.0, [("2026-11-27", 5.0)]), "US-NYSE")
        self.assertIsNone(q["change"])

    def test_list_row(self):
        q, _ = prices.parse_sa_row({"price": 110.0, "change": 10.0}, "AE-ADX", datetime(2026, 11, 28, 12, 0, tzinfo=ZoneInfo("Asia/Dubai")))
        self.assertAlmostEqual(q["prev_close"], 100.0)
        self.assertEqual((q["trade_date"], q["obs_inferred"]), ("2026-11-27", 1))


class Store(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._path = db.DB_PATH
        db.DB_PATH = os.path.join(tempfile.mkdtemp(), "prices-test.db")
        db._local.con = None
        db.init()
        providers.load_all()
        con = db.conn()
        con.execute("INSERT OR IGNORE INTO market(code,name,currency,timezone) VALUES('US','USA','USD','America/New_York')")
        con.execute("INSERT OR IGNORE INTO exchange(code,market,name,short) VALUES('US-NYSE','US','NYSE','NYSE')")
        t = db.now_iso()
        for i, (tk, nm) in enumerate([("AAA", "Alpha"), ("BBB", "Beta"), ("CCC", "Gamma"), ("DDD", "Delta"), ("EEE", "Epsilon")], 1):
            con.execute("INSERT INTO issuer(id,market,name,kind,created_at,updated_at) VALUES(?,?,?,'operating',?,?)", (f"US-{tk}", "US", nm, t, t))
            con.execute("INSERT INTO listing(id,issuer_id,exchange_code,ticker,name,currency,roster_key,first_seen,last_seen,is_primary) VALUES(?,?,?,?,?,?,?,?,?,1)",
                        (i, f"US-{tk}", "US-NYSE", tk, nm, "USD", f"US-NYSE:{tk}", t, t))
        con.commit()

    @classmethod
    def tearDownClass(cls):
        db._local.con = None
        db.DB_PATH = cls._path

    def obs(self, price, d, t, inferred=0, prev=100.0):
        return {"price": price, "prev_close": prev, "change": price - prev, "change_pct": (price / prev - 1) * 100, "trade_date": d, "obs_time": t,
                "obs_inferred": inferred, "quote_type": "session close", "currency": "USD"}

    def latest(self, lid):
        return db.row("SELECT * FROM quote_latest WHERE listing_id=?", (lid,))

    def test_ordering_rules(self):
        con = db.conn()
        con.execute("DELETE FROM quote_latest WHERE listing_id=1")
        lst = db.row("SELECT * FROM listing WHERE id=1")
        self.assertEqual(prices.store(con, lst, self.obs(101, "2026-11-27", "2026-11-27T21:00:00Z", inferred=1), "stockanalysis", "J1"), "added")
        # same session with a real (earlier) time beats an inferred time
        self.assertEqual(prices.store(con, lst, self.obs(102, "2026-11-27", "2026-11-27T18:00:00Z"), "yahoo", "J2"), "added")
        self.assertEqual(self.latest(1)["price"], 102)
        # an inferred-time list price for the same session does not replace the real observation
        self.assertEqual(prices.store(con, lst, self.obs(103, "2026-11-27", "2026-11-27T21:00:00Z", inferred=1), "stockanalysis", "J3"), "unchanged")
        # a newer session wins; an older session never overwrites it
        self.assertEqual(prices.store(con, lst, self.obs(104, "2026-11-30", "2026-11-30T15:00:00Z"), "yahoo", "J4"), "added")
        self.assertEqual(prices.store(con, lst, self.obs(99, "2026-11-25", "2026-11-25T21:00:00Z"), "yahoo", "J5"), "older")
        self.assertEqual(self.latest(1)["price"], 104)
        # an explicit correction may
        self.assertEqual(prices.store(con, lst, self.obs(98, "2026-11-25", "2026-11-25T21:00:00Z"), "yahoo", "J6", correction=True), "added")
        con.commit()

    def test_currency_mismatch_is_rejected_and_kept_out(self):
        con = db.conn()
        lst = db.row("SELECT * FROM listing WHERE id=2")
        o = self.obs(50, "2026-11-27", "2026-11-27T18:00:00Z")
        o["currency"] = "EUR"
        self.assertEqual(prices.store(con, lst, o, "yahoo", "J1"), "rejected")
        self.assertIsNone(self.latest(2))

    def test_provider_failure_keeps_stored_prices_and_other_listings(self):
        con = db.conn()
        con.execute("DELETE FROM quote_latest WHERE listing_id=3")
        prices.store(con, db.row("SELECT * FROM listing WHERE id=3"), self.obs(70, "2026-11-27", "2026-11-27T18:00:00Z"), "yahoo", "J0")
        con.commit()
        calls = []

        def fake_spark(symbols, host):
            calls.append(symbols)
            if "CCC" in symbols:
                raise prices.net.FetchError("HTTP 429", 429, "x")
            return {}, "u"
        ls = [db.row("SELECT * FROM listing WHERE id=?", (i,)) for i in (3, 4)]
        stats, counts, done = prices._Stats(), {}, set()
        with mock.patch.object(prices, "_spark", fake_spark), mock.patch.object(prices, "SPARK_BATCH", 1):
            prices._yahoo_pass(ls, stats, counts, "J9", done)
        self.assertEqual(len(calls), 2)                               # the failed batch did not stop the next one
        self.assertEqual(self.latest(3)["price"], 70)                 # the valid stored price survives the failure
        self.assertEqual(stats.p["yahoo"]["failed_requests"], 1)

    def test_directory_sort_stale_and_missing_last(self):
        from app import server
        con = db.conn()
        cut = tradingcal.stale_cutoff("US-NYSE")
        cur = cut
        old = "2020-01-02"
        con.execute("DELETE FROM quote_latest")
        rows = {1: (5.0, cur), 2: (-3.0, cur), 3: (0.0, cur), 4: (9.0, old)}   # 4 is stale with the biggest move; 5 has no price
        for lid, (pct, d) in rows.items():
            con.execute("INSERT INTO quote_latest(listing_id,price,prev_close,change,change_pct,currency,trade_date,obs_time,quote_type,provider,retrieved_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (lid, 100 + pct, 100, pct, pct, "USD", d, d + "T20:00:00Z", "session close", "yahoo", db.now_iso()))
        con.commit()
        order = lambda s: [r["ticker"] for r in server.directory("US", sort=s, limit=10)["rows"]]
        self.assertEqual(order("change_desc"), ["AAA", "CCC", "BBB", "DDD", "EEE"])
        self.assertEqual(order("change_asc"), ["BBB", "CCC", "AAA", "DDD", "EEE"])
        p1 = [r["ticker"] for r in server.directory("US", sort="change_desc", limit=2, offset=0)["rows"]]
        p2 = [r["ticker"] for r in server.directory("US", sort="change_desc", limit=2, offset=2)["rows"]]
        self.assertEqual(p1 + p2, ["AAA", "CCC", "BBB", "DDD"])       # sorted before pagination, no repeats or gaps
        stale = {r["ticker"]: r["stale"] for r in server.directory("US", sort="change_desc", limit=10)["rows"]}
        self.assertEqual((stale["DDD"], stale["AAA"]), (1, 0))


class Decoupled(unittest.TestCase):
    def test_financial_extraction_has_no_price_stages(self):
        plan = extract.plan_for({"id": "US-X", "market": "US", "cik": "1"}, {"exchange_code": "US-NYSE"})
        self.assertFalse([s for s in plan if s[0] in ("quote", "history")])


if __name__ == "__main__":
    unittest.main()
