"""Trading activity: share volume, traded value and number of trades, and the daily bar history they rest on.

Three measures, never interchanged:
  volume     - number of shares traded (the provider's volume field)
  turnover   - traded value in money, with its currency (EGX: 'value', in the listing's trading currency)
  trades     - number of executed trades (EGX: 'trades')
A value the source does not give is stored as NULL (unknown); 0 is stored only when the source itself reports zero.
Traded value is never estimated as price x volume.

Session totals arrive as successive cumulative snapshots of the same session (the EGX market watch, Yahoo's
regularMarketVolume). Each snapshot is kept as its own observation; the latest one is the session's figure. They are
never added together. A snapshot taken at least FINAL_AFTER_CLOSE minutes after the close is 'final', any earlier one
'intraday' (a running total).

Daily bars (price_bar) keep each provider's own figures with their basis:
  'as traded'                    - official session figures (EGX market watch after the close)
  'split-adjusted at retrieval'  - provider histories (Yahoo, stockanalysis): prices and volumes are already adjusted
                                   for every split that had taken effect when the response was retrieved
To put a bar on the current share basis only the splits after both its date and its retrieval are applied (prices
divided, volumes multiplied by the split factor). Stored values are never rewritten for a split.

Selection rules when a later response covers a date already stored (store_bars):
  - a bar retrieved before its session had closed is 'provisional' and is replaced by a later response for that date
    (a later snapshot of the same session replaces, never adds to, the earlier one)
  - a final bar without volume gets the volume from a later response of the same provider ('volume filled')
  - a final bar whose later response differs is kept; the other values are logged as 'conflict kept'
Every change and every kept conflict is written to price_bar_revision with the old and new values.
"""
import json
from datetime import date, datetime, timedelta, timezone

from . import db, tradingcal
from .db import now_iso

AS_TRADED = "as traded"
ADJ_AT_RETRIEVAL = "split-adjusted at retrieval"
DEFAULT_BASIS = {"egx": AS_TRADED, "yahoo": ADJ_AT_RETRIEVAL, "stockanalysis": ADJ_AT_RETRIEVAL}
BAR_PRIORITY = {"egx": 0, "stockanalysis": 1, "yahoo": 2}      # official session record first, then the exchange-current provider
FINAL_AFTER_CLOSE = 30                # minutes after the scheduled close from which a session total counts as final
ADV_SESSIONS = 20
ADV_MIN = 10                          # fewer completed sessions with known volume than this: insufficient history
TOL = 0.005                           # relative difference below which two responses agree (rounding)
FIELDS = {"o": "open", "h": "high", "l": "low", "c": "close", "v": "volume", "t": "turnover", "n": "trades"}

# what each source publishes - used to explain an empty field instead of hiding it
SOURCE_FIELDS = {
    "egx": ("volume", "turnover", "trades"),
    "egx-market-watch": ("volume", "turnover", "trades"),
    "yahoo": ("volume",),
    "stockanalysis": ("volume",),
}
SOURCE_LABEL = {"egx": "EGX market watch (official)", "egx-market-watch": "EGX SMEs market watch (official)", "yahoo": "Yahoo Finance", "stockanalysis": "stockanalysis.com"}
MISSING_WHY = {
    "turnover": "{src} does not publish traded value for this listing; it is not estimated from price × volume.",
    "trades": "{src} does not publish the number of trades for this listing.",
    "volume": "{src} gave no share volume for this observation.",
}


def basis_of(provider, stored=None):
    return stored or DEFAULT_BASIS.get(provider, ADJ_AT_RETRIEVAL)


def split_factor(splits, d, basis=AS_TRADED, seen=None):
    """Factor that puts a figure dated d on the current share basis (prices / f, volumes * f). As traded: every split
    effective after d. Split-adjusted at retrieval: only splits after d that took effect after the retrieval date."""
    floor = max(d, seen[:10]) if basis != AS_TRADED and seen else d
    f = 1.0
    for sp in splits:
        if sp["d"] > floor and sp.get("value"):
            f *= sp["value"]
    return f


