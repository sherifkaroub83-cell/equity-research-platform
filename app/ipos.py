"""IPO cards and pages for each country, independent of company extraction.

Sources
* EG / SA / AE: config/ipo-register.json - offerings entered from official offering documents (exchange, regulator,
  issuer) where they could be retrieved, otherwise from named news reports, each with the date it was checked.
  The exchanges' and regulators' own calendars reject automated requests (egx.com.eg, saudiexchange.sa, cma.gov.sa,
  adx.ae), so they cannot be polled.
* US: stockanalysis.com IPO calendar (expected first-trade dates), recent IPOs and withdrawn filings. US IPOs are
  book-built and priced the evening before trading; there is no public subscription window, so none is shown.
* Related news: Google News search per offering (headline, publisher, time and link only), deduplicated by title.

What counts as "running": an offering whose subscription period is open today in the market's own timezone
(between the published opening and closing dates; if a cutoff time is published, until that time).
Status is derived from the dates every time it is read, so it never goes stale:
  open       subscription period includes today
  upcoming   announced / intention to float / expected, subscription not started (US: expected to price)
  pricing    subscription closed, not yet trading (book-building result, allocation, refunds)
  listed     trading started within the last 90 days ("recently listed")
  postponed / withdrawn / cancelled   only when a source says so
"""
import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote_plus

from . import db, net
from .db import ROOT, now_iso

TZ = {"EG": "Africa/Cairo", "SA": "Asia/Riyadh", "AE": "Asia/Dubai", "US": "America/New_York"}
RECENT_DAYS = 90
INTERVAL = 6 * 3600
STATUS_ORDER = ["open", "upcoming", "pricing", "listed", "postponed", "withdrawn", "cancelled"]
STATUS_LABEL = {"open": "Subscription open", "upcoming": "Upcoming / announced", "pricing": "Pricing / allocation", "listed": "Recently listed",
                "postponed": "Postponed", "withdrawn": "Withdrawn", "cancelled": "Cancelled"}
DEFINITIONS = {
    "open": "The subscription period includes today in the market's local time (between the published opening and closing dates; until the cutoff time where one is published).",
    "upcoming": "An offering has been announced (intention to float, approval, or an expected date) but subscription has not started. US: expected to price.",
    "pricing": "Subscription has closed and the shares are not trading yet: final price, allocation and refunds.",
    "listed": f"The shares started trading in the last {RECENT_DAYS} days.",
    "postponed": "The issuer or its advisers announced a postponement.",
    "withdrawn": "The offering or its registration was withdrawn.",
    "cancelled": "The offering was cancelled.",
}
SA_BASE = "https://stockanalysis.com"
CHANGE_WORDS = re.compile(r"price|priced|subscri|book|debut|list|trading|allot|postpon|withdraw|cancel|delay|approv|final", re.I)
EXCH = {"NYSE": "US-NYSE", "NASDAQ": "US-NASDAQ", "NYSEAMERICAN": "US-NYSEAMERICAN", "NYSE AMERICAN": "US-NYSEAMERICAN", "NYSEARCA": "US-NYSE"}


def register():
    with open(os.path.join(ROOT, "config", "ipo-register.json"), encoding="utf-8") as f:
        return json.load(f)


def local_today(market):
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo(TZ[market]))


def _full(d):
    return bool(d) and len(d) == 10


def status_of(o, now=None):
    """Derived status. `now` is a timezone-aware datetime in the market's timezone."""
    if o.get("state") in ("postponed", "withdrawn", "cancelled"):
        return o["state"]
    now = now or local_today(o["market"])
    today = now.date().isoformat()
    so, sc, ld = o.get("sub_open"), o.get("sub_close"), o.get("listing_date")
    if _full(ld) and ld <= today:
        return "listed" if (now.date() - date.fromisoformat(ld)).days <= RECENT_DAYS else "older"
    if _full(so) and _full(sc):
        if so <= today <= sc:
            t = o.get("sub_close_time")
            if t and today == sc and now.strftime("%H:%M") > t:
                return "pricing"
            return "open"
        if today < so:
            return "upcoming"
        return "pricing"
    if _full(so) and today < so:
        return "upcoming"
    if _full(sc) and today > sc:
        return "pricing"
    return "upcoming"


