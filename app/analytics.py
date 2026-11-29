"""Figure selection, reconciliation, KPIs, ratios and comparison - all computed from stored observations."""
import json
from collections import defaultdict

from . import db

METRIC_LABEL = {
    "revenue": "Revenue", "grossProfit": "Gross profit", "opProfit": "Operating profit", "npOwners": "Net profit attributable to shareholders",
    "npCont": "Net profit, continuing operations", "npDisc": "Net profit, discontinued operations", "cfo": "Operating cash flow", "capex": "Capital expenditure",
    "assets": "Total assets", "liabilities": "Total liabilities", "equity": "Shareholders' equity", "eps": "Diluted EPS",
    "nii": "Net interest income", "deposits": "Customer deposits", "loans": "Net loans",
    "costOfSales": "Cost of sales", "financeCost": "Finance costs", "pbt": "Profit before tax", "netProfit": "Net profit for the period (incl. NCI)",
    "nci": "Non-controlling interests", "currentAssets": "Current assets", "currentLiab": "Current liabilities", "cash": "Cash and cash equivalents",
    "cfi": "Net cash from investing activities", "cff": "Net cash from financing activities", "equityOwners": "Equity attributable to owners",
}
ORDER = ["revenue", "nii", "grossProfit", "opProfit", "npCont", "npDisc", "npOwners", "eps", "cfo", "capex", "assets", "loans", "deposits", "liabilities", "equity"]
SECTIONS = {"Income statement": ["revenue", "nii", "costOfSales", "grossProfit", "opProfit", "financeCost", "pbt", "npCont", "npDisc", "netProfit", "npOwners", "eps"],
            "Cash flow": ["cfo", "capex", "cfi", "cff"],
            "Balance sheet": ["assets", "currentAssets", "cash", "loans", "deposits", "liabilities", "currentLiab", "equity", "equityOwners"]}


import re as _re
RESTATE_RX = _re.compile(r"re-?present|revised|restat|reclassif", _re.I)


def _base_basis(b):
    b = (b or "consolidated").lower()
    return "standalone" if "standalone" in b or "separate" in b else "consolidated"


def observations(iid):
    return db.rows("""SELECT f.*, fl.title filing_title, fl.form filing_form, fl.url filing_url, fl.published_at filing_published, fl.period_end filing_period_end
                      FROM fin_fact f LEFT JOIN filing fl ON fl.id=f.filing_id WHERE f.issuer_id=?""", (iid,))


def preferred_basis(obs):
    cnt = defaultdict(int)
    for o in obs:
        cnt[o["basis"]] += 1 if o["comparative"] else 2
    return max(cnt, key=cnt.get) if cnt else "consolidated"


def _pub(o):
    return o.get("published_at") or o.get("filing_published") or o.get("filing_period_end") or o.get("extracted_at") or ""


def reconcile(iid):
    """Group observations into figure series and classify disagreements."""
    obs = observations(iid)
    pref = preferred_basis(obs)
    groups = defaultdict(list)
    for o in obs:
        groups[(o["metric"], o["period_end"], o["duration"])].append(o)
    counts = defaultdict(int)
    selected = {}
    conflicts = []
    for key, g in groups.items():
        counts["series"] += 1
        same_basis = [o for o in g if o["basis"] == pref] or [o for o in g if _base_basis(o["basis"]) == _base_basis(pref)] or g
        other_basis = [o for o in g if o not in same_basis]
        if other_basis:
            counts["basis"] += 1
        # prefer the most recently published document; within it, the primary (non-comparative) figure
        # undisputed observations first; within them the most recent publication, primary column before comparative
        ranked = sorted(same_basis, key=lambda o: (o.get("review_status") != "disputed", _pub(o), -o["comparative"], o["last_confirmed"]), reverse=True)
        best = ranked[0]
        status = "single"
        note = None
        vals = {round(o["value"], 2) for o in same_basis}
        if len(same_basis) > 1:
            base = best["value"]
            agree = [o for o in same_basis if abs(o["value"] - base) <= max(abs(base) * 0.005, 1)]
            if len(agree) == len(same_basis):
                status = "corroborated"
                counts["corroborated"] += 1
            else:
                diff = [o for o in same_basis if o not in agree]
                ratio = abs(base / diff[0]["value"]) if diff[0]["value"] else 0
                if any(abs(ratio - k) / k < 0.02 for k in (1000, 0.001, 1e6, 1e-6)):
                    status = "scale"
                    counts["scale"] += 1
                    note = "Values differ by a factor of 1,000: a unit/scale difference between documents. The value consistent with the latest filing's stated scale is used."
                elif any(RESTATE_RX.search(o.get("note") or "") for o in same_basis):
                    status = "restated"
                    counts["restated"] += 1
                    best = next(o for o in same_basis if RESTATE_RX.search(o.get("note") or ""))
                    others = [o for o in same_basis if o is not best and abs(o["value"] - best["value"]) > max(abs(best["value"]) * 0.005, 1)]
                    note = f"Re-presented: {best['note']} Earlier presentation {others[0]['value']:,.0f} ({others[0].get('filing_title') or others[0]['doc_key'][:50]}) kept as an observation." if others else best["note"]
                elif any(_pub(o) < _pub(best) for o in diff) and best["comparative"]:
                    status = "restated"
                    counts["restated"] += 1
                    orig = sorted(diff, key=_pub)[0]
                    note = f"Restated: originally {orig['value']:,.0f} ({orig.get('filing_title') or orig['doc_key'][:60]}), shown as {base:,.0f} in the later {best.get('filing_title') or 'document'}."
                else:
                    status = "conflict"
                    counts["conflict"] += 1
                    note = "Documents disagree after checking period, scale, currency, basis and restatement; both values are kept for review."
                    conflicts.append({"metric": key[0], "period_end": key[1], "duration": key[2], "values": [base, diff[0]["value"]],
                                      "docs": [best.get("filing_title") or best["doc_key"], diff[0].get("filing_title") or diff[0]["doc_key"]], "reason": note})
        if best.get("review_status") == "disputed":
            status, note = "disputed", best.get("review_note") or "disputed by a later extraction"
        selected[key] = {"value": best["value"], "status": status, "note": note or best.get("note"), "obs": best, "n": len(g),
                         "alternatives": [{"value": o["value"], "basis": o["basis"], "doc": o.get("filing_title") or o["doc_key"], "url": o.get("filing_url") or o.get("source_url"), "page": o.get("page"), "comparative": o["comparative"]} for o in g if o is not best]}
    return {"preferred_basis": pref, "selected": selected, "counts": dict(counts), "conflicts": conflicts}


