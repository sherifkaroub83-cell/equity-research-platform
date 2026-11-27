"""SEC EDGAR: filing index (submissions API) and XBRL financial facts (companyfacts API)."""
import json
import os
from datetime import date

from .. import net
from ..db import ROOT
from . import Provider, register

CONCEPTS = {
    "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet", "RevenuesNetOfInterestExpense"],
    "grossProfit": ["GrossProfit"],
    "opProfit": ["OperatingIncomeLoss"],
    "npOwners": ["NetIncomeLoss", "ProfitLoss"],
    "cfo": ["NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
    "assets": ["Assets"],
    "liabilities": ["Liabilities"],
    "equity": ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
    "eps": ["EarningsPerShareDiluted", "EarningsPerShareBasic"],
    "nii": ["InterestIncomeExpenseNet"],
    "deposits": ["Deposits"],
    "loans": ["LoansAndLeasesReceivableNetReportedAmount", "FinancingReceivableExcludingAccruedInterestAfterAllowanceForCreditLoss"],
}
LABEL = {"revenue": "Revenue", "grossProfit": "Gross profit", "opProfit": "Operating income", "npOwners": "Net income attributable to the company",
         "cfo": "Net cash from operating activities", "capex": "Capital expenditure", "assets": "Total assets", "liabilities": "Total liabilities",
         "equity": "Shareholders' equity", "eps": "Diluted EPS", "nii": "Net interest income", "deposits": "Deposits", "loans": "Net loans"}
FORMS = {"10-K", "10-Q", "20-F", "40-F", "10-K/A", "10-Q/A", "20-F/A"}
LIST_FORMS = FORMS | {"8-K", "6-K", "DEF 14A", "S-1", "424B4"}


def ua():
    p = os.path.join(ROOT, "config", "settings.json")
    try:
        with open(p, encoding="utf-8-sig") as f:
            return json.load(f).get("secUserAgent") or "EquityResearchPlatform/1.0"
    except Exception:
        return "EquityResearchPlatform/1.0"


def _months(s, e):
    if not s:
        return None
    a, b = date.fromisoformat(s), date.fromisoformat(e)
    return round(((b - a).days + 1) / 30.44)


@register
class Sec(Provider):
    id = "sec"
    name = "SEC EDGAR (submissions + XBRL company facts)"
    trust = "regulator"
    capabilities = ("filings", "figures", "identity")
    markets = ("US",)
    homepage = "https://www.sec.gov/edgar"
    terms = "Public US regulator data. Requests identify the tool (config/settings.json secUserAgent) and stay under SEC's 10 requests/second guidance."

    def _json(self, url):
        r = net.get(url, ua=ua(), accept="application/json", timeout=60)
        if r.status_code != 200:
            raise net.FetchError(f"SEC HTTP {r.status_code}", r.status_code, url)
        raw, h = net.archive("sec", r.content, "json")
        return r.json(), raw, h

    def submissions(self, cik):
        url = f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json"
        d, raw, h = self._json(url)
        rec = d.get("filings", {}).get("recent", {})
        out = []
        for i, form in enumerate(rec.get("form", [])):
            if form not in LIST_FORMS:
                continue
            acc = rec["accessionNumber"][i]
            doc = rec["primaryDocument"][i]
            base = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/"
            out.append({
                "ext_id": acc, "form": form, "published_at": rec["filingDate"][i], "period_end": rec.get("reportDate", [None] * (i + 1))[i] or None,
                "url": base + doc if doc else base, "index_url": base, "title": f"{form} " + (f"for period ended {rec['reportDate'][i]}" if rec.get("reportDate") and rec["reportDate"][i] else f"filed {rec['filingDate'][i]}"),
                "description": (rec.get("primaryDocDescription") or [""] * (i + 1))[i],
            })
        return {"url": url, "raw": raw, "hash": h, "name": d.get("name"), "tickers": d.get("tickers"), "exchanges": d.get("exchanges"),
                "sic": d.get("sicDescription"), "fye": d.get("fiscalYearEnd"), "website": (d.get("website") or None), "filings": out,
                "addresses": d.get("addresses"), "former": d.get("formerNames")}

    def facts(self, cik, since_year=None):
        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010d}.json"
        d, raw, h = self._json(url)
        since_year = since_year or date.today().year - 6
        g = d.get("facts", {}).get("us-gaap", {})
        dei = d.get("facts", {}).get("dei", {})
        out = []
        for metric, concepts in CONCEPTS.items():
            for concept in concepts:
                c = g.get(concept)
                if not c:
                    continue
                units = c.get("units", {})
                unit = "USD/shares" if metric == "eps" else "USD"
                vals = units.get(unit) or []
                got = False
                for v in vals:
                    if v.get("form") not in FORMS or not v.get("end"):
                        continue
                    if int(v["end"][:4]) < since_year:
                        continue
                    m = _months(v.get("start"), v["end"])
                    if v.get("start") is None:
                        dur = "I"
                    elif m and m >= 11:
                        dur = "FY"
                    elif m and m <= 4:
                        dur = "Q"
                    else:
                        dur = "YTD"
                    out.append({
                        "metric": metric, "label": LABEL[metric], "value": float(v["val"]), "currency": "USD", "scale": 1,
                        "period_start": v.get("start"), "period_end": v["end"], "duration": dur, "months": m,
                        "fiscal_year": v.get("fy"), "fiscal_period": v.get("fp"), "accn": v["accn"], "form": v["form"],
                        "published_at": v.get("filed"), "concept": f"us-gaap:{concept}", "frame": v.get("frame"),
                        "table_ref": f"XBRL fact us-gaap:{concept} ({unit}) - period {v.get('start') or ''}{' to ' if v.get('start') else ''}{v['end']} - {v['form']} accession {v['accn']}",
                    })
                    got = True
                if got:
                    break  # first concept with data wins for this metric
        # a fact is a comparative when its filing reports a later period (prior-year columns)
        latest = {}
        for x in out:
            latest[x["accn"]] = max(latest.get(x["accn"], ""), x["period_end"])
        for x in out:
            x["comparative"] = 1 if x["period_end"] < latest[x["accn"]] else 0
        shares = []
        so = dei.get("EntityCommonStockSharesOutstanding", {}).get("units", {}).get("shares", [])
        for v in so:
            shares.append({"d": v["end"], "value": v["val"], "accn": v["accn"], "form": v.get("form"), "filed": v.get("filed")})
        return {"url": url, "raw": raw, "hash": h, "facts": out, "shares": shares, "entity": d.get("entityName")}
