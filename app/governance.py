"""Leadership and ownership discovery from sources the issuer or trusted press publish.

Sources, in order:
  1. the issuer's own governance / management / shareholder pages (found from its verified website, registered IR
     pages and saved reporting sources by link words in English and Arabic)
  2. annual reports already located for the issuer (text layer only - no OCR): board and shareholder-structure pages
  3. dated appointment announcements in the configured press sources ("X appoints Y as CEO")
Every person / holder is kept with the page, the line it was read from, the evidence date (page date, report period or
article date) and the role or ownership effective date where one is printed. Nothing is inferred from a name alone.
"""
import html as htmlmod
import json
import os
import re
import urllib.parse
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from . import db, net
from .db import ROOT, now_iso
from .identity import _site_root, issuer_pages

GOV_LINK = re.compile(r"board|director|management|leadership|executive|governance|team|our\s*people|shareholder|ownership|"
                      r"structure|about|investor|مجلس\s*الإدارة|الإدارة|المساهمين|هيكل\s*الملكية|الحوكمة|من\s*نحن", re.I)
SKIP_LINK = re.compile(r"\.(pdf|jpg|jpeg|png|zip|docx?|xlsx?)(\?|$)|login|career|job|contact|privacy|cookie|news/\d|mailto:|tel:", re.I)
ROLES = [
    ("Chairman", r"\b(chair(man|woman|person)?\s+of\s+the\s+board|board\s+chair(man|woman)?|non-executive\s+chair(man)?|chair(man|woman|person))\b|رئيس\s+مجلس\s+الإدار[ةه]"),
    ("Vice Chairman", r"\bvice[\s-]+chair(man|woman|person)?\b|نائب\s+رئيس\s+مجلس\s+الإدار[ةه]"),
    ("Chief Executive Officer", r"\b(chief\s+executive\s+officer|group\s+ceo|ceo)\b|الرئيس\s+التنفيذي"),
    ("Managing Director", r"\bmanaging\s+director\b|العضو\s+المنتدب"),
    ("Chief Financial Officer", r"\b(chief\s+financial\s+officer|group\s+cfo|cfo)\b|المدير\s+المالي|رئيس\s+القطاع\s+المالي"),
    ("Chief Operating Officer", r"\b(chief\s+operating\s+officer|coo)\b"),
    ("Independent Director", r"\bindependent\s+(non-executive\s+)?(board\s+)?(director|member)\b|عضو\s+مستقل"),
    ("Non-Executive Director", r"\bnon-executive\s+(board\s+)?(director|member)\b|عضو\s+غير\s+تنفيذي"),
    ("Board Member", r"\b(board\s+member|member\s+of\s+the\s+board|executive\s+director|director)\b|عضو\s+مجلس\s+الإدار[ةه]"),
    ("Company Secretary", r"\b(company|board)\s+secretary\b|أمين\s+سر"),
    ("Head of Investor Relations", r"\b(head|director)\s+of\s+investor\s+relations\b|علاقات\s+المستثمرين"),
]
NAME = re.compile(r"^(?:(?:Mr|Mrs|Ms|Dr|Eng|Prof|H\.?E|Sheikh|Sir|Chemist|Chem|Counselor|Accountant|Gen|General|Major|Ambassador)\.?\s+)?((?:[A-Z][a-zA-Z'\-]+|El|Al|el|al|bin|ibn|Abdel|Abdul)(?:\s+(?:[A-Z][a-zA-Z'\-]+|El|Al|el|al|bin|ibn|de|van|Abdel|Abdul)){1,4})$")
NOT_NAME = re.compile(r"\b(board|directors?|management|team|committee|governance|investor|relations|annual|report|company|group|holding|limited|"
                      r"plc|s\.a\.e|read\s+more|learn\s+more|home|about|news|contact|overview|profile|members?|officers?|executives?|chief|officer|"
                      r"chairman|ceo|cfo|structure|shareholders?|financial|results|statements|egypt|cairo|dubai|riyadh)\b", re.I)
DATE_RX = re.compile(r"(?:as\s+(?:of|at)|effective|updated|since|appointed\s+(?:on|in))\s*[:\-]?\s*(\d{1,2}\s+[A-Z][a-z]+\s+20\d\d|[A-Z][a-z]+\s+\d{1,2},?\s+20\d\d|[A-Z][a-z]+\s+20\d\d|20\d\d)", re.I)


