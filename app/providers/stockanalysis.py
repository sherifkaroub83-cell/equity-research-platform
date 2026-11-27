"""stockanalysis.com: quotes, recent daily history, company profile and key executives.

Profile, description and executives on this site are supplied by S&P Global Market Intelligence
(stated on every company page); quotes are end-of-day or delayed.
"""
import html as htmlmod
import re
from datetime import datetime, timezone

from .. import net
from . import Provider, register

SLUG = {"EG-EGX": "egx", "SA-MAIN": "tadawul", "SA-NOMU": "tadawul", "AE-DFM": "dfm", "AE-ADX": "adx", "AE-NASDAQDUBAI": "dfm"}
LIST_PAGE = {"EG-EGX": "https://stockanalysis.com/list/egyptian-stock-exchange/"}


def _num(s):
    if s is None:
        return None
    s = s.strip()
    if s.startswith("."):
        s = "0" + s
    if s.startswith("-."):
        s = "-0" + s[1:]
    try:
        return float(s)
    except ValueError:
        return None


def _field(obj, key):
    m = re.search(r'(?:^|[,{])' + re.escape(key) + r':("(?:[^"\\]|\\.)*"|[-\d.e]+|true|false|null|void 0)', obj)
    if not m:
        return None
    v = m.group(1)
    if v.startswith('"'):
        return v[1:-1].encode().decode("unicode_escape", errors="ignore") if "\\u" in v else v[1:-1]
    if v in ("true", "false"):
        return v == "true"
    if v in ("null", "void 0"):
        return None
    return _num(v)


def _text(h):
    t = re.sub(r"<script.*?</script>|<style.*?</style>", "", h, flags=re.S)
    t = re.sub(r"<[^>]+>", "\n", t)
    t = htmlmod.unescape(t)
    return [x.strip() for x in t.split("\n") if x.strip()]


