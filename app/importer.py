"""One-time (and re-runnable) import of the existing JSON data into SQLite.

Keeps original dates (extractedAt / firstSeen / lastConfirmed / retrievedAt) and source references.
Safe to run repeatedly: every insert is keyed on natural keys.
"""
import glob
import json
import os
import re

from . import db, refdata
from .db import ROOT, now_iso

BANK_RX = re.compile(r"\b(bank|banque|bancorp|مصرف|بنك)\b", re.I)
INSURER_RX = re.compile(r"\b(insurance|takaful|re-?insurance|تأمين)\b", re.I)


def _load(p):
    with open(p, encoding="utf-8-sig") as f:
        return json.load(f)


def kind_for(name, sector):
    s = f"{name} {sector or ''}"
    if BANK_RX.search(s) or (sector or "").lower() in ("banks", "banking"):
        return "bank"
    if INSURER_RX.search(s) or (sector or "").lower() == "insurance":
        return "insurer"
    return "operating"


def import_listings(con):
    n = 0
    for p in sorted(glob.glob(os.path.join(ROOT, "data", "listings", "*.json"))):
        d = _load(p)
        venue = d.get("venue") or os.path.basename(p)[:-5]
        src = d.get("source") or {}
        sid = db.add_source("exchange-roster", "roster", src.get("url"), src.get("name"), note=src.get("kind"), retrieved_at=d.get("retrievedAt"), con=con)
        market = venue[:2]
        for r in d.get("records", []):
            iid = r["issuerId"]
            name = r.get("name") or r.get("securityName")
            con.execute(
                """INSERT INTO issuer(id,market,name,name_ar,sector,kind,cik,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET name_ar=COALESCE(issuer.name_ar, excluded.name_ar), sector=COALESCE(issuer.sector, excluded.sector)""",
                (iid, market, name, r.get("nameAr") or None, r.get("sector"), kind_for(name, r.get("sector")), r.get("cik"), r.get("firstSeen") or now_iso(), now_iso()))
            ticker = r.get("ticker")
            primary = 1
            if market == "US" and r.get("secType") not in ("Common stock", "Ordinary shares", "Depositary receipt (ADR/ADS)"):
                primary = 0
            con.execute(
                """INSERT INTO listing(issuer_id,exchange_code,ticker,isin,name,name_ar,sec_type,currency,roster_key,roster_source_id,first_seen,last_seen,is_primary)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(roster_key) DO UPDATE SET last_seen=excluded.last_seen, name=excluded.name,
                   name_ar=COALESCE(excluded.name_ar, listing.name_ar), ticker=COALESCE(listing.ticker, excluded.ticker), isin=COALESCE(listing.isin, excluded.isin)""",
                (iid, venue, ticker, r.get("isin"), r.get("securityName") or name, r.get("nameAr") or None, r.get("secType"),
                 {"EG": "EGP", "SA": "SAR", "AE": "AED", "US": "USD"}[market], r["key"], sid, r.get("firstSeen"), r.get("lastSeen"), primary))
            n += 1
    return n


def _filing_upsert(con, issuer_id, f, provider):
    url = f.get("url")
    if not url:
        return None
    con.execute(
        """INSERT INTO filing(issuer_id,ext_id,provider,form,title,fiscal_year,fiscal_period,period_end,published_at,url,basis,status,first_seen,last_seen)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(issuer_id,url) DO UPDATE SET last_seen=MAX(filing.last_seen, excluded.last_seen),
           status=COALESCE(excluded.status, filing.status)""",
        (issuer_id, f.get("id"), provider, f.get("form"), f.get("title"), f.get("fiscalYear"), f.get("fiscalPeriod"), f.get("periodEnd"),
         f.get("publishedAt"), url, f.get("basis"), f.get("status"), f.get("firstSeen") or now_iso(), f.get("lastSeen") or f.get("firstSeen") or now_iso()))
    return con.execute("SELECT id FROM filing WHERE issuer_id=? AND url=?", (issuer_id, url)).fetchone()[0]


def legacy_provider(doc):
    k = (doc.get("source") or {}).get("key", "")
    return {"sec": "sec", "tadawul": "disclosures", "dfm": "disclosures", "ir": "disclosures"}.get(k.split(":")[0], "disclosures")


