EQUITY RESEARCH DESK - how to use
=================================

START
  Double-click START.cmd. It starts the local app and opens http://127.0.0.1:8765/ .
  Close the black window to stop it. Data lives in data\research.db (SQLite) and survives restarts.
  First start imports the existing JSON data (listings, issuer files, stc/Mobily snapshot, run log)
  with original dates and sources. Market data older than 6 hours is refreshed in the background.

JOURNEY
  Markets (Egypt / Saudi Arabia / UAE / USA) -> Index -> Company, with Search (press /) and Compare everywhere.
  On a company page, "Extract & Update" starts a real run: resolve identity -> quotes -> price history ->
  disclosures -> figures -> validation -> profile -> leadership -> save. Progress shows live in a side
  panel; you can keep browsing (Activity button). A second click opens the running run.

WHERE THINGS ARE
  app\                 Python app (FastAPI + SQLite). app\providers\ = one module per data source.
  config\providers.json        enable/disable providers, per-market priority
  config\issuer-sources.json   registered issuer IR pages for statement PDFs (Egypt)
  config\issuer-pages.json     official leadership/ownership pages (verified on every run)
  config\index-sources.json    official EGX index review notices (add each new review here)
  config\feeds.json            RSS/Atom feeds
  data\raw\           raw copy of every response read (audit trail)
  config\research-sources.json trusted press sites searched by the research step
  data\docs\          downloaded statement PDFs (figures trace to page + line)
  engine\              the earlier PowerShell extractor - still used for exchange disclosures + OCR
  START-HERE.html      the earlier static dashboard (still rebuilt by the engine)

KNOWN GAPS (shown in the app)
  - egx.com.eg and saudiexchange.sa block automated access; EGX index membership is read from EGX's
    official review notices (republished copies), so EGX30/EGX70 EWI/EGX100 EWI membership is partial
    (members unchanged since Feb 2025 are not listed). No constituents for TASI, NomuC, FADGI, DFMGI, DJIA.
  - EGX30/TASI long history is not available from Yahoo (latest bar only); Mubasher gives ~3 months.
  - ADX company roster not retrieved (ADX API requires a website token).
  - Statement figures for Egypt come from automatic IR discovery (below); issuers without a findable
    IR page still have prices/profile only.
  - No general web-search API is configured (Brave/Bing need a key; DuckDuckGo challenges bots), so press
    research uses the public search of the publishers in config\research-sources.json plus Google News
    RSS headlines (headline leads only - never used as figures).

