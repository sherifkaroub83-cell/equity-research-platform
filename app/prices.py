"""Prices as an independent service: market-wide quote refresh, automatic schedule, history backfill.

Separate from financial extraction: own jobs (price_job), own thread, its own requests. Financial extraction no
longer fetches prices; after a company run it only asks this service to refresh that company's listings.

Refresh job (one market, or one exchange of it):
  0. EGX          - the official EGX market watch (beta.egx.com.eg BFF, one request for every stock that traded in the
                    session; ~15 min delayed during the session, the official close after it). Matched by ISIN.
  1. index levels - Mubasher market page (EG/SA/AE, one request) and Yahoo spark for index symbols (one request)
  2. listings     - Yahoo spark, 20 symbols per request, two Yahoo hosts alternated; per-host pacing, Retry-After
                    and backoff come from app/net.py. A symbol without a usable answer is passed on, never retried
                    in a loop.
  3. fallback     - stockanalysis.com exchange list (one request per exchange: every stock's price and daily change)
                    for listings Yahoo did not answer, and for ADX, which Yahoo does not cover.
  4. resolver     - listings still without a price are tried one by one on stockanalysis quote pages in a separate,
                    bounded pass after the job has finished, so an unresolved company never delays the market.

Change is always the provider's latest price against the previous trading session's close on the same price basis
(Yahoo: the prior daily bar of the same split-adjusted series; stockanalysis: its published daily change). With no
meaningful previous close (missing or zero) the change is stored as unknown, never as zero.
"""
import json
import threading
import time
import traceback
import uuid
from datetime import date, datetime, timedelta, timezone

from . import activity, db, net, providers, tradingcal
from .db import now_iso

YAHOO_HOSTS = ("query1.finance.yahoo.com", "query2.finance.yahoo.com")
SPARK_BATCH = 20
SA_LISTS = {"EG-EGX": "/list/egyptian-stock-exchange/", "SA-MAIN": "/list/saudi-stock-exchange/", "SA-NOMU": "/list/saudi-stock-exchange/",
            "AE-DFM": "/list/dubai-financial-market/", "AE-ADX": "/list/abu-dhabi-securities-exchange/"}
NO_YAHOO = {"AE-ADX"}                 # Yahoo has no ADX equities
RESOLVER_MAX = 30                     # per job: one-by-one quote pages for listings no bulk source answered
DEFAULTS = {"auto": True, "open_minutes": 10, "closed_hours": 6}
MARKETS = ("EG", "SA", "AE", "US")

_lock = threading.RLock()
_active = {}                          # market -> job id
_started = False
_history_q = []
_history_busy = set()


def settings():
    s = dict(DEFAULTS)
    s.update(db.kv_get("price_settings") or {})
    return s


def set_settings(**kw):
    s = settings()
    s.update({k: v for k, v in kw.items() if k in DEFAULTS and v is not None})
    db.kv_set("price_settings", s)
    return s


