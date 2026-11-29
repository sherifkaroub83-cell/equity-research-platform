"""Listed-company directories: download every roster source, classify each instrument, reconcile with the stored
listings, and record what was checked.

Sources per exchange (official first; alternatives are named as such and dated):
  US      NasdaqTrader symbol directory (nasdaqlisted.txt, otherlisted.txt; official, daily) for Nasdaq, NYSE,
          NYSE American, NYSE Arca, Cboe BZX and IEX; SEC company_tickers_exchange.json for the issuer (CIK) behind each
          ticker and as a cross-check (it also lists TXSE and Cboe tickers)
  EG      EGX listed-stocks page saved from a browser into data/inbox (official; egx.com.eg blocks scripted access);
          Twelve Data reference list for EGX (third-party, keyed by ISIN) - it carries the SME-market companies the
          main-market page does not
  SA      Saudi Exchange securities list saved from a browser into data/inbox (official, Main + Nomu);
          Twelve Data reference list for Tadawul (third-party) for listings added since that file
  AE-DFM / Nasdaq Dubai   DFM listed-securities service (official, live, includes Nasdaq Dubai and active flags)
  AE-ADX  stockanalysis.com ADX list and Twelve Data ADX list (both third-party; ADX's own list is token-protected)

Rules
* Match on stable identifiers: ISIN where the source gives one, otherwise ticker on that venue (US: ticker, then the
  SEC CIK to keep share classes of one issuer together and to follow a move between US exchanges).
* Nothing is deleted. A listing missing from a download is reported as unconfirmed, never marked delisted; a status
  changes only when a source states it (DFM's Active flag) and the evidence is stored on the listing.
* Existing financials, prices, mappings and history stay attached: rows are updated in place, new names become aliases.
* Every issuer gets one primary listing in its own market (its main share class), which is what the directory, search
  and price refresh use; other classes stay attached to the same issuer.
"""
import glob
import html as htmlmod
import json
import sqlite3
import os
import re
import threading
import time
import traceback
from datetime import datetime, timezone

from . import activity, db, net
from .db import ROOT, now_iso

INBOX = os.path.join(ROOT, "data", "inbox")
TWELVE = "https://api.twelvedata.com/stocks"
EQUITY = ("equity", "equity-class", "depositary-receipt")
MARKET_EXCHANGES = {"EG": ["EG-EGX"], "SA": ["SA-MAIN", "SA-NOMU"], "AE": ["AE-ADX", "AE-DFM", "AE-NASDAQDUBAI"],
                    "US": ["US-NASDAQ", "US-NYSE", "US-NYSEAMERICAN", "US-NYSEARCA", "US-CBOE", "US-IEX", "US-TXSE"]}
CURRENCY = {"EG": "EGP", "SA": "SAR", "AE": "AED", "US": "USD"}
US_CODES = {"N": "US-NYSE", "A": "US-NYSEAMERICAN", "P": "US-NYSEARCA", "Z": "US-CBOE", "V": "US-IEX", "Q": "US-NASDAQ"}
NASDAQ_TIER = {"Q": "Global Select Market", "G": "Global Market", "S": "Capital Market"}
VERIFIED = os.path.join(ROOT, "config", "identity-verified.json")
INTERVAL_DAYS = 7
_lock = threading.Lock()
_active = {}


# ---------------------------------------------------------------------------------------------- classification
def classify_us(name, etf=False, test=False):
    """Instrument type from the NasdaqTrader security name. Exclusions are explicit; a plain company name (common on NYSE,
    e.g. 'Visa Inc.') is equity by default."""
    n = (name or "").lower()
    if test:
        return "test"
    if etf:
        return "etf"
    if re.search(r"\bwarrants?\b", n):
        return "warrant"
    if re.search(r"\brights?\b", n) and "common" not in n and "voting" not in n:
        return "right"
    if re.search(r"\bunits?\b", n) and not re.search(r"limited partner|common units|partnership units|depositary units", n):
        return "unit"
    if re.search(r"american depositary|american depository|global depositary|\bads\b|\badr\b|depositary receipt", n) and "preferred" not in n:
        return "depositary-receipt"
    if re.search(r"preferred|preference (shares|securities)|\bpfd\b|depositary shares|trust preferred", n):
        return "preferred"
    if re.search(r"\bnotes?\b|debentures|\bbonds?\b|\bdue \d{4}\b|\bdue [a-z]+ \d{1,2},? \d{4}|\betns?\b|% senior|subordinated|\bstrats\b|\bzones\b|tennessee valley|fixed[- ]income securities", n):
        return "debt"
    if re.search(r"american depositary|american depository|\bads\b|\badr\b|depositary receipt", n):
        return "depositary-receipt"
    if re.search(r"\bclass [a-e]\b", n):
        return "equity-class"
    if re.search(r"closed[- ]end|\bfund\b|municipal|\betn\b|(gold|silver|platinum|palladium|bitcoin|ether(eum)?|commodity|oil) trust", n):
        return "fund"
    if re.search(r"\btrust\b", n) and "reit" not in n and "realty" not in n and (
            re.search(r"income|dividend|opportunit|strategic|enhanced|premium|yield|credit|infrastructure|utilit|global equity|tax[- ]advantaged|capital and income|multi[- ]sector|floating rate|total return", n)
            or re.search(r"blackrock|nuveen|eaton vance|pimco|western asset|calamos|cohen & steers|gabelli|kayne|invesco|abrdn|aberdeen|templeton|john hancock|flaherty|tekla|liberty all-star|royce|clearbridge|doubleline|guggenheim|virtus|neuberger", n)):
        return "fund"
    return "equity"


def classify_name(name):
    n = (name or "").lower()
    if re.search(r"\bsukuk\b|perpetual|tier 1|\d+(\.\d+)?\s?%|\bbonds? due\b|\bnotes? due\b|صكوك", n):
        return "debt"
    if re.search(r"\betf\b|exchange traded fund|\bfund\b|صندوق", n):
        return "fund"
    if re.search(r"\breit\b|ريت", n):
        return "reit"
    if re.search(r"\bright", n) or "حقوق" in n:
        return "right"
    if "preferred" in n or "ممتاز" in n:
        return "preferred"
    return "equity"


def sec_type(instrument, name):
    if instrument == "depositary-receipt":
        return "Depositary receipt (ADR/ADS)"
    m = re.search(r"\bclass ([a-e])\b", (name or "").lower())
    if instrument == "equity-class" and m:
        return f"Class {m.group(1).upper()} shares"
    return "Common stock" if instrument == "equity" else "Ordinary shares"


# ---------------------------------------------------------------------------------------------- sources
class Row(dict):
    """source, exchange, segment, key, ticker, isin, name, name_ar, instrument, status, sector, url"""


CACHE = os.path.join(ROOT, "data", "cache", "rosters")


def _txt(url, fresh_hours=24, stale_days=3, check=None):
    """Roster files change once a day: reuse a copy younger than fresh_hours; on a failed or rejected download fall
    back to a copy up to stale_days old (the report names it). Never hammers a source that refuses."""
    os.makedirs(CACHE, exist_ok=True)
    p = os.path.join(CACHE, re.sub(r"[^A-Za-z0-9.]+", "_", url.split("//", 1)[1]))
    age = (time.time() - os.path.getmtime(p)) / 3600 if os.path.exists(p) else None
    if age is not None and age < fresh_hours:
        return open(p, encoding="utf-8", newline="").read(), f"cached copy from {datetime.fromtimestamp(os.path.getmtime(p), timezone.utc):%Y-%m-%d %H:%M} UTC"
    err = None
    try:
        r = net.get(url, timeout=60)
        if r.status_code != 200:
            raise net.FetchError(f"HTTP {r.status_code}", r.status_code, url)
        if check:
            check(r.text)
        open(p, "w", encoding="utf-8", newline="").write(r.text)
        return r.text, "downloaded"
    except Exception as e:
        err = e
    if age is not None and age < stale_days * 24:
        return open(p, encoding="utf-8", newline="").read(), f"download failed ({err}); using the copy from {datetime.fromtimestamp(os.path.getmtime(p), timezone.utc):%Y-%m-%d %H:%M} UTC"
    raise err


def _trailer(t):
    ls = [x for x in t.splitlines() if x.strip()]
    if len(ls) < 1000 or not ls[-1].startswith("File Creation Time"):
        raise net.FetchError("file looks truncated or is a bot-protection page (no file-creation trailer) - not used")


def src_nasdaqtrader():
    out = []
    t, how = _txt("https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt", check=_trailer)
    lines = [x for x in t.splitlines() if x.strip()]
    stamp = f"file created {lines[-1].split(':', 1)[1].strip().strip('|')} ({how})"
    for ln in lines[1:-1]:
        f = ln.split("|")
        if len(f) < 8:
            continue
        sym, name, cat, test, fin, _, etf = f[:7]
        out.append(Row(source="nasdaqtrader", exchange="US-NASDAQ", segment=NASDAQ_TIER.get(cat, cat), key=sym, ticker=sym, isin=None, name=name, name_ar=None,
                       instrument=classify_us(name, etf == "Y", test == "Y"), status="active", sector=None,
                       note={"D": "deficient", "E": "delinquent", "Q": "bankrupt", "G": "deficient and bankrupt", "H": "deficient and delinquent", "J": "delinquent and bankrupt", "K": "deficient, delinquent and bankrupt"}.get(fin),
                       url="https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt", stamp=stamp))
    t, how = _txt("https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt", check=_trailer)
    lines = [x for x in t.splitlines() if x.strip()]
    for ln in lines[1:-1]:
        f = ln.split("|")
        if len(f) < 8:
            continue
        sym, name, exch, cqs, etf, _, test = f[:7]
        ex = US_CODES.get(exch)
        if not ex:
            continue
        out.append(Row(source="nasdaqtrader", exchange=ex, segment=None, key=sym, ticker=sym, isin=None, name=name, name_ar=None,
                       instrument=classify_us(name, etf == "Y", test == "Y"), status="active", sector=None,
                       url="https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt", stamp=f"file created {lines[-1].split(':', 1)[1].strip().strip('|')} ({how})"))
    return out


