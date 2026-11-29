"""Extraction orchestrator: one click = one run with visible, ordered stages.

A run never overwrites verified data with nothing: a failed source leaves the last good values in
place and is reported as failed. Each data domain (prices / financials / company) keeps its own
freshness, so refreshing a quote never makes older statements look newly verified.
"""
import json
import re
import threading
import traceback
import uuid
from datetime import date, datetime, timedelta, timezone

from . import db, importer, providers
from .db import now_iso
from .net import FetchError

_active = {}          # issuer_id -> run_id
_active_lock = threading.Lock()


# ----------------------------------------------------------------------------- run bookkeeping
class Run:
    def __init__(self, issuer_id, scope, plan):
        self.id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        self.issuer_id = issuer_id
        self.scope = scope
        self.changes = []
        self.notes = []
        self.outcome = {}
        self.range = None
        self.job_id = None
        self.stop_check = None        # callable -> reason string when a market job asks this run to stop at a checkpoint
        self.listing_exchange = None  # market job exchange filter: other listings updated only on this exchange
        con = db.conn()
        with db.write_lock():
            con.execute("INSERT INTO extraction_run(id,issuer_id,scope,status,started_at) VALUES(?,?,?,?,?)", (self.id, issuer_id, scope, "running", now_iso()))
            for i, (stage, provider, label, url) in enumerate(plan):
                con.execute("INSERT INTO run_step(run_id,seq,stage,provider,label,url,status) VALUES(?,?,?,?,?,?,?)", (self.id, i, stage, provider, label, url, "pending"))
            con.commit()
        self.plan = plan

    def seq(self, stage, provider=None):
        for i, (s, p, _, _) in enumerate(self.plan):
            if s == stage and (provider is None or p == provider):
                return i
        return None

    def add_step(self, stage, provider, label, url=None):
        con = db.conn()
        with db.write_lock():
            n = con.execute("SELECT COALESCE(MAX(seq),-1)+1 FROM run_step WHERE run_id=?", (self.id,)).fetchone()[0]
            con.execute("INSERT INTO run_step(run_id,seq,stage,provider,label,url,status) VALUES(?,?,?,?,?,?,?)", (self.id, n, stage, provider, label, url, "pending"))
            con.commit()
        self.plan.append((stage, provider, label, url))
        return n

    def begin(self, seq, detail=None, url=None):
        con = db.conn()
        with db.write_lock():
            con.execute("UPDATE run_step SET status='running', started_at=?, detail=COALESCE(?,detail), url=COALESCE(?,url) WHERE run_id=? AND seq=?", (now_iso(), detail, url, self.id, seq))
            con.commit()

    def detail(self, seq, detail):
        con = db.conn()
        with db.write_lock():
            con.execute("UPDATE run_step SET detail=? WHERE run_id=? AND seq=?", (detail, self.id, seq))
            con.commit()

    def end(self, seq, status, detail=None, counts=None, url=None):
        con = db.conn()
        with db.write_lock():
            con.execute("UPDATE run_step SET status=?, finished_at=?, detail=COALESCE(?,detail), counts=?, url=COALESCE(?,url) WHERE run_id=? AND seq=?",
                        (status, now_iso(), detail, json.dumps(counts) if counts else None, url, self.id, seq))
            con.commit()

    def change(self, domain, item, change, old=None, new=None, ref=None):
        self.changes.append((domain, item, change, old, new, ref))

    def flush_changes(self):
        con = db.conn()
        with db.write_lock():
            for c in self.changes:
                con.execute("INSERT INTO run_change(run_id,domain,item,change,old_value,new_value,ref) VALUES(?,?,?,?,?,?,?)",
                            (self.id, c[0], str(c[1]), c[2], None if c[3] is None else str(c[3]), None if c[4] is None else str(c[4]), c[5]))
            con.commit()
        self.changes = []

    def finish(self, status, text, summary):
        self.flush_changes()
        con = db.conn()
        with db.write_lock():
            con.execute("UPDATE run_step SET status='skipped', finished_at=? WHERE run_id=? AND status IN ('pending','running')", (now_iso(), self.id))
            con.execute("UPDATE extraction_run SET status=?, finished_at=?, summary_text=?, summary=? WHERE id=?", (status, now_iso(), text, json.dumps(summary), self.id))
            con.commit()


def fresh(iid, domain, ok, changed, result, error=None):
    t = now_iso()
    con = db.conn()
    with db.write_lock():
        con.execute(
            """INSERT INTO freshness(issuer_id,domain,last_attempt,last_success,last_change,last_result,last_error) VALUES(?,?,?,?,?,?,?)
               ON CONFLICT(issuer_id,domain) DO UPDATE SET last_attempt=excluded.last_attempt,
               last_success=COALESCE(excluded.last_success, freshness.last_success),
               last_change=COALESCE(excluded.last_change, freshness.last_change), last_result=excluded.last_result, last_error=excluded.last_error""",
            (iid, domain, t, t if ok else None, t if (ok and changed) else None, result, error))
        con.commit()


def src(provider, kind, url, label, raw=None, h=None, status=200, note=None):
    con = db.conn()
    with db.write_lock():
        sid = db.add_source(provider, kind, url, label, http_status=status, content_hash=h, note=(note or "") + (f" raw:{raw}" if raw else ""), con=con)
        con.commit()
    return sid


# ----------------------------------------------------------------------------- helpers
def primary_listing(iid):
    return db.row("SELECT * FROM listing WHERE issuer_id=? ORDER BY is_primary DESC, (ticker IS NULL), id LIMIT 1", (iid,))


LEGAL = {"s", "a", "e", "sae", "co", "company", "the", "for", "and", "of", "plc", "pjsc", "psc", "corp", "corporation", "inc", "ltd", "limited", "egypt", "misr"}


def norm_name(s):
    s = (s or "").lower().replace("&", " and ")
    s = re.sub(r"\b((?:[a-z]\.){2,}[a-z]?\.?)", lambda m: m.group(1).replace(".", ""), s)   # 'p.j.s.c.' -> 'pjsc', 's.a.e.' -> 'sae'
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    toks = []
    for t in s.split():
        if t in LEGAL:
            continue
        if len(t) > 4 and t.endswith("s") and not t.endswith("ss"):
            t = t[:-1]
        toks.append(t)
    return toks


def name_score(a, b):
    """Jaccard similarity of distinctive name tokens (legal words removed, plurals folded)."""
    ta, tb = norm_name(a), norm_name(b)
    A, B = set(ta), set(tb)
    if not A or not B:
        return 0.0
    j = len(A & B) / len(A | B)
    if ta[0] == tb[0]:
        j = min(1.0, j + 0.15)
    return j


def market_latest_date(market):
    r = db.scalar("SELECT MAX(substr(q.obs_time,1,10)) FROM index_quote q JOIN stock_index i ON i.id=q.index_id WHERE i.market=?", (market,))
    return r


def set_symbol(listing_id, provider, sym, resolution=None):
    l = db.row("SELECT symbols, resolution FROM listing WHERE id=?", (listing_id,))
    syms = json.loads(l["symbols"] or "{}")
    syms[provider] = sym
    res = json.loads(l["resolution"] or "{}")
    if resolution:
        res[provider] = resolution
    con = db.conn()
    with db.write_lock():
        con.execute("UPDATE listing SET symbols=?, resolution=? WHERE id=?", (json.dumps(syms), json.dumps(res), listing_id))
        con.commit()


# ----------------------------------------------------------------------------- stages
def _verify_provider_symbol(sa, lst, ticker):
    """Does the provider page for `ticker` describe THIS listing? Returns (ok, evidence dict, reason)."""
    probe = dict(lst, ticker=ticker)
    prof_isin = None
    try:
        prof = sa.profile(probe)
        prof_isin = prof.get("isin")
        if prof_isin and lst.get("isin"):
            ok = prof_isin.upper() == lst["isin"].upper()
            return ok, {"method": "ISIN printed on the provider's company page", "isin": prof_isin, "url": prof["url"]}, None if ok else f"provider ISIN {prof_isin} is not {lst.get('isin')}"
    except FetchError as e:
        if getattr(e, "status", None) != 404 and "HTTP 404" not in str(e):
            return False, {}, f"{ticker}: {e}"
    try:
        o = sa.overview(probe)
    except FetchError as e:
        return False, {}, f"{ticker}: {e}"
    want_ex = lst["exchange_code"].split("-", 1)[1]
    same_name = norm_name(o.get("name_full") or "") == norm_name(lst["name"])
    same_ex = (o.get("exchange_code") or "").upper() == want_ex.upper()
    same_cur = not lst.get("currency") or o.get("currency") == lst["currency"]
    ev = {"method": "full name, exchange and trading currency match the provider's quote page (the provider shows no ISIN)",
          "name": o.get("name_full"), "exchange": o.get("exchange_code"), "currency": o.get("currency"), "url": o["url"]}
    if prof_isin and not lst.get("isin"):
        ev["provider_isin"] = prof_isin       # the roster has no ISIN; recorded once name, exchange and currency match
    if same_name and same_ex and same_cur:
        return True, ev, None
    return False, ev, f"{ticker}: provider page is {o.get('name_full')} on {o.get('exchange_code')} in {o.get('currency')}"


