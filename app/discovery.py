"""Reporting-source discovery for issuers without a configured source.

Identity in: English/Arabic names, ticker, ISIN, website verified through the ISIN-checked profile.
Process:
  1. seeds - saved verified sources first, then user-supplied URLs, then the verified website,
     its investor-relations links (Arabic/English anchors) and ir./investors. sub-domains
  2. bounded crawl of investor pages; a page on another domain is followed only when a page of
     the issuer's own site links to it with investor-relations wording (evidence kept)
  3. every document link is classified: statement type, consolidated/standalone, audited/reviewed,
     period (FY / quarter / cumulative interim), language
Nothing here is specific to one issuer.
"""
import html as htmlmod
import json
import re
from collections import deque
from datetime import date
from urllib.parse import unquote, urljoin, urlsplit, urldefrag

from . import db, net
from .db import now_iso

IR_WORDS = re.compile(r"investor|\bir\b|shareholder|financial[\s_-]*(information|results|reports|statements|data)|results[\s_-]*cent|annual[\s_-]*report|quarterly|disclosure|earnings|"
                      r"علاقات\s*المستثمرين|المستثمرين|القوائم\s*المالية|التقارير\s*المالية|النتائج\s*المالية|الإفصاح", re.I)
SKIP_WORDS = re.compile(r"career|job|contact|privacy|cookie|login|sign[\s-]?in|cart|shop|product|recipe|faq|news-?letter|tender|vacanc|"
                        r"facebook|twitter|linkedin|instagram|youtube|whatsapp|mailto:|tel:|javascript:|\.(jpg|jpeg|png|gif|svg|mp4|zip|webp)(\?|$)", re.I)
DOC_RX = re.compile(r"\.pdf(\?|#|$)|/download|downloadfile|getfile|/files?/|/media/|/uploads?/|irmedia|irfiles|/documents?/", re.I)

MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _host(u):
    return (urlsplit(u).hostname or "").lower().removeprefix("www.")