def close_utc(exchange, d):
    if exchange in tradingcal.EXCHANGES:
        return tradingcal.session_close_utc(exchange, date.fromisoformat(d))
    return (date.fromisoformat(d) + timedelta(days=1)).isoformat() + "T00:00:00Z"


def _plus(iso, minutes):
    t = datetime.fromisoformat(iso.replace("Z", "+00:00")) + timedelta(minutes=minutes)
    return t.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def status_for(exchange, session, observed_at):
    """'final' when observed at least FINAL_AFTER_CLOSE minutes after the session's close, else 'intraday'."""
    return "final" if (observed_at or "") >= _plus(close_utc(exchange, session), FINAL_AFTER_CLOSE) else "intraday"


def _rel_diff(a, b):
    if a is None or b is None:
        return 0.0
    if a == b:
        return 0.0
    return abs(a - b) / max(abs(a), abs(b), 1e-12)


def _vals(b):
    return {k: b.get(k) for k in FIELDS if b.get(k) is not None}


def _row_vals(r):
    return {k: r.get(col) for k, col in FIELDS.items() if r.get(col) is not None}


def is_provisional(row, exchange):
    if row.get("bar_status"):
        return row["bar_status"] == "provisional"
    return status_for(exchange, row["d"], row.get("first_seen")) != "final"   # older rows: judged by retrieval time


def merge_bar(row, new, new_final):
    """Decide what a later response for a stored date does. Pure: returns (updates, revision) where updates is a
    dict of columns to set (or None) and revision (kind, old, new, applied, rule) or None."""
    nv = _vals(new)
    ov = _row_vals(row)
    if row.get("_provisional"):
        if all(_rel_diff(ov.get(k), nv.get(k)) == 0 for k in nv) and not new_final:
            return None, None
        upd = {FIELDS[k]: v for k, v in nv.items()}
        upd["bar_status"] = "final" if new_final else "provisional"
        if not [k for k in nv if _rel_diff(ov.get(k), nv[k]) > 0]:
            return upd, None                                                   # same values, now confirmed final
        kind = "provisional replaced" if new_final else "provisional updated"
        return upd, (kind, ov, nv, 1, "the stored bar was retrieved before its session closed; a later response of the same session replaces it (session totals are cumulative, never added)")
    upd, filled = {}, []
    for k in ("v", "t", "n"):
        if ov.get(k) is None and nv.get(k) is not None:
            upd[FIELDS[k]] = nv[k]
            filled.append(k)
    differ = [k for k in nv if k in ov and _rel_diff(ov[k], nv[k]) > TOL]
    if differ:
        return (upd or None), ("conflict kept", {k: ov[k] for k in differ}, {k: nv[k] for k in differ}, 0,
                               "a final stored bar is kept; the differing later values are logged, not applied")
    if filled:
        return upd, ("volume filled" if "v" in filled else "activity filled", {k: None for k in filled}, {k: nv[k] for k in filled}, 1,
                     "missing values of a stored bar are filled from a later response of the same provider")
    return None, None


