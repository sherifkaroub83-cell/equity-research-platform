"""Discovery-driven statement extraction for issuers without a configured source.

Stages (all visible in the run panel): discover -> filings -> figures -> (validate in extract.py).
Saved, verified sources are tried first; unchanged documents are not re-extracted and their OCR is
never repeated (document hash + OCR cache).
"""
import json
import os
import re

from . import db, discovery, net, statements as S
from .stmt_rules import EXTRACTOR_VERSION
from .db import ROOT, now_iso

LABEL = {"revenue": "Revenue", "costOfSales": "Cost of sales", "grossProfit": "Gross profit", "opProfit": "Operating profit", "financeCost": "Finance costs",
         "pbt": "Profit before tax", "tax": "Income tax", "netProfit": "Net profit for the period", "npOwners": "Net profit attributable to owners", "nci": "Non-controlling interests",
         "assets": "Total assets", "currentAssets": "Current assets", "nonCurrentAssets": "Non-current assets", "liabilities": "Total liabilities", "currentLiab": "Current liabilities",
         "nonCurrentLiab": "Non-current liabilities", "equity": "Total equity", "equityOwners": "Equity attributable to owners", "totalLiabEquity": "Total equity and liabilities",
         "cash": "Cash and cash equivalents", "cfo": "Net cash from operating activities", "capex": "Capital expenditure (PP&E / projects)", "cfi": "Net cash from investing activities",
         "cff": "Net cash from financing activities"}
ABS = {"capex", "financeCost", "costOfSales", "tax"}
STMT_NAME = {"income": "income statement", "balance": "balance sheet", "cashflow": "cash-flow statement"}


def names_for(iss, lst):
    out = [iss.get("name"), iss.get("legal_name"), lst.get("name") if lst else None, iss.get("name_ar"), lst.get("name_ar") if lst else None]
    return [n for n in dict.fromkeys(out) if n]


def _dur(kind, months):
    if kind == "balance":
        return "I"
    return "FY" if months == 12 else "Q" if months == 3 else "YTD"


