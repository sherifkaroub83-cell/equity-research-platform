"""Local gold prices and USD exchange rates for each country page.

Independent of company extraction: its own sources, tables (gold_obs, fx_obs, spot_obs), refresh intervals and
status records. Pages only read stored observations; nothing is fetched on a page visit.

Quote direction is fixed everywhere: 1 USD = <rate> local currency units.
Gold is always per gram, in the market's currency. Each observation keeps its pricing basis:
  dealer-quote    a local dealer's published buy/sell board (iSagha, eDahab - Egypt)
  jeweller-group  the Dubai Jewellery Group's published daily retail rates (UAE)
  calculated      spot gold (USD per troy ounce) x FX / 31.1034768 x karat/24 - an indicative metal value,
                  no making charges, no VAT, no dealer margin
A percentage change is computed only between observations of the same market, provider, basis, karat and currency.
"""
import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone

from bs4 import BeautifulSoup

from . import db, net
from .db import now_iso

TROY_OUNCE_G = 31.1034768
KARATS = (24, 22, 21, 18)
MARKETS = {
    # default purity: the most widely quoted retail purity in that market
    "EG": {"currency": "EGP", "default": 21, "tz": "Africa/Cairo", "why": "21K is the standard jewellery purity quoted by Egyptian dealers"},
    "SA": {"currency": "SAR", "default": 21, "tz": "Asia/Riyadh", "why": "21K is the most common jewellery purity in Saudi Arabia"},
    "AE": {"currency": "AED", "default": 22, "tz": "Asia/Dubai", "why": "22K is the reference purity of the Dubai Jewellery Group's daily rates"},
    "US": {"currency": "USD", "default": 24, "tz": "America/New_York", "why": "US gold is quoted as fine (24K) metal; there is no published local retail board"},
}
PEGS = {  # published reference rates (fixed pegs), shown alongside market observations, never mixed with them
    "SAR": {"rate": 3.75, "label": "Official peg - Saudi Central Bank (SAMA)", "since": "1986", "url": "https://www.sama.gov.sa/en-US/"},
    "AED": {"rate": 3.6725, "label": "Official peg - Central Bank of the UAE", "since": "1997", "url": "https://www.centralbank.ae/en/"},
}
INTERVALS = {"gold": 30 * 60, "fx": 60 * 60}      # seconds between refreshes of each feed
STALE = {"gold": 36 * 3600, "fx": 36 * 3600}       # older than this (since its source time) = stale; dealer boards do not update overnight or at weekends
PROVIDERS = {
    "isagha": {"name": "iSagha (market.isagha.com)", "url": "https://market.isagha.com/"},
    "edahab": {"name": "eDahab", "url": "https://edahabapp.com/"},
    "djg": {"name": "Dubai Jewellery Group (dubaicityofgold.com)", "url": "https://dubaicityofgold.com/"},
    "swissquote": {"name": "Swissquote public quotes (XAU/USD bid/ask)", "url": "https://forex-data-feed.swissquote.com/public-quotes/bboquotes/instrument/XAU/USD"},
    "gold-api": {"name": "gold-api.com (XAU spot)", "url": "https://api.gold-api.com/price/XAU"},
    "cbe": {"name": "Central Bank of Egypt - official exchange rates", "url": "https://www.cbe.org.eg/en/economic-research/statistics/cbe-exchange-rates"},
    "er-api": {"name": "ExchangeRate-API open rates (daily composite)", "url": "https://open.er-api.com/v6/latest/USD"},
    "calc": {"name": "Calculated by this desk from spot gold and FX", "url": None},
}
BASIS_LABEL = {"dealer-quote": "Local dealer quote", "jeweller-group": "Local retail rate (jeweller group)", "calculated": "Calculated metal value"}
RATE_LABEL = {"official-buy-sell": "Official rate (bank buy / sell)", "market-composite": "Daily composite of market sources", "spot": "Market observation (spot)"}


def _utc(dt):
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _num(s):
    s = (s or "").replace(",", "").replace("٫", ".").strip()
    s = s.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))
    try:
        return float(s)
    except ValueError:
        return None


def _insert(sql, args):
    con = db.conn()
    with db.write_lock():
        n = con.execute(sql, args).rowcount
        con.commit()
    return n


