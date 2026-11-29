"""Regression tests for defects found while fixing Orascom Construction PLC (27 Nov 2026).

Run:  python -m unittest discover -s tests -v      (from the project folder)
No network access is needed. The Orascom 9M 2026 statements PDF is used when present
(docs/evidence/2026-11-27d/docs/orascom-9M-2026.pdf, local only); those tests are skipped otherwise.
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import statements as S                      # noqa: E402
from app.stmt_rules import assess, identities, _decimals  # noqa: E402
from app import discovery, identity, research        # noqa: E402

ORASCOM_PDF = os.path.join(ROOT, "docs", "evidence", "2026-11-27d", "docs", "orascom-9M-2026.pdf")


class UnitDetection(unittest.TestCase):
    """'$ millions' was read as scale 1 / no currency, so USD-millions statements would be stored 1,000,000x too small."""

    def test_currency_and_scale_phrasings(self):
        cases = {
            "$ millions Note": (1_000_000, "USD"),
            "(In thousands of Egyptian Pounds)": (1000, "EGP"),
            "USD '000": (1000, "USD"),
            "AED million": (1_000_000, "AED"),
            "in millions of US dollars": (1_000_000, "USD"),
            "All amounts in EGP mn": (1_000_000, "EGP"),
            "بالألف جنيه مصري": (1000, "EGP"),
            "SAR thousands": (1000, "SAR"),
        }
        for text, want in cases.items():
            self.assertEqual(S.scale_currency(text), want, text)

    def test_body_text_never_sets_a_scale(self):
        for text in ("for the nine months ended 30 September 2026", "Total equity and liabilities", "sales 2026"):
            self.assertEqual(S.scale_currency(text)[0], 1, text)

    def test_unit_phrase_currency_wins_over_line_items(self):
        # an EGP statement that mentions a dollar loan is still EGP; the unit phrase decides
        self.assertEqual(S.scale_currency("EGP 000  Loans in USD  Total"), (1000, "EGP"))


class ColumnDates(unittest.TestCase):
    """'December 2025' was read as 20 December 2025 (year digits taken as the day), mis-dating Telecom Egypt's FY2025 column."""

    def test_month_year_has_no_day(self):
        self.assertIsNone(S.month_day("December 2025"))
        self.assertEqual(S.month_day("December 31"), (12, 31))
        self.assertEqual(S.month_day("ended 30 June"), (6, 30))
        self.assertEqual(S.month_day("For the year ended December 31, 2025"), (12, 31))

    def test_single_column_period_heading_is_the_columns_own(self):
        """A wide 'The nine months ended September 30, 2026' over one column repeated the title's date and was refused
        (Abu Qir 9M 2026: current-year columns unverified while the 2025 comparatives passed)."""
        unit = 1.0
        toks = lambda y, items: [{"t": t, "x0": x0, "x1": x1, "y": y, "y1": y + 8, "h": 8} for t, x0, x1 in items]
        page = {"page": 1, "w": 600, "h": 800, "ocr": False, "chars": 1000, "tokens":
                toks(40, [("Statement of income for the nine months ended September 30, 2026", 60, 420)]) +
                toks(70, [("The nine months ended", 300, 390), ("The nine months ended", 430, 520)]) +
                toks(80, [("September 30, 2026", 305, 385), ("September 30, 2025", 435, 515)]) +
                toks(110, [("Revenue", 40, 80), ("31,488,074,740", 320, 385), ("16,577,957,854", 450, 515)]) +
                toks(125, [("Gross profit", 40, 95), ("15,401,183,891", 320, 385), ("7,860,512,705", 450, 515)]) +
                toks(140, [("Net profit for the period", 40, 140), ("12,969,606,637", 320, 385), ("6,395,982,775", 450, 515)])}
        st = S.parse_page(page, "income", "Statement of income for the nine months ended September 30, 2026")
        self.assertIsNotNone(st)
        self.assertEqual([(c["period_end"], c["months"], c["verified"]) for c in st["columns"]],
                         [("2026-09-30", 9, True), ("2025-09-30", 9, True)])


