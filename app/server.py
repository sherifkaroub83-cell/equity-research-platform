"""FastAPI application: JSON API + the single-page web UI."""
import json
import os
from datetime import date, timedelta

import re

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import activity, analytics, db, extract, ipos, jobs, marketdata, markets, prices, providers, rosters, tradingcal, uae
from .db import ROOT

WEB = os.path.join(ROOT, "app", "web")
app = FastAPI(title="Equity Research Platform", docs_url="/api/docs")
APP_VERSION = "2026.11.27"
STARTED_AT = db.now_iso()


def _build_id():
    """Short fingerprint of the code this process loaded (Python sources + web assets), so a page can be matched to a copy."""
    import hashlib
    h = hashlib.sha256()
    for folder in (os.path.join(ROOT, "app"), os.path.join(ROOT, "app", "providers"), WEB):
        for name in sorted(os.listdir(folder)):
            p = os.path.join(folder, name)
            if os.path.isfile(p) and name.endswith((".py", ".js", ".css", ".html", ".ps1")):
                with open(p, "rb") as f:
                    h.update(name.encode() + f.read())
    return h.hexdigest()[:10]


BUILD = _build_id()


@app.exception_handler(db.ExtractionDisabled)
async def _extraction_disabled(request: Request, exc: db.ExtractionDisabled):
    return JSONResponse({"detail": str(exc)}, status_code=409)


@app.middleware("http")
async def _no_stale_assets(request: Request, call_next):
    resp = await call_next(request)
    if request.url.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"   # always revalidate (ETag), so an edited app.js is never served from cache
    return resp
RANGES = {"1M": 31, "3M": 92, "6M": 183, "YTD": None, "1Y": 366, "3Y": 1096, "5Y": 1827, "MAX": 100000}


def _since(rng):
    rng = (rng or "1Y").upper()
    if rng == "YTD":
        return f"{date.today().year}-01-01"
    return (date.today() - timedelta(days=RANGES.get(rng, 366))).isoformat()


def j(x):
    return JSONResponse(x)


# ---------------------------------------------------------------- shared lookups
def index_latest(iid):
    """Latest observation across providers, plus the previous close for direction."""
    q = db.row("SELECT * FROM index_quote WHERE index_id=? ORDER BY substr(obs_time,1,10) DESC, CASE provider WHEN 'mubasher' THEN 0 ELSE 1 END, obs_time DESC LIMIT 1", (iid,))
    if not q:
        lv = db.rows("SELECT d, close, provider FROM index_level WHERE index_id=? ORDER BY d DESC LIMIT 2", (iid,))
        if not lv:
            return None
        q = {"value": lv[0]["close"], "obs_time": lv[0]["d"] + "T00:00:00Z", "obs_kind": "daily close", "provider": lv[0]["provider"],
             "prev_close": lv[1]["close"] if len(lv) > 1 else None}
        if q["prev_close"]:
            q["change"] = q["value"] - q["prev_close"]
            q["change_pct"] = q["change"] / q["prev_close"] * 100
    s = db.row("SELECT url, retrieved_at FROM source_record WHERE id=?", (q.get("source_id"),)) if q.get("source_id") else None
    q["source_url"] = s["url"] if s else None
    return q


def index_card(r, spark=90):
    syms = json.loads(r.get("symbols") or "{}")
    lv = db.rows("""SELECT d, close FROM (SELECT d, close, ROW_NUMBER() OVER (PARTITION BY d ORDER BY CASE provider WHEN 'yahoo' THEN 0 ELSE 1 END) rn
                    FROM index_level WHERE index_id=?) WHERE rn=1 ORDER BY d DESC LIMIT ?""", (r["id"], spark))
    hist = db.row("SELECT MIN(d) first, MAX(d) last, COUNT(DISTINCT d) n FROM index_level WHERE index_id=?", (r["id"],))
    mem = db.row("SELECT COUNT(*) n, MAX(effective_date) last FROM membership_event WHERE index_id=?", (r["id"],))
    pts = [[x["d"], x["close"]] for x in reversed(lv)]
    # card sparkline: one calendar month of daily closes, with its own change so it is never confused with the day's
    m1 = [p for p in pts if pts and p[0] >= (date.fromisoformat(pts[-1][0]) - timedelta(days=31)).isoformat()]
    spark1m = {"points": m1, "from": m1[0][0], "to": m1[-1][0], "pct": (m1[-1][1] / m1[0][1] - 1) * 100 if m1[0][1] else None} if len(m1) >= 5 else None
    ex = r["exchange_code"] or tradingcal.MARKET_MAIN.get(r["market"])
    return {**{k: r[k] for k in ("id", "market", "name", "short", "exchange_code", "index_provider", "weighting", "description", "methodology_url", "nominal_constituents", "currency", "featured")},
            "exchange": db.row("SELECT code, name, short FROM exchange WHERE code=?", (r["exchange_code"],)) if r["exchange_code"] else None,
            "latest": index_latest(r["id"]), "spark": pts, "spark1m": spark1m, "history": hist, "membership": mem, "symbols": syms,
            "market_status": tradingcal.status(ex) if ex in tradingcal.EXCHANGES else None}


def company_row(r):
    return r


# "Extracted & checked" needs a meaningful statement for at least one period: an income statement with revenue and a
# profit line, or a balance sheet with at least two of assets / liabilities / equity. A lone figure is 'partial'.
CORE_SQL = """(EXISTS (SELECT 1 FROM fin_fact a JOIN fin_fact b ON b.issuer_id=a.issuer_id AND b.period_end=a.period_end AND b.duration=a.duration
                       WHERE a.issuer_id=i.id AND a.metric IN ('revenue','nii') AND b.metric IN ('netProfit','npOwners')
                       AND COALESCE(a.review_status,'')<>'disputed' AND COALESCE(b.review_status,'')<>'disputed')
               OR COALESCE((SELECT COUNT(DISTINCT f.metric) n FROM fin_fact f WHERE f.issuer_id=i.id AND f.duration='I' AND f.metric IN ('assets','liabilities','equity')
                            AND COALESCE(f.review_status,'')<>'disputed' GROUP BY f.period_end ORDER BY n DESC LIMIT 1), 0) >= 2)"""
COVERAGE_SQL = {
    "verified": CORE_SQL,
    "partial": f"NOT {CORE_SQL} AND EXISTS (SELECT 1 FROM fin_fact f WHERE f.issuer_id=i.id AND COALESCE(f.review_status,'')<>'disputed')",
    "filings": "NOT EXISTS (SELECT 1 FROM fin_fact f WHERE f.issuer_id=i.id AND COALESCE(f.review_status,'')<>'disputed') AND EXISTS (SELECT 1 FROM filing fl WHERE fl.issuer_id=i.id)",
    "incomplete": "EXISTS (SELECT 1 FROM filing fl WHERE fl.issuer_id=i.id AND fl.doc_kind='statements' AND fl.period_end > COALESCE((SELECT MAX(f.period_end) FROM fin_fact f WHERE f.issuer_id=i.id AND f.duration<>'I'),'0'))",
    "listing": "NOT EXISTS (SELECT 1 FROM fin_fact f WHERE f.issuer_id=i.id) AND NOT EXISTS (SELECT 1 FROM filing fl WHERE fl.issuer_id=i.id)",
}


COVERAGE_TTL = 300
_cov_cache = {}


def coverage_signature():
    """Cheap markers that move when financial figures, filings or listings are added (rowid maxima use the b-tree end)."""
    return (db.scalar("SELECT MAX(rowid) FROM fin_fact"), db.scalar("SELECT MAX(rowid) FROM filing"), db.scalar("SELECT MAX(id) FROM listing"))


def coverage_counts(market):
    """Financial-coverage counts per market. On the US dataset the five counts take ~0.5 s, so they are cached until
    new figures, filings or listings arrive (or 5 minutes pass, which picks up review-status changes)."""
    import time as _t
    sig = coverage_signature()
    hit = _cov_cache.get(market)
    if hit and hit[0] == sig and _t.time() - hit[1] < COVERAGE_TTL:
        return hit[2]
    if hit and _t.time() - hit[1] < 60:
        return hit[2]                 # during an extraction new figures arrive constantly: recount at most once a minute
    out = _coverage_counts(market)
    _cov_cache[market] = (sig, _t.time(), out)
    return out


def _coverage_counts(market):
    return {k: db.scalar(f"SELECT COUNT(*) FROM issuer i WHERE i.market=? AND {v} AND EXISTS (SELECT 1 FROM listing l WHERE l.issuer_id=i.id AND l.is_primary=1)", (market,)) for k, v in COVERAGE_SQL.items()}


LISTED = "(l.is_primary=1 OR i.market<>substr(l.exchange_code,1,2))"
EXCHANGE_SQL = f"""SELECT e.*, (SELECT COUNT(DISTINCT l.issuer_id) FROM listing l JOIN issuer i ON i.id=l.issuer_id WHERE l.exchange_code=e.code AND {LISTED}) listings,
                    COALESCE((SELECT MAX(finished_at) FROM roster_check WHERE market=e.market AND ok=1),
                             (SELECT MAX(s.retrieved_at) FROM listing l JOIN source_record s ON s.id=l.roster_source_id WHERE l.exchange_code=e.code)) roster_at,
                    (SELECT s.label FROM listing l JOIN source_record s ON s.id=l.roster_source_id WHERE l.exchange_code=e.code GROUP BY s.provider ORDER BY COUNT(*) DESC, MAX(s.retrieved_at) DESC LIMIT 1) roster_source,
                    (SELECT s.url FROM listing l JOIN source_record s ON s.id=l.roster_source_id WHERE l.exchange_code=e.code GROUP BY s.provider ORDER BY COUNT(*) DESC, MAX(s.retrieved_at) DESC LIMIT 1) roster_url,
                    (SELECT COUNT(*) FROM listing l JOIN issuer i ON i.id=l.issuer_id WHERE l.exchange_code=e.code AND i.market<>e.market) cross_listings
                    FROM exchange e WHERE e.market=? ORDER BY e.code"""


def exchanges(code):
    ex = db.rows(EXCHANGE_SQL, (code,))
    for e in ex:
        e["coverage"] = uae.coverage(e["code"])
        e["indices"] = db.rows("SELECT id, short, name FROM stock_index WHERE exchange_code=? ORDER BY sort", (e["code"],))
    return ex