def store_bars(con, listing, provider, bars, source_id, now=None):
    """Insert new bars and enrich stored ones (see module rules). Caller holds the write lock and commits.
    Returns counts {added, enriched, replaced, confirmed, conflicts}."""
    t = now or now_iso()
    ex = listing["exchange_code"]
    basis = DEFAULT_BASIS.get(provider)
    out = {"added": 0, "enriched": 0, "replaced": 0, "confirmed": 0, "conflicts": 0}
    bars = [b for b in bars if b.get("d") and b.get("c") is not None]
    if not bars:
        return out
    stored = {r["d"]: dict(r) for r in con.execute("SELECT * FROM price_bar WHERE listing_id=? AND provider=? AND d BETWEEN ? AND ?",
                                                   (listing["id"], provider, min(b["d"] for b in bars), max(b["d"] for b in bars)))}
    for b in bars:
        final = status_for(ex, b["d"], b.get("seen") or t) == "final"
        row = stored.get(b["d"])
        if row is None:
            con.execute("""INSERT OR IGNORE INTO price_bar(listing_id,d,open,high,low,close,adj_close,volume,turnover,turnover_ccy,trades,provider,source_id,first_seen,volume_basis,bar_status)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (listing["id"], b["d"], b.get("o"), b.get("h"), b.get("l"), b["c"], b.get("a"), b.get("v"), b.get("t"), b.get("tc"), b.get("n"),
                         provider, source_id, t, basis, "final" if final else "provisional"))
            out["added"] += 1
            continue
        row["_provisional"] = is_provisional(row, ex)
        upd, rev = merge_bar(row, b, final)
        if upd:
            if "volume" in upd:
                upd["volume_seen"] = t
            if b.get("tc") and "turnover" in upd:
                upd["turnover_ccy"] = b["tc"]
            if row["_provisional"]:
                upd["first_seen"] = t                     # the whole bar now comes from this response
                upd["volume_seen"] = None
                upd["source_id"] = source_id
                if b.get("a") is not None:
                    upd["adj_close"] = b["a"]
            upd["updated_at"] = t
            con.execute(f"UPDATE price_bar SET {', '.join(k + '=?' for k in upd)} WHERE listing_id=? AND d=? AND provider=?",
                        (*upd.values(), listing["id"], b["d"], provider))
        if rev:
            kind, old, new, applied, rule = rev
            cur = con.execute("INSERT OR IGNORE INTO price_bar_revision(listing_id,d,provider,kind,old_values,new_values,applied,rule,source_id,at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                              (listing["id"], b["d"], provider, kind, json.dumps(old, sort_keys=True), json.dumps(new, sort_keys=True), applied, rule, source_id, t))
            if cur.rowcount:
                out["conflicts" if kind == "conflict kept" else "replaced" if kind.startswith("provisional") else "enriched"] += 1
        elif upd and row["_provisional"]:
            out["confirmed"] += 1                             # same values, now retrieved after the close
    return out


# ---------------------------------------------------------------------------------------------- read models
def daily_series(listing_id, since="0000", exclude=(), splits=None):
    """One bar per date on the current share basis. Price fields come from the highest-priority provider for that date;
    volume from the same bar, or - when that bar has none - from the next provider that has it (marked in 'vp').
    Each bar keeps the stored volume ('v_raw'), its basis and the factor applied."""
    if splits is None:
        splits = db.rows("SELECT d, value FROM corporate_action WHERE listing_id=? AND kind='split'", (listing_id,))
    rows = db.rows("""SELECT d, open, high, low, close, adj_close, volume, turnover, turnover_ccy, trades, provider, first_seen, volume_seen, volume_basis, bar_status
                      FROM price_bar WHERE listing_id=? AND d>=? ORDER BY d""", (listing_id, since))
    by_d = {}
    for r in rows:
        if r["provider"] in exclude:
            continue
        by_d.setdefault(r["d"], []).append(r)
    out = []
    for d in sorted(by_d):
        rs = sorted(by_d[d], key=lambda r: BAR_PRIORITY.get(r["provider"], 9))
        p = rs[0]
        pb = basis_of(p["provider"], p["volume_basis"])
        fp = split_factor(splits, d, pb, p["first_seen"])
        b = {"d": d, "provider": p["provider"], "a": p["adj_close"]}
        for k in ("o", "h", "l", "c"):
            v = p[FIELDS[k]]
            b[k] = v / fp if v is not None and fp != 1 else v
        vr = next((r for r in rs if r["volume"] is not None), None)
        if vr:
            vb = basis_of(vr["provider"], vr["volume_basis"])
            fv = split_factor(splits, d, vb, vr["volume_seen"] or vr["first_seen"])
            b.update(v=vr["volume"] * fv, v_raw=vr["volume"], vb=vb, vf=fv if fv != 1 else None, vp=vr["provider"] if vr is not p else None)
        else:
            b["v"] = None
        if p["turnover"] is not None:
            b.update(t=p["turnover"], tc=p["turnover_ccy"])
        if p["trades"] is not None:
            b["n"] = p["trades"]
        if fp != 1:
            b["pf"] = fp
        if p["bar_status"] == "provisional":
            b["prov"] = 1
        out.append(b)
    return out


def adv(series, exchange, ref, n=ADV_SESSIONS):
    """Average daily share volume over the n completed sessions before ref (ref itself excluded), current share basis.
    Sessions come from the exchange calendar; a session without a stored volume is missing, never zero."""
    by_d = {b["d"]: b for b in series}
    sessions = []
    if exchange in tradingcal.EXCHANGES:
        x = date.fromisoformat(ref)
        for _ in range(n):
            x = tradingcal.prev_session(exchange, x)
            if not x:
                break
            sessions.append(x.isoformat())
    else:
        sessions = sorted((k for k in by_d if k < ref), reverse=True)[:n]
    known = [(s, by_d[s]["v"]) for s in sessions if s in by_d and by_d[s].get("v") is not None]
    missing = [s for s in sessions if s not in by_d or by_d[s].get("v") is None]
    avg = sum(v for _, v in known) / len(known) if len(known) >= ADV_MIN else None
    return {"of": n, "n": len(known), "avg": avg, "first": sessions[-1] if sessions else None, "last": sessions[0] if sessions else None,
            "missing": missing, "zero_sessions": sum(1 for _, v in known if v == 0),
            "providers": sorted({by_d[s].get("vp") or by_d[s]["provider"] for s, _ in known}),
            "split_adjusted": sum(1 for s, _ in known if by_d[s].get("vf")), "sufficient": avg is not None}


def view(listing):
    """The company page's trading-activity section: the latest session's figures with their source and status, the
    20-session average and relative volume, and an explanation for every field a source does not provide."""
    lid, ex = listing["id"], listing["exchange_code"]
    cal = ex in tradingcal.EXCHANGES
    st = tradingcal.status(ex) if cal else {"state": "unknown"}
    ql = db.row("""SELECT ql.*, s.url source_url FROM quote_latest ql LEFT JOIN quote q ON q.id=ql.activity_quote_id
                   LEFT JOIN source_record s ON s.id=q.source_id WHERE ql.listing_id=?""", (lid,))
    from . import extract
    excl = extract.excluded_providers(lid)
    since = (date.today() - timedelta(days=60)).isoformat()
    series = daily_series(lid, since, excl.keys())
    cur_session = tradingcal.last_session(ex).isoformat() if cal and tradingcal.last_session(ex) else None
    a = None
    if ql and ql.get("activity_session") and (ql.get("volume") is not None or ql.get("turnover") is not None or ql.get("trades") is not None):
        a = {"session": ql["activity_session"], "volume": ql["volume"], "turnover": ql["turnover"], "turnover_ccy": ql["turnover_ccy"], "trades": ql["trades"],
             "status": ql["activity_status"], "provider": ql["activity_provider"], "obs_time": ql["activity_obs_time"], "source_url": ql.get("source_url"),
             "basis": AS_TRADED, "from": "quote"}
    last_bar = next((b for b in reversed(series) if b.get("v") is not None), None)
    if last_bar and (not a or last_bar["d"] > a["session"]):
        a = {"session": last_bar["d"], "volume": last_bar["v"], "turnover": last_bar.get("t"), "turnover_ccy": last_bar.get("tc"), "trades": last_bar.get("n"),
             "status": "intraday" if last_bar.get("prov") else "final", "provider": last_bar.get("vp") or last_bar["provider"], "obs_time": None,
             "basis": last_bar.get("vb"), "from": "daily bar"}
    out = {"listing_id": lid, "exchange": ex, "currency": listing.get("currency"), "market_state": st.get("state"), "current_session": cur_session,
           "definitions": {"volume": "shares traded in the session", "turnover": "traded value in money, as published by the source",
                           "trades": "number of executed trades", "adv": f"average share volume over the {ADV_SESSIONS} completed sessions before the session shown",
                           "relative": f"completed-session volume ÷ average volume of the preceding {ADV_SESSIONS} completed sessions"},
           "session": a, "adv": None, "ratio": None, "ratio_kind": None, "notes": [], "missing": {}}
    if not a:
        out["notes"].append("No session volume is stored for this listing yet. It arrives with the price refresh (EGX official market watch, Yahoo) "
                            "and with the daily history; it does not depend on financial extraction.")
        return out
    src = SOURCE_LABEL.get(a["provider"], a["provider"])
    gives = SOURCE_FIELDS.get(a["provider"], ("volume",))
    for k in ("volume", "turnover", "trades"):
        if a.get(k) is None:
            out["missing"][k] = MISSING_WHY[k].format(src=src) if k not in gives or k == "volume" else f"{src} gave no {('traded value' if k == 'turnover' else 'trade count')} for this session."
    a["stale"] = bool(cur_session and a["session"] < cur_session)
    a["status_label"] = ("Final session total" if a["status"] == "final" else "Volume so far (running total)") if not a["stale"] else "Older session"
    adv_ = adv(series, ex, a["session"])
    out["adv"] = adv_
    if a.get("volume") is not None and adv_["avg"]:
        if a["status"] == "final":
            out["ratio"], out["ratio_kind"] = a["volume"] / adv_["avg"], "relative"
            out["ratio_label"] = f"Relative volume (completed session ÷ {ADV_SESSIONS}-session average)"
        else:
            out["ratio"], out["ratio_kind"] = a["volume"] / adv_["avg"], "so_far"
            out["ratio_label"] = f"Volume so far / {ADV_SESSIONS}-day daily average"
            out["notes"].append("The session is still running: this compares the cumulative volume so far with full-day averages, so it is not a "
                                "time-adjusted relative volume (no comparable intraday history is stored).")
    elif a.get("volume") is not None:
        out["notes"].append(f"Insufficient history for an average: {adv_['n']} of the {ADV_SESSIONS} sessions before {a['session']} have a stored volume "
                            f"(at least {ADV_MIN} are needed).")
    if adv_["n"] and adv_["n"] < ADV_SESSIONS:
        out["notes"].append(f"The average uses {adv_['n']} of {ADV_SESSIONS} sessions; {len(adv_['missing'])} session(s) have no stored volume and are left out, not counted as zero.")
    if adv_.get("split_adjusted"):
        out["notes"].append(f"{adv_['split_adjusted']} session(s) in the average precede a share split and are shown on the current share basis.")
    if a.get("turnover") is not None and a.get("turnover_ccy") and listing.get("currency") and a["turnover_ccy"] != listing["currency"]:
        out["notes"].append(f"Traded value is reported in {a['turnover_ccy']}, not the listing's trading currency {listing['currency']}.")
    return out


def coverage(market=None):
    """Price-history and volume-history coverage, measured separately (read-only)."""
    w, args = ("WHERE substr(l.exchange_code,1,2)=?", (market,)) if market else ("", ())
    rows = db.rows(f"""SELECT substr(l.exchange_code,1,2) market, pb.provider, COUNT(*) bars, COUNT(DISTINCT pb.listing_id) listings,
                       SUM(pb.volume IS NOT NULL) with_volume, SUM(pb.volume = 0) zero_volume, SUM(pb.volume IS NULL) no_volume,
                       SUM(pb.turnover IS NOT NULL) with_turnover, SUM(pb.trades IS NOT NULL) with_trades,
                       SUM(COALESCE(pb.bar_status,'') = 'provisional') provisional, MIN(pb.d) first, MAX(pb.d) last
                       FROM price_bar pb JOIN listing l ON l.id=pb.listing_id {w} GROUP BY 1, 2 ORDER BY 1, 2""", args)
    rev = db.rows("SELECT kind, applied, COUNT(*) n FROM price_bar_revision GROUP BY 1, 2")
    q = db.rows(f"""SELECT substr(l.exchange_code,1,2) market, COUNT(*) quotes, SUM(ql.volume IS NOT NULL) with_volume, SUM(ql.turnover IS NOT NULL) with_turnover,
                    SUM(ql.trades IS NOT NULL) with_trades FROM quote_latest ql JOIN listing l ON l.id=ql.listing_id {w} GROUP BY 1""", args)
    return {"bars": rows, "revisions": rev, "latest_quotes": q}