def upsert_filings(iid, docs, run_id, since=None):
    """Record located statement documents (last three years, or from `since` for a historical range); returns (new, total)."""
    con = db.conn()
    t = now_iso()
    new = 0
    since = since or f"{int(t[:4]) - 3}-01-01"
    keep = [d for d in docs if d.get("period_end") and d["kind"] in ("statements", "annual-report", "earnings-release") and d["period_end"] >= since]
    kept = {d["url"] for d in keep}
    with db.write_lock():
        # a stored discovery row whose document no longer classifies as a dated statement (e.g. a future period
        # taken from a page heading) is withdrawn from the period ladder rather than left with a wrong date
        for d in docs:
            if d["url"] not in kept:
                con.execute("""UPDATE filing SET period_end=NULL, months=NULL, fiscal_year=NULL, fiscal_period=NULL, doc_kind=?, form=?, last_seen=?
                               WHERE issuer_id=? AND url=? AND provider='discovery' AND period_end IS NOT NULL AND extract_status!='extracted'""",
                            (d["kind"], d["kind"], t, iid, d["url"]))
        for d in keep:
            months = d.get("months")
            fp = "FY" if months == 12 else f"Q{d['quarter']}" if d.get("quarter") else f"{months}M" if months else None
            title = f"{'FY' if months == 12 else fp or ''} {d['period_end'][:4]} - " + {"statements": "financial statements", "annual-report": "annual report", "earnings-release": "earnings release"}[d["kind"]]
            title += {True: " (consolidated)", False: " (standalone)"}.get(d.get("consolidated"), "") + (" [Arabic]" if d["lang"] == "ar" else "")
            cur = con.execute("SELECT id, period_end, doc_kind, extract_status FROM filing WHERE issuer_id=? AND url=?", (iid, d["url"])).fetchone()
            if cur:
                con.execute("UPDATE filing SET last_seen=? WHERE id=?", (t, cur[0]))
                if (cur[1], cur[2]) != (d["period_end"], d["kind"]) and cur[3] != "extracted":
                    # classification rules improved since the row was stored: re-date it (figures carry their own
                    # heading-verified periods, so only the filing's label and ladder position change)
                    con.execute("""UPDATE filing SET title=?, form=?, doc_kind=?, fiscal_year=?, fiscal_period=?, period_end=?, months=?, consolidated=?, basis=?
                                   WHERE id=?""", (title, d["kind"], d["kind"], int(d["period_end"][:4]), fp, d["period_end"], months,
                                                   None if d.get("consolidated") is None else int(d["consolidated"]),
                                                   {True: "consolidated", False: "standalone"}.get(d.get("consolidated"), "not stated"), cur[0]))
                continue
            con.execute("""INSERT INTO filing(issuer_id,ext_id,provider,form,title,fiscal_year,fiscal_period,period_end,url,basis,status,first_seen,last_seen,language,
                           doc_kind,consolidated,audit,months,standard,source_page,extract_status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (iid, None, "discovery", d["kind"], title, int(d["period_end"][:4]), fp, d["period_end"], d["url"],
                         {True: "consolidated", False: "standalone"}.get(d.get("consolidated"), "not stated"), "located", t, t, d["lang"], d["kind"],
                         None if d.get("consolidated") is None else int(d["consolidated"]), d.get("audit"), months, d.get("standard"), d.get("found_on"), "not attempted"))
            new += 1
        fixed = redate_stored(con, iid, t)
        con.commit()
    return new, len(keep)


def redate_stored(con, iid, t):
    """Re-check stored, not-yet-extracted discovery rows against their own file names with the current rules.
    Only rows whose file name carries its own period (e.g. 'Q4-Dec-25', '4Q25', '2025') are changed, so a
    period read from a page heading cannot override what the document calls itself."""
    n = 0
    for fid, url, pe, kind, title in con.execute("""SELECT id, url, period_end, doc_kind, title FROM filing WHERE issuer_id=? AND provider='discovery'
                                                     AND extract_status!='extracted'""", (iid,)).fetchall():
        c = discovery.classify("", url)
        own_kind = c["kind"] if c["kind"] in ("statements", "earnings-release", "annual-report") else kind
        old_cons = True if "(consolidated)" in (title or "") else False if "(standalone)" in (title or "") else None
        cons = c["consolidated"] if c["consolidated"] is not None else old_cons
        if not c.get("period_end") or c.get("period_basis") or (c["period_end"], own_kind, cons) == (pe, kind, old_cons):
            continue
        months = c.get("months")
        fp = "FY" if months == 12 else f"Q{c['quarter']}" if c.get("quarter") else f"{months}M" if months else None
        new_title = f"{'FY' if months == 12 else fp or ''} {c['period_end'][:4]} - " + {"statements": "financial statements", "annual-report": "annual report", "earnings-release": "earnings release"}[own_kind]
        new_title += {True: " (consolidated)", False: " (standalone)"}.get(cons, "") + (" [Arabic]" if "[Arabic]" in (title or "") else "")
        con.execute("""UPDATE filing SET title=?, form=?, doc_kind=?, fiscal_year=?, fiscal_period=?, period_end=?, months=?, consolidated=?, basis=?, last_seen=?
                       WHERE id=?""", (new_title, own_kind, own_kind, int(c["period_end"][:4]), fp, c["period_end"], months,
                                       None if cons is None else int(cons), {True: "consolidated", False: "standalone"}.get(cons, "not stated"), t, fid))
        n += 1
    return n


def download(iid, d):
    r = net.get(d["url"], timeout=120)
    if r.status_code != 200:
        raise net.FetchError(f"HTTP {r.status_code}", r.status_code, d["url"])
    if r.content[:4] != b"%PDF":
        raise net.FetchError("not a PDF document", 200, d["url"])
    h = net.sha(r.content)
    folder = os.path.join(ROOT, "data", "docs", iid)
    os.makedirs(folder, exist_ok=True)
    tag = ("FY" if d.get("months") == 12 else f"{d.get('months') or 'X'}M") + "_" + (d.get("period_end") or "unknown")
    path = os.path.join(folder, f"{tag}_{h}.pdf")
    if not os.path.exists(path):
        with open(path, "wb") as f:
            f.write(r.content)
    return path, h, len(r.content), r.headers.get("last-modified")


def _allowed_periods(iss, dpe):
    from datetime import date as _d
    import calendar as _cal
    fye = iss.get("fye_month") or 12
    allowed = {dpe, f"{int(dpe[:4]) - 1}{dpe[4:]}"}
    for yy in (int(dpe[:4]), int(dpe[:4]) - 1, int(dpe[:4]) - 2):
        allowed.add(_d(yy, fye, _cal.monthrange(yy, fye)[1]).isoformat())
    return allowed


def record_correction(con, run, iid, filing_id, metric, period_end, duration, old, new, action, reason):
    con.execute("""INSERT INTO fact_correction(issuer_id,filing_id,metric,period_end,duration,old_value,new_value,action,reason,extractor_version,run_id,at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (iid, filing_id, metric, period_end, duration, old, new, action, reason, EXTRACTOR_VERSION, run.id if run else None, now_iso()))
    if run:
        run.change("correction", f"{LABEL.get(metric, metric)} {duration} {period_end}", "changed" if action == "corrected" else action, old, new, reason)


def persist(iss, filing, d, res, run):
    """Store every statement line; promote accepted, mapped values to financial facts.

    Acceptance: a value needs a verified column heading. Text-layer values are accepted unless they
    are implausible or part of an identity that does not balance. OCR values must additionally be
    confirmed by a balancing statement identity, or be read identically by at least three OCR passes.
    A previously accepted figure is replaced only by a value that passed these checks; it is retracted
    only when the improved extraction reads the same cell and shows it was wrong."""
    iid = iss["id"]
    con = db.conn()
    t = now_iso()
    summary = {}
    added = unchanged = flagged = corrected = 0
    basis_word = "consolidated" if d.get("consolidated") is not False else "standalone"
    accepted_keys = set()
    flagged_keys = {}
    with db.write_lock():
        con.execute("DELETE FROM statement_line WHERE filing_id=?", (filing["id"],))  # lines are re-written from this extraction
        for kind, sts in res["found"].items():
            st_sum = {"pages": [], "accepted": 0, "flagged": 0, "unverified": 0, "checks": [], "ocr": False, "periods": set(), "passes": None, "notes": []}
            for st in sts:
                st_sum["pages"].append(st["page"])
                st_sum["ocr"] = st_sum["ocr"] or st["ocr"]
                st_sum["passes"] = st.get("passes")
                st_sum["notes"] += st.get("notes", [])
                basis = basis_word if not re.search(r"consolidated|مجمع", st["title"], re.I) else "consolidated"
                if re.search(r"separate|standalone|مستقل", st["title"], re.I):
                    basis = "standalone"
                dpe = d.get("period_end")
                if dpe:
                    allowed = _allowed_periods(iss, dpe)
                    own_found = any(c["period_end"] == dpe for c in st["columns"] if c["verified"])
                    for c in st["columns"]:
                        if c["verified"] and c["period_end"] not in allowed:
                            c["verified"], c["why"] = False, f"column date {c['period_end']} does not fit a document for the period ended {dpe}"
                        elif c["verified"] and not own_found and kind != "balance":
                            c["verified"], c["why"] = False, f"no column carries the document's own period ({dpe}); headings may be misread"
                # two columns claiming the same period means at least one heading was misread: trust neither
                seen_p = {}
                for c in st["columns"]:
                    if c["verified"]:
                        seen_p.setdefault((c["period_end"], c["months"]), []).append(c)
                for (pe_, mo_), cs in seen_p.items():
                    if len(cs) > 1:
                        for c in cs:
                            c["verified"], c["why"] = False, f"{len(cs)} columns claim the same period {pe_} - a heading was misread, values not trusted"
                # cumulative columns must exceed the 3-month columns for the same date (catches mislabelled column periods)
                if kind in ("income", "cashflow"):
                    for c1 in st["columns"]:
                        for c2 in st["columns"]:
                            if c1 is c2 or not (c1["verified"] and c2["verified"]) or c1["period_end"] != c2["period_end"] or not (c1["months"] and c2["months"]) or c1["months"] <= c2["months"]:
                                continue
                            k1, k2 = st["columns"].index(c1), st["columns"].index(c2)
                            rv = next((r for r in st["rows"] if r.get("metric") in ("revenue", "grossProfit") and k1 in r["vals"] and k2 in r["vals"]), None)
                            if rv and abs(rv["vals"][k1][0]) <= abs(rv["vals"][k2][0]):
                                for cc in (c1, c2):
                                    cc["verified"], cc["why"] = False, (f"{c1['months']}-month {rv['metric']} {rv['vals'][k1][0]:,.0f} is not larger than the {c2['months']}-month "
                                                                       f"{rv['vals'][k2][0]:,.0f} for {c1['period_end']} - column periods look mislabelled")
                    if kind == "income" and sum(1 for c in st["columns"] if c["verified"]) >= 3 and st["ocr"]:
                        groups = {}
                        for c in st["columns"]:
                            if c["verified"]:
                                groups.setdefault(c["period_end"], set()).add(c["months"])
                        if any(len(v) == 1 for v in groups.values()) and len(groups) >= 2 and any(len(v) > 1 for v in groups.values()):
                            for c in st["columns"]:
                                if c["verified"] and len(groups[c["period_end"]]) == 1:
                                    c["verified"], c["why"] = False, "the matching cumulative/3-month column for this date could not be read - period assignment not checkable"
                q = S.assess(st)
                for k, c in enumerate(st["columns"]):
                    if q[k]["msg"]:
                        st_sum["checks"].append(f"{c['period_end'] or 'unverified column'}: {q[k]['msg']}")
                # capital expenditure printed on several lines: the figure is their sum (calculated, parts kept)
                capex_rows = [i for i, r in enumerate(st["rows"]) if r.get("metric") == "capex"]
                for ri, r in enumerate(st["rows"]):
                    for k, (v, raw) in r["vals"].items():
                        c = st["columns"][k]
                        a = q[k]
                        status, note = "accepted", None
                        agree = (r.get("agree") or {}).get(k)
                        if not c["verified"]:
                            status, note = "unverified-column", f"column heading not verified ({c['why']}): '{c['heading'][:80]}'"
                        elif ri in a["bad"]:
                            status, note = "flagged", a["bad"][ri]
                        elif st["ocr"]:
                            if ri in a["confirmed"]:
                                note = "OCR value confirmed by a balancing statement identity" + (f" (reading chosen by identity)" if (r.get("chosen_by_identity") or {}).get(k) else "")
                            else:
                                status, note = "flagged", "read by OCR; no balancing statement identity or other document confirms it" + (f" (digits read identically by {agree} of {st.get('passes')} passes, but agreement does not prove the line)" if agree and agree > 1 else "")
                                corr = _corroborated(con, iid, filing["id"], r.get("metric"), c, kind, v * st["scale"], basis)
                                if corr:
                                    status, note = "accepted", f"OCR value identical to the accepted figure in {corr}"
                        st_sum["accepted" if status == "accepted" else "flagged" if status == "flagged" else "unverified"] += 1
                        if status == "accepted" and c["period_end"]:
                            st_sum["periods"].add((c["period_end"], c["months"]))
                        con.execute("""INSERT INTO statement_line(issuer_id,filing_id,statement,page,row_no,label,metric,col_no,col_heading,period_end,months,duration,value,raw,scale,currency,ocr,status,note,extracted_at)
                                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(filing_id,statement,page,row_no,col_no) DO UPDATE SET
                                       value=excluded.value, status=excluded.status, note=excluded.note, metric=excluded.metric, label=excluded.label""",
                                    (iid, filing["id"], kind, st["page"], ri, r["label"], r.get("metric"), k, c["heading"][:200], c["period_end"], c["months"],
                                     _dur(kind, c["months"]) if c["period_end"] else None, v * st["scale"], raw, st["scale"], st["currency"] or iss.get("reporting_currency") or "EGP", int(st["ocr"]), status, note, t))
                        m = r.get("metric")
                        if not m or m in ("eps", "cfoBeforeTax", "taxPaid", "netChange", "openingCash", "closingCash") or not c["period_end"]:
                            continue
                        dur = _dur(kind, c["months"])
                        key = (m, c["period_end"], dur, basis)
                        if status != "accepted":
                            if status == "flagged":
                                flagged += 1
                            flagged_keys.setdefault(key, note)   # an earlier figure for this cell becomes disputed
                            continue
                        if m == "capex" and len(capex_rows) > 1:
                            continue  # handled as a calculated sum below
                        val = abs(v * st["scale"]) if m in ABS else v * st["scale"]
                        ref = f"{STMT_NAME[kind].capitalize()}, PDF page {st['page']} - line '{r['label'][:80]}' - column '{(c['own'] or c['heading'])[:40]}' ({c['period_end']}{', ' + str(c['months']) + ' months' if c['months'] else ''}{'; length from ' + c['months_basis'] if c.get('months_basis') and kind != 'balance' else ''}) - as printed: {raw}"
                        method = ("Windows OCR of a scanned statement page" + (f", {st.get('passes')} passes merged" if st.get("passes") else "") if st["ocr"] else "PDF text layer") + " · column heading verified" + (f" · {note}" if note else "")
                        added_, unch_, corr_ = _upsert_fact(con, run, iss, filing, d, key, val, kind, c, st, r, ref, method, "published", t)
                        added += added_
                        unchanged += unch_
                        corrected += corr_
                        accepted_keys.add(key)
                # capex = sum of the printed capex lines (each part must itself be accepted)
                if len(capex_rows) > 1:
                    for k, c in enumerate(st["columns"]):
                        if not c["verified"] or not c["period_end"]:
                            continue
                        parts = [(st["rows"][i]["label"], st["rows"][i]["vals"][k]) for i in capex_rows if k in st["rows"][i]["vals"]]
                        ok_parts = all(i not in q[k]["bad"] and (not st["ocr"] or i in q[k]["confirmed"]) for i in capex_rows if k in st["rows"][i]["vals"])
                        if not parts or not ok_parts:
                            continue
                        val = sum(abs(v) for _, (v, _) in parts) * st["scale"]
                        dur = _dur(kind, c["months"])
                        key = ("capex", c["period_end"], dur, basis)
                        ref = f"Cash-flow statement, PDF page {st['page']} - sum of {len(parts)} printed lines: " + " + ".join(f"'{lab[:50]}' {raw}" for lab, (_, raw) in parts) + f" - column {c['period_end']}"
                        a_, u_, c_ = _upsert_fact(con, run, iss, filing, d, key, val, kind, c, st, {"label": "capital expenditure (sum of lines)"}, ref,
                                                  "Calculated from stored published lines (sum)", "calculated", t)
                        added += a_
                        unchanged += u_
                        corrected += c_
                        accepted_keys.add(key)
            st_sum["periods"] = sorted({p[0] for p in st_sum["periods"]})
            summary[kind] = st_sum
        # earlier facts from this document that the improved extraction now reads and rejects are retracted (kept in the corrections log)
        for f in con.execute("SELECT id, metric, period_end, duration, basis, value FROM fin_fact WHERE filing_id=?", (filing["id"],)).fetchall():
            key = (f["metric"], f["period_end"], f["duration"], f["basis"])
            if key in accepted_keys:
                continue
            moved = _line_moved(con, filing["id"], f)
            fragment = key in flagged_keys and ("fragment" in flagged_keys[key] or "implausibly small" in flagged_keys[key])
            if moved or fragment:
                # the improved extraction shows this figure was wrong: retract it (kept in the corrections log)
                reason = flagged_keys.get(key) if fragment else "the printed line this figure came from belongs to a different line item"
                record_correction(con, run, iid, filing["id"], f["metric"], f["period_end"], f["duration"], f["value"], None, "retracted", f"extractor v{EXTRACTOR_VERSION}: {reason}")
                con.execute("DELETE FROM fin_fact WHERE id=?", (f["id"],))
                corrected += 1
            elif key in flagged_keys:
                # uncertain, not disproved: keep the figure available but mark it disputed until a validated value replaces it
                con.execute("UPDATE fin_fact SET review_status='disputed', review_note=? WHERE id=?", (f"extractor v{EXTRACTOR_VERSION}: {flagged_keys[key]}", f["id"]))
        con.commit()
    return summary, added, unchanged, flagged, corrected


def _corroborated(con, iid, filing_id, metric, c, kind, val, basis):
    """An OCR reading equal to an accepted figure from another document of the same issuer (same metric, period, length, basis)."""
    if not metric or not c.get("period_end"):
        return None
    dur = _dur(kind, c["months"])
    r = con.execute("""SELECT fl.title FROM fin_fact f JOIN filing fl ON fl.id=f.filing_id WHERE f.issuer_id=? AND f.metric=? AND f.period_end=? AND f.duration=?
                       AND f.basis=? AND f.filing_id<>? AND ABS(ABS(f.value)-?) < 1 AND COALESCE(f.review_status,'')<>'disputed' LIMIT 1""",
                    (iid, metric, c["period_end"], dur, basis, filing_id, abs(val))).fetchone()
    return r["title"] if r else None


def _line_moved(con, filing_id, f):
    """True when the exact printed line this figure was taken from now maps to a different metric (same label, same period)."""
    ref = con.execute("SELECT table_ref FROM fin_fact WHERE id=?", (f["id"],)).fetchone()
    m = re.search(r"line '([^']+)'", (ref["table_ref"] if ref else "") or "")
    if not m:
        return False
    lab = m.group(1)
    r = con.execute("SELECT metric FROM statement_line WHERE filing_id=? AND period_end=? AND ABS(ABS(value)-ABS(?))<1 AND label LIKE ? LIMIT 1",
                    (filing_id, f["period_end"], f["value"], lab[:40] + "%")).fetchone()
    return r is not None and r["metric"] is not None and r["metric"] != f["metric"]


def _upsert_fact(con, run, iss, filing, d, key, val, kind, c, st, r, ref, method, value_kind, t):
    iid = iss["id"]
    m, pe, dur, basis = key
    comparative = 1 if pe != d.get("period_end") else 0
    cur = con.execute("SELECT id, value FROM fin_fact WHERE issuer_id=? AND metric=? AND period_end=? AND duration=? AND basis=? AND doc_key=?",
                      (iid, m, pe, dur, basis, filing["url"])).fetchone()
    if cur:
        if abs(cur["value"] - val) > 0.5:
            if not st.get("notes") and st["ocr"] and "confirmed by a balancing" not in (method or ""):
                # two OCR readings disagree and nothing disproves the earlier one: keep it, mark it disputed
                con.execute("UPDATE fin_fact SET review_status='disputed', review_note=? WHERE id=?",
                            (f"extractor v{EXTRACTOR_VERSION} read {val:,.0f} from the same cell; earlier value kept until resolved", cur["id"]))
                return 0, 0, 0
            reason = "; ".join(st.get("notes", [])) or ("re-read with verified column periods; the new value is confirmed by a balancing statement identity" if "confirmed by a balancing" in (method or "") else "improved extraction read a different value from the same document")
            record_correction(con, run, iid, filing["id"], m, pe, dur, cur["value"], val, "corrected", f"extractor v{EXTRACTOR_VERSION}: {reason}")
            # the verified replacement resolves an earlier dispute about this cell (the correction log keeps the history)
            con.execute("""UPDATE fin_fact SET value=?, last_confirmed=?, table_ref=?, method=?, value_kind=?, extractor_version=?,
                           review_status=CASE WHEN review_status='disputed' THEN NULL ELSE review_status END,
                           review_note=CASE WHEN review_status='disputed' THEN NULL ELSE review_note END WHERE id=?""",
                        (val, t, ref, method, value_kind, EXTRACTOR_VERSION, cur["id"]))
            return 0, 0, 1
        con.execute("UPDATE fin_fact SET last_confirmed=?, table_ref=?, method=?, value_kind=?, extractor_version=?, review_status=CASE WHEN review_status='disputed' THEN NULL ELSE review_status END WHERE id=?",
                    (t, ref, method, value_kind, EXTRACTOR_VERSION, cur["id"]))
        return 0, 1, 0
    con.execute("""INSERT INTO fin_fact(issuer_id,metric,label,period_start,period_end,duration,months,fiscal_year,fiscal_period,value,currency,scale_reported,basis,
                   filing_id,doc_key,source_id,source_url,page,table_ref,method,ocr,comparative,published_at,extracted_at,first_seen,last_confirmed,note,value_kind,extractor_version)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (iid, m, f"{LABEL.get(m, m)} (as printed: {r['label'][:60]})", None, pe, dur, c["months"], int(pe[:4]),
                 "FY" if dur == "FY" else f"{c['months']}M" if c["months"] else None, val, st["currency"] or iss.get("reporting_currency") or "EGP", st["scale"], basis,
                 filing["id"], filing["url"], None, filing["url"], st["page"], ref, method, int(st["ocr"]), comparative, filing.get("published_at"), t, t, t,
                 None, value_kind, EXTRACTOR_VERSION))
    if run:
        run.change("figure", f"{LABEL.get(m, m)} {dur} {pe}" + (" (calculated)" if value_kind == "calculated" else ""), "added", None, val, ref)
    return 1, 0, 0


def process_saved(run, iss, filing, d, log):
    """(Re)extract one saved document from disk - no download; OCR comes from the cache when the page was read before."""
    path = os.path.join(ROOT, filing["local_path"])
    with open(path, "rb") as fh:
        h = net.sha(fh.read())
    lang = "ar-SA" if filing.get("language") == "ar" else "en-US"
    names = names_for(iss, None) + aliases_for(iss["id"])
    res = S.extract_document(path, h, names, log, fye=iss.get("fye_month") or 12, lang=lang)
    return path, h, res


def aliases_for(iid):
    # only verified legal names identify the entity; a brand alone could also match a subsidiary
    return [r["alias"] for r in db.rows("SELECT alias FROM issuer_alias WHERE issuer_id=? AND status='verified' AND kind='legal'", (iid,))]


def finish_filing(iss, filing, d, res, h, path, size, run, lastmod=None):
    """Persist results for one document and set its processing status. Returns (status, message, counts)."""
    con = db.conn()
    ident_score, ident_line = res["identity"]
    if ident_score < 0.75:
        from .aliases import verify_document_entity
        ok, why = verify_document_entity(iss, filing, res, run)
        if not ok:
            with db.write_lock():
                con.execute("UPDATE filing SET doc_hash=?, local_path=?, size=?, pages=?, extract_status='needs review', extractor_version=?, extract_note=? WHERE id=?",
                            (h, os.path.relpath(path, ROOT), size, res["pages"], EXTRACTOR_VERSION, json.dumps({"identity": why}), filing["id"]))
                con.commit()
            return "needs review", f"entity not confirmed ({why})", (0, 0, 0, 0)
        ident_line = why
    if not res["found"]:
        with db.write_lock():
            con.execute("UPDATE filing SET doc_hash=?, local_path=?, size=?, pages=?, extract_status='failed', extractor_version=?, extract_note=? WHERE id=?",
                        (h, os.path.relpath(path, ROOT), size, res["pages"], EXTRACTOR_VERSION, json.dumps({"error": "no primary statement pages recognised"}), filing["id"]))
            con.commit()
        return "failed", f"no primary statements recognised in {res['pages']} pages", (0, 0, 0, 0)
    summ, added, unchanged, flagged, corrected = persist(iss, filing, d, res, run)
    missing = [STMT_NAME[k] for k in ("income", "balance", "cashflow") if k not in res["found"]]
    review = [STMT_NAME[k] for k, v in summ.items() if v["accepted"] == 0 and (v["flagged"] or v["unverified"])]
    partial_review = [STMT_NAME[k] for k, v in summ.items() if v["accepted"] and v["flagged"]]
    status = "extracted" if not missing and not review else "partial" if any(v["accepted"] for v in summ.values()) else "needs review"
    note = {"identity": ident_line if isinstance(ident_line, str) else str(ident_line), "statements": summ, "missing": missing, "ocr_pages_new": res["ocr_new"],
            "ocr_pages_cached": res["ocr_cached"], "server_last_modified": lastmod, "extractor_version": EXTRACTOR_VERSION}
    with db.write_lock():
        con.execute("UPDATE filing SET doc_hash=?, local_path=?, size=?, pages=?, ocr_pages=?, extract_status=?, extract_note=?, status='figures extracted', extractor_version=? WHERE id=?",
                    (h, os.path.relpath(path, ROOT), size, res["pages"], res["ocr_new"] + res["ocr_cached"], status, json.dumps(note, default=list), EXTRACTOR_VERSION, filing["id"]))
        con.commit()
    part = "extracted " + ", ".join(STMT_NAME[k] + (" (OCR)" if summ[k]["ocr"] else "") for k in sorted(res["found"]))
    if review:
        part += f"; {', '.join(review)} awaiting review"
    if partial_review:
        part += f"; some {', '.join(partial_review)} lines awaiting review"
    if missing:
        part += f"; {', '.join(missing)} not found"
    if corrected:
        part += f"; {corrected} earlier figure(s) corrected or retracted"
    return status, part, (added, unchanged, flagged, corrected)


def extract_docs(run, iss, annual, interim, seq_figures, out):
    """Download (or reuse) and extract the best annual and interim statements with the current extractor.
    Shared by automatic discovery and by registered investor-relations sources. Returns (status, detail, totals)."""
    iid = iss["id"]
    run.begin(seq_figures)
    run.current_seq = seq_figures
    total_added = total_unchanged = total_flagged = total_corrected = 0
    ocr_new = ocr_skipped = 0
    msgs = []
    # saved documents processed by an older extractor and left incomplete are re-read first (no download, cached OCR)
    for f in db.rows("""SELECT * FROM filing WHERE issuer_id=? AND local_path IS NOT NULL AND extract_status IN ('partial','needs review','failed')
                        AND COALESCE(extractor_version,1) < ?""", (iid, EXTRACTOR_VERSION)):
        d = {"period_end": f["period_end"], "months": f["months"], "consolidated": None if f["consolidated"] is None else bool(f["consolidated"]), "url": f["url"]}
        lab = "annual" if f["months"] == 12 else "interim"
        _, h, res = process_saved(run, iss, f, d, lambda m: run.detail(seq_figures, f"re-extracting {f['title']}: {m}"))
        ocr_new += res["ocr_new"]
        ocr_skipped += res["ocr_cached"]
        status, part, (a_, u_, fl_, c_) = finish_filing(iss, f, d, res, h, os.path.join(ROOT, f["local_path"]), f["size"], run)
        total_added, total_unchanged, total_flagged, total_corrected = total_added + a_, total_unchanged + u_, total_flagged + fl_, total_corrected + c_
        msgs.append(f"re-extracted {lab} {f['period_end']} with extractor v{EXTRACTOR_VERSION} (was v{f['extractor_version'] or 1}, {f['extract_status']}): {part}")
    for lab, cands in (("annual", annual), ("interim", interim)):
        done = False
        for d in [c for c in cands if c["kind"] in ("statements", "annual-report")][:5]:
            filing = db.row("SELECT * FROM filing WHERE issuer_id=? AND url=?", (iid, d["url"]))
            if filing and filing["local_path"] and (filing["extractor_version"] or 1) >= EXTRACTOR_VERSION and filing["extract_status"] in ("needs review", "failed") \
                    and any(m.startswith("re-extracted") and d["period_end"] in m for m in msgs):
                continue  # just re-read above
            run.detail(seq_figures, f"{lab}: downloading {d['url'].split('/')[-1][:70]}")
            try:
                path, h, size, lastmod = download(iid, d)
            except net.FetchError as e:
                msgs.append(f"{lab} document could not be downloaded ({e})")
                continue
            if not filing:
                upsert_filings(iid, [d], run.id)
                filing = db.row("SELECT * FROM filing WHERE issuer_id=? AND url=?", (iid, d["url"]))
            same = filing["doc_hash"] == h and (filing["extractor_version"] or 1) >= EXTRACTOR_VERSION
            if same and filing["extract_status"] == "failed" and not db.scalar("SELECT COUNT(*) FROM fin_fact WHERE filing_id=?", (filing["id"],)):
                msgs.append(f"{lab} {d['period_end']}: unchanged document already processed by extractor v{EXTRACTOR_VERSION} ('{filing['extract_status']}') - not re-read; trying the next document")
                continue
            if same and filing["extract_status"] in ("extracted", "partial"):
                n_ocr = db.scalar("SELECT COUNT(*) FROM ocr_cache WHERE doc_hash LIKE ?", (h + "%",))
                ocr_skipped += n_ocr
                cnt = db.scalar("SELECT COUNT(*) FROM fin_fact WHERE filing_id=?", (filing["id"],))
                total_unchanged += cnt
                msgs.append(f"{lab} {d['period_end']}: document unchanged and already processed by extractor v{EXTRACTOR_VERSION} - {cnt} saved figures kept, extraction and OCR skipped")
                out["extracted"].append(f"{lab} {d['period_end']}")
                done = True
                break
            run.detail(seq_figures, f"{lab} {d['period_end']}: reading {os.path.basename(path)} ({size / 1e6:.1f} MB)")
            filing = db.row("SELECT * FROM filing WHERE id=?", (filing["id"],))
            filing["local_path"] = os.path.relpath(path, ROOT)
            _, h, res = process_saved(run, iss, filing, d, lambda m: run.detail(seq_figures, f"{lab} {d['period_end']}: {m}"))
            ocr_new += res["ocr_new"]
            ocr_skipped += res["ocr_cached"]
            status, part, (a_, u_, fl_, c_) = finish_filing(iss, filing, d, res, h, path, size, run, lastmod)
            total_added, total_unchanged, total_flagged, total_corrected = total_added + a_, total_unchanged + u_, total_flagged + fl_, total_corrected + c_
            msgs.append(f"{lab} {d['period_end']}" + (" [Arabic]" if filing.get("language") == "ar" else "") + f": {part}")
            if status in ("needs review", "failed"):
                out["review"].append(f"{lab} {d['period_end']}")
                continue
            out["extracted"].append(f"{lab} {d['period_end']}")
            done = True
            break
        if not done and not any(m.startswith(lab) for m in msgs):
            msgs.append(f"no {lab} financial statements available to extract")
    out["msgs"] = list(dict.fromkeys(msgs))
    out["ocr_new"], out["ocr_skipped"] = ocr_new, ocr_skipped
    run.outcome["figures"] = {"added": total_added, "changed": total_corrected, "unchanged": total_unchanged}
    detail = "; ".join(dict.fromkeys(msgs)) + f". {total_added} figures saved, {total_corrected} corrected or retracted, {total_unchanged} unchanged, {total_flagged} values awaiting review; OCR pages read {ocr_new}, reused/skipped {ocr_skipped}."
    st = "ok" if total_added or total_corrected else "unchanged" if total_unchanged else "failed"
    run.end(seq_figures, st, detail, {"added": total_added, "changed": total_corrected, "unchanged": total_unchanged, "flagged": total_flagged, "ocr_new": ocr_new, "ocr_skipped": ocr_skipped})
    return st, detail, (total_added, total_corrected, total_unchanged)


def run_discovery(run, iss, lst, seq_discover, seq_filings, seq_figures, rng=None):
    """Returns outcome dict used by the run summary. rng=(from_year, to_year) processes every period in that range."""
    from .extract import fresh
    from . import registered
    iid = iss["id"]
    out = {"source": None, "located": 0, "extracted": [], "review": [], "notes": []}
    # ---------------------------------------------------------------- discover
    run.begin(seq_discover)
    website = db.scalar("SELECT website FROM issuer WHERE id=?", (iid,))
    saved = db.rows("SELECT * FROM reporting_source WHERE issuer_id=? AND status IN ('verified','user')", (iid,))
    reg = registered.registration(iid) if iss["market"] == "EG" else None
    if reg:
        this_year = int(now_iso()[:4])
        years = list(range(rng[1], rng[0] - 1, -1)) if rng else [this_year, this_year - 1]
        listed, read, errors = registered.list_documents(iid, years, lambda m: run.detail(seq_discover, m))
        if not listed:
            run.end(seq_discover, "failed", "The registered investor-relations page listed no statement documents" + (f" ({'; '.join(errors)[:300]})" if errors else ""))
            fresh(iid, "financials", False, False, "check failed", "; ".join(errors)[:300] or "no documents listed")
            return out
        docs = {d["url"]: d for d in listed}
        out["source"] = "registered"
        run.end(seq_discover, "ok", f"Read {len(read)} registered page(s) for {years[-1]}-{years[0]}; {len(docs)} statement documents listed"
                + (f"; {len(errors)} page(s) unavailable" if errors else ""), url=read[0] if read else reg.get("page"))
        return _after_discover(run, iss, iid, docs, None, seq_filings, seq_figures, out, rng)
    if not website and not saved:
        run.end(seq_discover, "failed", "No verified company website is known for this issuer and no URL has been supplied. Add the investor-relations or report URL in 'Reporting sources' on the company page.")
        fresh(iid, "financials", False, False, "no source", "no website")
        return out
    log_lines = []

    def log(m):
        log_lines.append(m)
        run.detail(seq_discover, m)

    docs = {}
    crawl = None
    if saved:
        log(f"Checking {len(saved)} saved source{'s' if len(saved) > 1 else ''} first: {saved[0]['url']}")
        crawl = discovery.Crawl(iss, website, log, max_pages=6)
        for s in saved:
            crawl.domains.add(discovery._base_domain(discovery._host(s["url"])))
        user_docs = [s for s in saved if re.search(r"\.pdf(\?|$)", s["url"], re.I)]
        crawl.run([(s["url"], "saved") for s in saved if s not in user_docs])
        for s in user_docs:
            c = discovery.classify("user-supplied document", s["url"])
            c["found_on"] = s["url"]
            crawl.docs[s["url"]] = c
        docs = crawl.docs
        if docs:
            out["source"] = "saved"
            log(f"Saved source still publishes: {len(docs)} documents listed")
        else:
            con = db.conn()
            with db.write_lock():
                con.execute("UPDATE reporting_source SET last_checked=?, last_error=? WHERE issuer_id=? AND status='verified'", (now_iso(), "no documents found on recheck", iid))
                con.commit()
            log("Saved source no longer lists documents - running discovery again")
    if not docs and website:
        log(f"Discovering from the verified website {website} (Arabic and English investor links, ir./investors. sub-domains)")
        crawl = discovery.Crawl(iss, website, log)
        crawl.run(discovery.seeds_for(iid, website))
        docs = crawl.docs
        out["source"] = "discovered"
    ir_pages = [p for p in (crawl.pages if crawl else []) if p["docs"]]
    if not docs:
        blocked = getattr(crawl, "blocked", []) if crawl else []
        why = (f" The issuer's site answers automated requests with a bot-protection challenge ({blocked[0]}); it is not bypassed - add a report URL in 'Reporting sources' or register the IR page."
               if blocked else "")
        run.end(seq_discover, "failed", f"Visited {len(crawl.pages) if crawl else 0} pages from {website}; no financial documents were linked.{why} " + (log_lines[-1] if log_lines and not blocked else ""))
        fresh(iid, "financials", False, False, "check failed", "no documents found")
        return out
    discovery.apply_fiscal_year(list(docs.values()), db.scalar("SELECT fye_month FROM issuer WHERE id=?", (iid,)))
    stm = [d for d in docs.values() if d["kind"] == "statements"]
    best_page = max(ir_pages, key=lambda p: p["docs"])["url"] if ir_pages else None
    ext = [u for u, e in crawl.evidence.items()] if crawl else []
    run.end(seq_discover, "ok", (f"Reused saved source {saved[0]['url']}" if out["source"] == "saved" else f"Discovered the issuer's investor pages ({best_page})")
            + f"; {len(docs)} documents listed, {len(stm)} financial-statement files" + (f"; followed an investor portal on another domain linked from the issuer site ({ext[0]})" if ext else ""), url=best_page)
    run.change("source", best_page or website, "added" if out["source"] == "discovered" and not saved else "unchanged", None, len(docs), "documents listed")

    # ---------------------------------------------------------------- filings
    return _after_discover(run, iss, iid, docs, crawl, seq_filings, seq_figures, out, rng)


def _after_discover(run, iss, iid, docs, crawl, seq_filings, seq_figures, out, rng=None):
    """Filings + figures for documents found by discovery or a registered page (shared)."""
    from .extract import fresh
    run.begin(seq_filings)
    annual, interim = discovery.pick(list(docs.values()))
    since = f"{rng[0]}-01-01" if rng else None
    new, total = upsert_filings(iid, list(docs.values()), run.id, since=since)
    out["located"] = total
    desc = []
    if rng:
        periods = _range_queue(list(docs.values()), rng)
        desc.append(f"{len(periods)} reporting periods in {rng[0]}-{rng[1]} queued: " + ", ".join(_plabel(d) for d in periods[:12]) + ("…" if len(periods) > 12 else ""))
    else:
        for lab, lst_ in (("annual", annual), ("interim", interim)):
            if lst_:
                d = lst_[0]
                desc.append(f"latest {lab}: {d['period_end']} ({d['months']} months) {d['kind'].replace('-', ' ')}" + {True: ", consolidated", False: ", standalone"}.get(d.get("consolidated"), "") + (", Arabic" if d["lang"] == "ar" else "") + (f", {d['audit']}" if d.get("audit") else ""))
            else:
                desc.append(f"no {lab} statements found")
    span = f"{rng[0]}-{rng[1]}" if rng else "the last three years"
    run.end(seq_filings, "ok" if new else "unchanged", f"Located {total} financial documents of {span} ({new} new); " + "; ".join(desc), {"added": new, "unchanged": total - new})
    for f in db.rows("SELECT title, url, period_end FROM filing WHERE issuer_id=? AND first_seen>=? ORDER BY period_end DESC LIMIT 6", (iid, db.scalar("SELECT started_at FROM extraction_run WHERE id=?", (run.id,)))):
        run.change("filing", f["title"], "added", None, f["period_end"], f["url"])

    # ---------------------------------------------------------------- figures
    if rng:
        st, detail, (total_added, total_corrected, total_unchanged) = extract_range(run, iss, _range_queue(list(docs.values()), rng), seq_figures, out)
    else:
        st, detail, (total_added, total_corrected, total_unchanged) = extract_docs(run, iss, annual, interim, seq_figures, out)
    if crawl is not None:
        used = {d["found_on"] for d in docs.values() if db.scalar("SELECT 1 FROM filing WHERE issuer_id=? AND url=? AND extract_status IN ('extracted','partial')", (iid, d["url"]))}
        discovery.save_sources(iid, crawl, run.id, used)
    fresh(iid, "financials", st != "failed", bool(total_added or total_corrected), "changed" if total_added or total_corrected else "checked, no change" if total_unchanged else "check failed", None if st != "failed" else detail[:300])
    return out


def _plabel(d):
    return ("FY" if d.get("months") == 12 else f"{d.get('months')}M") + " " + (d.get("period_end") or "")[:7]


def _range_queue(docs, rng):
    """One best document per reporting period inside the range, newest first.
    Preference: the registration's preferred document set, statements over annual reports, consolidated, English."""
    lo, hi = f"{rng[0]}-01-01", f"{rng[1]}-12-31"
    today = now_iso()[:10]
    best = {}
    for d in docs:
        pe = d.get("period_end")
        if not pe or not d.get("months") or d.get("kind") not in ("statements", "annual-report") or not (lo <= pe <= hi) or pe > today:
            continue
        key = (pe, d["months"])
        rank = (d.get("set_rank", 0), d["kind"] != "statements", d.get("consolidated") is not True, d.get("lang") != "en")
        if key not in best or rank < best[key][0]:
            best[key] = (rank, d)
    return [best[k][1] for k in sorted(best, key=lambda k: (k[0], k[1]), reverse=True)]


def extract_range(run, iss, queue, seq_figures, out):
    """Resumable queue over historical periods. A period whose document was already processed by the current
    extractor is not downloaded or read again (so an interrupted run resumes where it stopped, and reruns are cheap);
    every other document is downloaded once, extracted, and its result published to the run as soon as it is saved."""
    iid = iss["id"]
    run.begin(seq_figures)
    run.current_seq = seq_figures
    added = corrected = unchanged = flagged = reused = 0
    ocr_new = ocr_skipped = 0
    msgs = []
    for i, d in enumerate(queue, 1):
        lab = _plabel(d)
        filing = db.row("SELECT * FROM filing WHERE issuer_id=? AND url=?", (iid, d["url"]))
        if not filing:
            upsert_filings(iid, [d], run.id, since="1900-01-01")
            filing = db.row("SELECT * FROM filing WHERE issuer_id=? AND url=?", (iid, d["url"]))
        if filing and filing["local_path"] and os.path.exists(os.path.join(ROOT, filing["local_path"])) \
                and (filing["extractor_version"] or 1) >= EXTRACTOR_VERSION and filing["extract_status"] in ("extracted", "partial", "needs review", "failed"):
            n = db.scalar("SELECT COUNT(*) FROM fin_fact WHERE filing_id=?", (filing["id"],))
            unchanged += n
            reused += 1
            msgs.append(f"{lab}: already processed by extractor v{EXTRACTOR_VERSION} ({filing['extract_status']}, {n} figures) - skipped")
            run.detail(seq_figures, f"[{i}/{len(queue)}] {msgs[-1]}")
            continue
        run.detail(seq_figures, f"[{i}/{len(queue)}] {lab}: " + ("reading saved copy" if filing and filing["local_path"] else "downloading ") + d["url"].split("/")[-1][:70])
        try:
            if filing and filing["local_path"] and os.path.exists(os.path.join(ROOT, filing["local_path"])):
                path = os.path.join(ROOT, filing["local_path"])
                size, lastmod = os.path.getsize(path), None
            else:
                path, h0, size, lastmod = download(iid, d)
        except net.FetchError as e:
            msgs.append(f"{lab}: download failed ({e})")
            run.detail(seq_figures, f"[{i}/{len(queue)}] {msgs[-1]}")
            continue
        filing = db.row("SELECT * FROM filing WHERE id=?", (filing["id"],))
        filing["local_path"] = os.path.relpath(path, ROOT)
        _, h, res = process_saved(run, iss, filing, d, lambda m: run.detail(seq_figures, f"[{i}/{len(queue)}] {lab}: {m}"))
        ocr_new += res["ocr_new"]
        ocr_skipped += res["ocr_cached"]
        status, part, (a_, u_, fl_, c_) = finish_filing(iss, filing, d, res, h, path, size, run, lastmod)
        added, unchanged, flagged, corrected = added + a_, unchanged + u_, flagged + fl_, corrected + c_
        msgs.append(f"{lab}: {part}")
        (out["review"] if status in ("needs review", "failed") else out["extracted"]).append(lab)
        run.change("filing", f"{lab} {d.get('title') or ''}".strip(), "added" if a_ else "unchanged", None, f"{status}: {a_} new, {u_} unchanged figures", d["url"])
        run.flush_changes()   # results appear on the company page while the queue continues
        run.detail(seq_figures, f"[{i}/{len(queue)}] {lab}: {status} - {a_} new, {u_} unchanged, {fl_} awaiting review")
    out["msgs"] = msgs
    out["ocr_new"], out["ocr_skipped"] = ocr_new, ocr_skipped
    run.outcome["figures"] = {"added": added, "changed": corrected, "unchanged": unchanged}
    detail = (f"{len(queue)} periods queued, {reused} already processed (skipped), {len(queue) - reused} read. " + "; ".join(msgs)
              + f". {added} figures saved, {corrected} corrected or retracted, {unchanged} unchanged, {flagged} values awaiting review; OCR pages read {ocr_new}, reused {ocr_skipped}.")
    st = "ok" if added or corrected else "unchanged" if unchanged or reused else "failed"
    run.end(seq_figures, st, detail, {"added": added, "changed": corrected, "unchanged": unchanged, "flagged": flagged, "ocr_new": ocr_new, "ocr_skipped": ocr_skipped})
    return st, detail, (added, corrected, unchanged)


def extract_located(run, iss, seq_figures):
    """Statements located by a registered investor-relations source (config/issuer-sources.json, read by the older
    disclosure engine) are extracted with the current extractor too: same column-period verification, statement
    identities, OCR ensemble, versioning, disputes and retry as discovered documents."""
    from .extract import fresh
    iid = iss["id"]
    out = {"source": "registered", "located": 0, "extracted": [], "review": [], "notes": []}
    rows = db.rows("""SELECT * FROM filing WHERE issuer_id=? AND provider!='discovery' AND period_end IS NOT NULL AND url IS NOT NULL
                      AND (lower(url) LIKE '%.pdf%' OR local_path IS NOT NULL)""", (iid,))
    docs = []
    con = db.conn()
    with db.write_lock():
        for f in rows:
            c = discovery.classify(f["title"] or "", f["url"])
            text = f"{f['title'] or ''} {f['form'] or ''}".lower()
            if c["kind"] not in ("statements", "annual-report") and re.search(r"financial\s+statements|statements?\b", text) and not re.search(r"release|presentation", text):
                c["kind"] = "statements"
            c["period_end"] = f["period_end"]            # the registered source's dated listing is authoritative for the period
            fm = re.search(r"\bq([1-3])\s+interim", (f["form"] or "").lower())
            if re.search(r"^annual|\bannual\s+financial", (f["form"] or "").lower()):
                c["months"] = 12
            elif fm:
                c["months"] = 3 * int(fm.group(1))
            elif not c.get("months"):
                c["months"] = 12 if f["period_end"][5:] == "12-31" and re.search(r"\bfy\b|annual|year", text) else None
            c["is_annual"] = c["months"] == 12
            if c["consolidated"] is None and re.search(r"consolidated|conso\b", text):
                c["consolidated"] = True
            c["found_on"] = f["source_page"] or f["url"]
            docs.append(c)
            # give the row the attributes the coverage views read (kind, months, basis) without touching extracted rows
            con.execute("""UPDATE filing SET doc_kind=COALESCE(doc_kind, ?), months=COALESCE(months, ?), consolidated=COALESCE(consolidated, ?)
                           WHERE id=?""", (c["kind"], c["months"], None if c["consolidated"] is None else int(c["consolidated"]), f["id"]))
        con.commit()
    out["located"] = len(docs)
    if not docs:
        run.begin(seq_figures)
        run.end(seq_figures, "skipped", "The registered source listed no dated statement PDFs to extract")
        return out
    annual, interim = discovery.pick(docs)
    st, detail, (added, corrected, unchanged) = extract_docs(run, iss, annual, interim, seq_figures, out)
    fresh(iid, "financials", st != "failed", bool(added or corrected), "changed" if added or corrected else "checked, no change" if unchanged else "check failed", None if st != "failed" else detail[:300])
    return out


def retry_filing(run, iss, filing, seq):
    """'Retry extraction' for one saved document: re-read it from disk with the current extractor."""
    run.begin(seq)
    run.current_seq = seq
    if not filing.get("local_path") or not os.path.exists(os.path.join(ROOT, filing["local_path"])):
        try:
            d0 = {"url": filing["url"], "months": filing["months"], "period_end": filing["period_end"]}
            path, h, size, lastmod = download(iss["id"], d0)
            filing["local_path"] = os.path.relpath(path, ROOT)
            filing["size"] = size
        except net.FetchError as e:
            run.end(seq, "failed", f"The document is not saved locally and could not be downloaded: {e}")
            return None
    d = {"period_end": filing["period_end"], "months": filing["months"], "consolidated": None if filing["consolidated"] is None else bool(filing["consolidated"]), "url": filing["url"]}
    before = {"status": filing["extract_status"], "version": filing["extractor_version"] or 1,
              "facts": db.scalar("SELECT COUNT(*) FROM fin_fact WHERE filing_id=?", (filing["id"],))}
    _, h, res = process_saved(run, iss, filing, d, lambda m: run.detail(seq, m))
    status, part, (a_, u_, fl_, c_) = finish_filing(iss, filing, d, res, h, os.path.join(ROOT, filing["local_path"]), filing.get("size"), run)
    after = db.scalar("SELECT COUNT(*) FROM fin_fact WHERE filing_id=?", (filing["id"],))
    msg = (f"{filing['title']}: was '{before['status']}' (extractor v{before['version']}, {before['facts']} figures) - now '{status}' (v{EXTRACTOR_VERSION}, {after} figures). "
           f"{part}. {a_} added, {c_} corrected/retracted, {u_} re-confirmed, {fl_} values awaiting review; OCR pages read {res['ocr_new']}, from cache {res['ocr_cached']}.")
    run.outcome["figures"] = {"added": a_, "changed": c_, "unchanged": u_}
    run.end(seq, "ok" if a_ or c_ else "unchanged" if status in ("extracted", "partial") else "failed", msg, {"added": a_, "changed": c_, "unchanged": u_, "flagged": fl_})
    fresh_status = "changed" if a_ or c_ else "checked, no change"
    from .extract import fresh
    fresh(iss["id"], "financials", True, bool(a_ or c_), fresh_status)
    return msg