class IdentityTolerance(unittest.TestCase):
    """Tolerance of 3 printed units was 3.0 for '$ millions' statements printed with one decimal (a $3m slack)."""

    def _bs(self, assets, liab, equity, tle, raw_dec=True):
        f = (lambda v: f"{v:,.1f}") if raw_dec else (lambda v: f"{v:,.0f}")
        rows = [{"label": l, "metric": m, "vals": {0: (v, f(v))}} for l, m, v in
                (("Total assets", "assets", assets), ("Total liabilities", "liabilities", liab), ("Total equity", "equity", equity),
                 ("Total equity and liabilities", "totalLiabEquity", tle))]
        return {"kind": "balance", "rows": rows, "columns": [{"period_end": "2026-09-30"}]}

    def test_decimals_detected(self):
        self.assertEqual(_decimals(self._bs(5585.1, 4467.0, 1118.1, 5585.1), 0), 1)
        self.assertEqual(_decimals(self._bs(5585, 4467, 1118, 5585, raw_dec=False), 0), 0)

    def test_one_decimal_statement_balances(self):
        ids = identities(self._bs(5585.1, 4467.0, 1118.1, 5585.1), 0)
        self.assertTrue(all(ok for _, ok, _, _ in ids))

    def test_two_million_error_is_caught_at_one_decimal(self):
        ids = dict((n, ok) for n, ok, _, _ in identities(self._bs(5585.1, 4467.0, 1118.1, 5587.1), 0))
        self.assertFalse(ids["assets = equity and liabilities"])

    def test_whole_number_statement_keeps_rounding_allowance(self):
        ids = identities(self._bs(1_000_002, 600_000, 400_000, 1_000_000, raw_dec=False), 0)
        self.assertTrue(dict((n, ok) for n, ok, _, _ in ids)["assets = equity and liabilities"])


class DocumentClassification(unittest.TestCase):
    """A '2026' page heading overrode file names such as 'Q4-Dec-25' and dated FY2025 statements as FY2026 (not yet ended)."""

    def test_file_name_period_outranks_page_heading(self):
        c = discovery.classify("Financial Statements 2026", "https://x.com/wp-content/uploads/2026/04/Co-Q4-Dec-25-Consolidated-En-FSs-Issued.pdf")
        self.assertEqual((c["kind"], c["period_end"], c["consolidated"]), ("statements", "2025-12-31", True))

    def test_earnings_release_named_in_file_is_not_statements(self):
        c = discovery.classify("Financial Statements 2026", "https://x.com/uploads/2026/05/Co-4Q25-Earnings-Release.pdf")
        self.assertEqual((c["kind"], c["period_end"]), ("earnings-release", "2025-12-31"))

    def test_misspelt_separate_is_standalone(self):
        self.assertIs(discovery.classify("", "https://x.com/Co-Q1-Mar-24-Separete-EN-FSs.pdf")["consolidated"], False)


class IssuerListingFacts(unittest.TestCase):
    """The resolver only trusted the provider's /company/ page (HTTP 404 for ORAS) and never read the issuer's own listing table."""

    HTML = """<dl><div class="item"><dt>ADX ISIN Code</dt><dd>AEE01702O253</dd></div><div><dt>ADX Currency</dt><dd>AED</dd></div>
              <div><dt>ADX Ticker</dt><dd>ORAS</dd></div><div><dt>EGX ISIN Code</dt><dd>EGS95001C011</dd></div>
              <div><dt>EGX Currency</dt><dd>EGP</dd></div><div><dt>EGX Ticker</dt><dd>ORAS</dd></div></dl>"""

    def test_listing_facts_per_exchange(self):
        f = identity.listings_on_page(self.HTML, "https://issuer.example/investors/")
        self.assertEqual((f["EG-EGX"]["isin"], f["EG-EGX"]["ticker"], f["EG-EGX"]["currency"]), ("EGS95001C011", "ORAS", "EGP"))
        self.assertEqual((f["AE-ADX"]["isin"], f["AE-ADX"]["currency"]), ("AEE01702O253", "AED"))
        self.assertIn("EGX ISIN Code", f["EG-EGX"]["quote"])

    def test_single_listing_colon_layout(self):
        f = identity.listings_on_page("<p>ISIN: EGS30901C010</p><p>Ticker: JUFO</p>", "https://x/")
        self.assertEqual((f["_"]["isin"], f["_"]["ticker"]), ("EGS30901C010", "JUFO"))


