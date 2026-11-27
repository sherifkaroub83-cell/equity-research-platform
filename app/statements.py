"""Primary-statement extraction from issuer PDFs (text layer first, Windows OCR when the page is scanned).

A value is accepted only when its column heading resolves to a period (year, period end and length);
a correct number from the wrong column is treated as an error, so unverifiable columns are kept as
'unverified-column' lines and never become financial facts. Statement relationships
(assets = liabilities + equity, gross profit = revenue - cost of sales) are checked where the
components exist; failures are flagged for review.
"""
import json
import os
import re
import subprocess
import threading
from datetime import date

from . import db
from .db import ROOT, now_iso
from .textnorm import ar_norm, digits, has_ar
from .stmt_rules import EXTRACTOR_VERSION, assess, map_rows  # noqa: F401

MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"], 1)}
MON3 = {k[:3]: v for k, v in MONTHS.items()}
AR_MONTHS = {"يناير": 1, "فبراير": 2, "مارس": 3, "أبريل": 4, "ابريل": 4, "مايو": 5, "يونيو": 6, "يوليو": 7, "أغسطس": 8, "اغسطس": 8, "سبتمبر": 9, "أكتوبر": 10, "اكتوبر": 10, "نوفمبر": 11, "ديسمبر": 12}

TITLES = [
    ("income", re.compile(r"statement\s+of\s+(consolidated\s+)?(profit\s+or\s+[lt][o0]ss|profit\b(?!.*comprehensive)|income(?!\s+and\s+comprehensive)|profit\s+and\s+loss|operations)|income\s+statement|profit\s+or\s+loss\s+statement|قائمة\s+(الدخل|الأرباح\s+أو\s+الخسائر|الأرباح\s+والخسائر)", re.I)),
    ("balance", re.compile(r"(statement\s+of\s+)?(consolidated\s+)?financial\s+position|balance\s+sheet|قائمة\s+المركز\s+المالي|الميزانية", re.I)),
    ("cashflow", re.compile(r"statement\s+of\s+(consolidated\s+)?cash\s*flows?|cash\s+flows?\s+statement|قائمة\s+التدفقات\s+النقدية", re.I)),
]
# matched on normalised text; the first word ("قائمة") is often misread by OCR, so only its length is required
AR_TITLES = [
    ("income", re.compile(r"(^|\s)\S{3,6}\s+(الدخل(?!\s+الشامل)|الارباح\s*(او|و)?\s*(ال)?خساير)")),
    ("balance", re.compile(r"(^|\s)\S{3,6}\s+المركز\s+المالي")),
    ("cashflow", re.compile(r"(^|\s)\S{3,6}\s+التدفقات\s+النقديه")),
]
NOT_PRIMARY = re.compile(r"notes\s+to\s+the|^contents|table\s+of\s+contents|changes\s+in\s+(shareholders.?\s+)?equity|other\s+comprehensive\s+income\s*$|التغير\s+في\s+حقوق|الإيضاحات", re.I)

MAP = {
    "income": [
        ("costOfSales", r"^(less:?\s*)?cost\s+of\s+(sales|revenues?|goods\s+sold|operations?|obtaining\s+revenues?|services|activity)|^تكلفة\s+(المبيعات|الإيرادات|الحصول)"),
        ("revenue", r"^(net\s+)?(sales|revenues?|operating\s+revenues?|turnover|total\s+revenues?|revenues?\s+from\s+(sales|contracts|operations).*)$|^(صافي\s+)?(المبيعات|الإيرادات|إيرادات\s+النشاط)"),
        ("grossProfit", r"^gross\s+(operating\s+)?(profit|margin)|^مجمل\s+(الربح|ربح)"),
        ("opProfit", r"^(results\s+from|profit\s+from|income\s+from)\s+operat|^operating\s+(profit|income)|^profit\s+from\s+operations|^(أرباح|ربح|نتائج)\s+(التشغيل|النشاط)"),
        ("financeCost", r"^(net\s+)?finance\s+(costs?|expenses?|charges)|^interest\s+expense|^(تكاليف|مصروفات|أعباء)\s+(تمويلية|التمويل)"),
        ("pbt", r"^(net\s+)?(profits?|income|earnings)\s+(\(loss\)\s+)?(for\s+the\s+(year|period)\s+)?before\s+(income\s+)?tax|^(net\s+)?(income|earnings)\s+before\s+(income\s+)?tax|^(صافي\s+)?(الربح|الأرباح)\s+قبل\s+(الضرائب|ضريبة)"),
        ("tax", r"^(income\s+)?tax(es)?(\s+expense)?$|^income\s+tax|^ضرائب\s+الدخل|^ضريبة\s+الدخل"),
        ("netProfit", r"^(net\s+)?(profit|income|earnings)\s+(\(loss\)\s+)?for\s+the\s+(year|period)|^net\s+profit$|^صافي\s+(ربح|أرباح)\s+(العام|الفترة|السنة)"),
        ("npOwners", r"^net\s+(profit|income)\s+.*after\s+.*(non[-\s]?controlling|minority)|^(owners|shareholders|equity\s+holders|holders)\s+of\s+the\s+(parent|company|holding)|^(the\s+)?(parent|company)'?s?\s+(shareholders|owners)|attributable\s+to\s+(the\s+)?(owners|shareholders|equity\s+holders)\s+of\s+the|^مساهمي\s+الشركة|^ملاك\s+الشركة|^حقوق\s+ملكية\s+الشركة\s+الأم"),
        ("nci", r"^non[-\s]?controlling\s+interests?|^minority|^الحقوق\s+غير\s+المسيطرة"),
        ("eps", r"earnings\s+per\s+share|نصيب\s+السهم"),
    ],
    "balance": [
        ("totalLiabEquity", r"^total\s+(liabilities\s+and\s+(shareholders.?\s+)?equity|equity\s+and\s+liabilities)|^إجمالي\s+(حقوق\s+الملكية\s+والالتزامات|الالتزامات\s+وحقوق\s+الملكية)"),
        ("currentAssets", r"^total\s+current\s+assets|^إجمالي\s+الأصول\s+المتداولة"),
        ("nonCurrentAssets", r"^total\s+non[-\s]?current\s+assets|^إجمالي\s+الأصول\s+غير\s+المتداولة"),
        ("assets", r"^total\s+assets|^إجمالي\s+الأصول$"),
        ("currentLiab", r"^total\s+current\s+liabilities|^إجمالي\s+الالتزامات\s+المتداولة"),
        ("nonCurrentLiab", r"^total\s+non[-\s]?current\s+liabilities|^إجمالي\s+الالتزامات\s+غير\s+المتداولة"),
        ("liabilities", r"^total\s+liabilities$|^إجمالي\s+الالتزامات$"),
        ("equityOwners", r"^(total\s+)?equity\s+attributable\s+to\s+(the\s+)?(owners|shareholders|equity\s+holders)|^total\s+(shareholders|owners).?\s+equity"),
        ("equity", r"^total\s+(shareholders.?\s+)?equity$|^total\s+equity\b|^إجمالي\s+حقوق\s+الملكية$"),
        ("cash", r"^cash\s+(and|&)\s+(cash\s+equivalents|bank\s+balances|at\s+banks)|^cash\s+at\s+banks|^النقدية"),
    ],
    "cashflow": [
        ("cfo", r"(net\s+)?cash\s+(flows?\s+)?(generated|provided|from|used|\(used)\s*(from|in|by)?\s*(\(used\s+in\)\s*)?operating\s+activities|operating\s+activities\s*$|صافي\s+التدفقات\s+النقدية.*(التشغيل|أنشطة\s+التشغيل)"),
        ("capex", r"^(payments?\s+(for|to\s+acquire)|purchases?\s+of|acquisitions?\s+of|additions\s+to|paid\s+for|investments?\s+in)\s+(the\s+)?(property|fixed\s+assets|plant|ppe|projects\s+under\s+construction|capital\s+work)|^capital\s+expenditure|^(مدفوعات|المدفوع)\s+(لشراء|لاقتناء)\s+(أصول|الأصول)\s+ثابتة"),
        ("cfi", r"(net\s+)?cash\s+(flows?\s+)?(generated|provided|from|used|\(used)\s*(from|in|by)?\s*(\(used\s+in\)\s*)?investing\s+activities|investing\s+activities\s*$"),
        ("cff", r"(net\s+)?cash\s+(flows?\s+)?(generated|provided|from|used|\(used)\s*(from|in|by)?\s*(\(used\s+in\)\s*)?financing\s+activities|financing\s+activities\s*$"),
    ],
}
MAP = {k: [(m, re.compile(rx, re.I)) for m, rx in v] for k, v in MAP.items()}
AMOUNT = re.compile(r"^[\(\[\)]?\s*-?\s*\d{1,4}(?:[ ,. ]\d{3})+(?:\.\d{1,2})?\s*[\)\]\(]?$|^[\(\[\)]?\s*-?\d{4,}(?:\.\d{1,2})?\s*[\)\]]?$|^[\(\[]?\d{1,3}(\.\d{1,3})?[\)\]]?$")
DASH = re.compile(r"^[-–—]+$")
NOTE = re.compile(r"^\(?-?\d{1,2}([-./]\d{1,2})?[a-z]?\)?$|^[\(\)]$|^\(?\d{1,2}\s*[-,&]\s*\d{1,2}\)?$")
YEAR = re.compile(r"^\(?(19|20)\d\d\)?$")