def _base_domain(h):
    parts = h.split(".")
    if len(parts) >= 3 and parts[-2] in ("com", "net", "org", "gov", "edu") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def classify(text, url):
    """Classify a document link from its anchor/context text and URL."""
    fname = unquote(url.split("?")[0].split("/")[-1])
    t = f"{text} {fname}".replace("_", " ").replace("-", " ")
    tl = t.lower()
    fl = fname.lower().replace("_", " ").replace("-", " ").replace(".", " ")
    c = {"title": " ".join(text.split())[:200], "url": url, "file": fname}
    if re.search(r"english|\beng?\b", fl) or re.match(r"\s*en\b", text, re.I):
        c["lang"] = "en"
    elif re.search(r"[؀-ۿ]", f"{text} {fname}") or re.search(r"arabic|\bar\b", fl) or re.match(r"\s*ar\b", text, re.I):
        c["lang"] = "ar"
    else:
        c["lang"] = "en"
    # the file name describes the document itself; anchor/context text can be a section heading, so the name wins
    if re.search(r"earnings|press\s*release|\brelease\b", fl):
        c["kind"] = "earnings-release"
    elif re.search(r"financial\s*statement|\bf\.?s\.?s?\b|fin\s*statements|consolidated\s*financials|\bfinancials\b|القوائم\s*المالية|قوائم\s*مالية", tl):
        c["kind"] = "statements"
    elif re.search(r"annual\s*report|التقرير\s*السنوي", tl):
        c["kind"] = "annual-report"
    elif re.search(r"earnings|results|press\s*release|النتائج", tl):
        c["kind"] = "earnings-release"
    elif re.search(r"presentation|investor\s*deck|عرض", tl):
        c["kind"] = "presentation"
    else:
        c["kind"] = "document"
    c["consolidated"] = True if re.search(r"consolidat|\bcons\b|مجمع|مجمعة", tl) else False if re.search(r"standalone|stand alone|separ[ae]te|مستقل|الشركة\s*القابضة\s*منفردة", tl) else None
    c["audit"] = "audited" if re.search(r"audited|مراجعة\s*سنوية|المدققة", tl) else "reviewed" if re.search(r"reviewed|limited review|فحص\s*محدود", tl) else None
    c["standard"] = "IFRS" if "ifrs" in tl else "EAS" if re.search(r"\beas\b|egyptian accounting", tl) else None
    # period
    year = None
    ys = [int(y) for y in re.findall(r"(?<!\d)(20[1-3]\d)(?!\d)", t)]
    m2 = re.search(r"(?<![\d])([1-4])\s*q\s*'?\s*(?:20)?(\d{2})(?!\d)|q([1-4])\s*'?\s*(?:20)?(\d{2})(?!\d)", tl)
    # a year written in the file name (2026, 4Q25, Q4-25, Dec-25) outranks one in the surrounding text
    fys = [int(y) for y in re.findall(r"(?<!\d)(20[1-3]\d)(?!\d)", fl)]
    fm2 = re.search(r"(?<![\d])[1-4]\s*q\s*'?\s*(\d{2})(?!\d)|\bq[1-4]\s*'?\s*(\d{2})(?!\d)|\b(?:q[1-4]\s+)?(?:dec|jun|sep|mar)[a-z]*\s*'?\s*([12]\d)(?!\d)", fl)
    if fys:
        year = max(fys)
    elif fm2:
        year = 2000 + int(fm2.group(1) or fm2.group(2) or fm2.group(3))
    elif ys:
        year = max(ys)
    elif m2:
        year = 2000 + int(m2.group(2) or m2.group(4))
    q = None
    m = re.search(r"\bq\s*([1-4])\b|\b([1-4])\s*q\b|(first|second|third|fourth|1st|2nd|3rd|4th)\s+(?:quarter|qtr)|الربع\s*(الأول|الثاني|الثالث|الرابع)", tl)
    if m:
        q = int(m.group(1) or m.group(2) or 0) or {"first": 1, "second": 2, "third": 3, "fourth": 4, "1st": 1, "2nd": 2, "3rd": 3, "4th": 4,
                                                   "الأول": 1, "الثاني": 2, "الثالث": 3, "الرابع": 4}.get(m.group(3) or m.group(4))
    elif m2:
        q = int(m2.group(1) or m2.group(3))
    months = None
    if re.search(r"\b(fy|full\s*year|annual|year\s*ended|year\s*end|(?:for\s+)?the\s+year\s+(?:of\s+)?20\d\d|السنوية|السنة\s*المالية)\b", tl) and not re.search(r"half|nine|six|three|quarter|interim", tl):
        months = 12
    elif re.search(r"\b(9m|nine\s*months|9\s*months|تسعة\s*أشهر)\b", tl):
        months = 9
    elif re.search(r"\b(h1|1h|6m|six\s*months|half\s*year|semi|ستة\s*أشهر)\b|(?<!\d)1h\s*20\d\d|\bh1\s*20\d\d", tl):
        months = 6
    elif re.search(r"\b(3m|three\s*months)\b", tl):
        months = 3
    if months is None and q:
        months = 12 if q == 4 and c["kind"] in ("statements", "annual-report") else 3 * q
    if months is None and c["kind"] == "annual-report":
        months = 12
    if months is None and re.search(r"(31\s*[\s/.-]*dec|dec[a-z]*\s*31|31[\s/.-]+12[\s/.-]+20\d\d)", tl) and c["kind"] in ("statements", "earnings-release") and not re.search(r"half|nine|six|three|quarter|interim|q[1-3]", tl):
        months = 12
    md = re.search(r"(\d{1,2})[\s/.-]*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s/.-]+(20\d\d)|(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(\d{1,2}),?\s+(20\d\d)", tl)
    end = None
    if md:
        d_, mo, y_ = (md.group(1), md.group(2), md.group(3)) if md.group(1) else (md.group(5), md.group(4), md.group(6))
        try:
            end = date(int(y_), MONTHS[mo[:3]], int(d_)).isoformat()
        except ValueError:
            end = None
    if not end:
        # '30-6-2023', '31/12/2025' (day-month-year)
        mn = re.search(r"(?<!\d)([0-3]?\d)[\s/.-]+(0?[1-9]|1[0-2])[\s/.-]+(20\d\d)(?!\d)", tl)
        if mn:
            try:
                from calendar import monthrange
                y_, m_, d_ = int(mn.group(3)), int(mn.group(2)), int(mn.group(1))
                # reporting periods end on a month end; '14-8-2025' in a file name is a publication date
                end = date(y_, m_, d_).isoformat() if d_ == monthrange(y_, m_)[1] else None
            except ValueError:
                end = None
    if not end:
        # 'June 2025', '30 سبتمبر 2025' -> month end
        AR_M = {"يناير": 1, "فبراير": 2, "مارس": 3, "ابريل": 4, "أبريل": 4, "مايو": 5, "يونيو": 6, "يوليو": 7, "اغسطس": 8, "أغسطس": 8, "سبتمبر": 9, "اكتوبر": 10, "أكتوبر": 10, "نوفمبر": 11, "ديسمبر": 12}
        mm = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(20\d\d)\b", tl)
        ma = re.search(r"(" + "|".join(AR_M) + r")\s+(20\d\d)", t)
        if mm or ma:
            from calendar import monthrange
            mo_, y_ = (MONTHS[mm.group(1)[:3]], int(mm.group(2))) if mm else (AR_M[ma.group(1)], int(ma.group(2)))
            end = date(y_, mo_, monthrange(y_, mo_)[1]).isoformat()
    c["date_explicit"] = bool(end)
    if year is None and q:
        # last resort: a quarterly file in an upload folder /YYYY/MM/ belongs to the latest quarter ended before the upload
        um = re.search(r"/(20\d\d)/(0[1-9]|1[0-2])/", url)
        if um:
            uy, umo = int(um.group(1)), int(um.group(2))
            qend = 3 * q
            year = uy if qend < umo else uy - 1
            c["period_basis"] = f"year inferred from upload folder /{uy}/{umo:02d}/"
    if not end and year and months:
        mo = {12: 12, 9: 9, 6: 6, 3: 3}.get(months)
        if q:
            mo = 3 * q
        end = date(year, mo, {3: 31, 6: 30, 9: 30, 12: 31}[mo]).isoformat() if mo in (3, 6, 9, 12) else None
    if end and end > date.today().isoformat():
        # a period that has not ended cannot have published statements - the year came from the wrong place
        c["period_basis"] = f"period {end} rejected (not yet ended)"
        end = None
    c.update({"year": year, "quarter": q, "months": months, "period_end": end})
    c["is_annual"] = months == 12
    c["score"] = ({"statements": 50, "annual-report": 25, "earnings-release": 12, "document": 5, "presentation": 0}[c["kind"]]
                  + (10 if c["consolidated"] else -8 if c["consolidated"] is False else 0) + (4 if c["lang"] == "en" else 0) + (3 if c["audit"] else 0))
    return c