def _lines(h):
    t = re.sub(r"<script.*?</script>|<style.*?</style>|<noscript.*?</noscript>", " ", h, flags=re.S | re.I)
    t = re.sub(r"<(br|/p|/div|/li|/h\d|/td|/th|/tr|/dt|/dd|/span|/a|/strong|/b)[^>]*>", "\n", t, flags=re.I)
    t = htmlmod.unescape(re.sub(r"<[^>]+>", " ", t))
    return [re.sub(r"\s+", " ", x).strip() for x in t.split("\n") if x.strip()]


def role_of(text):
    for canon, rx in ROLES:
        if re.search(rx, text, re.I):
            return canon
    return None


UI_WORDS = {"download", "pdf", "our", "products", "services", "read", "view", "more", "click", "here", "independent", "non", "executive", "the",
            "and", "of", "for", "with", "message", "vision", "mission", "values", "careers", "sustainability", "media", "press", "release",
            "chemist", "page", "back", "next", "previous", "menu", "search", "language", "english", "arabic", "all", "rights", "reserved"}


def _name(text):
    t = text.strip(" ,;:-–|•")
    if len(t) > 45 or NOT_NAME.search(t) or "@" in t:
        return None
    m = NAME.match(t)
    if not m:
        return None
    words = [w for w in re.split(r"\s+", m.group(1)) if w]
    if len(words) < 2 or sum(1 for w in words if w.lower() in UI_WORDS) or not any(len(w) >= 4 for w in words):
        return None
    return m.group(1)


def _date(text):
    from .statements import find_date
    m = DATE_RX.search(text)
    if not m:
        return None
    d = find_date(m.group(1))
    if d:
        return d
    y = re.search(r"20\d\d", m.group(1))
    return f"{y.group(0)}-12-31" if y and len(m.group(1)) == 4 else None


HISTORY = re.compile(r"histor|former|previous|past\s+(chair|board|members)|late\s|legacy|milestone|timeline|تاريخ|السابق", re.I)


def people_on_page(lines, url):
    """(person, role, line, effective_date) from name/role pairs printed next to each other.
    Company-history pages and lines about former office-holders are not read as current leadership."""
    out = []
    if HISTORY.search(url):
        return out
    for i, ln in enumerate(lines):
        if len(ln) > 160 or HISTORY.search(ln):
            continue
        nm, rl = _name(ln), None
        if nm:
            for j in (i + 1, i + 2):          # name line followed by its title line
                if j < len(lines) and len(lines[j]) <= 120 and role_of(lines[j]) and not _name(lines[j]):
                    rl = (role_of(lines[j]), lines[j])
                    break
        else:
            m = re.match(r"^(.{5,45}?)\s*[,\-–|:]\s*(.{3,100})$", ln)   # 'Name, Title' or 'Title: Name'
            if m:
                a, b = m.group(1), m.group(2)
                if _name(a) and role_of(b):
                    nm, rl = _name(a), (role_of(b), b)
                elif role_of(a) and _name(b):
                    nm, rl = _name(b), (role_of(a), a)
        if nm and rl and "@" not in rl[1] and not re.search(r"message|letter|word|speech|كلمة|investor\s+relations\s+(director|manager)", rl[1], re.I):
            ctx = " ".join(lines[max(0, i - 2):i + 4])
            since = _date(ctx) if re.search(r"since|appointed|effective", ctx, re.I) else None
            if not since and re.search(r"appointment\s+of|appointed|تعيين", rl[1] + " " + ln, re.I):
                from .statements import find_date
                since = find_date(ctx)     # a dated appointment notice: the notice date is the effective date
            out.append({"person": nm, "role": rl[0], "title_printed": rl[1][:120], "line": f"{ln} | {rl[1]}"[:200], "since": since, "url": url})
    seen, res = set(), []
    for p in out:
        k = (p["person"].lower(), p["role"])
        if k not in seen:
            seen.add(k)
            res.append(p)
    return res