OCR_SLOTS = threading.Semaphore(2)   # concurrent Windows OCR processes across all workers


def _ocr_run(*a, **k):
    with OCR_SLOTS:
        return subprocess.run(*a, **k)


def is_amt(t):
    return bool(AMOUNT.match(t)) and len(re.sub(r"\D", "", t)) >= 4 and not YEAR.match(t)


SMALL_DEC = re.compile(r"^\(?-?\d{1,3}\.\d{1,2}\)?$")


def is_amt_at(tok, width):
    """An amount token on a page. Small decimals ('91.8', '(53.9)') are amounts in statements printed in millions; they
    count only in the right part of the page where value columns are (note references sit further left)."""
    return is_amt(tok["t"]) or (bool(SMALL_DEC.match(tok["t"])) and tok["x0"] > 0.55 * width)


# ------------------------------------------------------------------ page sources
def text_pages(path):
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(path)
    out = []
    for i in range(len(pdf)):
        pg = pdf[i]
        tp = pg.get_textpage()
        W, H = pg.get_size()
        toks = []
        for k in range(tp.count_rects()):
            l, b, r, t = tp.get_rect(k)
            s = tp.get_text_bounded(l, b, r, t).strip()
            if s:
                toks.append({"x0": l, "x1": r, "y": H - (t + b) / 2, "h": t - b, "t": digits(s)})
        txt = "".join(x["t"] for x in toks)
        good = sum(1 for ch in txt if ch.isascii() and (ch.isalnum() or ch in " ,.()-%/") or "\u0600" <= ch <= "\u06ff" or ch.isspace())
        chars = sum(len(x["t"]) for x in toks)
        if chars and good / max(len(txt), 1) < 0.85:
            chars = 0   # unreadable text layer (e.g. Arabic presentation forms): use OCR instead
        out.append({"page": i + 1, "w": W, "h": H, "tokens": join_runs(toks), "chars": chars, "ocr": False})
    return out


def join_runs(toks):
    """Text layers often split one word or number into several runs ('202' + '5'); rejoin runs that touch."""
    out = []
    toks = [t for t in toks if t["t"] not in (",", ".")]  # stray separators drawn on another baseline
    for ln in group_lines(toks, 0.35):
        cur = None
        for t in sorted(ln, key=lambda t: t["x0"]):
            gap = t["x0"] - cur["x1"] if cur is not None else 99
            digit_group = cur is not None and re.search(r"\d$", cur["t"]) and re.match(r"^,?\d{3}(\D|$)", t["t"]) and -0.5 <= gap <= 4.5
            if cur is not None and (digit_group or (-0.5 <= gap <= 2.0 and not (cur["t"].endswith(")") and t["t"].startswith("(")))):
                word_gap = not digit_group and gap > 0.25 and re.search(r"[A-Za-z؀-ۿ]$", cur["t"]) and re.match(r"[A-Za-z؀-ۿ\d]", t["t"].strip())
                cur["t"] += ("," if digit_group and not t["t"].startswith(",") else " " if word_gap else "") + t["t"].strip()
                cur["x1"] = t["x1"]
                continue
            cur = dict(t)
            out.append(cur)
    return out