def _utc(ts):
    return datetime.fromtimestamp(ts, timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------------------------------------- listings in scope
def scope_listings(market, exchange=None):
    """Every listing shown in the market's directory (or one exchange of it), regardless of table page or search."""
    w = "(l.is_primary=1 OR i.market<>substr(l.exchange_code,1,2))"
    if exchange:
        return db.rows(f"SELECT l.*, i.market issuer_market FROM listing l JOIN issuer i ON i.id=l.issuer_id WHERE l.exchange_code=? AND {w}", (exchange,))
    return db.rows(f"SELECT l.*, i.market issuer_market FROM listing l JOIN issuer i ON i.id=l.issuer_id WHERE substr(l.exchange_code,1,2)=? AND {w}", (market,))


# ---------------------------------------------------------------------------------------------- parsing (pure)
def parse_spark(resp, exchange, now=None):
    """One Yahoo spark entry -> observation dict, or (None, reason)."""
    m = resp.get("meta") or {}
    ts = resp.get("timestamp") or []
    closes = ((resp.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
    off = timedelta(seconds=m.get("gmtoffset") or 0)
    bars = []
    for t, c in zip(ts, closes):
        if c is not None:
            bars.append(((datetime.fromtimestamp(t, timezone.utc) + off).date().isoformat(), float(c)))
    seen = {}
    for d, c in bars:
        seen[d] = c
    bars = sorted(seen.items())
    mt, price = m.get("regularMarketTime"), m.get("regularMarketPrice")
    mdate = (datetime.fromtimestamp(mt, timezone.utc) + off).date().isoformat() if mt else None
    if bars and mdate and price is not None and (date.fromisoformat(bars[-1][0]) - date.fromisoformat(mdate)).days > 20 and abs(bars[-1][1] - price) < 1e-9:
        # Yahoo's Egypt quotes stopped on 23 Jul 2024 and its daily series repeats that frozen price under new dates
        # (ORAS.CA: 71.05 on 26 Nov 2026 while EGX shows ~790): not an observation of the session it is dated
        return None, f"frozen series: the daily bar repeats the {mdate} quote"
    if bars and (not mdate or mdate < bars[-1][0] or price is None):
        # the headline quote lags its own daily series (Yahoo's Egypt quotes): use the latest dated daily close
        trade_date, price = bars[-1]
        obs, inferred, qtype = tradingcal.session_close_utc(exchange, date.fromisoformat(trade_date)), 1, "end-of-day (daily bar)"
    elif price is not None and mdate:
        trade_date, obs, inferred = mdate, _utc(mt), 0
        st = tradingcal.status(exchange, now)
        qtype = "delayed intraday" if st["state"] == "open" and trade_date == (now or datetime.now(tradingcal.tz(exchange))).astimezone(tradingcal.tz(exchange)).date().isoformat() else "session close"
    else:
        return None, "no price in the response"
    vol = m.get("regularMarketVolume") if not inferred else None      # the session's share volume so far (cumulative)
    at = (now.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z") if now else now_iso())
    prior = [c for d, c in bars if d < trade_date]
    prev = prior[-1] if prior else None
    chg = pct = None
    if prev:                                   # None or 0 -> unknown change
        chg = price - prev
        pct = chg / prev * 100
    return {"price": float(price), "prev_close": prev, "change": chg, "change_pct": pct, "trade_date": trade_date, "obs_time": obs,
            "obs_inferred": inferred, "quote_type": qtype, "currency": m.get("currency"), "bars": bars,
            "volume": float(vol) if vol is not None else None,
            "activity_status": (activity.status_for(exchange, trade_date, at) if exchange in tradingcal.EXCHANGES else "final") if vol is not None else None}, None


def parse_sa_row(row, exchange, now=None):
    """stockanalysis exchange-list row -> observation. The list is 'updated daily' and carries no time: the session is
    the exchange's latest completed session, stored with obs_inferred=1."""
    p, cp = row.get("price"), row.get("change")
    if p is None:
        return None, "no price in the list"
    sess = tradingcal.last_completed(exchange, now) or date.today()
    qtype = "end-of-day list"
    if exchange in tradingcal.EXCHANGES:
        z = tradingcal.tz(exchange)
        cl = tradingcal.session(exchange, sess)
        if cl and ((now or datetime.now(z)).astimezone(z) - cl[1]).total_seconds() < 12 * 3600:
            # the list is 'updated daily' without a time: within 12 h of a close it may still show the session before,
            # so it is dated conservatively (never fresher than it can be shown to be)
            sess = tradingcal.prev_session(exchange, sess) or sess
            qtype = "end-of-day list (session not yet confirmed)"
    prev = p / (1 + cp / 100) if cp is not None and cp > -100 else None
    chg = (p - prev) if prev else None
    return {"price": float(p), "prev_close": prev, "change": chg, "change_pct": cp if prev else None, "trade_date": sess.isoformat(),
            "obs_time": tradingcal.session_close_utc(exchange, sess), "obs_inferred": 1, "quote_type": qtype,
            "currency": None, "market_cap": row.get("marketCap")}, None


def sa_quote_obs(q, exchange):
    """stockanalysis quote page -> observation. Its end-of-day pages give the session date only ('...T00:00:00Z'):
    that is stored as the session's close time with obs_inferred=1, never as an observation at midnight."""
    prev = q.get("prev_close")
    td = q.get("trade_date") or q["obs_time"][:10]
    date_only = q["obs_time"].endswith("T00:00:00Z") or q.get("delay") == "end-of-day"
    obs_t = tradingcal.session_close_utc(exchange, date.fromisoformat(td)) if date_only and exchange in tradingcal.EXCHANGES else q["obs_time"]
    vol = q.get("volume")
    return {"price": q["price"], "prev_close": prev, "change": (q["price"] - prev) if prev else None, "change_pct": ((q["price"] / prev - 1) * 100) if prev else None,
            "trade_date": td, "obs_time": obs_t, "obs_inferred": 1 if date_only else 0,
            "quote_type": "end-of-day (quote page)" if date_only else "delayed intraday", "currency": q.get("currency"),
            "volume": float(vol) if vol is not None else None,
            "activity_status": ("final" if date_only else activity.status_for(exchange, td, now_iso()) if exchange in tradingcal.EXCHANGES else "intraday") if vol is not None else None}


# ---------------------------------------------------------------------------------------------- EGX official market watch
EGX_BFF = "https://beta.egx.com.eg/api/bff/egx/market-watch"
EGX_HEADERS = {"Accept": "application/json", "x-egx-bff-request": "1", "Referer": "https://beta.egx.com.eg/en/market/market-watch"}
EGX_CACHE_S = 60                      # one bulk request serves every refresh within a minute
EGX_CURRENCY = {"Egyptian Pound": "EGP", "US Dollar": "USD", "Euro": "EUR"}
EGX_VALUE_CCY = "EGP"                 # the watch's 'value' is in EGP for every line: on USD lines value / volume is the
                                      # USD price times the EGP rate (MOIL 29 Nov 2026: 0.679 USD, value/volume 37.10)


def egx_currency(label):
    """'US Dollar ($)' and 'US Dollar' -> USD; unknown labels -> None."""
    label = (label or "").split("(")[0].strip()
    return EGX_CURRENCY.get(label)
_egx_cache = {}


def egx_market_watch(search=None):
    """The official EGX market watch (the beta site's own data service; no script challenge). Bulk: every stock that has
    traded in the session, one request. With search: the rows matching a ticker or name (single-company refresh).
    Returns (rows, url, fetched_at)."""
    from urllib.parse import urlencode
    key = search or "*"
    hit = _egx_cache.get(key)
    if hit and time.time() - hit[2] < EGX_CACHE_S:
        return hit[0], hit[1], hit[3]
    params = {"Page": 1, "PageSize": 50 if search else 600, "SortBy": "Value", "SortDescending": "true"}
    if search:
        params["Search"] = search
    url = f"{EGX_BFF}?{urlencode(params)}"
    r = net.get(url, headers=EGX_HEADERS, timeout=40, retries=1)
    if r.status_code != 200 or not r.text.lstrip().startswith("{"):
        raise net.FetchError(f"EGX market watch HTTP {r.status_code}" + (" (request rejected by the site's firewall)" if "Request Rejected" in r.text else ""), r.status_code, url)
    d = r.json()
    if not d.get("success"):
        raise net.FetchError(f"EGX market watch: {d.get('message')}", r.status_code, url)
    rows = (d.get("data") or {}).get("data") or []
    fetched = now_iso()
    _egx_cache[key] = (rows, url, time.time(), fetched)
    return rows, url, fetched


def parse_egx_row(row, now=None):
    """EGX market-watch row -> observation. writeTime ('YYYYMMDDHHMM', Cairo) is the source observation time and decides
    the session; lastTradeDate is not used (it carries the previous session date during a session). While the session
    is open the price is the last trade (delayed ~15 min); once it has closed, the official close price."""
    wt = row.get("writeTime")
    if not wt or len(wt) < 12:
        return None, "no observation time"
    z = tradingcal.tz("EG-EGX")
    obs_local = datetime(int(wt[:4]), int(wt[4:6]), int(wt[6:8]), int(wt[8:10]), int(wt[10:12]), tzinfo=z)
    td = obs_local.date()
    sess = tradingcal.session("EG-EGX", td)
    now = (now or datetime.now(z)).astimezone(z)
    closed = bool(sess) and now >= sess[1] and obs_local >= sess[1] - timedelta(minutes=1)
    last, close, prev = row.get("lastPrice"), row.get("closePrice"), row.get("prevClose")
    price = (close or last) if closed else (last or close)
    if not price:
        return None, "no price"
    chg = (price - prev) if prev else None
    obs = obs_local.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    # activity: 'volume' = shares, 'value' = traded value (EGP), 'trades' = executed trades; each is the session's
    # running total at writeTime (final once observed FINAL_AFTER_CLOSE minutes after the close). Missing -> NULL.
    vol, val, trd = row.get("volume"), row.get("value"), row.get("trades")
    return {"price": float(price), "prev_close": prev or None, "change": chg, "change_pct": (chg / prev * 100) if prev else None,
            "trade_date": td.isoformat(), "obs_time": obs, "obs_inferred": 0,
            "quote_type": "session close (EGX official)" if closed else "delayed intraday (EGX, ~15 min)",
            "currency": egx_currency(row.get("curr")), "egx_close": close, "egx_last": last,
            "volume": float(vol) if vol is not None else None, "turnover": float(val) if val is not None else None,
            "turnover_ccy": EGX_VALUE_CCY if val is not None else None, "trades": int(trd) if trd is not None else None,
            "activity_status": activity.status_for("EG-EGX", td.isoformat(), obs),
            "bar": {"d": td.isoformat(), "o": row.get("openPrice") or None, "h": row.get("high") or None, "l": row.get("low") or None, "c": close,
                    "v": float(vol) if vol is not None else None, "t": float(val) if val is not None else None, "tc": EGX_VALUE_CCY if val is not None else None,
                    "n": int(trd) if trd is not None else None, "seen": obs} if closed and close else None}, None


def _egx_pass(listings, stats, counts, job_id, done):
    ls = [l for l in listings if l["exchange_code"] == "EG-EGX" and l.get("isin") and l["id"] not in done]
    if not ls:
        return
    t0 = time.time()
    try:
        if len(ls) <= 3:              # a company page: one small search per listing instead of the whole market
            rows, url = [], None
            for l in ls:
                rr, url, _ = egx_market_watch(search=l.get("ticker") or l["isin"])
                rows += rr
                stats.add("egx", requests=1)
        else:
            rows, url, _ = egx_market_watch()
            stats.add("egx", requests=1)
    except Exception as e:
        stats.add("egx", requests=1, failed_requests=1, error=str(e)[:160])
        stats.add("egx", seconds=time.time() - t0)
        for l in ls:
            stats.note(l["id"], "egx", f"failed: {str(e)[:100]}")
        return
    by_isin = {(r.get("isin") or "").upper(): r for r in rows}
    st = tradingcal.status("EG-EGX")
    con = db.conn()
    with db.write_lock():
        sid = db.add_source("egx", "quote-list", url, "EGX market watch (official; beta.egx.com.eg)", con=con)
        for l in ls:
            row = by_isin.get(l["isin"].upper())
            if not row:
                # the market watch lists the stocks that have traded in the session: absence = no trades yet today
                stats.note(l["id"], "egx", "not in the EGX market watch (no trades in the session so far)" if st["state"] == "open" else "not in the EGX market watch")
                continue
            q, why = parse_egx_row(row)
            if not q:
                stats.note(l["id"], "egx", why)
                continue
            out = store(con, l, q, "egx", job_id, sid)
            counts[out] = counts.get(out, 0) + 1
            stats.outcome(l["id"], "egx", out, q)
            if out != "rejected" and q.get("bar") and q["activity_status"] == "final":
                # the official session record becomes a daily bar (as traded) once the session is final
                activity.store_bars(con, l, "egx", [q["bar"]], sid)
            if out != "rejected":
                done.add(l["id"])
                stats.add("egx", ok=1)
        con.commit()
    stats.add("egx", seconds=time.time() - t0)


def _finish_checks(listings, stats):
    """One line per listing on what this refresh found, kept apart from the displayed observation's own times."""
    t = now_iso()
    con = db.conn()
    with db.write_lock():
        for l in listings:
            outs = stats.o.get(l["id"], [])
            notes = stats.n.get(l["id"], [])
            if any(o == "added" for _, o, _ in outs):
                p, _, q = next(x for x in outs if x[1] == "added")
                res, ok = f"newer observation from {p} ({q['trade_date']} {q['obs_time'][11:16]} UTC)", True
            elif outs:
                p, o, q = outs[0]
                res, ok = f"no newer observation: {p} answered with {q['trade_date']} {q['obs_time'][11:16]} UTC", True
            else:
                res, ok = "no provider answered", False
            if notes:
                res += " | " + "; ".join(f"{p}: {n}" for p, n in notes[:3])
            con.execute("UPDATE quote_latest SET checked_at=?, check_result=?, success_at=CASE WHEN ? THEN ? ELSE success_at END WHERE listing_id=?",
                        (t, res[:400], 1 if ok else 0, t, l["id"]))
        con.commit()


# ---------------------------------------------------------------------------------------------- storage
ACT_COLS = ("volume", "turnover", "turnover_ccy", "trades", "activity_status")


def has_activity(q):
    return any(q.get(k) is not None for k in ("volume", "turnover", "trades"))


def store(con, lst, q, provider, job_id, source_id=None, correction=False):
    """Insert the observation and advance quote_latest. Returns added | unchanged | older | rejected.

    Activity (volume, traded value, trades) travels with its observation. A later snapshot of the same session
    replaces the displayed activity (session totals are cumulative and are never added together); an observation
    without activity keeps the session's last known activity; a new session without activity shows none (unknown)."""
    reason = None
    cur_ok = lst.get("currency")
    if q.get("currency") and cur_ok and q["currency"] != cur_ok and not (q["currency"] == "USD" and lst["exchange_code"].startswith("US-")):
        reason = f"currency {q['currency']} differs from the listing's trading currency {cur_ok}"
    t = now_iso()
    act = tuple(q.get(k) for k in ACT_COLS)
    cur = con.execute("""INSERT OR IGNORE INTO quote(listing_id,price,prev_close,change,change_pct,currency,obs_time,trade_date,delay,market_state,provider,source_id,retrieved_at,accepted,reject_reason,obs_inferred,
                                                     volume,turnover,turnover_ccy,trades,activity_status)
                         VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (lst["id"], q["price"], q.get("prev_close"), q.get("change"), q.get("change_pct"), q.get("currency") or cur_ok, q["obs_time"], q["trade_date"],
                       q["quote_type"], None, provider, source_id, t, 0 if reason else 1, reason, q.get("obs_inferred", 0), *act))
    if reason:
        return "rejected"
    if cur.rowcount:
        qid = cur.lastrowid
    else:
        old = con.execute("SELECT id, volume, turnover, trades FROM quote WHERE listing_id=? AND provider=? AND obs_time=?", (lst["id"], provider, q["obs_time"])).fetchone()
        qid = old[0]
        if has_activity(q) and old[1] is None and old[2] is None and old[3] is None:
            # the same observation was stored before activity was collected: enrich it (its price is unchanged)
            con.execute("UPDATE quote SET volume=?, turnover=?, turnover_ccy=?, trades=?, activity_status=? WHERE id=?", (*act, qid))
    ex = con.execute("""SELECT trade_date, obs_time, price, prev_close, provider, obs_inferred, volume, turnover, trades, activity_session
                        FROM quote_latest WHERE listing_id=?""", (lst["id"],)).fetchone()
    # ordering: a later session wins; within a session a later time wins, and a real observation time beats a time that
    # was only inferred from the session date
    newer = not ex or q["trade_date"] > (ex[0] or "") or (q["trade_date"] == ex[0] and (
        (ex[5] and not q.get("obs_inferred")) or (bool(ex[5]) == bool(q.get("obs_inferred")) and q["obs_time"] > (ex[1] or ""))))
    same = ex and (q["trade_date"], q["obs_time"]) == (ex[0] or "", ex[1] or "")
    if has_activity(q):
        new_act = (*act, q["trade_date"], q["obs_time"], provider, qid)
    elif ex and ex[9] == q["trade_date"]:
        new_act = None                                       # keep the session's activity already shown
    else:
        new_act = (None,) * 9                                # a new session: its activity is unknown until observed
    if ex and not newer and not same and not correction:
        # same session with a better-timed stored observation, or an older one: nothing replaces the displayed
        # observation and its retrieval time stays the time it was retrieved (the check itself is recorded separately)
        return "unchanged" if q["trade_date"] == ex[0] else "older"
    if same and ex[2] == q["price"] and ex[3] == q.get("prev_close") and not correction:
        if has_activity(q) and ex[4] == provider and (ex[6], ex[7], ex[8]) != (q.get("volume"), q.get("turnover"), q.get("trades")):
            con.execute("""UPDATE quote_latest SET volume=?, turnover=?, turnover_ccy=?, trades=?, activity_status=?, activity_session=?, activity_obs_time=?,
                           activity_provider=?, activity_quote_id=? WHERE listing_id=?""", (*new_act, lst["id"]))
        return "unchanged"
    # equal session and time from a different provider: keep the incumbent unless it was an inferred-time list price
    if same and ex[4] != provider and q.get("obs_inferred") and not correction:
        return "unchanged"
    acols = ("volume", "turnover", "turnover_ccy", "trades", "activity_status", "activity_session", "activity_obs_time", "activity_provider", "activity_quote_id")
    cols = ["quote_id", "price", "prev_close", "change", "change_pct", "currency", "trade_date", "obs_time", "obs_inferred", "quote_type", "provider", "retrieved_at", "job_id"]
    vals = [qid, q["price"], q.get("prev_close"), q.get("change"), q.get("change_pct"), q.get("currency") or cur_ok, q["trade_date"], q["obs_time"],
            q.get("obs_inferred", 0), q["quote_type"], provider, t, job_id]
    if new_act is not None:
        cols += acols
        vals += list(new_act)
    con.execute(f"""INSERT INTO quote_latest(listing_id,{",".join(cols)}) VALUES(?,{",".join("?" * len(cols))})
                    ON CONFLICT(listing_id) DO UPDATE SET {", ".join(f"{c}=excluded.{c}" for c in cols)}""", (lst["id"], *vals))
    return "added"


# ---------------------------------------------------------------------------------------------- providers
def _spark(symbols, host):
    from urllib.parse import quote
    url = f"https://{host}/v7/finance/spark?symbols={','.join(quote(s, safe='^=-.') for s in symbols)}&range=5d&interval=1d"
    r = net.get(url, ua="Mozilla/5.0", timeout=30, retries=2)
    if r.status_code != 200:
        raise net.FetchError(f"Yahoo spark HTTP {r.status_code}", r.status_code, url)
    out = {}
    for x in (r.json().get("spark") or {}).get("result") or []:
        resp = (x.get("response") or [None])[0]
        if resp:
            out[x["symbol"]] = resp
    return out, url


class _Stats:
    def __init__(self):
        self.p = {}
        self.o = {}                   # listing id -> [(provider, store outcome, observation)]
        self.n = {}                   # listing id -> [(provider, note)]

    def outcome(self, lid, prov, out, q):
        self.o.setdefault(lid, []).append((prov, out, q))

    def note(self, lid, prov, text):
        self.n.setdefault(lid, []).append((prov, text))

    def add(self, prov, **kw):
        d = self.p.setdefault(prov, {"requests": 0, "ok": 0, "failed_requests": 0, "seconds": 0.0, "errors": []})
        for k, v in kw.items():
            if k == "error":
                if len(d["errors"]) < 4:
                    d["errors"].append(v)
            else:
                d[k] = d.get(k, 0) + v


def _index_refresh(market, stats, job_id):
    """Index levels: Mubasher market page (levels + candles) and Yahoo spark for index symbols - light requests only."""
    from . import markets

    class StubRun:
        id = job_id
        notes = []

        def seq(self, *a):
            return 0

        def begin(self, *a):
            pass

        def end(self, seq, status, detail="", counts=None, url=None):
            stats.add("mubasher", requests=1, ok=1 if status in ("ok", "unchanged") else 0, failed_requests=0 if status in ("ok", "unchanged") else 1,
                      **({"error": detail[:160]} if status == "failed" else {}))

        def change(self, *a, **k):
            pass
    if markets.MUBASHER_PAGES.get(market):
        t0 = time.time()
        try:
            markets.refresh_indices_mubasher(StubRun(), market)
        except Exception as e:
            stats.add("mubasher", failed_requests=1, error=str(e)[:160])
        stats.add("mubasher", seconds=time.time() - t0)
    idx = {json.loads(r["symbols"] or "{}").get("yahoo"): r for r in db.rows("SELECT * FROM stock_index WHERE market=?", (market,))}
    idx.pop(None, None)
    if not idx:
        return
    t0 = time.time()
    try:
        res, url = _spark(list(idx), YAHOO_HOSTS[0])
        stats.add("yahoo", requests=1)
        con = db.conn()
        t = now_iso()
        with db.write_lock():
            sid = db.add_source("yahoo", "index-level", url, "Yahoo Finance spark (index levels, 5 days)", con=con)
            for sym, resp in res.items():
                r = idx.get(sym)
                ex = r["exchange_code"] or tradingcal.MARKET_MAIN[market]
                q, why = parse_spark(resp, ex)
                if not q:
                    continue
                stats.add("yahoo", ok=1)
                for d, c in q["bars"]:
                    con.execute("INSERT OR IGNORE INTO index_level(index_id,d,close,provider,source_id,first_seen) VALUES(?,?,?,?,?,?)", (r["id"], d, c, "yahoo", sid, t))
                con.execute("""INSERT OR IGNORE INTO index_quote(index_id,value,prev_close,change,change_pct,obs_time,obs_kind,provider,source_id,retrieved_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                            (r["id"], q["price"], q["prev_close"], q["change"], q["change_pct"], q["obs_time"], q["quote_type"], "yahoo", sid, t))
            con.commit()
    except Exception as e:
        stats.add("yahoo", failed_requests=1, error=f"index spark: {str(e)[:140]}")
    stats.add("yahoo", seconds=time.time() - t0)


def _yahoo_pass(listings, stats, counts, job_id, done):
    yp = providers.get("yahoo")
    want = {}
    for l in listings:
        if l["exchange_code"] in NO_YAHOO or l["id"] in done:
            continue
        sym = yp.symbol_for(l)
        if sym:
            want.setdefault(sym, []).append(l)
    syms = list(want)
    t0 = time.time()
    for i in range(0, len(syms), SPARK_BATCH):
        batch = syms[i:i + SPARK_BATCH]
        host = YAHOO_HOSTS[(i // SPARK_BATCH) % 2]
        try:
            res, url = _spark(batch, host)
            stats.add("yahoo", requests=1)
        except Exception as e:
            stats.add("yahoo", requests=1, failed_requests=1, error=str(e)[:160])
            continue                            # this batch's listings fall through to the next source
        con = db.conn()
        with db.write_lock():
            for sym in batch:
                resp = res.get(sym)
                if not resp:
                    continue
                for l in want[sym]:
                    q, why = parse_spark(resp, l["exchange_code"])
                    if not q:
                        stats.note(l["id"], "yahoo", why)
                        continue
                    out = store(con, l, q, "yahoo", job_id)
                    stats.outcome(l["id"], "yahoo", out, q)
                    counts[out] = counts.get(out, 0) + 1
                    if out != "rejected":
                        done.add(l["id"])
                        stats.add("yahoo", ok=1)
            con.commit()
    stats.add("yahoo", seconds=time.time() - t0)


def _list_pass(listings, stats, counts, job_id, done):
    from .ipos import _sk_data
    by_ex = {}
    for l in listings:
        if l["id"] not in done and l["exchange_code"] in SA_LISTS and l.get("ticker"):
            by_ex.setdefault(SA_LISTS[l["exchange_code"]], []).append(l)
    for path, ls in by_ex.items():
        t0 = time.time()
        try:
            d = _sk_data(path)
            stats.add("stockanalysis", requests=1)
        except Exception as e:
            stats.add("stockanalysis", requests=1, failed_requests=1, error=f"{path}: {str(e)[:140]}")
            continue
        rows = {(x.get("s") or "").split("/")[-1].upper(): x for x in d.get("stockData") or []}
        con = db.conn()
        with db.write_lock():
            sid = db.add_source("stockanalysis", "quote-list", f"https://stockanalysis.com{path}", "stockanalysis.com exchange list (price, daily change; updated daily)", con=con)
            for l in ls:
                row = rows.get((l["ticker"] or "").upper())
                if not row:
                    continue
                q, why = parse_sa_row(row, l["exchange_code"])
                if not q:
                    continue
                # cross-check with a dated Yahoo bar for the same session where one exists
                yb = con.execute("SELECT price FROM quote WHERE listing_id=? AND provider='yahoo' AND trade_date=? AND accepted=1 ORDER BY obs_time DESC LIMIT 1", (l["id"], q["trade_date"])).fetchone()
                if yb and yb[0] and abs(q["price"] / yb[0] - 1) > 0.03:
                    counts["rejected"] = counts.get("rejected", 0) + 1
                    continue
                out = store(con, l, q, "stockanalysis", job_id, sid)
                stats.outcome(l["id"], "stockanalysis", out, q)
                counts[out] = counts.get(out, 0) + 1
                if out != "rejected":
                    done.add(l["id"])
                    stats.add("stockanalysis", ok=1)
                    if l.get("is_primary") and row.get("marketCap") and not l["exchange_code"].startswith("US-"):
                        con.execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                                    (f"mcap:{l['issuer_id']}", json.dumps({"value": row["marketCap"], "currency": l.get("currency"), "at": q["trade_date"], "provider": "stockanalysis",
                                                                           "url": f"https://stockanalysis.com{path}"})))
            con.commit()
        stats.add("stockanalysis", seconds=time.time() - t0)


def _resolver(job_id, listing_ids, exchanges=()):
    """Listings no bulk source answered: one quote page each, bounded, after the job has finished. Then a few roster
    listings without a ticker are resolved (ISIN-verified) so the next refresh can price them."""
    sa = providers.get("stockanalysis")
    got = failed = 0
    tick = {}
    for ex in exchanges:
        try:
            tick[ex] = resolve_tickers(ex)
        except Exception as e:
            tick[ex] = {"error": str(e)[:120]}
    for lid in listing_ids[:RESOLVER_MAX]:
        l = db.row("SELECT * FROM listing WHERE id=?", (lid,))
        if not l or not l.get("ticker"):
            continue
        try:
            q = sa.quote(l)
            if q.get("price") is None or not q.get("obs_time"):
                failed += 1
                continue
            obs = sa_quote_obs(q, l["exchange_code"])
            con = db.conn()
            with db.write_lock():
                out = store(con, l, obs, "stockanalysis", job_id)
                con.commit()
            got += out in ("added", "unchanged")
        except Exception:
            failed += 1
    con = db.conn()
    with db.write_lock():
        r = con.execute("SELECT counts FROM price_job WHERE id=?", (job_id,)).fetchone()
        c = json.loads(r[0] or "{}") if r else {}
        c.update(resolved_later=got, resolver_failed=failed, resolver_skipped=max(0, len(listing_ids) - RESOLVER_MAX),
                 tickers_resolved=sum(v.get("resolved", 0) for v in tick.values()), tickers_checked=sum(v.get("checked", 0) for v in tick.values()))
        con.execute("UPDATE price_job SET counts=? WHERE id=?", (json.dumps(c), job_id))
        con.commit()


def _resolver_inline(job_id, listing_ids, stats):
    sa = providers.get("stockanalysis")
    for lid in listing_ids[:5]:
        l = db.row("SELECT * FROM listing WHERE id=?", (lid,))
        if not l or not l.get("ticker"):
            continue
        try:
            q = sa.quote(l)
            stats.add("stockanalysis", requests=1)
            if q.get("price") is None or not q.get("obs_time"):
                stats.note(lid, "stockanalysis", "quote page without a price")
                continue
            obs = sa_quote_obs(q, l["exchange_code"])
            con = db.conn()
            with db.write_lock():
                out = store(con, l, obs, "stockanalysis", job_id)
                con.commit()
            stats.outcome(lid, "stockanalysis", out, obs)
        except Exception as e:
            stats.add("stockanalysis", failed_requests=1, error=str(e)[:120])
            stats.note(lid, "stockanalysis", f"failed: {str(e)[:80]}")


TICKER_RESOLVE_MAX = 25


def resolve_tickers(exchange, limit=TICKER_RESOLVE_MAX):
    """Listings on the roster without a ticker: candidate from the exchange list by exact normalized name, accepted only
    when the provider's profile shows the listing's own ISIN. Bounded per call; a listing is retried after 7 days."""
    from . import extract, identity
    from .ipos import _sk_data
    path = SA_LISTS.get(exchange)
    if not path:
        return {"checked": 0, "resolved": 0}
    todo = db.rows("SELECT * FROM listing WHERE exchange_code=? AND ticker IS NULL AND isin IS NOT NULL AND is_primary=1", (exchange,))
    recent = db.kv_get(f"ticker_resolve:{exchange}") or {}
    cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    todo = [l for l in todo if (recent.get(str(l["id"])) or "") < cutoff][:limit]
    if not todo:
        return {"checked": 0, "resolved": 0}
    rows = _sk_data(path).get("stockData") or []
    taken = {r["ticker"] for r in db.rows("SELECT ticker FROM listing WHERE exchange_code=? AND ticker IS NOT NULL", (exchange,))}
    by_name = {}
    for r in rows:
        t = (r.get("s") or "").split("/")[-1].upper()
        if t and t not in taken:
            by_name.setdefault(" ".join(extract.norm_name(r.get("n"))), []).append(t)
    sa = providers.get("stockanalysis")
    resolved = 0
    for l in todo:
        recent[str(l["id"])] = now_iso()
        key = " ".join(extract.norm_name(l["name"]))
        cands = by_name.get(key) or []
        if not cands:                     # closest name; the ISIN check below is what makes the mapping trustworthy
            import difflib
            best = max(by_name, key=lambda n: difflib.SequenceMatcher(None, key, n).ratio(), default=None)
            if best and difflib.SequenceMatcher(None, key, best).ratio() >= 0.82:
                cands = by_name[best]
        if len(cands) != 1:
            continue
        try:
            prof = sa.profile({**l, "ticker": cands[0]})
        except Exception:
            continue
        if (prof.get("isin") or "").upper() != (l["isin"] or "").upper():
            continue
        with db.write_lock():
            con = db.conn()
            con.execute("UPDATE listing SET ticker=? WHERE id=? AND ticker IS NULL", (cands[0], l["id"]))
            con.commit()
        identity.record(l["id"], "exchange_ticker", {"method": "provider candidate (exact name on the exchange list) verified by the ISIN on its profile",
                                                     "ticker": cands[0], "isin": l["isin"], "url": prof.get("url") or f"https://stockanalysis.com{path}"})
        resolved += 1
    db.kv_set(f"ticker_resolve:{exchange}", recent)
    return {"checked": len(todo), "resolved": resolved}


def _run(job_id, market, exchange):
    t0 = time.time()
    stats, counts, done = _Stats(), {}, set()
    try:
        ls = scope_listings(market, exchange)
        no_ticker = [l for l in ls if not l.get("ticker")]
        _index_refresh(market, stats, job_id)
        _egx_pass(ls, stats, counts, job_id, done)
        _yahoo_pass(ls, stats, counts, job_id, done)
        _list_pass(ls, stats, counts, job_id, done)
        _finish_checks(ls, stats)
        missing = [l["id"] for l in ls if l["id"] not in done and l.get("ticker")]
        counts.update(listings=len(ls), priced=len(done), unresolved=len(missing), no_ticker=len(no_ticker))
        failed_reqs = sum(v["failed_requests"] for v in stats.p.values())
        status = "done" if not failed_reqs and not missing else ("partial" if done else "failed")
        if no_ticker:
            note_nt = f"; {len(no_ticker)} roster listings have no ticker yet (resolved gradually, ISIN-verified)"
        else:
            note_nt = ""
        note = f"{len(done)} of {len(ls)} listings priced in {time.time() - t0:.0f} s" + (f"; {len(missing)} without a price from the bulk sources - checked one by one in the background" if missing else "") + note_nt
        with db.write_lock():
            con = db.conn()
            con.execute("UPDATE price_job SET status=?, finished_at=?, listings=?, counts=?, providers=?, note=? WHERE id=?",
                        (status, now_iso(), len(ls), json.dumps(counts), json.dumps(stats.p), note, job_id))
            con.commit()
        db.kv_set(f"prices_refreshed:{market}", now_iso())
        exs = sorted({l["exchange_code"] for l in no_ticker if l.get("isin")})
        if missing or exs:
            threading.Thread(target=_resolver, args=(job_id, missing, exs), daemon=True, name=f"price-resolver-{job_id}").start()
    except Exception as e:
        traceback.print_exc()
        with db.write_lock():
            con = db.conn()
            con.execute("UPDATE price_job SET status='failed', finished_at=?, counts=?, providers=?, note=? WHERE id=?",
                        (now_iso(), json.dumps(counts), json.dumps(stats.p), f"Aborted: {type(e).__name__}: {e}; stored prices kept", job_id))
            con.commit()
    finally:
        with _lock:
            if _active.get(market) == job_id:
                _active.pop(market, None)


def start(market, exchange=None, trigger="manual"):
    """Start a refresh, or return the one already running for this market (a market-wide job covers every exchange)."""
    market = market.upper()
    with _lock:
        jid = _active.get(market)
        if jid:
            j = db.row("SELECT * FROM price_job WHERE id=?", (jid,))
            if j and j["status"] == "running" and (j["exchange"] is None or j["exchange"] == exchange):
                return jid, False
        jid = f"P{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"
        con = db.conn()
        with db.write_lock():
            con.execute("INSERT INTO price_job(id,market,exchange,trigger,status,started_at) VALUES(?,?,?,?, 'running', ?)", (jid, market, exchange, trigger, now_iso()))
            con.commit()
        _active[market] = jid
    threading.Thread(target=_run, args=(jid, market, exchange), daemon=True, name=f"prices-{market}").start()
    return jid, True


def refresh_listings(listing_ids, trigger="company"):
    """Price refresh for specific listings (a company page, or after a financial extraction) - same rules, own job."""
    ls = [db.row("SELECT l.*, i.market issuer_market FROM listing l JOIN issuer i ON i.id=l.issuer_id WHERE l.id=?", (x,)) for x in listing_ids]
    ls = [l for l in ls if l]
    if not ls:
        return None
    market = ls[0]["exchange_code"][:2]
    jid = f"P{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"
    with db.write_lock():
        con = db.conn()
        con.execute("INSERT INTO price_job(id,market,exchange,trigger,status,started_at,note) VALUES(?,?,?,?, 'running', ?, ?)",
                    (jid, market, None, trigger, now_iso(), f"{len(ls)} listing(s)"))
        con.commit()

    def go():
        stats, counts, done = _Stats(), {}, set()
        try:
            _egx_pass(ls, stats, counts, jid, done)
            _yahoo_pass(ls, stats, counts, jid, done)
            _list_pass(ls, stats, counts, jid, done)
            missing = [l["id"] for l in ls if l["id"] not in done and l.get("ticker")]
            if missing:
                _resolver_inline(jid, missing, stats)
            _finish_checks(ls, stats)
            counts.update(listings=len(ls), priced=len(done), unresolved=len(missing))
            with db.write_lock():
                con = db.conn()
                con.execute("UPDATE price_job SET status=?, finished_at=?, listings=?, counts=?, providers=? WHERE id=?",
                            ("done" if not missing else "partial", now_iso(), len(ls), json.dumps(counts), json.dumps(stats.p), jid))
                con.commit()
        except Exception as e:
            with db.write_lock():
                con = db.conn()
                con.execute("UPDATE price_job SET status='failed', finished_at=?, note=? WHERE id=?", (now_iso(), f"{type(e).__name__}: {e}", jid))
                con.commit()
    threading.Thread(target=go, daemon=True, name=f"prices-listings-{jid}").start()
    return jid


# ---------------------------------------------------------------------------------------------- read models
def job(jid):
    j = db.row("SELECT * FROM price_job WHERE id=?", (jid,))
    if j:
        j["counts"] = json.loads(j["counts"] or "{}")
        j["providers"] = json.loads(j["providers"] or "{}")
        j["seconds"] = ((datetime.fromisoformat((j["finished_at"] or now_iso()).replace("Z", "+00:00")) - datetime.fromisoformat(j["started_at"].replace("Z", "+00:00"))).total_seconds())
    return j


def market_state(market):
    exs = [r["code"] for r in db.rows("SELECT code FROM exchange WHERE market=? ORDER BY code", (market,))]
    sts = {e: tradingcal.status(e) for e in exs if e in tradingcal.EXCHANGES}
    main = tradingcal.MARKET_MAIN[market]
    fresh = {}
    for e in exs:
        cut = tradingcal.stale_cutoff(e) if e in tradingcal.EXCHANGES else None
        r = db.row(f"""SELECT COUNT(*) n, SUM(CASE WHEN ql.listing_id IS NULL THEN 1 ELSE 0 END) missing,
                       SUM(CASE WHEN ql.trade_date < ? THEN 1 ELSE 0 END) stale, MAX(ql.retrieved_at) retrieved, MAX(ql.trade_date) session
                       FROM listing l JOIN issuer i ON i.id=l.issuer_id LEFT JOIN quote_latest ql ON ql.listing_id=l.id
                       WHERE l.exchange_code=? AND (l.is_primary=1 OR i.market<>substr(l.exchange_code,1,2))""", (cut or "0000", e))
        fresh[e] = {**r, "stale_before": cut, "current": (r["n"] or 0) - (r["missing"] or 0) - (r["stale"] or 0)}
    act = _active.get(market)
    last = db.row("SELECT id FROM price_job WHERE market=? AND status<>'running' AND exchange IS NULL AND trigger<>'company' ORDER BY started_at DESC LIMIT 1", (market,))
    return {"market": market, "status": sts.get(main), "exchanges": sts, "freshness": fresh, "settings": settings(),
            "active_job": job(act) if act else None, "last_job": job(last["id"]) if last else None,
            "next_auto": next_due(market), "refreshed": db.kv_get(f"prices_refreshed:{market}")}


# ---------------------------------------------------------------------------------------------- automatic schedule
def interval_seconds(market):
    s = settings()
    st = tradingcal.status(tradingcal.MARKET_MAIN[market])
    if st["state"] == "open":
        return max(s["open_minutes"], 15 if market == "US" else s["open_minutes"]) * 60    # US: ~225 requests per pass
    if st["session_close"]:
        close = datetime.fromisoformat(st["session_close"])
        if 0 <= (datetime.now(close.tzinfo) - close).total_seconds() <= 2 * 3600:
            return 20 * 60                       # settle the official close
    return s["closed_hours"] * 3600


def _last_finished(market):
    r = db.row("SELECT finished_at FROM price_job WHERE market=? AND exchange IS NULL AND trigger<>'company' AND finished_at IS NOT NULL ORDER BY finished_at DESC LIMIT 1", (market,))
    return datetime.fromisoformat(r["finished_at"].replace("Z", "+00:00")) if r else None


def _stale_share(market):
    main = tradingcal.MARKET_MAIN[market]
    cut = tradingcal.stale_cutoff(main)
    r = db.row("""SELECT COUNT(*) n, SUM(CASE WHEN ql.listing_id IS NULL OR ql.trade_date < ? THEN 1 ELSE 0 END) old FROM listing l
                  LEFT JOIN quote_latest ql ON ql.listing_id=l.id WHERE l.exchange_code=? AND l.is_primary=1 AND l.ticker IS NOT NULL""", (cut or "0000", main))
    return (r["old"] or 0) / max(r["n"] or 1, 1)


def next_due(market):
    last = _last_finished(market)
    if not last:
        return now_iso()
    return (last + timedelta(seconds=interval_seconds(market))).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _loop():
    time.sleep(10)
    first = True
    while True:
        try:
            if settings()["auto"]:
                for m in MARKETS:
                    if _active.get(m):
                        continue
                    last = _last_finished(m)
                    due = not last or (datetime.now(timezone.utc) - last).total_seconds() >= interval_seconds(m)
                    if first and _stale_share(m) > 0.2:
                        due = True                # stale quotes after start-up are refreshed straight away
                    if due:
                        jid, _ = start(m, None, "startup" if first else "auto")
                        while _active.get(m) == jid:    # one market at a time: the providers are shared
                            time.sleep(2)
            first = False
        except Exception:
            traceback.print_exc()
        _history_worker_tick()
        time.sleep(30)


def start_background():
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="prices-auto").start()


# ---------------------------------------------------------------------------------------------- history backfill (separate from quotes)
VOLUME_RETRY_HOURS = 24               # a provider that gave no volume is asked again at most once a day


def history_status(listing_id):
    """Price coverage and volume coverage of the stored daily bars, measured separately. 'volume_missing' counts stored
    dates with a bar but no volume from any provider; 'provisional' counts bars retrieved before their session closed."""
    lst = db.row("SELECT * FROM listing WHERE id=?", (listing_id,))
    if not lst:
        return None
    last = db.row("SELECT MAX(d) d, COUNT(DISTINCT d) n FROM price_bar WHERE listing_id=?", (listing_id,))
    ex = lst["exchange_code"]
    ls = tradingcal.last_completed(ex) if ex in tradingcal.EXCHANGES else None
    gap = None
    if last["d"] and ls:
        gap = sum(1 for i in range((ls - date.fromisoformat(last["d"])).days) if tradingcal.is_trading_day(ex, date.fromisoformat(last["d"]) + timedelta(days=i + 1)))
    # every stored date with a price but no volume from any provider (the whole history: a provider may answer later)
    vol = db.rows("""SELECT d FROM (SELECT d, MAX(volume IS NOT NULL) hv FROM price_bar WHERE listing_id=? GROUP BY d) WHERE hv=0 ORDER BY d""", (listing_id,))
    recent = db.rows("SELECT d, first_seen, bar_status FROM price_bar WHERE listing_id=? AND d>=? AND provider<>'egx'", (listing_id, (date.today() - timedelta(days=10)).isoformat()))
    prov = sorted({r["d"] for r in recent if activity.is_provisional(r, ex) and (not ls or r["d"] <= ls.isoformat())})
    vcov = db.row("SELECT COUNT(*) n, SUM(hv) hv FROM (SELECT d, MAX(volume IS NOT NULL) hv FROM price_bar WHERE listing_id=? GROUP BY d)", (listing_id,))
    return {"listing_id": listing_id, "bars": last["n"], "last_bar": last["d"], "last_session": ls.isoformat() if ls else None,
            "missing_sessions": gap if last["d"] else None, "queued": listing_id in _history_busy or listing_id in _history_q,
            "volume_dates": vcov["hv"] or 0, "price_dates": vcov["n"] or 0,
            "volume_missing": len(vol), "volume_missing_first": vol[0]["d"] if vol else None, "provisional": len(prov), "provisional_first": prov[0] if prov else None,
            "volume_retry_at": db.kv_get(f"volume_retry:{listing_id}")}


def queue_history(listing_id):
    st = history_status(listing_id)
    if not st or st["queued"]:
        return st
    gaps = not st["bars"] or (st["missing_sessions"] or 0) > 1
    if not gaps and (st["volume_missing"] or st["provisional"]):
        last_try = st.get("volume_retry_at")
        if not last_try or (datetime.now(timezone.utc) - datetime.fromisoformat(last_try.replace("Z", "+00:00"))).total_seconds() > VOLUME_RETRY_HOURS * 3600:
            gaps = True                     # dates are present but volume is missing or provisional: enrich them
    if not gaps:
        return st
    with _lock:
        if listing_id not in _history_q:
            _history_q.append(listing_id)
    threading.Thread(target=_history_worker_tick, daemon=True).start()
    st["queued"] = True
    return st


def _history_worker_tick():
    with _lock:
        if _history_busy or not _history_q:
            return
        lid = _history_q.pop(0)
        _history_busy.add(lid)
    try:
        backfill(lid)
    except Exception:
        traceback.print_exc()
    finally:
        with _lock:
            _history_busy.discard(lid)
    if _history_q:
        _history_worker_tick()


def backfill(listing_id):
    """Retrieve the missing range of daily bars (plus dividends and splits in that range), enrich stored dates that lack
    volume or were captured before their session closed, and review the series."""
    from . import extract
    lst = db.row("SELECT * FROM listing WHERE id=?", (listing_id,))
    st = history_status(listing_id)
    if st["volume_missing"] or st["provisional"]:
        db.kv_set(f"volume_retry:{listing_id}", now_iso())
    yp = providers.get("yahoo")
    sym = yp.symbol_for(lst) if lst["exchange_code"] not in NO_YAHOO else None
    if sym:
        oldest = min([x for x in (st["last_bar"], st["volume_missing_first"], st["provisional_first"]) if x] or [None]) if st["last_bar"] else None
        gap_days = (date.today() - date.fromisoformat(oldest)).days if oldest else None
        rng = "10y" if gap_days is None or gap_days > 1500 else "5y" if gap_days > 360 else "1y" if gap_days > 85 else "3mo" if gap_days > 25 else "1mo"
        d = yp.chart(sym, rng=rng)
        sid = db.add_source("yahoo", "history", d["url"], f"Yahoo Finance daily history {sym} ({rng})")
        res = extract.store_bars(lst, "yahoo", d["bars"], sid)
        con = db.conn()
        with db.write_lock():
            for dv in d["dividends"]:
                con.execute("INSERT OR IGNORE INTO corporate_action(listing_id,d,kind,value,detail,provider,source_id) VALUES(?,?,?,?,?,?,?)", (listing_id, dv["d"], "dividend", dv["amount"], f"Cash dividend {dv['amount']}", "yahoo", sid))
            for sp in d["splits"]:
                con.execute("INSERT OR IGNORE INTO corporate_action(listing_id,d,kind,value,detail,provider,source_id) VALUES(?,?,?,?,?,?,?)", (listing_id, sp["d"], "split", sp["value"], f"Split {sp['ratio']}", "yahoo", sid))
            con.commit()
        all_bars = [{"d": r["d"], "c": r["close"], "v": r["volume"], "seen": r["first_seen"], "basis": r["volume_basis"]}
                    for r in db.rows("SELECT d, close, volume, first_seen, volume_basis FROM price_bar WHERE listing_id=? AND provider='yahoo' ORDER BY d", (listing_id,))]
        extract.review_series(lst, "yahoo", all_bars, {"currency": d.get("currency"), "last_trade": d.get("obs_time")})
        return {"provider": "yahoo", "range": rng, **res}
    sa = providers.get("stockanalysis")
    d = sa.history(lst)
    sid = db.add_source("stockanalysis", "history", d["url"], "stockanalysis.com daily history")
    res = extract.store_bars(lst, "stockanalysis", d["bars"], sid)
    extract.review_series(lst, "stockanalysis", d["bars"], {})
    return {"provider": "stockanalysis", "range": "full page", **res}
