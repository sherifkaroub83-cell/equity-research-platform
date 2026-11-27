"""Company research beyond the issuer's investor pages.

Sources (config/research-sources.json + built-in data-provider lookups):
  * data provider: stockanalysis.com financials (S&P Global Market Intelligence) and statistics pages
  * press: public WordPress search APIs of trusted Arabic/English financial publishers; each hit is
    opened and figures are taken only from sentences on the article page itself
  * Google News RSS: headline discovery only (publisher, date) - never a source of figures
Every observation is stored with its URL, the supporting quote, its period and units, and a
comparison with the extracted statements (consistent / differs by definition / conflict / new).
"""
import html as htmlmod
import json
import os
import re
import urllib.parse
from datetime import date

from . import db, net
from .db import ROOT, now_iso
from .textnorm import ar_norm, digits, has_ar

PROVIDER_FIELDS = {"revenue": ("revenue", "Revenue"), "gp": ("grossProfit", "Gross profit"), "opinc": ("opProfit", "Operating income"),
                   "netinccmn": ("npOwners", "Net income to common shareholders")}
METRIC_WORDS = [
    ("npOwners", r"net\s+(profit|income)s?\s+attributable|profit\s+attributable|net\s+profits?|net\s+income|صافي\s+(الربح|الارباح|ربح)|ارباح|الارباح"),
    ("revenue", r"revenues?|sales|turnover|الايرادات|ايرادات|المبيعات|مبيعات"),
    ("opProfit", r"operating\s+(profit|income)|ارباح\s+التشغيل"),
    ("ebitda", r"ebitda|الارباح\s+قبل\s+الفوايد"),
]
ESTIMATE = re.compile(r"expect|forecast|target|guidance|estimate|projected|analyst|plan(s|ned)?\s+to|aims?\s+to|budget|تتوقع|توقع|توقعات|تستهدف|مستهدف|خطه|تخطط|مرشح|محلل|تقديرات", re.I)
COMPARE_WORD = re.compile(r"مقارنه|مقابل|compared\s+(with|to)|versus|vs\.?|from\s+EGP|a\s+year\s+(earlier|ago)|year-on-year\s+from")


def sources():
    with open(os.path.join(ROOT, "config", "research-sources.json"), encoding="utf-8") as f:
        return json.load(f)["sources"]


