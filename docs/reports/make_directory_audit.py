"""Write docs/reports/directory-audit-<date>.md and .csv from the before-counts and the reconciliation runs.
Usage: python docs/reports/make_directory_audit.py  (run from the project folder after the reconciliation runs)"""
import csv
import json
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
DATE = "2026-11-28"
before = json.load(open(os.path.join(HERE, f"directory-before-{DATE}.json"), encoding="utf-8"))
runs = json.load(open(os.path.join(HERE, "directory-audit-runs.json"), encoding="utf-8"))
db = sqlite3.connect(os.path.join(ROOT, "data", "research.db"))
q = lambda sql, a=(): db.execute(sql, a).fetchall()

after = {r[0]: dict(zip(["listings", "primary", "visible_issuers", "issuers", "no_ticker", "with_arabic"], r[1:])) for r in q(
    """SELECT l.exchange_code, COUNT(*), SUM(l.is_primary=1),
       COUNT(DISTINCT CASE WHEN (l.is_primary=1 OR i.market<>substr(l.exchange_code,1,2)) THEN l.issuer_id END), COUNT(DISTINCT l.issuer_id),
       SUM(l.ticker IS NULL), SUM(l.name_ar IS NOT NULL OR i.name_ar IS NOT NULL) FROM listing l JOIN issuer i ON i.id=l.issuer_id GROUP BY 1""")}
segs = q("""SELECT l.exchange_code, COALESCE(l.segment,'(not stated)'), COUNT(DISTINCT l.issuer_id) FROM listing l JOIN issuer i ON i.id=l.issuer_id
            WHERE (l.is_primary=1 OR i.market<>substr(l.exchange_code,1,2)) GROUP BY 1,2 ORDER BY 1,3 DESC""")


def inst(ex, source):
    return dict(q("SELECT instrument, COUNT(DISTINCT source_key) FROM roster_entry WHERE exchange_code=? AND source=? GROUP BY 1", (ex, source)))


def src_of(m, name):
    for s in runs.get(m, {}).get("sources", []):
        if s["source"] == name:
            return s
    return {}


EXP = {  # exchange -> (official source, definition)
    "EG-EGX": ("egx-page", "equity rows (ordinary shares, USD lines, preferred line) on the official EGX listed-stocks page"),
    "SA-MAIN": ("saudi-exchange", "Main Market equities on the official Saudi Exchange securities list"),
    "SA-NOMU": ("saudi-exchange", "Nomu equities on the official Saudi Exchange securities list"),
    "AE-DFM": ("dfm", "active DFM equities in DFM's official directory (inactive and rights symbols excluded)"),
    "AE-NASDAQDUBAI": ("dfm", "active Nasdaq Dubai equities in DFM's official directory"),
    "AE-ADX": (None, "no official list available"),
}
EXP["US-TXSE"] = ("sec-txse", "companies whose registrant venue is TXSE in SEC's file and which traded in the last 30 days (the NasdaqTrader directory has no TXSE venue)")
for ex in ("US-NASDAQ", "US-NYSE", "US-NYSEAMERICAN", "US-NYSEARCA", "US-CBOE", "US-IEX"):
    EXP[ex] = ("nasdaqtrader", "common/ordinary shares, share classes, depositary receipts and limited partnership units in the NasdaqTrader directory")

lines = [f"# Listed-company directory audit ({DATE})", "",
         "Every figure below comes from the reconciliation runs stored in the `roster_check` table (report JSON) and from the",
         "database before and after them. Definitions:", "",
         "* **Company** = an issuer with a primary listing on that exchange (what the directory, search and price refresh show).",
         "* **Listing** = a tradable equity line: ordinary/common shares, other share classes, depositary receipts, USD lines, preferred lines on EGX.",
         "* **Instruments** = every row of the exchange's own list, by type (funds, ETFs, REITs, rights, warrants, units, bonds/sukuk are counted, not shown as companies).",
         "* A row missing from a download is never treated as a delisting; status changes need the source's own flag.", "",
         "## Before and after, by exchange", "",
         "| Exchange | Source and date | Expected (definition) | Before: visible companies / listings | After: companies / listings | Recovered | Corrected | Remaining discrepancies |",
         "|---|---|---|---|---|---|---|---|"]