AUTOMATIC STATEMENT DISCOVERY (Egypt, no configuration)
  For an EGX company with no entry in config\issuer-sources.json, Extract & Update now:
    1. takes the ISIN-verified company website from the profile step;
    2. crawls its investor pages (Arabic/English links, ir./investors. sub-domains, portals on other
       domains only when the issuer's own site links to them) - app\discovery.py;
    3. picks the latest annual and latest interim financial statements (consolidated preferred);
    4. downloads the PDF to data\docs\<issuer>\, checks the document names the issuer, reads the
       primary statements from the text layer (Windows OCR only for scanned pages, cached), and
       accepts a value only when its column heading resolves to the period - app\statements.py;
    5. checks statement relationships; anything uncertain is stored as "awaiting review", never as a figure.
  The page that listed the documents is saved (Reporting sources panel) and checked first next time;
  unchanged documents (same SHA-256) are not re-read and OCR is not repeated. You can paste an IR or
  report URL in "Reporting sources" as a fallback. Configured URLs still override discovery.
  Evidence of the 27 Nov 2026 test (3 companies): evidence\2026-11-27\ (re-capture: python evidence\capture.py)

RESEARCH, ARABIC FILINGS, RETRY (27 Nov 2026, second session)
  Extract & Update (Egypt) now also runs a "research" step - app\research.py:
    - data provider: S&P Global Market Intelligence figures via stockanalysis.com (annual + quarterly)
      compared with the extracted statements (0.05% rounding tolerance);
    - financial press: Al Borsa News, Amwal Al Ghad (Arabic), Enterprise, Daily News Egypt (English),
      searched in Arabic and English; each article is opened and a figure is kept only with the
      sentence it came from, when that sentence names the company and states the period;
      comparative ("compared with") amounts go to the prior period; forecasts are marked "estimate";
    - each item: source, period, units, publication/observation date, kind (published / calculated /
      estimate) and a check result: consistent / differs (definition) / conflict / new. Conflicts are
      kept and shown, not resolved silently. Add or remove sites in config\research-sources.json.
  Arabic statements: Arabic headings, Arabic-Indic digits, Arabic dates/months, units and right-to-left
  columns are read; the issuer's Arabic name is verified from its own website and the filing's title
  page and stored with that evidence (company header shows "verified Arabic legal name").
  Extractor versions: every filing and figure records the extractor version (now v4). A run re-reads
  saved documents (and cached OCR) whose result was partial / awaiting review / older version.
  "Retry extraction" (company page gap alert, or Financial coverage row) re-runs one filing now.
  Accepted figures are never deleted by a retry: a different later reading marks them "disputed" (?)
  until a validated value replaces them; every change goes to the Corrections log with its reason.
  Acceptance (v4): text-layer values pass unless a statement identity fails; OCR values need a passing
  identity (e.g. assets = liabilities + equity) or the same figure in another filing.
  "Extracted & checked" means automated checks only; "reviewed by a person" is set only from the figure's
  trace drawer (Mark reviewed / Reject).
  Diagnose one filing: python -m app.diagnose <filing_id> [income|balance|cashflow]
  Evidence: evidence\2026-11-27b\ (see INDEX.txt; re-capture: python evidence\capture_b.py)

WHICH COPY AM I LOOKING AT?
  Footer -> "About this installation" shows the build id, server start time, project folder and the
  absolute database path, read from the running server. The footer also shows build + database.
  If a browser tab is older than the running code, a red bar asks you to reload.
  START.cmd works from any folder: it uses its own location, ignores an inherited ERP_DB, and if port
  8765 holds an older copy of THIS app it restarts it; if another program holds the port it says so
  and stops nothing.

IDENTITY, REGISTERED SOURCES AND STATUS (27 Nov 2026, Orascom fix)
  Ticker resolution no longer depends on one provider page. Order of evidence: the issuer's own pages that print
  the listing's ISIN with its ticker/currency (app\identity.py), then provider candidates (symbol search, exchange
  list, distinctive-word search) each verified by the ISIN on the provider's company page, or by exact full name +
  exchange + trading currency on its quote page. Mappings and their evidence are stored in listing.resolution;
  other listings the issuer reports (e.g. Orascom on ADX) are stored as secondary listings.
  Issuers with a registered IR page (config\issuer-sources.json) now also go through the current statement
  extractor ("Extract statements" step); the older engine only locates documents.
  Statements in "$ millions", "USD '000", "AED million" etc. are read with their units (extractor v6).
  A provider price series that is flat or contradicts the verified quote is rejected and not stored.
  Status: a statement counts as extracted only with its core lines (otherwise "partial"); freshness labels come
  from the data's own date and show last check / last success separately; "no data" is never shown as current.
  Tests: python -m unittest discover -s tests -v
  Evidence: evidence\2026-11-27d\DIAGNOSIS.md

SPEED, HISTORY, PRICE REVIEW, GOVERNANCE (27 Nov 2026)
  Registered IR pages (config\issuer-sources.json, Egypt) are listed in Python (app\registered.py) with the
  registration's own rules; the PowerShell engine no longer re-reads PDFs for them. Unchanged documents are skipped by
  extractor version + saved copy; OCR is cached; research (12 h) and governance (14 days) searches are reused.
  Unchanged rerun: Orascom 772 s -> 11 s.
  Scope (beside Extract & Update): "Latest reports" or "Historical range" from-to. A range run queues one best document
  per period, newest first, saves and shows each result as it lands, and skips periods already processed (resumable).
  Price series are reviewed, never deleted: a series is rejected only when independent evidence contradicts it AND
  another signal (unverified symbol, stale provider timestamp, no traded volume, currency) agrees; rejected and
  unresolved series stay stored with reasons and are left out of charts (reasons under the chart).
  Leadership & ownership: issuer governance pages, the latest annual report and dated appointment announcements;
  each entry keeps its evidence page/line and effective or evidence date; "No usable source found in this search"
  when nothing is found.
  Timings per stage: python evidence\run_timings.py <run_id>
  Evidence: evidence\2026-11-28\RESULTS.md


