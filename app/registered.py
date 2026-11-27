"""Registered investor-relations pages (config/issuer-sources.json) read in Python.

Replaces the PowerShell engine's document listing for these issuers (it re-downloaded and re-read every PDF on each
run, ~4-12 minutes). The registration's own rules are applied exactly as the engine applied them:
  * pages: URL templates; '{year}' is expanded for the requested years
  * documents: ordered patterns matched against the link URL + text (preferred document set first)
  * periodPattern / periodIn: the period is read from each link's text ('linkText') or from the nearest period heading
    above the link; a link without a year takes the year of the page filter it was listed on
Returned documents use the same dictionaries as discovery.classify(), so filing upsert, extraction, versioning,
hash-based skipping and cached OCR are shared with automatically discovered sources.
"""
import html as htmlmod
import re
from calendar import monthrange
from datetime import date
from urllib.parse import urljoin

from . import discovery, net
from .providers.legacy_engine import registered_ir

DEFAULT_PERIOD = r"\b(Q[1-4]|FY)\s*(20\d\d)\b"


def _text(h):
    return re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", " ", h or ""))).strip()


def _period(token, year, fye):
    """('9M', 2026) -> ('Q3', '2026-09-30', 9); fiscal-year aware."""
    pp = (token or "").upper().replace(" ", "")
    m = re.match(r"^([1-4])Q$", pp)
    if m:
        pp = "Q" + m.group(1)
    pp = {"H1": "Q2", "6M": "Q2", "9M": "Q3", "3M": "Q1", "12M": "FY", "Q4": "FY", "FULLYEAR": "FY", "ANNUAL": "FY"}.get(pp, pp)
    if pp == "FY":
        return "FY", date(year, fye, monthrange(year, fye)[1]).isoformat(), 12
    m = re.match(r"^Q([1-3])$", pp)
    if not m:
        return None
    q = int(m.group(1))
    mo = (fye + 3 * q - 1) % 12 + 1
    y = year if mo <= fye or fye == 12 else year - 1
    return f"Q{q}", date(y, mo, monthrange(y, mo)[1]).isoformat(), 3 * q


def registration(iid):
    return registered_ir().get(iid)


def page_urls(reg, years):
    out = []
    for pt in reg.get("pages") or [reg.get("page")]:
        if not pt:
            continue
        if "{year}" in pt:
            out += [(pt.replace("{year}", str(y)), y) for y in years]
        else:
            out.append((pt, None))
    return list(dict.fromkeys(out))


def list_documents(iid, years, log=lambda m: None):
    """Statement documents listed on the registered pages for the given years.
    Returns (docs, pages_read, errors). Each doc: discovery-style dict plus 'set_rank' (preferred document set = 0)."""
    reg = registration(iid)
    if not reg:
        return [], [], ["no registered investor-relations page for this issuer"]
    fye = int(reg.get("fyeMonth") or 12)
    prx = re.compile(reg.get("periodPattern") or DEFAULT_PERIOD, re.I)
    specs = reg.get("documents") or [{"pattern": reg.get("documentPattern") or r"\.pdf", "label": reg.get("documentLabel"), "basis": reg.get("basis")}]
    docs, read, errors = {}, [], []
    for url, page_year in page_urls(reg, years):
        try:
            r = net.get(url, timeout=30)
        except net.FetchError as e:
            errors.append(f"{url}: {e}")
            continue
        if r.status_code != 200:
            errors.append(f"{url}: HTTP {r.status_code}")
            continue
        h = r.text
        read.append(url)
        items = []
        if reg.get("periodIn") == "linkText":
            for m in re.finditer(r'(?is)<a[^>]+href="\s*([^"]+?\.pdf[^"]*)"[^>]*>(.*?)</a>', h):
                txt = _text(m.group(2))
                pm = prx.search(txt)
                if pm:
                    items.append((pm.group(1), pm.group(2) if pm.lastindex and pm.lastindex >= 2 else None, m.group(1), txt))
        else:
            cur = None
            for m in re.finditer(r"(?i)(" + prx.pattern + r")|href=\"([^\"]+\.pdf[^\"]*)\"", h):
                if m.group(1):
                    pm = prx.search(m.group(1))
                    cur = (pm.group(1), pm.group(2) if pm.lastindex and pm.lastindex >= 2 else None)
                    continue
                href = m.group(m.lastindex)
                if cur:
                    items.append((cur[0], cur[1], href, ""))
        for tok, yr, href, txt in items:
            year = int(yr) if yr else page_year
            if not year:
                continue
            per = _period(tok, year, fye)
            if not per:
                continue
            fp, pend, months = per
            absu = urljoin(url, htmlmod.unescape(href.strip()))
            for rank, spec in enumerate(specs):
                if re.search(spec.get("pattern") or r"\.pdf", f"{absu} {txt}", re.I):
                    c = discovery.classify(f"{fp} {year} {spec.get('label') or ''} {txt}", absu)
                    kind = "earnings-release" if re.search(r"release|results\s+summary|presentation", spec.get("label") or spec.get("pattern") or "", re.I) else "statements"
                    c.update({"kind": kind, "period_end": pend, "months": months, "quarter": None if fp == "FY" else int(fp[1]),
                              "year": int(pend[:4]), "found_on": url, "set_rank": rank, "basis_label": spec.get("basis"),
                              "is_annual": months == 12, "score": c.get("score", 0) - 20 * rank,
                              "title": f"{fp} {year} - {spec.get('label') or 'financial statements'}"})
                    c.pop("period_basis", None)
                    if c.get("consolidated") is None and re.search(r"consolidat", spec.get("basis") or spec.get("label") or "", re.I):
                        c["consolidated"] = True
                    if absu not in docs or rank < docs[absu]["set_rank"]:
                        docs[absu] = c
                    break
    log(f"registered pages read: {len(read)}; statement documents listed: {len(docs)}")
    return list(docs.values()), read, errors