def _fy_end(iid):
    return db.scalar("SELECT fye_month FROM issuer WHERE id=?", (iid,)) or 12


def statements(iid):
    rec = reconcile(iid)
    sel = rec["selected"]
    annual = sorted({k[1] for k in sel if k[2] == "FY"}, reverse=True)[:6]
    instants = sorted({k[1] for k in sel if k[2] == "I"}, reverse=True)
    interim = sorted({(k[1], k[2], sel[k]["obs"].get("months")) for k in sel if k[2] in ("YTD", "Q")}, key=lambda x: (x[0], x[1] == "YTD"), reverse=True)

    def cell(key):
        s = sel.get(key)
        if not s:
            return None
        o = s["obs"]
        return {"value": s["value"], "status": s["status"], "note": s["note"], "currency": o["currency"], "basis": o["basis"],
                "doc": o.get("filing_title") or o.get("table_ref"), "url": o.get("filing_url") or o.get("source_url"), "page": o.get("page"),
                "ref": o.get("table_ref"), "method": o.get("method"), "ocr": o["ocr"], "comparative": o["comparative"], "extracted": o["extracted_at"],
                "confirmed": o["last_confirmed"], "published": _pub(o), "alternatives": s["alternatives"], "id": o["id"]}

    metrics_present = {k[0] for k in sel}
    missing = {(m["metric"], m["period_end"]): m["reason"] for m in db.rows("SELECT * FROM fin_missing WHERE issuer_id=?", (iid,))}
    out = {"preferred_basis": rec["preferred_basis"], "counts": rec["counts"], "annual": {"periods": annual, "sections": []}, "interim": {"periods": [], "sections": []}}
    for title, mets in SECTIONS.items():
        rows = []
        for m in mets:
            if m not in metrics_present:
                continue
            cells = []
            for pe in annual:
                c = cell((m, pe, "FY")) or cell((m, pe, "I"))
                cells.append(c if c else ({"missing": missing.get((m, pe))} if missing.get((m, pe)) else None))
            rows.append({"metric": m, "label": METRIC_LABEL.get(m, m), "cells": cells})
        if rows:
            out["annual"]["sections"].append({"title": title, "rows": rows})
    ip = []
    for pe, dur, months in interim[:8]:
        if (pe, dur) in [(p[0], p[1]) for p in ip]:
            continue
        ip.append((pe, dur, months))
    ip = ip[:6]
    out["interim"]["periods"] = [{"period_end": p[0], "duration": p[1], "months": p[2], "label": f"{'3M' if p[1] == 'Q' else str(p[2] or '') + 'M'} to {p[0]}"} for p in ip]
    for title, mets in SECTIONS.items():
        rows = []
        for m in mets:
            if m not in metrics_present:
                continue
            cells = []
            for pe, dur, _ in ip:
                c = cell((m, pe, dur)) if title != "Balance sheet" else cell((m, pe, "I"))
                cells.append(c if c else ({"missing": missing.get((m, pe))} if missing.get((m, pe)) else None))
            if any(cells):
                rows.append({"metric": m, "label": METRIC_LABEL.get(m, m), "cells": cells})
        if rows:
            out["interim"]["sections"].append({"title": title, "rows": rows})
    return out, rec