def dir_where(market=None, q=None, exchange=None, coverage=None, segment=None):
    """The directory's filter, shared with market jobs so 'companies matching the current filters' is the same list."""
    # a listing counts in a market or exchange view when it is the issuer's main share line there, or a cross-listing
    # of an issuer from another market (Orascom Construction on ADX): one row per issuer, financials shared
    where = [LISTED]
    args = []
    if coverage in COVERAGE_SQL:
        where.append(COVERAGE_SQL[coverage])
    if exchange:
        where.append("l.exchange_code=?")
        args.append(exchange)
    elif market:
        where.append("substr(l.exchange_code,1,2)=?")
        args.append(market)
        # several listings in the same market (DFM + ADX): show the issuer once, on its first listing there
        where.append(f"l.id=(SELECT l2.id FROM listing l2 WHERE l2.issuer_id=i.id AND substr(l2.exchange_code,1,2)=? AND (l2.is_primary=1 OR i.market<>substr(l2.exchange_code,1,2)) ORDER BY l2.is_primary DESC, l2.id LIMIT 1)")
        args.append(market)
    if q:
        nq = db.norm_search(q).strip()
        where.append("""(snorm(i.name) LIKE ? OR snorm(i.name_ar) LIKE ? OR snorm(i.legal_name) LIKE ?
                         OR EXISTS (SELECT 1 FROM listing lx WHERE lx.issuer_id=i.id AND (UPPER(lx.ticker) LIKE UPPER(?) OR UPPER(lx.isin) LIKE UPPER(?)))
                         OR EXISTS (SELECT 1 FROM issuer_alias a WHERE a.issuer_id=i.id AND snorm(a.alias) LIKE ?))""")
        args += [f"%{nq}%", f"%{nq}%", f"%{nq}%", f"{q.strip()}%", f"{q.strip()}%", f"%{nq}%"]
    if segment == "Unclassified":
        where.append("l.segment IS NULL")        # no segment stated by any source - kept visible under its own filter
    elif segment:
        where.append("l.segment=?")
        args.append(segment)
    return " AND ".join(where), args


def stale_case():
    """SQL: the session date before which a listing's quote is stale, per exchange (see tradingcal.stale_cutoff)."""
    cuts = {e: tradingcal.stale_cutoff(e) for e in tradingcal.EXCHANGES}
    return "CASE l.exchange_code " + " ".join(f"WHEN '{e}' THEN '{c}'" for e, c in cuts.items() if c) + " ELSE '0000' END"


def act_session_case():
    """SQL: per exchange, the session that current-session activity rankings use - today's session once it has opened,
    else the latest completed one (tradingcal.last_session). Activity from any other session is not ranked with it."""
    cuts = {e: tradingcal.last_session(e) for e in tradingcal.EXCHANGES}
    return "CASE l.exchange_code " + " ".join(f"WHEN '{e}' THEN '{c.isoformat()}'" for e, c in cuts.items() if c) + " ELSE '9999' END"


ACT_OLD = "(CASE WHEN ql.activity_session IS NULL OR ql.activity_session < {cut} THEN 1 ELSE 0 END)"
DIR_SORTS = {
    # change: current quotes with a known change first, then stale quotes (older session), then no change / no price;
    # ties broken by name and id so pages never repeat or skip a row
    "change_desc": "(ql.change_pct IS NULL), stale, ql.change_pct DESC, i.name, i.id",
    "change_asc": "(ql.change_pct IS NULL), stale, ql.change_pct ASC, i.name, i.id",
    "name": "i.name, i.id",
    "price_desc": "(ql.price IS NULL), ql.price DESC, i.name, i.id",
    # activity: the current session's figures first (largest first), then other sessions, then none; traded value is
    # ranked within the market's currency, other currencies after it - values in different currencies are not compared
    "volume_desc": "(ql.volume IS NULL), actold, ql.volume DESC, i.name, i.id",
    "turnover_desc": "(ql.turnover IS NULL), actold, (COALESCE(ql.turnover_ccy,'') <> '{ccy}'), ql.turnover DESC, i.name, i.id",
    "default": "(facts>0) DESC, (ql.price IS NOT NULL) DESC, i.name, i.id",
}
# ranking expressions for the first phase of directory(): 'has figures' is an index lookup, not a count of every row;
# 'stale' is spelled out because phase 1 does not select the column
STALE_EXPR = "(CASE WHEN ql.trade_date IS NULL THEN 0 WHEN ql.trade_date < {cut} THEN 1 ELSE 0 END)"
DIR_ORDER = {"default": "EXISTS (SELECT 1 FROM fin_fact f WHERE f.issuer_id=i.id) DESC, (ql.price IS NOT NULL) DESC, i.name, i.id"}


def directory(market=None, q=None, limit=60, offset=0, exchange=None, coverage=None, sort=None, segment=None):
    """One page of the directory: filters, search and sort apply to the whole set before pagination.
    Two phases: (1) rank the matching issuers with cheap columns only and take the requested page; (2) read the
    per-company figures (fact and filing counts, latest period) for that page alone. Ranking used to compute the fact
    count of every issuer to order by it (US: 5,550 issuers, ~180 ms per page)."""
    w, args = dir_where(market, q, exchange, coverage, segment)
    sort = sort if sort in DIR_SORTS else "default"
    ccy = (db.scalar("SELECT currency FROM market WHERE code=?", (market,)) if market else None) or ""
    order = (DIR_ORDER.get(sort, DIR_SORTS[sort]).replace("stale", STALE_EXPR.format(cut=stale_case()))
             .replace("actold", ACT_OLD.format(cut=act_session_case())).replace("{ccy}", ccy.replace("'", "")))
    rank = f"""SELECT i.id, l.id lid
               FROM issuer i JOIN listing l ON l.issuer_id=i.id LEFT JOIN quote_latest ql ON ql.listing_id=l.id
               WHERE {w} GROUP BY i.id ORDER BY {order}"""
    if q:
        # a search is the expensive predicate: evaluate it once, count and page from the same ranked list
        ranked = db.rows(rank, args)
        total, page = len(ranked), ranked[offset:offset + limit]
    else:
        total = db.scalar(f"SELECT COUNT(DISTINCT i.id) FROM issuer i JOIN listing l ON l.issuer_id=i.id WHERE {w}", args)
        page = db.rows(rank + " LIMIT ? OFFSET ?", args + [limit, offset])
    if not page:
        return {"total": total, "rows": [], "sort": sort}
    lids = [x["lid"] for x in page]
    det = {r["listing_id"]: r for r in db.rows(f"""SELECT i.id, i.name, i.legal_name, i.name_ar, i.sector, i.kind, i.market, l.id listing_id, l.ticker, l.isin, l.exchange_code, l.segment, l.status listing_status, l.status_note,
                       COALESCE(ql.currency, l.currency) currency,
                       (SELECT COUNT(*) FROM fin_fact f WHERE f.issuer_id=i.id) facts,
                       (SELECT COUNT(*) FROM filing fl WHERE fl.issuer_id=i.id) filings,
                       (SELECT MAX(f.period_end) FROM fin_fact f WHERE f.issuer_id=i.id) fin_latest,
                       ql.price, ql.prev_close, ql.change, ql.change_pct, ql.trade_date, ql.obs_time, ql.obs_inferred, ql.quote_type, ql.provider, ql.retrieved_at,
                       CASE WHEN ql.trade_date IS NULL THEN 0 WHEN ql.trade_date < {stale_case()} THEN 1 ELSE 0 END stale,
                       ql.volume, ql.turnover, ql.turnover_ccy, ql.trades, ql.activity_status, ql.activity_session, ql.activity_provider,
                       CASE WHEN ql.activity_session IS NOT NULL AND ql.activity_session >= {act_session_case()} THEN 1 ELSE 0 END act_current,
                       (i.logo IS NOT NULL) has_logo
                       FROM listing l JOIN issuer i ON i.id=l.issuer_id LEFT JOIN quote_latest ql ON ql.listing_id=l.id
                       WHERE l.id IN ({",".join("?" * len(lids))})""", lids)}
    rows = [det[x] for x in lids if x in det]
    for r in rows:
        r["qstate"] = tradingcal.quote_state(r["exchange_code"], r["trade_date"], None if r.get("obs_inferred") else r.get("obs_time"), r.get("quote_type")) if r.get("price") is not None else None
    return {"total": total, "rows": rows, "sort": sort, "currency": ccy or None, "activity_sessions": activity_sessions(market)}


def activity_sessions(market):
    """The session each exchange's current activity ranking uses, with whether that session's totals are final yet."""
    out = {}
    for e in (tradingcal.EXCHANGES if not market else [x for x in tradingcal.EXCHANGES if x.startswith(market + "-")]):
        ls = tradingcal.last_session(e)
        if ls:
            st = tradingcal.status(e)
            out[e] = {"session": ls.isoformat(), "state": st["state"], "final_after": activity._plus(activity.close_utc(e, ls.isoformat()), activity.FINAL_AFTER_CLOSE)}
    return out


# ---------------------------------------------------------------- API
@app.get("/api/markets")
def api_markets():
    out = []
    for m in db.rows("SELECT * FROM market ORDER BY sort"):
        ex = exchanges(m["code"])
        idx = [index_card(r, 60) for r in db.rows("SELECT * FROM stock_index WHERE market=? ORDER BY sort", (m["code"],))]
        covered = db.scalar("SELECT COUNT(DISTINCT issuer_id) FROM fin_fact f JOIN issuer i ON i.id=f.issuer_id WHERE i.market=?", (m["code"],))
        out.append({**m, "exchanges": ex, "indices": idx, "with_financials": covered, "refreshed": db.kv_get(f"market_refreshed:{m['code']}")})
    return j(out)


@app.get("/api/market/{code}")
def api_market(code: str):
    m = db.row("SELECT * FROM market WHERE code=?", (code.upper(),))
    if not m:
        raise HTTPException(404)
    code = m["code"]
    ex = exchanges(code)
    idx = [index_card(r, 90) for r in db.rows("SELECT * FROM stock_index WHERE market=? ORDER BY sort", (code,))]
    run = db.row("SELECT id, started_at, finished_at, status FROM extraction_run WHERE scope=? ORDER BY started_at DESC LIMIT 1", (f"market:{code}",))
    w, a = dir_where(code)
    total = db.scalar(f"SELECT COUNT(DISTINCT i.id) FROM issuer i JOIN listing l ON l.issuer_id=i.id WHERE {w}", a)
    # financial-coverage counts come from /coverage (cached, loaded separately) so they never hold up the page
    return j({**m, "exchanges": ex, "indices": idx, "last_run": run, "directory_total": total, "refreshed": db.kv_get(f"market_refreshed:{code}")})


@app.get("/api/market/{code}/coverage")
def api_market_coverage(code: str):
    code = _market(code)
    return j(coverage_counts(code))


# ---------------------------------------------------------------- gold, FX, IPOs (stored observations; refreshed in the background)
def _market(code):
    code = code.upper()
    if code not in marketdata.MARKETS:
        raise HTTPException(404)
    return code


@app.get("/api/market/{code}/gold")
def api_gold(code: str):
    return j(marketdata.gold_view(_market(code)))


@app.get("/api/market/{code}/fx")
def api_fx(code: str):
    return j(marketdata.fx_view(_market(code)))


@app.get("/api/market/{code}/ipos")
def api_ipos(code: str):
    return j(ipos.market_view(_market(code)))


@app.get("/api/ipo/{ipo_id}")
def api_ipo(ipo_id: str):
    o = ipos.detail(ipo_id)
    if not o:
        raise HTTPException(404)
    return j(o)