MARKET-WIDE EXTRACTION (28 Nov 2026)
  Market page -> "Extract Market". Choose all companies, companies with missing or outdated data, or companies
  matching the directory's current search / coverage filter; the exchange filter always applies. The dialog shows how
  many companies will be queued before anything starts. Scope: Latest reports (default) or Historical range.
  Each company runs the normal Extract & Update (prices, statements, profile, leadership, research where supported);
  an issuer's other listings get their own price checks while financials are extracted once per issuer.
  "Missing or outdated" (app\jobs.py RULES): prices - no quote, or older than 4 days and not checked today;
  financials - none, a newer filing not extracted, a failed check, or a period >200 days old not checked for 7 days;
  company - profile never / >90 days, leadership never checked.
  The job and every company's progress are in the database (market_job, market_job_item); the company list is
  snapshotted at start. At most 3 companies run at once across all jobs; the disclosure engine runs one at a time and
  OCR two at a time. Requests are paced per source; Retry-After and temporary errors get backoff; a source that answers
  with a bot challenge, asks for a long wait, or fails 3 times in a row is paused for every company (app\net.py) and
  shown in the panel - no repeated requests.
  The panel (bottom right, on every page) shows progress, the companies running and their stage, counts (queued,
  running, successful = updated + checked with no change, incomplete, failed, skipped, cancelled), start and elapsed
  time, and Pause / Resume / Cancel remaining / Retry failed. "Company results" lists every company with links to its
  profile and run, and the job history (who paused / resumed, when).
  Pause: no new company starts; running ones stop at the next stage boundary (everything finished is saved) and go back
  to the queue. Cancel remaining: queued companies are cancelled, finished results stay, running ones finish.
  Retry failed: re-queues the failed and incomplete companies only. After an application restart a running job shows
  "interrupted" with its unfinished companies queued; click Resume. A company already being processed (company page,
  another job) is never started twice.
  Tests: python -m unittest tests.test_market_jobs -v     Evidence: evidence\2026-11-27-market\RESULTS.md