# ---------------------------------------------------------------- parsers (pure functions, unit-tested)
AR_MONTHS = {"يناير": 1, "فبراير": 2, "مارس": 3, "أبريل": 4, "ابريل": 4, "مايو": 5, "يونيو": 6, "يوليو": 7, "أغسطس": 8, "اغسطس": 8,
             "سبتمبر": 9, "أكتوبر": 10, "اكتوبر": 10, "نوفمبر": 11, "ديسمبر": 12}


def parse_isagha(html, now=None):
    """iSagha's price board: per-karat buy/sell in EGP per gram, and 'آخر تحديث 27 نوفمبر 10:14 م' (Cairo time)."""
    from zoneinfo import ZoneInfo
    s = BeautifulSoup(html, "lxml")
    out = {}
    body = s.find(attrs={"data-testid": "board-gold"})
    for tr in (body.find_all("tr", attrs={"data-testid": "board-row"}) if body else []):
        k = tr.get("data-unit")
        if not (k and k.isdigit()):
            continue
        buy = tr.find(attrs={"data-testid": "board-buy"})
        sell = tr.find(attrs={"data-testid": "board-sell"})
        chg = tr.find(attrs={"data-testid": "board-change"})
        b, sl = _num(buy.get_text() if buy else None), _num(sell.get_text() if sell else None)
        if b or sl:
            out[int(k)] = {"buy": b, "sell": sl, "source_change": chg.get_text(strip=True) if chg else None}
    st = s.find(attrs={"data-testid": "board-status"})
    obs = None
    if st:
        m = re.search(r"(\d{1,2})\s+(\S+)\s+(\d{1,2}):(\d{2})\s*([صم])?", st.get_text(" ", strip=True))
        if m and m.group(2) in AR_MONTHS:
            tz = ZoneInfo("Africa/Cairo")
            now = now or datetime.now(tz)
            h = int(m.group(3)) % 12 + (12 if m.group(5) == "م" else 0)
            d = datetime(now.year, AR_MONTHS[m.group(2)], int(m.group(1)), h, int(m.group(4)), tzinfo=tz)
            if d > now + timedelta(days=2):          # a December board read in January
                d = d.replace(year=d.year - 1)
            obs = _utc(d)
    return {"karats": out, "obs_time": obs, "status_text": st.get_text(" ", strip=True) if st else None}


def parse_edahab(html):
    """eDahab home page: 'الذهب عيار 21: بيع: 5804 جنيه شراء: 5784 جنيه' (no publication time on the page)."""
    t = re.sub(r"\s+", " ", BeautifulSoup(html, "lxml").get_text(" ", strip=True))
    out = {}
    for m in re.finditer(r"عيار\s*(\d{2})\s*:?\s*بيع\s*:?\s*([\d,.]+)\s*جنيه\s*شراء\s*:?\s*([\d,.]+)", t):
        out[int(m.group(1))] = {"sell": _num(m.group(2)), "buy": _num(m.group(3))}
    return {"karats": out, "obs_time": None}


def parse_djg(fragment):
    """Dubai Jewellery Group rate fragment (admin-ajax 'sortd_gold_price'). Returns {} when it says 'unavailable'."""
    t = re.sub(r"\s+", " ", BeautifulSoup(fragment or "", "lxml").get_text(" ", strip=True))
    if not t or re.search(r"unavailable", t, re.I):
        return {"karats": {}, "text": t}
    out = {}
    for m in re.finditer(r"\b(24|22|21|18)\s*K(?:arat|t)?\b[^0-9]{0,40}?([\d,]+\.\d+|[\d,]{3,})", t, re.I):
        v = _num(m.group(2))
        if v and 50 < v < 5000:
            out.setdefault(int(m.group(1)), {"value": v})
    return {"karats": out, "text": t}


def parse_cbe(html):
    """CBE official rates page: 'Rates for Date: 26/11/2026 ... US Dollar 54.7709 54.9097'."""
    t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
    d = re.search(r"Rates for Date:\s*(\d{1,2})/(\d{1,2})/(\d{4})", t)
    m = re.search(r"US Dollar\s+([\d.]+)\s+([\d.]+)", t)
    if not (d and m):
        return None
    return {"date": f"{d.group(3)}-{int(d.group(2)):02d}-{int(d.group(1)):02d}", "buy": float(m.group(1)), "sell": float(m.group(2))}


def calc_per_gram(spot_usd_oz, fx, karat):
    return spot_usd_oz / TROY_OUNCE_G * (karat / 24) * fx


