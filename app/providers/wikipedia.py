"""Wikipedia constituent tables (secondary reference, dated by page revision).

Used only where no official constituent file is reachable. The S&P 500 table carries each
company's CIK, so listings are matched by SEC identity rather than by name.
"""
from bs4 import BeautifulSoup

from .. import net
from . import Provider, register

UA = "EquityResearchPlatform/1.0 (personal research tool; https://www.mediawiki.org/wiki/API:Etiquette)"
PAGES = {"SPX": "List_of_S&P_500_companies"}


@register
class Wikipedia(Provider):
    id = "wikipedia"
    name = "Wikipedia constituent lists (secondary reference)"
    trust = "reference"
    capabilities = ("membership",)
    markets = ("US",)
    homepage = "https://en.wikipedia.org"
    terms = "CC BY-SA content via the MediaWiki API with an identifying user agent. Secondary source: dated by page revision, not by the index provider."

    def constituents(self, index_id):
        page = PAGES.get(index_id)
        if not page:
            return None
        from urllib.parse import quote
        url = f"https://en.wikipedia.org/w/api.php?action=parse&page={quote(page)}&prop=text|revid&format=json&formatversion=2"
        r = net.get(url, ua=UA, timeout=40)
        if r.status_code != 200:
            raise net.FetchError(f"Wikipedia HTTP {r.status_code}", r.status_code, url)
        raw, h = net.archive("wikipedia", r.content, "json")
        d = r.json()["parse"]
        rv = net.get(f"https://en.wikipedia.org/w/api.php?action=query&prop=revisions&revids={d['revid']}&rvprop=timestamp&format=json&formatversion=2", ua=UA)
        ts = rv.json()["query"]["pages"][0]["revisions"][0]["timestamp"]
        s = BeautifulSoup(d["text"], "lxml")
        t = s.find("table", id="constituents")
        rows = []
        hdr = [th.get_text(" ", strip=True) for th in t.find("tr").find_all(["th", "td"])]
        for tr in t.find_all("tr")[1:]:
            cells = [td.get_text(" ", strip=True) for td in tr.find_all(["td", "th"])]
            if len(cells) < len(hdr):
                continue
            rec = dict(zip(hdr, cells))
            rows.append({"ticker": rec.get("Symbol"), "name": rec.get("Security"), "cik": rec.get("CIK"), "added": rec.get("Date added"), "sector": rec.get("GICS Sector")})
        page_url = f"https://en.wikipedia.org/w/index.php?title={quote(page)}&oldid={d['revid']}"
        return {"url": page_url, "api_url": url, "raw": raw, "hash": h, "revision": d["revid"], "as_of": ts, "rows": rows}
