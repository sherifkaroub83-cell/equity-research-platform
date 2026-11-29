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


class Freshness(unittest.TestCase):
    """EGX official market watch, session-based quote states, and refresh checks kept apart from observation times."""
    CAIRO = ZoneInfo("Africa/Cairo")

    @classmethod
    def setUpClass(cls):
        cls._path = db.DB_PATH
        db.DB_PATH = os.path.join(tempfile.mkdtemp(), "fresh-test.db")
        db._local.con = None
        db.init()
        providers.load_all()
        con = db.conn()
        con.execute("INSERT OR IGNORE INTO market(code,name,currency,timezone) VALUES('EG','Egypt','EGP','Africa/Cairo')")
        con.execute("INSERT OR IGNORE INTO exchange(code,market,name,short) VALUES('EG-EGX','EG','The Egyptian Exchange','EGX')")
        t = db.now_iso()
        con.execute("INSERT INTO issuer(id,market,name,kind,created_at,updated_at) VALUES('EG-EGS95001C011','EG','Orascom Construction PLC','operating',?,?)", (t, t))
        con.execute("""INSERT INTO listing(id,issuer_id,exchange_code,ticker,isin,name,currency,roster_key,first_seen,last_seen,is_primary)
                       VALUES(70,'EG-EGS95001C011','EG-EGX','ORAS','EGS95001C011','Orascom Construction PLC','EGP','k70',?,?,1)""", (t, t))
        con.commit()

    @classmethod
    def tearDownClass(cls):
        db._local.con = None
        db.DB_PATH = cls._path

    def row(self, wt, last=781.0, close=780.3, prev=790.0):
        return {"isin": "EGS95001C011", "reuters": "ORAS.CA", "lastPrice": last, "closePrice": close, "prevClose": prev, "writeTime": wt,
                "lastTradeDate": "2026-11-26T00:00:00", "curr": "Egyptian Pound", "trades": 890}

    def test_egx_row_open_and_closed(self):
        q, _ = prices.parse_egx_row(self.row("202611291105"), datetime(2026, 11, 29, 11, 20, tzinfo=self.CAIRO))
        self.assertEqual((q["price"], q["prev_close"], q["trade_date"], q["obs_time"], q["currency"]), (781.0, 790.0, "2026-11-29", "2026-11-29T09:05:00Z", "EGP"))
        self.assertIn("delayed intraday", q["quote_type"])
        q, _ = prices.parse_egx_row(self.row("202611291445", last=781.0, close=779.5), datetime(2026, 11, 29, 16, 0, tzinfo=self.CAIRO))
        self.assertEqual((q["price"], q["quote_type"]), (779.5, "session close (EGX official)"))   # the official close after the session

    def test_quote_states(self):
        st = lambda d, t, qt, now: tradingcal.quote_state("EG-EGX", d, t, qt, now)["state"]
        open_ = datetime(2026, 11, 29, 11, 20, tzinfo=self.CAIRO)
        self.assertEqual(st("2026-11-26", None, "session close", open_), "previous_close")      # the case in the report
        self.assertEqual(st("2026-11-29", "2026-11-29T09:05:00Z", "delayed intraday", open_), "delayed")
        self.assertEqual(st("2026-11-26", None, "session close", datetime(2026, 11, 28, 12, 0, tzinfo=self.CAIRO)), "session_close")   # weekend
        self.assertEqual(st("2026-11-25", None, "session close", datetime(2026, 11, 28, 12, 0, tzinfo=self.CAIRO)), "stale")
        self.assertEqual(st(None, None, None, open_), "unavailable")

    def test_refresh_checks_and_timestamps(self):
        con = db.conn()
        con.execute("DELETE FROM quote_latest")
        lst = db.row("SELECT * FROM listing WHERE id=70")
        old = {"price": 790.0, "prev_close": 763.0, "change": 27.0, "change_pct": 3.54, "trade_date": "2026-11-26", "obs_time": "2026-11-26T12:30:00Z",
               "obs_inferred": 1, "quote_type": "end-of-day (quote page)", "currency": "EGP"}
        prices.store(con, lst, old, "stockanalysis", "J0")
        con.execute("UPDATE quote_latest SET retrieved_at='2026-11-27T15:00:00Z' WHERE listing_id=70")
        con.commit()

        def run(rows=None, fail=False):
            def fake(search=None):
                if fail:
                    raise prices.net.FetchError("EGX market watch HTTP 503", 503, "u")
                return rows, "https://beta.egx.com.eg/api/bff/egx/market-watch", db.now_iso()
            stats, counts, done = prices._Stats(), {}, set()
            with mock.patch.object(prices, "egx_market_watch", fake), mock.patch("app.tradingcal.status", lambda ex, now=None: {"state": "open"}):
                prices._egx_pass([lst], stats, counts, "J", done)
            prices._finish_checks([lst], stats)
            return db.row("SELECT * FROM quote_latest WHERE listing_id=70")

        # 1. the source has nothing newer (same session as stored): the old observation keeps its own retrieval time
        q = run([])
        self.assertEqual((q["price"], q["retrieved_at"]), (790.0, "2026-11-27T15:00:00Z"))
        self.assertTrue(q["check_result"].startswith("no provider answered"))
        self.assertIn("no trades in the session so far", q["check_result"])
        # 2. a newer observation is stored with its source time
        q = run([self.row("202611291105")])
        self.assertEqual((q["price"], q["trade_date"], q["obs_time"], q["provider"]), (781.0, "2026-11-29", "2026-11-29T09:05:00Z", "egx"))
        self.assertTrue(q["check_result"].startswith("newer observation"))
        # 3. the same observation again: unchanged, nothing re-dated
        r1 = q["retrieved_at"]
        q = run([self.row("202611291105")])
        self.assertEqual((q["obs_time"], q["retrieved_at"]), ("2026-11-29T09:05:00Z", r1))
        self.assertTrue(q["check_result"].startswith("no newer observation"))
        # 4. unchanged price, newer source time: accepted
        q = run([self.row("202611291106")])
        self.assertEqual((q["price"], q["obs_time"]), (781.0, "2026-11-29T09:06:00Z"))
        # 5. an older fallback observation never replaces it
        self.assertEqual(prices.store(con, lst, old, "stockanalysis", "J9"), "older")
        self.assertEqual(db.scalar("SELECT price FROM quote_latest WHERE listing_id=70"), 781.0)
        # 6. a failed provider keeps the stored price and says so
        q = run(fail=True)
        self.assertEqual((q["price"], q["obs_time"]), (781.0, "2026-11-29T09:06:00Z"))
        self.assertIn("failed", q["check_result"])

    def test_frozen_yahoo_series_and_date_only_quote_page(self):
        q, why = prices.parse_spark(spark("2024-07-23T20:00:00", 71.05, [("2026-11-25", 71.05), ("2026-11-26", 71.05)], "EGP"), "EG-EGX")
        self.assertIsNone(q)
        self.assertIn("frozen", why)
        o = prices.sa_quote_obs({"price": 790.0, "prev_close": 763.0, "obs_time": "2026-11-26T00:00:00Z", "trade_date": "2026-11-26", "delay": "end-of-day", "currency": "EGP"}, "EG-EGX")
        self.assertEqual((o["obs_time"], o["obs_inferred"]), ("2026-11-26T12:30:00Z", 1))    # session close time, not midnight


class Decoupled(unittest.TestCase):
    def test_financial_extraction_has_no_price_stages(self):
        plan = extract.plan_for({"id": "US-X", "market": "US", "cik": "1"}, {"exchange_code": "US-NYSE"})
        self.assertFalse([s for s in plan if s[0] in ("quote", "history")])


if __name__ == "__main__":
    unittest.main()