_sec_cache = {}


def sec_map():
    """ticker -> (cik, name, exchange) from SEC's company_tickers_exchange.json."""
    if _sec_cache.get("at", 0) > time.time() - 3600:
        return _sec_cache["map"]
    from .providers.sec import ua
    r = net.get("https://www.sec.gov/files/company_tickers_exchange.json", ua=ua(), timeout=60)
    if r.status_code != 200:
        raise net.FetchError(f"SEC HTTP {r.status_code}", r.status_code, "company_tickers_exchange.json")
    j = r.json()
    m, order = {}, []
    for cik, name, ticker, exch in j["data"]:
        if ticker:
            k = ticker.upper().replace("-", ".")
            m[k] = (int(cik), name, exch)
            order.append((k, m[k]))
    _sec_cache.update(at=time.time(), map=m, order=order)
    return m


def _latest_inbox(pattern):
    fs = sorted(glob.glob(os.path.join(INBOX, pattern)), key=os.path.getmtime)
    return fs[-1] if fs else None


def src_egx_page():
    """EGX ListedStocks page saved from a browser (English; Arabic when an -ar- copy is saved too)."""
    p = _latest_inbox("EGX-ListedStocks-en-*.htm*")
    if not p:
        raise FileNotFoundError("no saved EGX listed-stocks page in data/inbox")
    h = _read(p)
    out = []
    for nm in re.finditer(r'(?i)_lblName"[^>]*>([\s\S]*?)</span>', h):
        m = re.compile(r'(?i)<td[^>]*>\s*(EG[A-Z0-9]{10})\s*</td>\s*<td[^>]*>([\s\S]*?)</td>').search(h, nm.end())
        if not m or m.start() - nm.end() > 6000:
            continue
        name = htmlmod.unescape(re.sub(r"<[^>]+>", " ", nm.group(1))).strip()
        sector = htmlmod.unescape(re.sub(r"<[^>]+>", " ", m.group(2))).strip()
        inst = classify_name(name)
        if "usd" in name.lower():
            inst = "equity-class"
        out.append(Row(source="egx-page", exchange="EG-EGX", segment="Main market", key=m.group(1), ticker=None, isin=m.group(1), name=" ".join(name.split()), name_ar=None,
                       instrument=inst, status="active", sector=sector, url="https://www.egx.com.eg/en/ListedStocks.aspx",
                       stamp=datetime.fromtimestamp(os.path.getmtime(p), timezone.utc).strftime("%Y-%m-%d %H:%M UTC") + f" (saved file {os.path.basename(p)})"))
    seen, uniq = set(), []
    for r in out:
        if r["isin"] not in seen:
            seen.add(r["isin"])
            uniq.append(r)
    if len(uniq) < 150:
        raise ValueError(f"only {len(uniq)} rows parsed from {os.path.basename(p)}")
    return uniq


def _read(p, as_json=False):
    with open(p, encoding="utf-8", errors="replace") as f:
        return json.load(f) if as_json else f.read()


def _num(x):
    try:
        return float(str(x).replace(",", "").strip())
    except ValueError:
        return None


def src_egx_sme_page():
    """EGX SMEs (Nile) market, from the market-watch page https://www.egx.com.eg/en/nilex.aspx (or /ar/Nilex.aspx).
    egx.com.eg serves a script challenge to scripted and automated clients, so the page comes from a browser:
      - a page saved with Ctrl+S into data/inbox as EGX-SME-*.html (rows, links and identifiers as shown), or
      - a dated capture data/inbox/EGX-SME-capture-<session>.json transcribed from the page.
    The page lists the securities that traded in a session - not companies without trades or suspended that day."""
    files = sorted(glob.glob(os.path.join(INBOX, "EGX-SME*.htm*")) + glob.glob(os.path.join(INBOX, "EGX-SME-capture-*.json")), key=os.path.getmtime)
    if not files:
        raise FileNotFoundError("no saved EGX SMEs market-watch page in data/inbox (open https://www.egx.com.eg/en/nilex.aspx in a browser and save it as EGX-SME-<date>.html)")
    p = files[-1]
    out = []
    # when the page was saved or captured: decides whether its session totals were final (after the close) or a running total
    saved_at = datetime.fromtimestamp(os.path.getmtime(p), timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    if p.endswith(".json"):
        cap = _read(p, True)
        session, stamp = cap.get("session"), f"session {cap.get('session')} ({os.path.basename(p)})"
        rows = [dict(zip(cap["columns"], r)) for r in cap["rows"]]
        url = cap.get("url")
    else:
        h = _read(p)
        m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", re.sub(r"<[^>]+>", " ", h))
        session = f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}" if m else None
        stamp, url = f"saved page {os.path.basename(p)}", "https://www.egx.com.eg/en/nilex.aspx"
        rows = []
        for tr in re.findall(r"(?is)<tr[^>]*>(.*?)</tr>", h):
            cells = re.findall(r"(?is)<td[^>]*>(.*?)</td>", tr)
            if len(cells) < 7:
                continue
            link = re.search(r'href="([^"]+)"', cells[0])
            name = htmlmod.unescape(re.sub(r"<[^>]+>", " ", cells[0])).strip()
            nums = [_num(htmlmod.unescape(re.sub(r"<[^>]+>", "", c))) for c in cells[1:8]]
            if not name or nums[1] is None:
                continue
            ident = re.search(r"(?:ISIN|isin|Code|code|symbol)=([A-Z0-9]+)", link.group(1)) if link else None
            rows.append({"name": " ".join(name.split()), "prev_close": nums[0], "close": nums[1], "change_pct": nums[2], "value_egp": nums[3], "volume": nums[4],
                         "trades": nums[5], "market_cap_egp_m": nums[6], "link": link.group(1) if link else None, "ident": ident.group(1) if ident else None})
    for r in rows:
        name = r["name"]
        right = re.match(r"(?i)subscription rights? of (.+?)(?:\s*-\s*\d+)?$", name)
        isin = r.get("ident") if r.get("ident") and re.fullmatch(r"EG[A-Z0-9]{10}", r["ident"] or "") else None
        out.append(Row(source="egx-sme-page", exchange="EG-EGX", segment="SMEs market (Nile)", key=isin or ("RIGHT:" if right else "") + " ".join(name.lower().split()),
                       ticker=r.get("ident") if r.get("ident") and not isin else None, isin=isin, name=name, name_ar=None,
                       instrument="right" if right else classify_name(name), status="active", sector=None, url=url, stamp=stamp,
                       parent=right.group(1) if right else None, session=session, close=r.get("close"), prev_close=r.get("prev_close"), trades=r.get("trades"),
                       volume=r.get("volume"), value_egp=r.get("value_egp"), saved_at=saved_at))
    if not out:
        raise ValueError(f"no rows parsed from {os.path.basename(p)}")
    return out


def src_egxbot():
    """egxbot.com EGX stock directory (third-party): ticker, EGX name, EGX sector - SMEs-market companies carry the
    sector 'سوق الشركات الصغيرة و المتوسطة'."""
    t, how = _txt("https://egxbot.com/en/stocks", fresh_hours=24)
    out = []
    for code, name, sector in re.findall(r'<td><a class="code" href="/en/stock/([A-Z0-9]+)">[^<]*</a></td>\s*<td class="stk-name">([^<]*)</td>\s*<td class="stk-name">([^<]*)</td>', t):
        name = htmlmod.unescape(name).strip()
        out.append(Row(source="egxbot", exchange="EG-EGX", segment="SMEs market (Nile)" if "الصغيرة" in sector else None, key=code, ticker=code, isin=None,
                       name=None if name == code else name, name_ar=None, instrument="equity" if name != code else "other", status=None, sector=sector,
                       url="https://egxbot.com/en/stocks", stamp=how))
    if len(out) < 150:
        raise ValueError("egxbot directory looks truncated")
    return out


def src_startamarkets():
    """startamarkets.com EGX company directory (third-party): ticker, English and Arabic names of current listings."""
    t, how = _txt("https://startamarkets.com/companies", fresh_hours=24)
    out = []
    for code, name, ar in re.findall(r'href="/symbol/([A-Z0-9]+)">([^<]+)</a><span class="block text-xs text-muted" dir="rtl" lang="ar">([^<]*)</span>', t):
        out.append(Row(source="startamarkets", exchange="EG-EGX", segment=None, key=code, ticker=code, isin=None, name=htmlmod.unescape(name).strip(),
                       name_ar=htmlmod.unescape(ar).strip() or None, instrument=classify_name(htmlmod.unescape(name)), status="active", sector=None,
                       url="https://startamarkets.com/companies", stamp=how))
    if len(out) < 150:
        raise ValueError("startamarkets directory looks truncated")
    return out


