# Data sources, delays and known gaps

All sources are public and keyless. Provider switches and per-market priority are in `config/providers.json`. Every
stored value records its source and observation time.

## Prices and index levels

| Market | Primary | Also used | Delay and basis |
|---|---|---|---|
| Egypt | EGX market watch (official, `beta.egx.com.eg`) | Mubasher, Yahoo daily closes, stockanalysis.com exchange list | About 15 min during the session; Yahoo headline quotes for EGX are often stale, so only dated daily closes are used |
| Saudi Arabia | Yahoo (20 symbols per request) | stockanalysis.com | Typically 15–20 min |
| UAE (DFM, Nasdaq Dubai) | Yahoo | stockanalysis.com | Typically 15–20 min |
| UAE (ADX) | stockanalysis.com exchange list | — | Session date only, so the price is labelled *inferred* |
| USA | Yahoo | stockanalysis.com | Typically 15 min |
| Index levels | Mubasher (EGX, TASI), Yahoo | — | As above |

Rules:
- A quote is *current session*, *session close*, *older session* or *no price*, decided by `app/tradingcal.py` from the
  exchange's hours, weekends and holidays (`config/market-calendar.json`; lunar holiday dates are approximate).
- An older observation never replaces a newer one, and a failed request keeps the stored price.
- A frozen or contradictory provider series is flagged with reasons and left out of charts, not deleted.

## Company lists

| Market | Official source | Other sources |
|---|---|---|
| USA | NasdaqTrader symbol directory (Nasdaq, NYSE, NYSE American, NYSE Arca, Cboe BZX, IEX) | SEC `company_tickers_exchange.json` (CIK; TXSE) |
| Egypt | EGX listed-stocks page, EGX SMEs page, both **saved from a browser** into `data/inbox/` | Twelve Data, stockanalysis.com |
| Saudi Arabia | Saudi Exchange securities list, **saved from a browser** into `data/inbox/` | — |
| UAE | DFM directory service (includes Nasdaq Dubai) | ADX via stockanalysis.com and Twelve Data |

## Financial statements and filings

| Market | Where filings come from |
|---|---|
| Egypt | The issuer's own investor-relations pages: ISIN-verified website, automatic discovery, or a page registered in `config/issuer-sources.json`. PDFs are read from the text layer, with Windows OCR for scanned pages |
| Saudi Arabia, UAE | Exchange disclosures via the older engine (`engine/`) |
| USA | SEC EDGAR (`app/providers/sec.py`); set your contact in `config/settings.json` |

**Research cross-checks (Egypt).**
- Data provider: S&P Global Market Intelligence figures via stockanalysis.com.
- Financial press: Al Borsa News, Amwal Al Ghad, Enterprise and Daily News Egypt (`config/research-sources.json`).
- Google News RSS headlines are used as leads only, never as figures.

**Profile and leadership.**
- Company profile: stockanalysis.com.
- Leadership: issuer governance pages (`config/issuer-pages.json`), the latest annual report and dated appointment
  announcements.
- Wikipedia is used for background only.

## Gold, FX, IPOs, news

| Card | Sources |
|---|---|
| Gold | Egypt: iSagha (eDahab fallback). UAE: Dubai Jewellery Group daily rates. Otherwise a calculated value from Swissquote spot (gold-api.com fallback) and FX |
| FX | Central Bank of Egypt official rates; official pegs for SAR and AED; a daily composite (ExchangeRate-API open rates and others) |
| IPOs | Egypt, Saudi Arabia, UAE: `config/ipo-register.json` (official documents or named reports, each with a check date). USA: stockanalysis.com calendar |
| News | Exchange announcements (Mubasher), RSS feeds in `config/feeds.json`, EGX index review notices |

## Known gaps

- **Blocked official sites.**
  - egx.com.eg and saudiexchange.sa answer automated requests with bot challenges. The desk does not try to bypass
    them, so their lists are read from pages you save in a browser.
  - ADX's own list requires a website token.
- **EGX index membership is partial.** It is rebuilt from official review notices, so members unchanged since
  February 2025 may be missing.
- **No constituent lists** for TASI, Nomu, FADGI, DFMGI and the Dow Jones.
- **Long index history.** EGX30 and TASI long history is not available from free sources: Mubasher gives about three
  months, and Yahoo only the latest bar.
- **Statements need findable filings.** Issuers without a findable IR page have prices and profile only. Uncertain
  values are stored as *awaiting review*.
- **No general web search.** Search APIs need keys, and DuckDuckGo challenges bots. Press research uses the publishers'
  own search and RSS.
- **Ownership** data is extracted and stored but not shown on company pages.
- **Delays.** All prices are delayed or end-of-day, and none of them are suitable for trading decisions.