def stage_resolve(run, iss, lst):
    """Resolve the exchange ticker and provider symbols for the primary listing from trustworthy evidence.
    Issuer-published listing facts come first; provider candidates are each checked on their own, so one missing
    provider page never stops the others. Verified mappings are stored with their evidence and reused."""
    from . import identity
    seq = run.seq("resolve")
    run.begin(seq)
    notes = []
    if not lst:
        run.end(seq, "failed", "No exchange listing on record for this issuer")
        return None
    sa = providers.get("stockanalysis")
    con = db.conn()
    if not lst.get("ticker"):
        run.detail(seq, "Ticker not on the exchange roster - looking for the ISIN on the issuer's own pages, then checking provider symbols")
        # 1. the issuer's own pages
        facts, read = identity.find_issuer_listing_facts(iss, lambda m: run.detail(seq, m))
        mine = facts.get(lst["exchange_code"])
        if not mine and (facts.get("_") or {}).get("isin") == (lst.get("isin") or "").upper():
            mine = facts["_"]
        if mine and mine.get("isin") == (lst.get("isin") or "").upper() and mine.get("ticker"):
            with db.write_lock():
                con.execute("UPDATE listing SET ticker=? WHERE id=?", (mine["ticker"], lst["id"]))
                con.commit()
            identity.record(lst["id"], "exchange_ticker", {"method": "published by the issuer next to the listing's ISIN", "ticker": mine["ticker"], "isin": mine["isin"],
                                                           "currency": mine.get("currency"), "url": mine["url"], "quote": mine["quote"]})
            run.change("identity", "ticker", "added", None, mine["ticker"], f"{mine['quote']} ({mine['url']})")
            notes.append(f"Ticker {mine['ticker']} and ISIN {mine['isin']} confirmed on the issuer's own page ({mine['url']})")
            if mine.get("currency") and lst.get("currency") and mine["currency"] != lst["currency"]:
                notes.append(f"issuer states trading currency {mine['currency']} (roster: {lst['currency']})")
            if not iss.get("website"):
                root = identity._site_root(mine["url"])
                with db.write_lock():
                    con.execute("UPDATE issuer SET website=?, updated_at=? WHERE id=? AND website IS NULL", (root.rstrip("/").split("//", 1)[1], now_iso(), iss["id"]))
                    con.commit()
                run.change("profile", "website", "added", None, root, f"the site prints this listing's ISIN {mine['isin']}")
            added = identity.add_other_listings(iss, lst, facts, run)
            if added:
                notes.append("other listings reported by the issuer: " + "; ".join(added))
                for a_ in added:
                    run.change("identity", "listing", "added", None, a_, mine["url"])
            lst = db.row("SELECT * FROM listing WHERE id=?", (lst["id"],))
        elif read:
            notes.append(f"the issuer's pages read ({len(read)}) do not print this listing's ISIN")
        # 2. provider candidates (search API + exchange list), each verified separately
        if not lst.get("ticker") and sa:
            cands = []
            slug = {"EG-EGX": "egx", "AE-ADX": "adx", "AE-DFM": "dfm", "SA-MAIN": "tadawul"}.get(lst["exchange_code"])
            try:
                for it in sa.search(lst["name"]):
                    if it["slug"] == slug:
                        cands.append((1.0, it["ticker"], it["name"]))
            except FetchError as e:
                notes.append(f"provider search unavailable ({e})")
            try:
                tl = sa.ticker_list(lst["exchange_code"])
                if tl:
                    cands += [(name_score(lst["name"], it["name"]), it["ticker"], it["name"]) for it in tl["items"]]
            except FetchError as e:
                notes.append(f"provider exchange list unavailable ({e})")
            if not any(sc >= 0.34 for sc, _, _ in cands):
                # spellings differ between the roster and providers ('Abou Kir' / 'Abu Qir'): search each distinctive
                # word; every candidate still has to pass the ISIN / name-exchange-currency check below
                for w in [w for w in norm_name(lst["name"]) if len(w) >= 5][:3]:
                    try:
                        for it in sa.search(w):
                            if it["slug"] == slug:
                                # a symbol found by a distinctive word is worth an ISIN check even if its full name scored low
                                cands = [c for c in cands if c[1] != it["ticker"]] + [(0.34, it["ticker"], it["name"])]
                    except FetchError:
                        break
                if not cands:
                    notes.append("no provider symbol resembles the roster name")
            tried = set()
            for score, t, nm in sorted(cands, key=lambda x: -x[0]):
                if score < 0.34 or t in tried or len(tried) >= 6:
                    continue
                tried.add(t)
                ok, ev, why = _verify_provider_symbol(sa, lst, t)
                if ok:
                    with db.write_lock():
                        con.execute("UPDATE listing SET ticker=? WHERE id=?", (t, lst["id"]))
                        con.commit()
                    identity.record(lst["id"], "exchange_ticker", dict(ev, ticker=t, score=round(score, 2)))
                    run.change("identity", "ticker", "added", None, t, ev["method"] + f" ({ev['url']})")
                    notes.append(f"Ticker {t} resolved: {ev['method']}")
                    lst = db.row("SELECT * FROM listing WHERE id=?", (lst["id"],))
                    break
                notes.append(f"{t} rejected - {why}")
        if not lst.get("ticker"):
            run.end(seq, "failed", "No ticker could be verified for ISIN " + (lst.get("isin") or "?") + ". " + "; ".join(notes)[:900])
            return lst
    # provider symbol for the resolved exchange ticker: checked once, then reused
    syms = json.loads(lst.get("symbols") or "{}")
    if sa and "stockanalysis" not in syms and lst["exchange_code"] in ("EG-EGX", "AE-ADX", "AE-DFM", "SA-MAIN"):
        ok, ev, why = _verify_provider_symbol(sa, lst, lst["ticker"])
        if ok:
            set_symbol(lst["id"], "stockanalysis", lst["ticker"], dict(ev, at=now_iso()))
            if ev.get("provider_isin") and not lst.get("isin"):
                with db.write_lock():
                    con.execute("UPDATE listing SET isin=? WHERE id=? AND isin IS NULL", (ev["provider_isin"], lst["id"]))
                    con.commit()
                run.change("identity", "ISIN", "added", None, ev["provider_isin"], f"provider company page; name, exchange and currency matched ({ev['url']})")
                notes.append(f"ISIN {ev['provider_isin']} recorded from the provider (roster has none; name, exchange and currency matched)")
            notes.append(f"provider symbol {lst['exchange_code'].split('-', 1)[1]}:{lst['ticker']} checked - {ev['method']}")
        elif why:
            notes.append(f"provider symbol not confirmed: {why}")
        lst = db.row("SELECT * FROM listing WHERE id=?", (lst["id"],))
    # the provider's full company name for an ISIN-verified symbol is a verified English legal name: rosters often
    # spell issuers differently ('Abou Kir Fertilizers' vs 'Abu Qir Fertilizers & Chemical Industries'), and documents
    # are matched to the issuer by legal name
    res = json.loads(lst.get("resolution") or "{}")
    ev = res.get("stockanalysis") or res.get("exchange_ticker") or {}
    if sa and lst.get("ticker") and "ISIN" in (ev.get("method") or "") and \
            not db.scalar("SELECT 1 FROM issuer_alias WHERE issuer_id=? AND lang='en' AND kind='legal'", (iss["id"],)):
        try:
            o = sa.overview(lst)
            nm = re.sub(r"\s*\((s\.?a\.?e\.?|sae)\)\s*$", "", o.get("name_full") or "", flags=re.I).strip()
            if nm and norm_name(nm) != norm_name(iss["name"]):
                from .aliases import save_alias
                save_alias(iss["id"], nm, "en", "legal", {"source": "data provider company name for the ISIN-verified symbol", "url": o["url"],
                                                          "isin": lst.get("isin"), "verified_by": ev.get("method"), "verified_url": ev.get("url")})
                notes.append(f"English legal name '{nm}' recorded (provider name for the ISIN-verified symbol; roster spells it '{iss['name']}')")
                run.change("identity", "legal name (en)", "added", None, nm, o["url"])
        except FetchError:
            pass
    cur = lst.get("currency")
    msg = f"{iss['name']} · {lst['exchange_code'].split('-', 1)[1]} {lst.get('ticker')} · ISIN {lst.get('isin') or 'n/a'} · trading currency {cur}"
    if iss.get("reporting_currency") and iss["reporting_currency"] != cur:
        msg += f" · reports in {iss['reporting_currency']}"
    others = db.rows("SELECT exchange_code, ticker, isin, currency FROM listing WHERE issuer_id=? AND id!=?", (iss["id"], lst["id"]))
    if others:
        msg += " · also listed: " + ", ".join(f"{o['exchange_code'].split('-', 1)[1]} {o['ticker'] or ''} ({o['currency'] or '?'})" for o in others)
    run.end(seq, "ok", msg + (". " + "; ".join(notes) if notes else ""))
    return lst


