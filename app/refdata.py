"""Reference data: markets, exchanges and index definitions (names and providers verified)."""
import json

MARKETS = [
    ("EG", "Egypt", "EGP", "Africa/Cairo", 1),
    ("SA", "Saudi Arabia", "SAR", "Asia/Riyadh", 2),
    ("AE", "United Arab Emirates", "AED", "Asia/Dubai", 3),
    ("US", "United States", "USD", "America/New_York", 4),
]

EXCHANGES = [
    ("EG-EGX", "EG", "The Egyptian Exchange", "EGX", "XCAI", "https://www.egx.com.eg"),
    ("SA-MAIN", "SA", "Saudi Exchange - Main Market", "Tadawul", "XSAU", "https://www.saudiexchange.sa"),
    ("SA-NOMU", "SA", "Saudi Exchange - Nomu Parallel Market", "Nomu", "XSAU", "https://www.saudiexchange.sa"),
    ("AE-DFM", "AE", "Dubai Financial Market", "DFM", "XDFM", "https://www.dfm.ae"),
    ("AE-ADX", "AE", "Abu Dhabi Securities Exchange", "ADX", "XADS", "https://www.adx.ae"),
    ("AE-NASDAQDUBAI", "AE", "Nasdaq Dubai", "Nasdaq Dubai", "DIFX", "https://www.nasdaqdubai.com"),
    ("US-NYSE", "US", "New York Stock Exchange", "NYSE", "XNYS", "https://www.nyse.com"),
    ("US-NASDAQ", "US", "Nasdaq Stock Market", "Nasdaq", "XNAS", "https://www.nasdaq.com"),
    ("US-NYSEAMERICAN", "US", "NYSE American", "NYSE American", "XASE", "https://www.nyse.com"),
    ("US-NYSEARCA", "US", "NYSE Arca", "NYSE Arca", "ARCX", "https://www.nyse.com/markets/nyse-arca"),
    ("US-CBOE", "US", "Cboe BZX Exchange", "Cboe BZX", "BATS", "https://www.cboe.com/us/equities/"),
    ("US-IEX", "US", "Investors Exchange", "IEX", "IEXG", "https://www.iex.io"),
    ("US-TXSE", "US", "Texas Stock Exchange", "TXSE", "TXSE", "https://txse.com"),
]