# ---------------------------------------------------------------- storage
COLS = ["market", "origin", "name", "ticker", "issuer_id", "kind", "exchange_code", "sector", "summary", "logo_url", "state", "price_low", "price_high",
        "price_final", "currency", "shares_offered", "offer_size", "sub_open", "sub_close", "sub_close_time", "pricing_date", "listing_date",
        "dates_status", "eligibility", "documents", "sources", "notes"]


def upsert(o):
    vals = {c: o.get(c) for c in COLS}
    for c in ("dates_status", "eligibility", "documents", "sources"):
        if vals[c] is not None and not isinstance(vals[c], str):
            vals[c] = json.dumps(vals[c], ensure_ascii=False)
    con = db.conn()
    with db.write_lock():
        con.execute(f"""INSERT INTO ipo_offering(id,{",".join(COLS)},first_seen,updated_at) VALUES(?,{",".join("?" * len(COLS))},?,?)
                        ON CONFLICT(id) DO UPDATE SET {",".join(f"{c}=COALESCE(excluded.{c}, ipo_offering.{c})" for c in COLS)}, updated_at=excluded.updated_at""",
                    [o["id"]] + [vals[c] for c in COLS] + [now_iso(), now_iso()])
        con.commit()


def load_register():
    reg = register()
    for o in reg["offerings"]:
        upsert({**o, "origin": "register"})
    return len(reg["offerings"])


def _ticker_issuer(ticker, exch):
    if not ticker:
        return None
    return db.scalar("SELECT issuer_id FROM listing WHERE ticker=? AND exchange_code LIKE 'US-%' ORDER BY is_primary DESC LIMIT 1", (ticker,))


def _sk_data(path):
    """stockanalysis.com page data (SvelteKit __data.json, 'devalue' encoded)."""
    r = net.get(f"{SA_BASE}{path}__data.json", timeout=30, accept="application/json")
    if r.status_code != 200:
        raise net.FetchError(f"HTTP {r.status_code}", r.status_code, f"{SA_BASE}{path}")
    nodes = r.json()["nodes"]
    a = next(n for n in nodes[::-1] if n and n.get("type") == "data")["data"]
    memo = {}

    def h(i):
        if i == -1 or i is None:
            return None
        if i in memo:
            return memo[i]
        v = a[i]
        if isinstance(v, dict):
            o = {}
            memo[i] = o
            o.update({k: h(x) for k, x in v.items()})
            return o
        if isinstance(v, list):
            if v and isinstance(v[0], str) and v[0] in ("Date", "Set", "Map"):
                return v[1] if len(v) > 1 else None
            o = []
            memo[i] = o
            o.extend(h(x) for x in v)
            return o
        return v
    return h(0)


def _price_range(s):
    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", (s or "").replace(",", ""))]
    if not nums:
        return None, None
    return min(nums), max(nums)


def _us_kind(name):
    return "SPAC IPO" if re.search(r"\bacquisition (corp|company|co\b|ltd|inc)|\bSPAC\b", name or "", re.I) else "IPO"