def figi_tickers(isins):
    """ISIN -> EGX ticker via OpenFIGI's public mapping API (documented; 10 identifiers per request without a key),
    cached for 30 days. Only exchange codes EY / EC (Egypt) are accepted."""
    os.makedirs(CACHE, exist_ok=True)
    p = os.path.join(CACHE, "openfigi-egx.json")
    cache = _read(p, True) if os.path.exists(p) else {}
    todo = [i for i in isins if i not in cache][:60]
    for k in range(0, len(todo), 10):
        try:
            import httpx
            r = httpx.post("https://api.openfigi.com/v3/mapping", json=[{"idType": "ID_ISIN", "idValue": x} for x in todo[k:k + 10]], headers={"Content-Type": "application/json"}, timeout=40)
            for x, res in zip(todo[k:k + 10], r.json()):
                d = [e for e in (res.get("data") or []) if e.get("exchCode") in ("EY", "EC")]
                cache[x] = {"ticker": d[0]["ticker"] if d else None, "name": d[0].get("name") if d else None, "at": now_iso()}
            time.sleep(2.5)
        except Exception:
            break
    with open(p, "w", encoding="utf-8") as f:
        f.write(json.dumps(cache, ensure_ascii=False))
    return {i: cache[i] for i in isins if i in cache}


def src_saudi_file():
    p = _latest_inbox("saudiexchange-securities-*.json")
    if not p:
        raise FileNotFoundError("no saved Saudi Exchange securities list in data/inbox")
    rows = json.load(open(p, encoding="utf-8-sig"))
    rows = rows if isinstance(rows, list) else next(v for v in rows.values() if isinstance(v, list))
    out = []
    stamp = datetime.fromtimestamp(os.path.getmtime(p), timezone.utc).strftime("%Y-%m-%d %H:%M UTC") + f" (saved file {os.path.basename(p)})"
    for r in rows:
        mt = r.get("market_type")
        ex = {"M": "SA-MAIN", "S": "SA-NOMU"}.get(mt)
        if not ex:
            continue
        name = r.get("companyNameEN") or r.get("companyName")
        out.append(Row(source="saudi-exchange", exchange=ex, segment={"M": "Main Market", "S": "Nomu - Parallel Market"}[mt], key=r["symbol"], ticker=r["symbol"],
                       isin=r.get("isin"), name=name, name_ar=r.get("companyNameAR") or None, instrument=classify_name(name), status="active", sector=None,
                       url="https://www.saudiexchange.sa/wps/portal/saudiexchange/trading/market-services/securities", stamp=stamp))
    return out


def src_dfm():
    url = "https://api2.dfm.ae/web/widgets/v1/data"
    out = []
    names_ar = {}
    try:
        ar = net.post(url, {"Command": "FreshSecuritiesLists", "Language": "ar", "lang": "ar"}, timeout=60, headers={"Origin": "https://www.dfm.ae", "Referer": "https://www.dfm.ae/"})
        for d in (ar.json().get("Equities") or []):
            names_ar[d.get("SecuritySymbol")] = d.get("FullName")
    except Exception:
        pass
    r = net.post(url, {"Command": "FreshSecuritiesLists", "Language": "en", "lang": "en"}, timeout=60, headers={"Origin": "https://www.dfm.ae", "Referer": "https://www.dfm.ae/"})
    if r.status_code != 200:
        raise net.FetchError(f"DFM HTTP {r.status_code}", r.status_code, url)
    j = r.json()
    for kind, inst in (("Equities", None), ("ETFs", "etf"), ("Funds", "fund"), ("REITs", "reit")):
        for d in j.get(kind) or []:
            ex = "AE-DFM" if d.get("Exchange") == "DFM" else "AE-NASDAQDUBAI"
            sym = d.get("SecuritySymbol")
            i = inst or ("right" if d.get("IsLinked") else "equity")
            out.append(Row(source="dfm", exchange=ex, segment=None, key=sym, ticker=sym, isin=d.get("ISIN") or None, name=d.get("FullName"), name_ar=names_ar.get(sym) if i == "equity" else None,
                           instrument=i, status="active" if d.get("Active") else "inactive", sector=d.get("Sector"),
                           url="https://www.dfm.ae/the-exchange/market-information/listed-securities/equities", stamp=now_iso()))
    if sum(1 for x in out if x["instrument"] == "equity" and x["exchange"] == "AE-DFM") < 30:
        raise ValueError("DFM equities list looks truncated")
    return out


def src_stockanalysis_adx():
    from .ipos import _sk_data
    d = _sk_data("/list/abu-dhabi-securities-exchange/")
    out = []
    for x in d.get("stockData") or []:
        t = (x.get("s") or "").split("/")[-1].upper()
        out.append(Row(source="stockanalysis", exchange="AE-ADX", segment=None, key=t, ticker=t, isin=None, name=(x.get("n") or "").strip(), name_ar=None,
                       instrument=classify_name(x.get("n")), status="active", sector=None, url="https://stockanalysis.com/list/abu-dhabi-securities-exchange/", stamp=now_iso()))
    return out


def src_stockanalysis(path, our_exchange):
    from .ipos import _sk_data
    d = _sk_data(path)
    out = []
    for x in d.get("stockData") or []:
        t = (x.get("s") or "").split("/")[-1].upper()
        out.append(Row(source="stockanalysis", exchange=our_exchange, segment=None, key=t, ticker=t, isin=None, name=(x.get("n") or "").strip(), name_ar=None,
                       instrument=classify_name(x.get("n")), status="active", sector=None, url=f"https://stockanalysis.com{path}", stamp=now_iso()))
    return out


def _same_name(a, b):
    import difflib
    from .extract import norm_name
    ta, tb = norm_name(a), norm_name(b)
    x, y = " ".join(ta), " ".join(tb)
    if not (x and y):
        return False
    if x == y:
        return True
    # the distinctive first word must agree: 'Memphis Pharmaceutical Chemical Industries' is not 'El-Nile Pharmaceutical
    # Chemical Industries', however similar the rest
    return ta[0] == tb[0] and difflib.SequenceMatcher(None, x, y).ratio() >= 0.9


def _exact_name(a, b):
    from .extract import norm_name
    return bool(norm_name(a)) and norm_name(a) == norm_name(b)


def src_twelvedata(td_exchange, our_exchange):
    def _ok(t):
        if not (json.loads(t).get("data") or []):
            raise net.FetchError("Twelve Data returned no rows")
    t, how = _txt(f"{TWELVE}?exchange={td_exchange}", check=_ok)
    out = []
    for x in json.loads(t).get("data") or []:
        sym = x["symbol"].split(".")[0]
        isin = sym if re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}\d", sym) else None
        t = (x.get("type") or "").lower()
        inst = "reit" if "reit" in t else "etf" if "etf" in t else "fund" if "fund" in t else "preferred" if "preferred" in t else "depositary-receipt" if "depositary" in t else "warrant" if "warrant" in t else "equity"
        if inst == "equity":
            inst = "fund" if re.search(r"certificates?\b|\bfund\b|صندوق", (x.get("name") or ""), re.I) else classify_name(x.get("name"))
        if (x.get("name") or "").strip().upper() == sym or not (x.get("name") or "").strip():
            inst = "other"                      # no usable name: cannot be identified safely
        out.append(Row(source="twelvedata", exchange=our_exchange, segment=None, key=sym, ticker=None if isin else sym, isin=isin, name=x.get("name"), name_ar=None,
                       instrument=inst, status="active", sector=None, figi=x.get("figi_code"), url=f"{TWELVE}?exchange={td_exchange}", stamp=now_iso()))
    return out


# ---------------------------------------------------------------------------------------------- store + reconcile
def _verified():
    try:
        with open(VERIFIED, encoding="utf-8") as f:
            return json.load(f).get("listings", [])
    except FileNotFoundError:
        return []


def _store_rows(con, rows, check_id):
    t = now_iso()
    for r in rows:
        con.execute("""INSERT INTO roster_entry(source,exchange_code,segment,source_key,ticker,isin,name,name_ar,instrument,source_status,first_seen,last_seen,check_id,raw)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(source,exchange_code,source_key) DO UPDATE SET segment=excluded.segment, ticker=COALESCE(excluded.ticker,roster_entry.ticker),
                       isin=COALESCE(excluded.isin,roster_entry.isin), name=excluded.name, name_ar=COALESCE(excluded.name_ar,roster_entry.name_ar), instrument=excluded.instrument,
                       source_status=excluded.source_status, last_seen=excluded.last_seen, check_id=excluded.check_id""",
                    (r["source"], r["exchange"], r.get("segment"), r["key"], r.get("ticker"), r.get("isin"), r.get("name"), r.get("name_ar"), r["instrument"], r.get("status"), t, t, check_id,
                     json.dumps({k: v for k, v in r.items() if k in ("note", "stamp", "figi", "sector")}, ensure_ascii=False)))


def _alias(con, issuer_id, alias, lang, kind, ev):
    if not alias:
        return
    con.execute("""INSERT INTO issuer_alias(issuer_id,alias,lang,kind,status,evidence,first_seen,last_confirmed) VALUES(?,?,?,?, 'verified', ?, ?, ?)
                   ON CONFLICT(issuer_id,alias) DO UPDATE SET last_confirmed=excluded.last_confirmed""",
                (issuer_id, alias.strip(), lang, kind, json.dumps(ev, ensure_ascii=False), now_iso(), now_iso()))


_SUFFIX = {"corp", "corporation", "inc", "incorporated", "co", "company", "ltd", "limited", "plc", "sae", "sa", "the", "and", "of", "llc", "lp", "nv", "ag", "se", "holdings", "holding"}
_names = {}