class Crawl:
    def __init__(self, issuer, website, log, max_pages=28):
        self.issuer = issuer
        self.log = log
        self.max_pages = max_pages
        self.site = website if website and website.startswith("http") else (f"https://{website}" if website else None)
        self.domains = {_base_domain(_host(self.site))} if self.site else set()
        self.evidence = {}   # url -> evidence dict
        self.docs = {}       # doc url -> classification + found_on
        self.pages = []      # visited pages with doc counts

    def allowed_page(self, url, anchor, src):
        h = _host(url)
        if not h:
            return False
        if _base_domain(h) in self.domains:
            return True
        # another domain: only when the issuer's own page links to it with investor wording
        if src and _base_domain(_host(src)) in self.domains and IR_WORDS.search(f"{anchor} {url}"):
            self.domains.add(_base_domain(h))
            self.evidence[url] = {"type": "external-portal", "linked_from": src, "anchor": anchor}
            self.log(f"Followed investor portal on another domain: {h} (linked from {_host(src)} as “{anchor[:40]}”)")
            return True
        return False

    def fetch(self, url):
        try:
            r = net.get(url, timeout=25)
        except net.FetchError as e:
            if e.status == "blocked" and "challenge" in str(e):
                self.blocked = getattr(self, "blocked", []) + [url]
            return None, str(e)
        if r.status_code != 200:
            return None, f"HTTP {r.status_code}"
        ct = r.headers.get("content-type", "")
        if "html" not in ct and not r.text.lstrip()[:200].lower().startswith(("<!doctype", "<html")):
            return None, f"not HTML ({ct})"
        head = r.text[:3000]
        if re.search(r"_Incapsula_Resource|cf-browser-verification|challenge-platform|Just a moment\.\.\.|captcha|Attention Required", head, re.I) and len(r.text) < 20000:
            self.blocked = getattr(self, "blocked", []) + [url]
            return None, "the site answers with a bot-protection challenge (not bypassed)"
        return r, None

    def links(self, base, h):
        out = []
        bm = re.search(r"<base\s[^>]*href\s*=\s*[\"']([^\"']+)", h[:5000], re.I)
        if bm:
            base = urljoin(base, bm.group(1))
        for m in re.finditer(r"<a\b([^>]*)>(.*?)</a>", h, re.S | re.I):
            attrs, inner = m.group(1), m.group(2)
            hm = re.search(r'href\s*=\s*["\']([^"\']+)', attrs, re.I)
            if not hm:
                continue
            href = htmlmod.unescape(hm.group(1)).strip()
            if href.startswith(("#", "mailto:", "tel:", "javascript:")):
                continue
            text = " ".join(re.sub(r"<[^>]+>", " ", htmlmod.unescape(inner)).split())
            for a in ("title", "aria-label", "download"):
                am = re.search(a + r'\s*=\s*["\']([^"\']+)', attrs, re.I)
                if am:
                    text = (text + " " + htmlmod.unescape(am.group(1))).strip()
            # nearby context (headings/rows often carry the period)
            # context = the enclosing table row / list item (period cells often sit beside the link)
            back = h[max(0, m.start() - 4000):m.start()]
            cut = max(back.lower().rfind("<tr"), back.lower().rfind("<li"))
            seg = back[cut:] if cut >= 0 else back[-1500:]
            ctx = re.sub(r"<script.*?</script>|<style.*?</style>", " ", seg, flags=re.S | re.I)
            ctx = re.sub(r"<[^>]+>", " ", ctx)
            ctx = " ".join(htmlmod.unescape(ctx).split())[-160:]
            u, _ = urldefrag(urljoin(base, href))
            out.append((u, text, ctx))
        return out

    def run(self, seeds):
        q = deque()
        seen = set()
        for s, why in seeds:
            q.append((s, 0, None, why))
        visited = 0
        while q and visited < self.max_pages:
            url, depth, src, why = q.popleft()
            if url in seen:
                continue
            seen.add(url)
            r, err = self.fetch(url)
            if r is None:
                if depth == 0:
                    self.log(f"Seed not reachable: {url} ({err})")
                continue
            visited += 1
            final = str(r.url)
            if depth == 0 and _host(final) and _base_domain(_host(final)) not in self.domains and why in ("website", "ir-subdomain"):
                self.domains.add(_base_domain(_host(final)))
            text = r.text
            nd = 0
            cand = []
            for u, t, ctx in self.links(final, text):
                if SKIP_WORDS.search(u) and not DOC_RX.search(u):
                    continue
                if DOC_RX.search(u) and (re.search(r"\.pdf", u, re.I) or re.search(r"statement|report|result|financial|قوائم|تقرير|نتائج|q[1-4]|20\d\d", f"{t} {u}", re.I)):
                    if u not in self.docs:
                        c = classify(f"{t} | {ctx}" if not re.search(r"20\d\d", t) else t, u)
                        c["found_on"] = final
                        c["anchor"] = t
                        self.docs[u] = c
                        nd += 1
                    continue
                if depth >= 3 or SKIP_WORDS.search(f"{t} {u}"):
                    continue
                score = 0
                if IR_WORDS.search(f"{t} {u}"):
                    score += 10
                if re.search(r"financial|statement|result|report|قوائم|تقارير|نتائج|annual|quarter|20\d\d", f"{t} {u}", re.I):
                    score += 6
                if re.search(r"result|statement|financial|report|قوائم|نتائج", urlsplit(u).path, re.I):
                    score += 8
                if re.search(r"news|article|press|event|media-center|blog|story|csr|sustainab", urlsplit(u).path, re.I):
                    score -= 12
                if score and self.allowed_page(u, t, final):
                    cand.append((score, u, t))
            cand.sort(key=lambda x: -x[0])
            for score, u, t in cand[:25]:
                if u not in seen:
                    if depth == 0:
                        q.appendleft((u, depth + 1, final, "link")) if score >= 16 else q.append((u, depth + 1, final, "link"))
                    else:
                        q.append((u, depth + 1, final, "link"))
            self.pages.append({"url": final, "depth": depth, "docs": nd, "seed": why})
        return self