for ex in sorted(set(before) | set(after)):
    m = ex[:2]
    r = runs.get(m, {})
    src, definition = EXP.get(ex, (None, ""))
    s = src_of(m, src) if src else {}
    i = inst(ex, src) if src else {}
    if src == "sec-txse":
        n_txse = len({v["cik"] for v in (r.get("venue_candidates") or []) if v["sec_exchange"] == "TXSE"})
        exp_txt, src_txt = f"{n_txse} companies ({definition})", "SEC company_tickers_exchange.json + stockanalysis quote pages, " + DATE
    elif src and s.get("ok"):
        expected = sum(v for k, v in i.items() if k in ("equity", "equity-class", "depositary-receipt", "preferred")) if ex == "EG-EGX" else sum(v for k, v in i.items() if k in ("equity", "equity-class", "depositary-receipt"))
        if src == "dfm":
            expected = q("SELECT COUNT(*) FROM roster_entry WHERE source='dfm' AND exchange_code=? AND instrument='equity' AND source_status='active'", (ex,))[0][0]
        exp_txt = f"{expected:,} ({definition})"
        src_txt = f"{src}: {s.get('as_of') or s.get('url')}"
    elif src:
        exp_txt, src_txt = "unverified", f"{src}: not read this run ({s.get('error', 'not run')[:80]})"
    else:
        tp = [x for x in r.get("sources", []) if x.get("ok") and ("adx" in x["source"] or x["source"] == "stockanalysis")]
        exp_txt = "unverified - " + ", ".join(f"{x['source']} {x['rows']}" for x in tp) + " (third-party lists; ADX's own list is token-protected)"
        src_txt = "third-party lists, " + DATE
    b, a = before.get(ex, {}), after.get(ex, {})
    added = [x for x in r.get("added", []) if x["exchange"] == ex]
    corrected = []
    if m == "US" and r.get("primaries_fixed"):
        corrected.append(f"{r['primaries_fixed']:,} US companies with only Class A/B/C shares made visible (market-wide)")
    if m == "US":
        corrected.append("limited partnerships (MLPs) no longer excluded as 'units'")
    if ex == "EG-EGX":
        tv = len([u for u in r.get("updated", []) if "ticker (ISIN-verified)" in u["fields"]])
        corrected.append(f"{tv} tickers set after ISIN verification; duplicates prevented: ticker-only rows linked to the stored ISIN")
    unresolved = [u for u in r.get("unmatched", []) if u["exchange"] == ex]
    missing = r.get("missing", {}).get(ex, [])
    disc = []
    if unresolved:
        disc.append(f"{len(unresolved)} rows in one third-party list only (not added)")
    if missing:
        disc.append(f"{len(missing)} stored listings not on the official list this run (kept as listed)")
    if ex == "EG-EGX":
        disc.append("SMEs market: no official list saved; only individually verified SME companies included")
    if (a.get("no_ticker") or 0):
        disc.append(f"{a['no_ticker']} listings still without a ticker (resolved gradually, ISIN-verified)")
    lines.append(f"| {ex} | {src_txt} | {exp_txt} | {b.get('visible_issuers', 0):,} / {b.get('listings', 0):,} | {a.get('visible_issuers', 0):,} / {a.get('listings', 0):,} | "
                 f"{len(added)}{': ' + ', '.join((x['ticker'] or x['isin'] or '') + ' ' + x['name'][:30] for x in added[:6]) + (' …' if len(added) > 6 else '') if added else ''} | "
                 f"{'; '.join(corrected) or '-'} | {'; '.join(disc) or 'none'} |")

lines += ["", "## Segments (companies with a primary listing)", "", "| Exchange | Segment | Companies |", "|---|---|---|"]
lines += [f"| {ex} | {sg} | {n:,} |" for ex, sg, n in segs]
lines += ["", "## Instruments on each official list (rows, by type)", "", "| Exchange | Source | Instruments |", "|---|---|---|"]
for ex, (src, _) in EXP.items():
    if src:
        i = inst(ex, src)
        if i:
            lines.append(f"| {ex} | {src} | {', '.join(f'{k} {v:,}' for k, v in sorted(i.items(), key=lambda x: -x[1]))} |")