def merge_legacy_doc(con, doc, source_id=None, run_changes=None, seen_at=None):
    """Merge one engine JSON document (data/issuers/<id>.json) into the database. Returns counts."""
    iid = doc["issuerId"]
    prov = legacy_provider(doc)
    counts = {"filings_new": 0, "filings_seen": 0, "facts_added": 0, "facts_changed": 0, "facts_unchanged": 0}
    fmap = {}
    for f in doc.get("filings", []):
        existed = con.execute("SELECT id FROM filing WHERE issuer_id=? AND url=?", (iid, f.get("url"))).fetchone()
        fid = _filing_upsert(con, iid, f, prov)
        if fid:
            fmap[f.get("id")] = (fid, f.get("url"))
            counts["filings_seen"] += 1
            if not existed:
                counts["filings_new"] += 1
                if run_changes is not None:
                    run_changes.append(("filing", f.get("title") or f.get("form"), "added", None, f.get("periodEnd"), f.get("url")))
    for x in doc.get("facts", []):
        scale = x.get("scale") or 1
        val = float(x["value"]) * scale
        if x["metric"] == "capex":
            val = abs(val)
        fid, furl = fmap.get(x.get("filingId"), (None, None))
        doc_key = furl or x.get("sourceUrl") or f"{prov}:{iid}"
        if not furl and x.get("sourceUpdated"):
            doc_key = f"{doc_key}#updated={x['sourceUpdated']}"
        basis = x.get("basis") or "consolidated"
        cur = con.execute("SELECT id,value,last_confirmed FROM fin_fact WHERE issuer_id=? AND metric=? AND period_end=? AND duration=? AND basis=? AND doc_key=?",
                          (iid, x["metric"], x["periodEnd"], x["duration"], basis, doc_key)).fetchone()
        label = f"{x['metric']} {x.get('fiscalPeriod') or x['duration']} {x['periodEnd']}"
        if cur:
            if abs(cur["value"] - val) > max(1e-6, abs(val) * 1e-9):
                con.execute("UPDATE fin_fact SET value=?, last_confirmed=?, extracted_at=? WHERE id=?", (val, x.get("lastConfirmed") or seen_at or now_iso(), x.get("extractedAt") or now_iso(), cur["id"]))
                counts["facts_changed"] += 1
                if run_changes is not None:
                    run_changes.append(("figure", label, "changed", cur["value"], val, x.get("ref")))
            else:
                newer = x.get("lastConfirmed") or seen_at
                if newer and newer > (cur["last_confirmed"] or ""):
                    con.execute("UPDATE fin_fact SET last_confirmed=? WHERE id=?", (newer, cur["id"]))
                counts["facts_unchanged"] += 1
                if run_changes is not None:
                    run_changes.append(("figure", label, "unchanged", cur["value"], val, x.get("ref")))
            continue
        # a value the current extractor retracted (e.g. the older engine took 'equity attributable to owners' for total
        # equity) is not re-imported from the older engine's saved output on every run
        if con.execute("""SELECT 1 FROM fact_correction WHERE issuer_id=? AND metric=? AND period_end=? AND action='retracted'
                          AND ABS(old_value - ?) <= MAX(1, ABS(?) * 1e-9)""", (iid, x["metric"], x["periodEnd"], val, val)).fetchone():
            if run_changes is not None:
                run_changes.append(("figure", label, "rejected", None, val, "retracted earlier by the current extractor - not re-imported from the older engine"))
            continue
        con.execute(
            """INSERT INTO fin_fact(issuer_id,metric,label,period_start,period_end,duration,months,fiscal_year,fiscal_period,value,currency,scale_reported,basis,
               filing_id,doc_key,source_id,source_url,page,table_ref,method,ocr,comparative,published_at,extracted_at,first_seen,last_confirmed,note)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (iid, x["metric"], x.get("label"), x.get("periodStart"), x["periodEnd"], x["duration"], x.get("months"), x.get("fiscalYear"), x.get("fiscalPeriod"),
             val, x.get("currency") or doc.get("currency") or "", scale, basis, fid, doc_key, source_id, furl or x.get("sourceUrl"), x.get("page"),
             x.get("ref"), x.get("method"), 1 if x.get("ocr") else 0, 1 if x.get("comparative") else 0, x.get("publishedAt") or x.get("sourceUpdated"),
             x.get("extractedAt") or now_iso(), x.get("firstSeen") or now_iso(), x.get("lastConfirmed") or x.get("firstSeen") or now_iso(), x.get("note")))
        counts["facts_added"] += 1
        if run_changes is not None:
            run_changes.append(("figure", label, "added", None, val, x.get("ref")))
    for m in doc.get("missing", []):
        con.execute("INSERT INTO fin_missing(issuer_id,metric,period_end,reason,recorded_at) VALUES(?,?,?,?,?) ON CONFLICT DO UPDATE SET reason=excluded.reason",
                    (iid, m["metric"], m.get("periodEnd") or "", m.get("reason"), now_iso()))
    if doc.get("name"):
        con.execute("UPDATE issuer SET legal_name=COALESCE(legal_name, ?) WHERE id=?", (doc["name"], iid))
    if doc.get("currency"):
        con.execute("UPDATE issuer SET reporting_currency=COALESCE(reporting_currency, ?) WHERE id=?", (doc["currency"], iid))
    lc = doc.get("lastCheck") or {}
    if lc.get("attemptedAt"):
        _fresh(con, iid, "financials", lc.get("attemptedAt"), lc.get("succeededAt"), lc.get("result"), lc.get("error"),
               changed=lc.get("succeededAt") if lc.get("result") == "changed" else None)
    return counts


def _fresh(con, iid, domain, attempt, success, result, error=None, changed=None):
    con.execute(
        """INSERT INTO freshness(issuer_id,domain,last_attempt,last_success,last_change,last_result,last_error) VALUES(?,?,?,?,?,?,?)
           ON CONFLICT(issuer_id,domain) DO UPDATE SET last_attempt=MAX(COALESCE(freshness.last_attempt,''),excluded.last_attempt),
           last_success=COALESCE(MAX(COALESCE(freshness.last_success,''),COALESCE(excluded.last_success,'')),freshness.last_success),
           last_change=COALESCE(excluded.last_change, freshness.last_change), last_result=excluded.last_result, last_error=excluded.last_error""",
        (iid, domain, attempt, success, changed, result, error))


def import_issuer_docs(con):
    out = {}
    for p in sorted(glob.glob(os.path.join(ROOT, "data", "issuers", "*.json"))):
        doc = _load(p)
        if not db.row("SELECT id FROM issuer WHERE id=?", (doc["issuerId"],)) and not con.execute("SELECT 1 FROM issuer WHERE id=?", (doc["issuerId"],)).fetchone():
            continue
        src = doc.get("source") or {}
        sid = db.add_source("legacy-import", "legacy-import", src.get("url"), f"Imported from engine file data/issuers/{os.path.basename(p)} ({src.get('label')})",
                            retrieved_at=(doc.get("lastCheck") or {}).get("succeededAt"), con=con)
        out[doc["issuerId"]] = merge_legacy_doc(con, doc, sid)
    return out


SNAP_METRIC = {"rev": "revenue", "gp": "grossProfit", "op": "opProfit", "npOwners": "npOwners", "npCont": "npCont", "npDisc": "npDisc", "cfo": "cfo", "capex": "capex"}
SNAP_LABEL = {"revenue": "Revenue", "grossProfit": "Gross profit", "opProfit": "Operating profit", "npOwners": "Net profit attributable to shareholders",
              "npCont": "Net profit from continuing operations (incl. NCI)", "npDisc": "Net profit from discontinued operations", "cfo": "Net cash from operating activities", "capex": "Capital expenditure"}


def import_snapshot(con):
    p = os.path.join(ROOT, "data", "snapshot", "stc-mobily.json")
    if not os.path.exists(p):
        return 0
    d = _load(p)
    saved = d.get("savedAt") + "T00:00:00Z"
    n = 0
    ids = {"stc": "SA-7010", "mobily": "SA-7020"}
    pxk = {"stc": "stc", "mobily": "mob"}
    for key, c in d["fin"]["companies"].items():
        iid = ids[key]
        srcs = c.get("sources") or []
        s0 = srcs[0] if srcs else {}
        sid = db.add_source("manual", "legacy-import", s0.get("url"), "Saved stc/Mobily analysis (data/snapshot/stc-mobily.json): " + d.get("note", ""), retrieved_at=saved, con=con)
        con.execute("UPDATE issuer SET legal_name=?, description=COALESCE(description, ?), description_source_id=COALESCE(description_source_id, ?), fye_month=12, reporting_currency='SAR', updated_at=? WHERE id=?",
                    (c.get("legal"), c.get("desc"), sid, now_iso(), iid))
        if c.get("sharesM"):
            con.execute("INSERT OR IGNORE INTO share_count(issuer_id,as_of,shares,kind,source_label,source_url) VALUES(?,?,?,?,?,?)",
                        (iid, "2025-12-31", c["sharesM"] * 1e6, "issued" if key == "stc" else "weighted-average", c.get("sharesNote"), s0.get("url")))
        ref = "; ".join(f"{s['id']}: {s['label']}" for s in srcs)
        for yr, vals in (c.get("fy") or {}).items():
            for k, v in vals.items():
                if k not in SNAP_METRIC or v is None or isinstance(v, (dict, str)):
                    continue
                m = SNAP_METRIC[k]
                note = (c.get("restated") or {}).get(yr)
                con.execute(
                    """INSERT OR IGNORE INTO fin_fact(issuer_id,metric,label,period_start,period_end,duration,months,fiscal_year,fiscal_period,value,currency,scale_reported,basis,
                       doc_key,source_id,source_url,table_ref,method,published_at,extracted_at,first_seen,last_confirmed,note)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (iid, m, SNAP_LABEL[m], f"{yr}-01-01", f"{yr}-12-31", "FY", 12, int(yr), "FY", abs(v) * 1000 if m == "capex" else v * 1000, "SAR", 1000, "consolidated",
                     "snapshot:stc-mobily-v1", sid, s0.get("url"), ref, "Hand-verified from annual reports and audited statements (saved analysis v1)",
                     None, saved, saved, saved, note))
                n += 1
        # prices: original Yahoo series saved with the analysis (dates kept)
        lst = con.execute("SELECT id FROM listing WHERE issuer_id=? ORDER BY is_primary DESC LIMIT 1", (iid,)).fetchone()
        px = d["px"].get(pxk[key])
        if lst and px:
            psid = db.add_source("yahoo", "history", f"https://finance.yahoo.com/quote/{c.get('yahoo')}/history", f"Daily prices saved with the stc/Mobily analysis (Yahoo Finance, to {px['d'][-1]})", retrieved_at=saved, con=con)
            for dd, cc, aa in zip(px["d"], px["c"], px["a"]):
                con.execute("INSERT OR IGNORE INTO price_bar(listing_id,d,close,adj_close,provider,source_id,first_seen) VALUES(?,?,?,?,?,?,?)", (lst[0], dd, cc, aa, "yahoo", psid, saved))
            for dd, amt in px.get("div", []):
                con.execute("INSERT OR IGNORE INTO corporate_action(listing_id,d,kind,value,detail,provider,source_id) VALUES(?,?,?,?,?,?,?)", (lst[0], dd, "dividend", amt, f"Cash dividend {amt} SAR", "yahoo", psid))
    return n


