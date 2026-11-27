"""Company logo from the issuer's own website (touch icon / site icon / favicon)."""
import re
from urllib.parse import urljoin

from .. import net
from . import Provider, register


@register
class Website(Provider):
    id = "website"
    name = "Issuer website (logo / site icon)"
    trust = "issuer"
    capabilities = ("logo",)
    markets = ("EG", "SA", "AE", "US")
    terms = "Reads the site icon the issuer publishes on its own homepage."

    def logo(self, website):
        if not website:
            return None
        base = website if website.startswith("http") else "https://" + website
        try:
            r = net.get(base, timeout=20)
        except net.FetchError:
            r = None
        cands = []
        if r is not None and r.status_code == 200 and "html" in r.headers.get("content-type", ""):
            h = r.text[:200_000]
            for m in re.finditer(r"<link\b[^>]*>", h, re.I):
                tag = m.group(0)
                rel = re.search(r'rel=["\']([^"\']+)', tag, re.I)
                href = re.search(r'href=["\']([^"\']+)', tag, re.I)
                if not rel or not href:
                    continue
                rel = rel.group(1).lower()
                size = re.search(r'sizes=["\'](\d+)', tag)
                score = 0
                if "apple-touch-icon" in rel:
                    score = 300
                elif "icon" in rel:
                    score = 100 + (int(size.group(1)) if size else 16)
                else:
                    continue
                if href.group(1).lower().endswith(".svg"):
                    score += 150
                cands.append((score, urljoin(str(r.url), href.group(1))))
            base = str(r.url)
        cands.sort(reverse=True)
        cands.append((0, urljoin(base, "/apple-touch-icon.png")))
        cands.append((0, urljoin(base, "/favicon.ico")))
        for _, u in cands:
            try:
                ir = net.get(u, timeout=20)
            except net.FetchError:
                continue
            ct = ir.headers.get("content-type", "").split(";")[0]
            if ir.status_code == 200 and (ct.startswith("image/") or u.endswith((".ico", ".png", ".svg"))) and 100 < len(ir.content) < 400_000:
                if ct in ("", "application/octet-stream", "text/plain"):
                    ct = "image/svg+xml" if u.endswith(".svg") else "image/png" if u.endswith(".png") else "image/x-icon"
                if ct == "text/html":
                    continue
                return {"url": u, "content": ir.content, "mime": ct}
        return None