def stage_quotes(run, iss, lst, seqs=None, market=None, primary=True):
    """seqs/market/primary are set for an issuer's other listings: their own steps, their exchange's providers,
    and no change to the issuer-level price freshness or market cap."""
    market = market or iss["market"]
    got = []
    changed = False
    for p in providers.for_capability("quote", market):
        seq = seqs.get(p.id) if seqs is not None else run.seq("quote", p.id)
        if seq is None:
            continue
        run.begin(seq)
        try:
            if p.id == "yahoo":
                sym = p.symbol_for(lst)
                if not sym:
                    run.end(seq, "skipped", "No Yahoo symbol for this listing")
                    continue
                d = p.chart(sym, rng="5d")
                q = {"url": d["url"], "price": d["price"], "prev_close": d["prev_close"], "obs_time": d["obs_time"], "trade_date": d["trade_date"],
                     "currency": d["currency"], "delay": "delayed / end-of-day", "raw": d["raw"], "hash": d["hash"]}
            else:
                q = p.quote(lst)
            if q.get("price") is None:
                raise FetchError("No price in response")
            # validation: currency, staleness
            reason = None
            if q.get("currency") and lst.get("currency") and q["currency"] != lst["currency"] and not (q["currency"] == "USD" and market == "US"):
                reason = f"currency {q['currency']} differs from listing currency {lst['currency']}"
            latest = market_latest_date(market) or date.today().isoformat()
            if q.get("trade_date") and q["trade_date"] < (date.fromisoformat(latest[:10]) - timedelta(days=10)).isoformat():
                reason = f"stale: last trade {q['trade_date']} while the market traded on {latest}"
            sid = src(p.id, "quote", q["url"], f"{p.name} quote", q.get("raw"), q.get("hash"))
            chg = q.get("change")
            if chg is None and q.get("prev_close"):
                chg = q["price"] - q["prev_close"]
            pct = q.get("change_pct")
            if pct is None and q.get("prev_close"):
                pct = (q["price"] / q["prev_close"] - 1) * 100
            con = db.conn()
            with db.write_lock():
                exist = con.execute("SELECT id, price FROM quote WHERE listing_id=? AND provider=? AND obs_time=?", (lst["id"], p.id, q["obs_time"])).fetchone()
                if not exist:
                    con.execute("""INSERT INTO quote(listing_id,price,prev_close,change,change_pct,currency,obs_time,trade_date,delay,market_state,provider,source_id,retrieved_at,accepted,reject_reason)
                                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                                (lst["id"], q["price"], q.get("prev_close"), chg, pct, q.get("currency") or lst["currency"], q["obs_time"], q.get("trade_date"), q.get("delay"),
                                 q.get("market_state"), p.id, sid, now_iso(), 0 if reason else 1, reason))
                con.commit()
            if q.get("market_cap") and primary:
                db.kv_set(f"mcap:{iss['id']}", {"value": q["market_cap"], "currency": q.get("currency"), "at": q["obs_time"], "provider": p.id, "url": q["url"]})
            if reason:
                run.change("quote", f"{p.id} quote", "rejected", None, q["price"], reason)
                run.end(seq, "rejected", f"Rejected {q['price']} {q.get('currency') or ''}: {reason}. Observation stored as rejected; not shown as the price.", url=q["url"])
                continue
            label = f"{q['price']:,.2f} {q.get('currency') or ''} ({q.get('trade_date')})"
            if exist:
                run.change("quote", f"{p.id} quote", "unchanged", exist["price"], q["price"], q["url"])
                run.end(seq, "unchanged", f"{label} - already stored for this observation time", url=q["url"])
            else:
                changed = True
                run.change("quote", f"{p.id} quote", "added", None, q["price"], q["url"])
                run.end(seq, "ok", f"{label} - new observation", url=q["url"])
            got.append((p.id, q))
        except Exception as e:
            run.end(seq, "failed", str(e)[:300])
    # cross-check
    if len(got) >= 2:
        (a, qa), (b, qb) = got[0], got[1]
        if qa.get("trade_date") == qb.get("trade_date") and abs(qa["price"] / qb["price"] - 1) > 0.03:
            run.notes.append(f"Quote disagreement for {qa['trade_date']}: {a} {qa['price']} vs {b} {qb['price']} - kept both observations")
    ok = bool(got)
    if primary:
        fresh(iss["id"], "prices", ok, changed, ("changed" if changed else "checked, no change") if ok else "check failed")
    return got, changed


def store_bars(lst, provider, bars, sid):
    """Store a provider's daily bars: new dates are inserted, stored dates are enriched (missing volume filled,
    bars captured before their session closed replaced) and disagreements logged - see app/activity.py."""
    from . import activity
    con = db.conn()
    with db.write_lock():
        res = activity.store_bars(con, lst, provider, bars, sid)
        con.commit()
    return res


def _store_bars(lst_id, provider, bars, sid):
    lst = db.row("SELECT * FROM listing WHERE id=?", (lst_id,))
    return store_bars(lst, provider, bars, sid)["added"]


def review_series(lst, provider, bars, meta=None, run_id=None):
    """Weigh the evidence about one provider's daily series for this listing and record the decision.

    A flat stretch alone is NOT evidence of bad data (thin stocks do not trade every day). Signals:
      identity   - is the provider symbol verified for this listing (ISIN / name+exchange+currency)?
      timestamps - the provider's own last-trade time vs the market's latest session
      currency   - provider currency vs the listing's trading currency
      activity   - volumes on the flat stretch (zero / missing volume = no recorded trades)
      corporate actions - split factors are applied before comparing
      independent observations - agreement with another stored provider on overlapping dates and with the accepted quote
    Decision: 'rejected' needs an independent contradiction plus at least one corroborating signal; a contradiction alone
    is 'unresolved'; flat / stale without contradiction is 'flagged'. Rejected and unresolved series stay stored but are
    left out of charts. Returns (status, reasons, evidence)."""
    from .activity import AS_TRADED, ADJ_AT_RETRIEVAL, basis_of, split_factor
    meta = meta or {}
    reasons, ev = [], {}
    if not bars:
        return "ok", [], {}
    res = json.loads(lst.get("resolution") or "{}")
    ev["symbol_verified"] = bool(res.get(provider)) or (provider == "stockanalysis" and "stockanalysis" in json.loads(lst.get("symbols") or "{}"))
    corroborating = []
    if not ev["symbol_verified"]:
        corroborating.append("the provider symbol is derived from the ticker, not verified against the ISIN")
    # currency
    if meta.get("currency") and lst.get("currency") and meta["currency"] != lst["currency"]:
        corroborating.append(f"provider currency {meta['currency']} differs from the listing's {lst['currency']}")
    ev["currency"] = meta.get("currency")
    # timestamps
    latest = market_latest_date(lst["exchange_code"].split("-")[0]) or date.today().isoformat()
    if meta.get("last_trade"):
        ev["provider_last_trade"] = meta["last_trade"]
        if meta["last_trade"][:10] < (date.fromisoformat(latest[:10]) - timedelta(days=10)).isoformat():
            corroborating.append(f"the provider's own last-trade time is {meta['last_trade'][:10]} while the market traded on {latest[:10]}")
    # trading activity on a flat stretch
    tail = bars[-30:]
    flat = len(tail) >= 15 and max(b["c"] for b in tail) == min(b["c"] for b in tail)
    if flat:
        flat_from = next((b["d"] for b in reversed(bars) if b["c"] != tail[-1]["c"]), bars[0]["d"])
        zero_vol = sum(1 for b in tail if not b.get("v"))
        traded = [b for b in bars if b["d"] < flat_from and b.get("v")]
        ev.update({"flat_since": flat_from, "flat_close": tail[-1]["c"], "flat_zero_volume_days": zero_vol, "flat_days": len(tail),
                   "last_bar_with_volume": traded[-1]["d"] if traded else None})
        if zero_vol >= len(tail) * 0.8:
            corroborating.append(f"closes flat at {tail[-1]['c']:,.2f} since {flat_from} with no recorded volume (carried forward, not traded)"
                                 + (f"; the last bar with recorded volume is {traded[-1]['d']}" if traded else ""))
        else:
            reasons.append(f"closes flat at {tail[-1]['c']:,.2f} since {flat_from} but volume was recorded - kept (a flat price alone is not an error)")
    # independent observations: other providers' closes on the same dates (split-adjusted) and the accepted quote
    splits = db.rows("SELECT d, value FROM corporate_action WHERE listing_id=? AND kind='split'", (lst["id"],))
    # every close on the current share basis: provider histories are already adjusted for the splits known when they
    # were retrieved (bars from this response: now), official session figures are as traded
    mine = {b["d"]: b["c"] / split_factor(splits, b["d"], b.get("basis") or basis_of(provider), b.get("seen") or now_iso()) for b in bars[-400:]}
    other = db.rows("""SELECT pb.d, pb.close, pb.provider, pb.first_seen, pb.volume_basis FROM price_bar pb LEFT JOIN price_series_review r ON r.listing_id=pb.listing_id AND r.provider=pb.provider
                       WHERE pb.listing_id=? AND pb.provider<>? AND COALESCE(r.status,'ok') IN ('ok','flagged') AND pb.d IN (%s)""" % ",".join("?" * len(mine)),
                    (lst["id"], provider, *mine.keys())) if mine else []
    contradiction = None
    if other:
        ratios = sorted(mine[o["d"]] / (o["close"] / split_factor(splits, o["d"], basis_of(o["provider"], o["volume_basis"]), o["first_seen"])) for o in other if o["close"])
        agree = sum(1 for x in ratios if abs(x - 1) <= 0.02)
        ev.update({"overlap_days": len(ratios), "overlap_agree_2pct": agree, "overlap_median_ratio": round(ratios[len(ratios) // 2], 4), "compared_with": other[0]["provider"]})
        if len(ratios) >= 10 and agree / len(ratios) < 0.2 and abs(ratios[len(ratios) // 2] - 1) > 0.15:
            contradiction = (f"only {agree} of {len(ratios)} overlapping closes agree with {other[0]['provider']} within 2% "
                             f"(median ratio {ratios[len(ratios) // 2]:.2f} after splits)")
    q = db.row("SELECT trade_date, price, provider FROM quote WHERE listing_id=? AND accepted=1 AND provider<>? ORDER BY obs_time DESC LIMIT 1", (lst["id"], provider))
    if q and q["trade_date"] in mine and q["price"]:
        r_ = mine[q["trade_date"]] / (q["price"] / split_factor(splits, q["trade_date"], AS_TRADED))
        ev["vs_accepted_quote"] = {"date": q["trade_date"], "provider": q["provider"], "quote": q["price"], "close": mine[q["trade_date"]], "ratio": round(r_, 4)}
        if abs(r_ - 1) > 0.15 and not contradiction:
            contradiction = f"close {mine[q['trade_date']]:,.2f} on {q['trade_date']} vs the accepted {q['provider']} quote {q['price']:,.2f} ({r_ - 1:+.0%})"
    if contradiction and corroborating:
        status = "rejected"
        reasons = [contradiction] + corroborating + reasons
    elif contradiction:
        status = "unresolved"
        reasons = [contradiction, "no second signal confirms it - excluded from charts until resolved"] + reasons
    elif flat:
        # the data itself looks odd but nothing independent contradicts it: charted, with the note
        status = "flagged"
        reasons = [r for r in corroborating if "flat" in r] + reasons
    else:
        # identity / timestamp findings without a contradiction are kept as evidence only
        status = "ok"
        reasons = []
    con = db.conn()
    with db.write_lock():
        con.execute("""INSERT INTO price_series_review(listing_id,provider,status,reasons,evidence,first_bar,last_bar,n_bars,decided_at,run_id) VALUES(?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(listing_id,provider) DO UPDATE SET status=excluded.status, reasons=excluded.reasons, evidence=excluded.evidence,
                       first_bar=excluded.first_bar, last_bar=excluded.last_bar, n_bars=excluded.n_bars, decided_at=excluded.decided_at, run_id=excluded.run_id""",
                    (lst["id"], provider, status, json.dumps(reasons), json.dumps(ev), bars[0]["d"], bars[-1]["d"], len(bars), now_iso(), run_id))
        con.commit()
    return status, reasons, ev


def excluded_providers(listing_id):
    """Providers whose series for this listing is rejected or unresolved (stored, shown with reasons, not charted)."""
    return {r["provider"]: r for r in db.rows("SELECT provider, status, reasons, decided_at FROM price_series_review WHERE listing_id=? AND status IN ('rejected','unresolved')", (listing_id,))}


def stage_history(run, iss, lst, seqs=None, market=None):
    market = market or iss["market"]
    any_ok = False
    total_added = 0
    for p in providers.for_capability("history", market):
        seq = seqs.get(p.id) if seqs is not None else run.seq("history", p.id)
        if seq is None:
            continue
        run.begin(seq)
        try:
            meta = {}
            if p.id == "yahoo":
                sym = p.symbol_for(lst)
                if not sym:
                    run.end(seq, "skipped", "No Yahoo symbol")
                    continue
                d = p.chart(sym, rng="10y")
                bars = d["bars"]
                meta = {"currency": d.get("currency"), "last_trade": d.get("obs_time")}
                label = f"{p.name} daily history {sym}"
            else:
                d = p.history(lst)
                bars = d["bars"]
                sym = lst.get("ticker")
                label = f"{p.name} daily history"
            sid = src(p.id, "history", d["url"], label, d["raw"], d["hash"])
            res = store_bars(lst, p.id, bars, sid)              # bars are always kept, whatever the review decides
            added = res["added"]
            if p.id == "yahoo":
                con = db.conn()
                with db.write_lock():
                    for dv in d["dividends"]:
                        con.execute("INSERT OR IGNORE INTO corporate_action(listing_id,d,kind,value,detail,provider,source_id) VALUES(?,?,?,?,?,?,?)", (lst["id"], dv["d"], "dividend", dv["amount"], f"Cash dividend {dv['amount']}", p.id, sid))
                    for sp in d["splits"]:
                        con.execute("INSERT OR IGNORE INTO corporate_action(listing_id,d,kind,value,detail,provider,source_id) VALUES(?,?,?,?,?,?,?)", (lst["id"], sp["d"], "split", sp["value"], f"Split {sp['ratio']}", p.id, sid))
                    con.commit()
            status, reasons, ev = review_series(lst, p.id, bars, meta, run.id)
            total_added += added
            span = f"{bars[0]['d']} → {bars[-1]['d']}" if bars else "no bars"
            base = f"{len(bars)} daily bars ({span}); {added} new, {len(bars) - added} already stored."
            if status in ("rejected", "unresolved"):
                run.change("price", f"{p.id} daily series", "rejected" if status == "rejected" else "conflict", None, len(bars), "; ".join(reasons)[:300])
                run.end(seq, "rejected", f"{base} Series {status} - kept with its evidence, not charted: " + "; ".join(reasons), url=d["url"])
                continue
            any_ok = True
            run.end(seq, "ok" if added else "unchanged", base + (" Note: " + "; ".join(reasons) if reasons else ""), {"added": added, "unchanged": len(bars) - added}, url=d["url"])
            if added:
                run.change("price", f"{p.id} daily bars", "added", None, added, d["url"])
        except Exception as e:
            run.end(seq, "failed", str(e)[:300])
    # cross-check providers on overlapping dates
    r = db.rows("""SELECT a.d, a.close ca, b.close cb, a.provider pa, b.provider pb, a.first_seen sa, b.first_seen sb, a.volume_basis ba, b.volume_basis bb
                   FROM price_bar a JOIN price_bar b ON a.listing_id=b.listing_id AND a.d=b.d AND a.provider<b.provider
                   WHERE a.listing_id=? AND a.d >= date('now','-400 day')
                   AND NOT EXISTS (SELECT 1 FROM price_series_review v WHERE v.listing_id=a.listing_id AND v.provider IN (a.provider, b.provider)
                                   AND v.status IN ('rejected','unresolved'))""", (lst["id"],))
    from .activity import basis_of, split_factor
    splits = db.rows("SELECT d, value FROM corporate_action WHERE listing_id=? AND kind='split'", (lst["id"],))
    adj_n = 0
    for x in r:  # both on the current share basis: each provider's bar is adjusted for the splits known at its retrieval
        fa = split_factor(splits, x["d"], basis_of(x["pa"], x["ba"]), x["sa"])
        fb = split_factor(splits, x["d"], basis_of(x["pb"], x["bb"]), x["sb"])
        if fa != 1 or fb != 1:
            x["ca"], x["cb"] = x["ca"] / fa, x["cb"] / fb
            adj_n += 1
    if adj_n:
        run.notes.append(f"{adj_n} overlapping closes were put on the current share basis (splits recorded after their retrieval) before comparing")
    if r:
        bad = [x for x in r if x["cb"] and abs(x["ca"] / x["cb"] - 1) > 0.01]
        msg = f"Price cross-check: {len(r) - len(bad)} of {len(r)} overlapping daily closes agree within 1% ({r[0]['pa']} vs {r[0]['pb']})"
        if bad:
            msg += f"; differences on {', '.join(x['d'] for x in bad[:4])}{'…' if len(bad) > 4 else ''} (the primary provider's close is shown)"
        run.notes.append(msg)
    return any_ok, total_added


def stage_sec(run, iss):
    cik = iss.get("cik") or iss["id"].split("-", 1)[1]
    p = providers.get("sec")
    s_f = run.seq("filings", "sec")
    run.begin(s_f)
    try:
        sub = p.submissions(cik)
    except Exception as e:
        run.end(s_f, "failed", str(e)[:300])
        fresh(iss["id"], "financials", False, False, "check failed", str(e)[:300])
        return
    sid = src("sec", "filing-index", sub["url"], "SEC EDGAR submissions", sub["raw"], sub["hash"])
    con = db.conn()
    new = 0
    t = now_iso()
    acc_url = {}
    with db.write_lock():
        for f in sub["filings"][:120]:
            acc_url[f["ext_id"]] = f["url"]
            cur = con.execute("SELECT id FROM filing WHERE issuer_id=? AND url=?", (iss["id"], f["url"])).fetchone()
            if cur:
                con.execute("UPDATE filing SET last_seen=? WHERE id=?", (t, cur[0]))
            else:
                con.execute("""INSERT INTO filing(issuer_id,ext_id,provider,form,title,period_end,published_at,url,basis,status,first_seen,last_seen,source_id,language)
                               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (iss["id"], f["ext_id"], "sec", f["form"], f["title"], f["period_end"], f["published_at"], f["url"], "consolidated", "located", t, t, sid, "en"))
                new += 1
                if f["form"] in ("10-K", "10-Q", "20-F", "10-K/A", "10-Q/A", "8-K"):
                    run.change("filing", f"{f['form']} filed {f['published_at']}", "added", None, f.get("period_end"), f["url"])
        if sub.get("website"):
            con.execute("UPDATE issuer SET website=COALESCE(website, ?) WHERE id=?", (sub["website"], iss["id"]))
        if sub.get("sic"):
            con.execute("UPDATE issuer SET industry=COALESCE(industry, ?) WHERE id=?", (sub["sic"], iss["id"]))
        if sub.get("fye"):
            con.execute("UPDATE issuer SET fye_month=? WHERE id=?", (int(sub["fye"][:2]), iss["id"]))
        con.execute("UPDATE issuer SET legal_name=COALESCE(legal_name, ?), reporting_currency=COALESCE(reporting_currency,'USD') WHERE id=?", (sub["name"], iss["id"]))
        con.commit()
    run.end(s_f, "ok" if new else "unchanged", f"{len(sub['filings'])} filings listed (10-K, 10-Q, 8-K, proxy…); {new} new since last check", {"added": new, "unchanged": len(sub['filings']) - new}, url=sub["url"])

    s_x = run.seq("figures", "sec")
    run.begin(s_x)
    try:
        fx = p.facts(cik)
    except Exception as e:
        run.end(s_x, "failed", str(e)[:300])
        fresh(iss["id"], "financials", False, False, "check failed", str(e)[:300])
        return
    sid2 = src("sec", "figures", fx["url"], "SEC XBRL company facts", fx["raw"], fx["hash"])
    added = unchanged = changed = 0
    with db.write_lock():
        for x in fx["facts"]:
            furl = acc_url.get(x["accn"])
            fid = None
            if furl:
                r = con.execute("SELECT id FROM filing WHERE issuer_id=? AND url=?", (iss["id"], furl)).fetchone()
                fid = r[0] if r else None
            if not fid:
                base = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{x['accn'].replace('-', '')}/"
                con.execute("""INSERT OR IGNORE INTO filing(issuer_id,ext_id,provider,form,title,published_at,url,basis,status,first_seen,last_seen,source_id)
                               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (iss["id"], x["accn"], "sec", x["form"], f"{x['form']} filed {x['published_at']}", x["published_at"], base, "consolidated", "figures extracted", t, t, sid2))
                fid = con.execute("SELECT id FROM filing WHERE issuer_id=? AND url=?", (iss["id"], base)).fetchone()[0]
                furl = base
            cur = con.execute("SELECT id,value FROM fin_fact WHERE issuer_id=? AND metric=? AND period_end=? AND duration=? AND basis=? AND doc_key=?",
                              (iss["id"], x["metric"], x["period_end"], x["duration"], "consolidated", x["accn"])).fetchone()
            if cur:
                if abs(cur["value"] - x["value"]) > 1e-6:
                    con.execute("UPDATE fin_fact SET value=?, last_confirmed=? WHERE id=?", (x["value"], t, cur["id"]))
                    changed += 1
                else:
                    con.execute("UPDATE fin_fact SET last_confirmed=? WHERE id=?", (t, cur["id"]))
                    unchanged += 1
                continue
            con.execute("""INSERT INTO fin_fact(issuer_id,metric,label,period_start,period_end,duration,months,fiscal_year,fiscal_period,value,currency,scale_reported,basis,
                           filing_id,doc_key,source_id,source_url,table_ref,method,published_at,extracted_at,first_seen,last_confirmed,comparative)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (iss["id"], x["metric"], x["label"], x["period_start"], x["period_end"], x["duration"], x["months"], x["fiscal_year"], x["fiscal_period"],
                         x["value"], "USD", 1, "consolidated", fid, x["accn"], sid2, furl, x["table_ref"], "SEC XBRL (inline XBRL tagged by the issuer)",
                         x["published_at"], t, t, t, x.get("comparative", 0)))
            added += 1
            if added <= 400:
                run.change("figure", f"{x['metric']} {x['duration']} {x['period_end']} ({x['form']})", "added", None, x["value"], x["table_ref"])
        if fx["shares"]:
            last = sorted(fx["shares"], key=lambda s: s["d"])[-1]
            con.execute("INSERT OR IGNORE INTO share_count(issuer_id,as_of,shares,kind,source_label,source_url) VALUES(?,?,?,?,?,?)",
                        (iss["id"], last["d"], last["value"], "outstanding", f"dei:EntityCommonStockSharesOutstanding ({last['form']} filed {last['filed']})", fx["url"]))
        con.commit()
    run.outcome["figures"] = {"added": added, "changed": changed, "unchanged": unchanged}
    run.end(s_x, "ok" if added or changed else "unchanged", f"{added} figures added, {changed} changed, {unchanged} re-confirmed from XBRL facts", {"added": added, "changed": changed, "unchanged": unchanged}, url=fx["url"])
    fresh(iss["id"], "financials", True, bool(added or changed or new), "changed" if (added or changed or new) else "checked, no change")