class PressAmounts(unittest.TestCase):
    """Press amounts were assumed to be EGP; '$102.7 million' was compared with EGP statements."""

    def test_currency_is_captured(self):
        got = {p[2]: p[4] for p in research._amounts("Q3 profit attributable $102.7 million; backlog of US$11.6 billion; EGP 2.03 billion")}
        self.assertEqual(got, {"102.7 million USD": "USD", "11.6 billion USD": "USD", "2.03 billion EGP": "EGP"})

    def test_period_label_is_not_an_amount(self):
        self.assertEqual([p[2] for p in research._amounts("revenue of USD 4.78 bn in 9M 2026")], ["4.78 bn USD"])

    def _parse(self, sent):
        from app.textnorm import ar_norm, digits
        cm = research.COMPARE_WORD.search(ar_norm(digits(sent)))
        return [(a[2], research._metric(sent, a[3]), "prior" if cm and a[3] > cm.start() else "current") for a in research._amounts(sent)]

    def test_up_x_percent_from_marks_the_prior_period(self):
        """'up 95.9 per cent from US$111.3 million' was filed as the current period and overwrote US$218 million."""
        got = self._parse("Orascom Construction has reported net profit attributable to owners of US$218 million for the first nine months "
                          "of 2026, up 95.9 per cent from US$111.3 million a year earlier.")
        self.assertEqual(got, [("218 million USD", "npOwners", "current"), ("111.3 million USD", "npOwners", "prior")])

    def test_awards_are_not_revenue(self):
        got = self._parse("Orascom Construction reported revenue up 39.5 per cent and new awards of US$7.1 billion in 9M 2026")
        self.assertEqual(got, [("7.1 billion USD", None, "current")])

    def test_existing_egp_phrasings_unchanged(self):
        self.assertEqual(self._parse("Juhayna net profit reached EGP 2.03 billion in 9M 2026 compared with EGP 1.5 billion"),
                         [("2.03 billion EGP", "npOwners", "current"), ("1.5 billion EGP", "npOwners", "prior")])
        self.assertEqual(self._parse("حققت جهينة صافي ربح 2.03 مليار جنيه خلال 9 أشهر 2026 مقابل 1.5 مليار جنيه"),
                         [("2.03 مليار EGP", "npOwners", "current"), ("1.5 مليار EGP", "npOwners", "prior")])


@unittest.skipUnless(os.path.exists(ORASCOM_PDF), "Orascom 9M 2026 PDF not present")
class OrascomStatements(unittest.TestCase):
    """End-to-end on the real document (text-layer statements only, no OCR)."""

    @classmethod
    def setUpClass(cls):
        from app import net
        h = net.sha(open(ORASCOM_PDF, "rb").read())
        cls.res = S.extract_document(ORASCOM_PDF, h, ["Orascom Construction PLC"], max_ocr=0, fye=12)

    def _get(self, kind, metric, col):
        st = self.res["found"][kind][0]
        return next(r["vals"][col][0] for r in st["rows"] if r.get("metric") == metric) * st["scale"]

    def test_units_and_columns(self):
        inc = self.res["found"]["income"][0]
        self.assertEqual((inc["scale"], inc["currency"]), (1_000_000, "USD"))
        self.assertEqual([(c["period_end"], c["months"]) for c in inc["columns"]],
                         [("2026-09-30", 9), ("2026-09-30", 3), ("2025-09-30", 9), ("2025-09-30", 3)])

    def test_note_references_are_not_values(self):
        self.assertAlmostEqual(self._get("income", "revenue", 0), 4_782_200_000)        # 'Revenue (25) 4,782.2'
        self.assertAlmostEqual(self._get("income", "npOwners", 1), 102_700_000)

    def test_small_decimal_rows_kept_and_cash_flow_balances(self):
        """Rows below 100 (e.g. FX adjustment (57.2)) were dropped as note numbers, breaking closing = opening + change."""
        cf = self.res["found"]["cashflow"][0]
        labels = [r["label"] for r in cf["rows"]]
        self.assertIn("Currency translation adjustments", labels)
        self.assertIn("Depreciation", labels)
        self.assertTrue(all(a["ok"] for a in assess(cf).values()))

    def test_income_identities_pass_all_columns(self):
        self.assertTrue(all(a["ok"] for a in assess(self.res["found"]["income"][0]).values()))


