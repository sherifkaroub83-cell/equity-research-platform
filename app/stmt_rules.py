"""Line mapping and statement identities (shared by text and OCR extraction).

EXTRACTOR_VERSION is stored on every processed filing; when it increases, filings whose statements
were incomplete or awaiting review are reprocessed from the saved PDF and cached OCR.
"""
import re

from .textnorm import ar_norm

EXTRACTOR_VERSION = 9   # 9: hyphenated period lengths (Three-month), group headings spanning two columns; 8: OCR unit lines (AED'OOO), AED/SAR thousands, owners of the bank/group mapped; 7: small decimal amounts in value columns recognised (quarterly $-millions statements); 6: a wide period heading over a single column is that column's own heading; "December 2025" no longer read as 20 December; 5: units such as "$ millions" / "USD '000", decimal amounts below 100 kept (not taken for note numbers), tolerance follows printed precision, units inherited across a document; 4: OCR values need an identity or another document (pass agreement alone no longer accepted); 1: first discovery release; 2: period-length fixes; 3: identities, OCR ensemble, Arabic, CFO after tax, capex parts

A = r"(إجمالي|اجمالي|مجموع|جملة)"
MAP_SRC = {
    "income": [
        ("costOfSales", r"^(less:?\s*)?cost\s+of\s+(sales|revenues?|goods\s+sold|operations?|obtaining\s+revenues?|services|activity)|^(تكلفة|تكاليف)\s+(المبيعات|الإيرادات|الايرادات|الحصول|النشاط)"),
        ("revenue", r"^(net\s+)?(sales|revenues?|operating\s+revenues?|turnover|total\s+revenues?|revenues?\s+from\s+(sales|contracts|operations).*)$|^(صافي\s+)?(المبيعات|الإيرادات|الايرادات|إيرادات\s+النشاط|ايرادات\s+النشاط)$"),
        ("grossProfit", r"^gross\s+(operating\s+)?(profit|margin)|^(مجمل|إجمالي|اجمالي)\s+(الربح|ربح|أرباح|الأرباح)"),
        ("opProfit", r"^(results\s+from|profit\s+from|income\s+from)\s+operat|^operating\s+(profit|income)|^profit\s+from\s+operations|^(أرباح|ارباح|ربح|نتائج)\s+(التشغيل|النشاط)"),
        ("financeCost", r"^(net\s+)?finance\s+(costs?|expenses?|charges)|^interest\s+expense|^(تكاليف|مصروفات|أعباء|اعباء)\s+(تمويلية|التمويل)"),
        ("pbt", r"^(net\s+)?(profits?|income|earnings)\s+(\(loss\)\s+)?(for\s+the\s+(year|period)\s+)?before\s+(income\s+)?tax|^(صافي\s+)?(الربح|الأرباح|الارباح|ربح|أرباح)\s+(العام|الفترة|السنة)?\s*قبل\s+(الضرائب|ضريبة|الضريبة)"),
        ("tax", r"^(income\s+)?tax(es)?(\s+expense)?$|^income\s+tax|^current\s+(income\s+)?tax$|^(ضرائب|ضريبة)\s+الدخل"),
        ("netProfit", r"^(net\s+)?(profit|income|earnings)\s+(\(loss\)\s+)?for\s+the\s+(year|period)(?!.*after\s+.*(non[-\s]?controlling|minority))|^net\s+profit$|^صافي\s+(ربح|أرباح|ارباح|الربح)\s+(العام|الفترة|السنة)(?!.*الحقوق)"),
        ("npOwners", r"^net\s+(profit|income)\s+.*after\s+.*(non[-\s]?controlling|minority)|^(owners|shareholders|equity\s+holders|holders)\s+of\s+the\s+(parent|company|holding|bank|group)|^(the\s+)?(parent|company)'?s?\s+(shareholders|owners)|attributable\s+to\s+(the\s+)?(owners|shareholders|equity\s+holders)\s+of\s+the|^(مساهمي|مساهمى|ملاك|حملة\s+أسهم)\s+(الشركة|الشركه)|^حقوق\s+ملكية\s+الشركة\s+الأم|^نصيب\s+(مساهمي|ملاك)\s+الشركة"),
        ("nci", r"^non[-\s]?controlling\s+(interests?|equities)|^minority|^(الحقوق|حقوق)\s+(غير\s+المسيطرة|الأقلية|الاقلية)|^نصيب\s+(الحقوق\s+غير\s+المسيطرة|الأقلية)"),
        ("eps", r"earnings\s+per\s+share|نصيب\s+السهم|ربحية\s+السهم"),
    ],
    "balance": [
        ("totalLiabEquity", r"^total\s+(liabilities\s+and\s+(shareholders.?\s+)?equity|equity\s+and\s+liabilities|shareholders.?\s+equity\s+and\s+liabilities)|^" + A + r"\s+(حقوق\s+الملكية\s+والالتزامات|الالتزامات\s+وحقوق\s+الملكية|حقوق\s+المساهمين\s+والالتزامات)"),
        ("currentAssets", r"^total\s+current\s+assets|^current\s+assets$|^" + A + r"\s+الأصول\s+المتداولة|^" + A + r"\s+الاصول\s+المتداولة"),
        ("nonCurrentAssets", r"^total\s+non[-\s]?current\s+assets|^non[-\s]?current\s+assets$|^" + A + r"\s+(الأصول|الاصول)\s+غير\s+المتداولة"),
        ("assets", r"^total\s+assets$|^total\s+assets\b(?!.*(current|equity))|^" + A + r"\s+(الأصول|الاصول)$"),
        ("currentLiab", r"^total\s+current\s+liabilities|^current\s+liabilities$|^" + A + r"\s+الالتزامات\s+المتداولة"),
        ("nonCurrentLiab", r"^total\s+non[-\s]?current\s+liabilities|^non[-\s]?current\s+liabilities$|^" + A + r"\s+الالتزامات\s+غير\s+المتداولة"),
        ("liabilities", r"^total\s+liabilities$|^" + A + r"\s+الالتزامات$"),
        ("equityOwners", r"^(total\s+)?equity\s+attributable\s+to\s+(the\s+)?(company.?s\s+|bank.?s\s+|group.?s\s+)?(owners|shareholders|equity\s+holders)|^equity\s+attributable\s+to\s+the\s+company.?s\s+owners|^net\s+controlling\s+equit|^total\s+equity\s+attributable|^حقوق\s+الملكية\s+(الخاصة\s+ب|العائدة\s+ل)(مساهمي|ملاك)"),
        ("nciBS", r"^non[-\s]?controlling\s+(interests?|equities)$|^minority\s+interests?$|^(الحقوق|حقوق)\s+(غير\s+المسيطرة|الأقلية)$"),
        ("equity", r"^total\s+(shareholders.?\s+|owners.?\s+)?equity$|^total\s+equity\b(?!\s+and)|^" + A + r"\s+حقوق\s+(الملكية|المساهمين)$"),
        ("cash", r"^cash\s+(and|&)\s+(cash\s+equivalents|bank\s+balances|at\s+banks)|^cash\s+at\s+banks|^(النقدية|النقد)\s+(وما\s+في\s+حكمها|بالصندوق)"),
    ],
    "cashflow": [
        ("cfo", r"(net\s+)?cash\s+(flows?\s+)?(generated|provided|from|used|\(used)\s*(from|in|by)?\s*(\(used\s+in\)\s*)?operating\s+activities|operating\s+activities\s*$|صافي\s+(التدفقات\s+النقدية|النقدية).*(التشغيل|أنشطة\s+التشغيل|الأنشطة\s+التشغيلية)"),
        ("taxPaid", r"^(income\s+)?tax(es)?\s+paid|^(ضرائب|ضريبة)\s+(الدخل\s+)?(المسددة|المدفوعة)"),
        ("capex", r"^(payments?\s+(for|to\s+(acquire|purchase))|purchases?\s+of|acquisitions?\s+of|additions\s+to|paid\s+for|investments?\s+in)\s+(the\s+)?(property|fixed\s+assets|plant|ppe|projects\s+(under\s+construction|in\s+progress)|capital\s+work)|^payments?\s+(for|to)\s+(purchase\s+)?(fixed\s+assets|projects\s+in\s+progress)|^capital\s+expenditure|^(مدفوعات|المدفوع|متحصلات)\s+(لشراء|لاقتناء|عن\s+شراء|لاقتناء)\s+(أصول|الأصول|اصول)\s+(ثابتة|الثابتة)|^مدفوعات\s+(مشروعات|مشاريع)\s+تحت\s+التنفيذ"),
        ("cfi", r"(net\s+)?cash\s+(flows?\s+)?(generated|provided|from|used|\(used)\s*(from|in|by)?\s*(\(used\s+in\)\s*)?investing\s+activities|investing\s+activities\s*$|صافي\s+(التدفقات\s+النقدية|النقدية).*(الاستثمار|أنشطة\s+الاستثمار)"),
        ("cff", r"(net\s+)?cash\s+(flows?\s+)?(generated|provided|from|used|\(used)\s*(from|in|by)?\s*(\(used\s+in\)\s*)?financing\s+activities|financing\s+activities\s*$|صافي\s+(التدفقات\s+النقدية|النقدية).*(التمويل|أنشطة\s+التمويل)"),
        ("netChange", r"^(net\s+)?(change|increase|decrease|\(decrease\)|increase\s*/?\s*\(decrease\))\s+in\s+cash|^changed?\s+in\s+cash|^صافي\s+(التغير|الزيادة|النقص).*النقدية"),
        ("openingCash", r"^cash\s+(&|and)\s+cash\s+equivalents\s+(at\s+(the\s+)?beginning|at\s+1\s+january|-\s*beginning|beginning)|^(النقدية|النقد).*(أول|بداية)"),
        ("closingCash", r"^cash\s+(&|and)\s+cash\s+equivalents\s+(at\s+(the\s+)?end|at\s+3[01]|-\s*end|end)|^(النقدية|النقد).*(آخر|نهاية)"),
    ],
}
MAP = {k: [(m, re.compile(ar_norm(rx), re.I)) for m, rx in v] for k, v in MAP_SRC.items()}
MULTI = {"capex"}   # metrics that may be printed on several lines (summed -> calculated figure)