ENGINE_STAGE = [
    (re.compile(r"^Checking (.+) \.\.\."), "filings", "Reading disclosure page"),
    (re.compile(r"trying (.+) \((\d+) documents?\)"), "filings", None),
    (re.compile(r"PDF (\S+ \d{4}): read (\d+) pages"), "figures", None),
    (re.compile(r"OCR: read (\d+) scanned"), "figures", None),
    (re.compile(r"(\d+) of (\d+) target figures found"), "figures", None),
    (re.compile(r"->\s*(.+)$"), "validate", None),
]


def stage_engine(run, iss, lst):
    p = providers.get("disclosures")
    s_f = run.seq("filings", "disclosures")
    s_x = run.seq("figures", "disclosures")
    info = p.source_for(iss["id"], lst["exchange_code"] if lst else "")
    run.begin(s_f, f"Starting extractor for {info['kind']}", info.get("url"))
    state = {"fig_started": False, "pdfs": 0, "last": ""}

    def on_line(line):
        l = line.strip()
        state["last"] = l
        if l.startswith("Dashboard rebuilt"):
            return
        if re.search(r"PDF .*read \d+ pages|OCR: read|target figures found|No new|downloading|Downloading", l):
            if not state["fig_started"]:
                run.end(s_f, "ok", "Disclosure list read; documents selected", url=info.get("url"))
                run.begin(s_x)
                state["fig_started"] = True
            if "PDF" in l:
                state["pdfs"] += 1
            run.detail(s_x, l)
        else:
            run.detail(s_x if state["fig_started"] else s_f, l)

    try:
        res = p.run(iss["id"], on_line)
    except Exception as e:
        run.end(s_f, "failed", f"Extractor could not start: {e}")
        fresh(iss["id"], "financials", False, False, "check failed", str(e))
        return
    doc = res["doc"] or {}
    lc = doc.get("lastCheck") or {}
    if not state["fig_started"]:
        if lc.get("result") == "check failed":
            run.end(s_f, "failed", lc.get("error") or state["last"])
        else:
            run.end(s_f, "ok", state["last"] or "Disclosure list read")
        run.begin(s_x)
    if lc.get("result") == "check failed":
        run.end(s_x, "failed", (lc.get("error") or "Source check failed") + " - previously saved figures are kept")
        fresh(iss["id"], "financials", False, False, "check failed", lc.get("error"))
        return
    if lc.get("result") == "no source":
        run.end(s_x, "skipped", lc.get("error"))
        fresh(iss["id"], "financials", False, False, "no source", lc.get("error"))
        return
    sid = src("disclosures", "figures", info.get("url"), f"Disclosure extractor: {info['kind']}")
    con = db.conn()
    ch = []
    with db.write_lock():
        counts = importer.merge_legacy_doc(con, doc, sid, ch, seen_at=lc.get("succeededAt"))
        con.commit()
    for c in ch:
        run.change(*c)
    run.outcome["figures"] = {"added": counts["facts_added"], "changed": counts["facts_changed"], "unchanged": counts["facts_unchanged"]}
    run.outcome["filings_new"] = counts["filings_new"]
    run.end(s_x, "ok" if counts["facts_added"] or counts["facts_changed"] else "unchanged",
            f"{counts['facts_added']} figures added, {counts['facts_changed']} changed, {counts['facts_unchanged']} unchanged; {counts['filings_seen']} filings known ({counts['filings_new']} new)",
            {"added": counts["facts_added"], "changed": counts["facts_changed"], "unchanged": counts["facts_unchanged"], "filings_new": counts["filings_new"]})
    any_change = counts["facts_added"] or counts["facts_changed"] or counts["filings_new"]
    fresh(iss["id"], "financials", True, bool(any_change), "changed" if any_change else "checked, no change")