# ---------------------------------------------------------------- refreshers (each records its own status)
def _status_set(feed, ok, detail, sources):
    st = db.kv_get(f"md_status:{feed}") or {}
    st.update(last_attempt=now_iso(), ok=ok, detail=detail, sources=sources)
    if ok:
        st["last_success"] = st["last_attempt"]
    db.kv_set(f"md_status:{feed}", st)
    return st


def _get(provider, url, **kw):
    """One request; returns (response, None) or (None, reason). Never raises."""
    try:
        r = net.get(url, timeout=25, **kw) if "data" not in kw else net.post(url, kw.pop("data"), timeout=25, **kw)
    except net.FetchError as e:
        return None, str(e)
    if r.status_code != 200:
        return None, f"HTTP {r.status_code}" + (" (bot-protection challenge, not bypassed)" if net.CHALLENGE.search(r.text[:3000]) else "")
    return r, None


def refresh_spot():
    res = []
    r, err = _get("swissquote", PROVIDERS["swissquote"]["url"])
    if r:
        try:
            j = r.json()
            p = j[0]["spreadProfilePrices"][0]
            bid, ask = p["bid"], p["ask"]
            ts = _utc(datetime.fromtimestamp(j[0]["ts"] / 1000, timezone.utc))
            _insert("INSERT OR IGNORE INTO spot_obs(instrument,provider,bid,ask,mid,obs_time,retrieved_at,source_url) VALUES('XAUUSD','swissquote',?,?,?,?,?,?)",
                    (bid, ask, round((bid + ask) / 2, 3), ts, now_iso(), PROVIDERS["swissquote"]["url"]))
            res.append({"provider": "swissquote", "ok": True, "detail": f"XAU/USD {bid}/{ask} at {ts}"})
        except Exception as e:
            res.append({"provider": "swissquote", "ok": False, "detail": f"unexpected response ({type(e).__name__})"})
    else:
        res.append({"provider": "swissquote", "ok": False, "detail": err})
    r, err = _get("gold-api", PROVIDERS["gold-api"]["url"])
    if r:
        try:
            j = r.json()
            _insert("INSERT OR IGNORE INTO spot_obs(instrument,provider,bid,ask,mid,obs_time,retrieved_at,source_url) VALUES('XAUUSD','gold-api',NULL,NULL,?,?,?,?)",
                    (float(j["price"]), j["updatedAt"], now_iso(), PROVIDERS["gold-api"]["url"]))
            res.append({"provider": "gold-api", "ok": True, "detail": f"XAU {j['price']} at {j['updatedAt']}"})
        except Exception as e:
            res.append({"provider": "gold-api", "ok": False, "detail": f"unexpected response ({type(e).__name__})"})
    else:
        res.append({"provider": "gold-api", "ok": False, "detail": err})
    return res


def latest_spot():
    """Swissquote's bid/ask (a dealing quote) unless it is more than 12 h older than gold-api's reference price."""
    sq = db.row("SELECT * FROM spot_obs WHERE instrument='XAUUSD' AND provider='swissquote' ORDER BY obs_time DESC LIMIT 1")
    ga = db.row("SELECT * FROM spot_obs WHERE instrument='XAUUSD' AND provider<>'swissquote' ORDER BY obs_time DESC LIMIT 1")
    if sq and (not ga or _age_hours(sq["obs_time"]) - _age_hours(ga["obs_time"]) <= 12):
        return sq
    return ga or sq


