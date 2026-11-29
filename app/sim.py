"""Investment simulation: virtual wallets, simulated orders and fills, monthly contributions, valuation history.

Everything here is simulated. No order leaves the application; fills are decided from the price service's stored
observations (quote table) under the rules below, and every fill records the observation that supports it.

Accounts
  A local, single-user application: one named simulation profile ('local', "Local simulation"). Test profiles are
  marked is_test=1 and never shown in the normal UI. Balances, holdings, orders and history live in research.db
  tables (sim_*), so they survive restarts and upgrades.
Money
  Decimal arithmetic throughout; amounts are stored as decimal text. Cash amounts are rounded to 0.01 (half up) when
  they enter the ledger; prices keep the precision of the observation.
Wallets
  One wallet per currency (EGP, SAR, AED, USD), funded once with the starting balance. A listing trades from the
  wallet of its own trading currency; a USD-quoted listing needs USD, which can be obtained by an explicit simulated
  conversion (rate and source shown, spread assumption applied).
Fill policy (simulated execution)
  - An order can only be filled by an observation made AFTER it was submitted (obs_time > created_at) for the
    same listing, accepted by the price service, in the listing's trading currency.
  - Delayed intraday observations (e.g. EGX market watch, ~15 min behind) fill at the observed price; end-of-day
    sources (session date only) fill at that session's close and are labelled 'end-of-day simulation'.
    Daily high/low are never used: the order in which prices traded is unknown.
  - Market: first eligible observation. Limit buy: observed price <= limit; limit sell: observed price >= limit; the
    fill is at the observed price (which is at the limit or better). Stop buy: triggers when an observation is at or
    above the stop, stop sell at or below; it then fills at that same observation's price, so a gap through the stop
    fills at the (worse) gapped price.
  - Full fills only (no partial fills, liquidity assumed sufficient); no bid/ask spread is available from the
    sources, so none is modelled; slippage (basis points, default 0) and fees are simulation assumptions.
  - Day orders live for one session (today's if submitted before the close, else the next); good-till-cancelled
    orders for 90 days. A day order expires once a later session's observation exists or the next session has closed.
  - Orders are evaluated by a background loop (this module), never by opening a page.
Holdings
  Cash-funded long positions; whole shares (a fractional remainder from a split can only be sold as 'sell all').
  Average-cost method: cost basis includes buy fees; a sale removes cost in proportion to the shares sold; realized
  P/L = sale proceeds after fees - removed cost.
Corporate actions (first version)
  Splits with a whole-number ratio from the stored provider history are applied to shares held before the split date
  (cost basis unchanged; pending orders' quantity and prices adjusted). Cash dividends are credited on the ex-date
  (the payment date is not available) for shares held before it. Anything else is listed for review, not applied.
Contributions
  Per wallet: amount, day of month, start date, enabled. Credited at 00:00 Asia/Riyadh on the scheduled day; a day
  beyond the month's end uses the last day. Each occurrence has a unique id (profile:currency:YYYY-MM), so restarts and
  repeated checks never duplicate one; missed occurrences are applied once on resume with their intended dates.
Performance
  Investment gain = net worth - net contributions (both converted at the same, current FX rates, so contributions and
  currency moves of the peg are not counted as returns). Return % uses the Modified Dietz method over the whole
  history: gain / (sum of contributions weighted by the share of the period they were invested).
"""
import calendar
import json
import threading
import time
import traceback
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from . import db, tradingcal
from .db import now_iso