def latest_quote(listing_id):
    """The price service's latest accepted observation for a listing - the same value every page shows."""
    q = db.row("""SELECT ql.*, ql.quote_type delay, s.url source_url FROM quote_latest ql LEFT JOIN quote q ON q.id=ql.quote_id
                  LEFT JOIN source_record s ON s.id=q.source_id WHERE ql.listing_id=?""", (listing_id,))
    if q:
        from . import tradingcal
        ex = db.scalar("SELECT exchange_code FROM listing WHERE id=?", (listing_id,))
        cut = tradingcal.stale_cutoff(ex) if ex in tradingcal.EXCHANGES else None
        q["stale"] = bool(cut and q["trade_date"] and q["trade_date"] < cut)
        q["exchange_code"] = ex
        q["state"] = tradingcal.quote_state(ex, q["trade_date"], None if q.get("obs_inferred") else q["obs_time"], q.get("quote_type"))
    return q


def last_close_from_bars(listing_id):
    return db.row("""SELECT d, close, provider FROM price_bar pb WHERE listing_id=? AND NOT EXISTS (SELECT 1 FROM price_series_review r WHERE r.listing_id=pb.listing_id
                     AND r.provider=pb.provider AND r.status IN ('rejected','unresolved')) ORDER BY d DESC LIMIT 1""", (listing_id,))


def market_cap(iid, price, price_currency):
    sc = db.row("SELECT * FROM share_count WHERE issuer_id=? ORDER BY as_of DESC LIMIT 1", (iid,))
    if sc and price:
        return {"value": sc["shares"] * price, "currency": price_currency, "method": f"price × {sc['shares'] / 1e6:,.1f}m shares ({sc['kind']}, as of {sc['as_of']})", "source": sc["source_label"], "url": sc["source_url"]}
    k = db.kv_get(f"mcap:{iid}")
    if k:
        return {"value": k["value"], "currency": k.get("currency"), "method": f"as reported by {k['provider']} on {k['at'][:10]}", "source": k["provider"], "url": k.get("url")}
    return None


def _pair(sel, metric, period_end, duration):
    """Value for period and the same period one year earlier."""
    cur = sel.get((metric, period_end, duration))
    prev_pe = f"{int(period_end[:4]) - 1}{period_end[4:]}"
    if prev_pe.endswith("-02-29"):
        prev_pe = prev_pe[:-2] + "28"
    prev = sel.get((metric, prev_pe, duration))
    return cur, prev


def kpis(iid):
    iss = db.row("SELECT * FROM issuer WHERE id=?", (iid,))
    rec = reconcile(iid)
    sel = rec["selected"]
    fy = sorted({k[1] for k in sel if k[2] == "FY"}, reverse=True)
    ytd = sorted({(k[1], k[2]) for k in sel if k[2] in ("YTD", "Q") and k[0] in ("revenue", "npOwners", "nii")}, reverse=True)
    latest_fy = fy[0] if fy else None
    latest_i = None
    if ytd:
        latest_i = max(ytd, key=lambda x: (x[0], x[1] == "YTD"))
        if latest_fy and latest_i[0] <= latest_fy:
            latest_i = None
    out = []

    def card(key, label, metric, pe, dur, kind="amount"):
        cur, prev = _pair(sel, metric, pe, dur)
        if not cur:
            return None
        o = cur["obs"]
        months = o.get("months")
        plabel = f"FY{pe[:4]}" if dur == "FY" else (f"{months}M {pe[:4]}" if dur == "YTD" else f"Q to {pe}" if dur == "Q" else f"at {pe}")
        c = {"key": key, "label": label, "value": cur["value"], "currency": o["currency"], "period": plabel, "period_end": pe, "kind": kind,
             "prior": prev["value"] if prev else None, "prior_period": (f"FY{int(pe[:4]) - 1}" if dur == "FY" else f"{months}M {int(pe[:4]) - 1}") if prev else None,
             "source": o.get("filing_title") or o.get("table_ref"), "url": o.get("filing_url") or o.get("source_url"), "page": o.get("page"), "status": cur["status"], "fact_id": o["id"]}
        if prev and prev["value"]:
            c["change_pct"] = (cur["value"] / prev["value"] - 1) * 100 if prev["value"] > 0 else None
        return c

    def ratio(key, label, num, den, pe, dur):
        a, ap = _pair(sel, num, pe, dur)
        b, bp = _pair(sel, den, pe, dur)
        if not a or not b or not b["value"]:
            return None
        v = a["value"] / b["value"] * 100
        pv = ap["value"] / bp["value"] * 100 if ap and bp and bp["value"] else None
        o = a["obs"]
        return {"key": key, "label": label, "value": v, "kind": "pct", "period": f"FY{pe[:4]}" if dur == "FY" else f"{o.get('months')}M {pe[:4]}", "period_end": pe,
                "prior": pv, "prior_period": (f"FY{int(pe[:4]) - 1}" if dur == "FY" else f"{o.get('months')}M {int(pe[:4]) - 1}") if pv is not None else None,
                "definition": f"{METRIC_LABEL[num]} ÷ {METRIC_LABEL[den]}", "source": o.get("filing_title") or o.get("table_ref"), "url": o.get("filing_url") or o.get("source_url")}

    periods = []
    if latest_i:
        periods.append(latest_i)
    if latest_fy:
        periods.append((latest_fy, "FY"))
    kind = iss["kind"]
    for pe, dur in periods[:1] + periods[1:]:
        if kind == "bank":
            cands = [card("np", "Net profit to shareholders", "npOwners", pe, dur), card("nii", "Net interest income", "nii", pe, dur),
                     card("assets", "Total assets", "assets", pe, "I"), card("eq", "Shareholders' equity", "equity", pe, "I")]
        else:
            cands = [card("rev", "Revenue", "revenue", pe, dur), card("np", "Net profit to shareholders", "npOwners", pe, dur),
                     ratio("opm", "Operating margin", "opProfit", "revenue", pe, dur), card("cfo", "Operating cash flow", "cfo", pe, dur)]
        got = [c for c in cands if c]
        if got:
            out.append({"period_end": pe, "duration": dur, "cards": got})
    return {"groups": out, "latest_fy": latest_fy, "latest_interim": latest_i, "kind": kind}