def ocr_pages(path, pages, doc_hash, lang="en-US"):
    """OCR pages via Windows OCR (cached per document hash + page + language)."""
    need = []
    res = {}
    ck = doc_hash if lang == "en-US" else f"{doc_hash}:{lang}"
    for p in pages:
        r = db.row("SELECT words FROM ocr_cache WHERE doc_hash=? AND page=?", (ck, p))
        if r:
            res[p] = json.loads(r["words"])
        else:
            need.append(p)
    if need:
        ps = os.path.join(ROOT, "app", "ocr_words.ps1")
        out = _ocr_run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps, path, ",".join(map(str, need)), lang],
                             capture_output=True, timeout=600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        txt = out.stdout.decode("utf-8", errors="replace").strip()
        data = json.loads(txt[txt.find("{"):]) if "{" in txt else {"pages": []}
        con = db.conn()
        with db.write_lock():
            for pg in data.get("pages", []):
                res[pg["page"]] = pg
                con.execute("INSERT OR REPLACE INTO ocr_cache(doc_hash,page,words,created_at) VALUES(?,?,?,?)", (ck, pg["page"], json.dumps(pg), now_iso()))
            con.commit()
    out = []
    for p in pages:
        pg = res.get(p)
        if not pg:
            continue
        words = pg["words"] if isinstance(pg["words"], list) else [pg["words"]]
        toks = [{"x0": w["x"], "x1": w["x"] + w["w"], "y": w["y"] + w["h"] / 2, "h": w["h"], "t": digits(w["t"])} for w in words if w.get("t")]
        out.append({"page": p, "w": pg["width"], "h": pg["height"], "tokens": merge_ocr(toks), "chars": sum(len(t["t"]) for t in toks), "ocr": True})
    return out, len(need)


def merge_ocr(toks):
    """OCR returns single words; join digit groups (24 302 616) and label words into table cells."""
    lines = group_lines(toks, 0.5)
    out = []
    for ln in lines:
        cur = None
        for t in sorted(ln, key=lambda t: t["x0"]):
            if cur is not None:
                gap = t["x0"] - cur["x1"]
                h = max(cur["h"], t["h"], 1)
                # space-separated thousands ("18 410 221 901") arrive as separate words; join 3-digit groups (column gaps are far wider)
                num_join = re.fullmatch(r"[\(\-]?[\d,.]*\d", cur["t"]) and re.fullmatch(r"\d{3}([,.]\d{3})*\)?", t["t"]) and gap < 1.5 * h \
                    and len(re.sub(r"\D", "", cur["t"])) < 13
                txt_join = not re.search(r"\d", cur["t"]) and not re.search(r"\d", t["t"]) and gap < 0.9 * h
                if num_join or txt_join:
                    if num_join:
                        cur["t"] = cur["t"] + ("," if not cur["t"].endswith(",") else "") + t["t"]
                    elif has_ar(cur["t"]) and has_ar(t["t"]):
                        cur["t"] = t["t"] + " " + cur["t"]   # right-to-left: the word on the left is read after
                    else:
                        cur["t"] = cur["t"] + " " + t["t"]
                    cur["x1"] = t["x1"]
                    continue
            cur = dict(t)
            out.append(cur)
    return out


def group_lines(toks, frac=0.45):
    lines = []
    for t in sorted(toks, key=lambda t: t["y"]):
        if lines:
            last = lines[-1]
            ref = sum(x["y"] for x in last) / len(last)
            h = max(max(x["h"] for x in last), t["h"], 1)
            if abs(t["y"] - ref) <= max(2.5, frac * h):
                last.append(t)
                continue
        lines.append([t])
    return lines


# ------------------------------------------------------------------ numbers, dates
def parse_amount(s):
    raw = s
    s = s.replace(" ", " ").strip()
    neg = "(" in s or ")" in s or s.startswith("-")
    digits = re.sub(r"[^\d.]", "", s.replace(",", "").replace(" ", ""))
    if s.count(".") > 1 or re.search(r"\d\.\d{3}\.", s):  # 1.234.567 thousands dots
        digits = s.replace(".", "")
        digits = re.sub(r"[^\d]", "", digits)
    if not digits or digits == ".":
        return None
    try:
        v = float(digits)
    except ValueError:
        return None
    return -v if neg else v


def ocr_digits(text):
    """Undo common OCR confusions inside date-like strings: 31/121202s -> 31/12/2025, 31112/2024 -> 31/12/2024."""
    t = re.sub(r"(?<=\d)[sS](?=\b|$)", "5", text)
    t = re.sub(r"(?<=\d)[oO](?=\d)|(?<=\d)[oO]$", "0", t)
    t = re.sub(r"(?<=\d)[lI|](?=\d)", "1", t)
    t = re.sub(r"\b(\d{2})/(\d{2})[1l|](20\d\d)\b", r"\1/\2/\3", t)
    t = re.sub(r"\b(\d{2})[1l|](\d{2})/(20\d\d)\b", r"\1/\2/\3", t)
    t = re.sub(r"\b([0-3]?\d)/([1-9])[1l|](20\d\d)\b", r"\1/\2/\3", t)   # 31/312026 -> 31/3/2026
    t = re.sub(r"\b(3[01]|[12]\d)\s*(DEC|Dec|dec)(20\d\d)\b", r"\1 \2 \3", t)
    return t


def find_date(text):
    text = ocr_digits(text)
    t = text.lower().replace(",", " ")
    m = re.search(r"(\d{1,2})\s*[/.-]\s*(\d{1,2})\s*[/.-]\s*(20\d\d)", t)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if mo > 12 and d <= 12:
            d, mo = mo, d
        try:
            return date(y, mo, d).isoformat()
        except ValueError:
            pass
    m = re.search(r"(20\d\d)\s*[/.-]\s*(\d{1,2})\s*[/.-]\s*(\d{1,2})", t)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            pass
    m = re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s+(of\s+)?(" + "|".join(MONTHS) + r"|" + "|".join(MON3) + r")[a-z]*\.?\s+(20\d\d)", t)
    if m:
        mo = MONTHS.get(m.group(3)) or MON3.get(m.group(3)[:3])
        try:
            return date(int(m.group(4)), mo, int(m.group(1))).isoformat()
        except ValueError:
            pass
    m = re.search(r"(" + "|".join(MONTHS) + r"|" + "|".join(MON3) + r")[a-z]*\.?\s+(\d{1,2})\s+(20\d\d)", t)
    if m:
        mo = MONTHS.get(m.group(1)) or MON3.get(m.group(1)[:3])
        try:
            return date(int(m.group(3)), mo, int(m.group(2))).isoformat()
        except ValueError:
            pass
    tn = ar_norm(text)
    for name, mo in AR_MONTHS.items():
        if ar_norm(name)[:4] in tn:
            yy = re.findall(r"(?<!\d)(20\d\d)(?!\d)", tn)
            dd = [int(x) for x in re.findall(r"(?<!\d)([0-3]?\d)(?!\d)", tn) if 1 <= int(x) <= 31]
            if len(set(yy)) == 1 and dd:
                try:
                    return date(int(yy[0]), mo, dd[-1]).isoformat()
                except ValueError:
                    pass
        m = re.search(r"(\d{1,2})\s*" + ar_norm(name)[:4] + r"[\u0600-\u06ff]{0,3}\s*(20\d\d)", tn)
        if m:
            try:
                return date(int(m.group(2)), mo, int(m.group(1))).isoformat()
            except ValueError:
                pass
    return None


