"""Investment simulations: named simulations with per-market wallets, simulated orders and fills, monthly
contributions, valuation history.

Everything here is simulated. No order leaves the application; fills are decided from the price service's stored
observations (quote table) under the rules below, and every fill records the observation that supports it.

Simulations (sim_profile rows; the table name is historical)
  A local, single-user application: every simulation belongs to the local user ('local'). A simulation is a
  'draft' (setup only: no wallets, no money, no orders, no scheduled deposits) until "Start Simulation" activates it
  atomically: status draft -> active, start time recorded, each selected market's wallet funded once (ledger
  occurrence id <sim>:initial:<base currency>). Opening budgets stay as those initial ledger entries; later cash
  adjustments are dated 'deposit' / 'withdrawal' entries. Settings and contribution changes apply prospectively and are
  written to sim_audit. Each simulation has its own wallets, positions, orders, trades, ledger, contributions,
  snapshots, watchlist and settings; market observations are shared.
Wallets
  One wallet per selected market (EG, SA, AE, US), base currency EGP / SAR / AED / USD. A wallet can hold a currency
  sub-balance (e.g. USD inside the UAE wallet for a USD-quoted Nasdaq Dubai listing), funded only by an explicit
  conversion inside that wallet. Money never moves between markets implicitly: a listing trades from the wallet of
  its own market, in its trading currency.
Money
  Decimal arithmetic throughout; amounts are stored as decimal text. Cash amounts are rounded to 0.01 (half up) when
  they enter the ledger; prices keep the precision of the observation.
Fill policy (simulated execution)
  - An order can only be filled by an observation made AFTER it was submitted (obs_time > created_at) for the same
    listing, accepted by the price service, in the listing's trading currency.
  - Delayed intraday observations (e.g. EGX market watch, ~15 min behind) fill at the observed price; end-of-day
    sources (session date only) fill at that session's close and are labelled 'end-of-day simulation'. Daily high/low
    are never used: the order in which prices traded is unknown.
  - Market: first eligible observation. Limit buy: observed price <= limit; limit sell: >= limit; at the observed
    price. Stop: triggers when an observation reaches the stop and fills at that observation's price (a gap through
    the stop fills at the gapped price).
  - Full fills only; no bid/ask spread (none published); slippage and fees are simulation assumptions per simulation.
  - Day orders live for one session (today's if submitted before the close, else the next); good-till-cancelled
    orders 90 days. Orders are evaluated by a background loop (this module), never by opening a page.
Holdings
  Cash-funded long positions; whole shares (a fractional remainder from a split can only be sold as 'sell all').
  Average-cost method: cost basis includes buy fees; a sale removes cost in proportion to the shares sold.
Corporate actions (first version)
  Whole-number splits from the stored provider history are applied to shares held before the split date (cost basis
  unchanged; pending orders adjusted). Cash dividends are credited on the ex-date (payment date not available).
  Anything else is listed for review, not applied.
Contributions
  Per market wallet, in its base currency: amount, day of month, start date, enabled (default off). Credited at 00:00
  Asia/Riyadh on the scheduled day; a day beyond the month's end uses the last day. Occurrence id
  <sim>:<base currency>:YYYY-MM makes every month credited once, also after restarts; missed months are applied
  once on resume with their intended dates.
Performance
  Investment gain = value - net contributions (opening budget + contributions + deposits - withdrawals), both at the
  same current FX rates. Return % = Modified Dietz since the simulation started.
"""
import calendar
import json
import re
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
USER = "local"
MARKETS = ["EG", "SA", "AE", "US"]
MARKET_CCY = {"EG": "EGP", "SA": "SAR", "AE": "AED", "US": "USD"}
CCY_MARKET = {v: k for k, v in MARKET_CCY.items()}
MARKET_NAME = {"EG": "Egypt", "SA": "Saudi Arabia", "AE": "UAE", "US": "USA"}
CURRENCIES = list(CCY_MARKET)
SUGGESTED = {"EG": "100000", "SA": "25000", "AE": "25000", "US": "5000"}
INITIAL = {MARKET_CCY[m]: D(v) for m, v in SUGGESTED.items()}      # kept for compatibility (suggested budgets)
CONTRIB_TZ = "Asia/Riyadh"
GTC_DAYS = 90
MARKET_BUFFER = D("0.05")
PROFILE = None                                                       # no implicit simulation any more
DEFAULT_SETTINGS = {
    "reporting_currency": "USD",
    "fees": {"EG": {"pct": "0.10", "min": "0"}, "SA": {"pct": "0.10", "min": "0"}, "AE": {"pct": "0.10", "min": "0"}, "US": {"pct": "0", "min": "0"}},
    "slippage_bps": "0",
    "fx_spread_pct": "0.25",
}
DEFAULT_SETTINGS_JSON = json.dumps(DEFAULT_SETTINGS)

SCHEMA = """
CREATE TABLE IF NOT EXISTS sim_profile (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL, settings TEXT NOT NULL DEFAULT '{}', is_test INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sim_wallet (
  profile_id TEXT NOT NULL REFERENCES sim_profile(id), currency TEXT NOT NULL,
  cash TEXT NOT NULL DEFAULT '0', reserved TEXT NOT NULL DEFAULT '0', created_at TEXT NOT NULL, PRIMARY KEY (profile_id, currency)
);
CREATE TABLE IF NOT EXISTS sim_wallet_m (
  profile_id TEXT NOT NULL REFERENCES sim_profile(id), market TEXT NOT NULL, currency TEXT NOT NULL,
  cash TEXT NOT NULL DEFAULT '0',          -- all cash of this currency in this market's wallet, reserved part included
  reserved TEXT NOT NULL DEFAULT '0',      -- reserved for open buy orders (part of cash, never counted twice)
  created_at TEXT NOT NULL, PRIMARY KEY (profile_id, market, currency)
);
CREATE TABLE IF NOT EXISTS sim_ledger (
  id INTEGER PRIMARY KEY, profile_id TEXT NOT NULL, currency TEXT NOT NULL,
  kind TEXT NOT NULL,                      -- initial | contribution | deposit | withdrawal | buy | sell | fee | dividend | fx_out | fx_in | split
  amount TEXT NOT NULL, balance_after TEXT NOT NULL,
  listing_id INTEGER, order_id TEXT, trade_id INTEGER,
  occurrence_id TEXT UNIQUE,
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
  status TEXT NOT NULL, currency TEXT NOT NULL, reserved_cash TEXT NOT NULL DEFAULT '0', ref_price TEXT, ref_quote TEXT,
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
CREATE TABLE IF NOT EXISTS sim_contrib_m (
  profile_id TEXT NOT NULL, market TEXT NOT NULL, amount TEXT NOT NULL DEFAULT '0', day INTEGER NOT NULL DEFAULT 1,
  start_date TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL, PRIMARY KEY (profile_id, market)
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
CREATE TABLE IF NOT EXISTS sim_audit (
  id INTEGER PRIMARY KEY, profile_id TEXT NOT NULL, at TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT
);
CREATE INDEX IF NOT EXISTS ix_sim_audit ON sim_audit(profile_id, at);
"""

SIM_COLS = {"owner": "TEXT NOT NULL DEFAULT 'local'", "status": "TEXT NOT NULL DEFAULT 'active'", "markets": "TEXT", "started_at": "TEXT",
            "setup": "TEXT", "updated_at": "TEXT", "archived": "INTEGER NOT NULL DEFAULT 0"}


def migrate(c):
    """v1 (one auto-funded 'local' simulation, one wallet per currency) -> v2 (named simulations, per-market wallets).
    Repeatable: every step only fills what is missing; nothing is deleted (the v1 tables stay as they were)."""
    have = {r[1] for r in c.execute("PRAGMA table_info(sim_profile)")}
    for k, t in SIM_COLS.items():
        if k not in have:
            c.execute(f"ALTER TABLE sim_profile ADD COLUMN {k} {t}")
    for tbl in ("sim_ledger", "sim_order", "sim_position"):
        if "market" not in {r[1] for r in c.execute(f"PRAGMA table_info({tbl})")}:
            c.execute(f"ALTER TABLE {tbl} ADD COLUMN market TEXT")
    cm = " ".join(f"WHEN '{k}' THEN '{v}'" for k, v in CCY_MARKET.items())
    # v1 money sat in one wallet per currency: each becomes the wallet of the market whose base currency it is
    c.execute(f"""INSERT OR IGNORE INTO sim_wallet_m(profile_id,market,currency,cash,reserved,created_at)
                  SELECT profile_id, CASE currency {cm} END, currency, cash, reserved, created_at FROM sim_wallet WHERE currency IN ({",".join("'" + x + "'" for x in CURRENCIES)})""")
    c.execute(f"UPDATE sim_ledger SET market=CASE currency {cm} END WHERE market IS NULL")
    c.execute(f"UPDATE sim_order SET market=CASE currency {cm} END WHERE market IS NULL")
    c.execute(f"UPDATE sim_position SET market=CASE currency {cm} END WHERE market IS NULL")
    c.execute(f"""INSERT OR IGNORE INTO sim_contrib_m(profile_id,market,amount,day,start_date,enabled,updated_at)
                  SELECT profile_id, CASE currency {cm} END, amount, day, start_date, enabled, updated_at FROM sim_contrib WHERE currency IN ({",".join("'" + x + "'" for x in CURRENCIES)})""")
    # a v1 conversion between currencies of different markets moved money between what are now separate market
    # wallets: it is kept, labelled as a transfer between wallets (a flow of money for each wallet, not a return)
    for o in c.execute("SELECT occurrence_id, market FROM sim_ledger WHERE kind='fx_out' AND occurrence_id LIKE '%:out'").fetchall():
        i = c.execute("SELECT market FROM sim_ledger WHERE occurrence_id=?", (o[0][:-4] + ":in",)).fetchone()
        if i and i[0] != o[1]:
            c.execute("UPDATE sim_ledger SET kind='transfer_out' WHERE occurrence_id=?", (o[0],))
            c.execute("UPDATE sim_ledger SET kind='transfer_in' WHERE occurrence_id=?", (o[0][:-4] + ":in",))
    for p in c.execute("SELECT id, name, created_at, markets, started_at FROM sim_profile").fetchall():
        if p[3] is None:                           # a v1 simulation: active since it was created, all funded markets
            mk = sorted({r[0] for r in c.execute("SELECT market FROM sim_wallet_m WHERE profile_id=?", (p[0],))}, key=MARKETS.index)
            c.execute("UPDATE sim_profile SET markets=?, started_at=COALESCE(started_at, created_at), status='active', updated_at=?, name=? WHERE id=?",
                      (json.dumps(mk), p[2], "My first simulation" if p[1] == "Local simulation" else p[1], p[0]))
            c.execute("INSERT INTO sim_audit(profile_id,at,kind,detail) VALUES(?,?,?,?)",
                      (p[0], now_iso(), "migrated", json.dumps({"from": "single simulation (v1)", "old_name": p[1], "markets": mk, "started_at": p[2]})))


