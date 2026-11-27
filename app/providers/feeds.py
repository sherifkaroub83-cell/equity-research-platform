"""RSS / Atom news and announcement feeds (config/feeds.json)."""
import email.utils
import hashlib
import json
import os
import re
from datetime import timezone
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

from lxml import etree

from .. import net
from ..db import ROOT
from . import Provider, register

ATOM = "{http://www.w3.org/2005/Atom}"


def feeds():
    with open(os.path.join(ROOT, "config", "feeds.json"), encoding="utf-8") as f:
        return json.load(f)["feeds"]


def norm_url(u):
    p = urlsplit(u.strip())
    q = [(k, v) for k, v in parse_qsl(p.query) if not k.lower().startswith(("utm_", "fbclid", "ocid", "cmpid"))]
    return urlunsplit((p.scheme.lower(), p.netloc.lower().removeprefix("www."), p.path.rstrip("/"), urlencode(q), ""))


def dedupe_key(title, url):
    t = re.sub(r"[^a-z0-9\u0600-\u06ff]+", " ", (title or "").lower()).strip()
    return hashlib.sha1((t[:120]).encode("utf-8")).hexdigest()[:20], hashlib.sha1(norm_url(url).encode()).hexdigest()[:20]


def _date(s):
    if not s:
        return None
    s = s.strip()
    try:
        d = email.utils.parsedate_to_datetime(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except Exception:
        pass
    m = re.match(r"(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d(:\d\d)?)(.*)", s)
    if m:
        from datetime import datetime
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if d.tzinfo is None:
                d = d.replace(tzinfo=timezone.utc)
            return d.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        except Exception:
            return m.group(1) + "T" + m.group(2) + "Z"
    return None


@register
class Feeds(Provider):
    id = "feeds"
    name = "RSS / Atom feeds of trusted publishers"
    trust = "press"
    capabilities = ("news",)
    markets = ("EG", "SA", "AE", "US")
    homepage = ""
    terms = "Headlines, timestamps and links only, as published in each outlet's public feed; articles open at the publisher."

    def fetch(self, feed):
        ua = None
        if "sec.gov" in feed["url"]:
            from .sec import ua as sec_ua
            ua = sec_ua()
        r = net.get(feed["url"], ua=ua, timeout=30, accept="application/rss+xml, application/atom+xml, application/xml, text/xml")
        if r.status_code != 200:
            raise net.FetchError(f"HTTP {r.status_code}", r.status_code, feed["url"])
        root = etree.fromstring(r.content, parser=etree.XMLParser(recover=True, resolve_entities=False, no_network=True))
        items = []
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            link = (it.findtext("link") or "").strip()
            pub = _date(it.findtext("pubDate") or it.findtext("{http://purl.org/dc/elements/1.1/}date"))
            src = it.find("source")
            publisher = src.text.strip() if src is not None and src.text else None
            if title and link:
                items.append({"title": title, "url": link, "published_at": pub, "publisher": publisher})
        for e in root.iter(ATOM + "entry"):
            title = (e.findtext(ATOM + "title") or "").strip()
            ln = e.find(ATOM + "link")
            link = ln.get("href") if ln is not None else ""
            pub = _date(e.findtext(ATOM + "updated") or e.findtext(ATOM + "published"))
            if title and link:
                items.append({"title": title, "url": link, "published_at": pub, "publisher": None})
        return {"url": feed["url"], "items": items}