def _text(h):
    t = re.sub(r"<script.*?</script>|<style.*?</style>|<noscript.*?</noscript>|<nav.*?</nav>|<footer.*?</footer>", " ", h, flags=re.S | re.I)
    t = re.sub(r"<(br|/p|/div|/li|/h\d)[^>]*>", "\n", t, flags=re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    return [re.sub(r"\s+", " ", x).strip() for x in htmlmod.unescape(t).split("\n") if len(x.strip()) > 30]


def _period(sentence, published):
    """Reporting period named in a sentence: (label, period_end, months).

    Only the part before a comparison word ("compared with", "مقابل") decides the period; a relative
    "this year" means the publication year, accepted only when the article appeared within six months
    after that period ended. Anything less explicit returns no period (the figure is then skipped)."""
    s = ar_norm(digits(sentence.lower()))
    cm = COMPARE_WORD.search(s)
    head = s[:cm.start()] if cm else s
    pub = published[:10] if published else date.today().isoformat()
    pub_y = int(pub[:4])
    m = None
    if re.search(r"\b(9m|nine[- ]months?|9 months|first nine months)\b|تسعه\s+اشهر|9\s+اشهر|التسعه\s+اشهر", head):
        m = 9
    elif re.search(r"\b(h1|1h|first half|six[- ]months?|6 months)\b|النصف\s+الاول|سته\s+اشهر|6\s+اشهر|السته\s+اشهر", head):
        m = 6
    elif re.search(r"\b(q1|1q|first quarter)\b|الربع\s+الاول", head):
        m = 3
    elif re.search(r"\b(fy|full[- ]year|for the year|year ended)\b|العام\s+المالي|عام\s+20\d\d\s+(كاملا|بالكامل)|كامل\s+عام|السنه\s+الماليه", head):
        m = 12
    q3 = re.search(r"\b(q3|3q|third quarter)\b|الربع\s+الثالث", head)
    q2 = re.search(r"\b(q2|2q|second quarter)\b|الربع\s+الثاني", head)
    if not m and (q3 or q2):
        m = 3
    if not m:
        return None, None, None
    end_md = {3: "03-31", 6: "06-30", 9: "09-30", 12: "12-31"}[m] if not (q3 or q2) else ("09-30" if q3 else "06-30")
    y = re.findall(r"(?<!\d)(20[1-3]\d)(?!\d)", head)
    if y:
        year = int(y[-1])
    elif re.search(r"this\s+year|current\s+year|العام\s+الجاري|العام\s+الحالي|السنه\s+الجاريه", head) or m < 12:
        year = pub_y if f"{pub_y}-{end_md}" <= pub else pub_y - 1
        gap = (date.fromisoformat(pub) - date.fromisoformat(f"{year}-{end_md}")).days
        if gap < 0 or gap > 183:
            return None, None, None   # relative wording too far from the period end to date it safely
    else:
        return None, None, None
    label = f"Q{'3' if q3 else '2'} {year}" if (q3 or q2) and m == 3 else f"{'FY' if m == 12 else str(m) + 'M'} {year}"
    return label, f"{year}-{end_md}", m


def _amounts(sentence):
    """Money amounts with unit words: 'EGP 2.03 billion', '2.03 مليار جنيه'."""
    s = digits(sentence)
    out = []
    for m in re.finditer(r"(?:EGP|LE|E£|L\.E\.?)\s*([\d.,]+)\s*(bn|billion|mn|million|m\b)|([\d.,]+)\s*(bn|billion|mn|million)\s*(?:EGP|LE|pounds)?", s, re.I):
        num, unit = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        out.append((num, unit.lower(), m.start()))
    for m in re.finditer(r"([\d.,]+)\s*(مليار|مليون)\s*(?:جنيه)?", s):
        out.append((m.group(1), m.group(2), m.start()))
    res = []
    for num, unit, pos in out:
        try:
            v = float(num.replace(",", ""))
        except ValueError:
            continue
        mult = 1e9 if unit in ("bn", "billion", "مليار") else 1e6
        decimals = len(num.split(".")[1]) if "." in num else 0
        res.append((v * mult, mult * 10 ** (-decimals), f"{num} {unit}", pos))   # value, one unit of the last printed digit (press rounds or truncates), as printed
    return res


def _metric(sentence, pos):
    s = ar_norm(sentence.lower())[:pos + 40]
    best = None
    for m, rx in METRIC_WORDS:
        for hit in re.finditer(rx, s):
            if best is None or hit.start() > best[1]:
                best = (m, hit.start())
    return best[0] if best else None


def store(iid, topic, field, value_num, value_text, unit, period, kind, url, source_name, trust, published, quote, via, status, note, run_id):
    con = db.conn()
    t = now_iso()
    with db.write_lock():
        cur = con.execute("SELECT id FROM research_item WHERE issuer_id=? AND topic=? AND field=? AND COALESCE(period,'')=COALESCE(?,'') AND source_url=?",
                          (iid, topic, field, period, url)).fetchone()
        if cur:
            con.execute("UPDATE research_item SET last_confirmed=?, status=?, compare_note=?, value_num=?, value_text=?, quote=? WHERE id=?",
                        (t, status, note, value_num, value_text, quote, cur[0]))
            new = False
        else:
            con.execute("""INSERT INTO research_item(issuer_id,topic,field,value_num,value_text,unit,period,value_kind,source_url,source_name,source_trust,published_at,quote,found_via,status,compare_note,first_seen,last_confirmed,run_id)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (iid, topic, field, value_num, value_text, unit, period, kind, url, source_name, trust, published, quote, via, status, note, t, t, run_id))
            new = True
        con.commit()
    return new


def compare(iid, metric, period_end, months, value, tol, provider=False):
    """Compare an outside observation with the extracted statements (same metric, period end, length)."""
    dur = "FY" if months == 12 else ("Q" if months == 3 else "YTD")
    rows = db.rows("""SELECT f.value, f.basis, fl.title FROM fin_fact f LEFT JOIN filing fl ON fl.id=f.filing_id WHERE f.issuer_id=? AND f.metric=? AND f.period_end=?
                      AND (f.duration=? OR (?='Q' AND f.duration='YTD' AND f.months=3)) AND COALESCE(f.review_status,'')<>'disputed' ORDER BY f.comparative, f.last_confirmed DESC""",
                   (iid, metric, period_end, dur, dur))
    if not rows:
        return "new", "no extracted figure for this period yet"
    f = rows[0]
    diff = value - f["value"]
    if abs(diff) <= tol + 1:
        return "consistent", f"matches the extracted {f['value']:,.0f} ({f['title'] or 'statement'}, {f['basis']}) within the precision printed by the source"
    pct = diff / f["value"] * 100 if f["value"] else 0
    if provider and metric in ("grossProfit", "opProfit") and abs(pct) < 15:
        return "differs (definition)", f"{pct:+.1f}% vs extracted {f['value']:,.0f}: data providers standardise line items (e.g. what counts as cost of sales); not treated as a conflict"
    return "conflict", f"{pct:+.1f}% vs extracted {f['value']:,.0f} ({f['title'] or 'statement'}) - kept for review"


def provider_financials(run, iss, lst, log):
    from .providers import get
    sa = get("stockanalysis")
    base = sa.base(lst) if lst else None
    if not base:
        return 0, "no data-provider page for this listing"
    n = 0
    notes = []
    for label, suffix, months in (("annual", "financials/", 12), ("quarterly", "financials/?p=quarterly", 3)):
        url = base + suffix
        try:
            r = net.get(url, timeout=30)
        except net.FetchError as e:
            notes.append(f"{label}: {e}")
            continue
        h = r.text
        m = re.search(r"data:\{datekey:\[([^\]]*)\]", h)
        if not m:
            notes.append(f"{label}: no data block")
            continue
        dates = re.findall(r'"([\d-]{10})"', m.group(1))
        cur = re.search(r'financial:"([A-Z]{3})"', h)
        currency = cur.group(1) if cur else (lst.get("currency") or "")
        for key, (metric, title) in PROVIDER_FIELDS.items():
            mm = re.search(r"\b" + key + r":\[([^\]]*)\]", h[m.start():m.start() + 20000])
            if not mm:
                continue
            vals = mm.group(1).split(",")
            for d_, v in list(zip(dates, vals))[:6 if months == 12 else 8]:
                if v in ("null", "void 0", ""):
                    continue
                try:
                    val = float(v)
                except ValueError:
                    continue
                period = f"{'FY' if months == 12 else 'Q'} ending {d_}"
                st, note = compare(iss["id"], metric, d_, months, val, max(0.5, abs(val) * 0.0005), provider=True)   # providers round (e.g. to 0.1m)
                if store(iss["id"], "results", metric, val, f"{val:,.0f} {currency}", currency, period, "published", url,
                         "Stock Analysis (S&P Global Market Intelligence data)", "data-provider", None,
                         f"{title}, {'fiscal year' if months == 12 else 'quarter'} ending {d_}: {val:,.0f} {currency} (provider's standardised financial statements)",
                         "direct lookup by verified ticker", st, note, run.id if run else None):
                    n += 1
        log(f"data provider {label} financials read ({len(dates)} periods)")
    # statistics: shares, ownership split, market cap
    try:
        r = net.get(base + "statistics/", timeout=30)
        lines = [x for x in _text(r.text)] + re.sub(r"<[^>]+>", "\n", r.text).split("\n")
        flat = [x.strip() for x in lines if x.strip()]
        for lab, field, unit in (("Shares Outstanding", "sharesOutstanding", "shares"), ("Owned by Insiders (%)", "insiders", "%"), ("Owned by Institutions (%)", "institutions", "%")):
            if lab in flat:
                raw = flat[flat.index(lab) + 1]
                num = re.match(r"([\d.]+)\s*([KMB%]?)", raw)
                if num and raw.lower() != "n/a":
                    v = float(num.group(1)) * {"K": 1e3, "M": 1e6, "B": 1e9}.get(num.group(2), 1)
                    if store(iss["id"], "ownership", field, v, raw, unit, None, "published", base + "statistics/", "Stock Analysis (S&P Global Market Intelligence data)",
                             "data-provider", None, f"{lab}: {raw}", "direct lookup by verified ticker", "info", "aggregate figure; not a list of named holders", run.id if run else None):
                        n += 1
    except net.FetchError as e:
        notes.append(f"statistics: {e}")
    return n, "; ".join(notes)


def press(run, iss, log):
    names_en = [iss["name"]]
    brands = [a["alias"] for a in db.rows("SELECT alias FROM issuer_alias WHERE issuer_id=? AND status='verified' AND lang='ar' ORDER BY kind", (iss["id"],))]
    brand_en = re.sub(r"\b(company|co|s\.?a\.?e\.?|for|the|industries|holding|group|development|developments)\b", "", iss["name"], flags=re.I).split()[0] if iss["name"] else ""
    found = opened = figures = 0
    leads = []
    for src in sources():
        if iss["market"] not in src.get("markets", []):
            continue
        if src["lang"] == "ar":
            b = [x for x in brands if len(x.split()) == 1] or [x.split()[1] for x in brands if len(x.split()) > 1]
            terms = list(dict.fromkeys(v for w in b[:1] for v in (w, re.sub("ه$", "ة", w), re.sub("ة$", "ه", w))))   # both spellings of a final ta marbuta
        else:
            terms = [brand_en]
        if not terms or not terms[0]:
            continue
        q = terms[0]
        if src["type"] == "wp-search":
            hits, seen_links = [], set()
            for qq in terms:
                url = src["base"] + "?" + urllib.parse.urlencode({"search": qq, "per_page": 8, "_fields": "link,date,title"})
                try:
                    for hh in net.get(url, timeout=30).json():
                        if hh["link"] not in seen_links:
                            seen_links.add(hh["link"])
                            hits.append(hh)
                except Exception as e:
                    log(f"{src['name']}: search failed ({str(e)[:60]})")
            for hit in hits:
                title = htmlmod.unescape(re.sub(r"<[^>]+>", "", hit["title"]["rendered"]))
                if ar_norm(q.lower()) not in ar_norm(title.lower()):
                    continue   # the headline must name the company
                found += 1
                try:
                    page = net.get(hit["link"], timeout=30)
                except net.FetchError:
                    continue
                opened += 1
                raw, h = net.archive("research", page.content)
                sentences = [title]   # the headline is printed on the opened page and often states the figure
                for para in _text(page.text):
                    sentences += [x for x in re.split(r"(?<=[.!؟?])\s+|\n", para) if len(x) > 25]
                pub = hit["date"][:10]
                head_period = _period(title, pub)
                if re.search(r"تابعه|subsidiary|شركه\s+تابعه", ar_norm(title.lower())):
                    head_period = (None, None, None)
                    sentences = []   # article about a subsidiary: not a source of the issuer's figures
                for sent in sentences[:40]:
                    sn = ar_norm(sent.lower())
                    if ar_norm(q.lower()) not in sn:
                        continue   # figures only from sentences that name the company itself
                    label0, pe0, months0 = _period(sent, pub)
                    if not pe0:
                        label0, pe0, months0 = head_period   # the headline names the period ("خلال 9 أشهر")
                    if not pe0:
                        continue
                    cmpm = COMPARE_WORD.search(ar_norm(digits(sent)))
                    for val, tol, printed, pos in _amounts(sent):
                        metric = _metric(sent, pos)
                        if not metric:
                            continue
                        label, pe, months = label0, pe0, months0
                        if cmpm and pos > cmpm.start():
                            # amount after "compared with": the same period one year earlier
                            pe = f"{int(pe0[:4]) - 1}{pe0[4:]}"
                            label = re.sub(r"20\d\d", str(int(pe0[:4]) - 1), label0)
                        kind = "estimate" if ESTIMATE.search(ar_norm(sent)) else "published"
                        st, note = compare(iss["id"], metric, pe, months, val, tol) if kind == "published" else ("info", "explicitly an expectation / target - not compared with reported figures")
                        if store(iss["id"], "results", metric, val, printed, "EGP", label, kind, hit["link"], src["name"], src["trust"], pub, sent[:400],
                                 f"{src['name']} search: {q}", st, note, run.id if run else None):
                            figures += 1
                store(iss["id"], "announcement", "article", None, title, None, None, "published", hit["link"], src["name"], src["trust"], pub, title,
                      f"{src['name']} search: {q}", "info", "article opened; supporting sentences stored with each figure", run.id if run else None)
        elif src["type"] == "google-news-rss":
            gq = f'"{q}" (results OR profit OR revenue)' if src["lang"] == "en" else f"{q} أرباح"
            url = f"https://news.google.com/rss/search?q={urllib.parse.quote(gq)}&hl={src['hl']}&gl={src['gl']}&ceid={src['ceid']}"
            try:
                from lxml import etree
                root = etree.fromstring(net.get(url, timeout=30).content)
            except Exception:
                continue
            for it in list(root.iter("item"))[:8]:
                title = (it.findtext("title") or "").strip()
                if ar_norm(q.lower()) not in ar_norm(title.lower()):
                    continue
                srcel = it.find("source")
                pub = it.findtext("pubDate") or ""
                leads.append(title)
                store(iss["id"], "announcement", "headline", None, title, None, None, "published", it.findtext("link"), (srcel.text if srcel is not None else src["name"]),
                      "discovery", pub[:16], title, f"Google News RSS: {gq}", "lead", "headline only - discovered via Google News; figures are not taken from headlines", run.id if run else None)
    return found, opened, figures, len(leads)


def run_research(run, iss, lst, seq):
    run.begin(seq)
    msgs = []
    log = lambda m: run.detail(seq, m)
    try:
        n, note = provider_financials(run, iss, lst, log)
        msgs.append(f"data provider: {n} new observations" + (f" ({note})" if note else ""))
    except Exception as e:
        msgs.append(f"data provider failed: {str(e)[:80]}")
    try:
        found, opened, figs, leads = press(run, iss, log)
        msgs.append(f"press: {found} articles naming the company, {opened} opened, {figs} new figures with supporting sentences; {leads} headline leads")
    except Exception as e:
        msgs.append(f"press search failed: {str(e)[:80]}")
    rows = db.rows("SELECT status, COUNT(*) n FROM research_item WHERE issuer_id=? AND topic='results' GROUP BY status", (iss["id"],))
    tally = ", ".join(f"{r['n']} {r['status']}" for r in rows)
    text = "; ".join(msgs) + (f". Results observations on file: {tally}" if tally else "")
    run.end(seq, "ok", text)
    for r in db.rows("SELECT field, period, value_text, source_name, status, compare_note FROM research_item WHERE issuer_id=? AND run_id=? AND topic='results' AND status IN ('conflict','consistent') LIMIT 12", (iss["id"], run.id)):
        run.change("research", f"{r['field']} {r['period']} · {r['source_name']}", "conflict" if r["status"] == "conflict" else "unchanged", None, r["value_text"], r["compare_note"])
    from .extract import fresh
    fresh(iss["id"], "ownership", True, False, "checked")
    return text
