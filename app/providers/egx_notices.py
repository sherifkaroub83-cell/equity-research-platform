"""EGX index review notices: dated additions/deletions for EGX30, EGX70 EWI and EGX100 EWI.

egx.com.eg is behind a bot challenge, so the official notices are read from where EGX's own
text is republished verbatim (Mondo Visione exchange-news service, Enterprise's hosted copy of
the EGX PDF). Documents are listed in config/index-sources.json with their effective dates.
"""
import io
import json
import os
import re

from bs4 import BeautifulSoup

from .. import net
from ..db import ROOT
from . import Provider, register

SECTIONS = [
    (re.compile(r"EGX30\s*,?\s*EGX30 Capped", re.I), "EGX30"),
    (re.compile(r"^EGX70\s*EWI$", re.I), "EGX70EWI"),
    (re.compile(r"^EGX100\s*EWI$", re.I), "EGX100EWI"),
    (re.compile(r"EGX33\s*Shariah", re.I), "EGX33"),
    (re.compile(r"EGX35\s*-?\s*LV", re.I), "EGX35LV"),
    (re.compile(r"T-\s*Bonds", re.I), "TBONDS"),
    (re.compile(r"Sectoral Indices", re.I), "SECTOR"),
]


def notices():
    p = os.path.join(ROOT, "config", "index-sources.json")
    with open(p, encoding="utf-8") as f:
        return json.load(f)["egxNotices"]


def _section(text):
    t = " ".join(text.split())
    for rx, sid in SECTIONS:
        if rx.search(t):
            return sid
    return None


def parse_pdf(content):
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(io.BytesIO(content))
    out = {}
    section = None
    cols = None  # (add_num_x, del_num_x)
    for pi in range(len(pdf)):
        pg = pdf[pi]
        tp = pg.get_textpage()
        items = []
        for i in range(tp.count_rects()):
            l, b, r, t = tp.get_rect(i)
            s = tp.get_text_bounded(l, b, r, t).strip()
            if not s:
                continue
            m = re.match(r"^(\d{1,3})\s+(\D.*)$", s)
            if m:  # a row number merged with the start of the name
                items.append({"y": (t + b) / 2, "top": t, "x": l, "s": m.group(1)})
                items.append({"y": (t + b) / 2, "top": t, "x": l + 22, "s": m.group(2)})
            else:
                items.append({"y": (t + b) / 2, "top": t, "x": l, "s": s})
        items.sort(key=lambda it: (-round(it["top"]), it["x"]))
        # group into visual lines
        lines = []
        for it in items:
            if lines and abs(lines[-1]["y"] - it["y"]) < 3.5:
                lines[-1]["items"].append(it)
            else:
                lines.append({"y": it["y"], "items": [it]})
        # walk lines, detect section titles and header rows, collect table fragments per section
        pending = []  # (section, cols, item)
        for ln in lines:
            txt = " ".join(i["s"] for i in sorted(ln["items"], key=lambda i: i["x"]))
            if re.search(r"\bAdditions\b", txt) and re.search(r"\bDeletions\b", txt):
                nos = [i for i in ln["items"] if i["s"].startswith("No")]
                adds = [i for i in ln["items"] if i["s"] == "Additions"]
                dels = [i for i in ln["items"] if i["s"] == "Deletions"]
                if len(nos) >= 2 and adds and dels:
                    cols = (nos[0]["x"], nos[1]["x"], dels[0]["x"])
                continue
            sec = _section(txt)
            if sec and len(txt) < 60:
                if sec != section:
                    cols = None
                section = sec
                continue
            if section and cols:
                for it in ln["items"]:
                    pending.append((section, cols, it))
        # assign fragments to numbered rows
        by_sec = {}
        for sec, c, it in pending:
            by_sec.setdefault((sec, c), []).append(it)
        for (sec, c), its in by_sec.items():
            mid = (c[0] + c[1]) / 2
            for side, lo, hi in (("add", c[0] - 8, c[1] - 8), ("remove", c[1] - 8, 10_000)):
                nums = [i for i in its if lo <= i["x"] < lo + 22 and re.fullmatch(r"\d{1,3}", i["s"])]
                frags = [i for i in its if lo + 14 <= i["x"] < hi and not (re.fullmatch(r"\d{1,3}", i["s"]) and i["x"] < lo + 22) and i["s"] not in ("-", "--", "-----")]
                if not nums:
                    continue
                rows = {}
                for n in sorted(nums, key=lambda n: -n["y"]):  # first occurrence wins (page numbers / footnotes repeat digits)
                    k = int(n["s"])
                    if k not in rows and (not rows or abs(rows[max(rows)]["y"] - n["y"]) < 60):
                        rows[k] = {"y": n["y"], "parts": []}
                for f in frags:
                    k = min(rows, key=lambda k: abs(rows[k]["y"] - f["y"]))
                    if abs(rows[k]["y"] - f["y"]) < 14:
                        rows[k]["parts"].append(f)
                for k in sorted(rows):
                    parts = sorted(rows[k]["parts"], key=lambda f: (-round(f["top"]), f["x"]))
                    name = " ".join(p["s"] for p in parts)
                    name = re.sub(r"\s+-\s*|\s*-\s+", " - ", name)
                    name = re.sub(r"\s{2,}", " ", name).strip(" -")
                    if name:
                        out.setdefault(sec, []).append({"action": side, "no": k, "name": name})
    return out


def parse_html(content):
    s = BeautifulSoup(content, "lxml")
    out = {}
    for t in s.find_all("table"):
        prev = t.find_previous(["p", "strong", "h2", "h3", "h4", "b"])
        sec = _section(prev.get_text(" ", strip=True)) if prev else None
        if not sec:
            continue
        for tr in t.find_all("tr")[1:]:
            tds = [" ".join(td.get_text(" ", strip=True).split()) for td in tr.find_all(["td", "th"])]
            if len(tds) >= 4:
                if tds[1] and tds[1] not in ("-", "—"):
                    out.setdefault(sec, []).append({"action": "add", "no": tds[0], "name": tds[1]})
                if tds[3] and tds[3] not in ("-", "—"):
                    out.setdefault(sec, []).append({"action": "remove", "no": tds[2], "name": tds[3]})
    return out


@register
class EgxNotices(Provider):
    id = "egx-notices"
    name = "EGX index review notices (official text, republished)"
    trust = "index-provider"
    capabilities = ("membership",)
    markets = ("EG",)
    homepage = "https://www.egx.com.eg/en/Indices.aspx"
    terms = "Official EGX press releases. Retrieved from Mondo Visione / Enterprise copies because egx.com.eg blocks automated access."

    def fetch(self, notice):
        r = net.get(notice["url"], timeout=60)
        if r.status_code != 200:
            raise net.FetchError(f"HTTP {r.status_code}", r.status_code, notice["url"])
        is_pdf = r.content[:4] == b"%PDF"
        raw, h = net.archive("egx-notices", r.content, "pdf" if is_pdf else "html")
        data = parse_pdf(r.content) if is_pdf else parse_html(r.content)
        return {"url": notice["url"], "raw": raw, "hash": h, "sections": data}