def stage_validate(run, iss):
    seq = run.seq("validate")
    run.begin(seq)
    from .analytics import reconcile
    rec = reconcile(iss["id"])
    c = rec["counts"]
    parts = [f"{c.get('series', 0)} figure series checked"]
    for k, label in (("corroborated", "corroborated by more than one document"), ("restated", "restated in a later filing (later value used, original kept)"),
                     ("basis", "differ only by accounting basis (shown separately)"), ("scale", "scale mismatch resolved"), ("conflict", "genuine conflicts kept for review")):
        if c.get(k):
            parts.append(f"{c[k]} {label}")
    for cf in rec["conflicts"][:20]:
        run.change("figure", f"{cf['metric']} {cf['period_end']} {cf['duration']}", "conflict", cf["values"][0], cf["values"][1], cf["reason"])
    run.outcome["validation"] = c
    run.end(seq, "ok", "; ".join(parts), c)


def stage_profile(run, iss, lst):
    seq = run.seq("profile")
    if seq is None:
        return
    run.begin(seq)
    p = providers.get("stockanalysis")
    try:
        prof = p.profile_any(lst)
    except Exception as e:
        run.end(seq, "failed", f"{e} - saved profile kept")
        fresh(iss["id"], "company", False, False, "check failed", str(e))
        return None
    if lst.get("isin") and prof.get("isin") and prof["isin"].upper() != lst["isin"].upper():
        run.end(seq, "failed", f"Identity check failed: provider ISIN {prof['isin']} ≠ exchange ISIN {lst['isin']} - profile not saved", url=prof["url"])
        return None
    sid = src("stockanalysis", "profile", prof["url"], "Company profile (S&P Global Market Intelligence via stockanalysis.com)", prof["raw"], prof["hash"])
    cur = db.row("SELECT * FROM issuer WHERE id=?", (iss["id"],))
    upd = {}
    for col, val in (("description", prof.get("description")), ("website", prof.get("website")), ("employees", prof.get("employees")),
                     ("industry", prof.get("industry")), ("founded", prof.get("founded")), ("reporting_currency", prof.get("reporting_currency"))):
        if val and cur.get(col) != val:
            if col == "description" and cur.get("description") and cur.get("description_source_id"):
                s = db.row("SELECT provider FROM source_record WHERE id=?", (cur["description_source_id"],))
                if s and s["provider"] == "manual":
                    continue  # keep the hand-written description from the saved analysis
            upd[col] = val
    # the currency the issuer's own statements are printed in outranks a provider's 'reporting currency'
    stmt_cur = db.scalar("""SELECT currency FROM fin_fact WHERE issuer_id=? AND method NOT LIKE 'SEC%' GROUP BY currency ORDER BY COUNT(*) DESC LIMIT 1""", (iss["id"],))
    if stmt_cur and upd.get("reporting_currency") and upd["reporting_currency"] != stmt_cur:
        upd.pop("reporting_currency")
    if stmt_cur and cur.get("reporting_currency") != stmt_cur and not upd.get("reporting_currency"):
        upd["reporting_currency"] = stmt_cur
    MONTHS_EN = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
    fy_end = (prof.get("fiscal_year") or "").split("-")[-1].strip().lower()
    if fy_end in MONTHS_EN and cur.get("fye_month") != MONTHS_EN.index(fy_end) + 1:
        upd["fye_month"] = MONTHS_EN.index(fy_end) + 1   # 'July - June' -> 6: drives annual vs interim periods
    con = db.conn()
    with db.write_lock():
        for k, v in upd.items():
            con.execute(f"UPDATE issuer SET {k}=?, updated_at=? WHERE id=?", (v, now_iso(), iss["id"]))
            if k == "description":
                con.execute("UPDATE issuer SET description_source_id=? WHERE id=?", (sid, iss["id"]))
            run.change("profile", k, "changed" if cur.get(k) else "added", (cur.get(k) or "")[:80] if isinstance(cur.get(k), str) else cur.get(k), str(v)[:120], prof["url"])
        con.execute("UPDATE issuer SET profile_checked_at=?, profile_changed_at=COALESCE(?, profile_changed_at) WHERE id=?", (now_iso(), now_iso() if upd else None, iss["id"]))
        # executives from the provider (as-of the provider's update date)
        for ex in prof.get("executives", []):
            _upsert_person(con, iss["id"], ex["person"], ex["role"], None, None, None, sid, prof["url"], "S&P Global Market Intelligence via stockanalysis.com", prof.get("as_of"), run)
        con.commit()
    run.end(seq, "ok" if upd else "unchanged", (f"Updated: {', '.join(upd)}" if upd else "Profile checked - unchanged")
            + (f"; {len(prof.get('executives', []))} executives listed (as of {prof.get('as_of')})" if prof.get("page") != "quote overview" else f"; {prof.get('note')} - no executives listed there"), url=prof["url"])
    # logo
    if not cur.get("logo") and (upd.get("website") or cur.get("website")):
        try:
            lg = providers.get("website").logo(upd.get("website") or cur.get("website"))
            if lg:
                with db.write_lock():
                    con.execute("UPDATE issuer SET logo=?, logo_mime=?, logo_source=? WHERE id=?", (lg["content"], lg["mime"], lg["url"], iss["id"]))
                    con.commit()
                run.change("profile", "logo", "added", None, lg["url"], lg["url"])
        except Exception:
            pass
    fresh(iss["id"], "company", True, bool(upd), "changed" if upd else "checked, no change")
    return prof