class SmallValueStatements(unittest.TestCase):
    """Quarterly statements in '$ millions' have mostly 2-digit decimals ('91.8', '(53.9)'); with a 4-digit minimum the
    page had 5 'amounts' and was not recognised (Orascom Q1 2024/2025/2026 income statements)."""

    def test_small_decimals_count_only_in_value_columns(self):
        W = 600
        self.assertTrue(S.is_amt_at({"t": "91.8", "x0": 530}, W))
        self.assertTrue(S.is_amt_at({"t": "(53.9)", "x0": 470}, W))
        self.assertFalse(S.is_amt_at({"t": "6.1", "x0": 200}, W))       # a decimal note reference on the left
        self.assertTrue(S.is_amt_at({"t": "1,468.4", "x0": 100}, W))
        self.assertFalse(S.is_amt_at({"t": "2026", "x0": 500}, W))


class PeriodWording(unittest.TestCase):
    """'Three-month period' / 'Nine-month' (hyphenated) were not read as period lengths, so DIB's quarter columns took
    the title's nine months and the duplicate-period rule refused them; OCR 'AED'OOO' left a bank balance sheet unscaled."""

    def test_hyphenated_lengths(self):
        for t, m in (("Three-month period ended", 3), ("Nine-month ended 2026", 9), ("six-month period", 6), ("3-month period", 3)):
            self.assertEqual(S.months_in(t), m, t)

    def test_ocr_thousands(self):
        self.assertEqual(S.scale_currency("30 September 2026 AED'OOO"), (1000, "AED"))
        self.assertEqual(S.scale_currency("(AED 000)"), (1000, "AED"))

    def test_fiscal_year_june(self):
        docs = [discovery.classify("Financial statements", u) for u in (
            "https://x/Full-year-F.S-June-2025.pdf", "https://x/Sep-30-2025-FS_English-version.pdf", "https://x/FY-2025-Financial-Statements.pdf")]
        discovery.apply_fiscal_year(docs, 6)
        self.assertEqual([(d["period_end"], d["months"]) for d in docs], [("2025-06-30", 12), ("2025-09-30", 3), ("2025-06-30", 12)])

    def test_publication_date_is_not_a_period_end(self):
        self.assertNotEqual(discovery.classify("", "https://x/Release-14-8-2025.pdf").get("period_end"), "2025-08-14")


class RegisteredTitles(unittest.TestCase):
    """DFM disclosure titles: '3rd QTR' and 'for the year of 2025' were not understood, so FY statements were treated as interim."""

    def test_dfm_titles(self):
        c = discovery.classify("Financial statements for the 3rd QTR of 2026", "https://x/a.pdf")
        self.assertEqual((c["period_end"], c["months"], c["is_annual"]), ("2026-09-30", 9, False))
        c = discovery.classify("Financial statements for the year of 2025", "https://x/a.pdf")
        self.assertEqual((c["period_end"], c["months"], c["is_annual"]), ("2025-12-31", 12, True))


class CoverageRules(unittest.TestCase):
    """One stored liability figure displayed a complete balance sheet."""

    def test_core_lines(self):
        from app.server import STMT_CORE
        self.assertFalse(STMT_CORE["balance"]({"liabilities"}))
        self.assertTrue(STMT_CORE["balance"]({"assets", "liabilities"}))
        self.assertFalse(STMT_CORE["income"]({"revenue"}))
        self.assertTrue(STMT_CORE["income"]({"revenue", "npOwners"}))
        self.assertFalse(STMT_CORE["cashflow"]({"cfo"}))


if __name__ == "__main__":
    unittest.main()