def refresh_fx():
    res = []
    r, err = _get("cbe", PROVIDERS["cbe"]["url"])
    p = parse_cbe(r.text) if r else None
    if p:
        _insert("""INSERT OR IGNORE INTO fx_obs(quote,provider,rate_type,buy,sell,mid,obs_time,retrieved_at,source_url,note)
                   VALUES('EGP','cbe','official-buy-sell',?,?,?,?,?,?,?)""",
                (p["buy"], p["sell"], round((p["buy"] + p["sell"]) / 2, 4), p["date"], now_iso(), PROVIDERS["cbe"]["url"], "CBE official rate for the date shown; buy = rate at which banks buy USD"))
        res.append({"provider": "cbe", "ok": True, "detail": f"USD {p['buy']}/{p['sell']} for {p['date']}"})
    else:
        res.append({"provider": "cbe", "ok": False, "detail": err or "rates table not found on the page"})
    r, err = _get("er-api", PROVIDERS["er-api"]["url"])
    if r:
        try:
            j = r.json()
            ts = _utc(datetime.fromtimestamp(j["time_last_update_unix"], timezone.utc))
            for cur in ("EGP", "SAR", "AED"):
                _insert("""INSERT OR IGNORE INTO fx_obs(quote,provider,rate_type,mid,obs_time,retrieved_at,source_url,note)
                           VALUES(?,'er-api','market-composite',?,?,?,?,?)""",
                        (cur, float(j["rates"][cur]), ts, now_iso(), PROVIDERS["er-api"]["url"], "daily composite of market sources, updated once a day"))
            res.append({"provider": "er-api", "ok": True, "detail": f"EGP {j['rates']['EGP']}, SAR {j['rates']['SAR']}, AED {j['rates']['AED']} as of {ts}"})
        except Exception as e:
            res.append({"provider": "er-api", "ok": False, "detail": f"unexpected response ({type(e).__name__})"})
    else:
        res.append({"provider": "er-api", "ok": False, "detail": err})
    ok = any(x["ok"] for x in res)
    return _status_set("fx", ok, "; ".join(f"{x['provider']}: {x['detail']}" for x in res), res)


def fx_for(quote):
    """The FX input for a calculated gold value: the official rate's mid where one is published, else the composite."""
    if quote == "USD":
        return {"mid": 1.0, "provider": None, "rate_type": None, "obs_time": None}
    return db.row("""SELECT * FROM fx_obs WHERE quote=? ORDER BY CASE rate_type WHEN 'official-buy-sell' THEN 0 ELSE 1 END, obs_time DESC LIMIT 1""", (quote,))


def refresh_gold():
    res = refresh_spot()
    # Egypt: local dealer boards
    r, err = _get("isagha", PROVIDERS["isagha"]["url"])
    p = parse_isagha(r.text) if r else None
    if p and p["karats"] and p["obs_time"]:
        for k, v in p["karats"].items():
            _insert("""INSERT OR IGNORE INTO gold_obs(market,provider,basis,karat,currency,buy,sell,making_included,vat_included,obs_time,retrieved_at,source_url,note)
                       VALUES('EG','isagha','dealer-quote',?,'EGP',?,?,NULL,NULL,?,?,?,?)""",
                    (k, v["buy"], v["sell"], p["obs_time"], now_iso(), PROVIDERS["isagha"]["url"],
                     json.dumps({"source_change": v.get("source_change"), "status": p["status_text"]}, ensure_ascii=False)))
        res.append({"provider": "isagha", "ok": True, "detail": f"{len(p['karats'])} purities, board updated {p['obs_time']}"})
    else:
        res.append({"provider": "isagha", "ok": False, "detail": err or "price board not found"})
        r, err = _get("edahab", PROVIDERS["edahab"]["url"])
        e = parse_edahab(r.text) if r else None
        if e and e["karats"]:
            ts = now_iso()   # eDahab prints no time: the retrieval time is recorded and labelled as such
            for k, v in e["karats"].items():
                _insert("""INSERT OR IGNORE INTO gold_obs(market,provider,basis,karat,currency,buy,sell,obs_time,retrieved_at,source_url,note)
                           VALUES('EG','edahab','dealer-quote',?,'EGP',?,?,?,?,?,?)""",
                        (k, v["buy"], v["sell"], ts, ts, PROVIDERS["edahab"]["url"], "source prints no publication time; time shown is when it was read"))
            res.append({"provider": "edahab", "ok": True, "detail": f"{len(e['karats'])} purities (no publication time on the page)"})
        else:
            res.append({"provider": "edahab", "ok": False, "detail": err or "prices not found"})
    # UAE: Dubai Jewellery Group daily rates
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo("Asia/Dubai")).date().isoformat()
    r, err = _get("djg", "https://dubaicityofgold.com/wp-admin/admin-ajax.php", data={"action": "sortd_gold_price", "date": today},
                  headers={"Referer": "https://dubaicityofgold.com/"})
    if r:
        try:
            frag = r.json().get("data")
        except Exception:
            frag = None
        d = parse_djg(frag)
        if d["karats"]:
            for k, v in d["karats"].items():
                _insert("""INSERT OR IGNORE INTO gold_obs(market,provider,basis,karat,currency,value,obs_time,retrieved_at,source_url,note)
                           VALUES('AE','djg','jeweller-group',?,'AED',?,?,?,?,?)""",
                        (k, v["value"], today, now_iso(), PROVIDERS["djg"]["url"], f"rates published for {today}"))
            res.append({"provider": "djg", "ok": True, "detail": f"{len(d['karats'])} purities for {today}"})
        else:
            res.append({"provider": "djg", "ok": False, "detail": f"no rates published for {today} (its page shows: {d['text'].split('Updated')[0].strip()[:60] or 'nothing'})"})
    else:
        res.append({"provider": "djg", "ok": False, "detail": err})
    # calculated values for every market and purity, from the latest spot and the FX input
    spot = latest_spot()
    calc_n = 0
    if spot:
        for mk, cfg in MARKETS.items():
            fx = fx_for(cfg["currency"])
            if not fx:
                continue
            inputs = {"spot": {"provider": spot["provider"], "usd_per_oz": spot["mid"], "bid": spot["bid"], "ask": spot["ask"], "obs_time": spot["obs_time"], "url": spot["source_url"]},
                      "fx": None if cfg["currency"] == "USD" else {"provider": fx["provider"], "rate_type": fx["rate_type"], "usd_to_local": fx["mid"], "obs_time": fx["obs_time"], "url": fx["source_url"]},
                      "formula": f"spot / {TROY_OUNCE_G} g x karat/24" + ("" if cfg["currency"] == "USD" else " x FX")}
            for k in KARATS:
                calc_n += _insert("""INSERT OR IGNORE INTO gold_obs(market,provider,basis,karat,currency,value,making_included,vat_included,obs_time,retrieved_at,source_url,inputs,note)
                                     VALUES(?,'calc','calculated',?,?,?,0,0,?,?,NULL,?,?)""",
                                  (mk, k, cfg["currency"], round(calc_per_gram(spot["mid"], fx["mid"], k), 4), spot["obs_time"], now_iso(),
                                   json.dumps(inputs), "indicative metal value: no making charges, VAT or dealer margin"))
        res.append({"provider": "calc", "ok": True, "detail": f"calculated from {spot['provider']} spot at {spot['obs_time']} ({calc_n} new values)"})
    else:
        res.append({"provider": "calc", "ok": False, "detail": "no spot gold observation stored"})
    ok = any(x["ok"] for x in res)
    return _status_set("gold", ok, "; ".join(f"{x['provider']}: {x['detail']}" for x in res), res)


