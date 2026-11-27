"""Verified alternative names (Arabic and English) for an issuer, with evidence.

An Arabic legal name is accepted only when two independent facts agree:
  1. the issuer's own website (the ISIN-verified site) uses an Arabic brand whose consonant skeleton
     matches the English name (جهينة ~ Juhayna), and
  2. the Arabic document names "شركة <brand> <words>" where every remaining word translates to a word
     of the English legal name (للصناعات الغذائية ~ Food Industries).
Both pieces of evidence are stored; later runs reuse the alias without re-deriving it.
"""
import html as htmlmod
import json
import re

from . import db, net
from .db import now_iso
from .textnorm import AR_EN_TERMS as _TERMS, ar_norm, has_ar, skeleton_match

AR_EN_TERMS = {ar_norm(k): v for k, v in _TERMS.items()}

STOP_AR = {"شركه", "مجموعه", "حقوق", "محفوظه", "الرئيسيه", "جميع", "مصر", "عن", "في", "من", "الي", "علي", "و"}


def save_alias(iid, alias, lang, kind, evidence, status="verified"):
    con = db.conn()
    with db.write_lock():
        con.execute("""INSERT INTO issuer_alias(issuer_id,alias,lang,kind,status,evidence,first_seen,last_confirmed) VALUES(?,?,?,?,?,?,?,?)
                       ON CONFLICT(issuer_id,alias) DO UPDATE SET last_confirmed=excluded.last_confirmed, status=excluded.status, evidence=excluded.evidence""",
                    (iid, alias, lang, kind, status, json.dumps(evidence, ensure_ascii=False), now_iso(), now_iso()))
        con.commit()


def _name_tokens(iss):
    toks = []
    for n in (iss.get("name"), iss.get("legal_name")):
        for t in re.findall(r"[A-Za-z]{3,}", n or ""):
            if t.lower() not in ("the", "and", "for", "company", "co", "sae", "egypt", "group", "holding"):
                toks.append(t)
    return list(dict.fromkeys(toks))


def brand_aliases(iss, log=lambda m: None):
    """Arabic brand used on the issuer's own Arabic pages (title, site name, copyright line)."""
    have = db.rows("SELECT alias, evidence FROM issuer_alias WHERE issuer_id=? AND kind='brand' AND status='verified'", (iss["id"],))
    if have:
        return [(h["alias"], json.loads(h["evidence"])) for h in have]
    site = iss.get("website")
    if not site:
        return []
    base = site if site.startswith("http") else "https://" + site
    base = base.rstrip("/")
    found = []
    tokens = _name_tokens(iss)
    for u in (base + "/ar/", base + "/ar", base + "/ar-eg"):
        try:
            r = net.get(u, timeout=25)
        except net.FetchError:
            continue
        if r.status_code != 200 or not has_ar(r.text):
            continue
        h = htmlmod.unescape(r.text)
        snippets = re.findall(r"<title[^>]*>(.*?)</title>", h, re.S | re.I) + re.findall(r'og:site_name"\s+content="([^"]+)"', h) + re.findall(r"©[^<]{0,80}|حقوق[^<]{0,80}©[^<]{0,40}", h)
        for snip in snippets:
            for w in re.findall(r"[؀-ۿ]{3,}", snip):
                wn = ar_norm(w)
                if wn in STOP_AR:
                    continue
                for en in tokens:
                    if skeleton_match(wn, en):
                        ev = {"source": "issuer website (ISIN-verified domain)", "url": str(r.url), "quote": " ".join(snip.split())[:160], "matches_english": en}
                        found.append((w, ev))
        if found:
            break
    for w, ev in found[:2]:
        save_alias(iss["id"], w, "ar", "brand", ev)
        log(f"Arabic brand '{w}' verified on {ev['url']} (“{ev['quote'][:60]}”, consonants match '{ev['matches_english']}')")
    return found[:2]