def clean_label(lab):
    lab = re.sub(r"^[\-–•\s]+", "", lab).strip()
    lab = re.sub(r"\s*\(?note\s*\d+\)?", "", lab, flags=re.I)
    lab = re.sub(r"\s*[\(\[][^\)\]]*\d[^\)\]]*[\)\]]?", " ", lab)
    lab = re.sub(r"(\s+\S*\d\S*)+\s*$", "", lab)
    return ar_norm(lab).strip(" -:•")


CANON = {
    "balance": {"total assets": "assets", "total current assets": "currentAssets", "total non-current assets": "nonCurrentAssets", "current assets": "currentAssets",
                "non-current assets": "nonCurrentAssets", "total liabilities": "liabilities", "total current liabilities": "currentLiab", "current liabilities": "currentLiab",
                "total non-current liabilities": "nonCurrentLiab", "non-current liabilities": "nonCurrentLiab", "total equity": "equity", "total shareholders equity": "equity",
                "total equity and liabilities": "totalLiabEquity", "total liabilities and equity": "totalLiabEquity", "non-controlling interests": "nciBS",
                "total equity attributable to owners of the company": "equityOwners", "cash and cash equivalents": "cash"},
    "income": {"gross profit": "grossProfit", "net sales": "revenue", "revenue": "revenue", "revenues": "revenue", "cost of sales": "costOfSales",
               "results from operating activities": "opProfit", "operating profit": "opProfit", "non-controlling interests": "nci", "owners of the company": "npOwners"},
    "cashflow": {"net cash flows from operating activities": "cfo", "net cash flows used in investing activities": "cfi", "net cash flows from investing activities": "cfi",
                 "net cash flows from financing activities": "cff", "income tax paid": "taxPaid"},
}


