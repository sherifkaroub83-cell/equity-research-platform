"""Company-list reconciliation and search - offline tests on a temporary database (sources are stubbed).
Run:  python -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import db, rosters   # noqa: E402


def row(**k):
    base = dict(source="x", exchange="EG-EGX", segment=None, key=None, ticker=None, isin=None, name=None, name_ar=None, instrument="equity", status="active", sector=None, url="u", stamp="s")
    base.update(k)
    base["key"] = base["key"] or base["isin"] or base["ticker"]
    return rosters.Row(**base)


class Classification(unittest.TestCase):
    def test_us_instruments(self):
        c = rosters.classify_us
        self.assertEqual(c("MPLX LP Common Units Representing Limited Partner Interests"), "equity")
        self.assertEqual(c("Alphabet Inc. - Class A Common Stock"), "equity-class")
        self.assertEqual(c("Taiwan Semiconductor - American Depositary Shares"), "depositary-receipt")
        self.assertEqual(c("Foo Acquisition Corp - Units"), "unit")
        self.assertEqual(c("Foo Corp - Warrants"), "warrant")
        self.assertEqual(c("Bar Bank Depositary Shares each representing 1/1000th interest in a share of Series A Preferred"), "preferred")
        self.assertEqual(c("GraniteShares Gold Trust Shares of Beneficial Interest"), "fund")
        self.assertEqual(c("Anything", etf=True), "etf")

    def test_names(self):
        self.assertEqual(rosters.classify_name("Riyad Bank 6.5% Perpetual Additional Tier 1 Sukuk"), "debt")
        self.assertEqual(rosters.classify_name("Al Rajhi REIT Fund"), "fund")
        self.assertEqual(rosters.classify_name("QALA For Financial Investments - Preferred Shares"), "preferred")
        self.assertEqual(rosters.classify_name("Memphis Pharmaceuticals"), "equity")


class Reconcile(unittest.TestCase):
    def setUp(self):
        self._path = db.DB_PATH
        db.DB_PATH = os.path.join(tempfile.mkdtemp(), "roster-test.db")
        db._local.con = None
        db.init()
        con = db.conn()
        t = db.now_iso()
        con.execute("INSERT OR IGNORE INTO market(code,name,currency,timezone) VALUES('EG','Egypt','EGP','Africa/Cairo')")
        for iid, isin, tk, name in (("EG-EGS38351C010", "EGS38351C010", None, "Memphis Pharmaceuticals"), ("EG-EGS69111C011", "EGS69111C011", None, "T M G Holding")):
            con.execute("INSERT INTO issuer(id,market,name,kind,created_at,updated_at) VALUES(?,?,?,'operating',?,?)", (iid, "EG", name, t, t))
            con.execute("INSERT INTO listing(issuer_id,exchange_code,ticker,isin,name,sec_type,currency,roster_key,first_seen,last_seen,is_primary) VALUES(?,?,?,?,?,'Ordinary shares','EGP',?,?,?,1)",
                        (iid, "EG-EGX", tk, isin, name, "EG:EGX:" + isin, t, "2026-01-01T00:00:00Z"))
        con.commit()

    def tearDown(self):
        db._local.con = None
        db.DB_PATH = self._path

    def run_with(self, sources, verified=(), profile=None):
        src = {"EG": [(n, (lambda rs=rs: rs) if not isinstance(rs, Exception) else (lambda e=rs: (_ for _ in ()).throw(e)), k) for n, rs, k in sources]}
        prov = mock.MagicMock()
        prov.get.return_value.profile.side_effect = profile or (lambda l: {})
        prov.get.return_value.quote.side_effect = Exception("no quote")
        with mock.patch.object(rosters, "SOURCES", src), mock.patch.object(rosters, "_verified", lambda: list(verified)), mock.patch("app.providers.get", prov.get):
            return rosters.reconcile("EG", "test")

    def test_failed_official_source_changes_nothing(self):
        r = self.run_with([("egx-page", FileNotFoundError("no file"), "official")])
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM listing WHERE status='listed'"), 2)
        self.assertEqual(r["missing"], {})                                   # not reported as missing either
        self.assertTrue(any("not read" in n for n in r["notes"]))

    def test_single_third_party_row_is_not_added(self):
        r = self.run_with([("egx-page", [row(source="egx-page", isin="EGS38351C010", name="Memphis Pharmaceuticals")], "official"),
                           ("twelvedata", [row(source="twelvedata", isin="EGS3C251C013", name="Ezz Steel")], "third-party")])
        self.assertIsNone(db.scalar("SELECT 1 FROM listing WHERE isin='EGS3C251C013'"))
        self.assertEqual(r["unmatched"][0]["isin"], "EGS3C251C013")
        self.assertIn("EG-EGX", r["missing"])                                # TMG not on this (stub) official list: reported, kept
        self.assertEqual(db.scalar("SELECT status FROM listing WHERE isin='EGS69111C011'"), "listed")

    def test_ticker_only_row_links_by_isin_instead_of_duplicating(self):
        r = self.run_with([("egx-page", [row(source="egx-page", isin="EGS38351C010", name="Memphis Pharmaceuticals"), row(source="egx-page", isin="EGS69111C011", name="T M G Holding")], "official"),
                           ("stockanalysis", [row(source="stockanalysis", ticker="TMGH", name="Talaat Moustafa Group Holding")], "third-party")],
                          profile=lambda l: {"isin": "EGS69111C011"})
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM issuer"), 2)                                  # no duplicate company
        self.assertEqual(db.scalar("SELECT ticker FROM listing WHERE isin='EGS69111C011'"), "TMGH")   # ticker set, ISIN-verified
        self.assertEqual(r["added"], [])

    def test_verified_identity_adds_sme_company_with_aliases(self):
        v = {"market": "EG", "exchange": "EG-EGX", "isin": "EGS74801C019", "ticker": "VERT", "name": "Vertika for Industry & Trade", "name_ar": "فرتيكا للصناعة والتجارة",
             "segment": "SMEs market (Nile)", "aliases": [{"alias": "فرتيكا للصناعة والتجارة", "lang": "ar"}], "sources": [{"url": "u"}], "checked": "2026-11-28"}
        self.run_with([("egx-page", [row(source="egx-page", isin="EGS38351C010", name="Memphis Pharmaceuticals"), row(source="egx-page", isin="EGS69111C011", name="T M G Holding")], "official"),
                       ("twelvedata", [row(source="twelvedata", isin="EGS74801C019", name="Vertika Inc.")], "third-party")], verified=[v])
        x = db.row("SELECT * FROM listing WHERE isin='EGS74801C019'")
        self.assertEqual((x["ticker"], x["segment"], x["is_primary"]), ("VERT", "SMEs market (Nile)", 1))
        from app import server
        self.assertEqual([c["isin"] for c in server.search_companies("فيرتيكا")], [])                 # spelling not recorded: no false hit
        self.assertEqual(server.search_companies("فرتيكا")[0]["isin"], "EGS74801C019")
        self.assertEqual(server.search_companies("VERT")[0]["isin"], "EGS74801C019")

    def test_inactive_only_on_the_sources_word(self):
        self.run_with([("egx-page", [row(source="egx-page", isin="EGS38351C010", name="Memphis Pharmaceuticals", status="inactive"),
                                     row(source="egx-page", isin="EGS69111C011", name="T M G Holding")], "official")])
        x = db.row("SELECT status, status_note FROM listing WHERE isin='EGS38351C010'")
        self.assertEqual(x["status"], "inactive")
        self.assertIn("does not say which", x["status_note"])


class Primaries(unittest.TestCase):
    def test_class_only_issuer_becomes_visible(self):
        path = db.DB_PATH
        db.DB_PATH = os.path.join(tempfile.mkdtemp(), "prim.db")
        db._local.con = None
        try:
            db.init()
            con = db.conn()
            t = db.now_iso()
            con.execute("INSERT OR IGNORE INTO market(code,name,currency,timezone) VALUES('US','USA','USD','America/New_York')")
            con.execute("INSERT INTO issuer(id,market,name,kind,created_at,updated_at) VALUES('US-1','US','Alphabet Inc.','operating',?,?)", (t, t))
            for tk, cls in (("GOOGL", "Class A shares"), ("GOOG", "Class C shares")):
                con.execute("INSERT INTO listing(issuer_id,exchange_code,ticker,name,sec_type,currency,roster_key,is_primary) VALUES('US-1','US-NASDAQ',?,?,?,'USD',?,0)", (tk, tk, cls, tk))
            self.assertEqual(rosters.fix_primaries(con, "US"), 1)
            self.assertEqual(db.scalar("SELECT ticker FROM listing WHERE is_primary=1"), "GOOGL")
            from app import server
            self.assertEqual(server.search_companies("GOOG")[0]["ticker"], "GOOGL")   # the other class's ticker finds the company
        finally:
            db._local.con = None
            db.DB_PATH = path


class SearchNormalisation(unittest.TestCase):
    def test_arabic_variants_fold(self):
        n = db.norm_search
        self.assertEqual(n("ممفيس للأدوية"), n("ممفيس للادويه"))
        self.assertEqual(n("الإمارات"), n("الامارات"))
        self.assertIn(" memphis ", n("Memphis Pharmaceuticals & Chemical"))


if __name__ == "__main__":
    unittest.main()