D = Decimal
ZERO = D("0")
CENT = D("0.01")
INITIAL = {"EGP": D("100000"), "SAR": D("25000"), "AED": D("25000"), "USD": D("5000")}
CURRENCIES = list(INITIAL)
MARKET_CCY = {"EG": "EGP", "SA": "SAR", "AE": "AED", "US": "USD"}
PROFILE = "local"
CONTRIB_TZ = "Asia/Riyadh"
GTC_DAYS = 90
MARKET_BUFFER = D("0.05")          # market / stop buys reserve 5% above the reference price (released on fill)
DEFAULT_SETTINGS = {
    "reporting_currency": "USD",
    # simulation assumptions (not a brokerage schedule); editable in the simulation settings
    "fees": {"EG": {"pct": "0.10", "min": "0"}, "SA": {"pct": "0.10", "min": "0"}, "AE": {"pct": "0.10", "min": "0"}, "US": {"pct": "0", "min": "0"}},
    "slippage_bps": "0",
    "fx_spread_pct": "0.25",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS sim_profile (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL, settings TEXT NOT NULL DEFAULT '{}', is_test INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sim_wallet (
  profile_id TEXT NOT NULL REFERENCES sim_profile(id), currency TEXT NOT NULL,
  cash TEXT NOT NULL DEFAULT '0',          -- all cash, including the part reserved for open buy orders
  reserved TEXT NOT NULL DEFAULT '0',      -- reserved for open buy orders (part of cash, never counted twice)
  created_at TEXT NOT NULL, PRIMARY KEY (profile_id, currency)
);
CREATE TABLE IF NOT EXISTS sim_ledger (
  id INTEGER PRIMARY KEY, profile_id TEXT NOT NULL, currency TEXT NOT NULL,
  kind TEXT NOT NULL,                      -- initial | contribution | buy | sell | fee | dividend | fx_out | fx_in | split
  amount TEXT NOT NULL, balance_after TEXT NOT NULL,
  listing_id INTEGER, order_id TEXT, trade_id INTEGER,
  occurrence_id TEXT UNIQUE,               -- makes scheduled / one-off credits idempotent
  effective_date TEXT NOT NULL, at TEXT NOT NULL, note TEXT, meta TEXT
);
CREATE INDEX IF NOT EXISTS ix_sim_ledger ON sim_ledger(profile_id, at);
CREATE TABLE IF NOT EXISTS sim_position (
  profile_id TEXT NOT NULL, listing_id INTEGER NOT NULL REFERENCES listing(id), currency TEXT NOT NULL,
  qty TEXT NOT NULL DEFAULT '0', reserved_qty TEXT NOT NULL DEFAULT '0', cost TEXT NOT NULL DEFAULT '0',
  realized TEXT NOT NULL DEFAULT '0', dividends TEXT NOT NULL DEFAULT '0',
  opened_at TEXT NOT NULL, updated_at TEXT NOT NULL, note TEXT, note_at TEXT, PRIMARY KEY (profile_id, listing_id)
);
CREATE TABLE IF NOT EXISTS sim_order (
  id TEXT PRIMARY KEY, profile_id TEXT NOT NULL, client_key TEXT, listing_id INTEGER NOT NULL, side TEXT NOT NULL,
  qty TEXT NOT NULL, type TEXT NOT NULL, limit_price TEXT, stop_price TEXT, tif TEXT NOT NULL, session_date TEXT,
  status TEXT NOT NULL,                    -- pending | filled | cancelled | rejected | expired
  currency TEXT NOT NULL, reserved_cash TEXT NOT NULL DEFAULT '0', ref_price TEXT, ref_quote TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, triggered_at TEXT, filled_at TEXT, trade_id INTEGER, reason TEXT,
  expires_at TEXT, UNIQUE (profile_id, client_key)
);
CREATE INDEX IF NOT EXISTS ix_sim_order ON sim_order(profile_id, status, listing_id);
CREATE TABLE IF NOT EXISTS sim_trade (
  id INTEGER PRIMARY KEY, profile_id TEXT NOT NULL, order_id TEXT UNIQUE, listing_id INTEGER NOT NULL, side TEXT NOT NULL,
  qty TEXT NOT NULL, price TEXT NOT NULL, gross TEXT NOT NULL, fee TEXT NOT NULL, net TEXT NOT NULL, currency TEXT NOT NULL,
  at TEXT NOT NULL, quote_id INTEGER, quote_obs_time TEXT, quote_trade_date TEXT, quote_provider TEXT, quote_type TEXT,
  quote_price TEXT, slippage_bps TEXT, rule TEXT, mode TEXT, cost_out TEXT, realized TEXT
);
CREATE TABLE IF NOT EXISTS sim_contrib (
  profile_id TEXT NOT NULL, currency TEXT NOT NULL, amount TEXT NOT NULL DEFAULT '0', day INTEGER NOT NULL DEFAULT 1,
  start_date TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL, PRIMARY KEY (profile_id, currency)
);
CREATE TABLE IF NOT EXISTS sim_snapshot (
  id INTEGER PRIMARY KEY, profile_id TEXT NOT NULL, at TEXT NOT NULL, reason TEXT, data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_sim_snapshot ON sim_snapshot(profile_id, at);
CREATE TABLE IF NOT EXISTS sim_corp (
  profile_id TEXT NOT NULL, listing_id INTEGER NOT NULL, d TEXT NOT NULL, kind TEXT NOT NULL, provider TEXT,
  status TEXT NOT NULL, detail TEXT, at TEXT NOT NULL, PRIMARY KEY (profile_id, listing_id, d, kind)
);
CREATE TABLE IF NOT EXISTS sim_watch (
  profile_id TEXT NOT NULL, listing_id INTEGER NOT NULL, added_at TEXT NOT NULL, PRIMARY KEY (profile_id, listing_id)
);
"""


class SimError(ValueError):
    """A request the simulation refuses (shown to the user as is)."""


_lock = threading.RLock()


def dec(x, what="value"):
    if x is None or x == "":
        return None
    try:
        v = D(str(x))
    except (InvalidOperation, ValueError):
        raise SimError(f"{what} is not a number")
    if not v.is_finite():
        raise SimError(f"{what} is not a number")
    return v


def money(x):
    return D(x).quantize(CENT, rounding=ROUND_HALF_UP)


def s(x):
    """Decimal -> canonical text."""
    if x is None:
        return None
    t = format(D(x), "f")
    return t.rstrip("0").rstrip(".") if "." in t else t


def ms(x):
    return format(money(x), "f")


# ---------------------------------------------------------------------------------------------- profile and settings
def ensure_profile(pid=PROFILE, name="Local simulation", is_test=False):
    """Create the profile and fund each wallet exactly once (unique occurrence ids)."""
    con = db.conn()
    with _lock, db.write_lock():
        t = now_iso()
        new = con.execute("INSERT OR IGNORE INTO sim_profile(id,name,created_at,settings,is_test) VALUES(?,?,?,?,?)",
                          (pid, name, t, json.dumps(DEFAULT_SETTINGS), 1 if is_test else 0)).rowcount
        for ccy, amt in INITIAL.items():
            con.execute("INSERT OR IGNORE INTO sim_wallet(profile_id,currency,cash,reserved,created_at) VALUES(?,?, '0', '0', ?)", (pid, ccy, t))
            con.execute("INSERT OR IGNORE INTO sim_contrib(profile_id,currency,amount,day,start_date,enabled,updated_at) VALUES(?,?, '0', 1, ?, 0, ?)",
                        (pid, ccy, t[:10], t))
            _credit(con, pid, ccy, amt, "initial", f"{pid}:initial:{ccy}", t[:10], t, "Starting virtual balance")
        con.commit()
    if new:
        snapshot(pid, "account created")
    return pid


def settings(pid=PROFILE):
    r = db.row("SELECT settings FROM sim_profile WHERE id=?", (pid,))
    st = json.loads(DEFAULT_SETTINGS_JSON)
    if r:
        got = json.loads(r["settings"] or "{}")
        for k, v in got.items():
            if k == "fees" and isinstance(v, dict):
                for mk, fv in v.items():
                    st["fees"].setdefault(mk, {}).update(fv)
            else:
                st[k] = v
    return st


DEFAULT_SETTINGS_JSON = json.dumps(DEFAULT_SETTINGS)


def set_settings(pid, body):
    st = settings(pid)
    if "reporting_currency" in body:
        if body["reporting_currency"] not in CURRENCIES:
            raise SimError("unknown reporting currency")
        st["reporting_currency"] = body["reporting_currency"]
    for mk, fv in (body.get("fees") or {}).items():
        if mk not in MARKET_CCY:
            raise SimError("unknown market")
        pct, mn = dec(fv.get("pct", st["fees"][mk]["pct"]), "fee %"), dec(fv.get("min", st["fees"][mk]["min"]), "minimum fee")
        if pct < 0 or pct > 5 or mn < 0:
            raise SimError("fees must be between 0% and 5% with a non-negative minimum")
        st["fees"][mk] = {"pct": s(pct), "min": s(mn)}
    if "slippage_bps" in body:
        v = dec(body["slippage_bps"], "slippage")
        if v < 0 or v > 500:
            raise SimError("slippage must be between 0 and 500 basis points")
        st["slippage_bps"] = s(v)
    if "fx_spread_pct" in body:
        v = dec(body["fx_spread_pct"], "FX spread")
        if v < 0 or v > 5:
            raise SimError("FX spread must be between 0% and 5%")
        st["fx_spread_pct"] = s(v)
    with db.write_lock():
        con = db.conn()
        con.execute("UPDATE sim_profile SET settings=? WHERE id=?", (json.dumps(st), pid))
        con.commit()
    return st


def fee_for(pid, market, gross):
    f = settings(pid)["fees"].get(market) or {"pct": "0", "min": "0"}
    if gross <= 0:
        return ZERO
    return money(max(D(f["min"]), gross * D(f["pct"]) / 100))


# ---------------------------------------------------------------------------------------------- ledger primitives (call inside write_lock)
def _wallet(con, pid, ccy):
    r = con.execute("SELECT cash, reserved FROM sim_wallet WHERE profile_id=? AND currency=?", (pid, ccy)).fetchone()
    if not r:
        raise SimError(f"no {ccy} wallet")
    return D(r[0]), D(r[1])


def _post(con, pid, ccy, kind, amount, t, eff, note=None, listing_id=None, order_id=None, trade_id=None, occ=None, meta=None):
    """Append a ledger entry and move the wallet's cash by the same amount (one transaction, caller commits).
    Returns False when the occurrence id was already posted (idempotent credits)."""
    cash, _ = _wallet(con, pid, ccy)
    after = cash + D(amount)
    cur = con.execute("""INSERT OR IGNORE INTO sim_ledger(profile_id,currency,kind,amount,balance_after,listing_id,order_id,trade_id,occurrence_id,effective_date,at,note,meta)
                         VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (pid, ccy, kind, ms(amount), ms(after), listing_id, order_id, trade_id, occ, eff, t, note, json.dumps(meta) if meta else None))
    if not cur.rowcount:
        return False
    con.execute("UPDATE sim_wallet SET cash=? WHERE profile_id=? AND currency=?", (ms(after), pid, ccy))
    return True


def _credit(con, pid, ccy, amount, kind, occ, eff, t, note):
    return _post(con, pid, ccy, kind, money(amount), t, eff, note=note, occ=occ)


def _reserve(con, pid, ccy, delta):
    cash, res = _wallet(con, pid, ccy)
    nres = res + delta
    if nres < 0:
        nres = ZERO
    con.execute("UPDATE sim_wallet SET reserved=? WHERE profile_id=? AND currency=?", (ms(nres), pid, ccy))


# ---------------------------------------------------------------------------------------------- quotes, sessions, FX
def listing(lid):
    l = db.row("""SELECT l.*, i.name issuer_name, i.name_ar, i.sector, i.market issuer_market, e.short exchange_short, e.name exchange_name
                  FROM listing l JOIN issuer i ON i.id=l.issuer_id LEFT JOIN exchange e ON e.code=l.exchange_code WHERE l.id=?""", (lid,))
    if not l:
        raise SimError("listing not found")
    l["market"] = l["exchange_code"][:2]
    return l


def latest_quote(lid):
    from . import analytics
    return analytics.latest_quote(lid)


def session_for_order(exchange, now=None):
    """The session a day order lives in: today's if submitted before today's close, else the next session."""
    if exchange not in tradingcal.EXCHANGES:
        return (now or datetime.now(timezone.utc)).date().isoformat()
    z = tradingcal.tz(exchange)
    now = (now or datetime.now(z)).astimezone(z)
    s_ = tradingcal.session(exchange, now.date())
    if s_ and now < s_[1]:
        return now.date().isoformat()
    nx = tradingcal.next_open(exchange, now)
    return nx.date().isoformat() if nx else now.date().isoformat()


def fill_policy_text(l, q):
    st = tradingcal.status(l["exchange_code"]) if l["exchange_code"] in tradingcal.EXCHANGES else {"state": "unknown", "label": ""}
    eod = not q or q.get("obs_inferred") or "end-of-day" in (q.get("quote_type") or "") or "list" in (q.get("quote_type") or "")
    src = "end-of-day prices (session close only)" if eod else "delayed intraday observations"
    when = ("The market is open: the order is checked against each new observation made after you submit it."
            if st["state"] == "open" else
            f"The market is {st['state'].replace('-', ' ')} ({st.get('label', '')}): the order waits for the first eligible observation of the next session.")
    return {"mode": "end-of-day simulation" if eod else "delayed intraday simulation", "source": src, "market_state": st, "text":
            f"Simulated order. This listing is priced from {src}. {when} Fills use only prices observed after submission; "
            f"{'the fill is the session close of the session it executes in' if eod else 'the fill is the observed price'} - never a daily high or low."}


def fx_rate(ccy):
    """Units of ccy per 1 USD, with source and time (official rate where published, else the market composite)."""
    if ccy == "USD":
        return {"rate": D("1"), "provider": "identity", "obs_time": None, "rate_type": "-", "source_url": None}
    from . import marketdata
    r = marketdata.fx_for(ccy)
    if not r or not r.get("mid"):
        return None
    return {"rate": D(str(r["mid"])), "provider": r["provider"], "obs_time": r["obs_time"], "rate_type": r["rate_type"], "source_url": r.get("source_url")}


def convert_value(amount, frm, to, rates=None):
    if amount is None:
        return None
    if frm == to:
        return D(amount)
    rates = rates or {}
    a, b = rates.get(frm) or fx_rate(frm), rates.get(to) or fx_rate(to)
    if not a or not b:
        return None
    return D(amount) / a["rate"] * b["rate"]


# ---------------------------------------------------------------------------------------------- orders
def _order_basics(pid, body):
    lid = int(body.get("listing_id") or 0)
    l = listing(lid)
    side = body.get("side")
    if side not in ("buy", "sell"):
        raise SimError("choose buy or sell")
    typ = body.get("type") or "market"
    if typ not in ("market", "limit", "stop"):
        raise SimError("order type must be market, limit or stop")
    tif = body.get("tif") or "day"
    if tif not in ("day", "gtc"):
        raise SimError("validity must be day or good-till-cancelled")
    qty = dec(body.get("qty"), "quantity")
    if qty is None or qty <= 0:
        raise SimError("enter a quantity above zero")
    pos = db.row("SELECT * FROM sim_position WHERE profile_id=? AND listing_id=?", (pid, lid))
    whole = qty == qty.to_integral_value()
    if not whole and not (side == "sell" and pos and qty == D(pos["qty"])):
        raise SimError("whole shares only (a fractional remainder from a split can be sold with 'sell all')")
    lim = dec(body.get("limit_price"), "limit price") if typ == "limit" else None
    stp = dec(body.get("stop_price"), "stop price") if typ == "stop" else None
    if typ == "limit" and (lim is None or lim <= 0):
        raise SimError("enter a limit price above zero")
    if typ == "stop" and (stp is None or stp <= 0):
        raise SimError("enter a stop price above zero")
    ccy = l["currency"]
    if ccy not in CURRENCIES:
        raise SimError(f"no {ccy} wallet in the simulation")
    return l, side, typ, tif, qty, lim, stp, ccy, pos


def preview(pid, body):
    """Everything the review step shows, computed exactly as the submission would."""
    l, side, typ, tif, qty, lim, stp, ccy, pos = _order_basics(pid, body)
    q = latest_quote(l["id"])
    ref = D(str(q["price"])) if q else None
    if ref is None and typ != "limit":
        raise SimError("no price observation is stored for this listing yet - refresh its price first")
    slip = D(settings(pid)["slippage_bps"]) / 10000
    est_px = lim if typ == "limit" else stp if typ == "stop" else ref
    if typ == "market" and side == "buy":
        reserve_px = ref * (1 + MARKET_BUFFER)
    elif typ == "stop" and side == "buy":
        reserve_px = stp * (1 + MARKET_BUFFER)
    else:
        reserve_px = est_px
    gross = money(qty * est_px)
    fee = fee_for(pid, l["market"], gross)
    cash, res = _wallet(db.conn(), pid, ccy)
    avail = cash - res
    held = D(pos["qty"]) if pos else ZERO
    sellable = held - (D(pos["reserved_qty"]) if pos else ZERO)
    out = {"listing": {"id": l["id"], "ticker": l["ticker"], "name": l["issuer_name"], "issuer_id": l["issuer_id"], "exchange": l["exchange_code"],
                       "exchange_name": l["exchange_name"], "currency": ccy, "market": l["market"]},
           "side": side, "type": typ, "tif": tif, "qty": s(qty), "limit_price": s(lim), "stop_price": s(stp),
           "quote": q and {"price": q["price"], "obs_time": q["obs_time"], "trade_date": q["trade_date"], "obs_inferred": q["obs_inferred"], "quote_type": q["quote_type"],
                           "provider": q["provider"], "state": q.get("state"), "source_url": q.get("source_url")},
           "est_price": s(est_px), "gross": ms(gross), "fee": ms(fee), "fee_rule": settings(pid)["fees"].get(l["market"]), "slippage_bps": settings(pid)["slippage_bps"],
           "total": ms(gross + fee if side == "buy" else gross - fee), "cash": ms(cash), "reserved": ms(res), "available": ms(avail),
           "held": s(held), "sellable": s(sellable), "session_date": session_for_order(l["exchange_code"]) if tif == "day" else None,
           "policy": fill_policy_text(l, q), "problems": []}
    if side == "buy":
        need = money(qty * reserve_px * (1 + slip)) + fee_for(pid, l["market"], money(qty * reserve_px))
        out["reserve"] = ms(need)
        out["reserve_note"] = ("market and stop buys reserve 5% above the reference price, because the fill price is not known yet; the unused part is released on fill"
                               if typ != "limit" else "the limit price caps the fill price, so the reservation is quantity x limit plus fees")
        if need > avail:
            out["problems"].append(f"insufficient {ccy}: needs {ms(need)} reserved, {ms(avail)} available")
            out["shortfall"] = ms(need - avail)
            out["fx_options"] = [o for o in (fx_quote(pid, c, ccy, need - avail) for c in CURRENCIES if c != ccy) if o and D(o["from_amount"]) <= _wallet(db.conn(), pid, o["from"])[0] - _wallet(db.conn(), pid, o["from"])[1]]
    else:
        out["reserve"] = "0"
        if qty > sellable:
            out["problems"].append(f"you can sell at most {s(sellable)} shares ({s(held)} held, {s(held - sellable)} already reserved by open sell orders)")
    if typ == "limit" and ref is not None:
        if (side == "buy" and lim >= ref) or (side == "sell" and lim <= ref):
            out["note"] = "This limit is already at or better than the latest price; it still fills only on an observation made after submission."
    if typ == "stop" and ref is not None:
        if (side == "buy" and stp <= ref) or (side == "sell" and stp >= ref):
            out["note"] = "This stop is already crossed by the latest price; it triggers on the first observation made after submission."
    return out


def place(pid, body):
    """Submit an order. Idempotent per client_key: a retried or double-clicked submission returns the first order."""
    ck = (body.get("client_key") or "").strip()[:80] or None
    if ck:
        ex = db.row("SELECT * FROM sim_order WHERE profile_id=? AND client_key=?", (pid, ck))
        if ex:
            return order_view(ex, duplicate=True)
    with _lock, db.write_lock():
        con = db.conn()
        try:
            if ck:
                ex = con.execute("SELECT * FROM sim_order WHERE profile_id=? AND client_key=?", (pid, ck)).fetchone()
                if ex:
                    return order_view(dict(ex), duplicate=True)
            p = preview(pid, body)                     # re-evaluated inside the lock: no two orders spend the same cash
            t = now_iso()
            oid = "O" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S") + uuid.uuid4().hex[:6]
            l = p["listing"]
            status, reason = ("rejected", "; ".join(p["problems"])) if p["problems"] else ("pending", None)
            reserve = D(p["reserve"]) if status == "pending" else ZERO
            exp = None
            if p["tif"] == "gtc":
                exp = (datetime.now(timezone.utc) + timedelta(days=GTC_DAYS)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            con.execute("""INSERT INTO sim_order(id,profile_id,client_key,listing_id,side,qty,type,limit_price,stop_price,tif,session_date,status,currency,reserved_cash,ref_price,ref_quote,created_at,updated_at,reason,expires_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (oid, pid, ck, l["id"], p["side"], p["qty"], p["type"], p["limit_price"], p["stop_price"], p["tif"], p["session_date"], status, l["currency"],
                         ms(reserve), s(dec(p["quote"]["price"])) if p["quote"] else None, json.dumps(p["quote"]) if p["quote"] else None, t, t, reason, exp))
            if status == "pending":
                if p["side"] == "buy":
                    _reserve(con, pid, l["currency"], reserve)
                else:
                    pos = con.execute("SELECT reserved_qty FROM sim_position WHERE profile_id=? AND listing_id=?", (pid, l["id"])).fetchone()
                    con.execute("UPDATE sim_position SET reserved_qty=? WHERE profile_id=? AND listing_id=?", (s(D(pos[0]) + D(p["qty"])), pid, l["id"]))
            con.commit()
        except Exception:
            con.rollback()
            raise
    return order_view(db.row("SELECT * FROM sim_order WHERE id=?", (oid,)))


def cancel(pid, oid, reason="cancelled by you"):
    with _lock, db.write_lock():
        con = db.conn()
        o = con.execute("SELECT * FROM sim_order WHERE id=? AND profile_id=?", (oid, pid)).fetchone()
        if not o:
            raise SimError("order not found")
        o = dict(o)
        if o["status"] != "pending":
            return order_view(o)
        _release(con, o)
        con.execute("UPDATE sim_order SET status='cancelled', reason=?, updated_at=? WHERE id=? AND status='pending'", (reason, now_iso(), oid))
        con.commit()
    return order_view(db.row("SELECT * FROM sim_order WHERE id=?", (oid,)))


def _release(con, o):
    if o["side"] == "buy":
        _reserve(con, o["profile_id"], o["currency"], -D(o["reserved_cash"]))
    else:
        r = con.execute("SELECT reserved_qty FROM sim_position WHERE profile_id=? AND listing_id=?", (o["profile_id"], o["listing_id"])).fetchone()
        if r:
            con.execute("UPDATE sim_position SET reserved_qty=? WHERE profile_id=? AND listing_id=?", (s(max(ZERO, D(r[0]) - D(o["qty"]))), o["profile_id"], o["listing_id"]))


def order_view(o, duplicate=False):
    o = dict(o)
    l = db.row("SELECT l.ticker, l.exchange_code, i.name, i.id issuer_id FROM listing l JOIN issuer i ON i.id=l.issuer_id WHERE l.id=?", (o["listing_id"],)) or {}
    o.update(ticker=l.get("ticker"), name=l.get("name"), issuer_id=l.get("issuer_id"), exchange=l.get("exchange_code"))
    o["ref_quote"] = json.loads(o["ref_quote"]) if o.get("ref_quote") else None
    if o.get("trade_id"):
        o["trade"] = db.row("SELECT * FROM sim_trade WHERE id=?", (o["trade_id"],))
    if duplicate:
        o["duplicate"] = True
    return o


# ---------------------------------------------------------------------------------------------- execution
def _eligible_quotes(o, l):
    """Observations made after submission, accepted, in the trading currency; a day order only its own session."""
    args = [o["listing_id"], o["created_at"]]
    extra = ""
    if o["tif"] == "day" and o["session_date"]:
        extra = " AND trade_date=?"
        args.append(o["session_date"])
    rows = db.rows(f"""SELECT id, price, obs_time, trade_date, delay quote_type, provider, currency, obs_inferred FROM quote
                       WHERE listing_id=? AND accepted=1 AND obs_time>?{extra} ORDER BY obs_time, id""", args)
    return [r for r in rows if not r["currency"] or r["currency"] == l["currency"]]


def _decide(o, q, slip):
    """-> (fill price, rule text) or None for one observation."""
    p = D(str(q["price"]))
    buy = o["side"] == "buy"
    px = p * (1 + slip) if buy else p * (1 - slip)
    if o["type"] == "market":
        return px, "market order: first observation after submission"
    if o["type"] == "limit":
        lim = D(o["limit_price"])
        if (buy and px <= lim) or (not buy and px >= lim):
            return px, f"limit {s(lim)}: observed price {'at or below' if buy else 'at or above'} the limit"
        return None
    stp = D(o["stop_price"])
    if (buy and p >= stp) or (not buy and p <= stp):
        return px, f"stop {s(stp)}: triggered by an observation {'at or above' if buy else 'at or below'} the stop, filled at that observed price"
    return None


def evaluate(pid=None, now=None):
    """Check every pending order against eligible observations; expire what has run out. Returns counts."""
    out = {"filled": 0, "expired": 0, "rejected": 0, "checked": 0}
    where, args = ("status='pending'", [])
    if pid:
        where += " AND profile_id=?"
        args.append(pid)
    for o in db.rows(f"SELECT * FROM sim_order WHERE {where} ORDER BY created_at, id", args):
        out["checked"] += 1
        try:
            l = listing(o["listing_id"])
            slip = D(settings(o["profile_id"])["slippage_bps"]) / 10000
            done = False
            for q in _eligible_quotes(o, l):
                dcs = _decide(o, q, slip)
                if dcs:
                    r = _fill(o, l, q, dcs[0], dcs[1], slip)
                    out[r] = out.get(r, 0) + 1
                    done = True
                    break
            if not done and _expired(o, l, now):
                with _lock, db.write_lock():
                    con = db.conn()
                    cur = con.execute("UPDATE sim_order SET status='expired', reason=?, updated_at=? WHERE id=? AND status='pending'",
                                      ("day order: its session ended without an eligible observation" if o["tif"] == "day" else f"good-till-cancelled order reached its {GTC_DAYS}-day limit", now_iso(), o["id"]))
                    if cur.rowcount:
                        _release(con, o)
                        out["expired"] += 1
                    con.commit()
        except Exception:
            traceback.print_exc()
    if out["filled"] or out["expired"]:
        for p in {r["profile_id"] for r in db.rows("SELECT DISTINCT profile_id FROM sim_order")} if not pid else {pid}:
            snapshot(p, "orders executed")
    return out


def _expired(o, l, now=None):
    now = now or datetime.now(timezone.utc)
    if o["tif"] == "gtc":
        return bool(o["expires_at"]) and now.isoformat() > o["expires_at"].replace("Z", "+00:00")
    ex = l["exchange_code"]
    if ex not in tradingcal.EXCHANGES or not o["session_date"]:
        return False
    later = db.scalar("SELECT 1 FROM quote WHERE listing_id=? AND accepted=1 AND trade_date>? LIMIT 1", (o["listing_id"], o["session_date"]))
    if later:
        return True
    sd = date.fromisoformat(o["session_date"])
    nxt = None
    for i in range(1, 15):
        ss = tradingcal.session(ex, sd + timedelta(days=i))
        if ss:
            nxt = ss
            break
    return bool(nxt) and now >= nxt[1]


def _fill(o, l, q, px, rule, slip):
    pid = o["profile_id"]
    t = now_iso()
    with _lock, db.write_lock():
        con = db.conn()
        try:
            cur = con.execute("SELECT status FROM sim_order WHERE id=?", (o["id"],)).fetchone()
            if not cur or cur[0] != "pending":
                con.rollback()
                return "skipped"
            qty = D(o["qty"])
            gross = money(qty * px)
            fee = fee_for(pid, l["market"], gross)
            ccy = o["currency"]
            mode = "end-of-day simulation" if q["obs_inferred"] or "end-of-day" in (q["quote_type"] or "") or "list" in (q["quote_type"] or "") else "delayed intraday simulation"
            pos = con.execute("SELECT * FROM sim_position WHERE profile_id=? AND listing_id=?", (pid, o["listing_id"])).fetchone()
            pos = dict(pos) if pos else None
            if o["side"] == "buy":
                _reserve(con, pid, ccy, -D(o["reserved_cash"]))
                cash, res = _wallet(con, pid, ccy)
                if cash - res < gross + fee:
                    con.execute("UPDATE sim_order SET status='rejected', reason=?, updated_at=? WHERE id=?",
                                (f"insufficient {ccy} at the execution price {s(px)} (needed {ms(gross + fee)})", t, o["id"]))
                    con.commit()
                    return "rejected"
                realized, cost_out = None, None
            else:
                held = D(pos["qty"]) if pos else ZERO
                if not pos or held < qty:
                    _release(con, o)
                    con.execute("UPDATE sim_order SET status='rejected', reason=?, updated_at=? WHERE id=?", ("not enough shares held at execution", t, o["id"]))
                    con.commit()
                    return "rejected"
                cost_out = money(D(pos["cost"]) * qty / held) if held else ZERO
                realized = money(gross - fee - cost_out)
            tid = con.execute("""INSERT INTO sim_trade(profile_id,order_id,listing_id,side,qty,price,gross,fee,net,currency,at,quote_id,quote_obs_time,quote_trade_date,quote_provider,quote_type,quote_price,slippage_bps,rule,mode,cost_out,realized)
                                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                              (pid, o["id"], o["listing_id"], o["side"], s(qty), s(px), ms(gross), ms(fee), ms(gross + fee if o["side"] == "buy" else gross - fee), ccy, t,
                               q["id"], q["obs_time"], q["trade_date"], q["provider"], q["quote_type"], s(D(str(q["price"]))), s(slip * 10000), rule, mode,
                               ms(cost_out) if cost_out is not None else None, ms(realized) if realized is not None else None)).lastrowid
            eff = q["trade_date"] or t[:10]
            name = f"{l['ticker']} {s(qty)} @ {s(px)}"
            if o["side"] == "buy":
                _post(con, pid, ccy, "buy", -gross, t, eff, f"Bought {name}", o["listing_id"], o["id"], tid)
                if fee:
                    _post(con, pid, ccy, "fee", -fee, t, eff, f"Fee on buying {l['ticker']} (simulation assumption)", o["listing_id"], o["id"], tid)
                if pos:
                    con.execute("UPDATE sim_position SET qty=?, cost=?, updated_at=? WHERE profile_id=? AND listing_id=?",
                                (s(D(pos["qty"]) + qty), ms(D(pos["cost"]) + gross + fee), t, pid, o["listing_id"]))
                else:
                    con.execute("INSERT INTO sim_position(profile_id,listing_id,currency,qty,reserved_qty,cost,realized,dividends,opened_at,updated_at) VALUES(?,?,?,?, '0', ?, '0', '0', ?, ?)",
                                (pid, o["listing_id"], ccy, s(qty), ms(gross + fee), t, t))
            else:
                _post(con, pid, ccy, "sell", gross, t, eff, f"Sold {name}", o["listing_id"], o["id"], tid)
                if fee:
                    _post(con, pid, ccy, "fee", -fee, t, eff, f"Fee on selling {l['ticker']} (simulation assumption)", o["listing_id"], o["id"], tid)
                con.execute("UPDATE sim_position SET qty=?, reserved_qty=?, cost=?, realized=?, updated_at=? WHERE profile_id=? AND listing_id=?",
                            (s(D(pos["qty"]) - qty), s(max(ZERO, D(pos["reserved_qty"]) - qty)), ms(D(pos["cost"]) - cost_out), ms(D(pos["realized"]) + realized), t, pid, o["listing_id"]))
            con.execute("UPDATE sim_order SET status='filled', filled_at=?, trade_id=?, triggered_at=CASE WHEN type='stop' THEN ? ELSE triggered_at END, updated_at=? WHERE id=?",
                        (t, tid, q["obs_time"], t, o["id"]))
            con.commit()
        except Exception:
            con.rollback()
            raise
    try:
        from . import prices, providers
        if providers.get("yahoo"):
            prices.queue_history(o["listing_id"])      # daily history and corporate actions for the chart and entitlements
    except Exception:
        pass
    return "filled"


# ---------------------------------------------------------------------------------------------- FX conversion
def fx_quote(pid, frm, to, to_amount=None, from_amount=None):
    """Explicit simulated conversion between wallets: mid rate from the stored FX observations, minus the spread
    assumption. Give either the amount wanted in `to` or the amount to spend in `from`."""
    if frm not in CURRENCIES or to not in CURRENCIES or frm == to:
        return None
    a, b = fx_rate(frm), fx_rate(to)
    if not a or not b:
        return None
    mid = b["rate"] / a["rate"]                        # units of `to` per 1 `from`
    spread = D(settings(pid)["fx_spread_pct"]) / 100
    eff = mid * (1 - spread)
    if to_amount is not None:
        to_amount = money(D(to_amount))
        from_amount = (to_amount / eff).quantize(CENT, rounding=ROUND_HALF_UP)
        if money(from_amount * eff) < to_amount:
            from_amount += CENT
    else:
        from_amount = money(D(from_amount))
        to_amount = (from_amount * eff).quantize(CENT, rounding=ROUND_DOWN)
    return {"from": frm, "to": to, "from_amount": ms(from_amount), "to_amount": ms(to_amount), "mid": s(mid.quantize(D("0.000001"))), "rate": s(eff.quantize(D("0.000001"))),
            "spread_pct": s(spread * 100), "sources": [x for x in (a, b) if x["provider"] != "identity"]}


def convert(pid, body):
    ck = (body.get("client_key") or "").strip()[:80] or uuid.uuid4().hex
    occ = f"{pid}:fx:{ck}"
    if db.scalar("SELECT 1 FROM sim_ledger WHERE occurrence_id=?", (occ + ":out",)):
        return {"duplicate": True, "entries": db.rows("SELECT * FROM sim_ledger WHERE occurrence_id IN (?,?)", (occ + ":out", occ + ":in"))}
    qd = fx_quote(pid, body.get("from"), body.get("to"), body.get("to_amount"), body.get("from_amount") if body.get("to_amount") is None else None)
    if not qd:
        raise SimError("no FX rate is stored for this pair")
    if D(qd["from_amount"]) <= 0:
        raise SimError("enter an amount above zero")
    t = now_iso()
    with _lock, db.write_lock():
        con = db.conn()
        try:
            cash, res = _wallet(con, pid, qd["from"])
            if cash - res < D(qd["from_amount"]):
                raise SimError(f"insufficient available {qd['from']}: {ms(cash - res)}")
            meta = {"mid": qd["mid"], "rate": qd["rate"], "spread_pct": qd["spread_pct"], "sources": [{k: (str(v) if isinstance(v, D) else v) for k, v in x.items()} for x in qd["sources"]]}
            note = f"Converted {qd['from_amount']} {qd['from']} -> {qd['to_amount']} {qd['to']} at {qd['rate']} (mid {qd['mid']}, spread {qd['spread_pct']}% simulation assumption)"
            if not _post(con, pid, qd["from"], "fx_out", -D(qd["from_amount"]), t, t[:10], note, occ=occ + ":out", meta=meta):
                con.rollback()
                return {"duplicate": True}
            _post(con, pid, qd["to"], "fx_in", D(qd["to_amount"]), t, t[:10], note, occ=occ + ":in", meta=meta)
            con.commit()
        except Exception:
            con.rollback()
            raise
    snapshot(pid, "currency conversion")
    return {"ok": True, **qd}


# ---------------------------------------------------------------------------------------------- monthly contributions
def occurrence_date(year, month, day):
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def next_occurrence(c, today=None):
    if not c or not int(c["enabled"]) or D(c["amount"]) <= 0:
        return None
    today = today or datetime.now(ZoneInfo(CONTRIB_TZ)).date()
    st = date.fromisoformat(c["start_date"])
    y, m = max(st, today).year, max(st, today).month
    for _ in range(3):
        d = occurrence_date(y, m, int(c["day"]))
        if d >= st and d >= today and not db.scalar("SELECT 1 FROM sim_ledger WHERE occurrence_id=?", (f"{c['profile_id']}:{c['currency']}:{d:%Y-%m}",)):
            return d.isoformat()
        y, m = (y + (m == 12), m % 12 + 1)
    return None


def apply_contributions(pid=None, today=None):
    """Credit every due occurrence once (idempotent by occurrence id), with its intended date."""
    today = today or datetime.now(ZoneInfo(CONTRIB_TZ)).date()
    n = 0
    plans = db.rows("SELECT * FROM sim_contrib WHERE enabled=1" + (" AND profile_id=?" if pid else ""), (pid,) if pid else ())
    for c in plans:
        amt = D(c["amount"])
        if amt <= 0:
            continue
        st = date.fromisoformat(c["start_date"])
        y, m = st.year, st.month
        with _lock, db.write_lock():
            con = db.conn()
            while (y, m) <= (today.year, today.month):
                d = occurrence_date(y, m, int(c["day"]))
                if st <= d <= today:
                    if _post(con, c["profile_id"], c["currency"], "contribution", money(amt), now_iso(), d.isoformat(),
                             f"Monthly virtual contribution for {d:%B %Y} (scheduled {d.isoformat()})", occ=f"{c['profile_id']}:{c['currency']}:{d:%Y-%m}"):
                        n += 1
                y, m = (y + (m == 12), m % 12 + 1)
            con.commit()
    if n:
        for p in {c["profile_id"] for c in plans}:
            snapshot(p, "monthly contribution")
    return n


def set_contribution(pid, ccy, body):
    if ccy not in CURRENCIES:
        raise SimError("unknown wallet")
    amt = dec(body.get("amount"), "amount")
    day = int(body.get("day") or 1)
    if amt is None or amt < 0 or amt > D("100000000"):
        raise SimError("enter an amount of zero or more")
    if not 1 <= day <= 31:
        raise SimError("day of month must be between 1 and 31")
    try:
        start = date.fromisoformat(body.get("start_date") or datetime.now(ZoneInfo(CONTRIB_TZ)).date().isoformat())
    except ValueError:
        raise SimError("start date must be YYYY-MM-DD")
    apply_contributions(pid)                           # occurrences already due are credited under the plan in force
    today = datetime.now(ZoneInfo(CONTRIB_TZ)).date()
    if start < today:
        start = today                                  # changes apply to future contributions only
    with db.write_lock():
        con = db.conn()
        con.execute("UPDATE sim_contrib SET amount=?, day=?, start_date=?, enabled=?, updated_at=? WHERE profile_id=? AND currency=?",
                    (ms(money(amt)), day, start.isoformat(), 1 if body.get("enabled") else 0, now_iso(), pid, ccy))
        con.commit()
    apply_contributions(pid)
    return contributions(pid)


def contributions(pid):
    out = []
    for c in db.rows("SELECT * FROM sim_contrib WHERE profile_id=? ORDER BY currency", (pid,)):
        c["next"] = next_occurrence(c)
        c["credited"] = ms(sum((D(r[0]) for r in db.conn().execute("SELECT amount FROM sim_ledger WHERE profile_id=? AND currency=? AND kind='contribution'", (pid, c["currency"]))), ZERO))
        out.append(c)
    return out


# ---------------------------------------------------------------------------------------------- corporate actions
def _qty_before(pid, lid, d):
    """Shares held at the start of session d, replaying fills (by the session of their observation) and applied splits."""
    events = [(t["quote_trade_date"] or t["at"][:10], 0, t["side"], D(t["qty"])) for t in db.rows("SELECT * FROM sim_trade WHERE profile_id=? AND listing_id=?", (pid, lid))]
    events += [(c["d"], 1, "split", D(json.loads(c["detail"])["ratio"])) for c in db.rows("SELECT * FROM sim_corp WHERE profile_id=? AND listing_id=? AND kind='split' AND status='applied'", (pid, lid))]
    q = ZERO
    for ed, _, kind, v in sorted(events):
        if ed >= d:
            continue
        q = q + v if kind == "buy" else q - v if kind == "sell" else q * v
    return q


def apply_corporate_actions(pid=None):
    """Whole-number splits and cash dividends for shares held before their date; anything else is listed for review."""
    n = 0
    profs = [pid] if pid else [r["id"] for r in db.rows("SELECT id FROM sim_profile")]
    for p in profs:
        for pos in db.rows("SELECT * FROM sim_position WHERE profile_id=?", (p,)):
            first = db.scalar("SELECT MIN(COALESCE(quote_trade_date, substr(at,1,10))) FROM sim_trade WHERE profile_id=? AND listing_id=?", (p, pos["listing_id"]))
            if not first:
                continue
            l = listing(pos["listing_id"])
            today = datetime.now(tradingcal.tz(l["exchange_code"]) if l["exchange_code"] in tradingcal.EXCHANGES else timezone.utc).date().isoformat()
            for a in db.rows("SELECT * FROM corporate_action WHERE listing_id=? AND d>? AND d<=? ORDER BY d", (pos["listing_id"], first, today)):
                if db.scalar("SELECT 1 FROM sim_corp WHERE profile_id=? AND listing_id=? AND d=? AND kind=?", (p, pos["listing_id"], a["d"], a["kind"])):
                    continue
                held = _qty_before(p, pos["listing_id"], a["d"])
                t = now_iso()
                with _lock, db.write_lock():
                    con = db.conn()
                    if a["kind"] == "split":
                        ratio = _clean_ratio(a)
                        if not ratio:
                            con.execute("INSERT OR IGNORE INTO sim_corp(profile_id,listing_id,d,kind,provider,status,detail,at) VALUES(?,?,?,?,?,?,?,?)",
                                        (p, pos["listing_id"], a["d"], "split", a["provider"], "needs review",
                                         json.dumps({"detail": a["detail"], "value": a["value"], "why": "the ratio is not a whole-number split; not applied automatically"}), t))
                        else:
                            add = held * (ratio - 1)
                            cur = dict(con.execute("SELECT * FROM sim_position WHERE profile_id=? AND listing_id=?", (p, pos["listing_id"])).fetchone())
                            con.execute("UPDATE sim_position SET qty=?, reserved_qty=?, updated_at=? WHERE profile_id=? AND listing_id=?",
                                        (s(D(cur["qty"]) + add), s(D(cur["reserved_qty"]) * ratio if held else D(cur["reserved_qty"])), t, p, pos["listing_id"]))
                            for o in con.execute("SELECT * FROM sim_order WHERE profile_id=? AND listing_id=? AND status='pending' AND created_at<?", (p, pos["listing_id"], a["d"])).fetchall():
                                o = dict(o)
                                con.execute("UPDATE sim_order SET qty=?, limit_price=?, stop_price=?, updated_at=?, reason=? WHERE id=?",
                                            (s(D(o["qty"]) * ratio), s(D(o["limit_price"]) / ratio) if o["limit_price"] else None, s(D(o["stop_price"]) / ratio) if o["stop_price"] else None,
                                             t, f"adjusted for the {a['detail']} on {a['d']}", o["id"]))
                            _post(con, p, pos["currency"], "split", ZERO, t, a["d"], f"{l['ticker']}: {a['detail']} - {s(held)} shares became {s(held * ratio)} (cost basis unchanged)",
                                  pos["listing_id"], occ=f"{p}:split:{pos['listing_id']}:{a['d']}", meta={"ratio": s(ratio), "provider": a["provider"]})
                            con.execute("INSERT OR IGNORE INTO sim_corp(profile_id,listing_id,d,kind,provider,status,detail,at) VALUES(?,?,?,?,?,?,?,?)",
                                        (p, pos["listing_id"], a["d"], "split", a["provider"], "applied", json.dumps({"ratio": s(ratio), "held": s(held), "detail": a["detail"]}), t))
                            n += 1
                    elif a["kind"] == "dividend":
                        amt = money(held * D(str(a["value"]))) if held > 0 and a["value"] else ZERO
                        if amt > 0:
                            _post(con, p, pos["currency"], "dividend", amt, t, a["d"],
                                  f"{l['ticker']}: cash dividend {a['value']} per share on {s(held)} shares (credited on the ex-date; the payment date is not available)",
                                  pos["listing_id"], occ=f"{p}:div:{pos['listing_id']}:{a['d']}", meta={"per_share": a["value"], "held": s(held), "provider": a["provider"]})
                            cur = con.execute("SELECT dividends FROM sim_position WHERE profile_id=? AND listing_id=?", (p, pos["listing_id"])).fetchone()
                            con.execute("UPDATE sim_position SET dividends=? WHERE profile_id=? AND listing_id=?", (ms(D(cur[0]) + amt), p, pos["listing_id"]))
                        con.execute("INSERT OR IGNORE INTO sim_corp(profile_id,listing_id,d,kind,provider,status,detail,at) VALUES(?,?,?,?,?,?,?,?)",
                                    (p, pos["listing_id"], a["d"], "dividend", a["provider"], "applied" if amt > 0 else "no entitlement",
                                     json.dumps({"per_share": a["value"], "held": s(held), "amount": ms(amt)}), t))
                        n += 1
                    con.commit()
    return n


def _clean_ratio(a):
    """Yahoo 'Split a:b' -> a/b when both are whole numbers (e.g. 2:1 -> 2, 1:10 -> 0.1)."""
    import re
    m = re.search(r"([\d.]+)\s*:\s*([\d.]+)", a.get("detail") or "")
    if not m:
        return None
    x, y = D(m.group(1)), D(m.group(2))
    if x <= 0 or y <= 0 or x != x.to_integral_value() or y != y.to_integral_value():
        return None
    return x / y


# ---------------------------------------------------------------------------------------------- watchlist, notes
def watch(pid, lid, on, quiet=False):
    with db.write_lock():
        con = db.conn()
        if on:
            con.execute("INSERT OR IGNORE INTO sim_watch(profile_id,listing_id,added_at) VALUES(?,?,?)", (pid, lid, now_iso()))
        else:
            con.execute("DELETE FROM sim_watch WHERE profile_id=? AND listing_id=?", (pid, lid))
        con.commit()
    return {"listing_id": lid, "watching": bool(on)}


def set_note(pid, lid, text):
    text = (text or "").strip()[:4000]
    with db.write_lock():
        con = db.conn()
        if not con.execute("SELECT 1 FROM sim_position WHERE profile_id=? AND listing_id=?", (pid, lid)).fetchone():
            raise SimError("notes are attached to positions you hold or have held")
        con.execute("UPDATE sim_position SET note=?, note_at=? WHERE profile_id=? AND listing_id=?", (text or None, now_iso() if text else None, pid, lid))
        con.commit()
    return {"note": text or None}


# ---------------------------------------------------------------------------------------------- valuation
def _holdings(pid):
    out = []
    for p in db.rows("""SELECT p.*, l.ticker, l.exchange_code, l.issuer_id, i.name, i.sector, e.short exchange_short FROM sim_position p
                        JOIN listing l ON l.id=p.listing_id JOIN issuer i ON i.id=l.issuer_id LEFT JOIN exchange e ON e.code=l.exchange_code WHERE p.profile_id=?""", (pid,)):
        q = latest_quote(p["listing_id"])
        qty = D(p["qty"])
        px = D(str(q["price"])) if q else None
        val = qty * px if px is not None else None
        cost = D(p["cost"])
        p.update(market=p["exchange_code"][:2], qty=s(qty), price=s(px) if px is not None else None, value=ms(val) if val is not None else None,
                 avg_cost=s((cost / qty).quantize(D("0.0001"))) if qty else None, unrealized=ms(val - cost) if val is not None and qty else None,
                 unrealized_pct=s(((val - cost) / cost * 100).quantize(D("0.01"))) if val is not None and cost else None,
                 quote=q and {"obs_time": q["obs_time"], "trade_date": q["trade_date"], "quote_type": q["quote_type"], "provider": q["provider"], "state": q.get("state"),
                              "obs_inferred": q["obs_inferred"], "change_pct": q.get("change_pct"), "stale": q.get("stale")},
                 sellable=s(qty - D(p["reserved_qty"])), open=qty > 0)
        out.append(p)
    return out


def summary(pid, rc=None):
    ensure_profile(pid) if pid == PROFILE else None
    st = settings(pid)
    rc = rc if rc in CURRENCIES else st["reporting_currency"]
    rates = {c: fx_rate(c) for c in CURRENCIES}
    limits = []
    wallets = []
    for w in db.rows("SELECT * FROM sim_wallet WHERE profile_id=? ORDER BY CASE currency WHEN 'EGP' THEN 0 WHEN 'SAR' THEN 1 WHEN 'AED' THEN 2 ELSE 3 END", (pid,)):
        flows = {r["kind"]: _sum_dec(pid, w["currency"], r["kind"]) for r in db.rows("SELECT DISTINCT kind FROM sim_ledger WHERE profile_id=? AND currency=?", (pid, w["currency"]))}
        wallets.append({"currency": w["currency"], "cash": w["cash"], "reserved": w["reserved"], "available": ms(D(w["cash"]) - D(w["reserved"])),
                        "contributed": ms(flows.get("initial", ZERO) + flows.get("contribution", ZERO)), "fx_net": ms(flows.get("fx_in", ZERO) + flows.get("fx_out", ZERO)),
                        "dividends": ms(flows.get("dividend", ZERO)), "fees": ms(-flows.get("fee", ZERO))})
    hold = _holdings(pid)
    by = {"market": {}, "currency": {}, "sector": {}, "company": {}}
    tot_cash = tot_hold = tot_contrib = tot_real = tot_unreal = tot_cost = ZERO
    for w in wallets:
        c = convert_value(D(w["cash"]), w["currency"], rc, rates)
        k = convert_value(D(w["contributed"]), w["currency"], rc, rates)
        if c is None:
            limits.append(f"no FX rate for {w['currency']}: its cash is left out of the {rc} total")
            continue
        w["cash_rc"] = ms(c)
        tot_cash += c
        tot_contrib += k
        by["currency"][w["currency"]] = by["currency"].get(w["currency"], ZERO) + c
    for h in hold:
        r = convert_value(D(h["realized"]) + D(h["dividends"]), h["currency"], rc, rates)
        tot_real += r or ZERO
        if not h["open"]:
            continue
        if h["value"] is None:
            limits.append(f"{h['ticker']}: no price observation - its {h['qty']} shares are not valued (left out of net worth, not counted as zero)")
            continue
        v = convert_value(D(h["value"]), h["currency"], rc, rates)
        if v is None:
            limits.append(f"{h['ticker']}: no FX rate for {h['currency']} - left out of the {rc} total")
            continue
        if h["quote"] and h["quote"]["state"] and h["quote"]["state"]["state"] in ("stale", "unavailable"):
            limits.append(f"{h['ticker']}: priced from a stale observation ({h['quote']['trade_date']})")
        h["value_rc"] = ms(v)
        tot_hold += v
        tot_cost += convert_value(D(h["cost"]), h["currency"], rc, rates)
        tot_unreal += v - convert_value(D(h["cost"]), h["currency"], rc, rates)
        for dim, key in (("market", h["market"]), ("currency", h["currency"]), ("sector", h["sector"] or "Unclassified"), ("company", f"{h['ticker']} · {h['name']}")):
            by[dim][key] = by[dim].get(key, ZERO) + v
    for w in wallets:                                   # cash belongs to its market for the market split
        if w.get("cash_rc"):
            mk = {v: k for k, v in MARKET_CCY.items()}.get(w["currency"])
            by["market"][f"{mk} cash"] = D(w["cash_rc"])
    nw = tot_cash + tot_hold
    for h in hold:
        if h.get("value_rc") and tot_hold:
            h["weight_pct"] = s((D(h["value_rc"]) / tot_hold * 100).quantize(D("0.1")))
            h["nw_pct"] = s((D(h["value_rc"]) / nw * 100).quantize(D("0.1"))) if nw else None
    gain = nw - tot_contrib
    perf = _dietz(pid, rc, rates, nw)
    open_h = [h for h in hold if h["open"] and h.get("value_rc")]
    top = max(open_h, key=lambda h: D(h["value_rc"]), default=None)
    conc = None
    if top and nw:
        share = D(top["value_rc"]) / nw * 100
        hhi = sum((D(h["value_rc"]) / tot_hold) ** 2 for h in open_h) if tot_hold else ZERO
        conc = {"top": f"{top['ticker']} · {top['name']}", "top_listing": top["listing_id"], "top_pct_net_worth": s(share.quantize(D("0.1"))),
                "positions": len(open_h), "effective_positions": s((1 / hhi).quantize(D("0.1"))) if hhi else None,
                "level": "high" if share > 25 else "moderate" if share > 15 else "low"}
    return {
        "profile": db.row("SELECT id, name, created_at FROM sim_profile WHERE id=?", (pid,)), "reporting_currency": rc, "valued_at": now_iso(),
        "net_worth": ms(nw), "cash": ms(tot_cash), "holdings_value": ms(tot_hold), "holdings_cost": ms(tot_cost), "contributions": ms(tot_contrib),
        "investment_gain": ms(gain), "unrealized": ms(tot_unreal), "realized": ms(tot_real), "performance": perf,
        "wallets": wallets, "holdings": hold, "allocation": {k: sorted(([n, ms(v)] for n, v in d.items()), key=lambda x: -D(x[1])) for k, d in by.items()},
        "fx": {c: (r and {"rate_per_usd": s(r["rate"]), "provider": r["provider"], "obs_time": r["obs_time"], "rate_type": r["rate_type"], "source_url": r["source_url"]}) for c, r in rates.items()},
        "limitations": limits, "concentration": conc,
        "open_orders": [order_view(o) for o in db.rows("SELECT * FROM sim_order WHERE profile_id=? AND status='pending' ORDER BY created_at DESC", (pid,))],
        "contributions_plan": contributions(pid), "settings": st,
        "corporate_actions": db.rows("""SELECT c.*, l.ticker FROM sim_corp c JOIN listing l ON l.id=c.listing_id WHERE c.profile_id=? ORDER BY c.d DESC LIMIT 30""", (pid,)),
        "holdings_news": _holdings_news([h for h in hold if h["open"]]),
    }


def _holdings_news(hold):
    """What changed at the companies held: their announcements and news, newest first."""
    if not hold:
        return []
    ids = list({h["issuer_id"] for h in hold})
    tick = {h["issuer_id"]: h["ticker"] for h in hold}
    rows = db.rows(f"""SELECT issuer_id, title, url, publisher, published_at, kind FROM news_item WHERE issuer_id IN ({",".join("?" * len(ids))})
                       ORDER BY COALESCE(published_at, retrieved_at) DESC LIMIT 12""", ids)
    for r in rows:
        r["ticker"] = tick.get(r["issuer_id"])
    return rows


def _sum_dec(pid, ccy, kind):
    return sum((D(r[0]) for r in db.conn().execute("SELECT amount FROM sim_ledger WHERE profile_id=? AND currency=? AND kind=?", (pid, ccy, kind))), ZERO)


def _dietz(pid, rc, rates, nw):
    """Modified Dietz return since the account started, in the reporting currency at current FX (see module doc)."""
    created = db.scalar("SELECT created_at FROM sim_profile WHERE id=?", (pid,))
    if not created:
        return None
    t0 = datetime.fromisoformat(created.replace("Z", "+00:00"))
    t1 = datetime.now(timezone.utc)
    span = max((t1 - t0).total_seconds(), 1)
    flows = db.rows("SELECT currency, amount, at, effective_date, kind FROM sim_ledger WHERE profile_id=? AND kind IN ('initial','contribution')", (pid,))
    tot = wsum = ZERO
    for f in flows:
        v = convert_value(D(f["amount"]), f["currency"], rc, rates)
        if v is None:
            continue
        ft = datetime.fromisoformat(f["at"].replace("Z", "+00:00"))
        w = D(str(max(0.0, min(1.0, (t1 - ft).total_seconds() / span))))
        tot += v
        wsum += v * w
    if wsum <= 0:
        return None
    gain = nw - tot
    return {"method": "Modified Dietz since the account started", "return_pct": s((gain / wsum * 100).quantize(D("0.01"))), "gain": ms(gain),
            "weighted_capital": ms(wsum), "since": created}


def snapshot(pid, reason):
    """Per-currency cash, holdings value and contributions in local currency (converted when the chart is drawn)."""
    try:
        data = {}
        for w in db.rows("SELECT * FROM sim_wallet WHERE profile_id=?", (pid,)):
            data[w["currency"]] = {"cash": w["cash"], "holdings": "0", "contributed": ms(_sum_dec(pid, w["currency"], "initial") + _sum_dec(pid, w["currency"], "contribution")), "unpriced": 0}
        for h in _holdings(pid):
            if not h["open"]:
                continue
            d_ = data.setdefault(h["currency"], {"cash": "0", "holdings": "0", "contributed": "0", "unpriced": 0})
            if h["value"] is None:
                d_["unpriced"] += 1
            else:
                d_["holdings"] = ms(D(d_["holdings"]) + D(h["value"]))
        with db.write_lock():
            con = db.conn()
            con.execute("INSERT INTO sim_snapshot(profile_id,at,reason,data) VALUES(?,?,?,?)", (pid, now_iso(), reason, json.dumps(data)))
            con.commit()
    except Exception:
        traceback.print_exc()


def history(pid, rc=None):
    st = settings(pid)
    rc = rc if rc in CURRENCIES else st["reporting_currency"]
    rates = {c: fx_rate(c) for c in CURRENCIES}
    out = []
    for r in db.rows("SELECT at, reason, data FROM sim_snapshot WHERE profile_id=? ORDER BY at, id", (pid,)):
        d = json.loads(r["data"])
        nw = ct = ZERO
        for ccy, v in d.items():
            a = convert_value(D(v["cash"]) + D(v["holdings"]), ccy, rc, rates)
            b = convert_value(D(v["contributed"]), ccy, rc, rates)
            nw += a or ZERO
            ct += b or ZERO
        out.append({"at": r["at"], "reason": r["reason"], "net_worth": ms(nw), "contributions": ms(ct)})
    return {"reporting_currency": rc, "points": out, "basis": "recorded simulation snapshots, converted at current FX rates"}


# ---------------------------------------------------------------------------------------------- position detail
def position(pid, lid):
    l = listing(lid)
    hs = {h["listing_id"]: h for h in _holdings(pid)}
    h = hs.get(lid)
    sm = summary(pid)
    if h and h.get("value_rc") and D(sm["net_worth"]):
        h["nw_pct"] = s((D(h["value_rc"]) / D(sm["net_worth"]) * 100).quantize(D("0.1")))
    orders = [order_view(o) for o in db.rows("SELECT * FROM sim_order WHERE profile_id=? AND listing_id=? ORDER BY created_at DESC", (pid, lid))]
    trades = db.rows("SELECT * FROM sim_trade WHERE profile_id=? AND listing_id=? ORDER BY at", (pid, lid))
    cash = db.rows("SELECT * FROM sim_ledger WHERE profile_id=? AND listing_id=? ORDER BY at DESC, id DESC", (pid, lid))
    from . import analytics
    splits = db.rows("SELECT d, value FROM corporate_action WHERE listing_id=? AND kind='split'", (lid,))
    markers = []
    for t in trades:
        d0 = t["quote_trade_date"] or t["at"][:10]
        f = analytics.split_factor(splits, d0)         # same adjustment as the chart's closes
        markers.append({"d": d0, "kind": t["side"], "v": float(D(t["price"]) / D(str(f))), "label": f"{'Bought' if t['side'] == 'buy' else 'Sold'} {t['qty']} @ {t['price']} {t['currency']}" + (f" (chart-adjusted {float(D(t['price']) / D(str(f))):.4g} after later splits)" if f != 1 else "")})
    news = db.rows("SELECT title, url, publisher, published_at, kind FROM news_item WHERE issuer_id=? ORDER BY COALESCE(published_at, retrieved_at) DESC LIMIT 12", (l["issuer_id"],))
    if len(news) < 6:
        nm = (l["ticker"] or "").upper()
        if nm:
            news += db.rows("""SELECT title, url, publisher, published_at, kind FROM news_item WHERE issuer_id IS NULL AND market=? AND (title LIKE ? OR title LIKE ?)
                               ORDER BY COALESCE(published_at, retrieved_at) DESC LIMIT 8""", (l["market"], f"%({nm}.%", f"%{(l['issuer_name'] or '')[:18]}%"))
    acts = db.rows("SELECT d, kind, value, detail, provider FROM corporate_action WHERE listing_id=? ORDER BY d DESC LIMIT 12", (lid,))
    sim_acts = db.rows("SELECT * FROM sim_corp WHERE profile_id=? AND listing_id=? ORDER BY d DESC", (pid, lid))
    q = latest_quote(lid)
    return {"listing": {k: l[k] for k in ("id", "ticker", "isin", "issuer_id", "issuer_name", "name_ar", "sector", "exchange_code", "exchange_short", "exchange_name", "currency", "market")},
            "position": h, "orders": orders, "trades": trades, "cash": cash, "markers": markers, "news": news, "corporate_actions": acts, "sim_actions": sim_acts,
            "quote": q and {k: q.get(k) for k in ("price", "prev_close", "change", "change_pct", "obs_time", "trade_date", "quote_type", "provider", "obs_inferred", "state", "source_url", "retrieved_at")},
            "watching": bool(db.scalar("SELECT 1 FROM sim_watch WHERE profile_id=? AND listing_id=?", (pid, lid))), "reporting_currency": sm["reporting_currency"],
            "net_worth": sm["net_worth"], "policy": fill_policy_text(l, q)}


def activity(pid, limit=40):
    items = [{"at": r["at"], "kind": r["kind"], "currency": r["currency"], "amount": r["amount"], "text": r["note"], "listing_id": r["listing_id"], "effective_date": r["effective_date"]}
             for r in db.rows("SELECT * FROM sim_ledger WHERE profile_id=? AND kind NOT IN ('fee') ORDER BY at DESC, id DESC LIMIT ?", (pid, limit))]
    for o in db.rows("SELECT * FROM sim_order WHERE profile_id=? ORDER BY updated_at DESC LIMIT ?", (pid, limit)):
        o = order_view(o)
        if o["status"] != "filled":
            items.append({"at": o["updated_at"], "kind": "order_" + o["status"], "listing_id": o["listing_id"],
                          "text": f"{o['side'].title()} {o['qty']} {o['ticker']} · {o['type']}{' ' + o['limit_price'] if o['limit_price'] else ''}{' stop ' + o['stop_price'] if o['stop_price'] else ''} · {o['status']}{': ' + o['reason'] if o['reason'] else ''}"})
    return sorted(items, key=lambda x: x["at"], reverse=True)[:limit]


def ledger(pid, currency=None, limit=300):
    return db.rows("SELECT * FROM sim_ledger WHERE profile_id=?" + (" AND currency=?" if currency else "") + " ORDER BY at DESC, id DESC LIMIT ?",
                   (pid, currency, limit) if currency else (pid, limit))


def watchlist(pid):
    out = []
    for w in db.rows("""SELECT w.listing_id, l.ticker, l.exchange_code, l.currency, l.issuer_id, i.name FROM sim_watch w JOIN listing l ON l.id=w.listing_id
                        JOIN issuer i ON i.id=l.issuer_id WHERE w.profile_id=? ORDER BY w.added_at DESC""", (pid,)):
        q = latest_quote(w["listing_id"])
        w["quote"] = q and {"price": q["price"], "change_pct": q.get("change_pct"), "trade_date": q["trade_date"], "state": q.get("state")}
        w["held"] = bool(db.scalar("SELECT 1 FROM sim_position WHERE profile_id=? AND listing_id=? AND CAST(qty AS REAL)>0", (pid, w["listing_id"])))
        out.append(w)
    return out


# ---------------------------------------------------------------------------------------------- background loop
_started = False
_last_refresh = {}
REFRESH_EVERY = 180                     # pending orders in an open session: ask the price service for a new observation


def tick():
    """One pass: contributions (with catch-up), corporate actions, pending orders, daily snapshot."""
    apply_contributions()
    apply_corporate_actions()
    r = evaluate()
    for p in db.rows("SELECT id FROM sim_profile WHERE is_test=0"):
        last = db.scalar("SELECT MAX(at) FROM sim_snapshot WHERE profile_id=?", (p["id"],))
        if not last or last[:10] < now_iso()[:10]:
            snapshot(p["id"], "daily valuation")
    _request_quotes()
    return r


def _request_quotes():
    """Listings with pending orders whose market is open: a light price refresh every few minutes (the same
    independent price service; never financial extraction)."""
    try:
        from . import prices
        ids = [r["listing_id"] for r in db.rows("SELECT DISTINCT listing_id FROM sim_order WHERE status='pending'")]
        by_ex = {}
        for lid in ids:
            ex = db.scalar("SELECT exchange_code FROM listing WHERE id=?", (lid,))
            if ex in tradingcal.EXCHANGES and tradingcal.status(ex)["state"] == "open":
                by_ex.setdefault(ex, []).append(lid)
        for ex, ls in by_ex.items():
            if time.time() - _last_refresh.get(ex, 0) >= REFRESH_EVERY:
                _last_refresh[ex] = time.time()
                prices.refresh_listings(ls[:40], "simulation")
    except Exception:
        traceback.print_exc()


def _loop():
    time.sleep(8)
    while True:
        try:
            tick()
        except Exception:
            traceback.print_exc()
        time.sleep(30)


def start_background():
    global _started
    if _started:
        return
    _started = True
    try:
        ensure_profile()
    except Exception:
        traceback.print_exc()
    threading.Thread(target=_loop, daemon=True, name="simulation").start()
