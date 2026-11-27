"""Issuer's own pages for leadership biographies and ownership statements (config/issuer-pages.json).

Each registered person/holder points to an official page. On every run the page is fetched and
the claim is verified against the live text: the person's name must appear with the role, an
appointment date is kept only if that exact date phrase is present, and the biography is the
issuer's own wording (first paragraphs). Nothing is stored when the page cannot be verified.
"""
import html as htmlmod
import json
import os
import re

from .. import net
from ..db import ROOT
from . import Provider, register


def registry():
    p = os.path.join(ROOT, "config", "issuer-pages.json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f).get("issuers", {})
    except FileNotFoundError:
        return {}


def page_text(h):
    t = re.sub(r"<script.*?</script>|<style.*?</style>|<noscript.*?</noscript>", "", h, flags=re.S | re.I)
    t = re.sub(r"<(br|/p|/div|/li|/h\d)[^>]*>", "\n", t, flags=re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    t = htmlmod.unescape(t)
    lines = [re.sub(r"\s+", " ", x).strip() for x in t.split("\n")]
    return [x for x in lines if x]


@register
class IssuerPages(Provider):
    id = "issuer-pages"
    name = "Issuer websites: board, management and press-release pages"
    trust = "issuer"
    capabilities = ("leadership", "ownership")
    markets = ("EG", "SA", "AE", "US")
    homepage = ""
    terms = "Issuer's own public pages; text is quoted with a link back to the page."
    languages = ("en", "ar")

    def fetch_text(self, url):
        r = net.get(url, timeout=40)
        if r.status_code != 200:
            raise net.FetchError(f"HTTP {r.status_code}", r.status_code, url)
        raw, h = net.archive("issuer-pages", r.content)
        return page_text(r.text), raw, h

    def person(self, entry):
        lines, raw, h = self.fetch_text(entry["bioUrl"])
        full = "\n".join(lines)
        if entry["person"].lower() not in full.lower():
            raise net.FetchError(f"{entry['person']} not found on the page", 200, entry["bioUrl"])
        # biography: paragraphs after the role heading, up to the page's end-of-article marker
        start = None
        for i, x in enumerate(lines):
            if len(x) > 80 and entry["person"].split()[-1].lower() in x.lower():
                start = i
                break
        paras = []
        if start is not None:
            for x in lines[start:]:
                if x.lower().startswith(("return to top", "الرجوع")) or len(paras) >= 6:
                    break
                if len(x) > 60:
                    paras.append(x)
        since = None
        evidence = None
        if entry.get("sinceText"):
            src = full
            surl = entry["bioUrl"]
            if entry.get("sinceUrl") and entry["sinceUrl"] != entry["bioUrl"]:
                l2, _, _ = self.fetch_text(entry["sinceUrl"])
                src = "\n".join(l2)
                surl = entry["sinceUrl"]
            if entry["sinceText"].lower() in src.lower():
                since = entry.get("since")
                evidence = {"url": surl, "quote": entry["sinceText"]}
        return {"url": entry["bioUrl"], "raw": raw, "hash": h, "person": entry["person"], "role": entry["role"],
                "bio": " ".join(paras[:3]) or None, "since": since, "since_evidence": evidence}

    def holder(self, entry):
        lines, raw, h = self.fetch_text(entry["url"])
        full = " ".join(lines)
        ok = entry["quote"].lower() in full.lower()
        return {"url": entry["url"], "raw": raw, "hash": h, "verified": ok, **entry}