def _name_key(n):
    return " ".join(w for w in re.sub(r"[^a-z0-9 ]", " ", (n or "").lower().replace("&", " and ")).split() if w not in _SUFFIX)


def _clashes(con, issuer_id, alias):
    """A provider name that is another company's name (Twelve Data calls EGX's EGS550K1C019 'International Business
    Machines Corporation', IBM's name) must not become a search alias: it would send searches for that company to the
    wrong one. Names are compared without legal suffixes (Corp, Inc, S.A.E)."""
    k = _name_key(alias)
    if len(k) < 4:
        return False
    if not _names.get("at") or time.time() - _names["at"] > 600:
        m = {}
        for r in con.execute("SELECT id, name FROM issuer"):
            m.setdefault(_name_key(r[1]), set()).add(r[0])
        _names.update(at=time.time(), map=m)
    own = _name_key(db.scalar("SELECT name FROM issuer WHERE id=?", (issuer_id,)) or "")
    return k != own and bool(_names["map"].get(k, set()) - {issuer_id})


def clean_provider_aliases(con, market):
    """Remove provider-name aliases that are another company's name; returns what was removed (kept in the report)."""
    out = []
    for a in con.execute("""SELECT a.issuer_id, a.alias, a.evidence FROM issuer_alias a JOIN issuer i ON i.id=a.issuer_id WHERE i.market=? AND a.kind='provider name'""", (market,)).fetchall():
        if _clashes(con, a["issuer_id"], a["alias"]):
            con.execute("DELETE FROM issuer_alias WHERE issuer_id=? AND alias=?", (a["issuer_id"], a["alias"]))
            out.append({"issuer_id": a["issuer_id"], "alias": a["alias"], "evidence": a["evidence"], "why": "the provider name is another company's name"})
    return out


def _find(con, ex, r, sec):
    """Existing listing for a source row: ISIN, then ticker on the venue, then (US) the same ticker and CIK on another US venue."""
    if r.get("isin"):
        x = con.execute("SELECT * FROM listing WHERE isin=? AND exchange_code=?", (r["isin"], ex)).fetchone()
        if x:
            return x, None
    if r.get("ticker"):
        x = con.execute("SELECT * FROM listing WHERE exchange_code=? AND UPPER(ticker)=UPPER(?)", (ex, r["ticker"])).fetchone()
        if x:
            return x, None
        if ex.startswith("US-"):
            x = con.execute("SELECT * FROM listing WHERE exchange_code LIKE 'US-%' AND exchange_code<>? AND UPPER(ticker)=UPPER(?)", (ex, r["ticker"])).fetchone()
            s = sec.get(r["ticker"].upper())
            if x and s and x["issuer_id"] == f"US-{s[0]:010d}":
                return x, f"moved from {x['exchange_code']}"
    return None, None


def _issuer_id(market, ex, r, sec):
    if market == "US":
        s = sec.get((r.get("ticker") or "").upper())
        return f"US-{s[0]:010d}" if s else f"US-T-{r['ticker']}"
    if market == "EG":
        return f"EG-{r['isin']}" if r.get("isin") else f"EG-T-{r['ticker']}"
    if market == "SA":
        return f"SA-{r['ticker']}"
    return f"AE-{r['ticker']}" if not db.scalar("SELECT 1 FROM issuer WHERE id=?", (f"AE-{r['ticker']}",)) else f"AE-{ex.split('-')[1]}-{r['ticker']}"


def _create(con, market, ex, r, sec, sid, report, why):
    from .importer import kind_for
    iid = _issuer_id(market, ex, r, sec)
    t = now_iso()
    con.execute("""INSERT INTO issuer(id,market,name,name_ar,sector,kind,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING""",
                (iid, market, r["name"], r.get("name_ar"), r.get("sector"), kind_for(r["name"], r.get("sector")), t, t))
    cur = "USD" if r["instrument"] == "equity-class" and "usd" in (r["name"] or "").lower() else CURRENCY[market]
    key = f"R:{ex}:{r['isin'] or r['ticker']}"
    con.execute("""INSERT INTO listing(issuer_id,exchange_code,ticker,isin,name,name_ar,sec_type,currency,status,roster_key,roster_source_id,first_seen,last_seen,is_primary,segment,status_note,status_at)
                   VALUES(?,?,?,?,?,?,?,?, 'listed', ?,?,?,?,0,?,?,?) ON CONFLICT(roster_key) DO NOTHING""",
                (iid, ex, r.get("ticker"), r.get("isin"), r["name"], r.get("name_ar"), sec_type(r["instrument"], r["name"]), cur, key, sid, t, t, r.get("segment"), why, t))
    lid = con.execute("SELECT id FROM listing WHERE roster_key=?", (key,)).fetchone()[0]
    report["added"].append({"exchange": ex, "listing_id": lid, "issuer_id": iid, "ticker": r.get("ticker"), "isin": r.get("isin"), "name": r["name"], "segment": r.get("segment"), "why": why})
    return lid


def fix_primaries(con, market):
    """One primary listing per issuer in its own market: its main share class (common/ordinary, then class A, then DR)."""
    order = "CASE WHEN sec_type IN ('Common stock','Ordinary shares') THEN 0 WHEN sec_type LIKE 'Class A%' THEN 1 WHEN sec_type LIKE 'Class%' THEN 2 WHEN sec_type LIKE 'Depositary%' THEN 3 ELSE 4 END"
    fixed = 0
    for (iid,) in con.execute(f"""SELECT i.id FROM issuer i WHERE i.market=? AND EXISTS (SELECT 1 FROM listing l WHERE l.issuer_id=i.id AND substr(l.exchange_code,1,2)=?)
                                  AND NOT EXISTS (SELECT 1 FROM listing l WHERE l.issuer_id=i.id AND l.is_primary=1 AND substr(l.exchange_code,1,2)=?)""", (market, market, market)).fetchall():
        row = con.execute(f"SELECT id FROM listing WHERE issuer_id=? AND substr(exchange_code,1,2)=? AND ticker IS NOT NULL OR (issuer_id=? AND substr(exchange_code,1,2)=?) ORDER BY {order}, (ticker IS NULL), id LIMIT 1",
                          (iid, market, iid, market)).fetchone()
        if row:
            con.execute("UPDATE listing SET is_primary=1 WHERE id=?", (row[0],))
            fixed += 1
    return fixed



# ---------------------------------------------------------------------------------------------- Egypt: share classes and the SMEs market
_MARK = re.compile(r"(?i)\s*(-?\s*in (us dollars?|egp)|\$|-?\s*preferred shares?|usd)\s*$")


def _stem(n):
    return re.sub(r"[^a-z]", "", _MARK.sub("", n or "").lower())[:4]


def egx_share_classes(con, report, t):
    """A USD trading line or preferred line imported as its own 'company' is attached to its parent company: the same
    EGX issuer code (first 7 ISIN characters), exactly one ordinary line with that code, and the same name stem once the
    line marker ('In US Dollars', '$', 'Preferred Shares') is removed. The listing, its quotes and history stay intact."""
    moved = []
    for x in con.execute("""SELECT l.* FROM listing l WHERE l.exchange_code='EG-EGX' AND l.isin IS NOT NULL
                            AND (l.sec_type LIKE '%USD%' OR l.sec_type LIKE 'Preferred%')""").fetchall():
        base = con.execute("""SELECT l.*, i.name iname FROM listing l JOIN issuer i ON i.id=l.issuer_id WHERE l.exchange_code='EG-EGX' AND l.id<>?
                              AND substr(l.isin,1,7)=? AND l.sec_type NOT LIKE '%USD%' AND l.sec_type NOT LIKE 'Preferred%'""", (x["id"], x["isin"][:7])).fetchall()
        if len(base) != 1:
            continue
        y = base[0]
        if y["issuer_id"] == x["issuer_id"] or _stem(x["name"]) != _stem(y["name"]):
            continue
        old = x["issuer_id"]
        con.execute("UPDATE listing SET issuer_id=?, is_primary=0, currency=CASE WHEN sec_type LIKE '%USD%' THEN 'USD' ELSE currency END, status_note=?, status_at=? WHERE id=?",
                    (y["issuer_id"], f"additional share line of {y['iname']} (same EGX issuer code {x['isin'][:7]})", t, x["id"]))
        _alias(con, y["issuer_id"], x["name"], "en", "share-class line", {"isin": x["isin"], "at": t})
        # anything stored under the stand-alone record follows the line (nothing is deleted; the empty record is left in place)
        for tbl in ("filing", "fin_fact", "news_item", "issuer_alias"):
            try:
                con.execute(f"UPDATE OR IGNORE {tbl} SET issuer_id=? WHERE issuer_id=?", (y["issuer_id"], old))
            except sqlite3.OperationalError:
                pass
        moved.append({"listing_id": x["id"], "isin": x["isin"], "line": x["name"], "from_issuer": old, "parent": y["iname"], "parent_isin": y["isin"]})
    report["share_classes_attached"] = moved