def map_rows(st):
    import difflib
    used = set()
    for r in st["rows"]:
        lab = clean_label(r["label"])
        r["metric"] = None
        for m, rx in MAP[st["kind"]]:
            if m in used and m not in MULTI:
                continue
            if rx.search(lab):
                r["metric"] = m
                used.add(m)
                break
        if r["metric"] is None and st.get("ocr"):
            # OCR misspellings ("Total nssets"): accept a close match to a standard label; the value must still pass an identity
            low = re.sub(r"[^a-z\- ]", "", lab.lower()).strip()
            hit = difflib.get_close_matches(low, list(CANON.get(st["kind"], {})), n=1, cutoff=0.84)
            if hit and CANON[st["kind"]][hit[0]] not in used:
                r["metric"] = CANON[st["kind"]][hit[0]]
                r["fuzzy_label"] = hit[0]
                used.add(r["metric"])
    # an operating cash-flow line printed before income tax paid: the unlabelled subtotal below is the real figure
    if st["kind"] == "cashflow":
        rows = st["rows"]
        for i, r in enumerate(rows):
            if r.get("metric") == "cfo" and i + 2 < len(rows) and rows[i + 1].get("metric") == "taxPaid":
                nxt = rows[i + 2]
                if (nxt["label"] in ("(unlabelled row)", "") or not re.search(r"[A-Za-z؀-ۿ]{3}", nxt["label"])):
                    ok = all(k in nxt["vals"] and k in rows[i + 1]["vals"] and abs(r["vals"][k][0] + rows[i + 1]["vals"][k][0] - nxt["vals"][k][0]) <= max(abs(nxt["vals"][k][0]) * 0.005, 2)
                             for k in r["vals"])
                    if ok:
                        r["metric"] = "cfoBeforeTax"
                        nxt["metric"] = "cfo"
                        nxt["label"] = f"{r['label']} after income tax paid (unlabelled subtotal)"
                        st.setdefault("notes", []).append("operating cash flow taken after income tax paid: the printed line precedes tax paid")
    return st


