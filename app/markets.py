"""Market-level refresh: index levels & history, dated index membership, news feeds."""
import json
import re
import threading
from datetime import datetime, timezone

from . import db, providers
from .db import now_iso
from .extract import Run, name_score, src
from .providers import egx_notices, feeds as feedmod

_active = {}
_lock = threading.Lock()
MUBASHER_PAGES = {"EG": ["EGX"], "SA": ["TDWL"], "AE": ["DFM"], "US": []}

ALIASES = {  # notice spelling -> roster spelling, only where they differ beyond normalisation (checked by hand)
    "qala for financial investments": "QALAA For Financial Investments",
}


def _ts(d):
    return d + "T00:00:00Z" if len(d) == 10 else d


def refresh_indices_mubasher(run, market):
    p = providers.get("mubasher")
    idx = {json.loads(r["symbols"] or "{}").get("mubasher"): r["id"] for r in db.rows("SELECT id, symbols FROM stock_index WHERE market=?", (market,))}
    for slug in MUBASHER_PAGES.get(market, []):
        seq = run.seq("index-level", f"mubasher:{slug}")
        run.begin(seq)
        try:
            d = p.market(slug)
        except Exception as e:
            run.end(seq, "failed", f"{e} - last stored levels kept")
            continue
        sid = src("mubasher", "index-level", d["url"], f"Mubasher market page {slug}", d["raw"], d["hash"])
        added = same = 0
        con = db.conn()
        t = now_iso()
        with db.write_lock():
            for ix in d["indices"]:
                iid = idx.get(ix.get("code"))
                if not iid or ix.get("value") is None:
                    continue
                obs = _ts(ix["priceDate"])
                cur = con.execute("INSERT OR IGNORE INTO index_quote(index_id,value,prev_close,change,change_pct,obs_time,obs_kind,provider,source_id,retrieved_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                                  (iid, ix["value"], ix.get("previousClose"), ix.get("change"), ix.get("changePercentage"), obs, "level on price date (time not published)", "mubasher", sid, t))
                if cur.rowcount:
                    added += 1
                    run.change("index", ix["code"], "added", None, ix["value"], d["url"])
                else:
                    same += 1
                con.execute("INSERT OR IGNORE INTO index_level(index_id,d,close,provider,source_id,first_seen) VALUES(?,?,?,?,?,?)", (iid, ix["priceDate"][:10], ix["value"], "mubasher", sid, t))
            for code, bars in d["candles"].items():
                iid = idx.get(code)
                if not iid:
                    continue
                for b in bars:
                    con.execute("INSERT OR IGNORE INTO index_level(index_id,d,open,high,low,close,provider,source_id,first_seen) VALUES(?,?,?,?,?,?,?,?,?)", (iid, b["d"], b["o"], b["h"], b["l"], b["c"], "mubasher", sid, t))
            nn = 0
            for n in d["news"] + d["announcements"]:
                kind = "announcement" if n in d["announcements"] else "news"
                tk, uk = feedmod.dedupe_key(n["title"], n["url"] if kind == "news" else n["url"] + "#" + str(n.get("id")))
                issuer = None
                if n.get("symbol"):
                    r = con.execute("SELECT issuer_id FROM listing WHERE ticker=? AND exchange_code LIKE ?", (n["symbol"], market + "-%")).fetchone()
                    issuer = r[0] if r else None
                pub = n.get("published_at")
                if isinstance(pub, (int, float)):
                    pub = datetime.fromtimestamp(pub / 1000, timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
                elif pub and len(pub) == 19:
                    pub = pub.replace(" ", "T") + {"EG": "+02:00", "SA": "+03:00", "AE": "+04:00"}.get(market, "Z")
                cur = con.execute("INSERT OR IGNORE INTO news_item(dedupe_key,feed_id,publisher,kind,market,issuer_id,title,url,published_at,retrieved_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                                  (tk, f"mubasher-{slug}", "Mubasher" + (" (exchange announcement)" if kind == "announcement" else ""), kind, market, issuer, n["title"], n["url"], pub, t))
                nn += cur.rowcount
            con.commit()
        run.end(seq, "ok" if added else "unchanged", f"{len(d['indices'])} indices on page; {added} new level observations, {same} already stored; {sum(len(v) for v in d['candles'].values())} daily candles; {nn} new headlines", {"added": added, "unchanged": same}, url=d["url"])


def refresh_indices_yahoo(run, market):
    p = providers.get("yahoo")
    for r in db.rows("SELECT * FROM stock_index WHERE market=? ORDER BY sort", (market,)):
        sym = json.loads(r["symbols"] or "{}").get("yahoo")
        if not sym:
            continue
        seq = run.seq("index-history", f"yahoo:{r['id']}")
        run.begin(seq)
        try:
            d = p.chart(sym, rng="10y")
        except Exception as e:
            run.end(seq, "failed", f"{e} - stored history kept")
            continue
        sid = src("yahoo", "index-history", d["url"], f"Yahoo Finance {sym} daily history", d["raw"], d["hash"])
        t = now_iso()
        con = db.conn()
        added = 0
        with db.write_lock():
            for b in d["bars"]:
                cur = con.execute("INSERT OR IGNORE INTO index_level(index_id,d,open,high,low,close,provider,source_id,first_seen) VALUES(?,?,?,?,?,?,?,?,?)", (r["id"], b["d"], b["o"], b["h"], b["l"], b["c"], "yahoo", sid, t))
                added += cur.rowcount
            if d["price"] is not None and d["obs_time"]:
                chg = d["price"] - d["prev_close"] if d["prev_close"] else None
                con.execute("INSERT OR IGNORE INTO index_quote(index_id,value,prev_close,change,change_pct,obs_time,obs_kind,provider,source_id,retrieved_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (r["id"], d["price"], d["prev_close"], chg, (chg / d["prev_close"] * 100) if chg is not None else None, d["obs_time"], "last regular-market observation", "yahoo", sid, t))
            con.commit()
        bars = d["bars"]
        run.end(seq, "ok" if added else "unchanged", f"{len(bars)} daily levels {bars[0]['d'] if bars else ''} → {bars[-1]['d'] if bars else ''}; {added} new; latest {d['price']:,.2f} at {d['obs_time']}", {"added": added}, url=d["url"])


def match_listing(name, market="EG"):
    key = " ".join(name.lower().split())
    target = ALIASES.get(key, name)
    best = (0, None)
    for l in _roster(market):
        if "preferred" in l["name"].lower() and "preferred" not in name.lower():
            continue  # index constituents are ordinary shares
        s = name_score(target, l["name"])
        if s > best[0]:
            best = (s, l)
    if best[0] >= 0.75:
        return best[1]["id"], f"name match ({best[0]:.2f}) to exchange roster '{best[1]['name']}'"
    return None, f"no confident roster match (best {best[0]:.2f}{' ' + best[1]['name'] if best[1] else ''})"


_roster_cache = {}


def _roster(market):
    if market not in _roster_cache:
        _roster_cache[market] = db.rows("SELECT id, name FROM listing WHERE exchange_code LIKE ? AND is_primary=1", (market + "-%",))
    return _roster_cache[market]


def rematch_all(market="EG"):
    """Re-run listing matching for every stored membership event (after matcher or roster changes)."""
    con = db.conn()
    n = 0
    with db.write_lock():
        for e in db.rows("SELECT e.id, e.name_in_source FROM membership_event e JOIN stock_index s ON s.id=e.index_id WHERE s.market=? AND e.action<>'member'", (market,)):
            lid, how = match_listing(e["name_in_source"], market)
            con.execute("UPDATE membership_event SET listing_id=?, match_method=? WHERE id=?", (lid, how, e["id"]))
            n += 1
        con.commit()
    return n


def refresh_membership_egx(run):
    p = providers.get("egx-notices")
    keep = {"EGX30", "EGX70EWI", "EGX100EWI"}
    for n in egx_notices.notices():
        seq = run.seq("membership", f"egx:{n['id']}")
        run.begin(seq)
        try:
            d = p.fetch(n)
        except Exception as e:
            run.end(seq, "failed", str(e)[:300])
            continue
        sid = src("egx-notices", "membership", n["url"], n["title"], d["raw"], d["hash"])
        con = db.conn()
        added = same = 0
        unmatched = []
        with db.write_lock():
            for sec, rows in d["sections"].items():
                if sec not in keep:
                    continue
                for r in rows:
                    lid, how = match_listing(r["name"])
                    if not lid:
                        unmatched.append(r["name"])
                    cur = con.execute("""INSERT OR IGNORE INTO membership_event(index_id,effective_date,announced_date,action,name_in_source,listing_id,match_method,source_id,document_url,document_label)
                                         VALUES(?,?,?,?,?,?,?,?,?,?)""", (sec, n["effective"], n.get("announced"), r["action"], r["name"], lid, how, sid, n["url"], n["title"]))
                    if cur.rowcount:
                        added += 1
                    else:
                        same += 1
                        con.execute("UPDATE membership_event SET listing_id=COALESCE(listing_id, ?), match_method=CASE WHEN listing_id IS NULL THEN ? ELSE match_method END WHERE index_id=? AND effective_date=? AND action=? AND name_in_source=?",
                                    (lid, how, sec, n["effective"], r["action"], r["name"]))
            con.commit()
        tot = {k: len(v) for k, v in d["sections"].items() if k in keep}
        run.end(seq, "ok" if added else "unchanged", f"Effective {n['effective']}: " + ", ".join(f"{k} {v} changes" for k, v in tot.items()) + f"; {added} new events, {same} already stored" + (f"; {len(unmatched)} names without a confident roster match" if unmatched else ""), {"added": added, "unchanged": same}, url=n["url"])


def refresh_membership_wiki(run):
    p = providers.get("wikipedia")
    seq = run.seq("membership", "wikipedia:SPX")
    run.begin(seq)
    try:
        d = p.constituents("SPX")
    except Exception as e:
        run.end(seq, "failed", str(e)[:300])
        return
    sid = src("wikipedia", "membership", d["url"], f"Wikipedia: List of S&P 500 companies (revision {d['revision']}, {d['as_of']})", d["raw"], d["hash"])
    asof = d["as_of"][:10]
    con = db.conn()
    added = matched = 0
    with db.write_lock():
        for r in d["rows"]:
            lid = None
            how = "no listing match"
            if r.get("cik"):
                l = con.execute("SELECT id FROM listing WHERE issuer_id=? AND (ticker=? OR ticker=?) ORDER BY is_primary DESC LIMIT 1", (f"US-{int(r['cik']):010d}", r["ticker"], r["ticker"].replace(".", "-"))).fetchone()
                if not l:
                    l = con.execute("SELECT id FROM listing WHERE issuer_id=? ORDER BY is_primary DESC LIMIT 1", (f"US-{int(r['cik']):010d}",)).fetchone()
                if l:
                    lid = l[0]
                    how = f"CIK {r['cik']} + ticker {r['ticker']}"
                    matched += 1
            cur = con.execute("""INSERT OR IGNORE INTO membership_event(index_id,effective_date,announced_date,action,name_in_source,listing_id,match_method,source_id,document_url,document_label,note)
                                 VALUES(?,?,?,?,?,?,?,?,?,?,?)""", ("SPX", asof, None, "member", f"{r['name']} ({r['ticker']})", lid, how, sid, d["url"], f"Wikipedia constituent table, revision {d['revision']}", f"Date added (per table): {r.get('added') or 'n/a'}"))
            added += cur.rowcount
        con.commit()
    run.end(seq, "ok" if added else "unchanged", f"{len(d['rows'])} constituents as of revision {d['as_of']}; {matched} matched by CIK; {added} new rows", {"added": added}, url=d["url"])


def refresh_news(run, market):
    p = providers.get("feeds")
    for f in feedmod.feeds():
        if f["market"] != market:
            continue
        seq = run.seq("news", f"feed:{f['id']}")
        run.begin(seq)
        try:
            d = p.fetch(f)
        except Exception as e:
            run.end(seq, "failed", str(e)[:200])
            continue
        rx = re.compile(f["filter"]) if f.get("filter") else None
        con = db.conn()
        t = now_iso()
        added = dup = 0
        with db.write_lock():
            for it in d["items"]:
                if rx and not rx.search(it["title"]):
                    continue
                tk, uk = feedmod.dedupe_key(it["title"], it["url"])
                if con.execute("SELECT 1 FROM news_item WHERE dedupe_key=? OR url=?", (tk, it["url"])).fetchone():
                    dup += 1
                    continue
                pub = it.get("publisher") if f.get("aggregator") and it.get("publisher") else f["publisher"]
                con.execute("INSERT INTO news_item(dedupe_key,feed_id,publisher,kind,market,title,url,published_at,retrieved_at) VALUES(?,?,?,?,?,?,?,?,?)",
                            (tk, f["id"], pub + (" (via Google News)" if f.get("aggregator") else ""), f["kind"], market, it["title"], it["url"], it.get("published_at"), t))
                added += 1
            con.commit()
        run.end(seq, "ok" if added else "unchanged", f"{len(d['items'])} items; {added} new, {dup} duplicates skipped", {"added": added, "unchanged": dup}, url=f["url"])


def plan_market(market):
    plan = []
    for slug in MUBASHER_PAGES.get(market, []):
        plan.append(("index-level", f"mubasher:{slug}", f"Index levels · Mubasher {slug} market page", f"https://english.mubasher.info/markets/{slug}"))
    for r in db.rows("SELECT * FROM stock_index WHERE market=? ORDER BY sort", (market,)):
        if json.loads(r["symbols"] or "{}").get("yahoo"):
            plan.append(("index-history", f"yahoo:{r['id']}", f"{r['short']} history · Yahoo Finance", "https://finance.yahoo.com"))
    if market == "EG":
        for n in egx_notices.notices():
            plan.append(("membership", f"egx:{n['id']}", f"Membership · {n['title']}", n["url"]))
    if market == "US":
        plan.append(("membership", "wikipedia:SPX", "Membership · S&P 500 constituent table (Wikipedia, secondary)", "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"))
    for f in feedmod.feeds():
        if f["market"] == market:
            plan.append(("news", f"feed:{f['id']}", f"News · {f['publisher']}", f["url"]))
    return plan


def start_market_run(market):
    db.guard_extraction()
    with _lock:
        rid = _active.get(market)
        if rid:
            r = db.row("SELECT status FROM extraction_run WHERE id=?", (rid,))
            if r and r["status"] == "running":
                return rid, False
        run = Run(None, f"market:{market}", plan_market(market))
        _active[market] = run.id
    threading.Thread(target=_exec_market, args=(run, market), daemon=True).start()
    return run.id, True


def _exec_market(run, market):
    try:
        refresh_indices_mubasher(run, market)
        refresh_indices_yahoo(run, market)
        if market == "EG":
            refresh_membership_egx(run)
        if market == "US":
            refresh_membership_wiki(run)
        refresh_news(run, market)
        steps = db.rows("SELECT status FROM run_step WHERE run_id=?", (run.id,))
        failed = sum(1 for s in steps if s["status"] == "failed")
        okn = sum(1 for s in steps if s["status"] in ("ok", "unchanged"))
        changed = sum(1 for s in steps if s["status"] == "ok")
        text = f"{okn} of {len(steps)} sources checked ({changed} with new data)" + (f"; {failed} failed - last stored data kept" if failed else "")
        run.finish("done" if not failed else "partial", text, {})
        db.kv_set(f"market_refreshed:{market}", now_iso())
    except Exception as e:
        import traceback
        traceback.print_exc()
        run.finish("failed", f"Aborted: {e}", {})
    finally:
        with _lock:
            _active.pop(market, None)


def membership(index_id):
    """Dated membership derived only from provider-published events (never from the directory)."""
    ev = db.rows("""SELECT e.*, l.issuer_id, l.ticker, l.name listing_name, i.name issuer_name, i.name_ar FROM membership_event e
                    LEFT JOIN listing l ON l.id=e.listing_id LEFT JOIN issuer i ON i.id=l.issuer_id WHERE e.index_id=? ORDER BY e.effective_date, e.id""", (index_id,))
    if not ev:
        return None
    docs = []
    seen = set()
    for e in ev:
        if e["document_url"] not in seen:
            seen.add(e["document_url"])
            docs.append({"url": e["document_url"], "label": e["document_label"], "effective": e["effective_date"], "announced": e["announced_date"]})
    state = {}
    for e in ev:
        k = e["listing_id"] or ("name:" + " ".join(sorted(set(re.sub(r"[^a-z0-9 ]", " ", e["name_in_source"].lower()).split()))))
        s = state.setdefault(k, {"history": []})
        s["history"].append({"date": e["effective_date"], "action": e["action"], "doc": e["document_label"], "url": e["document_url"], "note": e["note"]})
        s.update({"name": e["issuer_name"] or e["name_in_source"], "name_in_source": e["name_in_source"], "name_ar": e["name_ar"], "issuer_id": e["issuer_id"], "ticker": e["ticker"],
                  "listing_id": e["listing_id"], "match": e["match_method"], "last_action": e["action"], "last_date": e["effective_date"], "weight": e["weight"]})
    current = [s for s in state.values() if s["last_action"] in ("add", "member")]
    former = [s for s in state.values() if s["last_action"] == "remove"]
    snapshot = any(e["action"] == "member" for e in ev)
    return {"documents": docs, "current": sorted(current, key=lambda s: s["name"]), "former": sorted(former, key=lambda s: s["name"]),
            "kind": "snapshot" if snapshot else "events", "as_of": max(e["effective_date"] for e in ev), "first": min(e["effective_date"] for e in ev)}