def holders_on_page(lines, url):
    """(holder, pct, line) from shareholder-structure lists; only on pages / sections that talk about shareholders."""
    text = " ".join(lines).lower()
    if not re.search(r"shareholder|ownership|share\s*holding|free\s*float|المساهمين|هيكل\s+الملكية", text):
        return [], None
    as_of = None
    for ln in lines:
        if re.search(r"shareholder|ownership|free\s*float|المساهمين", ln, re.I):
            as_of = as_of or _date(ln)
    out = []
    starts = [i for i, ln in enumerate(lines) if len(ln) <= 80 and re.search(r"shareholder(s|ing)?\s+structure|ownership\s+structure|major\s+shareholders|"
                                                                          r"shareholders?$|shareholding|هيكل\s+(المساهمين|الملكية)|المساهمين\s+الرئيسيين", ln, re.I)]
    window = {j for i in starts for j in range(i, min(len(lines), i + 30))}
    for i, ln in enumerate(lines):
        if i not in window or re.search(r"subsidiar|stake\s+in|stake\b|investment|through|associate|joint\s+venture|owns\s|تابع|استثمار", ln, re.I):
            continue
        m = re.match(r"^(.{3,90}?)\s*[:\-–]?\s*(\d{1,2}(?:\.\d{1,3})?)\s*%$", ln)
        holder, pct = (m.group(1), m.group(2)) if m else (None, None)
        if not m and i + 1 < len(lines):
            m2 = re.match(r"^(\d{1,2}(?:\.\d{1,3})?)\s*%$", lines[i + 1])
            if m2 and 3 <= len(ln) <= 90 and not re.search(r"\d{3,}", ln):
                holder, pct = ln, m2.group(1)
        if holder and re.search(r"[A-Za-z؀-ۿ]{3}", holder) and not re.search(r"growth|margin|increase|decrease|revenue|profit|yoy|change|return|rate|yield", holder, re.I):
            holder = re.sub(r"[\ufeff\u200b-\u200f]", "", holder).strip(" :-–")
            out.append({"holder": holder, "pct": float(pct), "line": f"{holder} {pct}%", "url": url,
                        "type": "free float" if re.search(r"free\s*float|public|offering|تداول\s+حر|طرح\s+عام", holder, re.I) else None})
    total = sum(h["pct"] for h in out)
    if not out or total > 101.0 or (len(out) == 1 and out[0]["pct"] < 50):
        return [], as_of     # a list of percentages that does not add up to a holding structure is not used
    return out, as_of


def _page_date(r):
    lm = r.headers.get("last-modified")
    if lm:
        try:
            return parsedate_to_datetime(lm).astimezone(timezone.utc).date().isoformat()
        except (TypeError, ValueError):
            pass
    return None


def search_issuer_pages(iss, log=lambda m: None, max_pages=8):
    seeds = issuer_pages(iss)
    roots = list(dict.fromkeys(filter(None, (_site_root(u) for u in seeds))))
    queue = list(dict.fromkeys(roots + seeds))
    seen, read, people, holders, hold_as_of, reports = set(), [], [], [], None, []
    while queue and len(read) < max_pages:
        u = queue.pop(0)
        if u in seen:
            continue
        seen.add(u)
        try:
            r = net.get(u, timeout=15)
        except net.FetchError as e:
            log(f"{u}: {e}")
            continue
        if r.status_code != 200 or "html" not in r.headers.get("content-type", "html"):
            continue
        read.append(u)
        lines = _lines(r.text)
        pdate = _page_date(r)
        for p in people_on_page(lines, u):
            p["evidence_date"] = pdate
            p["evidence_kind"] = "issuer page" + (" (last modified)" if pdate else " (read today; the page carries no date)")
            people.append(p)
        hs, as_of = holders_on_page(lines, u)
        if hs and not holders:
            holders, hold_as_of = hs, as_of or pdate
        root = _site_root(u)
        for m in re.finditer(r'<a\b[^>]*href="([^"#]+)"[^>]*>(.*?)</a>', r.text, re.I | re.S):
            href, txt = m.group(1), re.sub(r"<[^>]+>", " ", m.group(2))
            full = urllib.parse.urljoin(u, href)
            if re.search(r"\.pdf(\?|$)", full, re.I) and re.search(r"annual|integrated", f"{txt} {href}", re.I) and re.search(r"report", f"{txt} {href}", re.I):
                yr = re.findall(r"20\d\d", f"{txt} {href}")
                reports.append((max(yr) if yr else "", full))
            if root and full.startswith(root) and not SKIP_LINK.search(full) and GOV_LINK.search(f"{txt} {href}") and full not in seen:
                queue.append(full)
    return {"pages": read, "people": people, "holders": holders, "holders_as_of": hold_as_of, "reports": sorted(set(reports), reverse=True)}