lines += ["", "## The two named examples", "",
          "* **Memphis Pharmaceuticals & Chemical Industries** (ممفيس للأدوية والصناعات الكيماوية), EGX main market, ISIN EGS38351C010, ticker MPCI, listed and trading. "
          "It was in the directory as \"Memphis Pharmaceuticals\" but without its ticker or Arabic name, so searching MPCI or the Arabic name found nothing. Now found by English and Arabic names, MPCI and ISIN.",
          "* **Vertika for Industry & Trade** (فرتيكا للصناعة والتجارة), EGX SMEs market (Nile), ISIN EGS74801C019, ticker VERT, listed since April 2013 and trading. "
          "It was missing because the EGX import read only the main-market page. Added from Twelve Data's reference list, confirmed by the hand-verified identity file "
          "(EGX notice, Mubasher); found by English and Arabic names (also the spelling فيرتيكا), VERT and ISIN.", "",
          "## Third-party rows not added (review list)", "",
          "Third-party reference lists also carry securities that are no longer listed - for example Ezz Steel (ESRS, EGS3C251C013), delisted from EGX on 13 March 2025 - so a row in one such list alone is never added. Rows below need the official SMEs-market list or an exchange notice.", "",
          "| Market | Source | Exchange | Identifier | Name | Reason |", "|---|---|---|---|---|---|"]
rows_csv = []
for m, r in runs.items():
    for u in r.get("unmatched", []):
        lines.append(f"| {m} | {u['source']} | {u['exchange']} | {u.get('isin') or u.get('ticker') or u.get('key') or ''} | {u['name']} | {u['reason']} |")
        rows_csv.append(["unresolved", m, u["source"], u["exchange"], u.get("isin") or "", u.get("ticker") or "", u["name"], u["reason"]])
    for ex, ms in r.get("missing", {}).items():
        for x in ms:
            rows_csv.append(["not confirmed this run", m, "official list", ex, x.get("isin") or "", x.get("ticker") or "", x["name"], "kept as listed; no evidence of delisting"])
    for a in r.get("added", []):
        rows_csv.append(["added", m, "", a["exchange"], a.get("isin") or "", a.get("ticker") or "", a["name"], a["why"]])
    for v in r.get("venue_candidates", []) or []:
        rows_csv.append(["venue candidate (SEC)", m, "sec", v["sec_exchange"], "", v["ticker"], v["name"], "in directory" if v["in_directory"] else "not in directory - venue unverified"])
miss_lines = []
for m, r in runs.items():
    for ex, ms in r.get("missing", {}).items():
        miss_lines += [f"| {ex} | {x.get('ticker') or x.get('isin')} | {x['name']} |" for x in ms]
if miss_lines:
    lines += ["", "## Stored listings not on the official list this run (kept as listed)", "", "| Exchange | Identifier | Name |", "|---|---|---|"] + miss_lines
flag = q("""SELECT l.exchange_code, l.ticker, l.name, re.instrument FROM listing l JOIN roster_entry re ON re.listing_id=l.id AND re.source='nasdaqtrader'
             WHERE re.instrument NOT IN ('equity','equity-class','depositary-receipt') AND l.is_primary=1 ORDER BY 1,2""")
if flag:
    lines += ["", "## Stored as companies, but the official security name suggests another instrument (kept, for review)", "",
              f"{len(flag)} listings imported earlier as companies carry names that read as closed-end funds, preferred lines or notes. They are left visible and unchanged: "
              "the classification comes from name rules, and hiding a company on a name rule alone could hide a real company. Confirm and reclassify by hand where right.", "",
              "| Exchange | Ticker | Name | Name rule suggests |", "|---|---|---|---|"] + [f"| {a} | {b} | {c} | {d} |" for a, b, c, d in flag]
vc = runs.get("US", {}).get("venue_candidates") or []
if vc:
    lines += ["", "## US venues outside the NasdaqTrader directory (SEC registrant venue)", "",
              f"SEC lists {sum(1 for v in vc if v['sec_exchange'] == 'TXSE')} tickers on TXSE and {sum(1 for v in vc if v['sec_exchange'] == 'CBOE')} on Cboe; "
              f"{sum(1 for v in vc if not v['in_directory'])} of them are not in the directory under any US venue.", "",
              "| Ticker | Name | SEC venue | In directory |", "|---|---|---|---|"] + [f"| {v['ticker']} | {v['name']} | {v['sec_exchange']} | {'yes' if v['in_directory'] else 'no'} |" for v in vc]
open(os.path.join(HERE, f"directory-audit-{DATE}.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
with open(os.path.join(HERE, f"directory-audit-{DATE}.csv"), "w", encoding="utf-8-sig", newline="") as f:
    w = csv.writer(f)
    w.writerow(["kind", "market", "source", "exchange", "isin", "ticker", "name", "note"])
    w.writerows(rows_csv)
print("written", len(lines), "lines,", len(rows_csv), "csv rows")