def month_day(text):
    """'ended 30 June' / 'December 31' without a year -> (month, day)."""
    t = text.lower()
    m = re.search(r"(?<!\d)(\d{1,2})\s+(" + "|".join(MONTHS) + r")", t) or None
    if m:
        return MONTHS[m.group(2)], int(m.group(1))
    m = re.search(r"(" + "|".join(MONTHS) + r")\s+(\d{1,2})(?!\d)", t)   # 'December 2025' has no day
    if m:
        return MONTHS[m.group(1)], int(m.group(2))
    m = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})(?!\s*/\s*\d)", t)
    if m and int(m.group(2)) <= 12:
        return int(m.group(2)), int(m.group(1))
    return None


def months_in(text):
    t = ar_norm(text.lower())
    if re.search(r"(الثلاثه|ثلاثه)\s+اشهر", t):
        return 3
    if re.search(r"(السته|سته)\s+اشهر", t):
        return 6
    if re.search(r"(التسعه|تسعه)\s+اشهر", t):
        return 9
    if re.search(r"(العام|السنه)\s+(المالي|الماليه)|عن\s+السنه", t):
        return 12
    if re.search(r"\b(three|thre[ce]|tbree)[\s-]+months?|\b3[\s-]*months?|quarter\s+ended", t):
        return 3
    if re.search(r"\bsix[\s-]+months?|\b6[\s-]*months?|half[\s-]+year", t):
        return 6
    if re.search(r"\b(nine|n[il1]n[ec])[\s-]+months?|\b9[\s-]*months?", t):
        return 9
    if re.search(r"twelve\s+months|12\s*months|(financial\s+)?year\s+ended|year\s+ending|for\s+the\s+year|العام\s+المالي|السنة\s+المالية", t):
        return 12
    return None


CUR_TOKENS = [("USD", r"us\s*dollars?|\busd\b|us\s*\$|\$|دولار\s+امريكي|دولار"), ("EGP", r"egyptian\s+pounds?|\begp\b|\bl\.?e\.?(?=\s|$|\d|')|جنيه\s+مصري|بالجنيه|جنيه"),
              ("SAR", r"saudi\s+riyals?|\bsar\b|ريال\s+سعودي"), ("AED", r"uae\s+dirhams?|\baed\b|درهم"), ("EUR", r"\beuros?\b|\beur\b|€"), ("GBP", r"\bgbp\b|£|pounds?\s+sterling")]
_CUR_ANY = "|".join(f"(?:{rx})" for _, rx in CUR_TOKENS)
SCALE_WORDS = [(1000, r"thousands?|'000s?|’000s?|\(000\)|000s|\bk\b|بالالف|بالاف|الف"), (1_000_000, r"millions?|\bmn\b|\bmln\b|\bm\b|بالمليون|مليون"), (1_000_000_000, r"billions?|\bbn\b|بالمليار|مليار")]


def scale_currency(text):
    """Units of a statement page: 'in thousands of Egyptian pounds', '$ millions', 'USD '000', 'AED million', 'بالألف جنيه'.
    A bare scale word counts only next to a currency or after 'in'/'(' - body text such as 'nine months' never sets the scale."""
    t = ar_norm(text.lower())
    t = re.sub(r"(?<=[a-z$'’\s(])[o0]{3}(?![a-z0-9])", "000", t)   # OCR: AED'OOO, USD O00 -> '000
    scale = 1
    unit_phrase = ""
    for sc, srx in SCALE_WORDS:
        m = re.search(rf"(?:{_CUR_ANY})\s*(?:in\s+)?(?:{srx})|(?:{srx})\s*(?:of\s+)?(?:{_CUR_ANY})|\bin\s+(?:{srx})(?![a-z])|\(\s*(?:{srx})\s*\)", t)
        if m:
            scale, unit_phrase = sc, m.group(0)
            break
    if scale == 1:
        m = re.search(r"(?:egp|le|l\.e|usd|aed|sar|eur|gbp|\$)\s*000", t)
        if m:
            scale, unit_phrase = 1000, m.group(0)
    cur = None
    # the currency named in the unit phrase wins; otherwise EGP before USD (a dollar line item on an EGP statement is common)
    for code, rx in CUR_TOKENS:
        if unit_phrase and re.search(rx, unit_phrase):
            return scale, code
    for code in ("EGP", "SAR", "AED", "USD", "EUR", "GBP"):
        if re.search(dict(CUR_TOKENS)[code], t):
            cur = code
            break
    return scale, cur


# ------------------------------------------------------------------ statement page parsing
def statement_type(page):
    lines = group_lines(page["tokens"])
    head = " ".join(" ".join(t["t"] for t in sorted(l, key=lambda t: t["x0"])) for l in lines[:9])
    if (NOT_PRIMARY.search(head[:300]) or re.search(r"الدخل\s+الشامل|التغير\s+في\s+حقوق|الايضاحات\s+المتممه\s+للقوائم", ar_norm(head[:200]))) and not re.search(r"\(continued\)|تابع", head, re.I):
        return None, head
    if re.search(r"contents|page\s*\n?\s*\d", head[:200], re.I) and sum(1 for _, rx in TITLES if rx.search(head)) >= 2:
        return None, head
    amounts = sum(1 for t in page["tokens"] if is_amt_at(t, page.get("w") or 600))
    if amounts < 6:
        return None, head
    hn = ar_norm(head)
    for kind, rx in TITLES:
        if rx.search(head) or rx.search(hn):
            return kind, head
    for kind, rx in AR_TITLES:
        if rx.search(hn):
            return kind, head
    return None, head