@register
class StockAnalysis(Provider):
    id = "stockanalysis"
    name = "Stock Analysis (stockanalysis.com; profiles from S&P Global Market Intelligence)"
    trust = "data-provider"
    capabilities = ("quote", "history", "profile", "leadership", "identity")
    markets = ("EG", "SA", "AE", "US")
    homepage = "https://stockanalysis.com"
    terms = "Public pages read one at a time on user request (no bulk crawling). End-of-day/delayed quotes. Profile data credited to S&P Global Market Intelligence."

    def base(self, listing):
        ex = listing["exchange_code"]
        t = listing.get("ticker")
        if not t:
            return None
        if ex.startswith("US-"):
            return f"https://stockanalysis.com/stocks/{t.lower()}/"
        slug = SLUG.get(ex)
        return f"https://stockanalysis.com/quote/{slug}/{t}/" if slug else None

    def _get(self, url):
        r = net.get(url, timeout=30)
        if r.status_code != 200:
            raise net.FetchError(f"stockanalysis.com HTTP {r.status_code}", r.status_code, url)
        if "requires JavaScript to verify your browser" in r.text[:2000]:
            raise net.FetchError("stockanalysis.com returned a browser-verification page", r.status_code, url)
        raw, h = net.archive("stockanalysis", r.content)
        return r.text, raw, h

    def quote(self, listing):
        url = self.base(listing)
        if not url:
            raise net.FetchError("No ticker resolved for this listing yet")
        h, raw, hh = self._get(url)
        m = re.search(r"quote:\{([^{}]*)\}", h)
        if not m:
            raise net.FetchError("Quote block not found on page", None, url)
        q = m.group(1)
        ts = _field(q, "ts")
        obs = datetime.fromtimestamp(ts / 1000, timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z") if ts else None
        cur = re.search(r'curr:\{main:"([A-Z]{3})",price:"([A-Z]{3})"', h)
        mcap = re.search(r"marketCap:([\d.e+]+)", h)
        u = _field(q, "u") or ""
        return {
            "url": url, "raw": raw, "hash": hh, "status": 200,
            "price": _field(q, "p"), "prev_close": _field(q, "cl"), "change": _field(q, "c"), "change_pct": _field(q, "cp"),
            "obs_time": obs, "trade_date": _field(q, "td"), "label": u,
            "delay": "end-of-day" if "close" in u.lower() else "delayed",
            "market_state": _field(q, "ms"), "currency": cur.group(2) if cur else None,
            "fin_currency": cur.group(1) if cur else None,
            "market_cap": _num(mcap.group(1)) if mcap else None,
            "volume": _field(q, "v"),
        }

    def history(self, listing):
        url = (self.base(listing) or "") + "history/"
        h, raw, hh = self._get(url)
        bars = []
        for m in re.finditer(r"\{([^{}]*?t:\"\d{4}-\d\d-\d\d\"[^{}]*)\}", h):
            o = m.group(1)
            d = _field(o, "t")
            c = _field(o, "c")
            if d and c is not None:
                bars.append({"d": d, "o": _field(o, "o"), "h": _field(o, "h"), "l": _field(o, "l"), "c": c, "a": _field(o, "a"), "v": _field(o, "v")})
        uniq = {b["d"]: b for b in bars}
        return {"url": url, "raw": raw, "hash": hh, "bars": [uniq[k] for k in sorted(uniq)]}

    def profile(self, listing):
        url = (self.base(listing) or "") + "company/"
        h, raw, hh = self._get(url)
        lines = _text(h)

        def after(label, n=1):
            for i, x in enumerate(lines):
                if x == label and i + n < len(lines):
                    return lines[i + n]
            return None

        desc = []
        di = next((i for i, x in enumerate(lines) if x.endswith("Company Description")), None)
        if di is not None:
            i = di + 1
            while i < len(lines) and len(lines[i]) <= 60 and i < di + 4:
                i += 1  # skip markup fragments
            while i < len(lines) and len(lines[i]) > 60:
                desc.append(lines[i])
                i += 1
        execs = []
        if "Key Executives" in lines:
            i = lines.index("Key Executives")
            if lines[i + 1:i + 3] == ["Name", "Position"]:
                j = i + 3
                name_rx = re.compile(r"^[A-Z][A-Za-z.'\-]+(?: [A-Za-z.'\-]+){1,5}$")
                while j + 1 < len(lines) and len(execs) < 15 and name_rx.match(lines[j]) and re.search(r"[A-Za-z]{3}", lines[j + 1]) and not lines[j].startswith("Data Source"):
                    execs.append({"person": lines[j], "role": lines[j + 1]})
                    j += 2
        updated = None
        lu = after("Last updated:")
        if lu:
            try:
                updated = datetime.strptime(lu, "%b %d, %Y").date().isoformat()
            except ValueError:
                updated = lu
        emp = after("Employees")
        site = after("Website")
        return {
            "url": url, "raw": raw, "hash": hh,
            "description": " ".join(desc) or None,
            "industry": after("Industry"), "sector": after("Sector"),
            "founded": after("Founded"), "ceo": after("CEO"),
            "website": site if site and "." in site and " " not in site else None,
            "employees": int(emp.replace(",", "")) if emp and emp.replace(",", "").isdigit() else None,
            "isin": after("ISIN Number"), "reporting_currency": after("Reporting Currency"),
            "fiscal_year": after("Fiscal Year"), "ticker": after("Ticker Symbol"),
            "executives": execs, "as_of": updated,
            "credit": "S&P Global Market Intelligence" if "S&amp;P Global Market Intelligence" in h or "S&P Global Market Intelligence" in h else None,
        }

    def search(self, query):
        """Provider symbol search: [{'slug': 'egx', 'ticker': 'ORAS', 'name': 'Orascom Construction PLC'}]."""
        from urllib.parse import quote as q
        url = f"https://stockanalysis.com/api/search?q={q(query)}"
        r = net.get(url, timeout=20)
        if r.status_code != 200:
            raise net.FetchError(f"stockanalysis.com search HTTP {r.status_code}", r.status_code, url)
        try:
            data = r.json().get("data") or []
        except ValueError:
            return []
        out = []
        for d in data:
            s = d.get("s") or ""
            if "/" in s and d.get("st") == "s":
                slug, t = s.split("/", 1)
                out.append({"slug": slug, "ticker": t, "name": d.get("n")})
        return out

    def overview(self, listing):
        """Identity and 'About' facts printed on the quote page itself. Used to verify a candidate symbol (full name,
        exchange, trading currency) and as the profile when the separate /company/ page does not exist."""
        url = self.base(listing)
        if not url:
            raise net.FetchError("No ticker resolved for this listing yet")
        h, raw, hh = self._get(url)
        lines = _text(h)

        def after(label):
            for i, x in enumerate(lines):
                if x == label and i + 1 < len(lines):
                    return lines[i + 1]
            return None
        cur = re.search(r'curr:\{main:"([A-Z]{3})",price:"([A-Z]{3})"', h)
        name_full = re.search(r'nameFull:"([^"]+)"', h)
        ex_code = re.search(r'exchange_code:"([^"]+)"', h)
        desc = _field(h, "description")
        emp = after("Employees")
        return {"url": url, "raw": raw, "hash": hh, "page": "quote overview",
                "name_full": htmlmod.unescape(name_full.group(1)) if name_full else None,
                "exchange_code": ex_code.group(1) if ex_code else None,
                "currency": cur.group(2) if cur else None, "fin_currency": cur.group(1) if cur else None,
                "description": htmlmod.unescape(desc) if isinstance(desc, str) and len(desc) > 60 else None,
                "employees": int(emp.replace(",", "")) if emp and emp.replace(",", "").isdigit() else None,
                "ticker": after("Ticker Symbol"), "isin": None, "website": None, "industry": None, "sector": None, "founded": None,
                "reporting_currency": None, "fiscal_year": None, "executives": [], "as_of": None,   # a quote page shows the trading currency, not the reporting currency
                "credit": "S&P Global Market Intelligence" if "S&P Global Market Intelligence" in h or "S&amp;P Global Market Intelligence" in h else None}

    def profile_any(self, listing):
        """The /company/ profile page, or - where the provider has none for this listing (HTTP 404) - the quote page's overview."""
        try:
            return self.profile(listing)
        except net.FetchError as e:
            if getattr(e, "status", None) == 404 or "HTTP 404" in str(e):
                o = self.overview(listing)
                o["note"] = "the provider has no company-profile page for this listing; description and headcount taken from its quote page"
                return o
            raise

    def ticker_list(self, exchange_code):
        url = LIST_PAGE.get(exchange_code)
        if not url:
            return None
        h, raw, hh = self._get(url)
        out = [{"ticker": t, "name": htmlmod.unescape(n)} for _, t, n in re.findall(r'\{no:(\d+),s:"[a-z]+/([^"]+)",n:"([^"]+)"', h)]
        return {"url": url, "raw": raw, "hash": hh, "items": out}