GOLD, CURRENCY, IPOs AND UAE EXCHANGES (28 Nov 2026)
  Every country page has three cards under the header, refreshed in the background on their own schedule (gold
  every 30 min, FX hourly, IPOs every 6 h) and never on a page visit or by company extraction.
  * Gold, per gram in the local currency, purity 24K/22K/21K/18K (default EG 21K, SA 21K, AE 22K, US 24K; the
    choice is remembered). Egypt: iSagha dealer board (buy/sell; eDahab as fallback). UAE: Dubai Jewellery Group
    daily rates when published. Otherwise - and for Saudi Arabia and the USA - a calculated metal value:
    spot (Swissquote bid/ask mid, gold-api.com fallback) / 31.1034768 g x karat/24 x FX, labelled "calculated",
    with its inputs and times. Changes compare only the same source, purity, currency and pricing basis.
  * Currency: always 1 USD = x local. Egypt: CBE official buy/sell (published reference) and a daily composite
    (market observation). Saudi/UAE: official peg plus the daily composite. USA: USD shown as the base currency.
  * IPOs: card -> country IPO page (status filters, definitions) -> offering page (price, size, dates in local
    time, eligibility, documents, sources, related news). Egypt/Saudi/UAE offerings come from
    config\ipo-register.json (official documents where retrievable, otherwise named reports; each with the date it
    was checked); the page flags headlines published after that check. USA: stockanalysis.com calendar, recent and
    withdrawn lists. A failed refresh is shown as a failure, never as "no IPOs".
  UAE: the company directory covers ADX (stockanalysis.com list - ADX's own list is token-protected), DFM and Nasdaq
  Dubai, with an "All UAE" view, exchange cards (roster source, time, completeness, segments, indices) and
  cross-listings (Orascom Construction on ADX) shown under every exchange they trade on, financials shared.
  Company pages: the ownership card is no longer shown (data is still stored and extracted); key indicators use a
  fixed grid with currency, unit, period, change basis and source trace, and mark missing metrics.

ACTIVATING AN UPDATE WITHOUT INTERRUPTING EXTRACTION
  START.cmd restarts an older running copy only when it is idle (no market job running or cancelling, no extraction
  run in progress). While something is running it leaves it alone and says the update is pending.
  ACTIVATE-WHEN-IDLE.cmd waits until the running copy is idle, then restarts it with the current code.
  Test instance: set ERP_PORT=8766 and ERP_EXTRACTION_DISABLED=1 (company/market extraction is refused; jobs can be
  created but no worker starts), point ERP_DB at a database copy, run python -m app --no-auto.
  Tests: python -m unittest tests.test_marketdata -v      Evidence: evidence\2026-11-28-markets\RESULTS.md

PRICES AS AN INDEPENDENT SERVICE, AND THE NOV 2026 REDESIGN (28 Nov 2026)
  Prices no longer come from financial extraction. app/prices.py refreshes every listing of a market (or one
  exchange) plus index levels on its own schedule and on "Refresh prices" (market page):
  * Sources: Yahoo spark, 20 symbols per request, two hosts alternated (Saudi, DFM/Nasdaq Dubai, US; Egypt from
    Yahoo's dated daily closes because its headline quotes are stale); stockanalysis.com exchange lists, one request
    per exchange (ADX, and fallback for the others; these give the session date only, marked as inferred).
    Listings nothing answered are tried one by one afterwards, and roster listings without a ticker are resolved
    gradually (exact or close name on the exchange list, accepted only when the provider profile shows the ISIN).
  * Timings measured: Egypt 260 listings ~10 s (13 requests), UAE 174 ~7 s, Saudi 420 ~18 s, USA 4,505 ~155 s
    (227 requests). Repeated clicks reuse the running job.
  * Change = (latest price - previous session close) / previous close x 100, on the provider's own price basis;
    unknown (never zero) without a meaningful previous close. quote_latest keeps one current observation per
    listing; an older session never overwrites a newer one; a failed request keeps the stored price.
  * Auto-refresh (setting on the market page): every 10 min while the exchange is open (15 for the USA), every
    20 min for two hours after the close, every 6 h when closed; stale markets are refreshed after start-up.
    Exchange hours and weekends: app/tradingcal.py; holidays: config/market-calendar.json (lunar dates approximate).
  * Price history is backfilled separately (only the missing range, with dividends and splits) when a company's
    chart has gaps.
  Financial extraction ("Extract Financials") reads filings, statements, profile and leadership (and research for
  Egypt) and continues when no price provider or ticker mapping is available; afterwards it asks the price
  service to refresh that company's listings.
  Company page: Overview (price, key indicators, chart, statements with a coverage summary, leadership) and
  "Data & sources" (freshness, financial coverage with saved PDFs, extracted lines and retries, filings,
  extraction history, research, reporting sources, all source records). Click "Coverage details, filings and
  retries" next to the statements, or the "Data & sources" tab.
  Directory: sort by daily change (header or Top gainers / Top losers), over the whole filtered set before paging;
  older-session and unavailable changes are listed after the current movers. The (i) next to Change explains it.
  Tests: python -m unittest tests.test_prices -v      Evidence: evidence\2026-11-28-prices\RESULTS.md

COMPANY LISTS: COMPLETE DIRECTORIES AND SEARCH (28 Nov 2026)
  "Refresh company list" (market page, Company list panel) downloads each exchange's list and reconciles it with
  the directory; it also runs weekly on its own. Prices and financial extraction are not touched.
  Sources: US - NasdaqTrader symbol directory (official; Nasdaq, NYSE, NYSE American, NYSE Arca, Cboe BZX, IEX)
  plus SEC company_tickers_exchange.json (issuer CIK; TXSE venue). Egypt - EGX listed-stocks page saved into
  data\inbox (official) and an EGX SMEs page when one is saved there as EGX-SME-<date>.html; Twelve Data and
  stockanalysis.com reference lists. Saudi - Saudi Exchange securities list saved into data\inbox (official).
  UAE - DFM's directory service (official, includes Nasdaq Dubai); ADX from stockanalysis.com and Twelve Data.
  Rules: match on ISIN, else ticker on the venue (US: and CIK); a company the official list lacks is added only
  when two independent current sources agree (one third-party list can carry delisted securities, e.g. Ezz Steel);
  nothing is deleted, a missing row is reported, status changes only on the source's own flag; every issuer has
  one primary listing (its main share class) - this made 1,070 US companies with Class A/B shares visible.
  config\identity-verified.json holds hand-checked identities (ticker, Arabic name, segment, sources).
  Search covers English and Arabic names (letter variants folded), aliases, any listing's ticker and ISIN, and
  ranks the market you are in first.
  Audit: reports\directory-audit-2026-11-28.md (+ .csv); regenerate with python reports\make_directory_audit.py.
