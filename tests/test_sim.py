"""Investment simulations - offline tests on a temporary database with deterministic TEST quotes (provider 'test-sim').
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

EG, US, AE_USD, SA, AE = 101, 102, 103, 104, 105


def iso(dt):
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


class Base(unittest.TestCase):
    def setUp(self):
        self._path = db.DB_PATH
        db.DB_PATH = os.path.join(tempfile.mkdtemp(), "sim-test.db")
        db._local.con = None
        db.init()
        con = db.conn()
        t = db.now_iso()
        for code, name, ccy, tz in (("EG", "Egypt", "EGP", "Africa/Cairo"), ("US", "USA", "USD", "America/New_York"), ("AE", "UAE", "AED", "Asia/Dubai"), ("SA", "Saudi", "SAR", "Asia/Riyadh")):
            con.execute("INSERT OR IGNORE INTO market(code,name,currency,timezone) VALUES(?,?,?,?)", (code, name, ccy, tz))
        for lid, ex, tk, ccy in ((EG, "EG-EGX", "TSTE", "EGP"), (US, "US-NYSE", "TSTU", "USD"), (AE_USD, "AE-NASDAQDUBAI", "TSTD", "USD"), (SA, "SA-MAIN", "TSTS", "SAR"), (AE, "AE-DFM", "TSTA", "AED")):
            con.execute("INSERT INTO issuer(id,market,name,kind,sector,created_at,updated_at) VALUES(?,?,?,'operating',?,?,?)", (f"T-{lid}", ex[:2], f"Test Company {tk}", "Test sector", t, t))
            con.execute("INSERT INTO listing(id,issuer_id,exchange_code,ticker,name,currency,roster_key,first_seen,last_seen,is_primary) VALUES(?,?,?,?,?,?,?,?,?,1)",
                        (lid, f"T-{lid}", ex, tk, f"Test {tk}", ccy, f"test:{tk}", t, t))
        for ccy, mid in (("EGP", 50.0), ("SAR", 3.75), ("AED", 3.6725)):
            con.execute("INSERT INTO fx_obs(quote,provider,rate_type,mid,obs_time,retrieved_at,source_url) VALUES(?,?,?,?,?,?,?)", (ccy, "test-fx", "market-composite", mid, t, t, "test"))
        con.commit()
        self.clock = datetime.now(timezone.utc).replace(microsecond=0)
        self._clk = mock.patch.object(sim, "now_iso", lambda: iso(self.clock))
        self._clk.start()

    def tearDown(self):
        self._clk.stop()
        db._local.con = None
        db.DB_PATH = self._path

    # ---- helpers
    def advance(self, minutes):
        self.clock += timedelta(minutes=minutes)

    def new(self, markets, name="Test simulation", settings=None):
        d = sim.create_draft({"name": name, "markets": markets, "settings": settings or {}}, is_test=True)
        return sim.start(d["id"])["id"]

    def quote(self, lid, price, minutes, trade_date=None, inferred=0, qtype="delayed intraday (test)"):
        obs = iso(self.clock + timedelta(minutes=minutes))
        td = trade_date or obs[:10]
        ccy = db.scalar("SELECT currency FROM listing WHERE id=?", (lid,))
        con = db.conn()
        qid = con.execute("""INSERT INTO quote(listing_id,price,prev_close,currency,obs_time,trade_date,delay,provider,retrieved_at,accepted,obs_inferred)
                             VALUES(?,?,?,?,?,?,?, 'test-sim', ?, 1, ?)""", (lid, price, price, ccy, obs, td, qtype, db.now_iso(), inferred)).lastrowid
        con.execute("""INSERT INTO quote_latest(listing_id,quote_id,price,prev_close,currency,trade_date,obs_time,obs_inferred,quote_type,provider,retrieved_at)
                       VALUES(?,?,?,?,?,?,?,?,?, 'test-sim', ?) ON CONFLICT(listing_id) DO UPDATE SET quote_id=excluded.quote_id, price=excluded.price, trade_date=excluded.trade_date,
                       obs_time=excluded.obs_time, obs_inferred=excluded.obs_inferred, quote_type=excluded.quote_type""", (lid, qid, price, price, ccy, td, obs, inferred, qtype, db.now_iso()))
        con.commit()

    def wallet(self, sid, market, ccy=None):
        w = db.row("SELECT * FROM sim_wallet_m WHERE profile_id=? AND market=? AND currency=?", (sid, market, ccy or sim.MARKET_CCY[market]))
        return (D(w["cash"]), D(w["reserved"])) if w else None

    def order(self, sid, **kw):
        body = {"listing_id": EG, "side": "buy", "qty": "100", "type": "market", "tif": "gtc"}
        body.update(kw)
        return sim.place(sid, body)

    def buy_filled(self, sid, qty="100", price=10.0, lid=EG):
        self.quote(lid, price, -5)
        o = self.order(sid, listing_id=lid, qty=qty)
        self.quote(lid, price, 1)
        sim.evaluate(sid)
        self.advance(3)
        return db.row("SELECT * FROM sim_order WHERE id=?", (o["id"],))


class Setup(Base):
    def test_draft_has_no_money_orders_or_deposits(self):
        d = sim.create_draft({"name": "Plan", "markets": {"EG": {"budget": "50000", "monthly": {"amount": "1000", "day": 1, "start_date": "2026-01-01", "enabled": True}}}}, is_test=True)
        self.assertEqual(d["status"], "draft")
        self.assertEqual(sim.apply_contributions(today=date(2026, 6, 1)), 0)
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM sim_ledger WHERE profile_id=?", (d["id"],)), 0)
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM sim_wallet_m WHERE profile_id=?", (d["id"],)), 0)
        with self.assertRaises(sim.SimError):
            self.order(d["id"])
        d2 = sim.update_draft(d["id"], {"name": "Plan B"})
        self.assertEqual((d2["name"], d2["setup"]["markets"]["EG"]["budget"]), ("Plan B", "50000.00"))

    def test_start_funds_each_selected_wallet_once_despite_duplicate_requests(self):
        d = sim.create_draft({"name": "Egypt only", "markets": {"EG": {"budget": "250000"}}}, is_test=True)
        res = []
        th = [threading.Thread(target=lambda: res.append(sim.start(d["id"]))) for _ in range(8)]
        [x.start() for x in th]
        [x.join() for x in th]
        self.assertEqual(sum(1 for r in res if not r.get("already_started")), 1)
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM sim_ledger WHERE profile_id=? AND kind='initial'", (d["id"],)), 1)
        self.assertEqual(self.wallet(d["id"], "EG"), (D("250000.00"), D(0)))
        self.assertIsNone(self.wallet(d["id"], "US"))
        self.quote(US, 10.0, -5)
        with self.assertRaises(sim.SimError):
            self.order(d["id"], listing_id=US, qty="1")

    def test_different_contributions_per_market_and_isolated_between_simulations(self):
        a = self.new({"SA": {"budget": "25000", "monthly": {"amount": "1000", "day": 5, "enabled": True}}, "AE": {"budget": "25000", "monthly": {"amount": "500", "day": 20, "enabled": True}}}, "Gulf")
        b = self.new({"SA": {"budget": "10000"}}, "Gulf no top-up")
        con = db.conn()
        con.execute("UPDATE sim_contrib_m SET start_date='2026-01-01' WHERE profile_id=?", (a,))
        con.commit()
        sim.apply_contributions(today=date(2026, 3, 10))
        sim.apply_contributions(today=date(2026, 3, 10))
        got = {r["market"]: r["n"] for r in db.rows("SELECT market, COUNT(*) n FROM sim_ledger WHERE profile_id=? AND kind='contribution' GROUP BY market", (a,))}
        self.assertEqual(got, {"SA": 3, "AE": 2})
        self.assertEqual(self.wallet(a, "SA")[0], D("28000.00"))
        self.assertEqual(self.wallet(a, "AE")[0], D("26000.00"))
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM sim_ledger WHERE profile_id=? AND kind='contribution'", (b,)), 0)

    def test_duplicate_setup_creates_a_fresh_draft(self):
        a = self.new({"EG": {"budget": "80000", "monthly": {"amount": "2000", "day": 10, "enabled": True}}}, "Value strategy", {"slippage_bps": "5"})
        self.buy_filled(a)
        c = sim.duplicate(a)
        self.assertEqual((c["status"], c["name"]), ("draft", "Copy of Value strategy"))
        self.assertEqual(c["setup"]["markets"]["EG"]["budget"], "80000.00")
        self.assertEqual(c["setup"]["markets"]["EG"]["monthly"]["amount"], "2000.00")
        self.assertEqual(c["setup"]["settings"]["slippage_bps"], "5")
        for t in ("sim_ledger", "sim_order", "sim_trade", "sim_position", "sim_snapshot"):
            self.assertEqual(db.scalar(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (c["id"],)), 0, t)

    def test_rename_and_settings_are_audited_and_prospective(self):
        a = self.new({"EG": {"budget": "100000"}})
        sim.rename(a, "Renamed")
        self.buy_filled(a)
        sim.set_settings(a, {"fees": {"EG": {"pct": "0.5"}}})
        self.assertEqual(db.scalar("SELECT fee FROM sim_trade WHERE profile_id=? ORDER BY id LIMIT 1", (a,)), "1.00")
        self.buy_filled(a)
        self.assertEqual(db.scalar("SELECT fee FROM sim_trade WHERE profile_id=? ORDER BY id DESC LIMIT 1", (a,)), "5.00")
        kinds = [x["kind"] for x in sim.audit(a)]
        self.assertIn("renamed", kinds)
        self.assertIn("settings", kinds)
        self.assertEqual(sim.sim(a)["name"], "Renamed")
        self.assertEqual(db.scalar("SELECT amount FROM sim_ledger WHERE profile_id=? AND kind='initial'", (a,)), "100000.00")


class Execution(Base):
    def test_buy_updates_cash_holdings_and_ledger(self):
        a = self.new({"EG": {"budget": "100000"}})
        o = self.buy_filled(a)
        self.assertEqual(o["status"], "filled")
        self.assertEqual(self.wallet(a, "EG"), (D("98999.00"), D(0)))
        p = db.row("SELECT * FROM sim_position WHERE profile_id=? AND listing_id=?", (a, EG))
        self.assertEqual((p["qty"], p["cost"], p["market"]), ("100", "1001.00", "EG"))
        t = db.row("SELECT * FROM sim_trade WHERE order_id=?", (o["id"],))
        self.assertEqual((t["quote_provider"], t["price"], t["mode"]), ("test-sim", "10", "delayed intraday simulation"))
        self.assertGreater(t["quote_obs_time"], o["created_at"])

    def test_partial_sale_average_cost_and_realized(self):
        a = self.new({"EG": {"budget": "100000"}})
        self.buy_filled(a)
        o = self.order(a, side="sell", qty="40")
        self.quote(EG, 12.0, 2)
        sim.evaluate(a)
        t = db.row("SELECT * FROM sim_trade WHERE order_id=?", (o["id"],))
        self.assertEqual((t["gross"], t["fee"], t["cost_out"], t["realized"]), ("480.00", "0.48", "400.40", "79.12"))
        p = db.row("SELECT * FROM sim_position WHERE profile_id=? AND listing_id=?", (a, EG))
        self.assertEqual((p["qty"], p["cost"], p["realized"]), ("60", "600.60", "79.12"))

    def test_limit_waits_and_fills_at_observed_price(self):
        a = self.new({"EG": {"budget": "100000"}})
        self.quote(EG, 10.0, -5)
        o = self.order(a, type="limit", limit_price="9.50")
        self.assertEqual(self.wallet(a, "EG")[1], D("950.95"))
        self.quote(EG, 9.80, 1)
        sim.evaluate(a)
        self.assertEqual(db.scalar("SELECT status FROM sim_order WHERE id=?", (o["id"],)), "pending")
        self.quote(EG, 9.40, 2)
        sim.evaluate(a)
        self.assertEqual(db.scalar("SELECT price FROM sim_trade WHERE order_id=?", (o["id"],)), "9.4")
        self.assertEqual(self.wallet(a, "EG"), (D("100000") - D("940.94"), D(0)))

    def test_stop_gap_cancel_and_overselling(self):
        a = self.new({"EG": {"budget": "100000"}})
        self.buy_filled(a)
        s_ = self.order(a, side="sell", qty="30", type="limit", limit_price="50")
        self.assertEqual(db.scalar("SELECT reserved_qty FROM sim_position WHERE profile_id=?", (a,)), "30")
        sim.cancel(a, s_["id"])
        self.assertEqual(db.scalar("SELECT reserved_qty FROM sim_position WHERE profile_id=?", (a,)), "0")
        self.assertEqual(self.order(a, side="sell", qty="101")["status"], "rejected")
        o = self.order(a, side="sell", qty="100", type="stop", stop_price="9")
        self.quote(EG, 8.0, 2)
        sim.evaluate(a)
        self.assertEqual(db.scalar("SELECT price FROM sim_trade WHERE order_id=?", (o["id"],)), "8")

    def test_duplicate_and_concurrent_submissions(self):
        a = self.new({"EG": {"budget": "100000"}})
        self.quote(EG, 10.0, -5)
        x = self.order(a, type="limit", limit_price="9", client_key="ticket-1")
        y = self.order(a, type="limit", limit_price="9", client_key="ticket-1")
        self.assertEqual((x["id"], y.get("duplicate")), (y["id"], True))
        sim.cancel(a, x["id"])
        res = []
        th = [threading.Thread(target=lambda k=k: res.append(sim.place(a, {"listing_id": EG, "side": "buy", "qty": "2000", "type": "limit", "limit_price": "10", "tif": "gtc", "client_key": f"c{k}"}))) for k in range(12)]
        [t.start() for t in th]
        [t.join() for t in th]
        self.assertEqual(len([r for r in res if r["status"] == "pending"]), 4)
        self.assertEqual(self.wallet(a, "EG")[1], D("20020.00") * 4)

    def test_quotes_before_the_order_never_fill_and_day_orders_expire(self):
        a = self.new({"EG": {"budget": "100000"}})
        self.quote(EG, 10.0, -5)
        o = self.order(a)
        self.quote(EG, 9.0, -1)
        sim.evaluate(a)
        self.assertEqual(db.scalar("SELECT status FROM sim_order WHERE id=?", (o["id"],)), "pending")
        day = self.order(a, tif="day", client_key="day-1")
        self.quote(EG, 10.0, 5, trade_date="2099-01-01")
        sim.evaluate(a)
        self.assertEqual(db.scalar("SELECT status FROM sim_order WHERE id=?", (day["id"],)), "expired")

    def test_end_of_day_mode(self):
        a = self.new({"US": {"budget": "5000"}})
        self.quote(US, 50.0, -60 * 24, inferred=1, qtype="end-of-day list")
        o = self.order(a, listing_id=US, qty="10")
        self.quote(US, 51.0, 60, inferred=1, qtype="end-of-day list")
        sim.evaluate(a)
        t = db.row("SELECT * FROM sim_trade WHERE order_id=?", (o["id"],))
        self.assertEqual((t["price"], t["mode"]), ("51", "end-of-day simulation"))

    def test_opening_pages_never_fills(self):
        a = self.new({"EG": {"budget": "100000"}})
        self.quote(EG, 10.0, -5)
        o = self.order(a)
        self.quote(EG, 10.0, 1)
        sim.summary(a); sim.summary(a, market="EG"); sim.position(a, EG); sim.history(a); sim.simulations(include_test=True)
        self.assertEqual(db.scalar("SELECT status FROM sim_order WHERE id=?", (o["id"],)), "pending")


class Wallets(Base):
    def test_two_simulations_hold_the_same_stock_independently(self):
        a = self.new({"EG": {"budget": "100000"}}, "A")
        b = self.new({"EG": {"budget": "50000"}}, "B")
        self.buy_filled(a, qty="100")
        self.buy_filled(b, qty="30")
        o = self.order(a, side="sell", qty="100")
        self.quote(EG, 11.0, 2)
        sim.evaluate()
        self.assertEqual(db.scalar("SELECT status FROM sim_order WHERE id=?", (o["id"],)), "filled")
        self.assertEqual(db.scalar("SELECT qty FROM sim_position WHERE profile_id=?", (a,)), "0")
        self.assertEqual(db.scalar("SELECT qty FROM sim_position WHERE profile_id=?", (b,)), "30")
        self.assertEqual(self.wallet(b, "EG")[0], D("50000") - D("300.30"))

    def test_insufficient_funds_in_one_wallet_despite_funds_elsewhere(self):
        a = self.new({"EG": {"budget": "100"}, "US": {"budget": "5000"}})
        self.quote(EG, 10.0, -5)
        o = self.order(a, qty="100")
        self.assertEqual(o["status"], "rejected")
        self.assertIn("Egypt wallet", o["reason"])
        self.assertEqual(self.wallet(a, "US"), (D("5000.00"), D(0)))

    def test_usd_listing_in_uae_wallet_needs_explicit_conversion_inside_that_wallet(self):
        a = self.new({"AE": {"budget": "25000"}, "US": {"budget": "5000"}})
        self.quote(AE_USD, 20.0, -5)
        p = sim.preview(a, {"listing_id": AE_USD, "side": "buy", "qty": "10", "type": "limit", "limit_price": "20", "tif": "gtc"})
        self.assertTrue(p["problems"])
        self.assertEqual(p["wallet"]["market"], "AE")
        fx = p["fx_options"][0]
        self.assertEqual((fx["market"], fx["from"], fx["to"]), ("AE", "AED", "USD"))
        self.assertGreater(D(fx["cost"]), 0)                                       # the spread cost is shown before confirming
        sim.convert(a, {"market": "AE", "from": "AED", "to": "USD", "to_amount": "250", "client_key": "k1"})
        sim.convert(a, {"market": "AE", "from": "AED", "to": "USD", "to_amount": "250", "client_key": "k1"})   # retried: once
        self.assertEqual(self.wallet(a, "AE", "USD")[0], D("250.00"))
        o = self.order(a, listing_id=AE_USD, qty="10", type="limit", limit_price="20")
        self.assertEqual(o["status"], "pending")
        self.assertEqual(self.wallet(a, "US"), (D("5000.00"), D(0)))
        with self.assertRaises(sim.SimError):
            sim.convert(a, {"market": "AE", "from": "EGP", "to": "USD", "to_amount": "1"})

    def test_cash_adjustments_and_consolidated_reconcile(self):
        a = self.new({"EG": {"budget": "100000"}, "SA": {"budget": "25000"}})
        s0 = sim.summary(a, "USD")
        self.assertEqual(s0["net_worth"], sim.ms(D(100000) / D(50) + D(25000) / D("3.75")))
        sim.adjust_cash(a, {"market": "SA", "amount": "1000", "client_key": "dep1"})
        sim.adjust_cash(a, {"market": "SA", "amount": "1000", "client_key": "dep1"})
        s1 = sim.summary(a, "USD")
        self.assertEqual(D(s1["investment_gain"]), D(s0["investment_gain"]))
        self.assertEqual(self.wallet(a, "SA")[0], D("26000.00"))
        m = sim.summary(a, market="SA")
        self.assertEqual((m["reporting_currency"], m["net_worth"], m["contributions"]), ("SAR", "26000.00", "26000.00"))

    def test_pending_orders_and_contributions_isolated(self):
        a = self.new({"EG": {"budget": "100000", "monthly": {"amount": "500", "day": 1, "enabled": True}}}, "A")
        b = self.new({"EG": {"budget": "100000"}}, "B")
        self.quote(EG, 10.0, -5)
        oa = self.order(a, type="limit", limit_price="9")
        self.quote(EG, 8.5, 1)
        sim.evaluate(b)
        self.assertEqual(db.scalar("SELECT status FROM sim_order WHERE id=?", (oa["id"],)), "pending")
        sim.evaluate()
        self.assertEqual(db.scalar("SELECT status FROM sim_order WHERE id=?", (oa["id"],)), "filled")
        self.assertEqual(self.wallet(b, "EG"), (D("100000.00"), D(0)))
        con = db.conn()
        con.execute("UPDATE sim_contrib_m SET start_date='2026-01-01' WHERE profile_id=?", (a,))
        con.commit()
        sim.apply_contributions(today=date(2026, 2, 2))
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM sim_ledger WHERE profile_id=? AND kind='contribution'", (b,)), 0)
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM sim_ledger WHERE profile_id=? AND kind='contribution'", (a,)), 2)

    def test_month_end_rule_and_deposits_not_gains(self):
        a = self.new({"EG": {"budget": "100000", "monthly": {"amount": "1000", "day": 31, "enabled": True}}})
        con = db.conn()
        con.execute("UPDATE sim_contrib_m SET start_date='2026-01-15' WHERE profile_id=?", (a,))
        con.commit()
        g0 = sim.summary(a, "EGP")["investment_gain"]
        sim.apply_contributions(today=date(2026, 4, 10))
        days = [r["effective_date"] for r in db.rows("SELECT effective_date FROM sim_ledger WHERE profile_id=? AND kind='contribution' ORDER BY effective_date", (a,))]
        self.assertEqual(days, ["2026-01-31", "2026-02-28", "2026-03-31"])
        self.assertEqual(sim.summary(a, "EGP")["investment_gain"], g0)

    def test_split_and_dividend_once(self):
        self.clock = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)
        a = self.new({"EG": {"budget": "100000"}})
        self.quote(EG, 10.0, -5, trade_date="2026-01-05")
        self.order(a)
        self.quote(EG, 10.0, 1, trade_date="2026-01-05")
        sim.evaluate(a)
        self.advance(3)
        sell = self.order(a, side="sell", qty="50", type="limit", limit_price="30", client_key="s1")
        con = db.conn()
        con.execute("INSERT INTO corporate_action(listing_id,d,kind,value,detail,provider) VALUES(?,'2026-02-01','split',2,'Split 2:1','test-sim')", (EG,))
        con.execute("INSERT INTO corporate_action(listing_id,d,kind,value,detail,provider) VALUES(?,'2026-03-01','dividend',0.5,'Cash dividend 0.5','test-sim')", (EG,))
        con.commit()
        sim.apply_corporate_actions(a)
        sim.apply_corporate_actions(a)
        p = db.row("SELECT * FROM sim_position WHERE profile_id=?", (a,))
        self.assertEqual((p["qty"], p["cost"], p["reserved_qty"]), ("200", "1001.00", "100"))
        self.assertEqual(db.row("SELECT qty, limit_price FROM sim_order WHERE id=?", (sell["id"],)), {"qty": "100", "limit_price": "15"})
        self.assertEqual(db.scalar("SELECT amount FROM sim_ledger WHERE profile_id=? AND kind='dividend'", (a,)), "100.00")


class Persistence(Base):
    def test_restart_preserves_simulations_balances_and_active_context(self):
        a = self.new({"EG": {"budget": "120000"}}, "Keep me")
        self.buy_filled(a)
        sim.set_active(a, "EG")
        before = sim.summary(a, "USD")
        db._local.con.close()
        db._local.con = None
        db.init()
        after = sim.summary(a, "USD")
        self.assertEqual((after["net_worth"], after["holdings_value"]), (before["net_worth"], before["holdings_value"]))
        self.assertEqual((sim.get_active()["sim"], sim.get_active()["market"]), (a, "EG"))
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM sim_ledger WHERE profile_id=? AND kind='initial'", (a,)), 1)

    def test_migration_from_single_simulation_keeps_orders_history_and_plans(self):
        con = db.conn()
        t = "2026-11-29T11:00:00Z"
        con.execute("INSERT INTO sim_profile(id,name,created_at,settings,is_test) VALUES('local','Local simulation',?,?,1)", (t, sim.DEFAULT_SETTINGS_JSON))
        con.execute("UPDATE sim_profile SET markets=NULL, status='active' WHERE id='local'")
        for ccy, amt in (("EGP", "100000.00"), ("USD", "5000.00")):
            con.execute("INSERT INTO sim_wallet(profile_id,currency,cash,reserved,created_at) VALUES('local',?,?, '0', ?)", (ccy, amt, t))
            con.execute("INSERT INTO sim_ledger(profile_id,currency,kind,amount,balance_after,occurrence_id,effective_date,at,note) VALUES('local',?, 'initial', ?, ?, ?, ?, ?, 'Starting virtual balance')",
                        (ccy, amt, amt, f"local:initial:{ccy}", t[:10], t))
            con.execute("INSERT INTO sim_contrib(profile_id,currency,amount,day,start_date,enabled,updated_at) VALUES('local',?, ?, 1, '2026-01-01', ?, ?)",
                        (ccy, "700.00" if ccy == "EGP" else "0", 1 if ccy == "EGP" else 0, t))
        con.execute("UPDATE sim_wallet SET reserved='1001.00' WHERE currency='EGP'")
        self.quote(EG, 10.0, -5)
        con.execute("""INSERT INTO sim_order(id,profile_id,client_key,listing_id,side,qty,type,limit_price,tif,status,currency,reserved_cash,created_at,updated_at)
                       VALUES('Ov1','local','k',?, 'buy','100','limit','10','gtc','pending','EGP','1001.00',?,?)""", (EG, sim.now_iso(), sim.now_iso()))
        con.execute("UPDATE sim_order SET market=NULL WHERE id='Ov1'")
        con.execute("UPDATE sim_ledger SET market=NULL WHERE profile_id='local'")
        con.execute("INSERT INTO sim_snapshot(profile_id,at,reason,data) VALUES('local',?, 'account created', ?)", (t, json.dumps({"EGP": {"cash": "100000.00", "holdings": "0", "contributed": "100000.00", "unpriced": 0}})))
        con.commit()
        for _ in range(2):
            sim.migrate(con)
            con.commit()
        p = sim.sim("local")
        self.assertEqual((p["name"], p["status"], p["markets"], p["started_at"]), ("My first simulation", "active", ["EG", "US"], t))
        self.assertEqual(self.wallet("local", "EG"), (D("100000.00"), D("1001.00")))
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM sim_ledger WHERE profile_id='local' AND kind='initial'"), 2)
        self.assertEqual(db.scalar("SELECT market FROM sim_order WHERE id='Ov1'"), "EG")
        self.assertEqual(len(sim.history("local")["points"]), 1)
        self.quote(EG, 9.5, 1)
        sim.evaluate()
        self.assertEqual(db.scalar("SELECT status FROM sim_order WHERE id='Ov1'"), "filled")
        self.assertEqual(self.wallet("local", "EG"), (D("100000.00") - D("950.00") - D("0.95"), D(0)))
        sim.apply_contributions(today=date(2026, 3, 2))
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM sim_ledger WHERE profile_id='local' AND kind='contribution'"), 3)


if __name__ == "__main__":
    unittest.main()
