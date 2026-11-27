"""Yahoo Finance chart API: daily history, dividends/splits and the latest regular-market quote."""
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import quote as urlq

from .. import net
from . import Provider, register

SUFFIX = {"EG-EGX": ".CA", "SA-MAIN": ".SR", "SA-NOMU": ".SR", "AE-DFM": ".AE", "AE-ADX": ".AD", "AE-NASDAQDUBAI": ".AE"}


@register
class Yahoo(Provider):
    id = "yahoo"
    name = "Yahoo Finance (chart API)"
    trust = "data-provider"
    capabilities = ("quote", "history", "index-level", "index-history")
    markets = ("EG", "SA", "AE", "US")
    homepage = "https://finance.yahoo.com"
    terms = "Personal research use; prices may be delayed. Not for redistribution. Yahoo's Egypt equity quotes are frequently stale and are validated before use."

    def symbol_for(self, listing):
        syms = json.loads(listing.get("symbols") or "{}")
        if syms.get("yahoo"):
            return syms["yahoo"]
        t = listing.get("ticker")
        if not t:
            return None
        if listing["exchange_code"].startswith("US-"):
            return t.replace(".", "-")
        sfx = SUFFIX.get(listing["exchange_code"])
        return f"{t}{sfx}" if sfx else None

    def chart(self, symbol, rng="10y", interval="1d"):
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urlq(symbol)}?range={rng}&interval={interval}&events=div%2Csplit&includeAdjustedClose=true"
        r = net.get(url, ua="Mozilla/5.0", timeout=30)
        if r.status_code != 200:
            try:
                err = r.json()["chart"]["error"]["description"]
            except Exception:
                err = f"HTTP {r.status_code}"
            raise net.FetchError(f"Yahoo: {err}", r.status_code, url)
        raw_path, h = net.archive("yahoo", r.content, "json")
        res = r.json()["chart"]["result"][0]
        meta = res["meta"]
        off = timedelta(seconds=meta.get("gmtoffset") or 0)
        ts = res.get("timestamp") or []
        q = (res.get("indicators", {}).get("quote") or [{}])[0]
        adj = (res.get("indicators", {}).get("adjclose") or [{}])[0].get("adjclose") or [None] * len(ts)
        bars = []
        for i, t in enumerate(ts):
            c = q.get("close", [None])[i]
            if c is None:
                continue
            d = (datetime.fromtimestamp(t, timezone.utc) + off).date().isoformat()
            bars.append({"d": d, "o": q["open"][i], "h": q["high"][i], "l": q["low"][i], "c": c, "a": adj[i], "v": q.get("volume", [None])[i]})
        # de-duplicate same-day bars (Yahoo sometimes emits the live bar twice)
        seen = {}
        for b in bars:
            seen[b["d"]] = b
        bars = [seen[k] for k in sorted(seen)]
        ev = res.get("events") or {}
        divs = [{"d": (datetime.fromtimestamp(int(v["date"]), timezone.utc) + off).date().isoformat(), "amount": v["amount"]} for v in (ev.get("dividends") or {}).values()]
        splits = [{"d": (datetime.fromtimestamp(int(v["date"]), timezone.utc) + off).date().isoformat(), "ratio": f'{v.get("numerator")}:{v.get("denominator")}', "value": (v.get("numerator") or 1) / (v.get("denominator") or 1)} for v in (ev.get("splits") or {}).values()]
        price = meta.get("regularMarketPrice")
        mt = meta.get("regularMarketTime")
        obs = datetime.fromtimestamp(mt, timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z") if mt else None
        prev = None
        if meta.get("fulldayChange") is not None and price is not None:
            prev = round(price - meta["fulldayChange"], 6)
        elif len(bars) >= 2:
            last_d = (datetime.fromtimestamp(mt, timezone.utc) + off).date().isoformat() if mt else bars[-1]["d"]
            prior = [b for b in bars if b["d"] < last_d]
            prev = prior[-1]["c"] if prior else None
        return {
            "url": url, "raw": raw_path, "hash": h, "status": r.status_code,
            "symbol": symbol, "name": meta.get("longName") or meta.get("shortName"), "currency": meta.get("currency"),
            "exchange": meta.get("fullExchangeName"), "timezone": meta.get("exchangeTimezoneName"),
            "price": price, "prev_close": prev, "obs_time": obs,
            "trade_date": (datetime.fromtimestamp(mt, timezone.utc) + off).date().isoformat() if mt else None,
            "bars": bars, "dividends": divs, "splits": splits,
        }