# (id, market, short, name, exchange, index provider, weighting, description, methodology url, nominal, currency, symbols, sort, featured)
INDICES = [
    ("EGX30", "EG", "EGX30", "EGX 30 Index", "EG-EGX", "The Egyptian Exchange (EGX)",
     "Free-float market-capitalisation weighted (price return).",
     "EGX's benchmark of the 30 highest-ranked companies by liquidity and activity. From the September 2026 review, eligible companies are ranked 50% on free-float-adjusted market capitalisation and 50% on average daily traded value. Companion series EGX30 Capped and EGX30 TR share its constituents.",
     "https://www.egx.com.eg/en/OverviewEGX30.aspx", 30, "EGP", {"yahoo": "^CASE30", "mubasher": "EGX30"}, 1, 1),
    ("EGX70EWI", "EG", "EGX70 EWI", "EGX70 EWI Index", "EG-EGX", "The Egyptian Exchange (EGX)",
     "Equal-weighted: every constituent carries the same weight at each rebalance.",
     "Tracks the 70 most active companies after the EGX30 constituents - Egypt's mid- and small-cap barometer. From September 2026 a buffer rule keeps existing constituents as long as they rank within the top 85 by average daily traded value.",
     "https://www.egx.com.eg/en/Indices.aspx", 70, "EGP", {"mubasher": "EGX70 EWI"}, 2, 1),
    ("EGX100EWI", "EG", "EGX100 EWI", "EGX100 EWI Index", "EG-EGX", "The Egyptian Exchange (EGX)",
     "Equal-weighted.",
     "Combines the constituents of the EGX30 and the EGX70 EWI - the 100 most active companies on EGX - with equal weights, giving a broad view of the market without large-cap dominance.",
     "https://www.egx.com.eg/en/Indices.aspx", 100, "EGP", {"mubasher": "EGX100 EWI"}, 3, 1),
    ("EGX30CAP", "EG", "EGX30 Capped", "EGX 30 Capped Index", "EG-EGX", "The Egyptian Exchange (EGX)", "Free-float market-cap weighted with constituent weight caps.",
     "EGX30 constituents with weight caps, designed for funds subject to concentration limits.", None, 30, "EGP", {"mubasher": "EGX30 Capped"}, 4, 0),
    ("EGX30TR", "EG", "EGX30 TR", "EGX 30 Total Return Index", "EG-EGX", "The Egyptian Exchange (EGX)", "Free-float market-cap weighted, dividends reinvested.",
     "EGX30 constituents with cash dividends reinvested.", None, 30, "EGP", {"mubasher": "EGX30 TR"}, 5, 0),
    ("TASI", "SA", "TASI", "Tadawul All Share Index (TASI)", "SA-MAIN", "Saudi Exchange (Saudi Tadawul Group)",
     "Free-float market-capitalisation weighted.",
     "The Saudi Exchange's headline index, covering eligible companies listed on the Main Market.",
     "https://www.saudiexchange.sa/wps/portal/saudiexchange/trading/market-services/indices", None, "SAR", {"yahoo": "^TASI.SR", "mubasher": "TASI"}, 1, 1),
    ("NOMUC", "SA", "NomuC", "Parallel Market Capped Index (NomuC)", "SA-NOMU", "Saudi Exchange (Saudi Tadawul Group)",
     "Capped free-float market-capitalisation weighted.",
     "Tracks companies listed on Nomu, the Saudi Exchange's parallel market for smaller issuers.",
     None, None, "SAR", {"yahoo": "^NOMUC.SR", "mubasher": "NOMUC"}, 2, 1),
    ("TT50CI", "SA", "TASI50", "TASI50 Index", "SA-MAIN", "Saudi Exchange (Saudi Tadawul Group)", "Free-float market-cap weighted (capped).",
     "The 50 largest and most liquid Main Market companies.", None, 50, "SAR", {"mubasher": "TT50CI"}, 3, 0),
    ("FADGI", "AE", "FADGI", "FTSE ADX General Index", "AE-ADX", "FTSE Russell, for the Abu Dhabi Securities Exchange",
     "Free-float market-capitalisation weighted.",
     "Abu Dhabi Securities Exchange (ADX) headline index, calculated by FTSE Russell, covering eligible ADX-listed companies.",
     "https://www.lseg.com/en/ftse-russell/indices/adx", None, "AED", {"yahoo": "FADGI.FGI"}, 1, 1),
    ("DFMGI", "AE", "DFMGI", "DFM General Index", "AE-DFM", "Dubai Financial Market (DFM)",
     "Free-float market-capitalisation weighted.",
     "Dubai Financial Market (DFM) headline index covering companies listed on DFM.",
     "https://www.dfm.ae/the-exchange/market-information/indices", None, "AED", {"yahoo": "DFMGI.AE", "mubasher": "DFMGI"}, 2, 1),
    ("SPX", "US", "S&P 500", "S&P 500", None, "S&P Dow Jones Indices",
     "Float-adjusted market-capitalisation weighted.",
     "500 leading US companies listed on NYSE, Nasdaq and Cboe exchanges; the standard gauge of US large caps.",
     "https://www.spglobal.com/spdji/en/indices/equity/sp-500/", 500, "USD", {"yahoo": "^GSPC"}, 1, 1),
    ("DJIA", "US", "Dow Jones", "Dow Jones Industrial Average", None, "S&P Dow Jones Indices",
     "Price-weighted.",
     "30 US blue-chip companies; weights follow share prices rather than market value.",
     "https://www.spglobal.com/spdji/en/indices/equity/dow-jones-industrial-average/", 30, "USD", {"yahoo": "^DJI"}, 2, 1),
    ("IXIC", "US", "Nasdaq Composite", "Nasdaq Composite Index", "US-NASDAQ", "Nasdaq, Inc.",
     "Market-capitalisation weighted.",
     "Almost all common stocks listed on the Nasdaq Stock Market.", "https://indexes.nasdaqomx.com/Index/Overview/COMP", None, "USD", {"yahoo": "^IXIC"}, 3, 1),
    ("NDX", "US", "Nasdaq-100", "Nasdaq-100 Index", "US-NASDAQ", "Nasdaq, Inc.",
     "Modified market-capitalisation weighted.",
     "The 100 largest non-financial companies listed on Nasdaq.", "https://indexes.nasdaqomx.com/Index/Overview/NDX", 100, "USD", {"yahoo": "^NDX"}, 4, 1),
    ("RUT", "US", "Russell 2000", "Russell 2000 Index", None, "FTSE Russell",
     "Float-adjusted market-capitalisation weighted.",
     "US small caps: the smallest 2,000 companies of the Russell 3000.", None, 2000, "USD", {"yahoo": "^RUT"}, 5, 0),
]


def seed(con):
    for m in MARKETS:
        con.execute("INSERT INTO market(code,name,currency,timezone,sort) VALUES(?,?,?,?,?) ON CONFLICT(code) DO UPDATE SET name=excluded.name", m)
    for e in EXCHANGES:
        con.execute("INSERT INTO exchange(code,market,name,short,mic,website) VALUES(?,?,?,?,?,?) ON CONFLICT(code) DO UPDATE SET name=excluded.name, short=excluded.short", e)
    for i in INDICES:
        (iid, mkt, short, name, ex, prov, w, desc, url, nom, cur, syms, sort, feat) = i
        con.execute(
            """INSERT INTO stock_index(id,market,name,short,exchange_code,index_provider,description,weighting,methodology_url,nominal_constituents,currency,symbols,sort,featured)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name, short=excluded.short, exchange_code=excluded.exchange_code,
               index_provider=excluded.index_provider, description=excluded.description, weighting=excluded.weighting, methodology_url=excluded.methodology_url,
               nominal_constituents=excluded.nominal_constituents, symbols=excluded.symbols, sort=excluded.sort, featured=excluded.featured""",
            (iid, mkt, name, short, ex, prov, desc, w, url, nom, cur, json.dumps(syms), sort, feat))