def import_runs(con):
    p = os.path.join(ROOT, "data", "runs.jsonl")
    if not os.path.exists(p):
        return 0
    n = 0
    with open(p, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            for s in r.get("sources", []):
                iid = s.get("issuerId")
                if not iid or not con.execute("SELECT 1 FROM issuer WHERE id=?", (iid,)).fetchone():
                    continue
                rid = f"legacy-{r['id']}-{iid}"
                text = f"{s.get('result')}: {s.get('added', 0)} figures added, {s.get('changed', 0)} changed, {s.get('unchanged', 0)} unchanged; filings found {s.get('filingsFound', 0)} (new {s.get('filingsNew', 0)}). Source: {s.get('label')}"
                if s.get("error"):
                    text += f" Error: {s['error']}"
                con.execute("INSERT OR IGNORE INTO extraction_run(id,issuer_id,scope,status,started_at,finished_at,summary_text,summary) VALUES(?,?,?,?,?,?,?,?)",
                            (rid, iid, "legacy-import", "done" if s.get("ok") else "failed", s.get("attemptedAt"), s.get("finishedAt"), text, json.dumps(s)))
                n += 1
    return n


SEED = os.path.join(ROOT, "data", "seed")


def materialize_seed():
    """A fresh clone carries its starting data in data/seed/ (versioned). The running installation and the legacy
    engine read and rewrite data/listings, data/issuers, data/snapshot and config/tracked.json, which are local and
    not versioned: copy each seed file there only when it does not exist yet, so local data is never overwritten."""
    import shutil
    copied = 0
    for sub in ("listings", "issuers", "snapshot"):
        src = os.path.join(SEED, sub)
        if not os.path.isdir(src):
            continue
        dst = os.path.join(ROOT, "data", sub)
        os.makedirs(dst, exist_ok=True)
        for name in os.listdir(src):
            if not os.path.exists(os.path.join(dst, name)):
                shutil.copy2(os.path.join(src, name), os.path.join(dst, name))
                copied += 1
    tracked, example = os.path.join(ROOT, "config", "tracked.json"), os.path.join(ROOT, "config", "tracked.example.json")
    if not os.path.exists(tracked) and os.path.exists(example):
        shutil.copy2(example, tracked)
        copied += 1
    return copied


def run():
    materialize_seed()
    db.init()
    con = db.conn()
    with db.write_lock():
        refdata.seed(con)
        a = import_listings(con)
        con.commit()
        b = import_issuer_docs(con)
        c = import_snapshot(con)
        e = import_runs(con)
        con.commit()
    db.kv_set("legacy_import", {"at": now_iso(), "listings": a, "issuers": list(b), "snapshotFacts": c, "runs": e})
    return {"listings": a, "issuerDocs": b, "snapshotFacts": c, "runs": e}


if __name__ == "__main__":
    print(run())
