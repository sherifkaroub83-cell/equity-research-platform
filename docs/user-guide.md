# User guide

How to use each part of the Equity Research Desk. For installation and start-up see the [README](../README.md).

- [Navigation](#navigation)
- [Market pages](#market-pages)
- [Company lists](#company-lists)
- [Prices](#prices)
- [Gold, currency and IPOs](#gold-currency-and-ipos)
- [Company pages](#company-pages)
- [Extracting financials for one company](#extracting-financials-for-one-company)
- [Market-wide extraction](#market-wide-extraction)
- [Index pages](#index-pages)
- [Comparison](#comparison)
- [Simulations](#simulations)
- [Which copy am I looking at?](#which-copy-am-i-looking-at)

## Navigation

**Sidebar.**
- *Markets*: Egypt, Saudi Arabia, UAE, USA.
- *Workspace*: My Simulations, Comparison, Activity (extraction runs), Sources & coverage, About (the desk and its
  creator, with contact links).
- At the bottom: the local user and Settings.

The sidebar collapses to an icon rail with the arrow button or **Ctrl+[**, and the choice is remembered. In the rail,
hovering or focusing an icon shows its name, and the arrow keys move between items. On narrow screens the sidebar
becomes a drawer.

**Search** is at the top of every page; press **/** to jump to it. It matches English and Arabic names (letter
variants are folded), aliases, tickers of any listing, ISINs and index names. Results from the market you are in rank
first.

**Header chip.** Shows the active simulation and wallet, so you can trade from any research page.

**Ticker band.** Shows index levels with their price date.

## Market pages

A market page has:
- the trading-session clock and next open;
- the price status: how many listings have a current price, an older-session price or none, plus *Refresh prices* and
  the auto-refresh toggle;
- index cards with a one-month trend;
- **Gold**, **US dollar** and **IPO** cards;
- the company directory, with:
  - search, exchange and coverage filters;
  - sorting, including daily change, over the whole filtered set;
  - paging;
  - optional **Activity columns** for session volume and traded value;
  - **Most active by volume** and **Most active by traded value**, which rank the current session only and list other
    sessions after a divider. Traded value is ranked in the market's currency. High activity is not a buy or sell
    signal.
- the *Company list* panel, which shows the roster sources and *Refresh company list*.

## Company lists

*Refresh company list* downloads each exchange's list and reconciles it with the directory. It also runs weekly on its
own. Prices and financials are not touched.

**Matching** is by ISIN, otherwise by ticker on the venue (and CIK for the USA).

**Adding.** A company the official list lacks is added only when two independent current sources agree. One
third-party list can carry delisted securities.

**Removal and status.** Nothing is deleted, and a missing row is reported. A status changes only on the source's own
flag.

**Primary listing.** Every issuer has one, its main share class. Other share classes are attached to it.

**Coverage states** in the directory show whether a company has prices, statements and a verified identity.

**Lists that need your browser.** Some official lists block automated access. Save the page from your browser into
`data\inbox\`, and the next refresh reads it:

| Market | Save | As |
|---|---|---|
| Egypt (main market) | EGX listed-stocks page | any `.html` name in `data\inbox\` |
| Egypt (SMEs) | EGX SMEs page | `EGX-SME-<date>.html` (a capture JSON is also accepted) |
| Saudi Arabia | Saudi Exchange securities list | any `.html` name in `data\inbox\` |

`config/identity-verified.json` holds hand-checked identities: ticker, Arabic name, segment and sources.

## Prices

Prices come from the price service, which is separate from financial extraction.

**What a refresh does.** *Refresh prices* updates every listing of the market, plus index levels, in a few bulk
requests. Repeated clicks join the running refresh.

**Typical durations:**

| Market | Listings | Time | Requests |
|---|---|---|---|
| Egypt | about 270 | about 10 s | — |
| UAE | about 175 | about 7 s | — |
| Saudi Arabia | about 420 | about 18 s | — |
| USA | about 4,500 | about 2.5 min | about 230 |

**Auto-refresh** follows each exchange's hours, weekends and holidays (`config/market-calendar.json`):

| When | How often |
|---|---|
| While open | every 10 min (15 min for the USA) |
| Two hours after the close | every 20 min |
| Closed | every 6 h |

**Quote states.** Each quote shows its session, the source's own time, when it was last checked and the result of
that check. Possible states:
- *current session*;
- *session close*;
- *older session*;
- *no price*.

An older observation never overwrites a newer one, and a failed request keeps the stored price.

**Change** = (latest − previous session close) ÷ previous session close. It is unknown, never zero, when there is no
meaningful previous close.

**Price history.** Backfilled separately, and only for the missing range, with dividends and splits. A series that is
flat or contradicts the verified quote is flagged with reasons and left out of charts, never deleted.

## Gold, currency and IPOs

These three cards refresh in the background on their own schedule, never on a page visit:

| Card | Refreshes |
|---|---|
| Gold | every 30 min |
| Currency | hourly |
| IPOs | every 6 h |

**Gold.** Shown per gram in local currency, in 24K, 22K, 21K or 18K. The default karat depends on the market, and
your choice is remembered. Sources by market:

| Market | Source |
|---|---|
| Egypt | iSagha dealer board (eDahab as fallback) |
| UAE | Dubai Jewellery Group daily rates, when published |
| Saudi Arabia, USA and any fallback | Calculated metal value: spot ÷ 31.1035 g × karat/24 × FX, labelled *calculated*, with its inputs |

**Currency.** Always shown as 1 USD = x local:
- Egypt: the central bank's official buy and sell rates, plus a daily composite;
- Saudi Arabia and the UAE: the official peg plus the composite.

**IPOs.** The card opens the country IPO page, and each offering has its own page: price, size, dates, eligibility,
documents and news.
- Egypt, Saudi Arabia and the UAE come from `config/ipo-register.json`. Each entry has a source and a check date.
- The USA comes from the stockanalysis.com calendar.
- A failed refresh is shown as a failure, never as "no IPOs".

## Company pages

**Header.**
- Verified identity: ticker, exchange, ISIN, sector, Arabic legal name where verified.
- Quote with its session state and source.
- Market cap with its basis.
- Buttons: **Trade**, **Refresh price**, **Extract Financials**, **+ Compare**.

**Overview tab.**
- *Key indicators* on a fixed grid. Each shows its currency, unit, period, change basis and source trace, and missing
  metrics are marked.
- *Trading activity*, with five figures:
  - session volume (shares);
  - traded value, with its currency;
  - number of trades;
  - the 20-session average volume;
  - relative volume.

  Each figure states its session, its source, its observation time, and whether it is final or a running total.
  - A figure the source does not publish says so; it is never shown as zero.
  - While the market is open, relative volume is shown as *Volume so far / 20-day daily average*.
- The price chart, with an aligned volume histogram underneath.
  - Bars are teal when the close is at or above the previous close, and red when below.
  - A hatched stub marks a session with a price but no reported volume.
  - Hover, or use the arrow keys, for the date, open, high, low and close, volume, traded value, trades and source.
  - Drag across either panel to zoom both; double-click or **Reset zoom** to return.
  - **Volume** hides or shows the histogram.
- Statements with a coverage summary.
- Leadership.

**Data & sources tab.**
- freshness;
- financial coverage, with saved PDFs and extracted lines;
- retries;
- filings;
- extraction history;
- research items;
- reporting sources;
- every source record.

**Traces.** Click any figure to open its trace: document, page, line, extractor version and check result. From the
trace drawer you can **Mark reviewed** or **Reject**. *Extracted & checked* means automated checks passed; *reviewed
by a person* is set only from this drawer.

## Extracting financials for one company

**Extract Financials** runs these steps, and the progress shows in a side panel while you keep browsing:

1. identity;
2. filings and disclosures;
3. statements;
4. validation;
5. profile;
6. leadership;
7. research (Egypt);
8. save.

Clicking the button again opens the run that is already going.

**Scope:**
- *Latest reports* (the default).
- *Historical range* from–to. This queues one best document per period, newest first, shows each result as it lands,
  and skips periods already processed, so the run can be resumed.

**Egypt, without configuration.** For an EGX company with no registered IR page, the run:
1. takes the ISIN-verified company website;
2. crawls its investor pages, in Arabic and English, including IR sub-domains and portals the issuer links to;
3. picks the latest annual and interim statements, preferring consolidated;
4. downloads the PDF and checks that it names the issuer;
5. reads the primary statements from the text layer, using Windows OCR only for scanned pages (cached);
6. accepts a value only when its column heading resolves to a period;
7. checks statement relationships, for example assets = liabilities + equity.

Anything uncertain is stored as *awaiting review*, never as a figure.

**Your own sources.** You can paste an IR or report URL into *Reporting sources* as a fallback. Registered pages in
`config/issuer-sources.json` override discovery.

**Arabic filings** are read with Arabic headings, Arabic-Indic digits, Arabic months, units and right-to-left columns.

**Research (Egypt)** compares extracted figures with a data provider (S&P Global Market Intelligence figures via
stockanalysis.com) and searches the financial press in `config/research-sources.json`. A press figure is kept only
with the sentence it came from, when that sentence names the company and the period. Every comparison has one of
these results:
- *consistent*;
- *differs (definition)*;
- *conflict*;
- *new*.

Conflicts are shown, not resolved silently.

**Retries.** *Retry extraction* re-reads one filing. Accepted figures are never deleted. A different later reading
marks them *disputed* until a validated value replaces them, and every change goes to the corrections log.

**Unchanged documents** (same SHA-256 and extractor version) are not read again. A rerun on an unchanged company takes
seconds.

## Market-wide extraction

*Extract Financials…* on a market page opens a dialog. Choose which companies to queue:
- all companies;
- companies with **missing or outdated** data;
- companies matching the directory's current search or filter.

The exchange filter always applies. The dialog shows the count before anything starts.

"Missing or outdated" (see `app/jobs.py`):

| Area | Counts as missing or outdated when |
|---|---|
| Prices | No quote, or a quote older than 4 days that was not checked today |
| Financials | None stored, a newer filing not yet extracted, a failed check, or a period more than 200 days old that has not been checked for 7 days |
| Company | Profile never fetched or more than 90 days old; leadership never checked |

**How a job runs.**
- The company list is snapshotted when the job starts.
- At most three companies run at once across all jobs. The disclosure engine runs one at a time, and OCR two at a
  time.
- Requests are paced per source. A source that answers with a bot challenge, asks for a long wait or fails three
  times in a row is paused for every company and shown in the panel.

**The job panel** (bottom right, on every page) shows:
- progress and the stage of each running company;
- counts: queued, running, successful, incomplete, failed, skipped and cancelled;
- the controls described below.

| Control | What it does |
|---|---|
| **Pause** | No new company starts. Running companies stop at the next stage boundary, with finished work saved |
| **Resume** | Continues a paused job. After an application restart, a running job shows *interrupted* until you resume it |
| **Cancel remaining** | Cancels the queued companies. Finished results stay |
| **Retry failed** | Re-queues only the failed and incomplete companies |

A company already being processed is never started twice.

## Index pages

An index page shows:
- provider, exchange, weighting and methodology link;
- the current level with its observation date and source;
- returns over standard periods;
- the level-history chart, listing which source covers which range;
- constituents, where they are known.
- each constituent's own session volume and traded value, and a *calculated* sum of the constituents' traded value.
  The sum names how many members it covers and whether membership is incomplete. It is not an index statistic, and
  share volumes of different companies are not added.

The *About this coverage* disclosure explains how constituents were assembled and what is missing. EGX membership is
rebuilt from official review notices.

## Comparison

Add companies with **+ Compare** on a company page, or search on the Comparison page. The URL
(`#/compare?ids=...`) can be bookmarked.

Figures are aligned on fiscal years every selected company reports. Each is shown in that company's reporting
currency, and ratios use one definition for all companies. Click a value to open its document.

## Simulations

**My Simulations** lists your simulations with their status (draft, active), net worth and markets. **New** opens the
setup flow:

1. **Markets.** Choose one or more. Each gets one wallet in its currency.
2. **Budgets.** Set the opening amount per market and an optional monthly top-up (amount, day, start).
3. **Name and conditions.** Fees, slippage and FX spread. These are simulation assumptions, not a broker's schedule.
4. **Review.** Then **Start Simulation**. Nothing is funded before Start, and Start funds each wallet exactly once.

**Trading.** Use **Trade** on a company page or in the directory. The ticket shows:
- the wallet that pays;
- the order type: market, limit or stop;
- validity: day or good-till-cancelled;
- the estimated cost with fees;
- a review step before submission.

If the wallet lacks the listing's currency, for example a USD-quoted UAE listing, the ticket offers an explicit
conversion that shows its rate, sources and spread.

**The dashboard** shows:
- net worth per market and in total, in a reporting currency you choose;
- money added versus investment gain;
- the wallets;
- holdings at average cost;
- orders;
- the ledger.

The full rules are in [simulation.md](simulation.md).

## Which copy am I looking at?

The footer shows the build and database. *About this installation* shows the build id, server start time, project
folder and absolute database path, read from the running server. If a browser tab is older than the running code, a
bar asks you to reload.