def parse_page(page, kind, head, fye=12):
    toks = page["tokens"]
    W = page["w"]
    unit = W / 600.0  # tolerances scale with the page coordinate system (points or OCR pixels)
    amts = [t for t in toks if is_amt_at(t, W)]
    # columns = clusters of right edges of real amounts
    xs = sorted(t["x1"] for t in amts)
    clusters = []
    for x in xs:
        if clusters and x - clusters[-1][-1] <= 9 * unit:
            clusters[-1].append(x)
        else:
            clusters.append([x])
    cols = [c for c in clusters if len(c) >= 3]
    if not cols:
        return None
    columns = []
    for c in cols:
        right = max(c)
        members = [t for t in amts if min(c) - 1 <= t["x1"] <= right + 1]
        left = min(t["x0"] for t in members)
        columns.append({"right": right, "left": left, "center": (left + right) / 2})
    columns.sort(key=lambda c: c["right"])
    # restrict left edge so columns do not overlap
    for i, c in enumerate(columns):
        prev_r = columns[i - 1]["right"] if i else -1e9
        c["lo"] = max(prev_r + 2 * unit, c["left"] - 14 * unit)
        c["hi"] = c["right"] + 6 * unit
    lines = group_lines(toks)
    first_data = None
    for i, ln in enumerate(lines):
        if sum(1 for t in ln if t in amts) >= 1:
            first_data = i
            break
    header_lines = lines[:first_data] if first_data else []
    # headings: tokens above the first data row that overlap each column
    hl = [" ".join(t["t"] for t in sorted(l, key=lambda t: t["x0"])) for l in header_lines]
    # the title sentence ("For the six months period ended 30 June 2026") - not the column group headings
    tl_ = [x for x in hl if re.search(r"for\s+the\b|\bas\s+(at|of)\b|\bat\s+\d|المنتهية|في\s+\d", x, re.I)]
    title = tl_[0] if tl_ else (" ".join(hl) or head)
    if len(tl_) > 1 and not find_date(title):
        title = title + " " + tl_[1]
    for c in columns:
        own, span = [], []
        for ln in header_lines:
            for t in ln:
                cx = (t["x0"] + t["x1"]) / 2
                wide = (t["x1"] - t["x0"]) > 45 * unit
                inside = c["lo"] - 4 * unit <= cx <= c["hi"] + 4 * unit
                spans = wide and t["x0"] - 6 * unit <= c["center"] <= t["x1"] + 6 * unit
                # a wide heading over exactly one column ("The nine months ended September 30, 2026" printed above a single
                # number column) is that column's own heading, not a group heading shared by several columns
                single = wide and (inside or spans) and sum(1 for c2 in columns if t["x0"] - 6 * unit <= c2["center"] <= t["x1"] + 6 * unit) == 1 \
                    and (re.search(r"\b(months?|year|period|ended|ending)\b|اشهر|أشهر|المنتهيه|المنتهية", t["t"], re.I) or find_date(t["t"])) \
                    and not re.search(r"statement|income|loss|profit|financial\s+position|cash\s+flows?|comprehensive|consolidated|قائمه|قائمة", t["t"], re.I)
                if (inside and not wide) or single:
                    own.append(t["t"])      # text printed over this column only (year / date / currency)
                elif inside or spans:
                    span.append(t["t"])     # group headings spanning several columns ("Six months ended 30 June")
        c["own"] = " ".join(own)
        c["span"] = " ".join(span)
        c["heading"] = (c["span"] + " | " + c["own"]).strip(" |")
    scale, cur = scale_currency(head + " " + " ".join(" ".join(t["t"] for t in l) for l in header_lines) + " " + " ".join(t["t"] for t in toks[:80]))
    tm = months_in(title)
    tmd = month_day(re.split(r"ended|ending|in", title, 1)[-1]) if re.search(r"ended|ending", title, re.I) else None
    tdate = find_date(title)
    for c in columns:
        h = c["heading"]
        own = ocr_digits(c["own"])
        # the column's own text decides the year; spanning headings only supply period length and day/month
        d = find_date(own)
        y = re.findall(r"(?<!\d)(20\d\d)(?!\d)", own)
        if not d and not y:
            sy = re.findall(r"(?<!\d)(20\d\d)(?!\d)", ocr_digits(c["span"]))
            if len(set(sy)) == 1 and not re.search(re.escape(sy[0]), title):
                y = sy  # one unambiguous year in a heading that is not the page title
            elif find_date(c["span"]) and find_date(c["span"]) != tdate:
                d = find_date(c["span"])
        months = months_in(h) or (12 if kind != "balance" and tm == 12 else None)
        if kind != "balance" and months is None:
            months = tm
        c["months_basis"] = "column heading" if months_in(h) else "statement title" if months else None
        if d:
            pe = d
        elif y and (tmd or tdate):
            mo, dd = tmd if tmd else (int(tdate[5:7]), int(tdate[8:10]))
            hmd = month_day(h)
            if hmd:
                mo, dd = hmd
            try:
                pe = date(int(y[-1]), mo, dd).isoformat()
            except ValueError:
                pe = None
        else:
            pe = None
        if kind != "balance" and pe and months is None and re.search(r"\bperiod\b|interim|الفترة", title, re.I):
            # cumulative interim statements run from the start of the financial year
            fm = (int(pe[5:7]) - fye) % 12
            if fm:
                months = fm
                c["months_basis"] = f"inferred: interim period from financial year start (year-end month {fye}) to {pe}"
        c["period_end"] = pe
        c["months"] = months if kind != "balance" else None
        c["verified"] = bool(pe and (kind == "balance" or months))
        c["why"] = None if c["verified"] else ("no year/date in the column heading" if not pe else "period length not stated in heading or title")
    # a group heading ('Nine-month period ended 30 September' over 2026 | 2025) may sit over the first column of its
    # group only: the next column with no length of its own, a different year and the title's fallback length belongs
    # to the same group
    if kind != "balance":
        for k in range(1, len(columns)):
            c, left = columns[k], columns[k - 1]
            if c.get("months_basis") != "column heading" and left.get("months_basis") == "column heading" and c.get("period_end") \
                    and left.get("period_end") and c["period_end"][:4] != left["period_end"][:4] and c.get("months") != left.get("months"):
                c["months"] = left["months"]
                c["months_basis"] = "group heading over the previous column"
                c["verified"] = bool(c["period_end"] and c["months"])
    # rows
    rows = []
    pending_label = []
    col_lo = min(c["lo"] for c in columns)
    col_hi = max(c["hi"] for c in columns)
    for ln in lines[first_data:] if first_data is not None else []:
        ln = sorted(ln, key=lambda t: t["x0"])
        vals = {}
        label_toks = []
        label_xs = []
        for t in ln:
            cx = t["x1"]
            in_cols = col_lo - 2 * unit <= cx <= col_hi
            if (AMOUNT.match(t["t"]) or DASH.match(t["t"])) and in_cols and not YEAR.match(t["t"]):
                k = min(range(len(columns)), key=lambda i: abs(columns[i]["right"] - t["x1"]))
                if abs(columns[k]["right"] - t["x1"]) <= 16 * unit or columns[k]["lo"] <= t["x0"] <= columns[k]["hi"]:
                    if DASH.match(t["t"]):
                        vals[k] = (0.0, t["t"])
                    else:
                        v = parse_amount(t["t"])
                        if v is not None and len(re.sub(r"\D", "", t["t"])) >= 1:
                            vals[k] = (v, t["t"])
                    continue
            if t["x1"] < col_lo - 2 * unit or t["x0"] > col_hi:
                if NOTE.match(t["t"]) and (t["x0"] > 120 * unit or label_toks):
                    continue  # note reference column
                label_toks.append(t["t"])
                label_xs.append(t["x0"])
        # parenthesis glyphs drawn separately around a number mean a negative amount
        for t in ln:
            if t["t"] in ("(", ")"):
                for k, c in enumerate(columns):
                    if k in vals and c["lo"] - 10 * unit <= (t["x0"] + t["x1"]) / 2 <= c["hi"] + 4 * unit and vals[k][0] > 0:
                        vals[k] = (-vals[k][0], vals[k][1] + " ()")
        if label_toks and sum(1 for w in label_toks if has_ar(w)) > len(label_toks) / 2:
            label_toks = [w for _, w in sorted(zip(label_xs, label_toks), key=lambda z: -z[0])]
        label = " ".join(label_toks).strip(" :-")
        # bare one/two-digit integers in value columns are note numbers or stray labels; '40.3' or '(57.2)' in a
        # '$ millions' statement are real amounts and must be kept
        small_only = vals and all(abs(v[0]) < 100 and re.fullmatch(r"\(?\d{1,2}\)?", v[1].strip()) for v in vals.values())
        if not vals or (small_only and kind != "income"):
            if label and not re.search(r"\d{3}", label):
                pending_label.append(label)
                if len(pending_label) > 2:
                    pending_label = pending_label[-2:]
            continue
        if pending_label and (not label or label[:1].islower() or not label_toks):
            label = (" ".join(pending_label) + " " + label).strip()
        elif pending_label and pending_label[-1] and pending_label[-1][-1:] not in (":",) and label and label[:1].islower():
            label = pending_label[-1] + " " + label
        pending_label = []
        if not label:
            label = "(unlabelled row)"
        rows.append({"label": re.sub(r"\s+", " ", label), "vals": vals, "y": ln[0]["y"], "ny": ln[0]["y"] / max(page["h"], 1)})
    return {"kind": kind, "page": page["page"], "ocr": page["ocr"], "w": W, "columns": columns, "rows": rows, "scale": scale, "currency": cur, "title": title[:300]}