def search_annual_reports(iss, log=lambda m: None, max_pages=90, linked=None):
    """Board and shareholder-structure pages of the latest annual report (a located filing, or one linked from the
    issuer's pages); text layer only."""
    from .statements import text_pages
    fl = db.rows("""SELECT id, url, title, period_end, local_path FROM filing WHERE issuer_id=? AND (doc_kind='annual-report' OR lower(title) LIKE '%annual report%')
                    ORDER BY period_end DESC LIMIT 1""", (iss["id"],))
    if fl:
        f = fl[0]
    elif linked:
        yr, url = linked[0]
        f = {"id": None, "url": url, "title": "annual report", "period_end": f"{yr}-12-31" if yr else None, "local_path": None}
    else:
        return {"report": None, "people": [], "holders": []}
    path = os.path.join(ROOT, f["local_path"]) if f["local_path"] else None
    if not path or not os.path.exists(path):
        try:
            r = net.get(f["url"], timeout=120)
            if r.status_code != 200 or r.content[:4] != b"%PDF":
                return {"report": f["url"], "people": [], "holders": [], "error": f"HTTP {r.status_code}"}
            folder = os.path.join(ROOT, "data", "docs", iss["id"])
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, f"AR_{f['period_end'] or 'undated'}_{net.sha(r.content)}.pdf")
            with open(path, "wb") as fh:
                fh.write(r.content)
            if f["id"]:
                with db.write_lock():
                    db.conn().execute("UPDATE filing SET local_path=? WHERE id=?", (os.path.relpath(path, ROOT), f["id"]))
                    db.conn().commit()
        except net.FetchError as e:
            return {"report": f["url"], "people": [], "holders": [], "error": str(e)}
    pages = text_pages(path)[:max_pages]
    people, holders = [], []
    for pg in pages:
        if not pg.get("chars"):
            continue
        from .statements import group_lines
        lines = [" ".join(t["t"] for t in ln) for ln in group_lines(pg["tokens"])]
        joined = " ".join(lines).lower()
        if re.search(r"board\s+of\s+directors|executive\s+management|management\s+team|مجلس\s+الإدارة", joined):
            for p in people_on_page(lines, f["url"]):
                p.update({"page": pg["page"], "evidence_date": f["period_end"], "evidence_kind": f"annual report {(f['period_end'] or '')[:4]} (page {pg['page']})"})
                people.append(p)
        if not holders and re.search(r"shareholder\s+structure|ownership\s+structure|major\s+shareholders|shareholding\s+structure|هيكل\s+المساهمين", joined):
            hs, as_of = holders_on_page(lines, f["url"])
            if hs:
                for h in hs:
                    h["page"] = pg["page"]
                holders = hs
    return {"report": f["url"], "report_period": f["period_end"], "people": people, "holders": holders}


APPOINT = [
    re.compile(r"(?:appoint(?:s|ed)?|names?|named)\s+(?:of\s+)?(?:Mr\.?\s+|Ms\.?\s+|Dr\.?\s+|Eng\.?\s+)?([A-Z][a-zA-Z'\-]+(?:\s+[A-Z][a-zA-Z'\-]+){1,3})\s+as\s+(?:its\s+|the\s+|new\s+)*([A-Za-z \-]{3,60})"),
    re.compile(r"([A-Z][a-zA-Z'\-]+(?:\s+[A-Z][a-zA-Z'\-]+){1,3})\s+(?:has\s+been|was|is)\s+appointed\s+(?:as\s+)?(?:the\s+|its\s+|new\s+)*([A-Za-z \-]{3,60})"),
]


def search_appointments(iss, term, log=lambda m: None):
    """Dated appointment announcements in the configured press sources (articles opened; the sentence is kept)."""
    from .research import sources, _text
    out = []
    for src in sources():
        if src.get("type") != "wp-search" or src.get("lang") != "en" or iss["market"] not in src.get("markets", []):
            continue
        for q in (f"{term} appoints", f"{term} CEO", f"{term} chairman"):
            try:
                hits = net.get(src["base"] + "?" + urllib.parse.urlencode({"search": q, "per_page": 6, "_fields": "link,date,title"}), timeout=25).json()
            except Exception:
                continue
            for h in hits if isinstance(hits, list) else []:
                title = htmlmod.unescape(re.sub(r"<[^>]+>", "", h["title"]["rendered"]))
                if term.lower() not in title.lower() or not re.search(r"appoint|names|named|ceo|chairman|chief|board", title, re.I):
                    continue
                try:
                    page = net.get(h["link"], timeout=25)
                except net.FetchError:
                    continue
                for para in [title] + _text(page.text)[:40]:
                    for sent in re.split(r"(?<=[.!?])\s+", para):
                        if term.lower() not in sent.lower() and not out:
                            pass
                        for rx in APPOINT:
                            m = rx.search(sent)
                            if m and role_of(m.group(2)) and term.split()[0].lower() in (sent + title).lower():
                                out.append({"person": m.group(1), "role": role_of(m.group(2)), "title_printed": m.group(2).strip()[:80], "line": sent[:240],
                                            "url": h["link"], "since": h["date"][:10], "evidence_date": h["date"][:10],
                                            "evidence_kind": f"appointment announcement ({src['name']}, {h['date'][:10]})"})
    seen, res = set(), []
    for p in out:
        k = (p["person"].lower(), p["role"])
        if k not in seen:
            seen.add(k)
            res.append(p)
    return res


