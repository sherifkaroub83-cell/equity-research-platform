# Price freshness: Orascom Construction (EGX ORAS), 29 Nov 2026

**Reproduced:** Sunday 29 Nov 2026, 11:10 Cairo (EET, UTC+2) = 12:10 Riyadh (UTC+3) = 09:10 UTC. The EGX session (10:00–14:30 Cairo) was open.

## Confirmed cause

Refresh Price (`POST /api/company/{id}/prices/refresh` → `prices.refresh_listings`) went through these steps:

1. **Yahoo spark** (`query1.finance.yahoo.com/v7/finance/spark?symbols=ORAS.CA&range=5d&interval=1d`).
   - Yahoo's EGX quotes have been frozen since **23 Jul 2024** for every ticker tested: ORAS, COMI, TMGH, EAST.
   - For ORAS, Yahoo's daily series repeats that frozen 71.05 under new dates, so it returned **71.05 dated 26 Nov 2026**. The real price was about 790.
2. **`store()`** compared that bar to the stored 790.00 observation (stockanalysis, session 26 Nov).
   - Same session, so it returned "unchanged".
   - It then **rewrote `retrieved_at` to now** on the 790.00 row. That produced "read just now".
3. **Nothing newer was requested from any source.** Yahoo had "answered", so the listing counted as done.
4. **The displayed observation had a fake time.** stockanalysis quote pages give only a date. It was stored as `2026-11-26T00:00:00Z` with `obs_inferred=0`, which presents a date as an exact observation time.
5. **The Data & Sources card said CURRENT for anything under 4 days old.** Sessions were ignored, so a previous-session close during an open session was labelled CURRENT.

In short: the source was wrong (frozen Yahoo data, end-of-day only), a refresh re-dated old data (persistence), and the UI judged freshness by calendar age.

## Sources checked (11:10–11:20 Cairo)

| Source | What it gives for ORAS | Used |
|---|---|---|
| **EGX market watch (official)**: `https://beta.egx.com.eg/api/bff/egx/market-watch` (the beta site's own data service; header `x-egx-bff-request: 1`) | `lastPrice` 780.90, `closePrice` 780.35, `prevClose` 790, `writeTime` 202611291059 (Cairo); 217 stocks that traded, one request, ~200 KB | **Primary for EGX.** Matched by ISIN. ~15 min delayed in session, official close after it |
| www.egx.com.eg (`/en/stocks.aspx`, `/en/nilex.aspx`) | Script challenge page, no data | No |
| Yahoo spark / chart (`ORAS.CA`) | Frozen at 23 Jul 2024; daily bar 71.05 | Rejected: frozen-series guard |
| stockanalysis list / quote page | 790 (26 Nov), end of day, no time | Fallback, labelled end-of-day |

**EGX request limits:**
- The EGX firewall rejects `IsinList=` queries, so the app uses only the bulk page and `Search=`.
- Each market refresh sends one bulk request, cached for 60 s.
- A company refresh sends one `Search` request.
- SME stocks are not in the market watch.

## What changed

- **`app/prices.py`**
  - The EGX market-watch pass runs first for EGX listings.
    - The observation time comes from `writeTime` (Cairo).
    - During the session the price is the last trade; once the session has closed, the official close.
    - Change is measured against EGX's `prevClose`. Currency comes from `curr`.
  - The frozen Yahoo series is rejected.
  - Date-only stockanalysis quotes are stored as the session close with `obs_inferred=1`.
  - The stockanalysis list is dated conservatively within 12 h of a close.
  - `store()` no longer rewrites `retrieved_at` of an older or same observation.
  - Each refresh writes `checked_at`, `success_at` and `check_result` per listing.
- **`app/tradingcal.py`:** `quote_state()` judges each quote against the session calendar and returns one of:
  - delayed or live
  - session close
  - previous close (during an open session)
  - stale
  - timestamp unavailable
- **Server and UI.** The same state now appears in the company header, the Data & Sources card, directory rows (time of day for current-session quotes, "prev. close" otherwise) and the live-update endpoint. The header shows separately:
  - the session date
  - the source observation time (Cairo)
  - quote type and provider
  - the retrieval time
  - the last check and its result, e.g. "Checked just now. Latest available from this source remains 29 Nov 2026, 11:08 EET".
- **Freshness fields now kept separately:**

  | Field | Meaning |
  |---|---|
  | `obs_time` | source observation time |
  | `retrieved_at` | when the displayed observation was retrieved |
  | `checked_at` | last refresh attempt |
  | `success_at` | last successful answer from a provider |
  | `trade_date` | trading session |
  | `quote_type` | delay or end-of-day status |

## Verification (test instance on a copy of the live database)

| Listing | EGX source (time Cairo) | App after refresh 1 | App after refresh 2 |
|---|---|---|---|
| ORAS | last 781.00 at 11:05, prev close 790 | 781.00 · Delayed 14 min · source 11:05 | 780.01 · source 11:06 (newer) |
| COMI | last 124.98 at 11:05, prev close 124.25 | 124.98 · Delayed 14 min | 124.90 · source 11:06 |
| TMGH | last 79.70 at 11:05, prev close 79.24 | 79.70 · Delayed 14 min | **79.70 · source 11:06: same price, newer time accepted** |

- **Second click within the cache minute (browser):** "Checked just now. Latest available from this source remains 29 Nov 2026, 11:08 EET". The retrieval time was not changed.
- **Older fallback:** Vertika (SMEs market, not in the EGX market watch) keeps the 26 Nov close, labelled **Previous close**: "the market is open, but the newest observation is the close of 2026-11-26".
- **Failed provider (EGX request made to fail):**
  - The stored 11:07 observation and its retrieval time were kept.
  - Yahoo's older 26 Nov bar did not replace it.
  - `check_result` records the failure.
- **Market-wide EG refresh:**
  - One EGX request priced 214 listings with current-session quotes in 5 s.
  - 30 listings stayed on the previous close: no trades yet, or SME stocks.
  - No stored 26 Nov price differed from EGX's official previous close by more than 2%.

**Latency:** EGX publishes the market watch about 13–15 minutes behind trading (`writeTime` 10:59 when read at 11:12). The app adds only the refresh interval: 10 minutes during the session, or immediately on Refresh price. A displayed EGX price is therefore 14–25 minutes old during the session.

**Coverage that remains limited:**
- **SME stocks:** no intraday source. They show the latest stored close, labelled.
- **Other markets:** unchanged. Saudi, UAE and US still use Yahoo with the stockanalysis fallback, now with the same session-based labels and check reporting.
