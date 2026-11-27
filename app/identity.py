"""Issuer / listing identity resolution that does not depend on one provider page.

Evidence, strongest first:
  1. the issuer's own pages (website, registered investor-relations page, saved reporting sources) that print the
     listing's ISIN next to an exchange ticker and trading currency ("EGX ISIN Code / EGX Ticker / EGX Currency");
  2. a data provider's company page that prints the same ISIN;
  3. a data provider's quote page whose full company name, exchange and trading currency all match the listing
     (provider shows no ISIN) - recorded as the weaker 'name + exchange + currency' match.

Kept distinct: issuer identity (ISIN-keyed listing), exchange ticker, provider symbol, trading currency, reporting currency.
Every verified mapping is stored in listing.resolution with its source URL and the quoted text, and reused next run.
"""
import html as htmlmod
import json
import os
import re
from urllib.parse import urljoin

from . import db, net
from .db import now_iso

ISIN_RX = re.compile(r"\b([A-Z]{2}[A-Z0-9]{9}\d)\b")
# exchange words as issuers print them -> exchange code in this database
EXCHANGE_WORDS = [
    ("EG-EGX", r"\begx\b|egyptian\s+exchange|egyptian\s+stock\s+exchange|cairo\s*(&|and)?\s*alexandria|البورصة\s+المصرية"),
    ("AE-ADX", r"\badx\b|abu\s+dhabi\s+securities|abu\s+dhabi\s+exchange|سوق\s+أبوظبي"),
    ("AE-DFM", r"\bdfm\b|dubai\s+financial\s+market|سوق\s+دبي"),
    ("AE-NASDAQDUBAI", r"nasdaq\s+dubai"),
    ("SA-MAIN", r"tadawul|saudi\s+exchange|تداول"),
    ("US-NYSE", r"\bnyse\b|new\s+york\s+stock\s+exchange"),
    ("US-NASDAQ", r"(?<!dubai\s)\bnasdaq\b(?!\s+dubai)"),
]
CURRENCIES = ("EGP", "AED", "USD", "SAR", "EUR", "GBP", "KWD", "QAR")