class SimError(ValueError):
    """A request the simulation refuses (shown to the user as is)."""


_lock = threading.RLock()


def dec(x, what="value"):
    if x is None or x == "":
        return None
    try:
        v = D(str(x).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        raise SimError(f"{what} is not a number")
    if not v.is_finite():
        raise SimError(f"{what} is not a number")
    return v


def money(x):
    return D(x).quantize(CENT, rounding=ROUND_HALF_UP)


def s(x):
    if x is None:
        return None
    if D(x) == 0:
        return "0"
    t = format(D(x), "f")
    return t.rstrip("0").rstrip(".") if "." in t else t


def ms(x):
    return format(money(x), "f")


def _audit(con, sid, kind, detail):
    con.execute("INSERT INTO sim_audit(profile_id,at,kind,detail) VALUES(?,?,?,?)", (sid, now_iso(), kind, json.dumps(detail, default=str)))


# ---------------------------------------------------------------------------------------------- simulations
def sim(sid):
    r = db.row("SELECT * FROM sim_profile WHERE id=?", (sid,))
    if not r:
        raise SimError("simulation not found")
    r["markets"] = json.loads(r["markets"] or "[]")
    r["setup"] = json.loads(r["setup"]) if r.get("setup") else None
    return r


def _require_active(sid):
    r = sim(sid)
    if r["status"] != "active":
        raise SimError("this simulation is a draft: start it before trading")
    return r


def _clean_setup(body, base=None):
    """Validate a setup (draft) body: name, markets with budget and monthly plan, conditions."""
    base = base or {}
    name = (body.get("name", base.get("name")) or "").strip()[:80] or "Untitled simulation"
    mk_in = body.get("markets", base.get("markets")) or {}
    if isinstance(mk_in, list):
        mk_in = {m: {} for m in mk_in}
    markets = {}
    today = datetime.now(ZoneInfo(CONTRIB_TZ)).date().isoformat()
    for m, v in mk_in.items():
        if m not in MARKETS:
            raise SimError(f"unknown market {m}")
        v = v or {}
        budget = dec(v.get("budget", SUGGESTED[m]), f"{MARKET_NAME[m]} starting budget")
        if budget is None or budget <= 0 or budget > D("1000000000"):
            raise SimError(f"{MARKET_NAME[m]}: the starting budget must be above zero")
        mo = v.get("monthly") or {}
        amt = dec(mo.get("amount") or "0", f"{MARKET_NAME[m]} monthly contribution")
        if amt < 0:
            raise SimError(f"{MARKET_NAME[m]}: the monthly contribution cannot be negative")
        day = int(mo.get("day") or 1)
        if not 1 <= day <= 31:
            raise SimError(f"{MARKET_NAME[m]}: day of month must be between 1 and 31")
        sd = mo.get("start_date") or today
        try:
            date.fromisoformat(sd)
        except ValueError:
            raise SimError(f"{MARKET_NAME[m]}: start date must be YYYY-MM-DD")
        markets[m] = {"budget": ms(budget), "monthly": {"amount": ms(amt), "day": day, "start_date": sd, "enabled": bool(mo.get("enabled")) and amt > 0}}
    st = json.loads(DEFAULT_SETTINGS_JSON)
    cond = body.get("settings", base.get("settings")) or {}
    st = _merge_settings(st, cond)
    return {"name": name, "markets": {m: markets[m] for m in MARKETS if m in markets}, "settings": st}


def _merge_settings(st, body):
    if body.get("reporting_currency"):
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
    if body.get("slippage_bps") not in (None, ""):
        v = dec(body["slippage_bps"], "slippage")
        if v < 0 or v > 500:
            raise SimError("slippage must be between 0 and 500 basis points")
        st["slippage_bps"] = s(v)
    if body.get("fx_spread_pct") not in (None, ""):
        v = dec(body["fx_spread_pct"], "FX spread")
        if v < 0 or v > 5:
            raise SimError("FX spread must be between 0% and 5%")
        st["fx_spread_pct"] = s(v)
    return st


def create_draft(body, is_test=False):
    setup = _clean_setup(body)
    sid = "S" + datetime.now(timezone.utc).strftime("%y%m%d%H%M%S") + uuid.uuid4().hex[:4]
    t = now_iso()
    with db.write_lock():
        con = db.conn()
        con.execute("INSERT INTO sim_profile(id,name,created_at,settings,is_test,owner,status,markets,setup,updated_at) VALUES(?,?,?,?,?,?, 'draft', ?, ?, ?)",
                    (sid, setup["name"], t, json.dumps(setup["settings"]), 1 if is_test else 0, USER, json.dumps(list(setup["markets"])), json.dumps(setup), t))
        _audit(con, sid, "draft_created", {"name": setup["name"]})
        con.commit()
    return sim(sid)


def update_draft(sid, body):
    r = sim(sid)
    if r["status"] != "draft":
        raise SimError("only a draft's setup can be edited; an active simulation changes through its wallets and settings")
    setup = _clean_setup(body, r["setup"] or {})
    with db.write_lock():
        con = db.conn()
        con.execute("UPDATE sim_profile SET name=?, markets=?, setup=?, settings=?, updated_at=? WHERE id=? AND status='draft'",
                    (setup["name"], json.dumps(list(setup["markets"])), json.dumps(setup), json.dumps(setup["settings"]), now_iso(), sid))
        con.commit()
    return sim(sid)


def delete_draft(sid):
    r = sim(sid)
    if r["status"] != "draft":
        raise SimError("only drafts can be deleted")
    with db.write_lock():
        con = db.conn()
        con.execute("DELETE FROM sim_audit WHERE profile_id=?", (sid,))
        con.execute("DELETE FROM sim_profile WHERE id=? AND status='draft'", (sid,))
        con.commit()
    return {"deleted": sid}


def start(sid):
    """Activate a draft: start time, one funded wallet per selected market (exactly once), contribution plans.
    A second call (double click, retried request) finds the simulation active and changes nothing."""
    with _lock, db.write_lock():
        con = db.conn()
        try:
            r = con.execute("SELECT * FROM sim_profile WHERE id=?", (sid,)).fetchone()
            if not r:
                raise SimError("simulation not found")
            if r["status"] == "active":
                con.rollback()
                return {**sim(sid), "already_started": True}
            setup = json.loads(r["setup"] or "{}")
            if not setup.get("markets"):
                raise SimError("select at least one market before starting")
            t = now_iso()
            if not con.execute("UPDATE sim_profile SET status='active', started_at=?, updated_at=?, markets=?, settings=? WHERE id=? AND status='draft'",
                               (t, t, json.dumps(list(setup["markets"])), json.dumps(setup["settings"]), sid)).rowcount:
                con.rollback()
                return {**sim(sid), "already_started": True}
            today = datetime.now(ZoneInfo(CONTRIB_TZ)).date()
            for m, v in setup["markets"].items():
                ccy = MARKET_CCY[m]
                con.execute("INSERT OR IGNORE INTO sim_wallet_m(profile_id,market,currency,cash,reserved,created_at) VALUES(?,?,?, '0', '0', ?)", (sid, m, ccy, t))
                _post(con, sid, m, ccy, "initial", money(D(v["budget"])), t, t[:10], f"Opening budget - {MARKET_NAME[m]} wallet", occ=f"{sid}:initial:{ccy}")
                mo = v["monthly"]
                sd = max(date.fromisoformat(mo["start_date"]), today).isoformat()
                con.execute("INSERT OR REPLACE INTO sim_contrib_m(profile_id,market,amount,day,start_date,enabled,updated_at) VALUES(?,?,?,?,?,?,?)",
                            (sid, m, mo["amount"], int(mo["day"]), sd, 1 if mo["enabled"] else 0, t))
            _audit(con, sid, "started", {"markets": setup["markets"], "settings": setup["settings"]})
            con.commit()
        except Exception:
            con.rollback()
            raise
    snapshot(sid, "simulation started")
    apply_contributions(sid)
    return sim(sid)


def rename(sid, name):
    name = (name or "").strip()[:80]
    if not name:
        raise SimError("enter a name")
    r = sim(sid)
    with db.write_lock():
        con = db.conn()
        con.execute("UPDATE sim_profile SET name=?, updated_at=? WHERE id=?", (name, now_iso(), sid))
        _audit(con, sid, "renamed", {"from": r["name"], "to": name})
        con.commit()
    return sim(sid)


def duplicate(sid):
    """A new draft with the same markets, opening budgets, contribution plans and conditions; nothing else."""
    r = sim(sid)
    if r["status"] == "draft":
        setup = dict(r["setup"] or {})
    else:
        mk = {}
        for m in r["markets"]:
            init = db.scalar("SELECT amount FROM sim_ledger WHERE profile_id=? AND kind='initial' AND market=?", (sid, m)) or SUGGESTED[m]
            c = db.row("SELECT * FROM sim_contrib_m WHERE profile_id=? AND market=?", (sid, m)) or {}
            mk[m] = {"budget": init, "monthly": {"amount": c.get("amount", "0"), "day": c.get("day", 1), "start_date": None, "enabled": bool(c.get("enabled"))}}
        setup = {"markets": mk, "settings": settings(sid)}
    setup["name"] = f"Copy of {r['name']}"[:80]
    return create_draft(setup, is_test=bool(r["is_test"]))


def simulations(owner=USER, include_test=False):
    out = []
    for r in db.rows("SELECT * FROM sim_profile WHERE owner=?" + ("" if include_test else " AND is_test=0") + " ORDER BY status='draft', COALESCE(started_at, created_at) DESC", (owner,)):
        r["markets"] = json.loads(r["markets"] or "[]")
        card = {k: r[k] for k in ("id", "name", "status", "markets", "created_at", "started_at", "updated_at")}
        if r["status"] == "active":
            try:
                sm = summary(r["id"])
                card.update(reporting_currency=sm["reporting_currency"], value=sm["net_worth"], contributions=sm["contributions"], gain=sm["investment_gain"],
                            return_pct=(sm["performance"] or {}).get("return_pct"), positions=len([h for h in sm["holdings"] if h["open"]]), open_orders=len(sm["open_orders"]),
                            limitations=len(sm["limitations"]), spark=[[p["at"][:10], float(p["net_worth"])] for p in history(r["id"])["points"]][-60:])
            except Exception as e:
                card["error"] = str(e)[:120]
        else:
            setup = json.loads(r["setup"] or "{}")
            card["setup"] = setup
        out.append(card)
    return out


# ---------------------------------------------------------------------------------------------- active context
def get_active(owner=USER):
    a = db.kv_get(f"sim_active:{owner}") or {}
    if a.get("sim"):
        r = db.row("SELECT id, name, status, markets FROM sim_profile WHERE id=?", (a["sim"],))
        if r and r["status"] == "active":
            mk = json.loads(r["markets"] or "[]")
            return {"sim": r["id"], "name": r["name"], "markets": mk, "market": a.get("market") if a.get("market") in mk else None}
    return None


def set_active(sid, market=None, owner=USER):
    r = _require_active(sid)
    if market and market not in r["markets"]:
        raise SimError("this simulation has no wallet for that market")
    db.kv_set(f"sim_active:{owner}", {"sim": sid, "market": market, "at": now_iso()})
    return get_active(owner)


# ---------------------------------------------------------------------------------------------- settings (prospective, audited)
def settings(sid):
    r = db.row("SELECT settings FROM sim_profile WHERE id=?", (sid,))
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


def set_settings(sid, body):
    before = settings(sid)
    st = _merge_settings(json.loads(json.dumps(before)), body)
    with db.write_lock():
        con = db.conn()
        con.execute("UPDATE sim_profile SET settings=?, updated_at=? WHERE id=?", (json.dumps(st), now_iso(), sid))
        if st != before:
            _audit(con, sid, "settings", {"before": before, "after": st, "applies": "to estimates and fills from now on"})
        con.commit()
    return st


def fee_for(sid, market, gross):
    f = settings(sid)["fees"].get(market) or {"pct": "0", "min": "0"}
    if gross <= 0:
        return ZERO
    return money(max(D(f["min"]), gross * D(f["pct"]) / 100))


# ---------------------------------------------------------------------------------------------- ledger primitives (inside write_lock)
def _wallet(con, sid, market, ccy, create=False):
    r = con.execute("SELECT cash, reserved FROM sim_wallet_m WHERE profile_id=? AND market=? AND currency=?", (sid, market, ccy)).fetchone()
    if not r:
        if not create:
            return ZERO, ZERO
        con.execute("INSERT OR IGNORE INTO sim_wallet_m(profile_id,market,currency,cash,reserved,created_at) VALUES(?,?,?, '0', '0', ?)", (sid, market, ccy, now_iso()))
        return ZERO, ZERO
    return D(r[0]), D(r[1])


def _post(con, sid, market, ccy, kind, amount, t, eff, note=None, listing_id=None, order_id=None, trade_id=None, occ=None, meta=None):
    """Append a ledger entry and move that wallet balance by the same amount (one transaction; caller commits).
    Returns False when the occurrence id was already posted (idempotent credits)."""
    cash, _ = _wallet(con, sid, market, ccy, create=True)
    after = cash + D(amount)
    cur = con.execute("""INSERT OR IGNORE INTO sim_ledger(profile_id,market,currency,kind,amount,balance_after,listing_id,order_id,trade_id,occurrence_id,effective_date,at,note,meta)
                         VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (sid, market, ccy, kind, ms(amount), ms(after), listing_id, order_id, trade_id, occ, eff, t, note, json.dumps(meta, default=str) if meta else None))
    if not cur.rowcount:
        return False
    con.execute("UPDATE sim_wallet_m SET cash=? WHERE profile_id=? AND market=? AND currency=?", (ms(after), sid, market, ccy))
    return True


def _reserve(con, sid, market, ccy, delta):
    cash, res = _wallet(con, sid, market, ccy, create=True)
    con.execute("UPDATE sim_wallet_m SET reserved=? WHERE profile_id=? AND market=? AND currency=?", (ms(max(ZERO, res + delta)), sid, market, ccy))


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
def _order_basics(sid, body):
    sm = _require_active(sid)
    lid = int(body.get("listing_id") or 0)
    l = listing(lid)
    if l["market"] not in sm["markets"]:
        raise SimError(f"{sm['name']} has no {MARKET_NAME.get(l['market'], l['market'])} wallet - choose a simulation that includes this market")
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
    pos = db.row("SELECT * FROM sim_position WHERE profile_id=? AND listing_id=?", (sid, lid))
    if qty != qty.to_integral_value() and not (side == "sell" and pos and qty == D(pos["qty"])):
        raise SimError("whole shares only (a fractional remainder from a split can be sold with 'sell all')")
    lim = dec(body.get("limit_price"), "limit price") if typ == "limit" else None
    stp = dec(body.get("stop_price"), "stop price") if typ == "stop" else None
    if typ == "limit" and (lim is None or lim <= 0):
        raise SimError("enter a limit price above zero")
    if typ == "stop" and (stp is None or stp <= 0):
        raise SimError("enter a stop price above zero")
    if l["currency"] not in CURRENCIES:
        raise SimError(f"{l['currency']} is not supported in the simulation")
    return sm, l, side, typ, tif, qty, lim, stp, l["currency"], pos


def preview(sid, body):
    sm, l, side, typ, tif, qty, lim, stp, ccy, pos = _order_basics(sid, body)
    mkt = l["market"]
    q = latest_quote(l["id"])
    ref = D(str(q["price"])) if q else None
    if ref is None and typ != "limit":
        raise SimError("no price observation is stored for this listing yet - refresh its price first")
    st = settings(sid)
    slip = D(st["slippage_bps"]) / 10000
    est_px = lim if typ == "limit" else stp if typ == "stop" else ref
    reserve_px = ref * (1 + MARKET_BUFFER) if (typ == "market" and side == "buy") else stp * (1 + MARKET_BUFFER) if (typ == "stop" and side == "buy") else est_px
    gross = money(qty * est_px)
    fee = fee_for(sid, mkt, gross)
    con = db.conn()
    cash, res = _wallet(con, sid, mkt, ccy)
    avail = cash - res
    held = D(pos["qty"]) if pos else ZERO
    sellable = held - (D(pos["reserved_qty"]) if pos else ZERO)
    base = MARKET_CCY[mkt]
    out = {"simulation": {"id": sid, "name": sm["name"]}, "wallet": {"market": mkt, "name": MARKET_NAME[mkt], "base": base, "currency": ccy, "sub_balance": ccy != base},
           "listing": {"id": l["id"], "ticker": l["ticker"], "name": l["issuer_name"], "issuer_id": l["issuer_id"], "exchange": l["exchange_code"],
                       "exchange_name": l["exchange_name"], "currency": ccy, "market": mkt},
           "side": side, "type": typ, "tif": tif, "qty": s(qty), "limit_price": s(lim), "stop_price": s(stp),
           "quote": q and {"price": q["price"], "obs_time": q["obs_time"], "trade_date": q["trade_date"], "obs_inferred": q["obs_inferred"], "quote_type": q["quote_type"],
                           "provider": q["provider"], "state": q.get("state"), "source_url": q.get("source_url")},
           "est_price": s(est_px), "gross": ms(gross), "fee": ms(fee), "fee_rule": st["fees"].get(mkt), "slippage_bps": st["slippage_bps"],
           "total": ms(gross + fee if side == "buy" else gross - fee), "cash": ms(cash), "reserved": ms(res), "available": ms(avail),
           "held": s(held), "sellable": s(sellable), "session_date": session_for_order(l["exchange_code"]) if tif == "day" else None,
           "policy": fill_policy_text(l, q), "problems": []}
    if side == "buy":
        need = money(qty * reserve_px * (1 + slip)) + fee_for(sid, mkt, money(qty * reserve_px))
        out["reserve"] = ms(need)
        out["reserve_note"] = ("market and stop buys reserve 5% above the reference price, because the fill price is not known yet; the unused part is released on fill"
                               if typ != "limit" else "the limit price caps the fill price, so the reservation is quantity x limit plus fees")
        if need > avail:
            out["problems"].append(f"insufficient {ccy} in the {MARKET_NAME[mkt]} wallet: needs {ms(need)} reserved, {ms(avail)} available")
            out["shortfall"] = ms(need - avail)
            if ccy != base:                        # a sub-balance: offer the explicit conversion inside this wallet
                o = fx_quote(sid, mkt, base, ccy, to_amount=need - avail)
                bc, br = _wallet(con, sid, mkt, base)
                if o and D(o["from_amount"]) <= bc - br:
                    out["fx_options"] = [o]
    else:
        out["reserve"] = "0"
        if qty > sellable:
            out["problems"].append(f"you can sell at most {s(sellable)} shares ({s(held)} held, {s(held - sellable)} already reserved by open sell orders)")
    if typ == "limit" and ref is not None and ((side == "buy" and lim >= ref) or (side == "sell" and lim <= ref)):
        out["note"] = "This limit is already at or better than the latest price; it still fills only on an observation made after submission."
    if typ == "stop" and ref is not None and ((side == "buy" and stp <= ref) or (side == "sell" and stp >= ref)):
        out["note"] = "This stop is already crossed by the latest price; it triggers on the first observation made after submission."
    return out


def place(sid, body):
    """Submit an order. Idempotent per client_key: a retried or double-clicked submission returns the first order."""
    ck = (body.get("client_key") or "").strip()[:80] or None
    if ck:
        ex = db.row("SELECT * FROM sim_order WHERE profile_id=? AND client_key=?", (sid, ck))
        if ex:
            return order_view(ex, duplicate=True)
    with _lock, db.write_lock():
        con = db.conn()
        try:
            if ck:
                ex = con.execute("SELECT * FROM sim_order WHERE profile_id=? AND client_key=?", (sid, ck)).fetchone()
                if ex:
                    return order_view(dict(ex), duplicate=True)
            p = preview(sid, body)                 # re-evaluated inside the lock: no two orders spend the same cash
            t = now_iso()
            oid = "O" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S") + uuid.uuid4().hex[:6]
            l, mkt = p["listing"], p["wallet"]["market"]
            status, reason = ("rejected", "; ".join(p["problems"])) if p["problems"] else ("pending", None)
            reserve = D(p["reserve"]) if status == "pending" else ZERO
            exp = (datetime.now(timezone.utc) + timedelta(days=GTC_DAYS)).replace(microsecond=0).isoformat().replace("+00:00", "Z") if p["tif"] == "gtc" else None
            con.execute("""INSERT INTO sim_order(id,profile_id,client_key,listing_id,side,qty,type,limit_price,stop_price,tif,session_date,status,currency,market,reserved_cash,ref_price,ref_quote,created_at,updated_at,reason,expires_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (oid, sid, ck, l["id"], p["side"], p["qty"], p["type"], p["limit_price"], p["stop_price"], p["tif"], p["session_date"], status, l["currency"], mkt,
                         ms(reserve), s(dec(p["quote"]["price"])) if p["quote"] else None, json.dumps(p["quote"], default=str) if p["quote"] else None, t, t, reason, exp))
            if status == "pending":
                if p["side"] == "buy":
                    _reserve(con, sid, mkt, l["currency"], reserve)
                else:
                    pos = con.execute("SELECT reserved_qty FROM sim_position WHERE profile_id=? AND listing_id=?", (sid, l["id"])).fetchone()
                    con.execute("UPDATE sim_position SET reserved_qty=? WHERE profile_id=? AND listing_id=?", (s(D(pos[0]) + D(p["qty"])), sid, l["id"]))
            con.commit()
        except Exception:
            con.rollback()
            raise
    return order_view(db.row("SELECT * FROM sim_order WHERE id=?", (oid,)))


def cancel(sid, oid, reason="cancelled by you"):
    with _lock, db.write_lock():
        con = db.conn()
        o = con.execute("SELECT * FROM sim_order WHERE id=? AND profile_id=?", (oid, sid)).fetchone()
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
        _reserve(con, o["profile_id"], o["market"], o["currency"], -D(o["reserved_cash"]))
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
    args = [o["listing_id"], o["created_at"]]
    extra = ""
    if o["tif"] == "day" and o["session_date"]:
        extra = " AND trade_date=?"
        args.append(o["session_date"])
    rows = db.rows(f"""SELECT id, price, obs_time, trade_date, delay quote_type, provider, currency, obs_inferred FROM quote
                       WHERE listing_id=? AND accepted=1 AND obs_time>?{extra} ORDER BY obs_time, id""", args)
    return [r for r in rows if not r["currency"] or r["currency"] == l["currency"]]


def _decide(o, q, slip):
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


def evaluate(sid=None, now=None):
    """Check every pending order of active simulations against eligible observations; expire what has run out."""
    out = {"filled": 0, "expired": 0, "rejected": 0, "checked": 0}
    where, args = ("o.status='pending' AND p.status='active'", [])
    if sid:
        where += " AND o.profile_id=?"
        args.append(sid)
    touched = set()
    for o in db.rows(f"SELECT o.* FROM sim_order o JOIN sim_profile p ON p.id=o.profile_id WHERE {where} ORDER BY o.created_at, o.id", args):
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
                    touched.add(o["profile_id"])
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
                        touched.add(o["profile_id"])
                    con.commit()
        except Exception:
            traceback.print_exc()
    for p in touched:
        snapshot(p, "orders executed")
    return out


def _expired(o, l, now=None):
    now = now or datetime.now(timezone.utc)
    if o["tif"] == "gtc":
        return bool(o["expires_at"]) and now.isoformat() > o["expires_at"].replace("Z", "+00:00")
    ex = l["exchange_code"]
    if ex not in tradingcal.EXCHANGES or not o["session_date"]:
        return False
    if db.scalar("SELECT 1 FROM quote WHERE listing_id=? AND accepted=1 AND trade_date>? LIMIT 1", (o["listing_id"], o["session_date"])):
        return True
    sd = date.fromisoformat(o["session_date"])
    for i in range(1, 15):
        ss = tradingcal.session(ex, sd + timedelta(days=i))
        if ss:
            return now >= ss[1]
    return False


def _fill(o, l, q, px, rule, slip):
    sid, mkt, ccy = o["profile_id"], o["market"], o["currency"]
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
            fee = fee_for(sid, l["market"], gross)
            mode = "end-of-day simulation" if q["obs_inferred"] or "end-of-day" in (q["quote_type"] or "") or "list" in (q["quote_type"] or "") else "delayed intraday simulation"
            pos = con.execute("SELECT * FROM sim_position WHERE profile_id=? AND listing_id=?", (sid, o["listing_id"])).fetchone()
            pos = dict(pos) if pos else None
            if o["side"] == "buy":
                _reserve(con, sid, mkt, ccy, -D(o["reserved_cash"]))
                cash, res = _wallet(con, sid, mkt, ccy)
                if cash - res < gross + fee:
                    con.execute("UPDATE sim_order SET status='rejected', reason=?, updated_at=? WHERE id=?",
                                (f"insufficient {ccy} in the {MARKET_NAME.get(mkt, mkt)} wallet at the execution price {s(px)} (needed {ms(gross + fee)})", t, o["id"]))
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
                              (sid, o["id"], o["listing_id"], o["side"], s(qty), s(px), ms(gross), ms(fee), ms(gross + fee if o["side"] == "buy" else gross - fee), ccy, t,
                               q["id"], q["obs_time"], q["trade_date"], q["provider"], q["quote_type"], s(D(str(q["price"]))), s(slip * 10000), rule, mode,
                               ms(cost_out) if cost_out is not None else None, ms(realized) if realized is not None else None)).lastrowid
            eff = q["trade_date"] or t[:10]
            name = f"{l['ticker']} {s(qty)} @ {s(px)}"
            if o["side"] == "buy":
                _post(con, sid, mkt, ccy, "buy", -gross, t, eff, f"Bought {name}", o["listing_id"], o["id"], tid)
                if fee:
                    _post(con, sid, mkt, ccy, "fee", -fee, t, eff, f"Fee on buying {l['ticker']} (simulation assumption)", o["listing_id"], o["id"], tid)
                if pos:
                    con.execute("UPDATE sim_position SET qty=?, cost=?, updated_at=? WHERE profile_id=? AND listing_id=?",
                                (s(D(pos["qty"]) + qty), ms(D(pos["cost"]) + gross + fee), t, sid, o["listing_id"]))
                else:
                    con.execute("INSERT INTO sim_position(profile_id,listing_id,currency,market,qty,reserved_qty,cost,realized,dividends,opened_at,updated_at) VALUES(?,?,?,?,?, '0', ?, '0', '0', ?, ?)",
                                (sid, o["listing_id"], ccy, mkt, s(qty), ms(gross + fee), t, t))
            else:
                _post(con, sid, mkt, ccy, "sell", gross, t, eff, f"Sold {name}", o["listing_id"], o["id"], tid)
                if fee:
                    _post(con, sid, mkt, ccy, "fee", -fee, t, eff, f"Fee on selling {l['ticker']} (simulation assumption)", o["listing_id"], o["id"], tid)
                con.execute("UPDATE sim_position SET qty=?, reserved_qty=?, cost=?, realized=?, updated_at=? WHERE profile_id=? AND listing_id=?",
                            (s(D(pos["qty"]) - qty), s(max(ZERO, D(pos["reserved_qty"]) - qty)), ms(D(pos["cost"]) - cost_out), ms(D(pos["realized"]) + realized), t, sid, o["listing_id"]))
            con.execute("UPDATE sim_order SET status='filled', filled_at=?, trade_id=?, triggered_at=CASE WHEN type='stop' THEN ? ELSE triggered_at END, updated_at=? WHERE id=?",
                        (t, tid, q["obs_time"], t, o["id"]))
            con.commit()
        except Exception:
            con.rollback()
            raise
    try:
        from . import prices, providers
        if providers.get("yahoo"):
            prices.queue_history(o["listing_id"])
    except Exception:
        pass
    return "filled"


# ---------------------------------------------------------------------------------------------- conversion inside a market wallet, cash adjustments
def fx_quote(sid, market, frm, to, to_amount=None, from_amount=None):
    """A simulated conversion inside one market wallet (its base currency <-> a sub-balance currency): mid rate from
    the stored FX observations minus the spread assumption."""
    if market not in MARKETS or frm not in CURRENCIES or to not in CURRENCIES or frm == to:
        return None
    if MARKET_CCY[market] not in (frm, to):
        raise SimError(f"conversions in the {MARKET_NAME[market]} wallet start or end in its base currency {MARKET_CCY[market]}")
    a, b = fx_rate(frm), fx_rate(to)
    if not a or not b:
        return None
    mid = b["rate"] / a["rate"]
    spread = D(settings(sid)["fx_spread_pct"]) / 100
    eff = mid * (1 - spread)
    if to_amount is not None:
        to_amount = money(D(to_amount))
        from_amount = (to_amount / eff).quantize(CENT, rounding=ROUND_HALF_UP)
        if money(from_amount * eff) < to_amount:
            from_amount += CENT
    else:
        from_amount = money(D(from_amount))
        to_amount = (from_amount * eff).quantize(CENT, rounding=ROUND_DOWN)
    return {"market": market, "from": frm, "to": to, "from_amount": ms(from_amount), "to_amount": ms(to_amount), "mid": s(mid.quantize(D("0.000001"))),
            "rate": s(eff.quantize(D("0.000001"))), "spread_pct": s(spread * 100), "cost": ms(from_amount - to_amount / mid), "cost_currency": frm,
            "sources": [{k: (str(v) if isinstance(v, D) else v) for k, v in x.items()} for x in (a, b) if x["provider"] != "identity"]}


def convert(sid, body):
    _require_active(sid)
    mkt = body.get("market")
    ck = (body.get("client_key") or "").strip()[:80] or uuid.uuid4().hex
    occ = f"{sid}:fx:{ck}"
    if db.scalar("SELECT 1 FROM sim_ledger WHERE occurrence_id=?", (occ + ":out",)):
        return {"duplicate": True}
    if mkt not in sim(sid)["markets"]:
        raise SimError("this simulation has no wallet for that market")
    qd = fx_quote(sid, mkt, body.get("from"), body.get("to"), body.get("to_amount"), body.get("from_amount") if body.get("to_amount") is None else None)
    if not qd:
        raise SimError("no FX rate is stored for this pair")
    if D(qd["from_amount"]) <= 0:
        raise SimError("enter an amount above zero")
    t = now_iso()
    with _lock, db.write_lock():
        con = db.conn()
        try:
            cash, res = _wallet(con, sid, mkt, qd["from"])
            if cash - res < D(qd["from_amount"]):
                raise SimError(f"insufficient available {qd['from']} in the {MARKET_NAME[mkt]} wallet: {ms(cash - res)}")
            meta = {"mid": qd["mid"], "rate": qd["rate"], "spread_pct": qd["spread_pct"], "sources": qd["sources"]}
            note = f"Converted {qd['from_amount']} {qd['from']} -> {qd['to_amount']} {qd['to']} in the {MARKET_NAME[mkt]} wallet at {qd['rate']} (mid {qd['mid']}, spread {qd['spread_pct']}% simulation assumption)"
            if not _post(con, sid, mkt, qd["from"], "fx_out", -D(qd["from_amount"]), t, t[:10], note, occ=occ + ":out", meta=meta):
                con.rollback()
                return {"duplicate": True}
            _post(con, sid, mkt, qd["to"], "fx_in", D(qd["to_amount"]), t, t[:10], note, occ=occ + ":in", meta=meta)
            con.commit()
        except Exception:
            con.rollback()
            raise
    snapshot(sid, "currency conversion")
    return {"ok": True, **qd}


def adjust_cash(sid, body):
    """A dated deposit or withdrawal in a market wallet's base currency (counted as a contribution, never a return)."""
    sm = _require_active(sid)
    mkt = body.get("market")
    if mkt not in sm["markets"]:
        raise SimError("this simulation has no wallet for that market")
    amt = dec(body.get("amount"), "amount")
    if amt is None or amt == 0:
        raise SimError("enter an amount (negative to withdraw)")
    ccy = MARKET_CCY[mkt]
    ck = (body.get("client_key") or "").strip()[:80] or uuid.uuid4().hex
    t = now_iso()
    with _lock, db.write_lock():
        con = db.conn()
        cash, res = _wallet(con, sid, mkt, ccy)
        if amt < 0 and cash - res < -amt:
            raise SimError(f"only {ms(cash - res)} {ccy} is available to withdraw")
        note = (body.get("note") or "").strip()[:200] or ("Cash added" if amt > 0 else "Cash withdrawn")
        done = _post(con, sid, mkt, ccy, "deposit" if amt > 0 else "withdrawal", money(amt), t, t[:10], note, occ=f"{sid}:adj:{ck}")
        if done:
            _audit(con, sid, "cash_adjustment", {"market": mkt, "amount": ms(amt), "currency": ccy, "note": note})
        con.commit()
    snapshot(sid, "cash adjustment")
    return {"ok": True, "duplicate": not done}


# ---------------------------------------------------------------------------------------------- monthly contributions
def occurrence_date(year, month, day):
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def next_occurrence(c, sid, today=None):
    if not c or not int(c["enabled"]) or D(c["amount"]) <= 0:
        return None
    today = today or datetime.now(ZoneInfo(CONTRIB_TZ)).date()
    st = date.fromisoformat(c["start_date"])
    ccy = MARKET_CCY[c["market"]]
    y, m = max(st, today).year, max(st, today).month
    for _ in range(3):
        d = occurrence_date(y, m, int(c["day"]))
        if d >= st and d >= today and not db.scalar("SELECT 1 FROM sim_ledger WHERE occurrence_id=?", (f"{sid}:{ccy}:{d:%Y-%m}",)):
            return d.isoformat()
        y, m = (y + (m == 12), m % 12 + 1)
    return None


def apply_contributions(sid=None, today=None):
    """Credit every due occurrence once (idempotent by occurrence id), with its intended date. Active simulations only."""
    today = today or datetime.now(ZoneInfo(CONTRIB_TZ)).date()
    n = 0
    touched = set()
    plans = db.rows("SELECT c.* FROM sim_contrib_m c JOIN sim_profile p ON p.id=c.profile_id WHERE c.enabled=1 AND p.status='active'" + (" AND c.profile_id=?" if sid else ""),
                    (sid,) if sid else ())
    for c in plans:
        amt = D(c["amount"])
        if amt <= 0:
            continue
        ccy = MARKET_CCY[c["market"]]
        st = date.fromisoformat(c["start_date"])
        y, m = st.year, st.month
        with _lock, db.write_lock():
            con = db.conn()
            while (y, m) <= (today.year, today.month):
                d = occurrence_date(y, m, int(c["day"]))
                if st <= d <= today:
                    if _post(con, c["profile_id"], c["market"], ccy, "contribution", money(amt), now_iso(), d.isoformat(),
                             f"Monthly virtual contribution for {d:%B %Y} (scheduled {d.isoformat()})", occ=f"{c['profile_id']}:{ccy}:{d:%Y-%m}"):
                        n += 1
                        touched.add(c["profile_id"])
                y, m = (y + (m == 12), m % 12 + 1)
            con.commit()
    for p in touched:
        snapshot(p, "monthly contribution")
    return n


def set_contribution(sid, market, body):
    sm = _require_active(sid)
    if market not in sm["markets"]:
        raise SimError("this simulation has no wallet for that market")
    amt = dec(body.get("amount") or "0", "amount")
    day = int(body.get("day") or 1)
    if amt < 0 or amt > D("100000000"):
        raise SimError("enter an amount of zero or more")
    if not 1 <= day <= 31:
        raise SimError("day of month must be between 1 and 31")
    try:
        start_d = date.fromisoformat(body.get("start_date") or datetime.now(ZoneInfo(CONTRIB_TZ)).date().isoformat())
    except ValueError:
        raise SimError("start date must be YYYY-MM-DD")
    apply_contributions(sid)                    # months already due are credited under the plan in force
    today = datetime.now(ZoneInfo(CONTRIB_TZ)).date()
    start_d = max(start_d, today)               # changes apply to future contributions only
    before = db.row("SELECT * FROM sim_contrib_m WHERE profile_id=? AND market=?", (sid, market))
    with db.write_lock():
        con = db.conn()
        con.execute("INSERT OR REPLACE INTO sim_contrib_m(profile_id,market,amount,day,start_date,enabled,updated_at) VALUES(?,?,?,?,?,?,?)",
                    (sid, market, ms(money(amt)), day, start_d.isoformat(), 1 if body.get("enabled") and amt > 0 else 0, now_iso()))
        _audit(con, sid, "contribution_plan", {"market": market, "before": before, "after": {"amount": ms(amt), "day": day, "start_date": start_d.isoformat(), "enabled": bool(body.get("enabled"))}})
        con.commit()
    apply_contributions(sid)
    return contributions(sid)


def contributions(sid):
    out = []
    for c in db.rows("SELECT * FROM sim_contrib_m WHERE profile_id=? ORDER BY CASE market WHEN 'EG' THEN 0 WHEN 'SA' THEN 1 WHEN 'AE' THEN 2 ELSE 3 END", (sid,)):
        c["currency"] = MARKET_CCY[c["market"]]
        c["next"] = next_occurrence(c, sid)
        c["credited"] = ms(sum((D(r[0]) for r in db.conn().execute("SELECT amount FROM sim_ledger WHERE profile_id=? AND market=? AND kind='contribution'", (sid, c["market"]))), ZERO))
        out.append(c)
    return out


# ---------------------------------------------------------------------------------------------- corporate actions
def _qty_before(sid, lid, d):
    events = [(t["quote_trade_date"] or t["at"][:10], 0, t["side"], D(t["qty"])) for t in db.rows("SELECT * FROM sim_trade WHERE profile_id=? AND listing_id=?", (sid, lid))]
    events += [(c["d"], 1, "split", D(json.loads(c["detail"])["ratio"])) for c in db.rows("SELECT * FROM sim_corp WHERE profile_id=? AND listing_id=? AND kind='split' AND status='applied'", (sid, lid))]
    q = ZERO
    for ed, _, kind, v in sorted(events):
        if ed >= d:
            continue
        q = q + v if kind == "buy" else q - v if kind == "sell" else q * v
    return q


def apply_corporate_actions(sid=None):
    n = 0
    profs = [sid] if sid else [r["id"] for r in db.rows("SELECT id FROM sim_profile WHERE status='active'")]
    for p in profs:
        for pos in db.rows("SELECT * FROM sim_position WHERE profile_id=?", (p,)):
            first = db.scalar("SELECT MIN(COALESCE(quote_trade_date, substr(at,1,10))) FROM sim_trade WHERE profile_id=? AND listing_id=?", (p, pos["listing_id"]))
            if not first:
                continue
            l = listing(pos["listing_id"])
            mkt = pos["market"] or l["market"]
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
                            _post(con, p, mkt, pos["currency"], "split", ZERO, t, a["d"], f"{l['ticker']}: {a['detail']} - {s(held)} shares became {s(held * ratio)} (cost basis unchanged)",
                                  pos["listing_id"], occ=f"{p}:split:{pos['listing_id']}:{a['d']}", meta={"ratio": s(ratio), "provider": a["provider"]})
                            con.execute("INSERT OR IGNORE INTO sim_corp(profile_id,listing_id,d,kind,provider,status,detail,at) VALUES(?,?,?,?,?,?,?,?)",
                                        (p, pos["listing_id"], a["d"], "split", a["provider"], "applied", json.dumps({"ratio": s(ratio), "held": s(held), "detail": a["detail"]}), t))
                            n += 1
                    elif a["kind"] == "dividend":
                        amt = money(held * D(str(a["value"]))) if held > 0 and a["value"] else ZERO
                        if amt > 0:
                            _post(con, p, mkt, pos["currency"], "dividend", amt, t, a["d"],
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
    m = re.search(r"([\d.]+)\s*:\s*([\d.]+)", a.get("detail") or "")
    if not m:
        return None
    x, y = D(m.group(1)), D(m.group(2))
    if x <= 0 or y <= 0 or x != x.to_integral_value() or y != y.to_integral_value():
        return None
    return x / y


# ---------------------------------------------------------------------------------------------- watchlist, notes
def watch(sid, lid, on, quiet=False):
    with db.write_lock():
        con = db.conn()
        if on:
            con.execute("INSERT OR IGNORE INTO sim_watch(profile_id,listing_id,added_at) VALUES(?,?,?)", (sid, lid, now_iso()))
        else:
            con.execute("DELETE FROM sim_watch WHERE profile_id=? AND listing_id=?", (sid, lid))
        con.commit()
    return {"listing_id": lid, "watching": bool(on)}


def set_note(sid, lid, text):
    text = (text or "").strip()[:4000]
    with db.write_lock():
        con = db.conn()
        if not con.execute("SELECT 1 FROM sim_position WHERE profile_id=? AND listing_id=?", (sid, lid)).fetchone():
            raise SimError("notes are attached to positions you hold or have held")
        con.execute("UPDATE sim_position SET note=?, note_at=? WHERE profile_id=? AND listing_id=?", (text or None, now_iso() if text else None, sid, lid))
        con.commit()
    return {"note": text or None}


# ---------------------------------------------------------------------------------------------- valuation
def _holdings(sid, market=None):
    out = []
    for p in db.rows("""SELECT p.*, l.ticker, l.exchange_code, l.issuer_id, i.name, i.sector, e.short exchange_short FROM sim_position p
                        JOIN listing l ON l.id=p.listing_id JOIN issuer i ON i.id=l.issuer_id LEFT JOIN exchange e ON e.code=l.exchange_code WHERE p.profile_id=?""" +
                     (" AND p.market=?" if market else ""), (sid, market) if market else (sid,)):
        q = latest_quote(p["listing_id"])
        qty = D(p["qty"])
        px = D(str(q["price"])) if q else None
        val = qty * px if px is not None else None
        cost = D(p["cost"])
        p.update(market=p["market"] or p["exchange_code"][:2], qty=s(qty), price=s(px) if px is not None else None, value=ms(val) if val is not None else None,
                 avg_cost=s((cost / qty).quantize(D("0.0001"))) if qty else None, unrealized=ms(val - cost) if val is not None and qty else None,
                 unrealized_pct=s(((val - cost) / cost * 100).quantize(D("0.01"))) if val is not None and cost else None,
                 quote=q and {"obs_time": q["obs_time"], "trade_date": q["trade_date"], "quote_type": q["quote_type"], "provider": q["provider"], "state": q.get("state"),
                              "obs_inferred": q["obs_inferred"], "change_pct": q.get("change_pct"), "stale": q.get("stale")},
                 sellable=s(qty - D(p["reserved_qty"])), open=qty > 0)
        out.append(p)
    return out


CONTRIB_KINDS = ("initial", "contribution", "deposit", "withdrawal")
WALLET_FLOW_KINDS = CONTRIB_KINDS + ("transfer_in", "transfer_out")      # per market wallet: money moved in or out


def _sum(sid, market, kinds, ccy=None):
    q = f"SELECT amount FROM sim_ledger WHERE profile_id=? AND market=? AND kind IN ({','.join('?' * len(kinds))})" + (" AND currency=?" if ccy else "")
    return sum((D(r[0]) for r in db.conn().execute(q, (sid, market, *kinds) + ((ccy,) if ccy else ()))), ZERO)


def summary(sid, rc=None, market=None):
    """One simulation (market=None: all selected markets in the reporting currency) or one market wallet (in its base
    currency unless another reporting currency is asked for)."""
    sm = sim(sid)
    st = settings(sid)
    if market and market not in sm["markets"]:
        raise SimError("this simulation has no wallet for that market")
    rc = rc if rc in CURRENCIES else (MARKET_CCY[market] if market else st["reporting_currency"])
    rates = {c: fx_rate(c) for c in CURRENCIES}
    limits = []
    wallets = []
    mlist = [market] if market else sm["markets"]
    tot_cash = tot_hold = tot_contrib = tot_real = tot_unreal = tot_cost = ZERO
    by = {"market": {}, "currency": {}, "sector": {}, "company": {}}
    for m in mlist:
        base = MARKET_CCY[m]
        bal = []
        for w in db.rows("SELECT * FROM sim_wallet_m WHERE profile_id=? AND market=? ORDER BY currency<>?, currency", (sid, m, base)):
            bal.append({"currency": w["currency"], "cash": w["cash"], "reserved": w["reserved"], "available": ms(D(w["cash"]) - D(w["reserved"])), "base": w["currency"] == base})
        contributed = _sum(sid, m, WALLET_FLOW_KINDS)
        transfers = _sum(sid, m, ("transfer_in", "transfer_out"))
        wv = {"market": m, "name": MARKET_NAME[m], "base": base, "balances": bal, "contributed": ms(contributed),
              "opening": ms(_sum(sid, m, ("initial",))), "monthly_total": ms(_sum(sid, m, ("contribution",))),
              "adjustments": ms(_sum(sid, m, ("deposit", "withdrawal"))), "dividends": ms(_sum(sid, m, ("dividend",))), "fees": ms(-_sum(sid, m, ("fee",)))}
        cash_rc = ZERO
        for b in bal:
            v = convert_value(D(b["cash"]), b["currency"], rc, rates)
            if v is None:
                limits.append(f"no FX rate for {b['currency']}: the {MARKET_NAME[m]} wallet's {b['currency']} cash is left out of the {rc} total")
                continue
            b["cash_rc"] = ms(v)
            cash_rc += v
            by["currency"][b["currency"]] = by["currency"].get(b["currency"], ZERO) + v
        k = convert_value(contributed, base, rc, rates) or ZERO
        wv["cash_rc"] = ms(cash_rc)
        wv["contributed_rc"] = ms(k)
        wv["transfers"] = ms(transfers)
        tot_cash += cash_rc
        # consolidated: transfers between this simulation's own wallets are not new money
        tot_contrib += k if market else (convert_value(_sum(sid, m, CONTRIB_KINDS), base, rc, rates) or ZERO)
        by["market"][f"{MARKET_NAME[m]} cash"] = cash_rc
        wallets.append(wv)
    hold = _holdings(sid, market)
    for h in hold:
        r = convert_value(D(h["realized"]) + D(h["dividends"]), h["currency"], rc, rates)
        tot_real += r or ZERO
        if not h["open"]:
            continue
        if h["value"] is None:
            limits.append(f"{h['ticker']}: no price observation - its {h['qty']} shares are not valued (left out of the total, not counted as zero)")
            continue
        v = convert_value(D(h["value"]), h["currency"], rc, rates)
        if v is None:
            limits.append(f"{h['ticker']}: no FX rate for {h['currency']} - left out of the {rc} total")
            continue
        if h["quote"] and h["quote"]["state"] and h["quote"]["state"]["state"] in ("stale", "unavailable"):
            limits.append(f"{h['ticker']}: priced from a stale observation ({h['quote']['trade_date']})")
        h["value_rc"] = ms(v)
        c_rc = convert_value(D(h["cost"]), h["currency"], rc, rates)
        tot_hold += v
        tot_cost += c_rc
        tot_unreal += v - c_rc
        for dim, key in (("market", MARKET_NAME[h["market"]]), ("currency", h["currency"]), ("sector", h["sector"] or "Unclassified"), ("company", f"{h['ticker']} · {h['name']}")):
            by[dim][key] = by[dim].get(key, ZERO) + v
    nw = tot_cash + tot_hold
    for h in hold:
        if h.get("value_rc") and tot_hold:
            h["weight_pct"] = s((D(h["value_rc"]) / tot_hold * 100).quantize(D("0.1")))
            h["nw_pct"] = s((D(h["value_rc"]) / nw * 100).quantize(D("0.1"))) if nw else None
    for w in wallets:
        w["holdings_rc"] = ms(sum((D(h["value_rc"]) for h in hold if h["market"] == w["market"] and h.get("value_rc")), ZERO))
        w["value_rc"] = ms(D(w["cash_rc"]) + D(w["holdings_rc"]))
        w["gain_rc"] = ms(D(w["value_rc"]) - D(w["contributed_rc"]))
    open_h = [h for h in hold if h["open"] and h.get("value_rc")]
    top = max(open_h, key=lambda h: D(h["value_rc"]), default=None)
    conc = None
    if top and nw:
        share = D(top["value_rc"]) / nw * 100
        hhi = sum((D(h["value_rc"]) / tot_hold) ** 2 for h in open_h) if tot_hold else ZERO
        conc = {"top": f"{top['ticker']} · {top['name']}", "top_listing": top["listing_id"], "top_pct_net_worth": s(share.quantize(D("0.1"))), "positions": len(open_h),
                "effective_positions": s((1 / hhi).quantize(D("0.1"))) if hhi else None, "level": "high" if share > 25 else "moderate" if share > 15 else "low"}
    orders = db.rows("SELECT * FROM sim_order WHERE profile_id=? AND status='pending'" + (" AND market=?" if market else "") + " ORDER BY created_at DESC", (sid, market) if market else (sid,))
    return {
        "simulation": {k: sm[k] for k in ("id", "name", "status", "markets", "created_at", "started_at")}, "market": market, "reporting_currency": rc, "valued_at": now_iso(),
        "net_worth": ms(nw), "cash": ms(tot_cash), "holdings_value": ms(tot_hold), "holdings_cost": ms(tot_cost), "contributions": ms(tot_contrib),
        "investment_gain": ms(nw - tot_contrib), "unrealized": ms(tot_unreal), "realized": ms(tot_real), "performance": _dietz(sid, rc, rates, nw, market),
        "wallets": wallets, "holdings": hold, "allocation": {k: sorted(([n, ms(v)] for n, v in d.items()), key=lambda x: -D(x[1])) for k, d in by.items()},
        "fx": {c: (r and {"rate_per_usd": s(r["rate"]), "provider": r["provider"], "obs_time": r["obs_time"], "rate_type": r["rate_type"], "source_url": r["source_url"]}) for c, r in rates.items()},
        "limitations": limits, "concentration": conc, "open_orders": [order_view(o) for o in orders],
        "contributions_plan": [c for c in contributions(sid) if not market or c["market"] == market], "settings": st,
        "corporate_actions": db.rows("""SELECT c.*, l.ticker FROM sim_corp c JOIN listing l ON l.id=c.listing_id WHERE c.profile_id=? ORDER BY c.d DESC LIMIT 30""", (sid,)),
        "holdings_news": _holdings_news([h for h in hold if h["open"]]),
    }


def _holdings_news(hold):
    if not hold:
        return []
    ids = list({h["issuer_id"] for h in hold})
    tick = {h["issuer_id"]: h["ticker"] for h in hold}
    rows = db.rows(f"""SELECT issuer_id, title, url, publisher, published_at, kind FROM news_item WHERE issuer_id IN ({",".join("?" * len(ids))})
                       ORDER BY COALESCE(published_at, retrieved_at) DESC LIMIT 12""", ids)
    for r in rows:
        r["ticker"] = tick.get(r["issuer_id"])
    return rows


def _dietz(sid, rc, rates, nw, market=None):
    st = db.scalar("SELECT COALESCE(started_at, created_at) FROM sim_profile WHERE id=?", (sid,))
    if not st:
        return None
    t0 = datetime.fromisoformat(st.replace("Z", "+00:00"))
    t1 = datetime.fromisoformat(now_iso().replace("Z", "+00:00"))
    span = max((t1 - t0).total_seconds(), 1)
    kinds = WALLET_FLOW_KINDS if market else CONTRIB_KINDS
    flows = db.rows(f"SELECT currency, amount, at FROM sim_ledger WHERE profile_id=? AND kind IN ({','.join('?' * len(kinds))})" + (" AND market=?" if market else ""),
                    (sid, *kinds) + ((market,) if market else ()))
    tot = wsum = ZERO
    for f in flows:
        v = convert_value(D(f["amount"]), f["currency"], rc, rates)
        if v is None:
            continue
        ft = datetime.fromisoformat(f["at"].replace("Z", "+00:00"))
        w = D(str(max(0.0, min(1.0, (t1 - ft).total_seconds() / span))))
        tot += v
        wsum += v * w
    if tot <= 0:
        return None
    if wsum <= 0:                       # started moments ago: everything invested for the (zero-length) period
        wsum = tot
    gain = nw - tot
    return {"method": "Modified Dietz since the simulation started", "return_pct": s((gain / wsum * 100).quantize(D("0.01"))), "gain": ms(gain), "weighted_capital": ms(wsum), "since": st}


def snapshot(sid, reason):
    """Per market wallet and currency: cash, holdings value and contributions (converted when the chart is drawn)."""
    try:
        sm = sim(sid)
        if sm["status"] != "active":
            return
        data = {"v": 2, "w": {}, "c": {}}
        for w in db.rows("SELECT * FROM sim_wallet_m WHERE profile_id=?", (sid,)):
            data["w"][f"{w['market']}|{w['currency']}"] = {"cash": w["cash"], "holdings": "0", "unpriced": 0}
        for m in sm["markets"]:
            data["c"][m] = ms(_sum(sid, m, CONTRIB_KINDS))
            data.setdefault("t", {})[m] = ms(_sum(sid, m, ("transfer_in", "transfer_out")))
        for h in _holdings(sid):
            if not h["open"]:
                continue
            d_ = data["w"].setdefault(f"{h['market']}|{h['currency']}", {"cash": "0", "holdings": "0", "unpriced": 0})
            if h["value"] is None:
                d_["unpriced"] += 1
            else:
                d_["holdings"] = ms(D(d_["holdings"]) + D(h["value"]))
        with db.write_lock():
            con = db.conn()
            con.execute("INSERT INTO sim_snapshot(profile_id,at,reason,data) VALUES(?,?,?,?)", (sid, now_iso(), reason, json.dumps(data)))
            con.commit()
    except Exception:
        traceback.print_exc()


def history(sid, rc=None, market=None):
    st = settings(sid)
    rc = rc if rc in CURRENCIES else (MARKET_CCY[market] if market else st["reporting_currency"])
    rates = {c: fx_rate(c) for c in CURRENCIES}
    out = []
    for r in db.rows("SELECT at, reason, data FROM sim_snapshot WHERE profile_id=? ORDER BY at, id", (sid,)):
        d = json.loads(r["data"])
        nw = ct = ZERO
        if d.get("v") == 2:
            for key, v in d["w"].items():
                m, ccy = key.split("|")
                if market and m != market:
                    continue
                nw += convert_value(D(v["cash"]) + D(v["holdings"]), ccy, rc, rates) or ZERO
            for m, c in d["c"].items():
                if market and m != market:
                    continue
                ct += convert_value(D(c) + (D(d.get("t", {}).get(m, "0")) if market else ZERO), MARKET_CCY[m], rc, rates) or ZERO
        else:                                   # v1 snapshots: one wallet per currency
            for ccy, v in d.items():
                m = CCY_MARKET.get(ccy)
                if market and m != market:
                    continue
                nw += convert_value(D(v["cash"]) + D(v["holdings"]), ccy, rc, rates) or ZERO
                ct += convert_value(D(v["contributed"]), ccy, rc, rates) or ZERO
        out.append({"at": r["at"], "reason": r["reason"], "net_worth": ms(nw), "contributions": ms(ct)})
    return {"reporting_currency": rc, "market": market, "points": out, "basis": "recorded simulation snapshots, converted at current FX rates"}


# ---------------------------------------------------------------------------------------------- position detail, activity, ledger
def position(sid, lid):
    l = listing(lid)
    hs = {h["listing_id"]: h for h in _holdings(sid)}
    h = hs.get(lid)
    sm = summary(sid)
    if h and h.get("value_rc") and D(sm["net_worth"]):
        h["nw_pct"] = s((D(h["value_rc"]) / D(sm["net_worth"]) * 100).quantize(D("0.1")))
    orders = [order_view(o) for o in db.rows("SELECT * FROM sim_order WHERE profile_id=? AND listing_id=? ORDER BY created_at DESC", (sid, lid))]
    trades = db.rows("SELECT * FROM sim_trade WHERE profile_id=? AND listing_id=? ORDER BY at", (sid, lid))
    cash = db.rows("SELECT * FROM sim_ledger WHERE profile_id=? AND listing_id=? ORDER BY at DESC, id DESC", (sid, lid))
    from . import analytics
    splits = db.rows("SELECT d, value FROM corporate_action WHERE listing_id=? AND kind='split'", (lid,))
    markers = []
    for t in trades:
        d0 = t["quote_trade_date"] or t["at"][:10]
        f = analytics.split_factor(splits, d0)
        markers.append({"d": d0, "kind": t["side"], "v": float(D(t["price"]) / D(str(f))),
                        "label": f"{'Bought' if t['side'] == 'buy' else 'Sold'} {t['qty']} @ {t['price']} {t['currency']}" + (f" (chart-adjusted {float(D(t['price']) / D(str(f))):.4g} after later splits)" if f != 1 else "")})
    news = db.rows("SELECT title, url, publisher, published_at, kind FROM news_item WHERE issuer_id=? ORDER BY COALESCE(published_at, retrieved_at) DESC LIMIT 12", (l["issuer_id"],))
    if len(news) < 6 and l["ticker"]:
        news += db.rows("""SELECT title, url, publisher, published_at, kind FROM news_item WHERE issuer_id IS NULL AND market=? AND (title LIKE ? OR title LIKE ?)
                           ORDER BY COALESCE(published_at, retrieved_at) DESC LIMIT 8""", (l["market"], f"%({l['ticker'].upper()}.%", f"%{(l['issuer_name'] or '')[:18]}%"))
    q = latest_quote(lid)
    return {"simulation": sm["simulation"], "wallet_market": l["market"], "in_simulation": l["market"] in sm["simulation"]["markets"],
            "listing": {k: l[k] for k in ("id", "ticker", "isin", "issuer_id", "issuer_name", "name_ar", "sector", "exchange_code", "exchange_short", "exchange_name", "currency", "market")},
            "position": h, "orders": orders, "trades": trades, "cash": cash, "markers": markers, "news": news,
            "corporate_actions": db.rows("SELECT d, kind, value, detail, provider FROM corporate_action WHERE listing_id=? ORDER BY d DESC LIMIT 12", (lid,)),
            "sim_actions": db.rows("SELECT * FROM sim_corp WHERE profile_id=? AND listing_id=? ORDER BY d DESC", (sid, lid)),
            "quote": q and {k: q.get(k) for k in ("price", "prev_close", "change", "change_pct", "obs_time", "trade_date", "quote_type", "provider", "obs_inferred", "state", "source_url", "retrieved_at")},
            "watching": bool(db.scalar("SELECT 1 FROM sim_watch WHERE profile_id=? AND listing_id=?", (sid, lid))), "reporting_currency": sm["reporting_currency"],
            "net_worth": sm["net_worth"], "policy": fill_policy_text(l, q)}


def activity(sid, limit=40, market=None):
    mq = " AND market=?" if market else ""
    args = (sid, market, limit) if market else (sid, limit)
    items = [{"at": r["at"], "kind": r["kind"], "currency": r["currency"], "market": r["market"], "amount": r["amount"], "text": r["note"], "listing_id": r["listing_id"], "effective_date": r["effective_date"]}
             for r in db.rows(f"SELECT * FROM sim_ledger WHERE profile_id=? AND kind NOT IN ('fee'){mq} ORDER BY at DESC, id DESC LIMIT ?", args)]
    for o in db.rows(f"SELECT * FROM sim_order WHERE profile_id=?{mq} ORDER BY updated_at DESC LIMIT ?", args):
        o = order_view(o)
        if o["status"] != "filled":
            items.append({"at": o["updated_at"], "kind": "order_" + o["status"], "listing_id": o["listing_id"], "market": o["market"],
                          "text": f"{o['side'].title()} {o['qty']} {o['ticker']} · {o['type']}{' ' + o['limit_price'] if o['limit_price'] else ''}{' stop ' + o['stop_price'] if o['stop_price'] else ''} · {o['status']}{': ' + o['reason'] if o['reason'] else ''}"})
    if not market:
        for a in db.rows("SELECT * FROM sim_audit WHERE profile_id=? AND kind IN ('renamed','settings','contribution_plan','migrated','started') ORDER BY at DESC LIMIT ?", (sid, limit)):
            dd = json.loads(a["detail"] or "{}")
            text = {"renamed": lambda: f"Renamed from “{dd.get('from')}” to “{dd.get('to')}”", "settings": lambda: "Execution assumptions changed (from now on)",
                    "contribution_plan": lambda: f"Monthly top-up for {MARKET_NAME.get(dd.get('market'), '')} set to {dd.get('after', {}).get('amount')} on day {dd.get('after', {}).get('day')}",
                    "migrated": lambda: "Moved into “My Simulations” from the single-simulation version", "started": lambda: "Simulation started"}[a["kind"]]()
            items.append({"at": a["at"], "kind": "audit_" + a["kind"], "text": text})
    return sorted(items, key=lambda x: x["at"], reverse=True)[:limit]


def ledger(sid, market=None, limit=300):
    return db.rows("SELECT * FROM sim_ledger WHERE profile_id=?" + (" AND market=?" if market else "") + " ORDER BY at DESC, id DESC LIMIT ?",
                   (sid, market, limit) if market else (sid, limit))


def audit(sid, limit=100):
    out = db.rows("SELECT * FROM sim_audit WHERE profile_id=? ORDER BY at DESC, id DESC LIMIT ?", (sid, limit))
    for a in out:
        a["detail"] = json.loads(a["detail"] or "{}")
    return out


def watchlist(sid):
    out = []
    for w in db.rows("""SELECT w.listing_id, l.ticker, l.exchange_code, l.currency, l.issuer_id, i.name FROM sim_watch w JOIN listing l ON l.id=w.listing_id
                        JOIN issuer i ON i.id=l.issuer_id WHERE w.profile_id=? ORDER BY w.added_at DESC""", (sid,)):
        q = latest_quote(w["listing_id"])
        w["quote"] = q and {"price": q["price"], "change_pct": q.get("change_pct"), "trade_date": q["trade_date"], "state": q.get("state")}
        w["held"] = bool(db.scalar("SELECT 1 FROM sim_position WHERE profile_id=? AND listing_id=? AND CAST(qty AS REAL)>0", (sid, w["listing_id"])))
        out.append(w)
    return out


def eligible(lid, owner=USER):
    """Active simulations that can trade this listing (their selected markets include its market)."""
    l = listing(lid)
    out = []
    for r in db.rows("SELECT id, name, markets FROM sim_profile WHERE owner=? AND status='active' AND is_test=0 ORDER BY COALESCE(started_at, created_at) DESC", (owner,)):
        if l["market"] in json.loads(r["markets"] or "[]"):
            out.append({"id": r["id"], "name": r["name"]})
    return {"market": l["market"], "market_name": MARKET_NAME.get(l["market"]), "simulations": out}


# ---------------------------------------------------------------------------------------------- background loop
_started = False
_last_refresh = {}
REFRESH_EVERY = 180


def tick():
    apply_contributions()
    apply_corporate_actions()
    r = evaluate()
    for p in db.rows("SELECT id FROM sim_profile WHERE is_test=0 AND status='active'"):
        last = db.scalar("SELECT MAX(at) FROM sim_snapshot WHERE profile_id=?", (p["id"],))
        if not last or last[:10] < now_iso()[:10]:
            snapshot(p["id"], "daily valuation")
    _request_quotes()
    return r


def _request_quotes():
    try:
        from . import prices
        ids = [r["listing_id"] for r in db.rows("SELECT DISTINCT o.listing_id FROM sim_order o JOIN sim_profile p ON p.id=o.profile_id WHERE o.status='pending' AND p.status='active'")]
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
    threading.Thread(target=_loop, daemon=True, name="simulation").start()