def _old_map_rows(st):
    used = set()
    for r in st["rows"]:
        lab = re.sub(r"^[\-–•\s]+", "", r["label"]).strip()
        lab_clean = re.sub(r"\s*\(?note\s*\d+\)?", "", lab, flags=re.I)
        lab_clean = re.sub(r"\s*[\(\[][^\)\]]*\d[^\)\]]*[\)\]]?", " ", lab_clean)   # note references such as (63, 29)
        lab_clean = re.sub(r"(\s+\S*\d\S*)+\s*$", "", lab_clean).strip(" -:•")
        r["metric"] = None
        for m, rx in MAP[st["kind"]]:
            if m in used and m not in ("npOwners",):
                continue
            if rx.search(lab_clean):
                if m == "npOwners" and m in used:
                    break
                r["metric"] = m
                used.add(m)
                break
    return st


def validate(st):
    """Check statement relationships per column; return {col: (ok|None, message)}."""
    out = {}
    for k, c in enumerate(st["columns"]):
        get = lambda m: next((r["vals"][k][0] for r in st["rows"] if r.get("metric") == m and k in r["vals"]), None)
        msgs = []
        ok = None
        if st["kind"] == "balance":
            a, l, e, le = get("assets"), get("liabilities"), get("equity"), get("totalLiabEquity")
            if a is not None and l is not None and e is not None:
                good = abs(a - (l + e)) <= max(abs(a) * 0.005, 2)
                ok = good
                msgs.append(f"assets {a:,.0f} {'=' if good else '≠'} liabilities {l:,.0f} + equity {e:,.0f}")
            elif a is not None and le is not None:
                good = abs(a - le) <= max(abs(a) * 0.005, 2)
                ok = good
                msgs.append(f"total assets {a:,.0f} {'=' if good else '≠'} total equity and liabilities {le:,.0f}")
                if good and e is not None and l is None:
                    st.setdefault("derived", {})[k] = {"liabilities": le - e}
        elif st["kind"] == "income":
            rv, cs, gp = get("revenue"), get("costOfSales"), get("grossProfit")
            if rv is not None and gp is not None:
                # subtotal check: revenue less every line printed between revenue and gross profit
                ri = next(i for i, r in enumerate(st["rows"]) if r.get("metric") == "revenue")
                gi = next(i for i, r in enumerate(st["rows"]) if r.get("metric") == "grossProfit")
                between = [r["vals"][k][0] for r in st["rows"][ri + 1:gi] if k in r["vals"]] if gi > ri else []
                if between:
                    calc = rv - sum(abs(v) for v in between)
                    good = abs(gp - calc) <= max(abs(rv) * 0.005, 2)
                    ok = good
                    msgs.append(f"gross profit {gp:,.0f} {'=' if good else '≠'} revenue {rv:,.0f} − {len(between)} cost line{'s' if len(between) > 1 else ''} {sum(abs(v) for v in between):,.0f}")
            np_, owners, nci = get("netProfit"), get("npOwners"), get("nci")
            if np_ is not None and owners is not None and nci is not None:
                good = abs(np_ - (owners + nci)) <= max(abs(np_) * 0.005, 2)
                ok = good if ok is None else (ok and good)
                msgs.append(f"net profit {np_:,.0f} {'=' if good else '≠'} owners {owners:,.0f} + NCI {nci:,.0f}")
        elif st["kind"] == "cashflow":
            cfo = get("cfo")
            ok = True if cfo is not None else None
            msgs.append("operating cash flow line found" if cfo is not None else "operating cash flow line not identified")
        out[k] = (ok, "; ".join(msgs))
    return out