# ---------------------------------------------------------------- read models for the pages
def _age_hours(iso):
    if not iso:
        return None
    d = datetime.fromisoformat((iso + "T23:59:59Z" if len(iso) == 10 else iso).replace("Z", "+00:00"))
    return (datetime.now(timezone.utc) - d).total_seconds() / 3600


def _change(row, price_col):
    """Change against the same market, provider, basis, karat and currency about a day earlier (>= 20 h)."""
    cur = row[price_col]
    if cur is None:
        return None
    t = row["obs_time"]
    ref = (datetime.fromisoformat((t + "T12:00:00Z" if len(t) == 10 else t).replace("Z", "+00:00")) - timedelta(hours=20))
    prev = db.row(f"""SELECT {price_col} v, obs_time FROM gold_obs WHERE market=? AND provider=? AND basis=? AND karat=? AND currency=?
                      AND obs_time<=? AND {price_col} IS NOT NULL ORDER BY obs_time DESC LIMIT 1""",
                  (row["market"], row["provider"], row["basis"], row["karat"], row["currency"], _utc(ref)))
    if not prev or not prev["v"]:
        return None
    return {"pct": round((cur / prev["v"] - 1) * 100, 3), "abs": round(cur - prev["v"], 4), "vs_time": prev["obs_time"], "vs_value": prev["v"],
            "field": price_col, "basis": "same source, purity, currency and pricing basis"}