def _lines(res):
    out = []
    from .statements import group_lines
    for pg in (res.get("ident_pages") or [])[:4]:
        for ln in group_lines(pg["tokens"])[:40]:
            toks = sorted(ln, key=lambda t: -t["x0"]) if sum(1 for t in ln if has_ar(t["t"])) > len(ln) / 2 else sorted(ln, key=lambda t: t["x0"])
            out.append((pg["page"], " ".join(t["t"] for t in toks)))
    return out


def verify_document_entity(iss, filing, res, run=None):
    """For a document whose text does not carry the English name: try verified aliases, then derive an Arabic legal alias."""
    log = (lambda m: run.detail(run.current_seq, m)) if run is not None and getattr(run, "current_seq", None) is not None else (lambda m: None)
    known = db.rows("SELECT alias, kind, evidence FROM issuer_alias WHERE issuer_id=? AND status='verified'", (iss["id"],))
    lines = _lines(res)
    for a in known:
        an = ar_norm(a["alias"])
        if a["kind"] == "legal":
            for pg, line in lines:
                if an in ar_norm(line):
                    return True, f"names the issuer by its verified Arabic legal name '{a['alias']}' (page {pg})"
    brands = brand_aliases(iss, log)
    if not brands:
        return False, "the document does not carry the English name and no Arabic name could be verified from the issuer's website"
    tokens = [t.lower() for t in _name_tokens(iss)]
    for brand, bev in brands:
        bn = ar_norm(brand)
        for pg, line in lines:
            ln = ar_norm(line)
            if bn not in ln:
                continue
            m = re.search(r"(?:شركه|لشركه)\s+(" + re.escape(bn) + r"(?:\s+[؀-ۿ]+){0,4})", ln)
            if not m:
                continue
            phrase = m.group(1)
            rest = [w for w in phrase.split()[1:] if w not in ("و", "ش", "م", "م.")]
            rest = rest[:next((i for i, w in enumerate(rest) if w in ("شركه", "مساهمه", "ش.م.م", "وشركاتها", "شركاتها")), len(rest))]
            mapped, unknown = [], []
            for w in rest:
                en = AR_EN_TERMS.get(w) or AR_EN_TERMS.get(re.sub(r"^(لل|ال|و)", "", w)) or AR_EN_TERMS.get("ال" + re.sub(r"^(لل|ال|و)", "", w))
                if en and any(e in tokens or e.rstrip("s") in [x.rstrip("s") for x in tokens] for e in en.split()):
                    mapped.append(f"{w} = {en}")
                else:
                    unknown.append(w)
            if mapped and not unknown:
                # keep the document's own spelling: map the normalised phrase back onto the original words of the line
                want = phrase.split()[:1 + len(rest)]
                orig = line.split()
                legal = None
                for i in range(len(orig)):
                    if [ar_norm(w).strip('"«»“”') for w in orig[i:i + len(want)]] == want:
                        legal = "شركة " + " ".join(w.strip('"«»“”') for w in orig[i:i + len(want)])
                        break
                legal = legal or " ".join(["شركة", brand] + phrase.split()[1:1 + len(rest)])
                ev = {"brand": brand, "brand_evidence": bev, "document": filing["url"], "page": pg, "line": line[:160], "terms": mapped,
                      "rule": "brand verified on the issuer website + every remaining word translates to the English legal name"}
                save_alias(iss["id"], legal, "ar", "legal", ev)
                if run is not None:
                    run.change("identity", f"Arabic legal name {legal}", "added", None, None, f"{filing['url']} p.{pg}")
                return True, f"Arabic legal name '{legal}' verified: brand '{brand}' from {bev.get('url')} and {', '.join(mapped)} (document page {pg})"
            if mapped and unknown:
                return False, f"'{phrase}' on page {pg} contains words that do not match the English name ({', '.join(unknown)}) - possibly a parent, subsidiary or similarly named company"
    return False, "the issuer's Arabic brand was not found as a company name in the first pages"