def find_statements(pages, fye=12):
    found = {}
    for pg in pages:
        kind, head = statement_type(pg)
        if not kind:
            continue
        st = parse_page(pg, kind, head, fye)
        if not st or not st["rows"]:
            continue
        map_rows(st)
        prev = found.get(kind)
        # first primary page wins; a continuation page of the same statement is appended
        if prev is None:
            found[kind] = [st]
        elif pg["page"] == prev[-1]["page"] + 1 and re.search(r"continued|تابع", head, re.I):
            prev.append(st)
    return found


def identity_check(pages, names):
    """Does the document name the issuer? names: list of English/Arabic names."""
    from .extract import name_score
    text_lines = []
    for pg in pages[:4]:
        for ln in group_lines(pg["tokens"])[:12]:
            text_lines.append(" ".join(t["t"] for t in sorted(ln, key=lambda t: t["x0"])))
    best = (0.0, None)
    for line in text_lines:
        for n in names:
            if not n:
                continue
            if re.search(r"[؀-ۿ]", n):
                s = 1.0 if ar_norm(n.replace("ش.م.م", "").strip()) in ar_norm(line) else 0.0
            else:
                # containment: share of the issuer's distinctive name tokens printed on the line
                from .extract import norm_name
                nt = set(norm_name(n))
                lt = set(norm_name(re.sub(r"\(.*?\)|s\.a\.e\.?|“|”|\"", " ", line, flags=re.I)))
                s = len(nt & lt) / len(nt) if len(nt) >= 2 else (1.0 if nt and nt <= lt else 0.0)
                if s < 0.75 and nt:
                    # spacing differences: "Ibnsina" vs "Ibn Sina"
                    joined_line = "".join(norm_name(re.sub(r"\(.*?\)|s\.a\.e\.?", " ", line, flags=re.I)))
                    if all(tok in joined_line for tok in nt):
                        s = 1.0
            if s > best[0]:
                best = (s, line[:140])
    return best


def extract_document(path, doc_hash, names, log=lambda m: None, max_ocr=18, fye=12, lang="en-US", ensemble_passes=(2.2, 3.0, 4.0)):
    """Find and parse the primary statements of one PDF. OCR is used only for pages without text."""
    pages = text_pages(path)
    n = len(pages)
    text_pages_n = sum(1 for p in pages if p["chars"] > 60)
    log(f"Read {n} pages; {text_pages_n} have a text layer")
    found = find_statements([p for p in pages if p["chars"] > 60], fye)
    ident_pages = [p for p in pages if p["chars"] > 60][:4]
    ocr_new = ocr_cached = 0
    want = {"income", "balance", "cashflow"} - set(found)
    if want:
        scanned = [p["page"] for p in pages if p["chars"] <= 60]
        # statements sit right after the auditor's report: look at scanned pages near the front first
        cand = [p for p in scanned if p <= 30][:max_ocr]
        if cand:
            log(f"{len(want)} statement(s) not in the text layer ({', '.join(sorted(want))}); OCR of up to {len(cand)} scanned page(s)")
        got_pages = []
        for i in range(0, len(cand), 4):
            batch = cand[i:i + 4]
            op, fresh = ocr_pages(path, batch, doc_hash, lang)
            ocr_new += fresh
            ocr_cached += len(batch) - fresh
            got_pages += op
            more = find_statements(op, fye)
            for k, v in more.items():
                if k in want and k not in found:
                    found[k] = v
            if not ident_pages:
                ident_pages = op[:3]
            log(f"OCR pages {batch[0]}-{batch[-1]}: {'read ' + str(fresh) + ' new' if fresh else 'reused cached result'}; statements found so far: {', '.join(sorted(found)) or 'none'}")
            if not ({"income", "balance", "cashflow"} - set(found)):
                break
    # scanned statement pages: read again at other resolutions and merge cell by cell
    ens_new = 0
    for kind, sts in found.items():
        for i, st in enumerate(sts):
            if st["ocr"] and ensemble_passes:
                merged, fresh = ensemble(path, doc_hash, st, kind, fye, lang, ensemble_passes)
                ens_new += fresh
                sts[i] = merged
                log(f"{kind} page {st['page']}: {merged['passes']} OCR passes merged ({fresh} new)")
    ident = identity_check(ident_pages, names)
    # a statement page that prints no units (often a scanned page) takes the units the document's other statements state,
    # but only when those all agree
    stated = {(st["scale"], st["currency"]) for sts in found.values() for st in sts if st["scale"] != 1 or st["currency"]}
    if len(stated) == 1:
        sc, cu = next(iter(stated))
        for sts in found.values():
            for st in sts:
                if st["scale"] == 1 and not st["currency"]:
                    st["scale"], st["currency"] = sc, cu
                    st["units_note"] = "units taken from the document's other statements (not printed on this page)"
    return {"pages": n, "text_pages": text_pages_n, "found": found, "ocr_new": ocr_new + ens_new, "ocr_cached": ocr_cached, "identity": ident, "ident_pages": ident_pages}


def ocr_rendered(path, page, doc_hash, lang, scale):
    """OCR of a page rendered here (grayscale, auto-contrast) at a given scale; cached."""
    ck = f"{doc_hash}:{lang}:s{scale}"
    r = db.row("SELECT words FROM ocr_cache WHERE doc_hash=? AND page=?", (ck, page))
    fresh = 0
    if r:
        pg = json.loads(r["words"])
    else:
        import tempfile
        import pypdfium2 as pdfium
        from PIL import ImageOps
        img = pdfium.PdfDocument(path)[page - 1].render(scale=scale, grayscale=True).to_pil().convert("L")
        img = ImageOps.autocontrast(img, cutoff=1)
        fd, fn = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        img.save(fn)
        try:
            ps = os.path.join(ROOT, "app", "ocr_words.ps1")
            out = _ocr_run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps, fn, str(page), lang],
                                 capture_output=True, timeout=300, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            txt = out.stdout.decode("utf-8", errors="replace").strip()
            pg = json.loads(txt[txt.find("{"):])["pages"][0]
        finally:
            try:
                os.unlink(fn)
            except OSError:
                pass
        con = db.conn()
        with db.write_lock():
            con.execute("INSERT OR REPLACE INTO ocr_cache(doc_hash,page,words,created_at) VALUES(?,?,?,?)", (ck, page, json.dumps(pg), now_iso()))
            con.commit()
        fresh = 1
    words = pg["words"] if isinstance(pg["words"], list) else [pg["words"]]
    toks = [{"x0": w["x"], "x1": w["x"] + w["w"], "y": w["y"] + w["h"] / 2, "h": w["h"], "t": digits(w["t"])} for w in words if w.get("t")]
    return {"page": page, "w": pg["width"], "h": pg["height"], "tokens": merge_ocr(toks), "chars": sum(len(t["t"]) for t in toks), "ocr": True}, fresh