def _upsert_person(con, iid, person, role, since, bio, bio_url, sid, url, label, as_of, run, until=None, current=1):
    t = now_iso()
    cur = con.execute("SELECT * FROM person_role WHERE issuer_id=? AND lower(person)=lower(?) AND role=?", (iid, person, role)).fetchone()
    if cur:
        sets = {"last_confirmed": t}
        if bio and bio != cur["bio"]:
            sets["bio"] = bio
            sets["bio_source_url"] = bio_url
        if since and since != cur["since"]:
            sets["since"] = since
        if until and until != cur["until"]:
            sets["until"] = until
            sets["current"] = current
        if as_of:
            sets["as_of"] = as_of
        con.execute("UPDATE person_role SET " + ", ".join(f"{k}=?" for k in sets) + " WHERE id=?", (*sets.values(), cur["id"]))
        changed = any(k in sets for k in ("bio", "since", "until"))
        run.change("leadership", f"{person} - {role}", "changed" if changed else "unchanged", None, None, url)
    else:
        con.execute("""INSERT INTO person_role(issuer_id,person,role,since,until,bio,bio_source_url,source_id,source_url,source_label,as_of,first_seen,last_confirmed,current)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (iid, person, role, since, until, bio, bio_url, sid, url, label, as_of, t, t, current))
        run.change("leadership", f"{person} - {role}", "added", None, None, url)


def store_governance(run, iss, seq):
    """Run governance discovery and store what it found with evidence and dates. Returns (message, people, holders)."""
    from . import governance
    iss = db.row("SELECT * FROM issuer WHERE id=?", (iss["id"],))   # the profile step may have just saved the website
    res = governance.discover(iss, lambda m: run.detail(seq, m))
    con = db.conn()
    people = holders = 0
    t = now_iso()
    with db.write_lock():
        for p in res.get("people", []):
            sid = db.add_source("issuer-website" if "issuer page" in p["evidence_kind"] else "annual-report" if "annual report" in p["evidence_kind"] else "press",
                                "leadership", p["url"], f"{p['evidence_kind']}: {p['line'][:120]}", con=con)
            _upsert_person(con, iss["id"], p["person"], p["role"], p.get("since"), None, None, sid, p["url"],
                           p["evidence_kind"] + (f"; dated by {p['since_evidence']}" if p.get("since_evidence") else ""), p.get("evidence_date"), run,
                           current=p.get("current", 1))
            people += 1
        for h in res.get("holders", []):
            sid = db.add_source("issuer-website" if res.get("holders_source") == "issuer page" else "annual-report", "ownership", h["url"], f"Shareholder structure: {h['line']}", con=con)
            cur = con.execute("SELECT id FROM ownership WHERE issuer_id=? AND holder=? AND COALESCE(as_of,'')=COALESCE(?,'')", (iss["id"], h["holder"], res.get("holders_as_of"))).fetchone()
            if cur:
                con.execute("UPDATE ownership SET last_confirmed=?, pct=? WHERE id=?", (t, h["pct"], cur[0]))
                run.change("ownership", h["holder"], "unchanged", None, h["pct"], h["url"])
            else:
                con.execute("""INSERT INTO ownership(issuer_id,holder,holder_type,pct,as_of,is_controlling,note,source_id,source_url,first_seen,last_confirmed) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                            (iss["id"], h["holder"], h.get("type"), h["pct"], res.get("holders_as_of"), 1 if h["pct"] >= 50 else 0,
                             f"{res.get('holders_source')}{' page ' + str(h['page']) if h.get('page') else ''}: {h['line']}", sid, h["url"], t, t))
                run.change("ownership", h["holder"], "added", None, h["pct"], h["url"])
            holders += 1
        con.commit()
    where = f"{len(res.get('pages_searched', []))} issuer pages" + (", the latest annual report" if res.get("annual_report") else "") + (f", press search '{res.get('press_term')}'" if res.get("press_term") else "")
    reused = " (search from " + res["at"][:10] + " reused)" if res.get("reused") else ""
    msg = (f"Leadership: {people} people with role and evidence" if people else "Leadership: No usable source found in this search") +           (f"; ownership: {holders} holders" + (f" as of {res['holders_as_of']}" if res.get("holders_as_of") else " (no effective date printed)") if holders else "; ownership: No usable source found in this search") +           f". Searched {where}{reused}."
    fresh(iss["id"], "leadership", bool(people) or bool(db.scalar("SELECT COUNT(*) FROM person_role WHERE issuer_id=?", (iss["id"],))), bool(people),
          "checked" if people else "checked, no usable source found", None)
    fresh(iss["id"], "ownership", bool(holders), bool(holders), "checked" if holders else "checked, no usable source found", None)
    return msg, people, holders


