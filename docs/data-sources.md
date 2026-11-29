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

## Trading activity (volume, traded value, trades)

Activity is collected by the price service alongside each quote. It never depends on financial extraction.

| Source | Share volume | Traded value | Number of trades | Notes |
|---|---|---|---|---|
| EGX market watch (official) | `volume` | `value`, in **EGP** for every line | `trades` | Running totals at `writeTime`. On USD lines, `value / volume` equals the USD price × the EGP rate, so value is EGP. |
| EGX SMEs market watch (saved page) | Volume | Value (EGP) | Trades | Final only if the page was saved at least 30 min after the close. |
| Yahoo quote (`regularMarketVolume`) | yes | — | — | Not used for Egypt (Yahoo's EGX quotes are frozen); not taken from the daily-bar fallback. |
| Yahoo / stockanalysis daily history | yes | — | — | Already split-adjusted when retrieved. |
| stockanalysis quote page | yes | — | — | Used for listings no bulk source answered. |
| stockanalysis exchange list (ADX, fallback) | — | — | — | Price and change only. |

Rules (`app/activity.py`):
- **Three distinct measures.** Volume is shares, traded value is money in a stated currency, trades is a count.
  - Traded value is never estimated as price × volume.
  - A field the source does not give is stored as NULL and explained on the page. Zero means the source reported zero.
- **Cumulative snapshots.** Intraday figures are successive snapshots of one session total.
  - Each snapshot is kept as its own observation in `quote`. The latest becomes the session's figure.
  - Snapshots are never added together.
  - A snapshot is *final* once observed at least 30 min after the scheduled close, otherwise *intraday*.
- **Official daily record.** A final EGX observation is also stored as an `egx` daily bar, as traded, with value and
  trades. Where several providers have a bar for the same date, the EGX bar is used first.
- **Share basis.** Provider histories (Yahoo, stockanalysis) arrive already adjusted for every split known when they
  were retrieved; this was confirmed against AAPL's 2020 split and DTPP's 2026 split.
  - Only splits after both the bar's date and its retrieval are applied: prices divided, volumes multiplied.
  - EGX session figures are as traded, so every later split applies to them.
  - Stored values are never rewritten for a split; the stored volume and the factor are shown in the chart tooltip.
- **Repair of stored history** (`price_bar_revision` keeps every change with old and new values):
  - A bar retrieved before its session closed is *provisional* and is replaced by a later response.
  - A missing volume is filled from a later response of the same provider.
  - A final bar that a later response contradicts is kept, and the other values are logged as *conflict kept*.
  - Opening a company page queues the repair when dates lack volume. A provider that gave none is asked again at most
    once a day.
- **20-session average.** The average daily share volume covers the 20 completed sessions before the session shown,
  taken from the exchange calendar.
  - A session without a stored volume is left out, not counted as zero. The sample size is shown.
  - Below 10 sessions the average is shown as *insufficient history*.
- **Relative volume.**
  - For a completed session it is that session's volume ÷ the 20-session average.
  - While the session is open, the page shows *Volume so far / 20-day daily average* instead. That figure is not
    time-adjusted: no comparable intraday history is stored.
- **Directory rankings.**
  - *Most active by volume* and *by traded value* rank the current session only: today's once it has opened, else the
    latest completed one. Other sessions come after a divider.
  - Traded value is ranked within the market's currency.
  - Sorting runs over the whole filtered set before pagination.
- **Index pages.**
  - An index has no traded shares of its own.
  - The constituent table shows each member's own activity.
  - Where a published constituent list exists, a *calculated* sum of the members' traded value is shown. It names the
    number of members included and whether membership is incomplete.
  - Share volumes are not added, and overlapping indices are never summed into a market total.

Coverage on 29 Nov 2026, measured separately for prices and volume (test copy, after one refresh):
- **Daily bars:** 1.34 M stored. Every one has a close, and all but 1,941 have a volume.
  - The 1,941 are Yahoo bars for two Saudi listings, 7010 and 7020. A repair of 7010 filled 971 of them.
  - Zeros are provider-reported: 40,680 in Yahoo's Egypt history, most of them on the frozen series.
- **Latest quotes:**
  - Egypt: 210 of 244 have volume, value and trades.
  - Saudi Arabia: 327 of 384 have volume.
  - USA: 5,306 of 5,574 have volume.
  - UAE: none had been refreshed yet on that copy.
- **Not published by any reachable source:** traded value and trade counts outside Egypt.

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
