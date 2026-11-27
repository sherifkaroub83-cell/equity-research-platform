"""Mubasher (english.mubasher.info): server-rendered market pages for EGX, Saudi Exchange and DFM.

The public market page embeds the data it was rendered with (Angular transfer state):
every market index with its price date, value, change and previous close; 3 months of daily
candles for the headline index; recent issuer announcements and market news.
The JSON API behind it requires a session token and is NOT used.
"""
import html as htmlmod
import json
import re
from datetime import datetime, timezone

from .. import net
from . import Provider, register

MARKET_SLUG = {"EG": "EGX", "SA": "TDWL", "AE-DFM": "DFM"}


@register
class Mubasher(Provider):
    id = "mubasher"
    name = "Mubasher Info (market pages)"
    trust = "data-provider"
    capabilities = ("index-level", "index-history", "news")
    markets = ("EG", "SA", "AE")
    homepage = "https://english.mubasher.info"
    terms = "Public, server-rendered market pages read once per refresh. The token-protected API is not used."

    def market(self, slug):
        url = f"https://english.mubasher.info/markets/{slug}"
        r = net.get(url, timeout=40)
        if r.status_code != 200:
            raise net.FetchError(f"Mubasher HTTP {r.status_code}", r.status_code, url)
        raw, hh = net.archive("mubasher", r.content)
        h = r.text
        i = h.find('id="ng-state"')
        if i < 0:
            raise net.FetchError("Mubasher page did not include rendered market data", 200, url)
        state = json.loads(h[h.find(">", i) + 1:h.find("</script>", i)])
        out = {"url": url, "raw": raw, "hash": hh, "indices": [], "candles": {}, "news": [], "announcements": []}
        for v in state.values():
            if not isinstance(v, dict) or "u" not in v:
                continue
            u = v["u"]
            data = (v.get("b") or {}).get("data")
            if data is None:
                continue
            if re.search(r"/marketIndex/[A-Z]+$", u.split("?")[0]) and isinstance(data, dict):
                out["indices"] = data.get("indices") or []
            elif "/chart" in u and isinstance(data, dict):
                bars = []
                for c in data.get("candles") or []:
                    d = datetime.fromtimestamp(c["time"] / 1000, timezone.utc).date().isoformat()
                    bars.append({"d": d, "o": c.get("open"), "h": c.get("high"), "l": c.get("low"), "c": c.get("close")})
                out["candles"][data.get("code")] = bars
            elif u.split("?")[0].endswith("/news") and isinstance(data, list):
                for n in data:
                    slug_t = re.sub(r"[^A-Za-z0-9]+", "-", htmlmod.unescape(n.get("headline", ""))).strip("-")
                    out["news"].append({
                        "title": htmlmod.unescape(n.get("headline", "")),
                        "url": f"https://english.mubasher.info/news/{n.get('newsId')}/{slug_t}",
                        "published_at": n.get("publishDate"),
                    })
            elif u.split("?")[0].endswith("/announcements") and isinstance(data, list):
                for n in data:
                    out["announcements"].append({
                        "title": htmlmod.unescape(n.get("headline", "")), "symbol": n.get("symbol"),
                        "published_at": n.get("announcementDate"),
                        "url": f"https://english.mubasher.info/news/{ {'EGX': 'eg', 'TDWL': 'sa', 'DFM': 'ae'}.get(slug, 'eg') }/now/announcements",
                        "id": n.get("announcementId"),
                    })
        return out