def _get(st, k, m):
    return next(((i, r["vals"][k][0]) for i, r in enumerate(st["rows"]) if r.get("metric") == m and k in r["vals"]), None)


def _near(a, b, base, unit=1):
    # printed statements add up exactly: allow rounding of a few units of the last printed digit
    # (3 for whole pounds, 0.3 for '$ millions' printed with one decimal)
    return abs(a - b) <= 3 * unit + abs(base) * 1e-9


def _decimals(st, k):
    """Decimal places printed in column k (0 for '1,234,567', 1 for '4,782.2'); OCR may drop a trailing '.0', so the maximum is used."""
    d = 0
    for r in st["rows"]:
        if k in r["vals"] and r.get("metric") != "eps":
            m = re.search(r"\.(\d{1,2})\)?$", r["vals"][k][1].strip())
            if m and not re.search(r"\d\.\d{3}(\D|$)", r["vals"][k][1]):
                d = max(d, len(m.group(1)))
    return d


def identities(st, k):
    """Yield (name, passed, member_row_indices, message) for every identity whose lines are present in column k."""
    g = {m: _get(st, k, m) for m in ("assets", "currentAssets", "nonCurrentAssets", "liabilities", "currentLiab", "nonCurrentLiab", "equity",
                                      "equityOwners", "nciBS", "totalLiabEquity", "revenue", "grossProfit", "opProfit", "pbt", "netProfit",
                                      "npOwners", "nci", "cfo", "cfi", "cff", "netChange", "openingCash", "closingCash", "costOfSales")}
    out = []
    dec = _decimals(st, k)
    unit = 10 ** -dec
    f = lambda v: f"{v:,.{dec}f}"

    def chk(name, total, parts, absvals=True):
        if total is None or any(p is None for p in parts):
            return
        tv = abs(total[1]) if absvals else total[1]
        sv = sum(abs(p[1]) if absvals else p[1] for p in parts)
        ok = _near(tv, sv, tv, unit)
        out.append((name, ok, [total[0]] + [p[0] for p in parts], f"{name}: {f(tv)} {'=' if ok else '≠'} {f(sv)}"))

    if st["kind"] == "balance":
        chk("assets = current + non-current", g["assets"], [g["currentAssets"], g["nonCurrentAssets"]])
        chk("liabilities = current + non-current", g["liabilities"], [g["currentLiab"], g["nonCurrentLiab"]])
        chk("total equity and liabilities = liabilities + equity", g["totalLiabEquity"], [g["liabilities"], g["equity"]])
        if g["assets"] and g["totalLiabEquity"]:
            ok = _near(abs(g["assets"][1]), abs(g["totalLiabEquity"][1]), g["assets"][1], unit)
            out.append(("assets = equity and liabilities", ok, [g["assets"][0], g["totalLiabEquity"][0]], f"assets {f(g['assets'][1])} {'=' if ok else '≠'} equity and liabilities {f(g['totalLiabEquity'][1])}"))
        chk("equity = owners' equity + non-controlling", g["equity"], [g["equityOwners"], g["nciBS"]])
        if g["liabilities"] is None:
            chk("equity and liabilities = current + non-current liabilities + equity", g["totalLiabEquity"], [g["currentLiab"], g["nonCurrentLiab"], g["equity"]])
        if g["equity"] is None and g["equityOwners"] and g["nciBS"] and g["liabilities"] and g["totalLiabEquity"]:
            chk("equity and liabilities = liabilities + owners' equity + non-controlling", g["totalLiabEquity"], [g["liabilities"], g["equityOwners"], g["nciBS"]])
    elif st["kind"] == "income":
        rows = st["rows"]
        for top, sub in (("revenue", "grossProfit"), ("grossProfit", "opProfit"), ("pbt", "netProfit")):
            if g[top] and g[sub] and g[sub][0] > g[top][0]:
                between = [(i, rows[i]["vals"][k][0]) for i in range(g[top][0] + 1, g[sub][0]) if k in rows[i]["vals"]
                           and rows[i].get("metric") not in ("eps",) and not re.match(r"^(total|إجمالي|اجمالي)", rows[i]["label"], re.I)]
                if not between:
                    continue
                t = g[top][1]
                signed = t + sum(v for _, v in between)
                deduct = abs(t) - sum(abs(v) for _, v in between)
                ok = _near(signed, g[sub][1], t, unit) or _near(deduct, abs(g[sub][1]), t, unit)
                out.append((f"{sub} from {top}", ok, [g[top][0], g[sub][0]] + [i for i, _ in between],
                            f"{sub} {f(g[sub][1])} {'=' if ok else '≠'} {top} {f(t)} and {len(between)} line(s) between"))
        if g["netProfit"] and g["npOwners"] and g["nci"]:
            chk("net profit = owners + non-controlling", g["netProfit"], [g["npOwners"], g["nci"]], absvals=False)
    elif st["kind"] == "cashflow":
        chk("change in cash = operating + investing + financing", g["netChange"], [g["cfo"], g["cfi"], g["cff"]], absvals=False)
        if g["openingCash"] and g["netChange"] and g["closingCash"]:
            rows = st["rows"]
            fx = [(i, rows[i]["vals"][k][0]) for i in range(g["netChange"][0] + 1, g["closingCash"][0]) if k in rows[i]["vals"] and i != g["openingCash"][0]]
            calc = g["openingCash"][1] + g["netChange"][1] + sum(v for _, v in fx)
            ok = _near(calc, g["closingCash"][1], g["closingCash"][1], unit)
            out.append(("closing cash = opening + change", ok, [g["openingCash"][0], g["netChange"][0], g["closingCash"][0]] + [i for i, _ in fx],
                        f"closing cash {f(g['closingCash'][1])} {'=' if ok else '≠'} opening + change {f(calc)}"))
    return out


