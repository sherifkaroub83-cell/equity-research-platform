"""Investment simulation - offline tests on a temporary database with deterministic TEST quotes (provider 'test-sim').
Nothing here touches real market data. Run:  python -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import threading
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import db, sim   # noqa: E402

PID = "test-profile"


def iso(dt):
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


class Sim(unittest.TestCase):
    def setUp(self):
        self._path = db.DB_PATH
        db.DB_PATH = os.path.join(tempfile.mkdtemp(), "sim-test.db")
        db._local.con = None
        db.init()
        con = db.conn()
        t = db.now_iso()
        for code, name, ccy, tz in (("EG", "Egypt", "EGP", "Africa/Cairo"), ("US", "USA", "USD", "America/New_York"), ("AE", "UAE", "AED", "Asia/Dubai")):
            con.execute("INSERT OR IGNORE INTO market(code,name,currency,timezone) VALUES(?,?,?,?)", (code, name, ccy, tz))
        for i, (ex, tk, ccy) in enumerate((("EG-EGX", "TSTE", "EGP"), ("US-NYSE", "TSTU", "USD"), ("AE-NASDAQDUBAI", "TSTD", "USD")), 1):
            con.execute("INSERT INTO issuer(id,market,name,kind,sector,created_at,updated_at) VALUES(?,?,?,'operating',?,?,?)", (f"T-{i}", ex[:2], f"Test Company {tk}", "Test sector", t, t))
            con.execute("INSERT INTO listing(id,issuer_id,exchange_code,ticker,name,currency,roster_key,first_seen,last_seen,is_primary) VALUES(?,?,?,?,?,?,?,?,?,1)",
                        (100 + i, f"T-{i}", ex, tk, f"Test {tk}", ccy, f"test:{tk}", t, t))
        for ccy, mid in (("EGP", 50.0), ("SAR", 3.75), ("AED", 3.6725)):
            con.execute("INSERT INTO fx_obs(quote,provider,rate_type,mid,obs_time,retrieved_at,source_url) VALUES(?,?,?,?,?,?,?)", (ccy, "test-fx", "market-composite", mid, t, t, "test"))
        con.commit()
        # a controllable clock shared by orders and TEST quotes (sim.now_iso is patched)
        self.clock = datetime.now(timezone.utc).replace(microsecond=0)
        self._clk = mock.patch.object(sim, "now_iso", lambda: iso(self.clock))
        self._clk.start()
        sim.ensure_profile(PID, "Test profile", is_test=True)

    @property
    def base(self):
        return self.clock

    def advance(self, minutes):
        self.clock += timedelta(minutes=minutes)

    def tearDown(self):
        self._clk.stop()
        db._local.con = None
        db.DB_PATH = self._path

    # ---- helpers
    def quote(self, lid, price, minutes, trade_date=None, inferred=0, qtype="delayed intraday (test)", currency=None):
        """A TEST observation `minutes` after now (negative = before); becomes the latest quote."""
        obs = iso(self.base + timedelta(minutes=minutes))
        td = trade_date or obs[:10]
        ccy = currency or db.scalar("SELECT currency FROM listing WHERE id=?", (lid,))
        con = db.conn()
        qid = con.execute("""INSERT INTO quote(listing_id,price,prev_close,currency,obs_time,trade_date,delay,provider,retrieved_at,accepted,obs_inferred)
                             VALUES(?,?,?,?,?,?,?, 'test-sim', ?, 1, ?)""", (lid, price, price, ccy, obs, td, qtype, db.now_iso(), inferred)).lastrowid
        con.execute("""INSERT INTO quote_latest(listing_id,quote_id,price,prev_close,currency,trade_date,obs_time,obs_inferred,quote_type,provider,retrieved_at)
                       VALUES(?,?,?,?,?,?,?,?,?, 'test-sim', ?) ON CONFLICT(listing_id) DO UPDATE SET quote_id=excluded.quote_id, price=excluded.price, trade_date=excluded.trade_date,
                       obs_time=excluded.obs_time, obs_inferred=excluded.obs_inferred, quote_type=excluded.quote_type""", (lid, qid, price, price, ccy, td, obs, inferred, qtype, db.now_iso()))
        con.commit()
        return qid

    def wallet(self, ccy):
        w = db.row("SELECT * FROM sim_wallet WHERE profile_id=? AND currency=?", (PID, ccy))
        return D(w["cash"]), D(w["reserved"])

    def order(self, **kw):
        body = {"listing_id": 101, "side": "buy", "qty": "100", "type": "market", "tif": "gtc"}
        body.update(kw)
        return sim.place(PID, body)

    def buy_filled(self, qty="100", price=10.0, lid=101):
        self.quote(lid, price, -5)
        o = self.order(listing_id=lid, qty=qty)
        self.quote(lid, price, 1)
        sim.evaluate(PID)
        self.advance(3)                                    # later orders are submitted after this fill
        return db.row("SELECT * FROM sim_order WHERE id=?", (o["id"],))

    # ---- tests
    def test_wallets_funded_exactly_once(self):
        sim.ensure_profile(PID, "Test profile", is_test=True)
        sim.ensure_profile(PID, "Test profile", is_test=True)
        for ccy, amt in sim.INITIAL.items():
            self.assertEqual(self.wallet(ccy), (amt, D(0)))
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM sim_ledger WHERE profile_id=? AND kind='initial'", (PID,)), 4)

    def test_buy_updates_cash_holdings_and_ledger(self):
        o = self.buy_filled()
        self.assertEqual(o["status"], "filled")
        # 100 x 10.00 = 1,000.00 + fee 0.10% (simulation assumption) = 1.00
        self.assertEqual(self.wallet("EGP"), (D("98999.00"), D(0)))       # reservation released
        p = db.row("SELECT * FROM sim_position WHERE profile_id=? AND listing_id=101", (PID,))
        self.assertEqual((p["qty"], p["cost"]), ("100", "1001.00"))
        kinds = [r["kind"] for r in db.rows("SELECT kind FROM sim_ledger WHERE profile_id=? AND order_id=? ORDER BY id", (PID, o["id"]))]
        self.assertEqual(kinds, ["buy", "fee"])
        t = db.row("SELECT * FROM sim_trade WHERE order_id=?", (o["id"],))
        self.assertEqual((t["quote_provider"], t["price"], t["mode"]), ("test-sim", "10", "delayed intraday simulation"))
        self.assertGreater(t["quote_obs_time"], o["created_at"])                 # supported by a later observation
        self.assertEqual(sum(D(r["amount"]) for r in db.rows("SELECT amount FROM sim_ledger WHERE profile_id=? AND currency='EGP'", (PID,))), self.wallet("EGP")[0])

    def test_partial_sale_average_cost_and_realized(self):
        self.buy_filled()
        o = self.order(side="sell", qty="40")
        self.quote(101, 12.0, 2)
        sim.evaluate(PID)
        t = db.row("SELECT * FROM sim_trade WHERE order_id=?", (o["id"],))
        # gross 480.00, fee 0.48, cost removed 1001.00 x 40/100 = 400.40, realized 480 - 0.48 - 400.40 = 79.12
        self.assertEqual((t["gross"], t["fee"], t["cost_out"], t["realized"]), ("480.00", "0.48", "400.40", "79.12"))
        p = db.row("SELECT * FROM sim_position WHERE profile_id=? AND listing_id=101", (PID,))
        self.assertEqual((p["qty"], p["cost"], p["realized"], p["reserved_qty"]), ("60", "600.60", "79.12", "0"))
        self.assertEqual(self.wallet("EGP")[0], D("98999.00") + D("480.00") - D("0.48"))

    def test_limit_waits_for_eligible_price_and_fills_at_observed(self):
        self.quote(101, 10.0, -5)
        o = self.order(type="limit", limit_price="9.50")
        self.assertEqual(o["status"], "pending")
        self.assertEqual(self.wallet("EGP")[1], D("950.95"))                    # 100 x 9.50 + fee 0.95 reserved
        self.quote(101, 9.80, 1)
        sim.evaluate(PID)
        self.assertEqual(db.scalar("SELECT status FROM sim_order WHERE id=?", (o["id"],)), "pending")
        self.quote(101, 9.40, 2)                                                 # gap below the limit: fills at 9.40
        sim.evaluate(PID)
        t = db.row("SELECT * FROM sim_trade WHERE order_id=?", (o["id"],))
        self.assertEqual(t["price"], "9.4")
        self.assertIn("limit 9.5", t["rule"])
        self.assertEqual(self.wallet("EGP"), (D("100000") - D("940.00") - D("0.94"), D(0)))

    def test_stop_sell_gap_fills_at_observed_price(self):
        self.buy_filled()
        o = self.order(side="sell", qty="100", type="stop", stop_price="9")
        self.quote(101, 9.5, 2)
        sim.evaluate(PID)
        self.assertEqual(db.scalar("SELECT status FROM sim_order WHERE id=?", (o["id"],)), "pending")
        self.quote(101, 8.0, 3)                                                  # opens below the stop
        sim.evaluate(PID)
        self.assertEqual(db.scalar("SELECT price FROM sim_trade WHERE order_id=?", (o["id"],)), "8")

    def test_cancel_releases_reservations(self):
        self.quote(101, 10.0, -5)
        o = self.order(type="limit", limit_price="5")
        sim.cancel(PID, o["id"])
        self.assertEqual(self.wallet("EGP"), (D("100000"), D(0)))
        self.advance(1)
        self.buy_filled()
        s_ = self.order(side="sell", qty="30", type="limit", limit_price="50")
        self.assertEqual(db.scalar("SELECT reserved_qty FROM sim_position WHERE profile_id=? AND listing_id=101", (PID,)), "30")
        sim.cancel(PID, s_["id"])
        self.assertEqual(db.scalar("SELECT reserved_qty FROM sim_position WHERE profile_id=? AND listing_id=101", (PID,)), "0")
        self.assertEqual(sim.cancel(PID, s_["id"])["status"], "cancelled")      # cancelling twice changes nothing

    def test_insufficient_funds_and_overselling_are_rejected(self):
        self.quote(102, 100.0, -5)
        o = self.order(listing_id=102, qty="60")                                  # 6,000 USD + 5% buffer > 5,000
        self.assertEqual(o["status"], "rejected")
        self.assertIn("insufficient USD", o["reason"])
        self.assertEqual(self.wallet("USD"), (D("5000"), D(0)))
        self.quote(101, 10.0, -5)
        o = self.order(listing_id=101, side="sell", qty="1")                      # nothing held
        self.assertEqual(o["status"], "rejected")
        with self.assertRaises(sim.SimError):
            self.order(qty="1.5")                                                  # whole shares only

    def test_duplicate_and_concurrent_submissions(self):
        self.quote(101, 10.0, -5)
        a = self.order(type="limit", limit_price="9", client_key="ticket-1")
        b = self.order(type="limit", limit_price="9", client_key="ticket-1")
        self.assertEqual(a["id"], b["id"])
        self.assertTrue(b.get("duplicate"))
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM sim_order WHERE profile_id=?", (PID,)), 1)
        sim.cancel(PID, a["id"])
        # 12 concurrent orders, each reserving 20,020.00 EGP of 100,000: at most 4 can be accepted
        res = []

        def go(k):
            res.append(sim.place(PID, {"listing_id": 101, "side": "buy", "qty": "2000", "type": "limit", "limit_price": "10", "tif": "gtc", "client_key": f"c{k}"}))
        th = [threading.Thread(target=go, args=(k,)) for k in range(12)]
        [x.start() for x in th]
        [x.join() for x in th]
        ok = [r for r in res if r["status"] == "pending"]
        self.assertEqual(len(ok), 4)
        cash, reserved = self.wallet("EGP")
        self.assertEqual(reserved, D("20020.00") * 4)
        self.assertLessEqual(reserved, cash)

    def test_quotes_before_the_order_never_fill_it(self):
        self.quote(101, 10.0, -5)
        o = self.order()
        # an observation from before submission that is retrieved afterwards (a delayed feed) is not eligible
        con = db.conn()
        con.execute("""INSERT INTO quote(listing_id,price,currency,obs_time,trade_date,delay,provider,retrieved_at,accepted,obs_inferred)
                       VALUES(101, 9.0, 'EGP', ?, ?, 'delayed intraday (test)', 'test-sim', ?, 1, 0)""", (iso(self.base - timedelta(seconds=30)), self.base.date().isoformat(), db.now_iso()))
        con.commit()
        sim.evaluate(PID)
        self.assertEqual(db.scalar("SELECT status FROM sim_order WHERE id=?", (o["id"],)), "pending")
        # a day order only accepts observations of its own session
        day = self.order(tif="day", client_key="day-1")
        self.quote(101, 10.0, 5, trade_date="2099-01-01")
        sim.evaluate(PID)
        self.assertEqual(db.scalar("SELECT status FROM sim_order WHERE id=?", (day["id"],)), "expired")   # a later session exists

    def test_end_of_day_mode_fills_at_session_close(self):
        self.quote(102, 50.0, -60 * 24, inferred=1, qtype="end-of-day list")
        o = self.order(listing_id=102, qty="10")
        self.quote(102, 51.0, 60, inferred=1, qtype="end-of-day list")
        sim.evaluate(PID)
        t = db.row("SELECT * FROM sim_trade WHERE order_id=?", (o["id"],))
        self.assertEqual((t["price"], t["mode"]), ("51", "end-of-day simulation"))

    def test_monthly_contributions_once_with_catch_up_and_month_end(self):
        con = db.conn()
        con.execute("UPDATE sim_contrib SET amount='1000.00', day=31, start_date='2026-01-15', enabled=1 WHERE profile_id=? AND currency='EGP'", (PID,))
        con.commit()
        today = date(2026, 4, 10)
        self.assertEqual(sim.apply_contributions(PID, today), 3)                  # 31 Jan, 28 Feb, 31 Mar: missed ones applied once
        self.assertEqual(sim.apply_contributions(PID, today), 0)                  # repeated check / restart: nothing new
        rows = db.rows("SELECT effective_date, occurrence_id FROM sim_ledger WHERE profile_id=? AND kind='contribution' ORDER BY effective_date", (PID,))
        self.assertEqual([r["effective_date"] for r in rows], ["2026-01-31", "2026-02-28", "2026-03-31"])
        self.assertEqual(rows[1]["occurrence_id"], f"{PID}:EGP:2026-02")
        self.assertEqual(self.wallet("EGP")[0], D("103000.00"))

    def test_deposits_do_not_count_as_investment_gains(self):
        before = sim.summary(PID, "EGP")
        con = db.conn()
        con.execute("UPDATE sim_contrib SET amount='5000.00', day=1, start_date='2026-01-01', enabled=1 WHERE profile_id=? AND currency='EGP'", (PID,))
        con.commit()
        sim.apply_contributions(PID, date(2026, 2, 2))
        after = sim.summary(PID, "EGP")
        self.assertEqual(D(after["net_worth"]) - D(before["net_worth"]), D("10000.00"))
        self.assertEqual(after["investment_gain"], before["investment_gain"])
        self.assertEqual(D(after["investment_gain"]), D(0))

    def test_fx_conversion_and_consolidated_net_worth_reconcile(self):
        s0 = sim.summary(PID, "USD")
        # 100,000 EGP / 50 + 25,000 / 3.75 + 25,000 / 3.6725 + 5,000
        expect = D(100000) / D(50) + D(25000) / D("3.75") + D(25000) / D("3.6725") + D(5000)
        self.assertEqual(s0["net_worth"], sim.ms(expect))
        r = sim.convert(PID, {"from": "AED", "to": "USD", "to_amount": "1000", "client_key": "fx-1"})
        again = sim.convert(PID, {"from": "AED", "to": "USD", "to_amount": "1000", "client_key": "fx-1"})
        self.assertTrue(again.get("duplicate"))
        self.assertEqual(self.wallet("USD")[0], D("6000.00"))
        spent = D(r["from_amount"])
        self.assertEqual(self.wallet("AED")[0], D("25000") - spent)
        s1 = sim.summary(PID, "USD")
        cost = D(s0["net_worth"]) - D(s1["net_worth"])                            # the spread assumption (0.25%) only
        self.assertAlmostEqual(float(cost), float(spent / D("3.6725") - D(1000)), places=1)
        self.assertGreater(cost, 0)
        # a USD-quoted UAE listing draws on the USD wallet
        self.quote(103, 20.0, -5)
        o = self.order(listing_id=103, qty="10")
        self.assertEqual((o["currency"], o["status"]), ("USD", "pending"))

    def test_split_and_dividend_applied_once_without_artificial_profit(self):
        self.clock = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)
        self.quote(101, 10.0, -5, trade_date="2026-01-05")
        o = self.order()
        con = db.conn()
        con.execute("""INSERT INTO quote(listing_id,price,currency,obs_time,trade_date,delay,provider,retrieved_at,accepted,obs_inferred)
                       VALUES(101, 10.0, 'EGP', ?, '2026-01-05', 'delayed intraday (test)', 'test-sim', ?, 1, 0)""", (iso(self.base + timedelta(minutes=1)), db.now_iso()))
        con.commit()
        sim.evaluate(PID)
        self.advance(3)
        sell = self.order(side="sell", qty="50", type="limit", limit_price="30", client_key="s1")
        con.execute("INSERT INTO corporate_action(listing_id,d,kind,value,detail,provider) VALUES(101,'2026-02-01','split',2,'Split 2:1','test-sim')")
        con.execute("INSERT INTO corporate_action(listing_id,d,kind,value,detail,provider) VALUES(101,'2026-03-01','dividend',0.5,'Cash dividend 0.5','test-sim')")
        con.execute("INSERT INTO corporate_action(listing_id,d,kind,value,detail,provider) VALUES(101,'2026-03-02','split',0.08538,'Split 0.08538:1.0','test-sim')")
        con.commit()
        v0 = sim.summary(PID, "EGP")
        with mock.patch.object(sim, "_qty_before", wraps=sim._qty_before):
            sim.apply_corporate_actions(PID)
            sim.apply_corporate_actions(PID)
        p = db.row("SELECT * FROM sim_position WHERE profile_id=? AND listing_id=101", (PID,))
        self.assertEqual((p["qty"], p["cost"], p["reserved_qty"]), ("200", "1001.00", "100"))     # cost unchanged
        o2 = db.row("SELECT * FROM sim_order WHERE id=?", (sell["id"],))
        self.assertEqual((o2["qty"], o2["limit_price"]), ("100", "15"))
        self.assertEqual(db.scalar("SELECT amount FROM sim_ledger WHERE profile_id=? AND kind='dividend'", (PID,)), "100.00")   # 200 x 0.50, once
        self.assertEqual(db.scalar("SELECT status FROM sim_corp WHERE profile_id=? AND d='2026-03-02'", (PID,)), "needs review")
        self.quote(101, 5.0, 5)                                                    # post-split price: value unchanged, no artificial gain
        v1 = sim.summary(PID, "EGP")
        self.assertEqual(D(v1["holdings_value"]), D(v0["holdings_value"]))

    def test_position_view_and_restart_persistence(self):
        self.buy_filled()
        con = db.conn()
        con.execute("INSERT INTO news_item(dedupe_key,feed_id,publisher,kind,market,issuer_id,title,url,published_at,retrieved_at) VALUES('n1','f','P','announcement','EG','T-1','Test Company TSTE disclosure','u',?,?)",
                    (db.now_iso(), db.now_iso()))
        con.commit()
        sim.set_note(PID, 101, "Thesis: test note")
        pv = sim.position(PID, 101)
        self.assertEqual(pv["position"]["qty"], "100")
        self.assertEqual(len(pv["trades"]), 1)
        self.assertEqual(pv["markers"][0]["kind"], "buy")
        self.assertEqual(pv["news"][0]["title"], "Test Company TSTE disclosure")
        self.assertEqual(pv["position"]["note"], "Thesis: test note")
        before = sim.summary(PID, "USD")
        db._local.con.close()
        db._local.con = None                                                       # a new connection, as after a restart
        db.init()
        sim.ensure_profile(PID, "Test profile", is_test=True)
        after = sim.summary(PID, "USD")
        self.assertEqual((after["net_worth"], after["holdings_value"], len(after["holdings"])), (before["net_worth"], before["holdings_value"], 1))
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM sim_ledger WHERE profile_id=? AND kind='initial'", (PID,)), 4)

    def test_opening_pages_never_fills(self):
        self.quote(101, 10.0, -5)
        o = self.order()
        self.quote(101, 10.0, 1)
        sim.summary(PID)
        sim.position(PID, 101)
        sim.history(PID)
        self.assertEqual(db.scalar("SELECT status FROM sim_order WHERE id=?", (o["id"],)), "pending")


if __name__ == "__main__":
    unittest.main()