def gold_view(market):
    cfg = MARKETS[market]
    out = {"market": market, "currency": cfg["currency"], "unit": "gram", "default_karat": cfg["default"], "default_reason": cfg["why"],
           "karats": {}, "status": db.kv_get("md_status:gold"), "interval_minutes": INTERVALS["gold"] // 60,
           "troy_ounce_g": TROY_OUNCE_G, "spot": latest_spot()}
    for k in KARATS:
        obs = []
        for basis in ("dealer-quote", "jeweller-group", "calculated"):
            r = db.row("SELECT * FROM gold_obs WHERE market=? AND karat=? AND basis=? ORDER BY obs_time DESC LIMIT 1", (market, k, basis))
            if not r:
                continue
            col = "sell" if r["sell"] is not None else "value"
            r["inputs"] = json.loads(r["inputs"]) if r["inputs"] else None
            r["basis_label"] = BASIS_LABEL[basis]
            r["provider_name"] = PROVIDERS.get(r["provider"], {}).get("name", r["provider"])
            r["age_hours"] = _age_hours(r["obs_time"])
            r["stale"] = r["age_hours"] is not None and r["age_hours"] > STALE["gold"] / 3600 * (4 if basis == "jeweller-group" else 1)
            r["change"] = _change(r, col)
            try:
                r["note_data"] = json.loads(r["note"]) if r["note"] and r["note"].startswith("{") else None
            except ValueError:
                r["note_data"] = None
            obs.append(r)
        # the best quote: a fresh local published price; the calculated value is the fallback (and always shown as such)
        local = [o for o in obs if o["basis"] != "calculated" and not o["stale"]]
        best = local[0] if local else next((o for o in obs if o["basis"] == "calculated"), obs[0] if obs else None)
        out["karats"][k] = {"best": best, "all": obs}
    return out


def fx_view(market):
    cfg = MARKETS[market]
    st = db.kv_get("md_status:fx")
    if cfg["currency"] == "USD":
        others = []
        for cur in ("EGP", "SAR", "AED"):
            r = db.row("SELECT * FROM fx_obs WHERE quote=? ORDER BY CASE rate_type WHEN 'official-buy-sell' THEN 0 ELSE 1 END, obs_time DESC LIMIT 1", (cur,))
            if r:
                r["label"] = RATE_LABEL.get(r["rate_type"], r["rate_type"])
                r["provider_name"] = PROVIDERS.get(r["provider"], {}).get("name", r["provider"])
            others.append({"quote": cur, "obs": r})
        return {"market": market, "base": "USD", "is_base": True, "others": others, "status": st}
    rates = []
    for rt in ("official-buy-sell", "market-composite"):
        r = db.row("SELECT * FROM fx_obs WHERE quote=? AND rate_type=? ORDER BY obs_time DESC LIMIT 1", (cfg["currency"], rt))
        if not r:
            continue
        prev = db.row("SELECT mid, obs_time FROM fx_obs WHERE quote=? AND rate_type=? AND provider=? AND obs_time<? ORDER BY obs_time DESC LIMIT 1",
                      (r["quote"], rt, r["provider"], r["obs_time"]))
        r["change"] = {"pct": round((r["mid"] / prev["mid"] - 1) * 100, 4), "vs_time": prev["obs_time"], "basis": "same provider and rate type"} if prev and prev["mid"] else None
        r["label"] = RATE_LABEL.get(rt, rt)
        r["provider_name"] = PROVIDERS.get(r["provider"], {}).get("name", r["provider"])
        r["age_hours"] = _age_hours(r["obs_time"])
        r["stale"] = r["age_hours"] is not None and r["age_hours"] > STALE["fx"] / 3600 * (3 if len(r["obs_time"]) == 10 else 1)
        rates.append(r)
    return {"market": market, "base": "USD", "quote": cfg["currency"], "is_base": False, "direction": f"1 USD = x {cfg['currency']}",
            "rates": rates, "peg": PEGS.get(cfg["currency"]), "status": st, "interval_minutes": INTERVALS["fx"] // 60}


# ---------------------------------------------------------------- background refresh (separate from the extraction queue)
_started = False
_run_lock = threading.Lock()


def due(feed):
    st = db.kv_get(f"md_status:{feed}") or {}
    last = st.get("last_attempt")
    if not last:
        return True
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds()
    return age >= INTERVALS.get(feed, 3600)


def refresh(feed):
    from . import ipos
    fn = {"gold": refresh_gold, "fx": refresh_fx, "ipo": ipos.refresh_all}[feed]
    with _run_lock:
        try:
            return fn()
        except Exception as e:   # a refresh failure is recorded, never raised into the scheduler
            return _status_set(feed, False, f"refresh crashed: {type(e).__name__}: {e}", [])


def _loop():
    from . import ipos
    time.sleep(5)
    while True:
        for feed in ("fx", "gold", "ipo"):
            try:
                if (due(feed) if feed != "ipo" else ipos.due()):
                    refresh(feed)
            except Exception:
                pass
        time.sleep(60)


def start_background():
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="marketdata").start()