def _lines(h):
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", h, flags=re.S | re.I)
    t = re.sub(r"<(br|/p|/div|/li|/dt|/dd|/tr|/td|/th|/h\d)[^>]*>", "\n", t, flags=re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    t = htmlmod.unescape(t)
    return [re.sub(r"\s+", " ", x).strip() for x in t.split("\n") if x.strip()]


def _exchange_of(text):
    tl = text.lower()
    for code, rx in EXCHANGE_WORDS:
        if re.search(rx, tl):
            return code
    return None


def listings_on_page(h, url):
    """Listing facts an issuer prints about its own shares, grouped by exchange:
    {exchange_code: {'isin':..,'ticker':..,'currency':.., 'quote': 'EGX ISIN Code: EGS95001C011 ...'}}.
    Works for label/value pairs ('EGX Ticker' / 'ORAS'), 'ISIN: X' lines and small stock-information tables."""
    lines = _lines(h)
    out = {}
    for i, ln in enumerate(lines):
        low = ln.lower()
        kind = "isin" if "isin" in low else "ticker" if re.search(r"ticker|symbol|trading\s+code|stock\s+code|رمز", low) else "currency" if re.search(r"currency|العملة", low) else None
        if not kind:
            continue
        # value on the same line after ':' or on the next line
        val = None
        m = re.search(r"[:：]\s*(\S.*)$", ln)
        if m:
            val = m.group(1).strip()
        elif i + 1 < len(lines) and len(lines[i + 1]) <= 40:
            val = lines[i + 1]
        if not val:
            continue
        ex = _exchange_of(ln) or (_exchange_of(lines[i - 1]) if i and len(lines[i - 1]) <= 60 else None) or "_"
        rec = out.setdefault(ex, {"quote": []})
        if kind == "isin":
            mi = ISIN_RX.search(val.upper())
            if mi:
                rec["isin"] = mi.group(1)
                rec["quote"].append(f"{ln}: {mi.group(1)}" if not m else ln)
        elif kind == "ticker":
            mt = re.match(r"^([A-Z][A-Z0-9.\-]{0,11})\b", val.strip())
            if mt and mt.group(1) not in ("ISIN", "N", "NA"):
                rec["ticker"] = mt.group(1)
                rec["quote"].append(f"{ln}: {mt.group(1)}" if not m else ln)
        elif kind == "currency":
            mc = re.search(r"\b(" + "|".join(CURRENCIES) + r")\b", val.upper())
            if mc:
                rec["currency"] = mc.group(1)
                rec["quote"].append(f"{ln}: {mc.group(1)}" if not m else ln)
    for ex, rec in out.items():
        rec["quote"] = " · ".join(dict.fromkeys(rec["quote"]))[:400]
        rec["url"] = url
    return {ex: r for ex, r in out.items() if r.get("isin") or r.get("ticker")}


def issuer_pages(iss):
    """Pages that belong to the issuer: verified website, registered IR source pages, saved reporting sources."""
    urls = []
    if iss.get("website"):
        w = iss["website"] if iss["website"].startswith("http") else "https://" + iss["website"]
        urls.append(w)
    for name in ("issuer-sources.json", "issuer-pages.json"):   # registered investor-relations / official pages, keyed by issuer id
        try:
            with open(os.path.join(db.ROOT, "config", name), encoding="utf-8") as fh:
                it = json.load(fh).get(iss["id"])
        except (OSError, ValueError):
            it = None
        if isinstance(it, dict):
            for k in ("page", "url", "leadership", "ownership"):
                if isinstance(it.get(k), str) and it[k].startswith("http"):
                    urls.append(it[k])
    for r in db.rows("SELECT url FROM reporting_source WHERE issuer_id=? AND status IN ('verified','user')", (iss["id"],)):
        urls.append(r["url"])
    for r in db.rows("SELECT DISTINCT source_page FROM filing WHERE issuer_id=? AND source_page IS NOT NULL", (iss["id"],)):
        urls.append(r["source_page"])
    return list(dict.fromkeys(u for u in urls if u))


def _site_root(u):
    m = re.match(r"(https?://[^/]+)", u)
    return m.group(1) + "/" if m else None


STOCK_INFO_WORDS = re.compile(r"investor|stock|share|isin|ticker|listing|المستثمر|السهم", re.I)


def find_issuer_listing_facts(iss, log=lambda m: None, max_pages=8):
    """Search the issuer's own pages for printed listing facts. Returns (facts_by_exchange, pages_read)."""
    seeds = issuer_pages(iss)
    roots = list(dict.fromkeys(filter(None, (_site_root(u) for u in seeds))))
    queue = list(dict.fromkeys(seeds + roots))
    seen, read = set(), []
    facts = {}
    while queue and len(read) < max_pages:
        u = queue.pop(0)
        if u in seen:
            continue
        seen.add(u)
        try:
            r = net.get(u, timeout=25)
        except net.FetchError as e:
            log(f"{u}: {e}")
            continue
        if r.status_code != 200 or "html" not in r.headers.get("content-type", "html"):
            log(f"{u}: HTTP {r.status_code}")
            continue
        h = r.text
        read.append(u)
        for ex, rec in listings_on_page(h, u).items():
            facts.setdefault(ex, rec)
        if any(rec.get("isin") for rec in facts.values()):
            break
        # follow the site's own investor / stock-information links (same host only)
        root = _site_root(u)
        for m in re.finditer(r'<a\b[^>]*href="([^"#]+)"[^>]*>(.*?)</a>', h, re.I | re.S):
            href, text = m.group(1), re.sub(r"<[^>]+>", " ", m.group(2))
            full = urljoin(u, href)
            if root and full.startswith(root) and STOCK_INFO_WORDS.search(f"{text} {href}") and not re.search(r"\.(pdf|jpg|png|zip)(\?|$)", full, re.I) and full not in seen:
                queue.append(full)
    return facts, read


def record(listing_id, key, evidence):
    """Persist one verified mapping (exchange ticker, provider symbol, ...) with its evidence in listing.resolution."""
    l = db.row("SELECT resolution FROM listing WHERE id=?", (listing_id,))
    res = json.loads(l["resolution"] or "{}") if l else {}
    res[key] = dict(evidence, at=now_iso())
    con = db.conn()
    with db.write_lock():
        con.execute("UPDATE listing SET resolution=? WHERE id=?", (json.dumps(res), listing_id))
        con.commit()


def add_other_listings(iss, primary, facts, run=None):
    """Listings the issuer itself reports on other exchanges are stored as secondary listings (not counted in market
    directories, never used for the primary quote) so their ISIN/ticker/currency stay distinct."""
    con = db.conn()
    added = []
    with db.write_lock():
        for ex, rec in facts.items():
            if ex in ("_", primary["exchange_code"]) or not rec.get("isin"):
                continue
            if not con.execute("SELECT 1 FROM exchange WHERE code=?", (ex,)).fetchone():
                continue
            if con.execute("SELECT 1 FROM listing WHERE issuer_id=? AND (isin=? OR exchange_code=?)", (iss["id"], rec["isin"], ex)).fetchone():
                continue
            con.execute("""INSERT INTO listing(issuer_id, exchange_code, ticker, isin, name, sec_type, currency, status, roster_key, resolution, first_seen, last_seen, is_primary)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,0)""",
                        (iss["id"], ex, rec.get("ticker"), rec["isin"], primary["name"], primary.get("sec_type"), rec.get("currency"), "listed",
                         f"issuer:{ex}:{rec['isin']}", json.dumps({"listing": {"method": "published by the issuer", "url": rec["url"], "quote": rec["quote"], "at": now_iso()}}),
                         now_iso(), now_iso()))
            added.append(f"{ex.split('-', 1)[1]} {rec.get('ticker') or ''} ({rec['isin']}, {rec.get('currency') or 'currency n/a'})")
        con.commit()
    return added
