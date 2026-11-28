"""Relevance of a news headline for an equity-research desk.

Buckets, in display priority:
  disclosure - company announcements and regulator releases (exchange disclosure feeds, SEC press)
  markets    - market, finance and business news: results, deals, financing, listings, rates, trade, industry
  general    - other headlines from business news feeds (economy, consumers, property, jobs)
  offtopic   - lifestyle, culture, entertainment, sport, travel offers, and search hits with no business terms
               (hidden from the panel by default; a count and a toggle show them)
Rules are keyword based and deliberately transparent: each verdict carries the words that decided it."""
import re

_BIZ = [
    r"profits?", r"revenues?", r"earnings", r"results", r"net income", r"ebitda", r"margins?", r"dividends?", r"coupon", r"q[1-4][- ]?\d{2}", r"h[12][- ]?\d{2}", r"fy\d{2}",
    r"ipo", r"listing", r"listed", r"delist\w*", r"shares?", r"stocks?", r"equit(y|ies)", r"bonds?", r"sukuk", r"securiti[sz]ation", r"index", r"indices", r"egx\d*", r"tasi", r"tadawul",
    r"nomu", r"dfm", r"adx", r"nasdaq", r"nyse", r"s&p", r"dow", r"markets?", r"trading", r"investors?", r"invest\w*", r"capital", r"stake", r"acqui\w+", r"merger", r"takeover", r"deals?",
    r"bank\w*", r"financ\w*", r"loan", r"credit", r"lend\w*", r"debt", r"insurance", r"fund\w*", r"valuation", r"rating", r"fitch", r"moody'?s",
    r"inflation", r"interest rates?", r"rates?", r"central bank", r"cbe", r"sama", r"fed", r"gdp", r"budget", r"tax\w*", r"tariffs?", r"exports?", r"imports?", r"trade",
    r"currency", r"pound", r"dollar", r"riyal", r"dirham", r"fx", r"oil", r"gas", r"lng", r"opec", r"brent", r"gold", r"commodit\w+",
    r"contracts?", r"tender", r"concession", r"backlog", r"capacity", r"plant", r"factory", r"manufactur\w*", r"industr\w*", r"projects?", r"construction", r"real estate",
    r"telecom\w*", r"fintech", r"payments?", r"startups?", r"companies law", r"regulat\w+", r"fra", r"cma", r"sec", r"board", r"agm", r"egm", r"ceo", r"chairman",
    r"clos(e|es|ed|ing)", r"closing bell", r"higher", r"lower", r"ris(e|es)", r"slips?", r"climbs?", r"edges? (up|down)", r"inches", r"rally", r"session", r"gains?", r"falls?",
    r"slump\w*", r"\d+(\.\d+)?%", r"52-week", r"tadawul group", r"hkex", r"downturn", r"agreement", r"dh\s?\d[\d.,]*\s?(bn|billion|mn|million)?",
    r"usd \d", r"egp \d", r"sar \d", r"aed \d", r"\$\s?\d", r"\d+(\.\d+)?\s?(bn|mn|m|billion|million)\b",
]
_LIFE = [   # strong lifestyle / culture / entertainment / sport signals only - weak words (holiday, sale) never hide a story
    r"menu", r"pizzas", r"brews?", r"restaurants?", r"recipes?", r"dinners?", r"sociable", r"chef",
    r"box office", r"films?", r"movies?", r"cinema", r"novel", r"album", r"songs?", r"concerts?", r"festival", r"theatre", r"taylor swift", r"reaping", r"darkest days",
    r"fashion", r"beauty", r"skincare", r"celebrit\w+", r"horoscope", r"wedding", r"dating", r"pink tax",
    r"museum", r"exhibition", r"gallery", r"prints returns",
    r"football", r"soccer", r"rugby", r"gridiron", r"nfl", r"player ratings", r"roster moves", r"fall camp", r"lineman", r"wrestling", r"college football", r"league", r"tennis", r"olympic\w*", r"world cup", r"bio, news, stats",
    r"fly fest", r"return fares", r"podcast", r"screens doing to our bodies", r"spatial computing contest", r"advent calendars", r"sardines",
]
_GENERAL = [r"sales", r"growth", r"prices?", r"jobs", r"layoffs?", r"production", r"property", r"tourism", r"visitors", r"loans?", r"mortgages?", r"retail", r"consumers?",
            r"spending", r"airlines?", r"airport", r"energy", r"refinery", r"fertili[sz]er", r"executives", r"marketplace", r"securities", r"data cent(re|er)s", r"ai\b",
            r"dmtt", r"economy", r"economic", r"ministry", r"cabinet", r"retirement", r"401\(k\)", r"medicare", r"wages?", r"salar\w+", r"technology", r"tech"]
_GEN_RE = re.compile(r"(?<![\w])(" + "|".join(_GENERAL) + r")(?![\w])", re.I)
_BIZ_RE = re.compile(r"(?<![\w])(" + "|".join(_BIZ) + r")(?![\w])", re.I)
_LIFE_RE = re.compile(r"(?<![\w])(" + "|".join(_LIFE) + r")(?![\w])", re.I)
# Arabic headlines: business vocabulary
_AR_BIZ = re.compile("أرباح|إيرادات|سهم|أسهم|البورصة|السوق|مؤشر|اكتتاب|طرح|بنك|تمويل|استثمار|صفقة|استحواذ|توزيع|سندات|صكوك|التضخم|الفائدة|الدولار|الجنيه|الريال|النفط|الذهب|شركة|مجلس الإدارة|الجمعية")


def classify(title, kind=None, feed=None, issuer_id=None):
    """-> (bucket, reason). Buckets: disclosure, markets, general (shown, in that order) and offtopic (hidden by default)."""
    t = title or ""
    if kind in ("announcement", "regulator"):
        return "disclosure", "company announcement" if kind == "announcement" else "regulator release"
    biz = {m.group(0).lower() for m in _BIZ_RE.finditer(t)} | ({"arabic business terms"} if _AR_BIZ.search(t) else set())
    if (feed or "").startswith("gnews-"):
        biz -= {"tasi", "tadawul", "egx", "dfm", "adx"}        # the search term itself: 'Laki Tasi' is a rugby player
    life = {m.group(0).lower() for m in _LIFE_RE.finditer(t)}
    if life and not (biz - {"rating", "ratings", "season"}) - {"market", "markets"}:
        return "offtopic", "lifestyle / culture / entertainment / sport: " + ", ".join(sorted(life)[:3])
    if issuer_id:
        return "markets", "names a company in the directory"
    if biz:
        return "markets", "business terms: " + ", ".join(sorted(biz)[:3])
    if (feed or "").startswith("gnews-"):
        return "offtopic", "search result with no business, market or company terms (matched the query word only)"
    gen = {m.group(0).lower() for m in _GEN_RE.finditer(t)}
    return "general", ("economy / business: " + ", ".join(sorted(gen)[:3])) if gen else "from a business news feed; no specific market terms"


SHOWN = ("disclosure", "markets", "general")
ORDER = {"disclosure": 0, "markets": 1, "general": 2, "offtopic": 3}