def refresh_us():
    res = []
    today = local_today("US").date()
    try:
        cal = _sk_data("/ipos/calendar/")
        n = 0
        for key in ("thisWeekData", "nextWeekData", "laterData"):
            for x in cal.get(key) or []:
                lo, hi = _price_range(x.get("ipoPriceRange"))
                name = (x.get("n") or "").strip()
                upsert({"id": f"US-{x['s']}-{(x.get('ipoDate') or '')[:7]}", "market": "US", "origin": "stockanalysis", "name": name, "ticker": x.get("s"),
                        "issuer_id": _ticker_issuer(x.get("s"), x.get("exchange")), "kind": _us_kind(name), "exchange_code": EXCH.get((x.get("exchange") or "").upper()),
                        "price_low": lo, "price_high": hi, "currency": "USD", "shares_offered": x.get("sharesOffered"), "offer_size": x.get("ds"),
                        "listing_date": x.get("ipoDate"), "dates_status": {"listing_date": "expected"},
                        "sources": [{"label": "stockanalysis.com IPO calendar (expected first trade date, price range, shares offered)", "url": f"{SA_BASE}/ipos/calendar/", "kind": "data provider", "checked": now_iso()},
                                    {"label": "SEC EDGAR filings (registration statement / prospectus)", "url": f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&company={quote_plus(name)}&type=S-1&dateb=&owner=include&count=40", "kind": "regulator", "checked": None}],
                        "notes": "US IPOs are priced by book-building the evening before the first trade; dates are expected until the deal prices. No public subscription window."})
                n += 1
        res.append({"provider": "stockanalysis calendar", "ok": True, "detail": f"{n} upcoming"})
    except Exception as e:
        res.append({"provider": "stockanalysis calendar", "ok": False, "detail": str(e)[:160]})
    try:
        rec = _sk_data("/ipos/")
        n = 0
        for x in rec.get("data") or []:
            d = x.get("ipoDate")
            if not d or (today - date.fromisoformat(d)).days > RECENT_DAYS:
                continue
            name = (x.get("n") or "").strip()
            upsert({"id": f"US-{x['s']}-{d[:7]}", "market": "US", "origin": "stockanalysis", "name": name, "ticker": x.get("s"),
                    "issuer_id": _ticker_issuer(x.get("s"), None), "kind": _us_kind(name), "exchange_code": None,
                    "price_final": x.get("ipoPrice"), "currency": "USD", "listing_date": d, "dates_status": {"listing_date": "confirmed"},
                    "sources": [{"label": "stockanalysis.com recent IPOs (IPO date and price)", "url": f"{SA_BASE}/ipos/", "kind": "data provider", "checked": now_iso()}],
                    "notes": f"Last observed price {x.get('ippc')} USD ({x.get('ipr'):+.1f}% vs IPO price) when read." if x.get("ippc") is not None and x.get("ipr") is not None else None})
            n += 1
        res.append({"provider": "stockanalysis recent", "ok": True, "detail": f"{n} listed in the last {RECENT_DAYS} days"})
    except Exception as e:
        res.append({"provider": "stockanalysis recent", "ok": False, "detail": str(e)[:160]})
    try:
        wd = _sk_data("/ipos/withdrawn/")
        n = 0
        for x in wd.get("initialData") or []:
            d = x.get("withdrawnDate")
            if not d or (today - date.fromisoformat(d)).days > RECENT_DAYS:
                continue
            lo, hi = _price_range(x.get("ipoPriceRange"))
            name = (x.get("n") or "").strip()
            upsert({"id": f"US-{x['s']}-WD", "market": "US", "origin": "stockanalysis", "name": name, "ticker": x.get("s"), "kind": _us_kind(name),
                    "state": "withdrawn", "price_low": lo, "price_high": hi, "currency": "USD", "shares_offered": x.get("sharesOffered"),
                    "dates_status": {}, "sources": [{"label": f"stockanalysis.com withdrawn IPOs (withdrawn {d})", "url": f"{SA_BASE}/ipos/withdrawn/", "kind": "data provider", "checked": now_iso()}],
                    "notes": f"Registration withdrawn on {d}."})
            n += 1
        res.append({"provider": "stockanalysis withdrawn", "ok": True, "detail": f"{n} withdrawn in the last {RECENT_DAYS} days"})
    except Exception as e:
        res.append({"provider": "stockanalysis withdrawn", "ok": False, "detail": str(e)[:160]})
    return res


def _clean_title(t):
    return re.sub(r"\s+-\s+[^-]{2,60}$", "", t or "").strip()


LEAD_QUERIES = {"EG": "Egypt IPO EGX subscription", "SA": "Saudi IPO Tadawul OR Nomu subscription", "AE": "UAE IPO ADX OR DFM subscription"}


def refresh_news(o, require=None):
    """Related coverage for one offering: Google News search results whose title names the issuer."""
    from .providers.feeds import _date, dedupe_key
    from lxml import etree
    q = o.get("news_query") or f"\"{o['name'].split('(')[0].strip()}\" IPO"
    url = f"https://news.google.com/rss/search?q={quote_plus(q)}&hl=en-US&gl=US&ceid=US:en"
    r = net.get(url, timeout=25, accept="application/rss+xml")
    if r.status_code != 200:
        raise net.FetchError(f"HTTP {r.status_code}", r.status_code, url)
    root = etree.fromstring(r.content, parser=etree.XMLParser(recover=True, resolve_entities=False, no_network=True))
    key_tokens = [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z\-]{2,}", re.sub(r"\(.*?\)", "", o["name"])) if w.lower() not in ("holding", "holdings", "company", "group", "for", "the", "plc", "inc", "corp", "financial", "investments", "insurance")][:2]
    n = 0
    con = db.conn()
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        src = it.find("source")
        publisher = src.text.strip() if src is not None and src.text else None
        t = _clean_title(title)
        if not t or not link or (key_tokens and not any(k in t.lower() for k in key_tokens)):
            continue
        if require and not re.search(require, t, re.I):
            continue
        if re.search(r"rights issue|rights offering|secondary offering|follow-on", t, re.I):
            continue
        dk, _ = dedupe_key(t, link)
        with db.write_lock():
            n += con.execute("INSERT OR IGNORE INTO ipo_news(ipo_id,title,publisher,published_at,url,dedupe,first_seen) VALUES(?,?,?,?,?,?,?)",
                             (o["id"], t, publisher, _date(it.findtext("pubDate")), link, dk, now_iso())).rowcount
            con.commit()
    return n


def refresh_all():
    from .marketdata import _status_set
    res = []
    try:
        res.append({"provider": "register", "ok": True, "detail": f"{load_register()} offerings from config/ipo-register.json"})
    except Exception as e:
        res.append({"provider": "register", "ok": False, "detail": f"{type(e).__name__}: {e}"})
    res += refresh_us()
    reg = {o["id"]: o for o in register()["offerings"]}
    news_ok = news_fail = 0
    targets = []
    for o in db.rows("SELECT * FROM ipo_offering"):
        st = status_of(o)
        if st in ("open", "upcoming", "pricing") or (st == "listed" and (o["origin"] == "register" or o["listing_date"] >= (date.today() - timedelta(days=21)).isoformat())):
            targets.append({**o, "news_query": (reg.get(o["id"]) or {}).get("news_query")})
    for o in targets[:25]:
        try:
            refresh_news(o)
            news_ok += 1
        except Exception:
            news_fail += 1
    for mk, q in LEAD_QUERIES.items():     # market-wide leads: headlines about offerings not in the register yet
        try:
            refresh_news({"id": f"LEADS-{mk}", "name": "", "news_query": q}, require=r"IPO|initial public offering|subscription|listing|book-?building|يكتتب|اكتتاب|طرح")
            news_ok += 1
        except Exception:
            news_fail += 1
    res.append({"provider": "news.google.com", "ok": news_fail == 0 or news_ok > 0, "detail": f"related news refreshed for {news_ok} offerings" + (f", {news_fail} failed" if news_fail else "")})
    ok = all(x["ok"] for x in res if x["provider"].startswith(("register", "stockanalysis")))
    return _status_set("ipo", ok, "; ".join(f"{x['provider']}: {x['detail']}" for x in res), res)


def due():
    st = db.kv_get("md_status:ipo") or {}
    last = st.get("last_attempt")
    if not last:
        return True
    return (datetime.now(timezone.utc) - datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds() >= INTERVAL


# ---------------------------------------------------------------- read models
def _decode(o):
    for c in ("dates_status", "eligibility", "documents", "sources"):
        try:
            o[c] = json.loads(o[c]) if o.get(c) else ([] if c != "dates_status" else {})
        except ValueError:
            o[c] = [] if c != "dates_status" else {}
    o["status"] = status_of(o)
    o["status_label"] = STATUS_LABEL.get(o["status"], o["status"])
    o["exchange_short"] = db.scalar("SELECT short FROM exchange WHERE code=?", (o["exchange_code"],)) if o.get("exchange_code") else None
    o["has_logo"] = bool(o.get("issuer_id") and db.scalar("SELECT logo IS NOT NULL FROM issuer WHERE id=?", (o["issuer_id"],)))
    # register entries are checked by hand: flag offering news published after the last check (price, dates, listing,
    # postponement), so a change in the offering is visible even before the entry is updated
    checked = max([x.get("checked") or "" for x in o["sources"]] or [""])[:10]
    o["checked"] = checked or None
    if o["origin"] == "register" and checked:
        o["news_since_check"] = [dict(r) for r in db.rows(
            "SELECT title, publisher, published_at, url FROM ipo_news WHERE ipo_id=? AND substr(published_at,1,10)>? ORDER BY published_at DESC", (o["id"], checked))
            if CHANGE_WORDS.search(r["title"])]
    else:
        o["news_since_check"] = []
    return o


def market_view(market):
    items = [_decode(o) for o in db.rows("SELECT * FROM ipo_offering WHERE market=?", (market,))]
    items = [o for o in items if o["status"] != "older"]
    def key(o):
        d = (o.get("listing_date") if o["status"] == "listed" else o.get("sub_open") or o.get("listing_date")) or "9999"
        d = int(re.sub(r"\D", "", d)[:8].ljust(8, "0"))
        return (STATUS_ORDER.index(o["status"]) if o["status"] in STATUS_ORDER else 99, -d if o["status"] == "listed" else d)
    items.sort(key=key)
    counts = {s: sum(1 for o in items if o["status"] == s) for s in STATUS_ORDER}
    for o in items:
        o["news_count"] = db.scalar("SELECT COUNT(*) FROM ipo_news WHERE ipo_id=?", (o["id"],))
    try:
        reg = register()
    except Exception:
        reg = {"checked": {}, "excluded": []}
    st = db.kv_get("md_status:ipo")
    return {"market": market, "tz": TZ[market], "today": local_today(market).date().isoformat(), "items": items, "counts": counts,
            "labels": STATUS_LABEL, "definitions": DEFINITIONS, "status": st, "register_check": (reg.get("checked") or {}).get(market),
            "source_kind": "automated (stockanalysis.com) + related news" if market == "US" else "register of official documents and named reports + related news",
            "excluded": [e for e in reg.get("excluded", []) if market == "AE" and ("ADX" in e["name"] or "DFM" in e["name"])],
            "leads": db.rows("SELECT title, publisher, published_at, url FROM ipo_news WHERE ipo_id=? ORDER BY published_at DESC LIMIT 12", (f"LEADS-{market}",)),
            "loaded": bool(st) or bool(items)}


def detail(ipo_id):
    o = db.row("SELECT * FROM ipo_offering WHERE id=?", (ipo_id,))
    if not o:
        return None
    o = _decode(o)
    o["news"] = db.rows("SELECT title, publisher, published_at, url FROM ipo_news WHERE ipo_id=? ORDER BY published_at DESC LIMIT 20", (ipo_id,))
    o["tz"] = TZ[o["market"]]
    o["definitions"] = DEFINITIONS
    return o