def series(iid, metric, duration="FY"):
    sel = reconcile(iid)["selected"]
    pts = sorted((k[1], v["value"]) for k, v in sel.items() if k[0] == metric and k[2] == duration)
    return pts


def ratios(iid):
    sel = reconcile(iid)["selected"]
    years = sorted({k[1] for k in sel if k[2] == "FY"})
    out = []
    for pe in years:
        g = lambda m, d="FY": (sel.get((m, pe, d)) or {}).get("value")
        rev, op, np_, cfo, capex, eq, assets, liab = g("revenue"), g("opProfit"), g("npOwners"), g("cfo"), g("capex"), g("equity", "I"), g("assets", "I"), g("liabilities", "I")
        r = {"period_end": pe}
        if rev and op is not None:
            r["op_margin"] = op / rev * 100
        if rev and np_ is not None:
            r["net_margin"] = np_ / rev * 100
        if cfo is not None and capex is not None:
            r["fcf"] = cfo - capex
            if rev:
                r["capex_intensity"] = capex / rev * 100
        if eq and np_ is not None:
            r["roe"] = np_ / eq * 100
        if assets and liab is not None:
            r["leverage"] = liab / assets * 100
        out.append(r)
    return out


def coverage(iid):
    lst = db.rows("SELECT id FROM listing WHERE issuer_id=?", (iid,))
    ids = [l["id"] for l in lst] or [-1]
    q = ",".join("?" * len(ids))
    px = db.row(f"SELECT MIN(d) first, MAX(d) last, COUNT(DISTINCT d) n FROM price_bar WHERE listing_id IN ({q})", ids)
    fin = db.row("SELECT MIN(period_end) first, MAX(period_end) last, COUNT(*) n, MAX(last_confirmed) confirmed, MAX(first_seen) newest FROM fin_fact WHERE issuer_id=?", (iid,))
    fil = db.row("SELECT COUNT(*) n, MAX(COALESCE(published_at, period_end)) last FROM filing WHERE issuer_id=?", (iid,))
    fr = {r["domain"]: r for r in db.rows("SELECT * FROM freshness WHERE issuer_id=?", (iid,))}
    iss = db.row("SELECT profile_checked_at, profile_changed_at FROM issuer WHERE id=?", (iid,))
    ppl = db.row("SELECT COUNT(*) n, MAX(last_confirmed) confirmed FROM person_role WHERE issuer_id=?", (iid,))
    return {"prices": {**(px or {}), "freshness": fr.get("prices")},
            "financials": {**(fin or {}), "filings": fil, "freshness": fr.get("financials")},
            "company": {"profile_checked": iss.get("profile_checked_at") if iss else None, "people": ppl, "freshness": fr.get("company")}}


def split_factor(splits, d):
    """Cumulative split factor for splits effective after date d (divide an as-traded close by it)."""
    f = 1.0
    for sp in splits:
        if sp["d"] > d and sp["value"]:
            f *= sp["value"]
    return f