def egx_sme(con, rows_by_src, report, seen, sec, t):
    """Reconcile the official SMEs market-watch rows (and SME-tagged directory entries) with the stored listings."""
    from . import prices, tradingcal
    sme = rows_by_src.get("egx-sme-page") or []
    bot = rows_by_src.get("egxbot") or []
    sta = {r["ticker"]: r for r in rows_by_src.get("startamarkets") or []}
    td = rows_by_src.get("twelvedata") or []
    if not sme and not bot:
        return
    stored_isins = {r[0] for r in con.execute("SELECT isin FROM listing WHERE exchange_code='EG-EGX' AND isin IS NOT NULL")}
    figi = figi_tickers([r["isin"] for r in td if r.get("isin") and r["isin"] not in stored_isins])
    isin_of = {v["ticker"]: k for k, v in figi.items() if v.get("ticker")}
    rep = report.setdefault("sme", {"official_rows": 0, "companies": [], "rights": [], "added": 0, "linked": 0, "tagged_not_on_page": [], "conflicts": []})
    def venue():
        return con.execute("SELECT l.*, i.name iname FROM listing l JOIN issuer i ON i.id=l.issuer_id WHERE l.exchange_code='EG-EGX'").fetchall()
    by_venue = venue()

    def ticker_for(name):
        k = " ".join(name.lower().split())
        for b in bot:                                  # egxbot carries EGX's own spelling
            if b.get("name") and " ".join(b["name"].lower().split()) == k:
                return b["ticker"], "egxbot (exact EGX name)"
        for b in bot:
            if b.get("name") and _same_name(b["name"], name):
                return b["ticker"], "egxbot (name)"
        for tk, r in sta.items():
            if _same_name(r["name"], name):
                return tk, "startamarkets (name)"
        return None, None

    def stored(isin, ticker, name):
        for y in by_venue:
            if (isin and y["isin"] == isin) or (ticker and y["ticker"] == ticker):
                return y
        for y in by_venue:
            if _same_name(y["name"], name) or _same_name(y["iname"], name):
                return y
        return None

    def upsert(name, ticker, isin, why, sid, evidence, official_row=None):
        y = stored(isin, ticker, name)
        ar = (sta.get(ticker) or {}).get("name_ar")
        if y:
            upd = {"segment": "SMEs market (Nile)", "last_seen": t}
            if ticker and not y["ticker"] and (not y["isin"] or y["isin"] == isin):
                upd["ticker"] = ticker
            if isin and not y["isin"]:
                upd["isin"] = isin
            con.execute(f"UPDATE listing SET {', '.join(k + '=?' for k in upd)} WHERE id=?", list(upd.values()) + [y["id"]])
            lid, iid = y["id"], y["issuer_id"]
            rep["linked"] += 1
        else:
            r = Row(source="egx-sme-page", exchange="EG-EGX", segment="SMEs market (Nile)", key=isin or ticker, ticker=ticker, isin=isin, name=name, name_ar=ar,
                    instrument="equity", status="active", sector=None, url="https://www.egx.com.eg/en/nilex.aspx", stamp=t)
            lid = _create(con, "EG", "EG-EGX", r, sec, sid, report, why)
            iid = con.execute("SELECT issuer_id FROM listing WHERE id=?", (lid,)).fetchone()[0]
            rep["added"] += 1
            by_venue[:] = venue()
        _alias(con, iid, name, "en", "EGX SMEs market name", evidence)
        if ar:
            _alias(con, iid, ar, "ar", "Arabic name (startamarkets)", {"source": "https://startamarkets.com/companies", "at": t})
            con.execute("UPDATE issuer SET name_ar=COALESCE(name_ar, ?) WHERE id=?", (ar, iid))
        seen.add(lid)
        if official_row and official_row.get("close") and official_row.get("session"):
            lst = dict(con.execute("SELECT * FROM listing WHERE id=?", (lid,)).fetchone())
            pc = official_row.get("prev_close")
            vol, val, trd = official_row.get("volume"), official_row.get("value_egp"), official_row.get("trades")
            act = {"volume": float(vol) if vol is not None else None, "turnover": float(val) if val is not None else None, "turnover_ccy": "EGP" if val is not None else None,
                   "trades": int(trd) if trd is not None else None}
            if any(v is not None for v in act.values()):
                act["activity_status"] = activity.status_for("EG-EGX", official_row["session"], official_row.get("saved_at"))
            prices.store(con, lst, {"price": official_row["close"], "prev_close": pc, "change": (official_row["close"] - pc) if pc else None,
                                    "change_pct": ((official_row["close"] / pc - 1) * 100) if pc else None, "trade_date": official_row["session"],
                                    "obs_time": tradingcal.session_close_utc("EG-EGX", datetime.fromisoformat(official_row["session"]).date()),
                                    "obs_inferred": 1, "quote_type": "session close", "currency": "EGP", **act}, "egx-market-watch", f"roster-{report.get('check_id', '')}")
        return lid, iid

    sid = db.add_source("egx-sme-page", "roster", "https://www.egx.com.eg/en/nilex.aspx", "EGX market watch - SMEs market (browser-assisted)", con=con) if sme else None
    for r in sme:
        rep["official_rows"] += 1
        if r["instrument"] == "right":
            continue                                   # linked to its issuer below, once the companies are reconciled
        tk, how = (r.get("ticker"), "saved page link") if r.get("ticker") else ticker_for(r["name"])
        isin = r.get("isin") or isin_of.get(tk)
        ev = {"source": "EGX market watch, SMEs market", "url": r["url"], "session": r.get("session"), "ticker_from": how,
              "isin_from": "saved page link" if r.get("isin") else ("Twelve Data ISIN mapped to the ticker by OpenFIGI" if isin else None)}
        if not tk and not isin and not stored(None, None, r["name"]):
            report["unmatched"].append({"source": "egx-sme-page", "exchange": "EG-EGX", "name": r["name"], "category": "missing ticker",
                                        "reason": "on the official SMEs market watch, but no directory gives its ticker or ISIN - not added until identified"})
            continue
        lid, iid = upsert(r["name"], tk, isin, f"official EGX SMEs market watch (session {r.get('session')}); ticker via {how}" + ("; ISIN via Twelve Data + OpenFIGI" if isin else "; ISIN not established"), sid, ev, r)
        cur = con.execute("SELECT ticker, isin FROM listing WHERE id=?", (lid,)).fetchone()
        rep["companies"].append({"name": r["name"], "ticker": cur["ticker"] or tk, "isin": cur["isin"] or isin, "listing_id": lid, "issuer_id": iid, "close": r.get("close"), "trades": r.get("trades")})
    for r in sme:
        if r["instrument"] != "right":
            continue
        par = next((c for c in rep["companies"] if " ".join(c["name"].lower().split()) == " ".join(r["parent"].lower().split())), None)
        if not par:
            pt, _ = ticker_for(r["parent"])
            y = stored(isin_of.get(pt), pt, r["parent"])
            par = {"listing_id": y["id"], "issuer_id": y["issuer_id"], "name": y["name"]} if y else None
        rep["rights"].append({"name": r["name"], "parent": r["parent"], "parent_listing": par["listing_id"] if par else None, "parent_issuer": par["issuer_id"] if par else None,
                              "close": r.get("close"), "session": r.get("session"), "note": "subscription right: an instrument of its issuer, not a company"})
        if par:
            con.execute("UPDATE roster_entry SET listing_id=? WHERE source='egx-sme-page' AND exchange_code='EG-EGX' AND source_key=?", (par["listing_id"], r["key"]))
        else:
            report["unmatched"].append({"source": "egx-sme-page", "exchange": "EG-EGX", "name": r["name"], "category": "uncertain identity", "reason": "subscription right whose issuer is not in the directory"})
    on_page = {c["ticker"] for c in rep["companies"] if c["ticker"]}
    # SME-tagged directory entries that did not trade in the captured session
    for b in bot:
        if not b.get("segment") or b["ticker"] in on_page:
            continue
        y = stored(isin_of.get(b["ticker"]), b["ticker"], b.get("name") or "")
        if y and y["segment"] and y["segment"].startswith("Main"):
            if not y["ticker"] and y["isin"] and isin_of.get(b["ticker"]) == y["isin"]:
                con.execute("UPDATE listing SET ticker=?, resolution=json_set(COALESCE(resolution,'{}'), '$.exchange_ticker', json(?)) WHERE id=?",
                            (b["ticker"], json.dumps({"method": "OpenFIGI maps the listing's ISIN to this EGX ticker", "ticker": b["ticker"], "isin": y["isin"], "at": t}), y["id"]))
                report["updated"].append({"listing_id": y["id"], "ticker": b["ticker"], "name": y["name"], "fields": ["ticker (ISIN-verified via OpenFIGI)"]})
            rep["conflicts"].append({"ticker": b["ticker"], "name": y["name"], "note": "tagged SMEs market by egxbot, but listed on the official EGX main-market page - official list kept"})
            continue
        st = sta.get(b["ticker"])
        if not st:
            report["unmatched"].append({"source": "egxbot", "exchange": "EG-EGX", "ticker": b["ticker"], "name": b.get("name") or b["ticker"], "category": "uncertain identity",
                                        "reason": "tagged SMEs market by one directory only, no name in a second current directory and not on the market watch - not added"})
            continue
        if sme:
            lid, iid = upsert(st["name"], b["ticker"], isin_of.get(b["ticker"]), f"SMEs market per egxbot and startamarkets (both current); not on the official market watch of {sme[0].get('session')} (no trades that session or suspended)",
                              sid or db.add_source("egxbot", "roster", "https://egxbot.com/en/stocks", "egxbot EGX directory", con=con), {"source": "egxbot + startamarkets", "at": t})
            con.execute("UPDATE listing SET status_note=? WHERE id=?", ("not on the official SMEs market watch of the last captured session", lid))
            rep["tagged_not_on_page"].append({"ticker": b["ticker"], "name": st["name"], "listing_id": lid})


