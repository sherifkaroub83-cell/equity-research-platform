"""UAE coverage: the ADX company directory, and per-exchange coverage notes (ADX, DFM, Nasdaq Dubai).

ADX's own company list is served by an API that needs a token issued to its website (anonymous requests: 401) and
adx.ae blocks scripted requests, so the ADX roster comes from stockanalysis.com's ADX stock list - a third-party
source, labelled as such, with its retrieval time. A company already in the desk (another UAE exchange, or a
cross-listing such as Orascom Construction from EGX) gets a separate ADX listing under the same issuer: financials
are shared, prices are per listing in that listing's trading currency.

The import never changes the membership of an existing market job: jobs snapshot their companies when created.
"""
import json
import os
import re

from . import db, importer, net
from .db import ROOT, now_iso

SA_LIST = "https://stockanalysis.com/list/abu-dhabi-securities-exchange/"
SEGMENTS = {
    "AE-ADX": {"segments": ["Main Market", "Second Market", "Growth Market"], "note": "ADX lists equities on its Main, Second and Growth markets. The roster source does not say which segment each company trades on, so companies are shown under ADX without a segment."},
    "AE-DFM": {"segments": ["Main Market", "Growth Market"], "note": "DFM's directory covers its Main Market equities; Growth Market companies are included where DFM lists them as equities."},
    "AE-NASDAQDUBAI": {"segments": ["Equities"], "note": "Nasdaq Dubai equities as carried in DFM's combined directory (DFM operates Nasdaq Dubai's trading platform)."},
}
LEGAL = r"\b(p\.?\s?j\.?\s?s\.?\s?c\.?|pjsc|psc|plc|p\.l\.c\.|company|co\.?|limited|ltd\.?|holding|holdings|group|the|s\.a\.o\.g|q\.p\.s\.c)\b"


def norm(n):
    n = (n or "").lower().replace("&", " and ")
    n = re.sub(LEGAL, " ", n)
    return re.sub(r"[^a-z0-9]+", " ", n).strip()


def parse_list(data):
    """stockanalysis list page data -> [{ticker, name, price, market_cap}]"""
    out = []
    for x in data.get("stockData") or []:
        s = x.get("s") or ""
        if not s.lower().startswith("adx/") or x.get("subtype") not in (None, "stock"):
            continue
        out.append({"ticker": s.split("/", 1)[1].upper(), "name": (x.get("n") or "").strip(), "price": x.get("price"), "market_cap": x.get("marketCap")})
    return out


def import_adx(rows=None, dry_run=False):
    """Add ADX listings. Returns a report; with dry_run nothing is written."""
    from .ipos import _sk_data
    source = {"url": SA_LIST, "label": "stockanalysis.com - ADX stock list (third-party; ADX's own list needs a website-issued token)"}
    if rows is None:
        rows = parse_list(_sk_data("/list/abu-dhabi-securities-exchange/"))
    con = db.conn()
    existing_adx = {r["ticker"]: r for r in db.rows("SELECT * FROM listing WHERE exchange_code='AE-ADX' AND ticker IS NOT NULL")}
    ae_issuers = {}
    for r in db.rows("SELECT i.id, i.name, i.legal_name FROM issuer i WHERE i.market='AE'"):
        for n in (r["name"], r["legal_name"]):
            if n:
                ae_issuers.setdefault(norm(n), r["id"])
    rep = {"source": source, "rows": len(rows), "added_issuers": 0, "added_listings": 0, "linked_existing_issuer": [], "already_listed": 0, "skipped": []}
    if dry_run:
        for x in rows:
            if x["ticker"] in existing_adx:
                rep["already_listed"] += 1
            elif norm(x["name"]) in ae_issuers:
                rep["linked_existing_issuer"].append(f"{x['name']} -> {ae_issuers[norm(x['name'])]}")
            else:
                rep["added_issuers"] += 1
        return rep
    with db.write_lock():
        sid = db.add_source("stockanalysis", "roster", SA_LIST, source["label"], note=f"{len(rows)} ADX stocks", con=con)
        for x in rows:
            t = x["ticker"]
            if t in existing_adx:
                con.execute("UPDATE listing SET last_seen=? WHERE id=?", (now_iso(), existing_adx[t]["id"]))
                rep["already_listed"] += 1
                continue
            iid = ae_issuers.get(norm(x["name"]))
            if iid:
                rep["linked_existing_issuer"].append(f"{x['name']} -> {iid}")
            else:
                iid = f"AE-{t}"
                if db.scalar("SELECT 1 FROM issuer WHERE id=?", (iid,)):
                    iid = f"AE-ADX-{t}"
                con.execute("""INSERT INTO issuer(id,market,name,kind,created_at,updated_at) VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING""",
                            (iid, "AE", x["name"], importer.kind_for(x["name"], None), now_iso(), now_iso()))
                rep["added_issuers"] += 1
            con.execute("""INSERT INTO listing(issuer_id,exchange_code,ticker,name,sec_type,currency,roster_key,roster_source_id,symbols,first_seen,last_seen,is_primary)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,1) ON CONFLICT(roster_key) DO UPDATE SET last_seen=excluded.last_seen""",
                        (iid, "AE-ADX", t, x["name"], "Ordinary shares", "AED", f"AE-ADX:{t}", sid, json.dumps({"stockanalysis": f"adx/{t.lower()}"}), now_iso(), now_iso()))
            rep["added_listings"] += 1
        con.commit()
    db.kv_set("roster_coverage:AE-ADX", {"status": "partial", "at": now_iso(), "rows": len(rows), "source": source,
                                         "note": "Actively traded ADX stocks from a third-party list; ISINs and segments are not in the source. ADX's official list could not be retrieved (token-protected API, Cloudflare block)."})
    return rep


def coverage(code):
    """Roster coverage for one exchange: from the roster file's own coverage note, or the ADX import record."""
    c = db.kv_get(f"roster_coverage:{code}")
    if not c:
        p = os.path.join(ROOT, "data", "listings", f"{code}.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8-sig") as f:
                d = json.load(f)
            c = {**(d.get("coverage") or {}), "at": d.get("retrievedAt"), "source": d.get("source")}
    out = dict(c or {})
    out.update(SEGMENTS.get(code, {}))
    return out or None