SPECIFIC = ["Chairman", "Vice Chairman", "Chief Executive Officer", "Managing Director", "Chief Financial Officer", "Chief Operating Officer",
            "Independent Director", "Non-Executive Director", "Company Secretary", "Head of Investor Relations", "Board Member"]


def merge_people(iss, people):
    """One entry per person and role: the issuer's own name is never a person; a generic, undated 'Board Member' entry
    is dropped when the same person has a more specific role; dated evidence is preferred."""
    from .extract import norm_name
    own = set(norm_name(iss["name"])) | set(norm_name(iss.get("legal_name") or ""))
    keep = {}
    for p in people:
        toks = set(norm_name(p["person"]))
        if toks & own:
            continue
        k = (p["person"].lower(), p["role"])
        if k not in keep or (p.get("since") and not keep[k].get("since")):
            keep[k] = p
    out = list(keep.values())
    # an appointment notice dates the person's current role; the notice itself is then not a separate entry
    notices = {p["person"].lower(): p for p in out if p["role"] == "Board Member" and p.get("since") and re.search(r"appointment|appointed|تعيين", p["title_printed"], re.I)}
    roster = [p for p in out if "issuer page" in p.get("evidence_kind", "") and p["role"] != "Board Member"]
    for p in out:
        n = notices.get(p["person"].lower())
        if n and p is not n and not p.get("since"):
            p["since"], p["since_evidence"] = n["since"], f"appointment notice {n['since']} ({n['url']})"
    specific = {p["person"].lower() for p in out if p["role"] != "Board Member"}
    out = [p for p in out if not (p["role"] == "Board Member" and p["person"].lower() in specific)]
    for p in out:
        # known only from an old appointment notice while the issuer publishes a current board list without them
        p["current"] = 0 if (p["person"].lower() in notices and roster and p["person"].lower() not in {r["person"].lower() for r in roster}) else 1
    return sorted(out, key=lambda p: (SPECIFIC.index(p["role"]) if p["role"] in SPECIFIC else 99, p["person"]))


CACHE_DAYS = 14


def discover(iss, log=lambda m: None, force=False):
    """Run all three searches; returns a summary dict that is also saved (kv) for the company page.
    A search younger than CACHE_DAYS is reused (leadership and ownership change rarely) unless force=True."""
    from .research import entity_terms
    prev = db.kv_get(f"governance_result:{iss['id']}")
    if prev and not force:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(prev["at"].replace("Z", "+00:00"))).days
        if age < CACHE_DAYS and (prev.get("pages_searched") or not iss.get("website")):
            prev["reused"] = True
            return prev
    pages = search_issuer_pages(iss, log)
    ar = search_annual_reports(iss, log, linked=pages.get("reports"))
    term, _ = entity_terms(iss)
    ann = search_appointments(iss, term, log) if term else []
    res = {"at": now_iso(), "pages_searched": pages["pages"], "annual_report": ar.get("report"), "press_term": term,
           "people": merge_people(iss, pages["people"] + ar["people"] + ann), "holders": pages["holders"] or ar["holders"],
           "holders_as_of": pages["holders_as_of"] or (ar.get("report_period") if ar["holders"] else None),
           "holders_source": "issuer page" if pages["holders"] else ("annual report" if ar["holders"] else None)}
    db.kv_set(f"governance_search:{iss['id']}", {k: v for k, v in res.items() if k not in ("people", "holders")} | {"people_found": len(res["people"]), "holders_found": len(res["holders"])})
    db.kv_set(f"governance_result:{iss['id']}", res)
    return res