def seeds_for(iid, website):
    seeds = []
    saved = db.rows("SELECT url, kind FROM reporting_source WHERE issuer_id=? AND status IN ('verified','user') ORDER BY CASE status WHEN 'user' THEN 0 ELSE 1 END, docs_found DESC", (iid,))
    for s in saved:
        seeds.append((s["url"], "saved" if s["kind"] != "user" else "user"))
    if website:
        site = website if website.startswith("http") else f"https://{website}"
        seeds.append((site, "website"))
        h = _host(site)
        if not h.startswith("www.") and h.count(".") == 1:
            seeds.append((site.replace("://" + h, "://www." + h, 1), "website"))   # bare domains often fail TLS while www. works
        for sub in ("ir", "investors", "investor"):
            seeds.append((f"https://{sub}.{_base_domain(h)}/", "ir-subdomain"))
    return seeds


def apply_fiscal_year(docs, fye):
    """Annual vs interim for issuers whose year does not end in December (e.g. July-June).
    An explicit statement date at the fiscal year end is the annual; any other explicit date is the interim period from
    the fiscal year start; a bare 'FY 2025' / 'annual 2025' means the year ending in that calendar year."""
    from calendar import monthrange
    if not fye or fye == 12:
        return docs
    for d in docs:
        pe = d.get("period_end")
        if not pe or d.get("kind") not in ("statements", "annual-report", "earnings-release"):
            continue
        y, m = int(pe[:4]), int(pe[5:7])
        if d.get("date_explicit"):
            months = 12 if m == fye else (m - fye) % 12
            pe = date(y, m, monthrange(y, m)[1]).isoformat()
        elif d.get("months") == 12 or d.get("is_annual"):
            months = 12
            pe = date(y, fye, monthrange(y, fye)[1]).isoformat()
        else:
            continue
        d.update({"period_end": pe, "months": months, "is_annual": months == 12, "fiscal_year_end_month": fye})
    return docs


