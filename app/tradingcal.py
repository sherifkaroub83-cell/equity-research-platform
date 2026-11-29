"""Exchange trading calendars: sessions, weekends, holidays and the market status shown on every page.

Hours and weekends are the exchanges' regular schedules. Holidays come from config/market-calendar.json; Islamic
holidays follow the lunar calendar and are entered as announced or expected (marked 'approximate' there). A day
that is not in the file is treated as a trading day if it is not a weekend.
"""
import json
import os
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .db import ROOT

# exchange -> timezone, trading weekdays (Mon=0), open, close
EXCHANGES = {
    "EG-EGX": ("Africa/Cairo", (6, 0, 1, 2, 3), time(10, 0), time(14, 30)),
    "SA-MAIN": ("Asia/Riyadh", (6, 0, 1, 2, 3), time(10, 0), time(15, 0)),
    "SA-NOMU": ("Asia/Riyadh", (6, 0, 1, 2, 3), time(10, 0), time(15, 0)),
    "AE-DFM": ("Asia/Dubai", (0, 1, 2, 3, 4), time(10, 0), time(15, 0)),
    "AE-ADX": ("Asia/Dubai", (0, 1, 2, 3, 4), time(10, 0), time(15, 0)),
    "AE-NASDAQDUBAI": ("Asia/Dubai", (0, 1, 2, 3, 4), time(10, 0), time(15, 0)),
    "US-NYSE": ("America/New_York", (0, 1, 2, 3, 4), time(9, 30), time(16, 0)),
    "US-NASDAQ": ("America/New_York", (0, 1, 2, 3, 4), time(9, 30), time(16, 0)),
    "US-NYSEAMERICAN": ("America/New_York", (0, 1, 2, 3, 4), time(9, 30), time(16, 0)),
    "US-NYSEARCA": ("America/New_York", (0, 1, 2, 3, 4), time(9, 30), time(16, 0)),
    "US-CBOE": ("America/New_York", (0, 1, 2, 3, 4), time(9, 30), time(16, 0)),
    "US-IEX": ("America/New_York", (0, 1, 2, 3, 4), time(9, 30), time(16, 0)),
    "US-TXSE": ("America/New_York", (0, 1, 2, 3, 4), time(9, 30), time(16, 0)),
}
MARKET_MAIN = {"EG": "EG-EGX", "SA": "SA-MAIN", "AE": "AE-DFM", "US": "US-NYSE"}
_cfg = None


def _config():
    global _cfg
    if _cfg is None:
        p = os.path.join(ROOT, "config", "market-calendar.json")
        try:
            with open(p, encoding="utf-8") as f:
                _cfg = json.load(f)
        except FileNotFoundError:
            _cfg = {"markets": {}}
    return _cfg


def _holidays(exchange):
    m = exchange.split("-")[0]
    return {h["date"]: h for h in _config().get("markets", {}).get(m, {}).get("holidays", [])}


def _early(exchange):
    m = exchange.split("-")[0]
    return {h["date"]: h for h in _config().get("markets", {}).get(m, {}).get("early_close", [])}


def tz(exchange):
    return ZoneInfo(EXCHANGES.get(exchange, EXCHANGES["US-NYSE"])[0])


def is_trading_day(exchange, d):
    tzname, days, _, _ = EXCHANGES[exchange]
    return d.weekday() in days and d.isoformat() not in _holidays(exchange)


def session(exchange, d):
    """(open, close) as aware datetimes for a trading day, else None."""
    if not is_trading_day(exchange, d):
        return None
    tzname, _, o, c = EXCHANGES[exchange]
    e = _early(exchange).get(d.isoformat())
    if e:
        c = time.fromisoformat(e["close"])
    z = ZoneInfo(tzname)
    return datetime.combine(d, o, z), datetime.combine(d, c, z)


def status(exchange, now=None):
    """Market status for display and refresh scheduling."""
    z = tz(exchange)
    now = (now or datetime.now(z)).astimezone(z)
    today = now.date()
    s = session(exchange, today)
    hol = _holidays(exchange).get(today.isoformat())
    if s and s[0] <= now < s[1]:
        state, label = "open", f"Open · closes {s[1]:%H:%M}"
    elif s and now < s[0]:
        state, label = "pre-open", f"Opens {s[0]:%H:%M}"
    else:
        state = "closed"
        label = "Closed" + (f" · {hol['name']}" if hol else (" · weekend" if today.weekday() not in EXCHANGES[exchange][1] else ""))
    nxt = next_open(exchange, now)
    last = last_session(exchange, now)
    return {"exchange": exchange, "state": state, "label": label, "local_time": now.isoformat(), "timezone": str(z),
            "next_open": nxt.isoformat() if nxt else None, "last_session": last.isoformat() if last else None,
            "session_close": s[1].isoformat() if s else None, "holiday": hol,
            "hours": f"{EXCHANGES[exchange][2]:%H:%M}-{EXCHANGES[exchange][3]:%H:%M}"}


