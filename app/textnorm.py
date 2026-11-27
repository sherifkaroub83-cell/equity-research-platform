"""Arabic/English text normalisation shared by extraction and identity checks."""
import re

DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٬٫", "01234567890123456789,.")
# applied after letter folding, so written in folded form
OCR_FIX = [("الريح", "الربح"), ("ريح ", "ربح "), ("الارياح", "الارباح"), ("ارياح", "ارباح"), ("الضرييه", "الضريبه"), ("الغذاليه", "الغذاييه"),
           ("سبتمير", "سبتمبر"), ("سبتمب ", "سبتمبر "), ("اوالخساير", "او الخساير"), ("جهييه", "جهينه"), ("جنبه", "جنيه")]


def digits(s):
    return (s or "").translate(DIGITS)


def ar_norm(s):
    """Fold Arabic letter variants (hamza forms, ta marbuta, alef maqsura), drop diacritics/tatweel, fix common OCR confusions."""
    s = digits(s or "")
    s = re.sub(r"[ً-ْـ]", "", s)
    s = s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    for a, b in OCR_FIX:
        s = s.replace(a, b)
    return s


def has_ar(s):
    return bool(re.search(r"[؀-ۿ]", s or ""))


# consonant skeletons for comparing an Arabic brand with its English spelling (جهينة ~ Juhayna)
AR2LAT = {"ا": "", "ب": "b", "ت": "t", "ث": "th", "ج": "j", "ح": "h", "خ": "kh", "د": "d", "ذ": "z", "ر": "r", "ز": "z", "س": "s", "ش": "sh", "ص": "s",
          "ض": "d", "ط": "t", "ظ": "z", "ع": "", "غ": "gh", "ف": "f", "ق": "k", "ك": "k", "ل": "l", "م": "m", "ن": "n", "ه": "h", "و": "w", "ي": "y", "ء": ""}


def skeleton_ar(word):
    w = ar_norm(word)
    w = re.sub(r"^ال", "", w)
    s = "".join(AR2LAT.get(ch, "") for ch in w)
    s = re.sub(r"h$", "", s)               # ta marbuta at the end
    return re.sub(r"[wy]", "", s)          # long vowels written as consonants in Arabic


def skeleton_en(word):
    w = word.lower()
    w = w.replace("q", "k").replace("c", "k").replace("ph", "f").replace("ee", "").replace("oo", "")
    w = re.sub(r"[aeiouyw]", "", w)
    w = re.sub(r"(.)\1+", r"\1", w)
    return re.sub(r"h$", "", w)


def skeleton_match(ar_word, en_word):
    a, e = skeleton_ar(ar_word), skeleton_en(en_word)
    if len(a) < 2 or len(e) < 2:
        return False
    return a == e or (len(a) >= 3 and (a.startswith(e) or e.startswith(a)))


# corporate vocabulary used to confirm that an Arabic legal name says the same as the English one
AR_EN_TERMS = {
    "صناعات": "industries", "للصناعات": "industries", "الصناعات": "industries", "صناعه": "industry", "غذائيه": "food", "الغذائيه": "food", "للاغذيه": "food",
    "مستشفي": "hospital", "مستشفيات": "hospitals", "مستشفيات": "hospital", "للتعمير": "development", "التعمير": "development", "للتنميه": "development",
    "التنميه": "development", "للتطوير": "development", "تطوير": "development", "العقاري": "real estate", "العقاريه": "real estate", "عقارات": "real estate",
    "القابضه": "holding", "للاستثمار": "investment", "الاستثمار": "investment", "للاستثمارات": "investments", "مصر": "egypt", "المصريه": "egyptian",
    "الدوليه": "international", "الدولي": "international", "للاسمنت": "cement", "اسمنت": "cement", "للاسمده": "fertilizers", "بنك": "bank", "التجاري": "commercial",
    "للاتصالات": "telecom", "الاتصالات": "telecom", "للادويه": "pharmaceuticals", "ادويه": "pharma", "شركه": "company", "مجموعه": "group", "للخدمات": "services",
    "الماليه": "financial", "للتنميه العمرانيه": "urban development", "الفنادق": "hotels", "للسياحه": "tourism", "للغزل": "spinning", "والنسيج": "weaving",
}
