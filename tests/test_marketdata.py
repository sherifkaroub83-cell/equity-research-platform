"""Gold, FX, IPO status, UAE directory and the extraction safety switch - offline tests on a temporary database.
Run:  python -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from unittest import mock
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import db, extract, ipos, jobs, marketdata, uae   # noqa: E402

ISAGHA = """<span data-testid="board-status"> آخر تحديث 27 نوفمبر 10:14 م </span>
<table><tbody data-testid="board-gold"><tr><td colspan=4>ذهب</td></tr>
<tr data-testid="board-row" data-unit="24"><td>عيار 24</td><td data-testid="board-buy"><span>6571.5</span></td><td data-testid="board-sell"><span>6640</span></td><td><span data-testid="board-change">+0.2%</span></td></tr>
<tr data-testid="board-row" data-unit="21"><td>عيار 21</td><td data-testid="board-buy"><span>5,750</span></td><td data-testid="board-sell"><span>5,810</span></td><td></td></tr>
</tbody></table>"""
CBE = "<p>Last Updated: 26 Nov 2026</p><p>Rates for Date: 26/11/2026</p><table><tr><td>US Dollar</td><td>54.7709</td><td>54.9097</td></tr></table>"


class TempDB(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._path = db.DB_PATH
        db.DB_PATH = os.path.join(tempfile.mkdtemp(), "md-test.db")
        db._local.con = None
        db.init()
        con = db.conn()
        for m in (("EG", "Egypt", "EGP", "Africa/Cairo"), ("AE", "UAE", "AED", "Asia/Dubai")):
            con.execute("INSERT OR IGNORE INTO market(code,name,currency,timezone) VALUES(?,?,?,?)", m)
        for e in (("EG-EGX", "EG", "EGX"), ("AE-ADX", "AE", "ADX"), ("AE-DFM", "AE", "DFM")):
            con.execute("INSERT OR IGNORE INTO exchange(code,market,name,short) VALUES(?,?,?,?)", (e[0], e[1], e[2], e[2]))
        t = db.now_iso()
        for iid, mk, name in (("EG-ORAS", "EG", "Orascom Construction PLC"), ("AE-EMAAR", "AE", "Emaar Properties PJSC")):
            con.execute("INSERT INTO issuer(id,market,name,kind,created_at,updated_at) VALUES(?,?,?,'operating',?,?)", (iid, mk, name, t, t))
        for iid, ex, tk, cur, prim in (("EG-ORAS", "EG-EGX", "ORAS", "EGP", 1), ("EG-ORAS", "AE-ADX", "ORAS", "AED", 0), ("AE-EMAAR", "AE-DFM", "EMAAR", "AED", 1)):
            con.execute("INSERT INTO listing(issuer_id,exchange_code,ticker,name,currency,roster_key,first_seen,last_seen,is_primary) VALUES(?,?,?,?,?,?,?,?,?)",
                        (iid, ex, tk, tk, cur, f"{ex}:{tk}", t, t, prim))
        con.commit()

    @classmethod
    def tearDownClass(cls):
        db._local.con = None
        db.DB_PATH = cls._path


class Parsers(unittest.TestCase):
    def test_isagha_board_and_cairo_time(self):
        p = marketdata.parse_isagha(ISAGHA, now=datetime(2026, 11, 28, 2, 0, tzinfo=ZoneInfo("Africa/Cairo")))
        self.assertEqual(p["karats"][24], {"buy": 6571.5, "sell": 6640.0, "source_change": "+0.2%"})
        self.assertEqual(p["karats"][21]["sell"], 5810.0)
        self.assertEqual(p["obs_time"], "2026-11-27T20:14:00Z")      # 22:14 Cairo (UTC+2)

    def test_isagha_december_board_read_in_january(self):
        p = marketdata.parse_isagha(ISAGHA.replace("نوفمبر", "ديسمبر").replace("27", "31"), now=datetime(2027, 1, 1, 9, 0, tzinfo=ZoneInfo("Africa/Cairo")))
        self.assertTrue(p["obs_time"].startswith("2026-12-31"))

    def test_cbe_official_rate(self):
        self.assertEqual(marketdata.parse_cbe(CBE), {"date": "2026-11-26", "buy": 54.7709, "sell": 54.9097})
        self.assertIsNone(marketdata.parse_cbe("<p>maintenance</p>"))

    def test_djg_unavailable_is_not_a_price(self):
        self.assertEqual(marketdata.parse_djg('<div><span>Gold prices unavailable</span></div><span class="update-dte">Updated 7 minutes ago</span>')["karats"], {})
        d = marketdata.parse_djg("<div>24K 512.75 AED</div><div>22K 474.75 AED</div>")
        self.assertEqual(d["karats"], {24: {"value": 512.75}, 22: {"value": 474.75}})

    def test_edahab(self):
        e = marketdata.parse_edahab("<p>الذهب عيار 21: بيع: 5804 جنيه شراء: 5784 جنيه</p>")
        self.assertEqual(e["karats"][21], {"sell": 5804.0, "buy": 5784.0})

    def test_calculated_value_uses_troy_ounce_and_purity(self):
        self.assertAlmostEqual(marketdata.calc_per_gram(3650.0, 3.6725, 22), 3650 / 31.1034768 * 22 / 24 * 3.6725, places=9)
        self.assertAlmostEqual(marketdata.calc_per_gram(3110.34768, 1.0, 24), 100.0, places=9)


class GoldFxViews(TempDB):
    def ins(self, **k):
        row = {"market": "EG", "provider": "isagha", "basis": "dealer-quote", "karat": 21, "currency": "EGP", "buy": None, "sell": None, "value": None, "obs_time": None,
               "retrieved_at": db.now_iso(), "inputs": None}
        row.update(k)
        con = db.conn()
        con.execute(f"INSERT INTO gold_obs({','.join(row)}) VALUES({','.join('?' * len(row))})", list(row.values()))
        con.commit()

    def test_change_compares_like_with_like_only(self):
        now = datetime.utcnow()
        iso = lambda h: (now.replace(microsecond=0) - __import__("datetime").timedelta(hours=h)).isoformat() + "Z"
        self.ins(sell=5700, buy=5650, obs_time=iso(26))
        self.ins(basis="calculated", provider="calc", value=5000, obs_time=iso(25))   # different basis: must not be the reference
        self.ins(sell=5810, buy=5750, obs_time=iso(1))
        v = marketdata.gold_view("EG")["karats"][21]
        self.assertEqual(v["best"]["basis"], "dealer-quote")
        self.assertAlmostEqual(v["best"]["change"]["pct"], (5810 / 5700 - 1) * 100, places=3)

    def test_stale_local_quote_falls_back_to_calculated(self):
        old = "2020-01-01T00:00:00Z"
        self.ins(karat=18, sell=4000, buy=3950, obs_time=old)
        self.ins(karat=18, basis="calculated", provider="calc", value=4100, obs_time=db.now_iso())
        v = marketdata.gold_view("EG")["karats"][18]
        self.assertEqual(v["best"]["basis"], "calculated")
        self.assertEqual({o["basis"] for o in v["all"]}, {"dealer-quote", "calculated"})   # last local observation still shown

    def test_fx_direction_and_us_base(self):
        con = db.conn()
        con.execute("INSERT INTO fx_obs(quote,provider,rate_type,buy,sell,mid,obs_time,retrieved_at) VALUES('EGP','cbe','official-buy-sell',54.7709,54.9097,54.8403,'2026-11-26',?)", (db.now_iso(),))
        con.commit()
        f = marketdata.fx_view("EG")
        self.assertEqual(f["direction"], "1 USD = x EGP")
        self.assertEqual(f["rates"][0]["mid"], 54.8403)
        us = marketdata.fx_view("US")
        self.assertTrue(us["is_base"])
        self.assertEqual([o["quote"] for o in us["others"]], ["EGP", "SAR", "AED"])


class IpoStatus(unittest.TestCase):
    def at(self, s, h=12, m=0):
        y, mo, d = map(int, s.split("-"))
        return datetime(y, mo, d, h, m, tzinfo=ZoneInfo("Africa/Cairo"))

    def test_statuses(self):
        o = {"market": "EG", "sub_open": "2026-11-24", "sub_close": "2026-11-30", "listing_date": "2026-12-03"}
        self.assertEqual(ipos.status_of(o, self.at("2026-11-23")), "upcoming")
        self.assertEqual(ipos.status_of(o, self.at("2026-11-24")), "open")
        self.assertEqual(ipos.status_of(o, self.at("2026-11-30", 23, 59)), "open")      # date only: open all day
        self.assertEqual(ipos.status_of(o, self.at("2026-12-01")), "pricing")
        self.assertEqual(ipos.status_of(o, self.at("2026-12-03")), "listed")
        self.assertEqual(ipos.status_of(o, self.at("2027-06-01")), "older")

    def test_published_cutoff_time(self):
        o = {"market": "EG", "sub_open": "2026-11-24", "sub_close": "2026-11-30", "sub_close_time": "13:00"}
        self.assertEqual(ipos.status_of(o, self.at("2026-11-30", 12, 59)), "open")
        self.assertEqual(ipos.status_of(o, self.at("2026-11-30", 13, 1)), "pricing")

    def test_tentative_month_and_explicit_states(self):
        self.assertEqual(ipos.status_of({"market": "EG", "listing_date": "2026-12"}, self.at("2026-11-28")), "upcoming")
        self.assertEqual(ipos.status_of({"market": "EG", "state": "postponed", "sub_open": "2026-11-24", "sub_close": "2026-11-30"}, self.at("2026-11-25")), "postponed")

    def test_register_is_valid_and_has_no_rights_issues(self):
        reg = ipos.register()
        for o in reg["offerings"]:
            self.assertIn(o["market"], ("EG", "SA", "AE"))
            self.assertTrue(o["sources"], o["id"])
            self.assertNotRegex(o["name"].lower(), "rights")
        self.assertTrue(any("rights issue" in e["reason"] for e in reg["excluded"]))

    def test_us_kind(self):
        self.assertEqual(ipos._us_kind("Kartoon Studios Acquisition Corp"), "SPAC IPO")
        self.assertEqual(ipos._us_kind("Anthropic, PBC"), "IPO")


class UaeDirectory(TempDB):
    def test_adx_import_keeps_cross_listing_and_counts_once(self):
        rows = [{"ticker": "ORAS", "name": "Orascom Construction PLC"}, {"ticker": "IHC", "name": "International Holding Company PJSC"},
                {"ticker": "EMAAR", "name": "Emaar Properties P.J.S.C."}]
        rep = uae.import_adx(rows)
        self.assertEqual(rep["already_listed"], 1)                       # Orascom's ADX listing existed
        self.assertEqual(rep["added_issuers"], 1)                        # IHC
        self.assertEqual(len(rep["linked_existing_issuer"]), 1)          # Emaar: DFM issuer gets a second listing
        from app import server
        n = lambda **k: db.scalar(f"SELECT COUNT(DISTINCT i.id) FROM issuer i JOIN listing l ON l.issuer_id=i.id WHERE {server.dir_where(**k)[0]}", server.dir_where(**k)[1])
        self.assertEqual(n(market="AE", exchange="AE-ADX"), 3)           # ORAS (cross-listed), IHC, EMAAR
        self.assertEqual(n(market="AE", exchange="AE-DFM"), 1)
        self.assertEqual(n(market="AE"), 3)                              # All UAE: Emaar once
        self.assertEqual(n(market="EG"), 1)
        self.assertEqual(extract.primary_listing("AE-EMAAR")["exchange_code"], "AE-DFM")   # financials stay on the first listing
        rep2 = uae.import_adx(rows)
        self.assertEqual(rep2["already_listed"], 3)                      # re-run adds nothing


class ExtractionSwitch(TempDB):
    def test_disabled_instance_refuses_runs_and_starts_no_workers(self):
        with mock.patch.dict(os.environ, {"ERP_EXTRACTION_DISABLED": "1"}):
            with self.assertRaises(db.ExtractionDisabled):
                extract.create_company_run("EG-ORAS")
            with mock.patch("threading.Thread") as th:
                jobs._ensure_manager("J-test")
                th.assert_not_called()


if __name__ == "__main__":
    unittest.main()