def _rowkey(label):
    return re.sub(r"[^a-z\u0600-\u06ff]", "", ar_norm(label.lower()))[:36]


def ensemble(path, doc_hash, base, kind, fye, lang, scales):
    """Merge several OCR readings of one statement page. A cell's value is the reading most passes agree on;
    disagreeing readings are kept as alternatives that statement identities may select."""
    from collections import Counter
    from .stmt_rules import assess as _assess, map_rows as _map
    variants, fresh = [], 0
    for sc in scales:
        try:
            pg, f = ocr_rendered(path, base["page"], doc_hash, lang, sc)
        except Exception:
            continue
        fresh += f
        k2, head = statement_type(pg)
        st = parse_page(pg, kind, head or base["title"], fye) if pg["tokens"] else None
        if st and st["rows"]:
            _map(st)
            variants.append(st)
    allst = [base] + variants
    # adopt a verified column period from any pass when the base column could not be verified
    for st in variants:
        if len(st["columns"]) == len(base["columns"]):
            for bc, vc in zip(base["columns"], st["columns"]):
                if not bc["verified"] and vc["verified"]:
                    bc.update({k: vc[k] for k in ("period_end", "months", "verified", "why", "own", "span", "heading", "months_basis") if k in vc})
    # column mapping per pass: by period when verified, else by position
    def colmap(st):
        """Map a pass's columns onto the base columns by horizontal position on the page (a pass may miss a whole column)."""
        m = {}
        bw, sw = base.get("w") or 1, st.get("w") or 1
        for j, c in enumerate(st["columns"]):
            fx = c["right"] / sw
            k = min(range(len(base["columns"])), key=lambda k: abs(base["columns"][k]["right"] / bw - fx))
            if abs(base["columns"][k]["right"] / bw - fx) < 0.03:
                m[j] = k
        return m
    import difflib
    rows = []   # merged rows: aligned by vertical position on the page, then by label similarity

    def find_row(r):
        best, bscore = None, 0.0
        for m in rows:
            dy = abs(m["ny"] - r.get("ny", 0))
            if dy > 0.008:
                continue
            sim = difflib.SequenceMatcher(None, _rowkey(m["label"]), _rowkey(r["label"])).ratio()
            if r["label"] in ("(unlabelled row)", "") or m["label"] in ("(unlabelled row)", ""):
                sim = max(sim, 0.6)
            score = sim - dy * 20
            if sim >= 0.5 and score > bscore:
                best, bscore = m, score
        return best
    for pi, st in enumerate(allst):
        cm = colmap(st)
        for r in st["rows"]:
            m = find_row(r)
            if m is None:
                m = {"label": r["label"], "metric": r.get("metric"), "ny": r.get("ny", 0), "cand": {}, "labels": [r["label"]]}
                rows.append(m)
            else:
                m["labels"].append(r["label"])
                if r.get("metric") and not m["metric"]:
                    m["metric"], m["label"] = r["metric"], r["label"]
            for j, (v, raw) in r["vals"].items():
                if j in cm:
                    m["cand"].setdefault(cm[j], []).append((v, raw, pi))
    order = list(range(len(rows)))
    merged_rows = []
    for r in sorted(rows, key=lambda r: r["ny"]):
        vals, agree, alts = {}, {}, {}
        for k, cands in r["cand"].items():
            cnt = Counter(round(v, 2) for v, _, _ in cands)
            best, n = cnt.most_common(1)[0]
            raw = next(raw for v, raw, _ in cands if round(v, 2) == best)
            vals[k] = (best, raw)
            agree[k] = n
            others = [v for v in cnt if v != best]
            if others:
                alts[k] = others
        if vals:
            merged_rows.append({"label": r["label"], "metric": r["metric"], "vals": vals, "agree": agree, "alts": alts, "ny": r["ny"], "y": r["ny"], "labels": r["labels"]})
    out = dict(base)
    out["rows"] = merged_rows
    out["passes"] = len(allst)
    _map(out)
    # let statement identities choose among disagreeing readings
    for _ in range(2):
        q = _assess(out)
        changed = False
        for k in range(len(out["columns"])):
            for name, ok, members, msg in q[k]["ids"]:
                if ok:
                    continue
                for i in members:
                    r = out["rows"][i]
                    for alt in r.get("alts", {}).get(k, []):
                        keep = r["vals"][k]
                        r["vals"][k] = (alt, f"{alt:,.0f}")
                        if any(n2 == name and ok2 for n2, ok2, _, _ in _assess(out)[k]["ids"]):
                            r.setdefault("chosen_by_identity", {})[k] = name
                            changed = True
                            break
                        r["vals"][k] = keep
        if not changed:
            break
    return out, fresh


def _old_assess(st):
    """Per column: relationship check result plus values that look broken (flagged, never accepted)."""
    val = validate(st)
    out = {}
    for k, c in enumerate(st["columns"]):
        ok, msg = val[k]
        bad = {}
        mags = sorted(abs(r["vals"][k][0]) for r in st["rows"] if k in r["vals"] and r["vals"][k][0])
        med = mags[len(mags) // 2] if mags else 0
        for i, r in enumerate(st["rows"]):
            if k not in r["vals"] or r.get("metric") == "eps":
                continue
            v, raw = r["vals"][k]
            digits = re.sub(r"\D", "", raw)
            if v and med >= 1e6 and len(digits) <= 3 and not re.search(r"\d[ ,.]\d{3}", raw):
                bad[i] = f"'{raw}' looks like a fragment of a larger number (column median {med:,.0f})"
        if st["kind"] == "balance":
            g = {r.get("metric"): (i, r["vals"][k][0]) for i, r in enumerate(st["rows"]) if r.get("metric") and k in r["vals"]}
            for parts, tot in ((("currentAssets", "nonCurrentAssets"), "assets"), (("currentLiab", "nonCurrentLiab"), "liabilities")):
                if all(p in g for p in parts) and tot in g:
                    s_ = g[parts[0]][1] + g[parts[1]][1]
                    if abs(s_ - g[tot][1]) > max(abs(g[tot][1]) * 0.005, 2):
                        for p in parts:
                            bad[g[p][0]] = f"{parts[0]} + {parts[1]} = {s_:,.0f} does not equal {tot} {g[tot][1]:,.0f}"
                    else:
                        msg = (msg + "; " if msg else "") + f"{parts[0]} + {parts[1]} = {tot}"
        out[k] = {"ok": ok, "msg": msg, "bad": bad}
    return out