def next_open(exchange, now=None):
    z = tz(exchange)
    now = (now or datetime.now(z)).astimezone(z)
    d = now.date()
    for i in range(0, 15):
        s = session(exchange, d + timedelta(days=i))
        if s and s[0] > now:
            return s[0]
    return None


def last_session(exchange, now=None):
    """The latest trading day whose session has started (today while open, else the latest completed one)."""
    z = tz(exchange)
    now = (now or datetime.now(z)).astimezone(z)
    d = now.date()
    for i in range(0, 15):
        dd = d - timedelta(days=i)
        s = session(exchange, dd)
        if s and s[0] <= now:
            return dd
    return None


def session_close_utc(exchange, d):
    """The close of a trading day as UTC ISO (used when a provider gives only the session date)."""
    s = session(exchange, d) or (datetime.combine(d, EXCHANGES[exchange][3], tz(exchange)), None)
    c = s[1] if s[1] else s[0]
    return c.astimezone(ZoneInfo("UTC")).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def last_completed(exchange, now=None):
    """The latest trading day whose session has closed."""
    z = tz(exchange)
    now = (now or datetime.now(z)).astimezone(z)
    d = now.date()
    for i in range(0, 15):
        dd = d - timedelta(days=i)
        s = session(exchange, dd)
        if s and s[1] <= now:
            return dd
    return None


def stale_cutoff(exchange, now=None):
    """Quotes from a session before this date are stale. While a market is open, the previous session's close is
    still current (delayed quotes for today may not have arrived yet); once it closes, only today's session is."""
    lc = last_completed(exchange, now)
    return lc.isoformat() if lc else None


def prev_session(exchange, d):
    """The trading day before d."""
    for i in range(1, 15):
        dd = d - timedelta(days=i)
        if is_trading_day(exchange, dd):
            return dd
    return None


def quote_state(exchange, trade_date, obs_time=None, quote_type=None, now=None):
    """Freshness of a stored quote judged against the exchange's sessions (never by calendar age alone).
    state: delayed | live | session_close | previous_close | stale | unavailable
      delayed / live  - an observation from today's session while the market is open
      session_close   - the close (or last observation) of the latest completed session while the market is not open
      previous_close  - the market is open, but the newest observation is the previous session's
      stale           - older than the latest completed session (or than the previous one while open)
      unavailable     - no session date / observation time"""
    if not trade_date:
        return {"state": "unavailable", "label": "Timestamp unavailable", "detail": "the source gave no session date or observation time"}
    if exchange not in EXCHANGES:
        return {"state": "session_close", "label": f"Session {trade_date}", "detail": "no trading calendar for this exchange"}
    z = tz(exchange)
    now = (now or datetime.now(z)).astimezone(z)
    st = status(exchange, now)
    today = now.date().isoformat()
    lc = last_completed(exchange, now)
    lcs = lc.isoformat() if lc else ""
    age_min = None
    if obs_time:
        try:
            age_min = round((now - datetime.fromisoformat(obs_time.replace("Z", "+00:00"))).total_seconds() / 60)
        except ValueError:
            age_min = None
    qt = (quote_type or "").lower()
    if st["state"] == "open":
        if trade_date >= today:
            live = age_min is not None and age_min <= 2
            return {"state": "live" if live else "delayed", "label": "Live" if live else (f"Delayed {age_min} min" if age_min is not None else "Delayed"),
                    "detail": f"today's session, observed {age_min} min ago" if age_min is not None else "today's session"}
        if trade_date == lcs:
            return {"state": "previous_close", "label": "Previous close", "detail": f"the market is open, but the newest observation is the close of {trade_date}: no current-session price from this source yet"}
        return {"state": "stale", "label": "Stale", "detail": f"from {trade_date}; the latest completed session is {lcs}"}
    if trade_date >= lcs:
        if "intraday" in qt and trade_date == lcs and trade_date == today:
            return {"state": "session_close", "label": "Last delayed quote", "detail": f"last delayed quote of today's session; the official close may differ slightly"}
        return {"state": "session_close", "label": "Session close" if "close" in qt or "end-of-day" in qt or "intraday" not in qt else "Last quote of session",
                "detail": f"close of {trade_date}, the latest completed session (market {st['state']})"}
    return {"state": "stale", "label": "Stale", "detail": f"from {trade_date}; the latest completed session is {lcs}"}