@app.get("/api/marketdata/status")
def api_md_status():
    return j({f: {**(db.kv_get(f"md_status:{f}") or {}), "interval_minutes": (marketdata.INTERVALS.get(f) or ipos.INTERVAL) // 60} for f in ("gold", "fx", "ipo")})


@app.post("/api/marketdata/{feed}/refresh")
def api_md_refresh(feed: str):
    """Manual refresh, at most once every 5 minutes per feed (the background schedule does the rest)."""
    if feed not in ("gold", "fx", "ipo"):
        raise HTTPException(404)
    st = db.kv_get(f"md_status:{feed}") or {}
    if st.get("last_attempt"):
        from datetime import datetime, timezone
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(st["last_attempt"].replace("Z", "+00:00"))).total_seconds()
        if age < 300:
            return j({**st, "skipped": f"refreshed {int(age)} s ago; next manual refresh allowed in {int(300 - age)} s"})
    return j(marketdata.refresh(feed))


# ---------------------------------------------------------------- prices (independent service)
@app.get("/api/market/{code}/prices")
def api_prices_state(code: str):
    return j(prices.market_state(_market(code)))


@app.post("/api/market/{code}/prices/refresh")
def api_prices_refresh(code: str, exchange: str = None):
    code = _market(code)
    if exchange and not exchange.startswith(code + "-"):
        raise HTTPException(400, "exchange outside this market")
    jid, new = prices.start(code, exchange or None, "manual")
    return j({"job_id": jid, "new": new, "job": prices.job(jid)})


@app.get("/api/prices/job/{jid}")
def api_price_job(jid: str):
    jb = prices.job(jid)
    if not jb:
        raise HTTPException(404)
    return j(jb)


@app.post("/api/prices/settings")
async def api_price_settings(request: Request):
    b = await request.json()
    return j(prices.set_settings(auto=b.get("auto"), open_minutes=b.get("open_minutes")))


@app.get("/api/market/{code}/quotes")
def api_market_quotes(code: str, since: str = None):
    """Quotes updated since a time, for in-place updates of visible tables and cards (no page reload)."""
    code = _market(code)
    if not since:
        idx = [index_card(r, 90) for r in db.rows("SELECT * FROM stock_index WHERE market=? ORDER BY sort", (code,))]
        return j({"now": db.now_iso(), "quotes": [], "indices": idx})
    rows = db.rows(f"""SELECT l.id listing_id, l.issuer_id, ql.price, ql.prev_close, ql.change, ql.change_pct, ql.trade_date, ql.obs_time, ql.obs_inferred,
                       ql.quote_type, ql.provider, ql.retrieved_at, ql.checked_at, ql.currency, l.exchange_code, CASE WHEN ql.trade_date < {stale_case()} THEN 1 ELSE 0 END stale,
                       ql.volume, ql.turnover, ql.turnover_ccy, ql.trades, ql.activity_status, ql.activity_session, ql.activity_provider,
                       CASE WHEN ql.activity_session IS NOT NULL AND ql.activity_session >= {act_session_case()} THEN 1 ELSE 0 END act_current
                       FROM quote_latest ql JOIN listing l ON l.id=ql.listing_id WHERE substr(l.exchange_code,1,2)=? AND (ql.retrieved_at > ? OR ql.checked_at > ?)""", (code, since or "0000", since or "0000"))
    for r in rows:
        r["qstate"] = tradingcal.quote_state(r["exchange_code"], r["trade_date"], None if r.get("obs_inferred") else r.get("obs_time"), r.get("quote_type"))
    idx = [index_card(r, 90) for r in db.rows("SELECT * FROM stock_index WHERE market=? ORDER BY sort", (code,))]
    return j({"now": db.now_iso(), "quotes": rows, "indices": idx})


@app.post("/api/company/{iid}/prices/refresh")
def api_company_prices(iid: str):
    ids = [r["id"] for r in db.rows("SELECT id FROM listing WHERE issuer_id=? AND ticker IS NOT NULL", (iid,))]
    if not ids:
        raise HTTPException(409, "No resolved ticker for this company yet - Extract Financials resolves it from the issuer's own pages")
    return j({"job_id": prices.refresh_listings(ids, "company")})


@app.get("/api/company/{iid}/history")
def api_history_status(iid: str, queue: int = 0):
    lst = extract.primary_listing(iid)
    if not lst:
        raise HTTPException(404)
    return j(prices.queue_history(lst["id"]) if queue else prices.history_status(lst["id"]))


# ---------------------------------------------------------------- company lists (directory reconciliation)
UNIVERSE = {
    "EG": "Companies listed on the Egyptian Exchange: main market (official EGX listed-stocks page) and SMEs market (Nile) (official EGX SMEs market watch, browser-saved, plus companies two current directories place there). USD trading lines and preferred lines are listings of the same company; subscription rights are instruments of their issuer.",
    "SA": "Companies listed on the Saudi Exchange: Main Market and Nomu - Parallel Market (official Saudi Exchange list).",
    "AE": "Companies listed on ADX, DFM and Nasdaq Dubai. DFM and Nasdaq Dubai from DFM's official directory; ADX from third-party lists (its own list is token-protected).",
    "US": "Companies with a primary listing on Nasdaq (Global Select, Global Market, Capital Market), NYSE, NYSE American, NYSE Arca, Cboe BZX and IEX (official NasdaqTrader directory), including depositary receipts and limited partnerships. Each company is shown once; other share classes are listings of the same company.",
}
NOT_COMPANIES = "Funds, ETFs, REITs (as funds), preferred shares, rights, warrants, units, bonds and sukuk are counted as instruments, not shown as companies."


@app.get("/api/market/{code}/roster")
def api_roster(code: str):
    code = _market(code)
    st = rosters.status(code)
    segs = db.rows(f"""SELECT COALESCE(l.segment,'Unclassified') segment, COUNT(DISTINCT i.id) n FROM issuer i JOIN listing l ON l.issuer_id=i.id
                        WHERE {dir_where(code)[0]} GROUP BY 1 ORDER BY 2 DESC""", dir_where(code)[1])
    last = st.get("last") or {}
    for k in ("last",):
        rep = (st.get(k) or {}).get("report")
        if isinstance(rep, dict):
            # lists can run to thousands of rows (US: ~390 KB); the panel shows their sizes, the drawer reads the full report
            st[k]["report"] = {kk: ({"n": len(v)} if isinstance(v, list) and kk not in ("sources", "notes") else
                                    {ex: {"n": len(x)} for ex, x in v.items()} if kk == "missing" and isinstance(v, dict) else v)
                               for kk, v in rep.items() if kk != "sme" or True}
            if isinstance(rep.get("sme"), dict):
                st[k]["report"]["sme"] = {kk: (len(v) if isinstance(v, list) else v) for kk, v in rep["sme"].items()}
    return j({**st, "counts": rosters.counts(code), "count_defs": rosters.COUNT_DEFS, "universe": UNIVERSE[code], "not_companies": NOT_COMPANIES,
              "segments": segs, "total": sum(x["n"] for x in segs), "coverage": (last.get("report") or {}).get("coverage")})


@app.post("/api/market/{code}/roster/refresh")
def api_roster_refresh(code: str):
    return j(rosters.start(_market(code), "manual"))


@app.get("/api/roster/check/{cid}")
def api_roster_check(cid: int):
    r = db.row("SELECT * FROM roster_check WHERE id=?", (cid,))
    if not r:
        raise HTTPException(404)
    r["report"] = json.loads(r["report"] or "{}")
    return j(r)


@app.get("/api/directory")
def api_directory(market: str = None, q: str = None, limit: int = 60, offset: int = 0, exchange: str = None, coverage: str = None, sort: str = None, segment: str = None):
    return j(directory(market and market.upper(), q, min(limit, 500), offset, exchange, coverage, sort, segment))


def search_companies(q, market=None, limit=12):
    q = (q or "").strip()
    nq = db.norm_search(q).strip()
    if not nq:
        return []
    a = {"q": q.upper(), "qp": q.upper() + "%", "pre": f" {nq}%", "word": f"% {nq}%", "any": f"%{nq}%", "mk": (market or "").upper(), "lim": limit}
    return db.rows("""SELECT i.id, i.name, i.name_ar, i.market, l.id listing_id, l.ticker, l.isin, l.exchange_code, l.segment, l.status listing_status,
                       (SELECT COUNT(*) FROM fin_fact f WHERE f.issuer_id=i.id) facts,
                       (SELECT a2.alias FROM issuer_alias a2 WHERE a2.issuer_id=i.id AND snorm(a2.alias) LIKE :any LIMIT 1) matched_alias,
                       MIN(CASE WHEN UPPER(lx.ticker)=:q OR UPPER(lx.isin)=:q THEN 0
                                WHEN snorm(i.name) LIKE :pre OR snorm(i.name_ar) LIKE :pre THEN 1
                                WHEN snorm(i.name) LIKE :word OR snorm(i.name_ar) LIKE :word OR UPPER(lx.ticker) LIKE :qp THEN 2
                                WHEN EXISTS (SELECT 1 FROM issuer_alias a WHERE a.issuer_id=i.id AND snorm(a.alias) LIKE :word) THEN 2
                                ELSE 3 END) rnk
                       FROM issuer i JOIN listing l ON l.issuer_id=i.id AND (l.is_primary=1 OR i.market<>substr(l.exchange_code,1,2))
                       JOIN listing lx ON lx.issuer_id=i.id
                       WHERE UPPER(lx.ticker) LIKE :qp OR UPPER(lx.isin)=:q OR snorm(i.name) LIKE :any OR snorm(i.name_ar) LIKE :any OR snorm(i.legal_name) LIKE :any
                          OR EXISTS (SELECT 1 FROM issuer_alias a WHERE a.issuer_id=i.id AND snorm(a.alias) LIKE :any)
                       GROUP BY i.id ORDER BY rnk, (i.market=:mk) DESC, (facts>0) DESC, i.name LIMIT :lim""", a)


@app.get("/api/search")
def api_search(q: str, market: str = None):
    d = {"rows": search_companies(q, market)}
    idx = db.rows("SELECT id, name, short, market FROM stock_index WHERE name LIKE ? OR short LIKE ? OR id LIKE ? LIMIT 6", (f"%{q}%", f"%{q}%", f"%{q}%"))
    return j({"companies": d["rows"], "indices": idx})


@app.get("/api/index/{iid}")
def api_index(iid: str, range: str = "1Y"):
    r = db.row("SELECT * FROM stock_index WHERE id=?", (iid,))
    if not r:
        raise HTTPException(404)
    card = index_card(r, 0)
    since = _since(range)
    lv = db.rows("""SELECT d, open o, high h, low l, close c, provider FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY d ORDER BY CASE provider WHEN 'yahoo' THEN 0 ELSE 1 END) rn
                    FROM index_level WHERE index_id=? AND d>=?) WHERE rn=1 ORDER BY d""", (iid, since))
    provs = db.rows("""SELECT il.provider, MIN(il.d) first, MAX(il.d) last, COUNT(*) n, MAX(s.url) url FROM index_level il LEFT JOIN source_record s ON s.id=il.source_id
                       WHERE il.index_id=? GROUP BY il.provider""", (iid,))
    quotes = db.rows("SELECT q.*, s.url source_url FROM index_quote q LEFT JOIN source_record s ON s.id=q.source_id WHERE q.index_id=? ORDER BY q.obs_time DESC LIMIT 6", (iid,))
    memb_id = {"EGX30CAP": "EGX30", "EGX30TR": "EGX30"}.get(iid, iid)
    mem = markets.membership(memb_id)
    if mem:
        for c in mem["current"]:
            if c.get("listing_id"):
                q = analytics.latest_quote(c["listing_id"])
                c["price"] = q["price"] if q else None
                c["change_pct"] = q["change_pct"] if q else None
                c["trade_date"] = q["trade_date"] if q else None
                for k in ("volume", "turnover", "turnover_ccy", "trades", "activity_session", "activity_status", "activity_provider"):
                    c[k] = q.get(k) if q else None
                c["exchange_code"] = q.get("exchange_code") if q else None
                c["facts"] = db.scalar("SELECT COUNT(*) FROM fin_fact WHERE issuer_id=?", (c["issuer_id"],))
    perf = {}
    allv = db.rows("""SELECT d, close FROM (SELECT d, close, ROW_NUMBER() OVER (PARTITION BY d ORDER BY CASE provider WHEN 'yahoo' THEN 0 ELSE 1 END) rn FROM index_level WHERE index_id=?) WHERE rn=1 ORDER BY d""", (iid,))
    if allv:
        last = allv[-1]
        for k, days in (("1M", 30), ("3M", 91), ("YTD", None), ("1Y", 365), ("3Y", 1095), ("5Y", 1826)):
            ref_d = f"{last['d'][:4]}-01-01" if k == "YTD" else (date.fromisoformat(last["d"]) - timedelta(days=days)).isoformat()
            prior = [x for x in allv if x["d"] < ref_d] if k == "YTD" else [x for x in allv if x["d"] <= ref_d]
            if prior and (date.fromisoformat(ref_d) - date.fromisoformat(prior[-1]["d"])).days < 15:
                perf[k] = (last["close"] / prior[-1]["close"] - 1) * 100
    return j({**card, "levels": lv, "level_sources": provs, "quotes": quotes, "membership": mem, "membership_index": memb_id, "performance": perf, "range": range,
              "constituent_activity": constituent_activity(r, mem, card.get("nominal_constituents"))})


def constituent_activity(ix, mem, nominal):
    """A calculated aggregate, not an index statistic: the sum of the traded value of the constituents that have an
    observation for the current session, in the market's currency. Share volumes of different companies are not added.
    None when no provider-published constituent list is stored."""
    if not mem:
        return None
    ex = ix.get("exchange_code") or tradingcal.MARKET_MAIN.get(ix["market"])
    ls = tradingcal.last_session(ex) if ex in tradingcal.EXCHANGES else None
    if not ls:
        return None
    ccy = db.scalar("SELECT currency FROM market WHERE code=?", (ix["market"],))
    cur = [c for c in mem["current"] if c.get("activity_session") == ls.isoformat()]
    val = [c for c in cur if c.get("turnover") is not None and c.get("turnover_ccy") == ccy]
    return {"kind": "calculated", "session": ls.isoformat(), "currency": ccy, "listed_members": len(mem["current"]), "nominal": nominal,
            "with_value": len(val), "with_volume": sum(1 for c in cur if c.get("volume") is not None),
            "turnover": sum(c["turnover"] for c in val) if val else None,
            "final": bool(val) and all(c.get("activity_status") == "final" for c in val),
            "providers": sorted({c.get("activity_provider") for c in val if c.get("activity_provider")}),
            "membership_complete": mem.get("kind") == "snapshot" or (nominal and len(mem["current"]) >= nominal)}


@app.post("/api/market/{code}/refresh")
def api_market_refresh(code: str):
    rid, new = markets.start_market_run(code.upper())
    return j({"run_id": rid, "started": new})


# ---------------------------------------------------------------- market extraction jobs
async def _body(request):
    try:
        b = await request.json()
        return b if isinstance(b, dict) else {}
    except Exception:
        return {}


def _job_args(code, b):
    m = db.row("SELECT code FROM market WHERE code=?", (code.upper(),))
    if not m:
        raise HTTPException(404)
    sel = b.get("selection") or "all"
    if sel not in ("all", "stale", "filters"):
        raise HTTPException(400, "selection must be all, stale or filters")
    ex = b.get("exchange") or None
    if ex and not db.scalar("SELECT 1 FROM exchange WHERE code=? AND market=?", (ex, m["code"])):
        raise HTTPException(400, f"exchange {ex} is not in market {m['code']}")
    cov = b.get("coverage") or None
    if cov and cov not in COVERAGE_SQL:
        raise HTTPException(400, "unknown coverage filter")
    return m["code"], sel, ex, (b.get("q") or "").strip() or None, cov


@app.post("/api/market/{code}/jobs/preview")
async def api_job_preview(code: str, request: Request):
    """How many companies a market job would queue, before it is started."""
    mk, sel, ex, q, cov = _job_args(code, await _body(request))
    return j(jobs.preview(mk, sel, ex, q, cov))


@app.post("/api/market/{code}/jobs")
async def api_job_create(code: str, request: Request):
    """Body: {selection: all|stale|filters, exchange?, q?, coverage?, scope: latest|range, from?, to?}."""
    b = await _body(request)
    mk, sel, ex, q, cov = _job_args(code, b)
    rng = None
    if b.get("scope") == "range":
        try:
            y0, y1 = sorted((int(b.get("from")), int(b.get("to"))))
        except (TypeError, ValueError):
            raise HTTPException(400, "from/to years required")
        if y0 < 1990 or y1 > date.today().year:
            raise HTTPException(400, f"years must be between 1990 and {date.today().year}")
        rng = (y0, y1)
    try:
        jid = jobs.create(mk, sel, ex, q, cov, rng, by=_client(request))
    except ValueError as e:
        raise HTTPException(409, str(e))
    return j(jobs.get(jid, limit=0))


@app.get("/api/jobs")
def api_jobs():
    return j(jobs.listing())


@app.get("/api/jobs/{jid}")
def api_job(jid: str, status: str = None, offset: int = 0, limit: int = 60):
    try:
        return j(jobs.get(jid, status or None, max(0, offset), max(0, min(limit, 500))))
    except KeyError:
        raise HTTPException(404)


def _client(request):
    ua = request.headers.get("user-agent", "")
    m = re.search(r"(HeadlessChrome|Edg|OPR|Firefox|Chrome|Safari)/[\d.]+", ua)
    return f"{m.group(0) if m else (ua[:40] or 'unknown client')} from {request.client.host if request.client else '?'}"


@app.post("/api/jobs/{jid}/{action}")
def api_job_action(jid: str, action: str, request: Request):
    fn = {"pause": jobs.pause, "resume": jobs.resume, "cancel": jobs.cancel, "retry": jobs.retry_failed}.get(action)
    if not fn:
        raise HTTPException(404)
    try:
        return j(fn(jid, by=_client(request)))
    except KeyError:
        raise HTTPException(404)
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.get("/api/company/{iid}")
def api_company(iid: str):
    iss = db.row("SELECT id, market, name, legal_name, name_ar, sector, industry, kind, description, description_source_id, website, logo_source, (logo IS NOT NULL) has_logo, fye_month, reporting_currency, employees, founded, cik, profile_checked_at, profile_changed_at FROM issuer WHERE id=?", (iid,))
    if not iss:
        raise HTTPException(404)
    if iss["description_source_id"]:
        iss["description_source"] = db.row("SELECT provider, url, label, retrieved_at FROM source_record WHERE id=?", (iss["description_source_id"],))
    listings = db.rows("SELECT l.*, e.name exchange_name, e.short exchange_short FROM listing l JOIN exchange e ON e.code=l.exchange_code WHERE l.issuer_id=? ORDER BY l.is_primary DESC, l.id", (iid,))
    for l in listings:
        l["symbols"] = json.loads(l["symbols"] or "{}")
        l["resolution"] = json.loads(l["resolution"] or "{}")
    lst = listings[0] if listings else None
    quote = analytics.latest_quote(lst["id"]) if lst else None
    rejected = db.rows("SELECT provider, price, trade_date, reject_reason, retrieved_at FROM quote WHERE listing_id=? AND accepted=0 ORDER BY retrieved_at DESC LIMIT 3", (lst["id"],)) if lst else []
    last_bar = analytics.last_close_from_bars(lst["id"]) if lst else None
    price = quote["price"] if quote else None
    mcap = analytics.market_cap(iid, price, quote["currency"] if quote else None) if price else None
    k = analytics.kpis(iid)
    people = db.rows("SELECT * FROM person_role WHERE issuer_id=? ORDER BY current DESC, CASE WHEN role LIKE '%Chair%' THEN 0 WHEN role LIKE '%Chief Executive%' THEN 1 ELSE 2 END, last_confirmed DESC", (iid,))
    merged = {}
    for p in people:  # one card per person: official biography first, provider listings as corroboration
        pk = " ".join(p["person"].lower().split())
        official = (p["source_label"] or "").lower().startswith(("telecom", "issuer")) or bool(p["bio"])
        if pk not in merged:
            merged[pk] = {**p, "also": [], "official": official}
        else:
            m = merged[pk]
            if official and not m["official"]:
                merged[pk] = {**p, "also": m["also"] + [{"role": m["role"], "label": m["source_label"], "url": m["source_url"], "as_of": m["as_of"]}], "official": True}
            else:
                m["also"].append({"role": p["role"], "label": p["source_label"], "url": p["source_url"], "as_of": p["as_of"]})
    people = list(merged.values())
    owners = db.rows("SELECT * FROM ownership WHERE issuer_id=? ORDER BY is_controlling DESC, pct DESC", (iid,))
    filings = db.rows("SELECT id, form, title, fiscal_year, fiscal_period, period_end, published_at, url, basis, provider, status, first_seen, last_seen FROM filing WHERE issuer_id=? ORDER BY COALESCE(published_at, period_end) DESC, id DESC LIMIT 60", (iid,))
    runs = db.rows("SELECT id, scope, status, started_at, finished_at, summary_text FROM extraction_run WHERE issuer_id=? ORDER BY started_at DESC LIMIT 15", (iid,))
    active = db.row("SELECT id FROM extraction_run WHERE issuer_id=? AND status='running' ORDER BY started_at DESC LIMIT 1", (iid,))
    srcs = db.rows("""SELECT provider, kind, url, label, MAX(retrieved_at) retrieved_at FROM source_record WHERE id IN (
                       SELECT source_id FROM fin_fact WHERE issuer_id=? UNION SELECT source_id FROM quote WHERE listing_id IN (SELECT id FROM listing WHERE issuer_id=?)
                       UNION SELECT source_id FROM price_bar WHERE listing_id IN (SELECT id FROM listing WHERE issuer_id=?) UNION SELECT source_id FROM person_role WHERE issuer_id=?
                       UNION SELECT source_id FROM filing WHERE issuer_id=? UNION SELECT description_source_id FROM issuer WHERE id=?) GROUP BY provider, kind, url ORDER BY retrieved_at DESC""", (iid,) * 6)
    memberships = db.rows("""SELECT e.index_id, s.short, MAX(e.effective_date) d, (SELECT e2.action FROM membership_event e2 WHERE e2.index_id=e.index_id AND e2.listing_id=e.listing_id ORDER BY e2.effective_date DESC LIMIT 1) last_action
                             FROM membership_event e JOIN stock_index s ON s.id=e.index_id WHERE e.listing_id IN (SELECT id FROM listing WHERE issuer_id=?) GROUP BY e.index_id""", (iid,))
    fact_count = db.scalar("SELECT COUNT(*) FROM fin_fact WHERE issuer_id=? AND COALESCE(review_status,'')<>'disputed'", (iid,))
    return j({"issuer": iss, "listings": listings, "quote": quote, "rejected_quotes": rejected, "last_bar": last_bar, "market_cap": mcap, "kpis": k, "fact_count": fact_count,
              "people": people, "owners": owners, "governance": db.kv_get(f"governance_search:{iid}"), "filings": filings, "runs": runs, "active_run": active["id"] if active else None,
              "coverage": analytics.coverage(iid), "sources": srcs, "memberships": memberships,
              "ratios": analytics.ratios(iid), "plan": [{"stage": s, "provider": p, "label": l, "url": u} for s, p, l, u in extract.plan_for(db.row("SELECT * FROM issuer WHERE id=?", (iid,)), lst)]})


@app.get("/api/company/{iid}/prices")
def api_prices(iid: str, range: str = "1Y"):
    lst = extract.primary_listing(iid)
    if not lst:
        return j({"bars": []})
    since = _since(range)
    # series rejected or unresolved by the review are stored but not charted
    excl = extract.excluded_providers(lst["id"])
    splits = db.rows("SELECT d, value FROM corporate_action WHERE listing_id=? AND kind='split'", (lst["id"],))
    bars = activity.daily_series(lst["id"], since, excl.keys(), splits)
    reviews = db.rows("SELECT provider, status, reasons, evidence, first_bar, last_bar, n_bars, decided_at FROM price_series_review WHERE listing_id=?", (lst["id"],))
    for r in reviews:
        r["reasons"] = json.loads(r["reasons"] or "[]")
        r["evidence"] = json.loads(r["evidence"] or "{}")
    acts = db.rows("SELECT d, kind, value, detail, provider FROM corporate_action WHERE listing_id=? AND d>=? ORDER BY d", (lst["id"], since))
    provs = db.rows("""SELECT pb.provider, MIN(pb.d) first, MAX(pb.d) last, COUNT(*) n, SUM(pb.volume IS NOT NULL) with_volume, MAX(s.url) url
                       FROM price_bar pb LEFT JOIN source_record s ON s.id=pb.source_id WHERE pb.listing_id=? GROUP BY pb.provider""", (lst["id"],))
    # gaps > 20 days are reported, never interpolated; dates with a price but no volume from any provider are listed
    gaps = []
    for a, b in zip(bars, bars[1:]):
        if (date.fromisoformat(b["d"]) - date.fromisoformat(a["d"])).days > 20:
            gaps.append({"from": a["d"], "to": b["d"]})
    no_vol = [b["d"] for b in bars if b.get("v") is None]
    return j({"bars": bars, "actions": acts, "sources": provs, "gaps": gaps, "currency": lst["currency"], "range": range, "splits": splits, "reviews": reviews,
              "split_adjusted": sum(1 for b in bars if b.get("pf")), "volume_adjusted": sum(1 for b in bars if b.get("vf")),
              "volume": {"dates": len(bars), "with_volume": len(bars) - len(no_vol), "missing": no_vol[-60:], "missing_n": len(no_vol),
                         "zero": sum(1 for b in bars if b.get("v") == 0), "from_other_provider": sum(1 for b in bars if b.get("vp")),
                         "basis": "current share basis: provider histories are split-adjusted when retrieved; official EGX session figures are as traded; "
                                  "splits recorded after a bar was retrieved are applied (prices divided, volumes multiplied)"}})


@app.get("/api/company/{iid}/activity")
def api_activity(iid: str):
    """Trading activity of the primary listing: latest session volume, traded value and trades with their source and
    status, the 20-session average and relative volume. Read from stored observations only."""
    lst = extract.primary_listing(iid)
    if not lst:
        raise HTTPException(404)
    return j(activity.view(lst))


@app.get("/api/activity/coverage")
def api_activity_coverage(market: str = None):
    return j(activity.coverage(market and market.upper()))


@app.get("/api/company/{iid}/statements")
def api_statements(iid: str):
    st, rec = analytics.statements(iid)
    return j({**st, "conflicts": rec["conflicts"]})


@app.get("/api/company/{iid}/logo")
def api_logo(iid: str):
    r = db.row("SELECT logo, logo_mime FROM issuer WHERE id=?", (iid,))
    if not r or not r["logo"]:
        raise HTTPException(404)
    return Response(r["logo"], media_type=r["logo_mime"] or "image/png", headers={"Cache-Control": "max-age=86400"})


@app.post("/api/company/{iid}/extract")
async def api_extract(iid: str, request: Request):
    """Body (optional): {"scope": "latest"} or {"scope": "range", "from": 2022, "to": 2025}."""
    rng = None
    try:
        body = await request.json()
    except Exception:
        body = {}
    if isinstance(body, dict) and body.get("scope") == "range":
        try:
            y0, y1 = sorted((int(body.get("from")), int(body.get("to"))))
        except (TypeError, ValueError):
            raise HTTPException(400, "from/to years required")
        this_year = date.today().year
        if y0 < 1990 or y1 > this_year:
            raise HTTPException(400, f"years must be between 1990 and {this_year}")
        rng = (y0, y1)
    try:
        rid, new = extract.start_company_run(iid, rng)
    except KeyError:
        raise HTTPException(404)
    return j({"run_id": rid, "started": new, "scope": extract.scope_label(rng)})


@app.get("/api/runs/{rid}")
def api_run(rid: str):
    r = db.row("SELECT * FROM extraction_run WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404)
    r["summary"] = json.loads(r["summary"] or "{}")
    steps = db.rows("SELECT * FROM run_step WHERE run_id=? ORDER BY seq", (rid,))
    for s in steps:
        s["counts"] = json.loads(s["counts"] or "null")
    changes = db.rows("SELECT domain, item, change, old_value, new_value, ref FROM run_change WHERE run_id=? ORDER BY CASE change WHEN 'added' THEN 0 WHEN 'changed' THEN 1 WHEN 'conflict' THEN 2 WHEN 'rejected' THEN 3 ELSE 4 END, id LIMIT 400", (rid,))
    tally = db.rows("SELECT domain, change, COUNT(*) n FROM run_change WHERE run_id=? GROUP BY domain, change", (rid,))
    iss = db.row("SELECT id, name FROM issuer WHERE id=?", (r["issuer_id"],)) if r["issuer_id"] else None
    return j({**r, "steps": steps, "changes": changes, "tally": tally, "issuer": iss})


@app.get("/api/runs")
def api_runs(issuer: str = None, limit: int = 30):
    if issuer:
        return j(db.rows("SELECT id, issuer_id, scope, status, started_at, finished_at, summary_text FROM extraction_run WHERE issuer_id=? ORDER BY started_at DESC LIMIT ?", (issuer, limit)))
    return j(db.rows("SELECT r.id, r.issuer_id, i.name, r.scope, r.status, r.started_at, r.finished_at, r.summary_text FROM extraction_run r LEFT JOIN issuer i ON i.id=r.issuer_id WHERE r.scope NOT LIKE 'legacy%' ORDER BY r.started_at DESC LIMIT ?", (limit,)))


STMT_METRICS = {"income": ("revenue", "grossProfit", "opProfit", "npOwners", "netProfit", "pbt", "financeCost", "nii"),
                "balance": ("assets", "liabilities", "equity", "currentAssets", "cash", "loans", "deposits"),
                "cashflow": ("cfo", "capex", "cfi", "cff")}


STMT_CORE = {"income": lambda m: bool(m & {"revenue", "nii"}) and bool(m & {"netProfit", "npOwners"}),
             "balance": lambda m: len(m & {"assets", "liabilities", "equity"}) >= 2,
             "cashflow": lambda m: "cfo" in m and bool(m & {"cfi", "cff"})}


@app.get("/api/company/{iid}/coverage")
def api_coverage(iid: str):
    """Per reporting period: which primary statements are extracted, awaiting review or missing."""
    facts = db.rows("SELECT metric, period_end, duration, months, filing_id, ocr FROM fin_fact WHERE issuer_id=?", (iid,))
    lines = db.rows("""SELECT statement, period_end, months, status, COUNT(*) n, MIN(page) page, filing_id FROM statement_line
                       WHERE issuer_id=? AND period_end IS NOT NULL GROUP BY statement, period_end, months, status, filing_id""", (iid,))
    filings = db.rows("""SELECT id, title, url, period_end, months, doc_kind, extract_status, extract_note, local_path, consolidated, audit, language,
                         published_at, first_seen, pages, ocr_pages, form FROM filing WHERE issuer_id=? ORDER BY period_end DESC""", (iid,))
    periods = set()
    for f in facts:
        if f["duration"] != "I":
            periods.add((f["period_end"], "annual" if f["duration"] == "FY" else "interim"))
    for f in filings:
        if not f["period_end"]:
            continue
        annual = f["months"] == 12 or (f["months"] is None and ((f["form"] or "").startswith(("10-K", "20-F", "Annual")) or (f["title"] or "").startswith(("FY", "Annual"))))
        periods.add((f["period_end"], "annual" if annual else "interim"))
    out = []
    for pe, kind in sorted(periods, reverse=True)[:10]:
        row = {"period_end": pe, "kind": kind, "statements": {}}
        for stmt, mets in STMT_METRICS.items():
            if stmt == "balance":
                got = [f for f in facts if f["metric"] in mets and f["period_end"] == pe and f["duration"] == "I"]
            else:
                got = [f for f in facts if f["metric"] in mets and f["period_end"] == pe and f["duration"] != "I" and ((f["duration"] == "FY") == (kind == "annual"))]
            ls = [l for l in lines if l["statement"] == stmt and l["period_end"] == pe and (stmt == "balance" or ((l["months"] == 12) == (kind == "annual")))]
            flagged = sum(l["n"] for l in ls if l["status"] != "accepted")
            core = STMT_CORE[stmt]({f["metric"] for f in got})
            # a statement is 'extracted' only with its core lines; one stray figure is 'partial'
            stt = (("extracted" if not flagged else "extracted-flags") if core else "partial") if got else ("review" if flagged else "missing")
            row["statements"][stmt] = {"status": stt, "metrics": sorted({f["metric"] for f in got}), "flagged": flagged, "ocr": any(f["ocr"] for f in got),
                                       "page": min([l["page"] for l in ls], default=None),
                                       "filing_id": got[0]["filing_id"] if got else (ls[0]["filing_id"] if ls else None)}
        fl = [f for f in filings if f["period_end"] == pe and (f["months"] is None or (f["months"] == 12) == (kind == "annual"))]
        used_ids = [v["filing_id"] for v in row["statements"].values() if v["filing_id"]]
        primary = next((f for f in fl if f["extract_status"] in ("extracted", "partial", "needs review", "failed")), None) or \
            next((f for f in fl if f["id"] in used_ids), None)
        if not primary and used_ids:
            # figures for this period came from the comparative column of a later document
            src_f = next((f for f in filings if f["id"] == used_ids[0]), None)
            if src_f:
                primary = {**src_f, "title": f"{src_f['title']} - comparative column"}
        if not primary and fl:
            primary = fl[0]
        if primary and primary.get("extract_note"):
            try:
                primary = {**primary, "extract_note": json.loads(primary["extract_note"])}
            except Exception:
                pass
        row["filing"] = primary
        row["other_documents"] = max(0, len(fl) - (1 if primary else 0))
        sts = [v["status"] for v in row["statements"].values()]
        row["status"] = ("complete" if all(x.startswith("extracted") for x in sts) else "partial" if any(x.startswith("extracted") or x == "partial" for x in sts)
                         else "awaiting review" if "review" in sts else "located, not extracted" if primary else "missing")
        out.append(row)
    return j({"periods": out})


@app.get("/api/company/{iid}/sources")
def api_sources(iid: str):
    rs = db.rows("SELECT * FROM reporting_source WHERE issuer_id=? ORDER BY CASE status WHEN 'user' THEN 0 WHEN 'verified' THEN 1 WHEN 'needs-review' THEN 2 ELSE 3 END, docs_found DESC", (iid,))
    for r in rs:
        r["evidence"] = json.loads(r["evidence"] or "{}")
    from .providers.legacy_engine import registered_ir
    reg = registered_ir().get(iid)
    return j({"sources": rs, "configured": {"label": reg.get("label"), "url": reg.get("page")} if reg else None})


@app.post("/api/company/{iid}/sources")
async def api_add_source(iid: str, request: Request):
    body = await request.json()
    url = (body.get("url") or "").strip()
    if not re.match(r"^https?://\S+\.\S+", url):
        raise HTTPException(400, "Enter a full http(s) URL")
    con = db.conn()
    with db.write_lock():
        con.execute("""INSERT INTO reporting_source(issuer_id,url,kind,status,evidence,docs_found,first_seen) VALUES(?,?,?,?,?,?,?)
                       ON CONFLICT(issuer_id,url) DO UPDATE SET status='user', kind='user'""",
                    (iid, url, "user", "user", json.dumps({"supplied_by": "user", "note": "Checked first on the next Extract & Update; documents found there must still name the issuer."}), 0, db.now_iso()))
        con.commit()
    return j({"ok": True})


@app.get("/api/filing/{fid}/lines")
def api_filing_lines(fid: int):
    f = db.row("SELECT * FROM filing WHERE id=?", (fid,))
    if not f:
        raise HTTPException(404)
    try:
        f["extract_note"] = json.loads(f["extract_note"] or "{}")
    except Exception:
        pass
    rows = db.rows("SELECT * FROM statement_line WHERE filing_id=? ORDER BY CASE statement WHEN 'income' THEN 0 WHEN 'balance' THEN 1 ELSE 2 END, page, row_no, col_no", (fid,))
    out = {}
    for r in rows:
        st = out.setdefault(r["statement"], {"pages": [], "columns": {}, "rows": {}})
        if r["page"] not in st["pages"]:
            st["pages"].append(r["page"])
        st["columns"][r["col_no"]] = {"heading": r["col_heading"], "period_end": r["period_end"], "months": r["months"]}
        rr = st["rows"].setdefault(f"{r['page']}:{r['row_no']}", {"label": r["label"], "metric": r["metric"], "page": r["page"], "cells": {}})
        rr["cells"][r["col_no"]] = {"value": r["value"], "raw": r["raw"], "status": r["status"], "note": r["note"], "ocr": r["ocr"]}
    for st in out.values():
        st["rows"] = list(st["rows"].values())
    return j({"filing": f, "statements": out})


def _fresh_state(has_data, data_date, fr, max_days, date_label, gap=False):
    """Display state for one data domain, kept separate from when it was last checked:
    'no data' (nothing stored, whatever the last check said), 'current' / 'aging' / 'stale' from the data's own date,
    plus the last attempt, last success and the last check's result (a failed recent check never makes data look current)."""
    from datetime import datetime, timezone
    fr = fr or {}
    st = "no data"
    if has_data and data_date:
        try:
            d = datetime.fromisoformat(str(data_date).replace("Z", "+00:00"))
            if d.tzinfo is None:
                d = d.replace(tzinfo=timezone.utc)
            age = (datetime.now(timezone.utc) - d).total_seconds() / 86400
        except ValueError:
            age = 1e9
        st = "current" if age <= max_days else "aging" if age <= max_days * 2 else "stale"
        if gap and st == "current":
            st = "aging"          # a newer filing exists that is not yet fully extracted
    failed = bool(fr.get("last_attempt") and (not fr.get("last_success") or fr["last_attempt"] > fr["last_success"])
                  and re.search(r"fail|error|not resolved", f"{fr.get('last_result') or ''} {fr.get('last_error') or ''}", re.I))
    return {"state": st, "data_date": data_date, "date_label": date_label, "last_attempt": fr.get("last_attempt"), "last_success": fr.get("last_success"),
            "result": fr.get("last_result"), "error": fr.get("last_error"), "last_check_failed": failed}


def _price_state(q):
    """Data & Sources price card: the quote's state against the exchange's sessions (delayed, previous close, session
    close, stale), with the source observation time, retrieval time, last refresh attempt and last success kept apart."""
    if not q:
        return {"state": "no data", "data_date": None, "date_label": "observed"}
    qs = tradingcal.quote_state(q["exchange_code"], q["trade_date"], None if q["obs_inferred"] else q["obs_time"], q["quote_type"])
    return {"state": qs["label"], "state_key": qs["state"], "detail": qs["detail"], "data_date": q["obs_time"], "obs_inferred": q["obs_inferred"], "trade_date": q["trade_date"],
            "quote_type": q["quote_type"], "provider": q["provider"], "retrieved_at": q["retrieved_at"], "last_attempt": q.get("checked_at"), "last_success": q.get("success_at"),
            "result": q.get("check_result"), "last_check_failed": bool(q.get("check_result") and q["check_result"].startswith("no provider answered")), "date_label": "observed",
            "market": q["exchange_code"][:2]}


@app.get("/api/company/{iid}/status")
def api_company_status(iid: str):
    """Concise financial status: latest period found vs latest period extracted, gaps, freshness per domain."""
    stmt_kinds = ("statements", "annual-report", "10-K", "10-Q", None)
    filings = db.rows("""SELECT id, title, url, period_end, months, published_at, first_seen, extract_status, extractor_version, language, consolidated, local_path, doc_kind, form
                         FROM filing WHERE issuer_id=? AND period_end IS NOT NULL ORDER BY period_end DESC, CASE extract_status WHEN 'extracted' THEN 0 WHEN 'partial' THEN 1 ELSE 2 END, language='ar'""", (iid,))
    stmt_filings = [f for f in filings if (f["doc_kind"] in ("statements", "annual-report") or f["form"] in ("10-K", "10-Q", "20-F") or (f["doc_kind"] is None and f["form"] and "statement" in (f["form"] or "").lower()))]
    facts = db.rows("SELECT metric, period_end, duration, review_status, value_kind FROM fin_fact WHERE issuer_id=?", (iid,))
    groups = {"income": {"revenue", "npOwners", "netProfit", "grossProfit", "opProfit", "nii"}, "balance": {"assets", "equity", "liabilities"}, "cashflow": {"cfo", "capex", "cfi", "cff"}}

    def stmts_for(pe):
        """Per statement: 'extracted' only when its core lines are there (income: revenue + a profit line; balance: two of
        assets / liabilities / equity; cash flow: operating + investing or financing); 'partial' when some lines are."""
        core = {"income": lambda m: bool(m & {"revenue", "nii"}) and bool(m & {"netProfit", "npOwners"}),
                "balance": lambda m: len(m & {"assets", "liabilities", "equity"}) >= 2,
                "cashflow": lambda m: "cfo" in m and bool(m & {"cfi", "cff"})}
        out = {}
        for k, mets in groups.items():
            got = [f for f in facts if f["period_end"] == pe and f["metric"] in mets and ((k == "balance") == (f["duration"] == "I"))]
            ok = {f["metric"] for f in got if f["review_status"] != "disputed"}
            out[k] = "extracted" if core[k](ok) else "partial" if ok else ("disputed" if got else "missing")
        return out
    periods = sorted({f["period_end"] for f in facts if f["review_status"] != "disputed"}, reverse=True)
    # latest period with at least one complete statement; a lone figure does not make a period 'extracted'
    latest_ext = next((pe for pe in periods if "extracted" in stmts_for(pe).values()), None)
    latest_partial = next((pe for pe in periods if pe != latest_ext and pe > (latest_ext or "")), None)
    latest_found = stmt_filings[0] if stmt_filings else None
    gap = None
    if latest_found and (not latest_ext or latest_found["period_end"] > latest_ext or stmts_for(latest_found["period_end"]) != {"income": "extracted", "balance": "extracted", "cashflow": "extracted"}):
        s = stmts_for(latest_found["period_end"])
        incomplete = [k for k, v in s.items() if v != "extracted"]
        if incomplete:
            # the best document for that period (English, consolidated first)
            cands = [f for f in stmt_filings if f["period_end"] == latest_found["period_end"]]
            gap = {"period_end": latest_found["period_end"], "months": latest_found["months"], "statements": s, "incomplete": incomplete, "filings": cands[:4]}
    fr = {r["domain"]: r for r in db.rows("SELECT * FROM freshness WHERE issuer_id=?", (iid,))}
    people = db.row("SELECT MAX(last_confirmed) at, COUNT(*) n FROM person_role WHERE issuer_id=?", (iid,))
    owners = db.row("SELECT MAX(last_confirmed) at, COUNT(*) n FROM ownership WHERE issuer_id=?", (iid,))
    own_research = db.row("SELECT MAX(last_confirmed) at, COUNT(*) n FROM research_item WHERE issuer_id=? AND topic='ownership'", (iid,))
    q = db.row("""SELECT ql.*, l.exchange_code FROM quote_latest ql JOIN listing l ON l.id=ql.listing_id WHERE l.issuer_id=? ORDER BY l.is_primary DESC, ql.trade_date DESC LIMIT 1""", (iid,))
    reviewed = db.scalar("SELECT COUNT(*) FROM fin_fact WHERE issuer_id=? AND review_status='reviewed'", (iid,))
    disputed = db.scalar("SELECT COUNT(*) FROM fin_fact WHERE issuer_id=? AND review_status='disputed'", (iid,))
    alias = db.rows("SELECT alias, kind, lang, evidence FROM issuer_alias WHERE issuer_id=? AND status='verified' ORDER BY kind='legal' DESC", (iid,))
    for a in alias:
        a["evidence"] = json.loads(a["evidence"] or "{}")
    return j({
        "latest_found": latest_found, "latest_extracted": {"period_end": latest_ext, "statements": stmts_for(latest_ext) if latest_ext else None},
        "gap": gap, "facts": len(facts), "reviewed": reviewed, "disputed": disputed,
        "latest_partial": {"period_end": latest_partial, "statements": stmts_for(latest_partial)} if latest_partial else None,
        "freshness": {
            "prices": _price_state(q),
            "financials": dict(_fresh_state(bool(latest_ext), latest_ext, fr.get("financials"), 200, "period end", gap=bool(gap)), latest_period=latest_ext),
            "ownership": dict(_fresh_state(bool((owners["n"] or 0) + (own_research["n"] or 0)), max(filter(None, [owners["at"], own_research["at"]]), default=None), fr.get("ownership"), 120, "last confirmed"),
                              items=(owners["n"] or 0) + (own_research["n"] or 0), named_holders=owners["n"] or 0),
            "leadership": dict(_fresh_state(bool(people["n"]), people["at"], fr.get("leadership"), 180, "last confirmed"), people=people["n"] or 0),
        },
        "aliases": alias,
    })


@app.get("/api/company/{iid}/research")
def api_company_research(iid: str):
    items = db.rows("SELECT * FROM research_item WHERE issuer_id=? ORDER BY topic, CASE status WHEN 'conflict' THEN 0 WHEN 'new' THEN 1 WHEN 'consistent' THEN 2 ELSE 3 END, period DESC, published_at DESC", (iid,))
    corrections = db.rows("SELECT * FROM fact_correction WHERE issuer_id=? ORDER BY at DESC LIMIT 40", (iid,))
    return j({"items": items, "corrections": corrections})


@app.post("/api/fact/{fid}/review")
async def api_fact_review(fid: int, request: Request):
    """Record a human review of one figure (separate from automated validation)."""
    body = await request.json()
    st = body.get("status")
    if st not in ("reviewed", "rejected", None):
        raise HTTPException(400)
    con = db.conn()
    with db.write_lock():
        con.execute("UPDATE fin_fact SET review_status=?, reviewed_at=?, review_note=? WHERE id=?", (st, db.now_iso() if st else None, body.get("note"), fid))
        con.commit()
    return j({"ok": True})


@app.post("/api/filing/{fid}/retry")
def api_filing_retry(fid: int):
    try:
        rid, new = extract.start_retry_run(fid)
    except KeyError:
        raise HTTPException(404)
    return j({"run_id": rid, "started": new})


@app.get("/api/filing/{fid}/pdf")
def api_filing_pdf(fid: int):
    f = db.row("SELECT local_path FROM filing WHERE id=?", (fid,))
    if not f or not f["local_path"]:
        raise HTTPException(404)
    return FileResponse(os.path.join(ROOT, f["local_path"]), media_type="application/pdf")


@app.get("/api/fact/{fid}")
def api_fact(fid: int):
    f = db.row("SELECT * FROM fin_fact WHERE id=?", (fid,))
    if not f:
        raise HTTPException(404)
    f["filing"] = db.row("SELECT * FROM filing WHERE id=?", (f["filing_id"],)) if f["filing_id"] else None
    f["source"] = db.row("SELECT * FROM source_record WHERE id=?", (f["source_id"],)) if f["source_id"] else None
    f["others"] = db.rows("SELECT f.id, f.value, f.basis, f.doc_key, f.comparative, f.page, fl.title FROM fin_fact f LEFT JOIN filing fl ON fl.id=f.filing_id WHERE f.issuer_id=? AND f.metric=? AND f.period_end=? AND f.duration=? AND f.id<>?",
                          (f["issuer_id"], f["metric"], f["period_end"], f["duration"], fid))
    if f["filing"] and f["filing"].get("local_path"):
        f["local_docs"] = [f["filing"]["local_path"]]
        f["pdf_url"] = f"/api/filing/{f['filing']['id']}/pdf#page={f['page'] or 1}"
    elif f["filing"] and f["filing"].get("ext_id"):
        import glob
        h = str(f["filing"]["ext_id"]).split(":")[-1]
        f["local_docs"] = [os.path.relpath(p, ROOT) for p in glob.glob(os.path.join(ROOT, "data", "docs", f["issuer_id"], f"*{h}*.pdf"))]
    return j(f)


@app.get("/api/ticker")
def api_ticker():
    items = []
    for r in db.rows("SELECT * FROM stock_index WHERE featured=1 ORDER BY market='EG' DESC, market, sort"):
        q = index_latest(r["id"])
        if q:
            items.append({"kind": "index", "id": r["id"], "symbol": r["short"], "market": r["market"], "value": q["value"], "change": q.get("change"), "change_pct": q.get("change_pct"), "obs_time": q["obs_time"], "provider": q["provider"]})
    # the same stored observations as the directory and company pages: current quotes of companies with financials
    for r in db.rows(f"""SELECT * FROM (SELECT i.id, i.market, l.ticker, ql.price value, ql.change, ql.change_pct, ql.obs_time, ql.trade_date, ql.provider, ql.currency,
                         ROW_NUMBER() OVER (PARTITION BY i.market ORDER BY l.ticker) rn
                         FROM quote_latest ql JOIN listing l ON l.id=ql.listing_id JOIN issuer i ON i.id=l.issuer_id
                         WHERE l.is_primary=1 AND ql.trade_date >= {stale_case()} AND EXISTS (SELECT 1 FROM fin_fact f WHERE f.issuer_id=i.id))
                         WHERE rn<=12 ORDER BY market='EG' DESC, market, ticker"""):
        items.append({"kind": "stock", "id": r["id"], "symbol": r["ticker"], "market": r["market"], "value": r["value"], "change": r["change"], "change_pct": r["change_pct"],
                      "obs_time": r["obs_time"], "trade_date": r["trade_date"], "provider": r["provider"], "currency": r["currency"]})
    return j(items)


@app.get("/api/news")
def api_news(market: str = None, limit: int = 40, kind: str = None, all: int = 0):
    """News for the panel, ranked for an equity desk (app/newsrank.py): company disclosures and regulator releases,
    then market and business news, then other business-feed items; lifestyle, entertainment, sport and off-topic
    search hits are left out unless all=1, and their number is returned so the panel can say what it hid."""
    from . import newsrank
    w, a = [], []
    if market and market.upper() != "ALL":
        w.append("market=?")
        a.append(market.upper())
    if kind:
        w.append("kind=?")
        a.append(kind)
    wh = ("WHERE " + " AND ".join(w)) if w else ""
    rows = db.rows(f"SELECT * FROM news_item {wh} ORDER BY COALESCE(published_at, retrieved_at) DESC LIMIT ?", a + [max(limit * 4, 120)])
    shown, hidden = [], []
    for r in rows:
        r["relevance"], r["relevance_reason"] = newsrank.classify(r["title"], r["kind"], r["feed_id"], r["issuer_id"])
        (shown if r["relevance"] in newsrank.SHOWN or all else hidden).append(r)
    # within each day: disclosures first, then market and business news, then the rest; days stay newest first
    shown.sort(key=lambda r: (r.get("published_at") or r["retrieved_at"] or "")[:19], reverse=True)
    shown.sort(key=lambda r: ((r.get("published_at") or r["retrieved_at"] or "")[:10], -newsrank.ORDER[r["relevance"]]), reverse=True)
    return j({"items": shown[:limit], "hidden": len(hidden), "hidden_examples": [{"title": h["title"], "reason": h["relevance_reason"]} for h in hidden[:5]],
              "rule": "Company disclosures and regulator releases first, then market, finance and business news. Lifestyle, entertainment and sport items, and search results that only match the market's name, are hidden."})


@app.get("/api/compare")
def api_compare(ids: str):
    out = []
    idl = [x for x in ids.split(",") if x][:6]
    for iid in idl:
        iss = db.row("SELECT id, name, name_ar, market, kind, reporting_currency, fye_month FROM issuer WHERE id=?", (iid,))
        if not iss:
            continue
        lst = extract.primary_listing(iid)
        q = analytics.latest_quote(lst["id"]) if lst else None
        rec = analytics.reconcile(iid)["selected"]
        fy = {k[1]: None for k in rec if k[2] == "FY"}
        excl = extract.excluded_providers(lst["id"]) if lst else {}
        bars = db.rows(f"""SELECT d, close FROM (SELECT d, close, ROW_NUMBER() OVER (PARTITION BY d ORDER BY CASE provider WHEN 'stockanalysis' THEN 0 ELSE 1 END) rn FROM price_bar
                           WHERE listing_id=? AND provider NOT IN ({",".join("?" * len(excl)) or "''"})) WHERE rn=1 ORDER BY d""", (lst["id"], *excl.keys())) if lst else []
        ret1y = None
        if bars:
            ref = (date.fromisoformat(bars[-1]["d"]) - timedelta(days=365)).isoformat()
            prior = [b for b in bars if b["d"] <= ref]
            if prior and (date.fromisoformat(ref) - date.fromisoformat(prior[-1]["d"])).days < 15:
                ret1y = (bars[-1]["close"] / prior[-1]["close"] - 1) * 100
        figs = {}
        for (m, pe, dur), s in rec.items():
            if dur in ("FY", "I"):
                o = s["obs"]
                figs.setdefault(pe[:4], {})[m] = {"value": s["value"], "currency": o["currency"], "fact_id": o["id"], "doc": o.get("filing_title") or o.get("table_ref"), "url": o.get("filing_url") or o.get("source_url"), "period_end": pe, "status": s["status"], "basis": o["basis"]}
        mc = analytics.market_cap(iid, q["price"], q["currency"]) if q else None
        out.append({"issuer": iss, "ticker": lst["ticker"] if lst else None, "exchange": lst["exchange_code"] if lst else None, "quote": q, "market_cap": mc,
                    "return_1y": ret1y, "years": figs, "ratios": analytics.ratios(iid),
                    "spark": [[b["d"], b["close"]] for b in bars[-260:]]})
    years = sorted({y for c in out for y in c["years"]}, reverse=True)
    common = [y for y in years if all(y in c["years"] and "revenue" in c["years"][y] or "npOwners" in c["years"].get(y, {}) for c in out)]
    currencies = sorted({(c["years"].get(common[0], {}).get("revenue") or c["years"].get(common[0], {}).get("npOwners") or {}).get("currency") for c in out}) if common else []
    return j({"companies": out, "years": years, "common_years": common, "currencies": [c for c in currencies if c]})


@app.get("/api/providers")
def api_providers():
    return j(providers.all_providers())


@app.get("/api/status")
def api_status():
    return j({"db": os.path.relpath(db.DB_PATH, ROOT), "issuers": db.scalar("SELECT COUNT(*) FROM issuer"), "facts": db.scalar("SELECT COUNT(*) FROM fin_fact"),
              "runs": db.scalar("SELECT COUNT(*) FROM extraction_run"), "legacy_import": db.kv_get("legacy_import")})



# ---------------------------------------------------------------- investment simulations (virtual money; see app/sim.py)
from . import sim  # noqa: E402


def sj(x):
    """Simulation responses: decimals are sent as exact text, never as floats."""
    return Response(json.dumps(x, default=lambda v: format(v, "f") if hasattr(v, "is_finite") else str(v), ensure_ascii=False), media_type="application/json")


def _sim(fn, *a):
    try:
        return sj(fn(*a))
    except sim.SimError as e:
        raise HTTPException(400, str(e))


def _sid(sid):
    r = db.row("SELECT id, owner FROM sim_profile WHERE id=?", (sid,))
    if not r or r["owner"] != sim.USER:
        raise HTTPException(404, "simulation not found")
    return sid


async def _body(request):
    try:
        return await request.json()
    except Exception:
        return {}


@app.get("/api/sims")
def api_sims():
    return sj({"simulations": sim.simulations(), "active": sim.get_active(), "user": {"id": sim.USER, "name": "Local user", "scope": "single-user local installation"},
               "markets": [{"code": m, "name": sim.MARKET_NAME[m], "currency": sim.MARKET_CCY[m], "suggested_budget": sim.SUGGESTED[m]} for m in sim.MARKETS],
               "default_settings": sim.DEFAULT_SETTINGS})


@app.post("/api/sims")
async def api_sims_create(request: Request):
    return _sim(sim.create_draft, await _body(request))


@app.get("/api/sims/active")
def api_sims_active():
    return sj(sim.get_active())


@app.post("/api/sims/active")
async def api_sims_active_set(request: Request):
    b = await _body(request)
    return _sim(sim.set_active, _sid(b.get("sim")), b.get("market"))


@app.get("/api/sims/{sid}")
def api_sim_get(sid: str):
    return _sim(lambda: {**sim.sim(_sid(sid)), "settings": sim.settings(sid), "contributions": sim.contributions(sid)})


@app.post("/api/sims/{sid}/draft")
async def api_sim_draft(sid: str, request: Request):
    return _sim(sim.update_draft, _sid(sid), await _body(request))


@app.post("/api/sims/{sid}/start")
def api_sim_start(sid: str):
    return _sim(sim.start, _sid(sid))


@app.post("/api/sims/{sid}/rename")
async def api_sim_rename(sid: str, request: Request):
    return _sim(sim.rename, _sid(sid), (await _body(request)).get("name"))


@app.post("/api/sims/{sid}/duplicate")
def api_sim_duplicate(sid: str):
    return _sim(sim.duplicate, _sid(sid))


@app.post("/api/sims/{sid}/delete")
def api_sim_delete(sid: str):
    return _sim(sim.delete_draft, _sid(sid))


@app.get("/api/sims/{sid}/summary")
def api_sim_summary(sid: str, market: str = None, ccy: str = None):
    return _sim(sim.summary, _sid(sid), ccy, market or None)


@app.get("/api/sims/{sid}/history")
def api_sim_history(sid: str, market: str = None, ccy: str = None):
    return _sim(sim.history, _sid(sid), ccy, market or None)


@app.get("/api/sims/{sid}/activity")
def api_sim_activity(sid: str, market: str = None, limit: int = 40):
    return _sim(sim.activity, _sid(sid), min(limit, 200), market or None)


@app.get("/api/sims/{sid}/ledger")
def api_sim_ledger(sid: str, market: str = None):
    return _sim(sim.ledger, _sid(sid), market or None)


@app.get("/api/sims/{sid}/audit")
def api_sim_audit(sid: str):
    return _sim(sim.audit, _sid(sid))


@app.get("/api/sims/{sid}/orders")
def api_sim_orders(sid: str, status: str = None, market: str = None):
    _sid(sid)
    q = "SELECT * FROM sim_order WHERE profile_id=?" + (" AND status=?" if status else "") + (" AND market=?" if market else "") + " ORDER BY created_at DESC LIMIT 300"
    return sj([sim.order_view(o) for o in db.rows(q, tuple(x for x in (sid, status, market) if x))])


@app.post("/api/sims/{sid}/orders/preview")
async def api_sim_preview(sid: str, request: Request):
    return _sim(sim.preview, _sid(sid), await _body(request))


@app.post("/api/sims/{sid}/orders")
async def api_sim_place(sid: str, request: Request):
    return _sim(sim.place, _sid(sid), await _body(request))


@app.post("/api/sims/{sid}/orders/{oid}/cancel")
def api_sim_cancel(sid: str, oid: str):
    return _sim(sim.cancel, _sid(sid), oid)


@app.get("/api/sims/{sid}/position/{lid}")
def api_sim_position(sid: str, lid: int):
    return _sim(sim.position, _sid(sid), lid)


@app.post("/api/sims/{sid}/position/{lid}/note")
async def api_sim_note(sid: str, lid: int, request: Request):
    return _sim(sim.set_note, _sid(sid), lid, (await _body(request)).get("note"))


@app.post("/api/sims/{sid}/contributions/{market}")
async def api_sim_contrib(sid: str, market: str, request: Request):
    return _sim(sim.set_contribution, _sid(sid), market.upper(), await _body(request))


@app.get("/api/sims/{sid}/fx")
def api_sim_fx_quote(sid: str, market: str, frm: str, to: str, to_amount: str = None, from_amount: str = None):
    _sid(sid)
    try:
        r = sim.fx_quote(sid, market.upper(), frm.upper(), to.upper(), to_amount=to_amount, from_amount=from_amount if to_amount is None else None)
    except sim.SimError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(400, f"amount: {e}")
    if not r:
        raise HTTPException(400, "no FX rate is stored for this pair")
    return sj(r)


@app.post("/api/sims/{sid}/fx")
async def api_sim_fx(sid: str, request: Request):
    return _sim(sim.convert, _sid(sid), await _body(request))


@app.post("/api/sims/{sid}/cash")
async def api_sim_cash(sid: str, request: Request):
    return _sim(sim.adjust_cash, _sid(sid), await _body(request))


@app.get("/api/sims/{sid}/watchlist")
def api_sim_watchlist(sid: str):
    return _sim(sim.watchlist, _sid(sid))


@app.post("/api/sims/{sid}/watch/{lid}")
async def api_sim_watch(sid: str, lid: int, request: Request):
    return _sim(sim.watch, _sid(sid), lid, bool((await _body(request)).get("on")))


@app.get("/api/sims/{sid}/settings")
def api_sim_settings(sid: str):
    return _sim(sim.settings, _sid(sid))


@app.post("/api/sims/{sid}/settings")
async def api_sim_settings_set(sid: str, request: Request):
    return _sim(sim.set_settings, _sid(sid), await _body(request))


@app.get("/api/sim/ticket/{lid}")
def api_sim_ticket(lid: int, sim_id: str = Query(None, alias="sim")):
    """Order ticket context: the listing and quote, the simulations that can trade it (their markets include the
    listing's market) and, for the chosen one, its wallet in the listing's market and the position."""
    try:
        l = sim.listing(lid)
        el = sim.eligible(lid)
    except sim.SimError as e:
        raise HTTPException(404, str(e))
    q = sim.latest_quote(lid)
    act = sim.get_active()
    ids = [x["id"] for x in el["simulations"]]
    chosen = sim_id if sim_id in ids else (act["sim"] if act and act["sim"] in ids else (ids[0] if len(ids) == 1 else None))
    out = {"listing": {k: l[k] for k in ("id", "ticker", "isin", "issuer_id", "issuer_name", "exchange_code", "exchange_short", "exchange_name", "currency", "market")},
           "quote": q and {k: q.get(k) for k in ("price", "prev_close", "change", "change_pct", "obs_time", "trade_date", "quote_type", "provider", "obs_inferred", "state", "source_url")},
           "policy": sim.fill_policy_text(l, q), "eligible": el, "active": act, "sim": None, "supported": l["currency"] in sim.CURRENCIES}
    if chosen:
        mkt = l["market"]
        base = sim.MARKET_CCY[mkt]
        bal = db.rows("SELECT currency, cash, reserved FROM sim_wallet_m WHERE profile_id=? AND market=?", (chosen, mkt))
        for b in bal:
            b["available"] = sim.ms(sim.D(b["cash"]) - sim.D(b["reserved"]))
        st = sim.settings(chosen)
        out["sim"] = {"id": chosen, "name": db.scalar("SELECT name FROM sim_profile WHERE id=?", (chosen,)),
                      "wallet": {"market": mkt, "name": sim.MARKET_NAME[mkt], "base": base, "currency": l["currency"], "sub_balance": l["currency"] != base, "balances": bal},
                      "position": db.row("SELECT qty, reserved_qty FROM sim_position WHERE profile_id=? AND listing_id=?", (chosen, lid)),
                      "fees": st["fees"].get(mkt), "slippage_bps": st["slippage_bps"], "fx_spread_pct": st["fx_spread_pct"],
                      "watching": bool(db.scalar("SELECT 1 FROM sim_watch WHERE profile_id=? AND listing_id=?", (chosen, lid)))}
    return sj(out)


@app.get("/api/sim/held/{lid}")
def api_sim_held(lid: int):
    """Simulations holding this listing (for the company page)."""
    return sj(db.rows("""SELECT p.id, p.name, ps.qty FROM sim_position ps JOIN sim_profile p ON p.id=ps.profile_id
                         WHERE ps.listing_id=? AND CAST(ps.qty AS REAL)>0 AND p.status='active' AND p.is_test=0 ORDER BY p.name""", (lid,)))


@app.get("/api/about")
def api_about():
    """Identify exactly which installation is serving this page."""
    import sys
    from .stmt_rules import EXTRACTOR_VERSION
    return j({"app": "Equity Research Desk", "version": APP_VERSION, "build": BUILD, "extractor_version": EXTRACTOR_VERSION,
              "started_at": STARTED_AT, "project_dir": ROOT, "database": os.path.abspath(db.DB_PATH),
              "database_overridden": bool(os.environ.get("ERP_DB")), "extraction_disabled": db.extraction_disabled(), "web_dir": WEB, "pid": os.getpid(),
              "python": sys.executable, "cwd": os.getcwd(), "port": int(os.environ.get("ERP_PORT", "8765"))})


@app.get("/")
def index():
    # script/style URLs carry the build id, so a browser holding an older app.js must fetch the current one
    with open(os.path.join(WEB, "index.html"), encoding="utf-8") as f:
        html = f.read()
    for a in ("app.css", "chart.js", "app.js"):
        html = html.replace(f"/static/{a}\"", f"/static/{a}?v={BUILD}\"")
    html = html.replace("<body>", f'<body data-build="{BUILD}">', 1)
    return Response(html, media_type="text/html", headers={"Cache-Control": "no-store"})


app.mount("/static", StaticFiles(directory=WEB), name="static")