def pick(docs, today=None):
    """Latest annual and latest interim candidates, best document type first."""
    today = today or date.today().isoformat()
    usable = [d for d in docs if d.get("period_end") and d["period_end"] <= today and d["kind"] in ("statements", "annual-report", "earnings-release")]
    if not any(d["kind"] == "statements" for d in usable):
        usable += [d for d in docs if d.get("period_end") and d["period_end"] <= today and d["kind"] == "document"]
    rank = {"statements": 2, "annual-report": 1, "earnings-release": 1, "document": 0}
    # financial statements first (they carry the primary statements), then the latest period
    annual = sorted([d for d in usable if d["is_annual"]], key=lambda d: (d["period_end"], rank[d["kind"]], d["score"]), reverse=True)
    interim = sorted([d for d in usable if not d["is_annual"] and d.get("months")], key=lambda d: (d["period_end"], rank[d["kind"]], d["score"]), reverse=True)

    def best(lst):
        if not lst:
            return []
        top = lst[0]["period_end"]
        same = sorted([d for d in lst if d["period_end"] == top], key=lambda d: (-rank[d["kind"]], -d["score"]))
        older = [d for d in lst if d["period_end"] != top]
        return same[:3] + sorted(older, key=lambda d: (d["period_end"], d["score"]), reverse=True)[:2]
    return best(annual), best(interim)


def save_sources(iid, crawl, run_id, used_pages):
    con = db.conn()
    t = now_iso()
    with db.write_lock():
        for p in crawl.pages:
            if not p["docs"] and p["url"] not in used_pages:
                continue
            ev = {"discovered_from": p["seed"], "depth": p["depth"], "documents_listed": p["docs"], "domain_evidence": crawl.evidence.get(p["url"]),
                  "website_verified_by": "issuer website taken from the ISIN-verified company profile"}
            status = "verified" if p["url"] in used_pages else "candidate"
            cur = con.execute("SELECT id, status FROM reporting_source WHERE issuer_id=? AND url=?", (iid, p["url"])).fetchone()
            if cur:
                con.execute("UPDATE reporting_source SET last_checked=?, docs_found=?, status=CASE WHEN status='user' THEN status WHEN ?='verified' THEN 'verified' ELSE status END, last_verified=CASE WHEN ?='verified' THEN ? ELSE last_verified END, last_error=NULL WHERE id=?",
                            (t, p["docs"], status, status, t, cur[0]))
            else:
                con.execute("INSERT INTO reporting_source(issuer_id,url,kind,status,evidence,docs_found,first_seen,last_checked,last_verified,discovered_by_run) VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (iid, p["url"], "external-portal" if crawl.evidence.get(p["url"]) else "ir-page", status, json.dumps(ev), p["docs"], t, t, t if status == "verified" else None, run_id))
        con.commit()