def stage_leadership(run, iss):
    seq = run.seq("leadership")
    if seq is None:
        return
    run.begin(seq)
    reg = providers.issuer_pages.registry().get(iss["id"])
    p = providers.get("issuer-pages")
    if not reg:
        # no hand-registered page: discover governance pages, the annual report and dated appointment announcements
        msg, found_people, found_holders = store_governance(run, iss, seq)
        n = db.scalar("SELECT COUNT(*) FROM person_role WHERE issuer_id=?", (iss["id"],))
        run.end(seq, "ok" if found_people or found_holders else "unchanged" if n else "failed", msg)
        return
    ok = 0
    fails = []
    con = db.conn()
    for ent in reg.get("people", []):
        try:
            r = p.person(ent)
            sid = src("issuer-pages", "leadership", r["url"], f"Official biography: {ent['person']}", r["raw"], r["hash"])
            with db.write_lock():
                _upsert_person(con, iss["id"], ent["person"], ent["role"], r["since"], r["bio"], r["url"], sid,
                               (r["since_evidence"] or {}).get("url") or r["url"], ent.get("sinceLabel") or "Issuer website", now_iso()[:10], run)
                con.commit()
            ok += 1
        except Exception as e:
            fails.append(f"{ent['person']}: {e}")
    for ent in reg.get("formerPeople", []):
        try:
            r = p.holder({"url": ent["url"], "quote": ent["quote"]})
            if r["verified"]:
                sid = src("issuer-pages", "leadership", ent["url"], f"Leadership change: {ent['person']}", r["raw"], r["hash"])
                with db.write_lock():
                    _upsert_person(con, iss["id"], ent["person"], ent["role"], None, None, None, sid, ent["url"], "Issuer press release", None, run, until=ent.get("until"), current=0)
                    con.commit()
        except Exception as e:
            fails.append(f"{ent['person']}: {e}")
    holders_ok = 0
    for h in reg.get("holders", []):
        try:
            r = p.holder(h)
            if r["verified"]:
                sid = src("issuer-pages", "ownership", h["url"], f"Ownership statement: {h['holder']}", r["raw"], r["hash"])
                t = now_iso()
                with db.write_lock():
                    cur = con.execute("SELECT id FROM ownership WHERE issuer_id=? AND holder=? AND as_of=?", (iss["id"], h["holder"], h.get("asOf"))).fetchone()
                    if cur:
                        con.execute("UPDATE ownership SET last_confirmed=? WHERE id=?", (t, cur[0]))
                        run.change("ownership", h["holder"], "unchanged", None, h.get("pct"), h["url"])
                    else:
                        con.execute("""INSERT INTO ownership(issuer_id,holder,holder_type,pct,as_of,is_controlling,note,source_id,source_url,first_seen,last_confirmed) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                                    (iss["id"], h["holder"], h.get("type"), h.get("pct"), h.get("asOf"), 1 if h.get("controlling") else 0, h.get("quote"), sid, h["url"], t, t))
                        run.change("ownership", h["holder"], "added", None, h.get("pct"), h["url"])
                    con.commit()
                holders_ok += 1
            else:
                fails.append(f"{h['holder']}: statement not found on page")
        except Exception as e:
            fails.append(f"{h['holder']}: {e}")
    st = "ok" if ok and not fails else ("failed" if not ok else "ok")
    gmsg = ""
    if not reg.get("holders"):
        gmsg, _, _ = store_governance(run, iss, seq)   # registered biographies cover people; discovery adds ownership
        gmsg = " " + gmsg
    run.end(seq, st, f"{ok} official biographies verified" + (f"; {holders_ok} ownership statements verified" if reg.get("holders") else "") + (f"; problems: {'; '.join(fails)}" if fails else "") + gmsg)
    fresh(iss["id"], "company", ok > 0, any(c[2] in ("added", "changed") for c in run.changes if c[0] in ("leadership", "ownership")), "checked")


# ----------------------------------------------------------------------------- summary
def summarize(run, iss):
    rows = db.rows("SELECT domain, change, COUNT(*) n FROM run_change WHERE run_id=? GROUP BY domain, change", (run.id,))
    pend = {}
    for c in run.changes:
        pend.setdefault((c[0], c[2]), 0)
        pend[(c[0], c[2])] += 1
    agg = {}
    for r in rows:
        agg[(r["domain"], r["change"])] = agg.get((r["domain"], r["change"]), 0) + r["n"]
    for k, v in pend.items():
        agg[k] = agg.get(k, 0) + v
    steps = {(s["stage"], s["provider"]): s for s in db.rows("SELECT * FROM run_step WHERE run_id=?", (run.id,))}

    def st(stage):
        return [s for (sg, _), s in steps.items() if sg == stage]

    parts = []
    dv = run.outcome.get("discovery")
    if dv is not None:
        ds = st("discover")
        if ds and ds[0]["status"] == "failed":
            parts.append("Reporting source not found (" + (ds[0]["detail"] or "")[:160] + ")")
        else:
            parts.append({"saved": "Reused the saved reporting source", "registered": "Read the registered investor-relations source"}.get(dv.get("source"), "Discovered the issuer's investor-relations source") + f"; located {dv.get('located', 0)} financial documents")
            for m in dv.get("msgs", []):
                parts.append(m)
    q = st("quote")
    if any(s["status"] == "ok" for s in q):
        parts.append("Quote updated")
    elif any(s["status"] == "unchanged" for s in q):
        parts.append("Quote checked - same observation already stored")
    elif q:
        parts.append("Quote check failed (last stored price kept)")
    h = st("history")
    nb = sum(json.loads(s["counts"] or "{}").get("added", 0) for s in h)
    if nb:
        parts.append(f"{nb:,} new daily price bars")
    elif any(s["status"] in ("ok", "unchanged") for s in h):
        parts.append("price history unchanged")
    fl = agg.get(("filing", "added"), 0)
    if fl:
        parts.append(f"{fl} new filing{'s' if fl != 1 else ''} found")
    fig = run.outcome.get("figures")
    fs = st("figures")
    if fig:
        bits = []
        if fig["added"]:
            bits.append(f"{fig['added']} financial figures added")
        if fig["changed"]:
            bits.append(f"{fig['changed']} changed")
        if not fig["added"] and not fig["changed"]:
            bits.append(f"financial figures checked - {fig['unchanged']} unchanged")
        parts.append(", ".join(bits))
    elif fs and all(s["status"] in ("failed",) for s in fs):
        parts.append("financials check failed (saved statements kept)")
    elif fs and all(s["status"] == "skipped" for s in fs):
        parts.append("no repeatable financial-statement source for this issuer yet")
    val = run.outcome.get("validation") or {}
    if val.get("conflict"):
        parts.append(f"{val['conflict']} conflicting figures kept for review")
    if val.get("restated"):
        parts.append(f"{val['restated']} restatements recognised")
    pr = st("profile")
    if pr:
        s = pr[0]
        parts.append("profile updated" if s["status"] == "ok" else "profile checked - unchanged" if s["status"] == "unchanged" else "profile check failed")
    ld = st("leadership")
    if ld:
        s = ld[0]
        la = agg.get(("leadership", "added"), 0) + agg.get(("leadership", "changed"), 0)
        if s["status"] == "ok":
            parts.append("leadership checked - " + (f"{la} updates" if la else "unchanged"))
        elif s["status"] == "failed":
            parts.append("leadership check failed")
    rs = st("research")
    if rs and rs[0]["detail"]:
        parts.append("research - " + rs[0]["detail"].split(". Results observations")[0])
    parts += run.notes
    ol = [s for s in db.rows("SELECT * FROM run_step WHERE run_id=? AND stage LIKE 'listing-%'", (run.id,))]
    if ol:
        okl = sum(1 for s in ol if s["status"] in ("ok", "unchanged"))
        parts.append(f"other listings: {okl} of {len(ol)} price checks succeeded")
    failed = [s for s in steps.values() if s["status"] == "failed" and not s["stage"].startswith("listing-") and s["stage"] != "quote" or (s["stage"] == "quote" and s["status"] == "failed" and not any(x["status"] in ("ok", "unchanged") for x in q))]
    okc = [s for s in steps.values() if s["status"] in ("ok", "unchanged")]
    status = "done" if not failed else ("partial" if okc else "failed")
    text = "; ".join(parts) + "."
    text = text[0].upper() + text[1:]
    return status, text, {"changes": {f"{k[0]}:{k[1]}": v for k, v in agg.items()}, "failed": [f"{s['label']}: {s['detail']}" for s in failed]}


# ----------------------------------------------------------------------------- entry point
def scope_label(rng):
    return f"reports {rng[0]}-{rng[1]}" if rng else "latest reports"


def plan_for(iss, lst, rng=None):
    """rng: None = latest annual + interim statements; (from_year, to_year) = every annual and interim period in that range."""
    market = iss["market"]
    from . import registered
    # prices are not part of financial extraction: the price service (app/prices.py) refreshes them on its own schedule
    plan = [("resolve", "exchange-roster", "Resolve issuer, listing, ticker and currency", None)]
    if market == "US":
        plan.append(("filings", "sec", "Find disclosures · SEC EDGAR filing index", "https://www.sec.gov/edgar"))
        plan.append(("figures", "sec", "Extract figures · SEC XBRL company facts", "https://data.sec.gov/api/xbrl/companyfacts/"))
    else:
        info = providers.get("disclosures").source_for(iss["id"], lst["exchange_code"] if lst else "")
        reg_eg = market == "EG" and registered.registration(iss["id"])
        what = "every annual and interim period " + f"{rng[0]}-{rng[1]}" if rng else "latest annual and interim statements"
        if reg_eg:
            # registered investor-relations page, read in Python with the registration's own rules (no PowerShell engine)
            plan.append(("profile", "stockanalysis", "Company profile & website · S&P Global Market Intelligence (via stockanalysis.com)", "https://stockanalysis.com"))
            plan.append(("discover", "registered", f"Read registered investor-relations page · {info['kind']}", info.get("url")))
            plan.append(("filings", "discovery", f"Locate {what} · registered document sets, consolidated preferred", None))
            plan.append(("figures", "discovery", f"Extract statements ({scope_label(rng)}) · unchanged documents skipped, OCR reused, column periods and totals verified", None))
        elif info:
            plan.append(("filings", "disclosures", f"Find disclosures · {info['kind']}", info.get("url")))
            plan.append(("figures", "disclosures", "Read registered source · older disclosure engine (locates documents)", info.get("url")))
            plan.append(("figures", "statements", "Extract statements · current extractor: text layer, OCR where scanned, column periods and statement totals verified", info.get("url")))
        elif market == "EG":
            # no configured source: profile first (it supplies the ISIN-verified website), then discovery
            plan.append(("profile", "stockanalysis", "Company profile & website · S&P Global Market Intelligence (via stockanalysis.com)", "https://stockanalysis.com"))
            plan.append(("discover", "discovery", "Discover reporting source · saved source first, else the issuer website and investor pages (Arabic/English)", None))
            plan.append(("filings", "discovery", f"Locate {what} · consolidated vs standalone, audited vs reviewed", None))
            plan.append(("figures", "discovery", f"Extract statements ({scope_label(rng)}) · text layer, OCR only where scanned, column headings verified", None))
        else:
            plan.append(("figures", None, "Financial statements · no repeatable disclosure source registered for this issuer", None))
    plan.append(("validate", None, "Validate · statement relationships, period, scale, currency, basis, restatements", None))
    if not any(x[0] == "profile" for x in plan):
        plan.append(("profile", "stockanalysis", "Company profile & executives · S&P Global Market Intelligence (via stockanalysis.com)", "https://stockanalysis.com"))
    plan.append(("leadership", "issuer-pages", "Leadership & ownership · issuer governance pages, annual report, dated appointment announcements", None))
    if market == "EG":
        plan.append(("research", "research", "Research trusted sources · data-provider financials & statistics, Arabic/English financial press (articles opened, sentences kept)", None))
    plan.append(("save", None, "Save & summarise changes", None))
    return plan


def active_run(issuer_id):
    """The run currently processing this issuer, if any (company page, retry or a market job)."""
    with _active_lock:
        rid = _active.get(issuer_id)
    if rid and db.scalar("SELECT status FROM extraction_run WHERE id=?", (rid,)) in ("running", "queued"):
        return rid
    return None


def create_company_run(issuer_id, rng=None, job_id=None):
    """Register a run for this issuer. Returns (run, True), or (existing_run_id, False) when the issuer is already
    being processed - one issuer is never extracted by two runs at once."""
    db.guard_extraction()
    with _active_lock:
        rid = _active.get(issuer_id)
        if rid:
            r = db.row("SELECT status FROM extraction_run WHERE id=?", (rid,))
            if r and r["status"] in ("running", "queued"):
                return rid, False
        iss = db.row("SELECT * FROM issuer WHERE id=?", (issuer_id,))
        if not iss:
            raise KeyError(issuer_id)
        lst = primary_listing(issuer_id)
        run = Run(issuer_id, "company" if not rng else f"company:{rng[0]}-{rng[1]}", plan_for(iss, lst, rng))
        run.range = rng
        run.job_id = job_id
        if job_id:
            con = db.conn()
            with db.write_lock():
                con.execute("UPDATE extraction_run SET job_id=? WHERE id=?", (job_id, run.id))
                con.commit()
        _active[issuer_id] = run.id
    return run, True


def start_company_run(issuer_id, rng=None):
    run, new = create_company_run(issuer_id, rng)
    if not new:
        return run, False
    t = threading.Thread(target=_execute, args=(run, issuer_id), daemon=True, name=f"run-{run.id}")
    t.start()
    return run.id, True


class Paused(Exception):
    """Raised between stages when a market job asks the run to stop at a safe checkpoint."""


def _checkpoint(run, done):
    reason = run.stop_check() if run.stop_check else None
    if reason:
        raise Paused(f"{reason} after {done}")


def other_listings(run, iss, lst):
    """An issuer's other listings (dual classes, cross-listings): financials are shared, prices are per listing."""
    if not lst:
        return []
    out = db.rows("SELECT * FROM listing WHERE issuer_id=? AND id<>? AND ticker IS NOT NULL ORDER BY id", (iss["id"], lst["id"]))
    if run.listing_exchange:
        out = [l for l in out if l["exchange_code"] == run.listing_exchange]
    return out


def stage_other_listings(run, iss, lst):
    for ol in other_listings(run, iss, lst):
        mk = ol["exchange_code"].split("-")[0]
        tag = f"{ol['ticker']} ({ol['exchange_code'].split('-', 1)[1]})"
        qs = {p.id: run.add_step("listing-quote", p.id, f"Other listing {tag} · latest quote · {p.name}", p.homepage) for p in providers.for_capability("quote", mk)}
        hs = {p.id: run.add_step("listing-history", p.id, f"Other listing {tag} · daily history · {p.name}", p.homepage) for p in providers.for_capability("history", mk)}
        try:
            stage_quotes(run, iss, ol, qs, mk, primary=False)
            stage_history(run, iss, ol, hs, mk)
        except Exception as e:
            for s in list(qs.values()) + list(hs.values()):
                run.end(s, "failed", f"{type(e).__name__}: {str(e)[:200]}")


def _execute(run, issuer_id):
    try:
        iss = db.row("SELECT * FROM issuer WHERE id=?", (issuer_id,))
        lst = primary_listing(issuer_id)
        lst = stage_resolve(run, iss, lst)
        run.flush_changes()
        _checkpoint(run, "identity")
        profiled = False
        if iss["market"] == "US":
            stage_sec(run, iss)
        elif run.seq("filings", "disclosures") is not None:
            stage_engine(run, iss, lst)
            run.flush_changes()
            if run.seq("figures", "statements") is not None:
                from . import autoextract
                try:
                    run.outcome["discovery"] = autoextract.extract_located(run, db.row("SELECT * FROM issuer WHERE id=?", (issuer_id,)), run.seq("figures", "statements"))
                except Exception as e:
                    traceback.print_exc()
                    run.end(run.seq("figures", "statements"), "failed", f"Statement extraction failed: {str(e)[:200]} - saved figures kept")
        elif run.seq("discover") is not None:
            if lst and lst.get("ticker"):
                stage_profile(run, iss, lst)
            else:
                s = run.seq("profile")
                run.begin(s)
                run.end(s, "skipped", "No resolved ticker - website taken from saved data if available")
            profiled = True
            from . import autoextract
            iss2 = db.row("SELECT * FROM issuer WHERE id=?", (issuer_id,))
            run.outcome["discovery"] = autoextract.run_discovery(run, iss2, lst, run.seq("discover"), run.seq("filings"), run.seq("figures"), getattr(run, "range", None))
        else:
            s = run.seq("figures")
            run.begin(s)
            run.end(s, "skipped", "No exchange disclosure adapter or registered investor-relations source for this issuer. Register its IR page in config/issuer-sources.json to enable statement extraction.")
        run.flush_changes()
        stage_validate(run, iss)
        _checkpoint(run, "financial statements")
        if profiled:
            pass
        elif lst and lst.get("ticker"):
            stage_profile(run, iss, lst)
        else:
            s = run.seq("profile")
            run.begin(s)
            run.end(s, "skipped", "No resolved ticker")
        _checkpoint(run, "company profile")
        stage_leadership(run, iss)
        _checkpoint(run, "leadership")
        if run.seq("research") is not None:
            from . import research
            try:
                research.run_research(run, db.row("SELECT * FROM issuer WHERE id=?", (issuer_id,)), lst, run.seq("research"))
            except Exception as e:
                run.end(run.seq("research"), "failed", f"Research failed: {str(e)[:200]} - saved data kept")
            run.flush_changes()
        s = run.seq("save")
        run.begin(s)
        run.flush_changes()
        status, text, summary = summarize(run, iss)
        run.end(s, "ok", text)
        run.finish(status, text, summary)
        _prices_after(issuer_id)
    except Paused as e:
        run.flush_changes()
        con = db.conn()
        with db.write_lock():
            con.execute("UPDATE run_step SET detail='Not started: ' || ? WHERE run_id=? AND status='pending'", (str(e), run.id))
            con.commit()
        run.finish("paused", f"Stopped at a safe checkpoint: {e}. Completed stages are saved; the remaining stages run when the job resumes.", {"paused": str(e)})
    except Exception as e:
        traceback.print_exc()
        run.finish("failed", f"Run aborted: {e}", {"error": traceback.format_exc()[-2000:]})
    finally:
        with _active_lock:
            if _active.get(issuer_id) == run.id:
                _active.pop(issuer_id, None)


def _prices_after(issuer_id):
    """After financial extraction (a ticker may have been resolved): ask the price service to refresh this issuer's
    listings in the background. Never part of the run's status, never blocks it."""
    try:
        from . import prices
        ids = [r["id"] for r in db.rows("SELECT id FROM listing WHERE issuer_id=? AND ticker IS NOT NULL", (issuer_id,))]
        if ids:
            prices.refresh_listings(ids, "after-extraction")
    except Exception:
        traceback.print_exc()


def recover_stale_runs():
    """Runs left 'running' by a previous process are marked interrupted at startup."""
    con = db.conn()
    with db.write_lock():
        con.execute("UPDATE run_step SET status='skipped', detail=COALESCE(detail,'') || ' (interrupted: application restarted)' WHERE status IN ('running','pending') AND run_id IN (SELECT id FROM extraction_run WHERE status IN ('running','queued'))")
        con.execute("UPDATE extraction_run SET status='failed', finished_at=?, summary_text='Interrupted: the application was closed while this run was in progress. Saved data from completed stages is kept.' WHERE status IN ('running','queued')", (now_iso(),))
        con.commit()


def start_retry_run(filing_id):
    """'Retry extraction' for one saved filing: reuse the saved PDF and cached OCR with the current extractor."""
    from . import autoextract
    db.guard_extraction()
    f = db.row("SELECT * FROM filing WHERE id=?", (filing_id,))
    if not f:
        raise KeyError(filing_id)
    iid = f["issuer_id"]
    with _active_lock:
        rid = _active.get(iid)
        if rid and db.scalar("SELECT status FROM extraction_run WHERE id=?", (rid,)) == "running":
            return rid, False
        plan = [("figures", "retry", f"Retry extraction · {f['title']} (saved document, cached OCR, extractor v{autoextract.EXTRACTOR_VERSION})", f["url"]),
                ("validate", None, "Validate · statement relationships, period, scale, currency, basis, restatements", None),
                ("save", None, "Save & summarise changes", None)]
        run = Run(iid, "retry", plan)
        _active[iid] = run.id

    def go():
        try:
            iss = db.row("SELECT * FROM issuer WHERE id=?", (iid,))
            msg = autoextract.retry_filing(run, iss, dict(f), 0)
            run.flush_changes()
            stage_validate(run, iss)
            s = run.seq("save")
            run.begin(s)
            run.flush_changes()
            corr = db.rows("SELECT action, metric, period_end, old_value, new_value FROM fact_correction WHERE run_id=?", (run.id,))
            text = (msg or "Retry failed") + (f" Corrections: " + "; ".join(f"{c['metric']} {c['period_end']} {c['action']} ({c['old_value']:,.0f} → {'—' if c['new_value'] is None else format(c['new_value'], ',.0f')})" for c in corr) + "." if corr else "")
            run.end(s, "ok", text)
            st = db.row("SELECT status FROM run_step WHERE run_id=? AND seq=0", (run.id,))["status"]
            run.finish("done" if st in ("ok", "unchanged") else "failed", text, {})
        except Exception as e:
            traceback.print_exc()
            run.finish("failed", f"Retry aborted: {e}", {"error": traceback.format_exc()[-1500:]})
        finally:
            with _active_lock:
                if _active.get(iid) == run.id:
                    _active.pop(iid, None)
    threading.Thread(target=go, daemon=True).start()
    return run.id, True
