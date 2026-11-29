"""Trading activity: share volume, traded value and trades - parsing, storage, history repair, split basis, averages
and directory ranking. Offline tests on a temporary database.
Run:  python -m unittest tests.test_volume -v
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import activity, db, prices, providers, tradingcal   # noqa: E402

CAIRO = ZoneInfo("Africa/Cairo")


def egx_row(wt, last=137.0, close=137.0, prev=135.9, volume=958657, value=130875469.87, trades=2682, curr="Egyptian Pound", isin="EGS48031C016"):
    """Shape of one row of the official EGX market watch (beta.egx.com.eg BFF), as returned on 29 Nov 2026."""
    return {"isin": isin, "reuters": "ETEL.CA", "lastPrice": last, "closePrice": close, "prevClose": prev, "openPrice": 135.9, "high": 137.99, "low": 135.91,
            "writeTime": wt, "lastTradeDate": "2026-11-26T00:00:00", "curr": curr, "volume": volume, "value": value, "trades": trades}


def sessions(n=25, ex="EG-EGX"):
    """The latest session (today once it has opened) and the n sessions before it, newest first."""
    s = [tradingcal.last_session(ex)]
    for _ in range(n):
        s.append(tradingcal.prev_session(ex, s[-1]))
    return [d.isoformat() for d in s]


class Parsing(unittest.TestCase):
    def test_egx_row_keeps_volume_value_and_trades_apart(self):
        q, _ = prices.parse_egx_row(egx_row("202611291535"), datetime(2026, 11, 29, 16, 0, tzinfo=CAIRO))
        self.assertEqual((q["volume"], q["turnover"], q["turnover_ccy"], q["trades"]), (958657.0, 130875469.87, "EGP", 2682))
        self.assertEqual(q["activity_status"], "final")              # observed 65 min after the 14:30 close
        self.assertEqual(q["bar"]["c"], 137.0)
        self.assertEqual(q["bar"]["v"], 958657.0)

    def test_egx_running_total_during_the_session(self):
        q, _ = prices.parse_egx_row(egx_row("202611291105", volume=120000), datetime(2026, 11, 29, 11, 20, tzinfo=CAIRO))
        self.assertEqual(q["activity_status"], "intraday")
        self.assertIsNone(q["bar"])                                  # no daily bar from a running total

    def test_egx_missing_fields_are_unknown_not_zero(self):
        q, _ = prices.parse_egx_row(egx_row("202611291535", volume=None, value=None, trades=None), datetime(2026, 11, 29, 16, 0, tzinfo=CAIRO))
        self.assertEqual((q["volume"], q["turnover"], q["turnover_ccy"], q["trades"]), (None, None, None, None))

    def test_egx_usd_line_currency_and_egp_value(self):
        # 'US Dollar ($)' is how the watch names USD lines; their 'value' is in EGP (value / volume = USD price x EGP rate)
        q, _ = prices.parse_egx_row(egx_row("202611291535", last=0.679, close=0.679, prev=0.68, volume=75920, value=2816823.695, trades=40, curr="US Dollar ($)"),
                                    datetime(2026, 11, 29, 16, 0, tzinfo=CAIRO))
        self.assertEqual((q["currency"], q["turnover_ccy"]), ("USD", "EGP"))

    def test_spark_volume_only_with_its_own_quote(self):
        def ts(s):
            return int(datetime.fromisoformat(s + "+00:00").timestamp())
        resp = {"meta": {"regularMarketTime": ts("2026-11-27T18:00:01"), "regularMarketPrice": 358.54, "regularMarketVolume": 22683910, "gmtoffset": 0, "currency": "USD"},
                "timestamp": [ts("2026-11-25T15:00:00"), ts("2026-11-27T15:00:00")], "indicators": {"quote": [{"close": [355.58, 358.54]}]}}
        q, _ = prices.parse_spark(resp, "US-NYSE", datetime(2026, 11, 28, 12, 0, tzinfo=ZoneInfo("America/New_York")))
        self.assertEqual((q["volume"], q["activity_status"]), (22683910.0, "final"))
        # the daily-bar fallback (headline quote lags its own series) has no volume of its own
        resp["meta"]["regularMarketTime"] = ts("2026-11-20T18:00:00")
        q, _ = prices.parse_spark(resp, "US-NYSE", datetime(2026, 11, 28, 12, 0, tzinfo=ZoneInfo("America/New_York")))
        self.assertIsNone(q["volume"])


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._path = db.DB_PATH
        db.DB_PATH = os.path.join(tempfile.mkdtemp(), "volume-test.db")
        db._local.con = None
        db.init()
        providers.load_all()
        con = db.conn()
        con.execute("INSERT OR IGNORE INTO market(code,name,currency,timezone) VALUES('EG','Egypt','EGP','Africa/Cairo')")
        con.execute("INSERT OR IGNORE INTO exchange(code,market,name,short) VALUES('EG-EGX','EG','The Egyptian Exchange','EGX')")
        t = db.now_iso()
        for i, (tk, nm, ccy) in enumerate([("ETEL", "Telecom Egypt", "EGP"), ("ORAS", "Orascom Construction", "EGP"), ("COMI", "CIB", "EGP"),
                                           ("HRHO", "EFG Holding", "EGP"), ("MOIL", "Maridive", "USD"), ("EFID", "Edita", "EGP")], 1):
            con.execute("INSERT INTO issuer(id,market,name,kind,created_at,updated_at) VALUES(?,?,?,'operating',?,?)", (f"EG-{tk}", "EG", nm, t, t))
            con.execute("""INSERT INTO listing(id,issuer_id,exchange_code,ticker,isin,name,currency,roster_key,first_seen,last_seen,is_primary)
                           VALUES(?,?,'EG-EGX',?,?,?,?,?,?,?,1)""", (i, f"EG-{tk}", tk, f"EGS{i:09d}", nm, ccy, f"k{i}", t, t))
        con.commit()

    @classmethod
    def tearDownClass(cls):
        db._local.con = None
        db.DB_PATH = cls._path

    def lst(self, lid):
        return db.row("SELECT * FROM listing WHERE id=?", (lid,))

    def obs(self, d, t, price=10.0, prev=9.5, **act):
        return {"price": price, "prev_close": prev, "change": price - prev, "change_pct": (price / prev - 1) * 100, "trade_date": d, "obs_time": t,
                "obs_inferred": 0, "quote_type": "delayed intraday (EGX, ~15 min)", "currency": "EGP", **act}

    def put(self, lid, q, provider="egx"):
        con = db.conn()
        with db.write_lock():
            out = prices.store(con, self.lst(lid), q, provider, "J1")
            con.commit()
        return out

    def ql(self, lid):
        return db.row("SELECT * FROM quote_latest WHERE listing_id=?", (lid,))

    def bars(self, lid, provider, bars, now=None):
        con = db.conn()
        with db.write_lock():
            out = activity.store_bars(con, self.lst(lid), provider, bars, None, now=now)
            con.commit()
        return out


class SessionActivity(Base):
    def test_unchanged_price_with_increasing_volume(self):
        d = "2026-11-29"
        self.assertEqual(self.put(1, self.obs(d, "2026-11-29T09:00:00Z", volume=100.0, activity_status="intraday")), "added")
        self.assertEqual(self.put(1, self.obs(d, "2026-11-29T09:15:00Z", volume=150.0, activity_status="intraday")), "added")   # same price, later snapshot
        r = self.ql(1)
        self.assertEqual((r["price"], r["volume"], r["activity_obs_time"]), (10.0, 150.0, "2026-11-29T09:15:00Z"))

    def test_cumulative_snapshots_are_never_added(self):
        d = "2026-11-29"
        for t, v in (("09:00", 1000.0), ("10:00", 2500.0), ("11:00", 4000.0)):
            self.put(2, self.obs(d, f"2026-11-29T{t}:00Z", volume=v, turnover=v * 10, turnover_ccy="EGP", trades=int(v / 100), activity_status="intraday"))
        self.put(2, self.obs(d, "2026-11-29T13:10:00Z", volume=4200.0, turnover=42000.0, turnover_ccy="EGP", trades=42, activity_status="final"))
        r = self.ql(2)
        self.assertEqual((r["volume"], r["turnover"], r["trades"], r["activity_status"]), (4200.0, 42000.0, 42, "final"))
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM quote WHERE listing_id=2 AND volume IS NOT NULL"), 4)   # every snapshot kept as an observation
        # an older snapshot arriving late does not replace the final total
        self.put(2, self.obs(d, "2026-11-29T10:30:00Z", volume=3000.0, activity_status="intraday"))
        self.assertEqual(self.ql(2)["volume"], 4200.0)

    def test_observation_without_activity_keeps_the_session_figure_but_not_a_new_session(self):
        self.put(3, self.obs("2026-11-26", "2026-11-26T12:40:00Z", volume=875091.0, activity_status="final"))
        self.put(3, self.obs("2026-11-26", "2026-11-26T12:45:00Z"), provider="egx")          # same session, no activity fields
        self.assertEqual(self.ql(3)["volume"], 875091.0)
        self.put(3, self.obs("2026-11-29", "2026-11-29T09:00:00Z"), provider="egx")          # next session without activity: unknown
        r = self.ql(3)
        self.assertIsNone(r["volume"])
        self.assertIsNone(r["activity_session"])

    def test_same_observation_enriched_with_activity(self):
        # stored before activity was collected (the live database), then seen again with the same writeTime
        self.put(4, self.obs("2026-11-26", "2026-11-26T13:35:00Z"))
        self.assertIsNone(self.ql(4)["volume"])
        self.assertEqual(self.put(4, self.obs("2026-11-26", "2026-11-26T13:35:00Z", volume=3284732.0, turnover=88705682.3, turnover_ccy="EGP", trades=1248,
                                              activity_status="final")), "unchanged")
        r = self.ql(4)
        self.assertEqual((r["volume"], r["trades"]), (3284732.0, 1248))
        self.assertEqual(db.scalar("SELECT trades FROM quote WHERE listing_id=4"), 1248)
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM quote WHERE listing_id=4"), 1)

    def test_verified_zero_versus_missing(self):
        s0 = sessions(1)[0]
        self.put(6, self.obs(s0, f"{s0}T13:10:00Z", volume=0.0, activity_status="final"))
        self.assertEqual(self.ql(6)["volume"], 0.0)
        v = activity.view(self.lst(6))
        self.assertEqual(v["session"]["volume"], 0.0)
        self.assertIn("trades", v["missing"])                       # not given by this observation: explained, not zero
        self.assertIsNone(v["session"]["trades"])


class History(Base):
    def test_missing_volume_filled_later_on_an_existing_bar(self):
        self.assertEqual(self.bars(5, "yahoo", [{"d": "2026-10-05", "o": 1, "h": 1, "l": 1, "c": 1.0, "v": None}], now="2026-11-27T10:00:00Z")["added"], 1)
        out = self.bars(5, "yahoo", [{"d": "2026-10-05", "o": 1, "h": 1, "l": 1, "c": 1.0, "v": 5000}], now="2026-11-28T10:00:00Z")
        self.assertEqual((out["added"], out["enriched"]), (0, 1))
        r = db.row("SELECT * FROM price_bar WHERE listing_id=5 AND d='2026-10-05'")
        self.assertEqual((r["volume"], r["volume_seen"], r["first_seen"]), (5000, "2026-11-28T10:00:00Z", "2026-11-27T10:00:00Z"))
        rev = db.row("SELECT * FROM price_bar_revision WHERE listing_id=5 AND d='2026-10-05'")
        self.assertEqual((rev["kind"], rev["applied"], json.loads(rev["new_values"])), ("volume filled", 1, {"v": 5000}))

    def test_provisional_bar_replaced_after_the_close(self):
        # retrieved at 11:00 Cairo during the session: a running total, replaced (not added to) by the final response
        self.bars(5, "yahoo", [{"d": "2026-11-29", "o": 1.0, "h": 1.2, "l": 1.0, "c": 1.1, "v": 4000}], now="2026-11-29T09:00:00Z")
        self.assertEqual(db.scalar("SELECT bar_status FROM price_bar WHERE listing_id=5 AND d='2026-11-29'"), "provisional")
        out = self.bars(5, "yahoo", [{"d": "2026-11-29", "o": 1.0, "h": 1.3, "l": 1.0, "c": 1.25, "v": 9000}], now="2026-11-29T14:00:00Z")
        self.assertEqual(out["replaced"], 1)
        r = db.row("SELECT * FROM price_bar WHERE listing_id=5 AND d='2026-11-29'")
        self.assertEqual((r["close"], r["volume"], r["bar_status"]), (1.25, 9000, "final"))

    def test_final_bar_conflict_is_kept_and_logged_once(self):
        self.bars(5, "stockanalysis", [{"d": "2026-09-01", "c": 2.0, "v": 1000}], now="2026-11-27T10:00:00Z")
        for _ in range(2):
            out = self.bars(5, "stockanalysis", [{"d": "2026-09-01", "c": 2.0, "v": 1400}], now="2026-11-28T10:00:00Z")
        self.assertEqual(db.scalar("SELECT volume FROM price_bar WHERE listing_id=5 AND d='2026-09-01' AND provider='stockanalysis'"), 1000)
        revs = db.rows("SELECT * FROM price_bar_revision WHERE listing_id=5 AND d='2026-09-01'")
        self.assertEqual(len(revs), 1)
        self.assertEqual((revs[0]["kind"], revs[0]["applied"]), ("conflict kept", 0))
        self.assertEqual(out["conflicts"], 0)                        # the second identical response adds no new revision

    def test_reported_zero_volume_stays_zero(self):
        self.bars(5, "yahoo", [{"d": "2026-09-02", "c": 2.0, "v": 0}], now="2026-11-27T10:00:00Z")
        self.assertEqual(db.scalar("SELECT volume FROM price_bar WHERE listing_id=5 AND d='2026-09-02'"), 0)
        self.bars(5, "yahoo", [{"d": "2026-09-02", "c": 2.0, "v": None}], now="2026-11-28T10:00:00Z")   # a later gap never erases it
        self.assertEqual(db.scalar("SELECT volume FROM price_bar WHERE listing_id=5 AND d='2026-09-02'"), 0)

    def test_history_status_reports_volume_separately_from_prices(self):
        con = db.conn()
        t = "2026-11-28T10:00:00Z"
        d = (datetime.now().date() - timedelta(days=5)).isoformat()
        con.execute("INSERT INTO price_bar(listing_id,d,close,volume,provider,first_seen) VALUES(6,?,5.0,NULL,'yahoo',?)", (d, t))
        con.commit()
        st = prices.history_status(6)
        self.assertGreaterEqual(st["price_dates"], 1)
        self.assertGreaterEqual(st["volume_missing"], 1)
        self.assertEqual(st["volume_missing_first"], d)


class SplitBasis(Base):
    SPLITS = [{"d": "2026-10-22", "value": 4.0}]

    def test_factor_by_basis(self):
        f = activity.split_factor
        self.assertEqual(f(self.SPLITS, "2026-10-21", activity.AS_TRADED), 4.0)
        self.assertEqual(f(self.SPLITS, "2026-10-21", activity.ADJ_AT_RETRIEVAL, "2026-11-27T10:00:00Z"), 1.0)   # retrieved after: already adjusted
        self.assertEqual(f(self.SPLITS, "2026-10-21", activity.ADJ_AT_RETRIEVAL, "2026-10-10T10:00:00Z"), 4.0)   # retrieved before the split
        self.assertEqual(f(self.SPLITS, "2026-10-23", activity.AS_TRADED), 1.0)

    def test_series_on_the_current_share_basis_without_mixing_conventions(self):
        con = db.conn()
        con.execute("INSERT INTO corporate_action(listing_id,d,kind,value,detail,provider) VALUES(3,'2026-10-22','split',4.0,'Split 4:1','yahoo')")
        # official as-traded bar before the split, a provider bar retrieved after it (adjusted), one retrieved before it
        con.execute("INSERT INTO price_bar(listing_id,d,close,volume,provider,first_seen,volume_basis) VALUES(3,'2026-10-20',240.0,1000,'egx','2026-10-20T14:00:00Z','as traded')")
        con.execute("INSERT INTO price_bar(listing_id,d,close,volume,provider,first_seen) VALUES(3,'2026-10-21',60.5,4400,'yahoo','2026-11-27T10:00:00Z')")
        con.execute("INSERT INTO price_bar(listing_id,d,close,volume,provider,first_seen) VALUES(3,'2026-10-19',236.0,900,'yahoo','2026-10-19T20:00:00Z')")
        con.execute("INSERT INTO price_bar(listing_id,d,close,volume,provider,first_seen) VALUES(3,'2026-10-22',52.26,5000,'yahoo','2026-11-27T10:00:00Z')")
        con.commit()
        s = {b["d"]: b for b in activity.daily_series(3, "2026-10-01")}
        self.assertEqual((s["2026-10-20"]["c"], s["2026-10-20"]["v"], s["2026-10-20"]["v_raw"]), (60.0, 4000.0, 1000))
        self.assertEqual((s["2026-10-21"]["c"], s["2026-10-21"]["v"]), (60.5, 4400))          # not divided a second time
        self.assertEqual((s["2026-10-19"]["c"], s["2026-10-19"]["v"]), (59.0, 3600.0))        # retrieved before the split
        self.assertEqual((s["2026-10-22"]["c"], s["2026-10-22"]["v"]), (52.26, 5000))

    def test_volume_from_another_provider_is_marked(self):
        con = db.conn()
        con.execute("INSERT INTO price_bar(listing_id,d,close,volume,provider,first_seen) VALUES(2,'2026-08-03',10.0,NULL,'stockanalysis','2026-11-27T10:00:00Z')")
        con.execute("INSERT INTO price_bar(listing_id,d,close,volume,provider,first_seen) VALUES(2,'2026-08-03',10.01,777,'yahoo','2026-11-27T10:00:00Z')")
        con.commit()
        b = next(x for x in activity.daily_series(2, "2026-08-01") if x["d"] == "2026-08-03")
        self.assertEqual((b["provider"], b["c"], b["v"], b["vp"]), ("stockanalysis", 10.0, 777, "yahoo"))


class Averages(Base):
    def setUp(self):
        con = db.conn()
        con.execute("DELETE FROM price_bar WHERE listing_id=1")
        con.execute("DELETE FROM quote_latest WHERE listing_id=1")
        con.commit()

    def fill(self, ss, vol=100.0):
        con = db.conn()
        for d in ss:
            con.execute("INSERT OR REPLACE INTO price_bar(listing_id,d,close,volume,provider,first_seen,bar_status) VALUES(1,?,10.0,?,'stockanalysis','2026-11-28T10:00:00Z','final')", (d, vol))
        con.commit()

    def test_relative_volume_of_a_completed_session(self):
        ss = sessions(22)
        self.fill(ss[1:21])
        self.put(1, self.obs(ss[0], f"{ss[0]}T13:10:00Z", volume=250.0, activity_status="final"))
        v = activity.view(self.lst(1))
        self.assertEqual((v["adv"]["n"], v["adv"]["avg"], v["ratio_kind"]), (20, 100.0, "relative"))
        self.assertAlmostEqual(v["ratio"], 2.5)
        self.assertEqual((v["adv"]["first"], v["adv"]["last"]), (ss[20], ss[1]))   # the 20 sessions before, the session itself excluded

    def test_open_session_compares_volume_so_far(self):
        ss = sessions(22)
        self.fill(ss[1:21])
        self.put(1, self.obs(ss[0], f"{ss[0]}T09:00:00Z", volume=40.0, activity_status="intraday"))
        v = activity.view(self.lst(1))
        self.assertEqual(v["ratio_kind"], "so_far")
        self.assertEqual(v["ratio_label"], "Volume so far / 20-day daily average")
        self.assertTrue(any("not a time-adjusted relative volume" in n for n in v["notes"]))

    def test_missing_sessions_are_left_out_not_zero(self):
        ss = sessions(22)
        self.fill(ss[1:16])                                          # 15 of the 20 preceding sessions have a volume
        self.put(1, self.obs(ss[0], f"{ss[0]}T13:10:00Z", volume=100.0, activity_status="final"))
        v = activity.view(self.lst(1))
        self.assertEqual((v["adv"]["n"], v["adv"]["avg"], len(v["adv"]["missing"])), (15, 100.0, 5))
        self.assertTrue(any("15 of 20 sessions" in n for n in v["notes"]))

    def test_insufficient_history(self):
        ss = sessions(6)
        self.fill(ss[1:5])
        self.put(1, self.obs(ss[0], f"{ss[0]}T13:10:00Z", volume=100.0, activity_status="final"))
        v = activity.view(self.lst(1))
        self.assertIsNone(v["adv"]["avg"])
        self.assertIsNone(v["ratio"])
        self.assertTrue(any("Insufficient history" in n for n in v["notes"]))


class Directory(Base):
    def test_most_active_ranks_the_current_session_over_the_whole_set(self):
        from app import server
        con = db.conn()
        con.execute("DELETE FROM quote_latest")
        con.commit()
        ss = sessions(2)
        cur, old = ss[0], ss[1]
        data = {1: (cur, 500.0, 5000.0, "EGP"), 2: (cur, 900.0, 900.0, "EGP"), 3: (old, 99999.0, 999999.0, "EGP"), 4: (cur, 300.0, 9000.0, "EGP"),
                5: (cur, 800.0, 80000.0, "USD"), 6: (cur, None, None, None)}
        for lid, (d, v, val, ccy) in data.items():
            q = self.obs(d, f"{d}T10:00:00Z", volume=v, turnover=val, turnover_ccy=ccy, activity_status="intraday") if v is not None else self.obs(d, f"{d}T10:00:00Z")
            q["currency"] = self.lst(lid)["currency"]                # MOIL trades in USD; its traded value is still reported in another currency
            self.assertNotEqual(self.put(lid, q), "rejected")
        vol = [r["ticker"] for r in server.directory("EG", sort="volume_desc", limit=10)["rows"]]
        self.assertEqual(vol[:4], ["ORAS", "MOIL", "ETEL", "HRHO"])   # current session, largest first
        self.assertEqual(vol[4], "COMI")                             # an older session's larger total is not ranked with today's
        val = [r["ticker"] for r in server.directory("EG", sort="turnover_desc", limit=10)["rows"]]
        self.assertEqual(val[:3], ["HRHO", "ETEL", "ORAS"])          # EGP only
        self.assertEqual(val[3], "MOIL")                             # other currency after, not compared
        pages = [r["ticker"] for o in (0, 2, 4) for r in server.directory("EG", sort="volume_desc", limit=2, offset=o)["rows"]]
        self.assertEqual(pages, vol[:6])                             # sorted over the whole set before pagination
        r = next(x for x in server.directory("EG", sort="volume_desc", limit=10)["rows"] if x["ticker"] == "COMI")
        self.assertEqual(r["act_current"], 0)


if __name__ == "__main__":
    unittest.main()