def assess(st):
    """Per column: identities passed/failed, confirmed rows, rows that look broken."""
    out = {}
    for k, c in enumerate(st["columns"]):
        bad = {}
        mags = sorted(abs(r["vals"][k][0]) for r in st["rows"] if k in r["vals"] and r["vals"][k][0])
        med = mags[len(mags) // 2] if mags else 0
        for i, r in enumerate(st["rows"]):
            if k not in r["vals"] or r.get("metric") == "eps":
                continue
            v, raw = r["vals"][k]
            digits = re.sub(r"\D", "", raw)
            if v and med >= 1e6 and len(digits) <= 6 and abs(v) < med / 500 and r.get("metric") in ("assets", "equity", "equityOwners", "liabilities", "totalLiabEquity", "revenue", "cfo", "currentAssets", "nonCurrentAssets", "currentLiab", "nonCurrentLiab"):
                bad[i] = f"'{raw}' is implausibly small for this line (column median {med:,.0f}) - likely a fragment of a larger number"
            elif v and med >= 1e6 and len(digits) <= 3 and not re.search(r"\d[ ,.]\d{3}", raw):
                bad[i] = f"'{raw}' looks like a fragment of a larger number (column median {med:,.0f})"
        ids = identities(st, k)
        confirmed, failed, msgs = set(), set(), []
        for name, ok, members, msg in ids:
            msgs.append(msg + (" ✓" if ok else " ✗"))
            (confirmed if ok else failed).update(members)
        for i in failed - confirmed:
            bad.setdefault(i, "part of a statement identity that does not balance: " + "; ".join(m for n, ok, mem, m in ids if not ok and i in mem))
        ok = None if not ids else (all(x[1] for x in ids) if True else None)
        out[k] = {"ok": ok if ids else None, "msg": "; ".join(msgs), "bad": bad, "confirmed": confirmed - set(bad), "ids": ids}
    return out