def categorise_unresolved(report, rows_by_src):
    """missing ticker / uncertain identity / unknown segment / not in any current directory (likely delisted)."""
    current = {r["ticker"] for r in (rows_by_src.get("startamarkets") or [])} | {r["ticker"] for r in (rows_by_src.get("stockanalysis") or [])}
    figi_cache = {}
    p = os.path.join(CACHE, "openfigi-egx.json")
    if os.path.exists(p):
        figi_cache = _read(p, True)
    for u in report["unmatched"]:
        if u.get("category"):
            continue
        tk = u.get("ticker") or (figi_cache.get(u.get("isin") or "") or {}).get("ticker")
        if u.get("isin") and not tk:
            u["category"] = "not in any current directory (likely delisted)"
        elif tk and tk not in current:
            u["category"] = "not in any current directory (likely delisted)"
            u["ticker_from_openfigi"] = tk
        elif tk and not u.get("isin"):
            u["category"] = "uncertain identity"
        else:
            u["category"] = "unknown segment"


def coverage_state(market, report):
    """Completeness per segment, separate from when the list was last checked."""
    segs = []
    if market == "EG":
        main = next((s for s in report["sources"] if s["source"] == "egx-page"), {})
        segs.append({"segment": "Main market", "complete": bool(main.get("ok")), "basis": f"official EGX listed-stocks page ({main.get('as_of') or 'not read'})"})
        sm = next((s for s in report["sources"] if s["source"] == "egx-sme-page"), {})
        sme = report.get("sme") or {}
        segs.append({"segment": "SMEs market (Nile)", "complete": False,
                     "basis": (f"official SMEs market watch ({sm.get('as_of')}): {len(sme.get('companies', []))} companies that traded that session, "
                               f"+{len(sme.get('tagged_not_on_page', []))} SME companies from two current directories; the official page lists only traded securities, so companies without trades or suspended can be missing")
                     if sm.get("ok") else "official SMEs page not saved - only individually verified SME companies"})
    elif market == "AE":
        segs.append({"segment": "ADX", "complete": False, "basis": "third-party lists only (ADX's own list is token-protected)"})
    for s in report["sources"]:
        if s["kind"] == "official" and not s["ok"]:
            segs.append({"segment": s["source"], "complete": False, "basis": f"official source not read: {s.get('error', '')[:100]}"})
    return {"complete": all(x["complete"] for x in segs) if segs else True, "segments": segs}


SOURCES = {
    "US": [("nasdaqtrader", src_nasdaqtrader, "official")],
    "EG": [("egx-page", src_egx_page, "official"), ("egx-sme-page", src_egx_sme_page, "official (session market watch)"), ("twelvedata", lambda: src_twelvedata("EGX", "EG-EGX"), "third-party"),
           ("stockanalysis", lambda: src_stockanalysis("/list/egyptian-stock-exchange/", "EG-EGX"), "third-party"),
           ("egxbot", src_egxbot, "identity directory"), ("startamarkets", src_startamarkets, "identity directory")],
    "SA": [("saudi-exchange", src_saudi_file, "official"), ("twelvedata", lambda: src_twelvedata("Tadawul", "SA-MAIN"), "third-party"),
           ("stockanalysis", lambda: src_stockanalysis("/list/saudi-stock-exchange/", "SA-MAIN"), "third-party")],
    "AE": [("dfm", src_dfm, "official"), ("stockanalysis", src_stockanalysis_adx, "third-party"), ("twelvedata-adx", lambda: src_twelvedata("ADX", "AE-ADX"), "third-party"),
           ("twelvedata-dfm", lambda: src_twelvedata("DFM", "AE-DFM"), "third-party")],
}


def reconcile(market, trigger="manual"):
    """Download every source for one market and reconcile it with the stored listings. Returns the check report."""
    market = market.upper()
    t0 = time.time()
    con = db.conn()
    with db.write_lock():
        cid = con.execute("INSERT INTO roster_check(market,trigger,started_at) VALUES(?,?,?)", (market, trigger, now_iso())).lastrowid
        con.commit()
    report = {"market": market, "sources": [], "added": [], "updated": [], "status_changes": [], "aliases": 0, "unmatched": [], "missing": {}, "primaries_fixed": 0,
              "counts": {}, "secondary_only": [], "notes": [], "check_id": cid}
    rows_by_src = {}
    for name, fn, kind in SOURCES[market]:
        try:
            rs = fn()
            rows_by_src[name] = rs
            report["sources"].append({"source": name, "kind": kind, "ok": True, "rows": len(rs), "url": rs[0]["url"] if rs else None, "as_of": rs[0].get("stamp") if rs else None})
        except Exception as e:
            report["sources"].append({"source": name, "kind": kind, "ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})
    sec = {}
    if market == "US":
        try:
            sec = sec_map()
            report["sources"].append({"source": "sec", "kind": "official (issuer identity)", "ok": True, "rows": len(sec), "url": "https://www.sec.gov/files/company_tickers_exchange.json"})
        except Exception as e:
            report["sources"].append({"source": "sec", "kind": "official (issuer identity)", "ok": False, "error": str(e)[:200]})
    t = now_iso()
    with db.write_lock():
        try:
            for name, rs in rows_by_src.items():
                _store_rows(con, rs, cid)
            seen = set()
            primary = [n for n, f, k in SOURCES[market] if k == "official" and n in rows_by_src]
            secondary = [n for n, f, k in SOURCES[market] if k == "third-party" and n in rows_by_src]
            # 1. official rows: match, update, create
            for n in primary:
                sid = db.add_source(n, "roster", rows_by_src[n][0]["url"] if rows_by_src[n] else None, f"{n} roster ({report['sources'][[s['source'] for s in report['sources']].index(n)].get('as_of')})", con=con)
                for r in rows_by_src[n]:
                    ex = r["exchange"]
                    x, moved = _find(con, ex, r, sec)
                    if r["instrument"] not in EQUITY:
                        if x:
                            con.execute("UPDATE roster_entry SET listing_id=? WHERE source=? AND exchange_code=? AND source_key=?", (x["id"], n, ex, r["key"]))
                            con.execute("UPDATE listing SET last_seen=? WHERE id=?", (t, x["id"]))
                            seen.add(x["id"])
                        continue
                    if x:
                        lid = x["id"]
                        upd = {}
                        if moved:
                            upd.update(exchange_code=ex, status_note=moved, status_at=t)
                        if r.get("isin") and not x["isin"]:
                            upd["isin"] = r["isin"]
                        if r.get("ticker") and not x["ticker"]:
                            upd["ticker"] = r["ticker"]
                        if r.get("name_ar") and not x["name_ar"]:
                            upd["name_ar"] = r["name_ar"]
                        if r.get("segment") and x["segment"] != r["segment"]:
                            upd["segment"] = r["segment"]
                        if r.get("status") == "inactive" and x["status"] != "inactive":
                            upd.update(status="inactive", status_note=f"marked inactive by {n} (suspended or delisted - the source does not say which)", status_at=t)
                            report["status_changes"].append({"listing_id": lid, "ticker": x["ticker"], "name": x["name"], "to": "inactive", "evidence": n})
                        elif r.get("status") == "active" and x["status"] not in ("listed",):
                            upd.update(status="listed", status_note=f"listed again per {n}", status_at=t)
                            report["status_changes"].append({"listing_id": lid, "ticker": x["ticker"], "name": x["name"], "to": "listed", "evidence": n})
                        if r.get("name") and r["name"] != x["name"]:
                            _alias(con, x["issuer_id"], r["name"], "en", "roster name", {"source": n, "url": r["url"], "at": t})
                            report["aliases"] += 1
                        if r.get("name_ar"):
                            _alias(con, x["issuer_id"], r["name_ar"], "ar", "roster name", {"source": n, "url": r["url"], "at": t})
                        upd["last_seen"] = t
                        con.execute(f"UPDATE listing SET {', '.join(k + '=?' for k in upd)} WHERE id=?", list(upd.values()) + [lid])
                        if len(upd) > 1:
                            report["updated"].append({"listing_id": lid, "ticker": x["ticker"], "name": x["name"], "fields": sorted(k for k in upd if k != "last_seen")})
                        if r.get("name_ar"):
                            con.execute("UPDATE issuer SET name_ar=COALESCE(name_ar, ?) WHERE id=?", (r["name_ar"], x["issuer_id"]))
                    else:
                        if r.get("status") == "inactive":
                            continue                  # never add a listing the official source says is inactive
                        lid = _create(con, market, ex, r, sec, sid, report, f"on the official roster ({n}), not yet in the directory")
                        if r.get("name_ar"):
                            _alias(con, db.scalar("SELECT issuer_id FROM listing WHERE id=?", (lid,)) or "", r["name_ar"], "ar", "roster name", {"source": n, "url": r["url"], "at": t})
                    seen.add(lid)
                    con.execute("UPDATE roster_entry SET listing_id=? WHERE source=? AND exchange_code=? AND source_key=?", (lid, n, ex, r["key"]))
            report["aliases_removed"] = clean_provider_aliases(con, market)
            if market == "EG":
                egx_share_classes(con, report, t)
                egx_sme(con, rows_by_src, report, seen, sec, t)
            # 2. alternative sources: link what matches; a listing the official list lacks is added only when two
            #    independent current sources (or the hand-verified file) agree - one third-party list alone can carry
            #    delisted or mislabelled securities, so single-source rows are reported for review, never added
            off_ok = bool(primary)
            sid_alt = None
            by_venue = {}
            for y in con.execute("SELECT l.*, i.name issuer_name FROM listing l JOIN issuer i ON i.id=l.issuer_id WHERE substr(l.exchange_code,1,2)=? AND l.sec_type NOT LIKE 'Preferred%'", (market,)).fetchall():
                by_venue.setdefault(y["exchange_code"], []).append(y)
            verified = {(v.get("isin") or v.get("ticker")) for v in _verified() if v["market"] == market}
            cands = []
            for n in secondary:
                for r in rows_by_src[n]:
                    ex = r["exchange"]
                    if market == "SA" and r.get("ticker") and r["ticker"].isdigit():
                        ex = r["exchange"] = "SA-NOMU" if r["ticker"].startswith("9") else "SA-MAIN"
                    x, moved = _find(con, ex, r, sec)
                    if not x and not r.get("isin") and r.get("name"):
                        # providers use different ticker codes (Twelve Data EMAR vs DFM EMAAR): link by name, change nothing
                        for y in by_venue.get(ex, []):
                            if _same_name(y["name"], r["name"]) or (y["issuer_name"] and _same_name(y["issuer_name"], r["name"])):
                                x = y
                                if not y["ticker"]:
                                    report.setdefault("ticker_candidates", []).append({"listing_id": y["id"], "name": y["name"], "candidate": r["ticker"], "source": n,
                                                                                      "note": "name match; the ticker is assigned only after the ISIN check (price service resolver)"})
                                else:
                                    report.setdefault("linked_by_name", []).append({"listing_id": y["id"], "ticker": y["ticker"], "source": n, "source_ticker": r["ticker"], "name": r["name"]})
                                break
                    if x:
                        seen.add(x["id"])
                        con.execute("UPDATE roster_entry SET listing_id=? WHERE source=? AND exchange_code=? AND source_key=?", (x["id"], r["source"], r["exchange"], r["key"]))
                        if r.get("name") and r["name"] != x["name"] and r["instrument"] in EQUITY and (_exact_name(r["name"], x["name"]) or r.get("isin")) and not _clashes(con, x["issuer_id"], r["name"]):
                            _alias(con, x["issuer_id"], r["name"], "en", "provider name", {"source": n, "url": r["url"], "at": t})
                        continue
                    if r["instrument"] in EQUITY:
                        cands.append((n, r))
            # corroboration: same ISIN / ticker in another source, or a ticker-only list row with the same name
            probes = 0
            for i, (n, r) in enumerate(cands):
                ex = r["exchange"]
                ident = r.get("isin") or r.get("ticker")
                others = [m for m, o in cands if m.split("-")[0] != n.split("-")[0] and o["exchange"] == ex and (
                    (o.get("isin") and o.get("isin") == r.get("isin")) or (o.get("ticker") and o.get("ticker") == r.get("ticker")) or _same_name(o["name"], r["name"]))]
                if r.get("_done"):
                    continue
                ok = bool(others) or ident in verified
                if not r.get("isin") and r.get("ticker") and market in ("EG", "SA"):
                    # rosters keyed by ISIN: a ticker-only row may be a stored company under another spelling. Read its ISIN
                    # from the provider profile; link when that ISIN is stored (and set the now ISIN-verified ticker),
                    # create only with the ISIN in hand, never on a name alone
                    if probes >= 25:
                        report.setdefault("ticker_candidates", []).append({"candidate": r["ticker"], "name": r["name"], "source": n, "note": "ISIN check deferred to the next run (25 per run)"})
                        continue
                    probes += 1
                    try:
                        from . import providers as _prov
                        prof = _prov.get("stockanalysis").profile({"exchange_code": ex, "ticker": r["ticker"]})
                        pisin = (prof.get("isin") or "").upper() or None
                    except Exception:
                        pisin = None
                    if not pisin:
                        report["unmatched"].append({"source": n, "exchange": ex, "ticker": r["ticker"], "name": r["name"], "reason": "no ISIN on the provider profile - not linked or added"})
                        continue
                    y = con.execute("SELECT * FROM listing WHERE isin=? AND exchange_code=?", (pisin, ex)).fetchone()
                    if y:
                        if not y["ticker"]:
                            con.execute("UPDATE listing SET ticker=?, resolution=json_set(COALESCE(resolution,'{}'), '$.exchange_ticker', json(?)) WHERE id=?",
                                        (r["ticker"], json.dumps({"method": "provider ticker; ISIN on the provider profile equals the listing's ISIN", "ticker": r["ticker"], "isin": pisin, "at": t}), y["id"]))
                            report["updated"].append({"listing_id": y["id"], "ticker": r["ticker"], "name": y["name"], "fields": ["ticker (ISIN-verified)"]})
                        seen.add(y["id"])
                        continue
                    r["isin"] = pisin
                    ident = pisin
                if not ok and r.get("ticker") and probes < 25:
                    # independent confirmation: the provider's own quote page for this ticker on this venue, traded recently
                    probes += 1
                    try:
                        from . import providers as _prov
                        q = _prov.get("stockanalysis").quote({"exchange_code": ex, "ticker": r["ticker"]})
                        td = q.get("trade_date") or (q.get("obs_time") or "")[:10]
                        if q.get("price") and td and (datetime.now(timezone.utc).date() - datetime.fromisoformat(td[:10]).date()).days <= 30:
                            ok = True
                            others = [f"stockanalysis quote page (last trade {td[:10]})"]
                    except Exception:
                        pass
                if not ok:
                    report["unmatched"].append({"source": n, "exchange": ex, "isin": r.get("isin"), "ticker": r.get("ticker"), "name": r["name"],
                                                "reason": "in one third-party list only (not on the official list, not corroborated) - not added; may be delisted, suspended or newly listed"})
                    continue
                if not (r.get("isin") or r.get("ticker")):
                    continue
                # prefer the row carrying the ISIN, and take the ticker from the corroborating list
                mates = [o for m, o in cands if m.split("-")[0] != n.split("-")[0] and o["exchange"] == ex and (_same_name(o["name"], r["name"]) or (o.get("ticker") and o.get("ticker") == r.get("ticker")))]
                for o in mates:
                    o["_done"] = True
                    if not r.get("ticker") and o.get("ticker"):
                        r["ticker"] = o["ticker"]
                    if not r.get("isin") and o.get("isin"):
                        r["isin"] = o["isin"]
                if sid_alt is None:
                    sid_alt = db.add_source("third-party", "roster", r["url"], "third-party reference lists (Twelve Data, stockanalysis.com)", con=con)
                if market == "EG":
                    r["segment"] = "Not on the EGX main-market page (SMEs market or newly listed; segment unverified)"
                why = f"not on the official list{(' saved ' + str(report['sources'][0].get('as_of'))) if off_ok else ''}; listed per {', '.join(sorted({n} | set(others))) or n}" + (" and the hand-verified identity file" if ident in verified else "")
                lid = _create(con, market, ex, r, sec, sid_alt, report, why)
                report["secondary_only"].append({"sources": sorted({n} | set(others)), "exchange": ex, "isin": r.get("isin"), "ticker": r.get("ticker"), "name": r["name"]})
                r["_done"] = True
                seen.add(lid)
            # 3. identities verified by hand from cited sources (config/identity-verified.json)
            for v in _verified():
                if v["market"] != market:
                    continue
                x = con.execute("SELECT * FROM listing WHERE isin=? OR (exchange_code=? AND ticker=?)", (v.get("isin"), v["exchange"], v.get("ticker"))).fetchone()
                if not x:
                    report["unmatched"].append({"source": "identity-verified.json", "exchange": v["exchange"], "key": v.get("isin"), "name": v["name"], "reason": "verified identity not found in any roster"})
                    continue
                upd = {k: v[k] for k in ("ticker", "segment") if v.get(k) and v[k] != x[k]}
                if v.get("name_ar") and not x["name_ar"]:
                    upd["name_ar"] = v["name_ar"]
                if v.get("name"):
                    cur = db.scalar("SELECT name FROM issuer WHERE id=?", (x["issuer_id"],))
                    if cur != v["name"]:
                        # the hand-verified name replaces a provider placeholder; the old one stays searchable as an alias
                        _alias(con, x["issuer_id"], cur, "en", "earlier name in the directory", {"replaced_by": v["name"], "at": t})
                        con.execute("UPDATE issuer SET name=?, updated_at=? WHERE id=?", (v["name"], t, x["issuer_id"]))
                        upd["name"] = v["name"]
                if upd:
                    con.execute(f"UPDATE listing SET {', '.join(k + '=?' for k in upd)} WHERE id=?", list(upd.values()) + [x["id"]])
                    report["updated"].append({"listing_id": x["id"], "ticker": v.get("ticker"), "name": x["name"], "fields": sorted(upd), "evidence": "identity-verified.json"})
                for a in v.get("aliases", []):
                    _alias(con, x["issuer_id"], a["alias"], a["lang"], a.get("kind", "verified name"), {"sources": v["sources"], "checked": v["checked"]})
                if v.get("name_ar"):
                    con.execute("UPDATE issuer SET name_ar=COALESCE(name_ar, ?) WHERE id=?", (v["name_ar"], x["issuer_id"]))
                if v.get("ticker"):
                    from . import identity as _identity
                    res = json.loads(x["resolution"] or "{}")
                    res["exchange_ticker"] = {"method": "verified by hand from cited sources", "ticker": v["ticker"], "isin": v.get("isin"), "sources": v["sources"], "at": v["checked"]}
                    con.execute("UPDATE listing SET resolution=? WHERE id=?", (json.dumps(res, ensure_ascii=False), x["id"]))
            # 4. stored listings no source confirmed this time: reported only (no status change without evidence)
            read = {r["exchange"] for n in primary for r in rows_by_src[n]}
            for ex in MARKET_EXCHANGES[market]:
                if ex not in read:
                    if db.scalar("SELECT 1 FROM listing WHERE exchange_code=?", (ex,)):
                        report["notes"].append(f"{ex}: official source not read this run - its listings were left unchanged and are not reported as missing")
                    continue
                miss = [dict(r) for r in con.execute("SELECT id, ticker, isin, name, status FROM listing WHERE exchange_code=? AND last_seen < ? AND status='listed'", (ex, t)).fetchall()
                        if r[0] not in seen]
                if miss:
                    report["missing"][ex] = miss
            if market == "US" and sec:
                # venues the NasdaqTrader directory does not publish (TXSE) and Cboe: SEC lists the registrant's venue.
                # Reported for review only - a TXSE ticker is usually a dual listing, never a reason to move a listing
                have = {r[0].upper() for r in con.execute("SELECT ticker FROM listing WHERE exchange_code LIKE 'US-%' AND ticker IS NOT NULL")}
                report["venue_candidates"] = [{"ticker": tk, "name": v[1], "sec_exchange": v[2], "cik": v[0], "in_directory": tk in have}
                                              for tk, v in sorted(sec.items()) if v[2] in ("TXSE", "CBOE")]
                # TXSE primary listings: the NasdaqTrader directory has no TXSE venue code, so companies that moved their
                # listing there are absent from it. Add the company's first SEC ticker (its main security) when the
                # provider's quote page shows a recent trade; the other tickers of the same company are reported only
                first = {}
                for tk, v in _sec_cache.get("order", []):
                    if v[2] == "TXSE" and v[0] not in first:
                        first[v[0]] = tk
                from . import providers as _prov
                sid_sec = None
                for cik, tk in first.items():
                    if tk in have:
                        continue
                    v = sec[tk]
                    try:
                        qq = _prov.get("stockanalysis").quote({"exchange_code": "US-TXSE", "ticker": tk})
                        td = (qq.get("trade_date") or (qq.get("obs_time") or ""))[:10]
                        fresh_ok = bool(qq.get("price")) and td and (datetime.now(timezone.utc).date() - datetime.fromisoformat(td).date()).days <= 30
                    except Exception:
                        fresh_ok, td = False, None
                    if not fresh_ok:
                        report["unmatched"].append({"source": "sec", "exchange": "US-TXSE", "ticker": tk, "name": v[1], "reason": "SEC venue TXSE but no recent trade found - not added"})
                        continue
                    if sid_sec is None:
                        sid_sec = db.add_source("sec", "roster", "https://www.sec.gov/files/company_tickers_exchange.json", "SEC company tickers and exchanges (registrant venue)", con=con)
                    r = Row(source="sec", exchange="US-TXSE", segment=None, key=tk, ticker=tk, isin=None, name=v[1], name_ar=None, instrument="equity", status="active", sector=None,
                            url="https://www.sec.gov/files/company_tickers_exchange.json", stamp=now_iso())
                    lid = _create(con, "US", "US-TXSE", r, sec, sid_sec, report, f"SEC lists TXSE as the registrant's venue; traded {td} per stockanalysis; the NasdaqTrader directory has no TXSE venue")
                    seen.add(lid)
            report["primaries_fixed"] = max(0, fix_primaries(con, market) - len({a["issuer_id"] for a in report["added"]}))   # existing companies only
            if market == "EG":
                categorise_unresolved(report, rows_by_src)
            con.commit()
        except Exception:
            con.rollback()                        # all-or-nothing: a failure leaves the directory as it was
            report["error"] = traceback.format_exc()[-1500:]
    report["counts"] = counts(market)
    report["seconds"] = round(time.time() - t0, 1)
    ok = not report.get("error") and all(s["ok"] for s in report["sources"] if s["kind"] == "official")   # required official sources read
    report["coverage"] = coverage_state(market, report)
    with db.write_lock():
        con.execute("UPDATE roster_check SET finished_at=?, ok=?, report=? WHERE id=?", (now_iso(), 1 if ok else 0, json.dumps(report, ensure_ascii=False, default=str), cid))
        con.commit()
    db.kv_set(f"roster_checked:{market}", {"at": now_iso(), "ok": ok, "check_id": cid})
    return {**report, "check_id": cid, "ok": ok}


COUNT_DEFS = {
    "companies": "issuers with a current line on the exchange - each company once, however many lines it has",
    "listings": "every stored trading line on the exchange (ordinary, other share classes, USD lines, DRs)",
    "share_classes": "lines beyond a company's main line: other classes, preferred shares, USD trading lines",
    "instruments": "rows on the exchange's own lists by type, including rights, funds and bonds that are not companies",
}


def counts(market):
    """Companies, listings, share classes and instruments per exchange, each defined in COUNT_DEFS."""
    out = {}
    for ex in MARKET_EXCHANGES[market]:
        if not db.scalar("SELECT 1 FROM exchange WHERE code=?", (ex,)) and not db.scalar("SELECT 1 FROM listing WHERE exchange_code=?", (ex,)):
            continue
        lst = db.row(f"""SELECT COUNT(DISTINCT CASE WHEN l.is_primary=1 OR i.market<>substr(l.exchange_code,1,2) OR l.sec_type LIKE 'Class%' THEN l.issuer_id END) issuers,
                         COUNT(*) listings, SUM(l.status='listed') listed, SUM(l.status='inactive') inactive, SUM(l.sec_type LIKE 'Depositary%') drs,
                         SUM(l.sec_type LIKE 'Class%' OR l.sec_type LIKE '%USD%' OR l.sec_type LIKE 'Preferred%' OR (l.is_primary=0 AND i.market=substr(l.exchange_code,1,2))) classes,
                         SUM(l.ticker IS NULL AND (l.is_primary=1 OR i.market<>substr(l.exchange_code,1,2))) no_ticker
                         FROM listing l JOIN issuer i ON i.id=l.issuer_id WHERE l.exchange_code=?""", (ex,))
        segs = {(r["segment"] or "Unclassified"): r["n"] for r in db.rows("""SELECT l.segment, COUNT(DISTINCT l.issuer_id) n FROM listing l JOIN issuer i ON i.id=l.issuer_id
                     WHERE l.exchange_code=? AND (l.is_primary=1 OR i.market<>substr(l.exchange_code,1,2)) GROUP BY l.segment""", (ex,))}
        inst = {r["instrument"]: r["n"] for r in db.rows("""SELECT instrument, COUNT(DISTINCT source_key) n FROM roster_entry WHERE exchange_code=? AND source=(
                     SELECT source FROM roster_entry WHERE exchange_code=? GROUP BY source ORDER BY CASE source WHEN 'nasdaqtrader' THEN 0 WHEN 'egx-page' THEN 0 WHEN 'saudi-exchange' THEN 0 WHEN 'dfm' THEN 0 ELSE 1 END, COUNT(*) DESC LIMIT 1)
                     GROUP BY instrument""", (ex, ex))}
        if ex == "EG-EGX":
            sme_inst = {r["instrument"]: r["n"] for r in db.rows("SELECT instrument, COUNT(*) n FROM roster_entry WHERE exchange_code=? AND source='egx-sme-page' AND last_seen >= (SELECT MAX(last_seen) FROM roster_entry WHERE source='egx-sme-page') GROUP BY instrument", (ex,))}
            if sme_inst:
                lst["instruments_sme_page"] = sme_inst
        out[ex] = {**lst, "segments": segs, "instruments_in_main_source": inst}
    return out


# ---------------------------------------------------------------------------------------------- jobs and schedule
def start(market, trigger="manual"):
    market = market.upper()
    with _lock:
        if _active.get(market):
            return {"running": True, "market": market}
        _active[market] = True

    def go():
        try:
            reconcile(market, trigger)
        except Exception:
            traceback.print_exc()
        finally:
            with _lock:
                _active.pop(market, None)
    threading.Thread(target=go, daemon=True, name=f"roster-{market}").start()
    return {"running": True, "market": market, "started": True}


def status(market):
    last = db.row("SELECT * FROM roster_check WHERE market=? AND finished_at IS NOT NULL ORDER BY id DESC LIMIT 1", (market.upper(),))
    good = db.row("SELECT id, finished_at FROM roster_check WHERE market=? AND ok=1 ORDER BY id DESC LIMIT 1", (market.upper(),))
    if last:
        last["report"] = json.loads(last["report"] or "{}")
    return {"market": market.upper(), "running": bool(_active.get(market.upper())), "last": last, "last_success": good, "interval_days": INTERVAL_DAYS}


def _loop():
    time.sleep(120)
    while True:
        for m in ("EG", "SA", "AE", "US"):
            k = db.kv_get(f"roster_checked:{m}") or {}
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(k["at"].replace("Z", "+00:00"))).total_seconds() / 86400 if k.get("at") else 99
            if age >= INTERVAL_DAYS and not _active.get(m):
                try:
                    _active[m] = True
                    reconcile(m, "scheduled")
                except Exception:
                    traceback.print_exc()
                finally:
                    _active.pop(m, None)
        time.sleep(6 * 3600)


_started = False


def start_background():
    global _started
    if not _started:
        _started = True
        threading.Thread(target=_loop, daemon=True, name="rosters-auto").start()
