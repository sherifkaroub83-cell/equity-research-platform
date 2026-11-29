# Equity Research Desk

A local research desk for listed companies in **Egypt, Saudi Arabia, the UAE and the United States**.
It runs on your own Windows PC as a small web application. Prices, index levels, company lists, filings, extracted
financial statements and news go into a single SQLite database on your disk. Every number keeps its source, its
observation time and how it was obtained.

The desk also includes **named investment simulations**: virtual wallets per market, simulated orders that fill only
against price observations made after you submit them, monthly top-ups and a ledger you can audit.

> Virtual money only. Nothing in this application places real orders, and none of it is investment advice.

![Home: markets, index levels and recent extraction runs](docs/images/home.png)

## Contents

- [What it covers](#what-it-covers)
- [Screenshots](#screenshots)
- [Requirements](#requirements)
- [First-time setup](#first-time-setup)
- [Start, stop and restart](#start-stop-and-restart)
- [Using the desk](#using-the-desk)
- [Where your data lives](#where-your-data-lives)
- [Configuration](#configuration)
- [Limitations](#limitations)
- [Repository map](#repository-map)
- [Development and tests](#development-and-tests)
- [Documentation](#documentation)

## What it covers

| Market | Exchanges | Company list sources | Prices |
|---|---|---|---|
| Egypt | EGX (main market and SMEs) | EGX listed-stocks page, EGX SME page (saved from a browser), reference lists | EGX market watch (official, about 15 min delayed), Mubasher, Yahoo, stockanalysis.com |
| Saudi Arabia | Tadawul main market, Nomu | Saudi Exchange securities list (saved from a browser) | Yahoo, stockanalysis.com |
| UAE | ADX, DFM, Nasdaq Dubai | DFM directory service; ADX from reference lists | Yahoo, stockanalysis.com |
| United States | NYSE, Nasdaq, NYSE American and other venues | NasdaqTrader symbol directory, SEC company tickers | Yahoo, stockanalysis.com |

What the desk can do:

- **Market pages.** Index cards, gold per gram in local currency, the US dollar exchange rate, IPOs, and a sortable,
  searchable company directory with daily change.
- **Price service.** Refreshes every listing of a market in bulk, on a schedule set by the trading calendar or on
  demand. It is independent of financial extraction.
- **Company research.** One click runs identity resolution, filings, statements, profile, leadership and press
  research, and the run shows its progress live. Statement figures trace back to the document, page and line.
  Arabic filings are supported, and scanned pages are read with Windows OCR.
- **Market-wide extraction.** Queues every company in a market, or only those with missing or outdated data. Jobs
  can be paused, resumed, cancelled and retried, and they survive restarts.
- **Comparison.** Companies side by side on equivalent fiscal periods, with ratios computed one way for all.
- **Named simulations.** Per-market wallets, market, limit and stop orders, conversions with visible rates, monthly
  contributions, a positions and portfolio view, and an audit trail.

## Screenshots

| | |
|---|---|
| ![Egypt market page](docs/images/market-egypt.png) | ![Company page](docs/images/company.png) |
| **Market page.** Price freshness and refresh control, index cards, gold, the US dollar rate and IPOs | **Company page.** Verified identity, session-aware quote, key indicators traced to filings |
| ![EGX 30 index page](docs/images/index.png) | ![Comparison of three Saudi telecoms](docs/images/compare.png) |
| **Index page.** Level history with its sources, plus constituents | **Comparison.** Fiscal-year figures in each company's reporting currency |

![Simulation dashboard with four market wallets](docs/images/simulation-dashboard.png)

*Simulation dashboard: one wallet per market in its own currency, totals reported in a currency you choose.*

The screenshots come from a test instance running on a copy of a working database.

## Requirements

| | Version | Notes |
|---|---|---|
| Windows | 10 or 11 | Windows PowerShell 5.1 (built in) runs the older disclosure engine; Windows OCR reads scanned PDF pages |
| Python | 3.10 or newer (tested on 3.12) | Must be on `PATH` (tick *Add python.exe to PATH* in the installer) |
| Python packages | see [requirements.txt](requirements.txt) | FastAPI, Uvicorn, httpx, BeautifulSoup, lxml, pypdf, pypdfium2, psutil, tzdata. `START.cmd` installs them on first run |
| Browser | any current browser | The app opens in your default browser |
| Internet access | — | Market data comes from public sources. No API keys are needed |
| Node.js 22+ | optional | Only for the browser-check scripts in `scripts/browser/` |

## First-time setup

```bat
git clone https://github.com/sherifkaroub83-cell/equity-research-platform.git
cd equity-research-platform
START.cmd
```

On the first start:

1. `START.cmd` checks for Python and installs the packages in `requirements.txt` with `pip install --user` if any are
   missing.
2. The app copies the starting data in `data/seed/` into place:
   - the company lists of nine exchanges;
   - nine sample issuers;
   - a stc/Mobily snapshot.

   It also copies `config/tracked.example.json` to `config/tracked.json`. Existing files are never overwritten.
3. It creates `data/research.db` and imports that data with its original dates and sources.
4. Background services start:
   - company lists are refreshed weekly;
   - prices follow each exchange's trading hours;
   - gold, FX and IPOs follow their own schedules;
   - news feeds are read.

   A fresh database therefore fills itself over the first minutes. Financial statements are extracted when you ask
   for them, per company or per market.

Optionally, open [config/settings.json](config/settings.json) and replace the placeholder contact address in
`secUserAgent` with your own, because SEC asks automated clients to identify themselves.

To use a virtual environment instead of `pip install --user`:

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m app
```

## Start, stop and restart

| Action | How |
|---|---|
| **Start** | Double-click `START.cmd`. The desk opens at **http://127.0.0.1:8765/**. `START.cmd` works from any folder because it always uses its own location and that copy's `data\research.db` |
| **Stop** | Close the console window titled *Equity Research Desk* |
| **Restart** | Run `START.cmd` again. If an older copy of this app holds port 8765 and is idle, it is restarted with the current code. If an extraction is running it is left alone and the update stays pending |
| **Restart when idle** | Run `scripts\ACTIVATE-WHEN-IDLE.cmd`. It waits until no extraction is running, then restarts |
| **Different port** | Run `set ERP_PORT=8766` and then `START.cmd` |

Options are passed through to the app, for example `START.cmd --no-browser`:

| Option | Effect |
|---|---|
| `--no-browser` | Do not open a browser window |
| `--no-auto` | No automatic background extraction |
| `--no-prices` | No scheduled price refresh |
| `--no-rosters` | No weekly company-list refresh |
| `--no-sim` | No simulation order evaluation or contributions |
| `--no-feeds` | No news-feed polling |
| `--when-idle` | Wait for a running copy to become idle before replacing it |

The footer's *About this installation* panel shows which copy, build and database the page is talking to.

## Using the desk

The sidebar holds **Markets** (Egypt, Saudi Arabia, UAE, USA), **My Simulations**, **Comparison**, **Activity** and
**Sources & coverage**. Press `/` anywhere to search companies by English or Arabic name, ticker, ISIN or index.

**Markets.**
- A market page shows how many prices are current, from an older session or missing, then the index cards and the
  gold, US dollar and IPO cards.
- Below those comes the company directory. It can be sorted by daily change over the whole filtered set.
- *Refresh company list* reconciles the directory with each exchange's official list. Nothing is deleted. Missing
  rows are reported.
- For Egypt's SME board and Saudi Arabia, the exchange blocks automated access: save the exchange page from your
  browser into `data\inbox\` and the next refresh reads it. See the [user guide](docs/user-guide.md#company-lists).

**Price refresh.** *Refresh prices* updates every listing of the market, plus index levels, in a few bulk requests.
Auto-refresh (a toggle on the market page) runs:

| When | How often |
|---|---|
| Exchange open | every 10 min (15 min for the USA) |
| Two hours after the close | every 20 min |
| Market closed | every 6 h |

Each quote shows its session, source time and the time it was last checked. Change always means *versus the
previous session's close*.

**Company research.**
- Open a company and press **Extract Financials**. The run resolves the identity, finds filings, reads statements,
  updates the profile and leadership and, for Egypt, cross-checks figures against a data provider and the financial
  press.
- Progress shows in a side panel while you keep browsing.
- *Scope* chooses the latest reports or a historical range.
- The *Data & sources* tab lists every filing, extracted line, retry and source record. Clicking a figure opens its
  trace: document, page, line and check result.

**Market extraction.**
- *Extract Financials…* on a market page queues all companies, only those with missing or outdated data, or the
  current directory filter. The count is shown before anything starts.
- The job panel (bottom right) shows progress per company, with Pause, Resume, Cancel remaining and Retry failed.
- At most three companies run at once, and sources that push back are paused rather than retried.

**Comparison.**
- Add companies with *+ Compare* on a company page, or search on the Comparison page.
- Figures are aligned on fiscal years and shown in each company's reporting currency.
- Click a value to open its document.

**Named simulations.**
- *My Simulations → New* opens a four-step setup: markets, budgets and optional monthly top-ups, name and
  conditions, review.
- Nothing is funded until **Start Simulation**.
- On a company page, *Trade* opens an order ticket for the simulation shown in the header chip.
- Orders fill only against a price observation made after submission.
- Each market has its own wallet. A USD-quoted listing needs a USD sub-balance, funded by an explicit conversion.

See [docs/simulation.md](docs/simulation.md) for the exact rules.

## Where your data lives

Everything the app writes stays inside the project folder and is **not** in Git:

| Path | Contents |
|---|---|
| `data/research.db` | The SQLite database: prices, filings, figures, runs, jobs, simulations |
| `data/docs/`, `data/raw/` | Downloaded filings (PDF) and the raw copy of every provider response (audit trail) |
| `data/cache/`, `data/logs/` | OCR cache, run logs |
| `data/inbox/` | Exchange pages you saved from a browser for the company-list refresh |
| `data/listings/`, `data/issuers/`, `data/snapshot/` | Working files of the older disclosure engine (seeded from `data/seed/`) |
| `data/dashboard/START-HERE.html` | Static dashboard regenerated by the older engine |
| `config/tracked.json` | The engine's list of tracked companies (seeded from `config/tracked.example.json`) |
| `backups/` | Backups you or a migration made |

**Backup.**
1. Stop the app (close its window).
2. Copy `data\research.db` and, if you want the downloaded filings, `data\docs\`.

While the app is running, the database is in WAL mode. A plain file copy can therefore miss recent writes: stop it
first, or use SQLite's online backup. Details are in [docs/operations.md](docs/operations.md#backup-and-restore).

## Configuration

All configuration is in `config/` and is versioned. None of it holds credentials.

| File | Purpose |
|---|---|
| `settings.json` | SEC user-agent contact (replace the placeholder address) |
| `providers.json` | Enable or disable data providers; per-market priority for quotes and history |
| `issuer-sources.json` | Registered investor-relations pages for statement PDFs (Egypt) |
| `issuer-pages.json` | Official leadership and ownership pages |
| `index-sources.json` | Official EGX index review notices |
| `identity-verified.json` | Hand-checked identities: ticker, Arabic name, segment |
| `research-sources.json` | Financial press sites searched by the research step |
| `feeds.json` | RSS and Atom news feeds |
| `ipo-register.json` | IPO register for Egypt, Saudi Arabia and the UAE, with dated sources |
| `market-calendar.json` | Exchange holidays |
| `tracked.example.json` | Starting list for the older engine's tracked companies |

Environment variables:

| Variable | Effect |
|---|---|
| `ERP_PORT` | Port to serve on (default 8765) |
| `ERP_DB` | Use another database file, for example a test copy. `START.cmd` clears it, so `START.cmd` always uses its own database |
| `ERP_EXTRACTION_DISABLED=1` | Refuse company and market extraction (for test instances) |

No API keys or accounts are required. The app only uses public, keyless sources.

## Limitations

- **Prices are delayed and sometimes end-of-day.**
  - Egypt's official market watch is about 15 minutes behind.
  - Yahoo quotes are typically 15–20 minutes delayed.
  - stockanalysis.com exchange lists give the session date only, and those prices are labelled *inferred*.
  - A quote is marked *older session* when it does not belong to the current one.
  - A missing price is shown as missing, never as zero.
- **Some exchanges block automated access.**
  - egx.com.eg and saudiexchange.sa answer bots with challenges, so their official lists are read from pages you save
    in a browser.
  - ADX's own list requires a website token, so ADX comes from reference lists.
- **Index constituents are partial.**
  - EGX index membership is rebuilt from official review notices, so long-standing members can be missing.
  - TASI, Nomu, FADGI, DFMGI and the Dow Jones have no constituent lists.
- **Short index history.** EGX30 and TASI long history is not available from free sources (about three months from
  Mubasher).
- **Financial statements are extracted only where filings can be found.** This means IR pages for Egypt, exchange
  disclosures for Saudi Arabia and the UAE, and SEC for the USA. Anything uncertain is stored as *awaiting review*,
  never as a figure.
- **Windows only.** OCR uses the Windows OCR engine, and the older disclosure engine is PowerShell.
- **Single user, local.** The server listens on 127.0.0.1 only and has no authentication.

The full list, with the reasons, is in [docs/data-sources.md](docs/data-sources.md).

## Repository map

```text
START.cmd                Windows entry point (start / restart the desk)
requirements.txt         Python dependencies
app/                     The application (Python, FastAPI + SQLite)
  __main__.py            Server start-up, single-instance handling, background services
  server.py              HTTP API
  db.py                  Schema, migrations, database helpers
  prices.py, tradingcal.py   Price service and trading calendar
  extract.py, statements.py, discovery.py, research.py   Financial extraction pipeline
  jobs.py                Market-wide extraction jobs
  rosters.py             Company-list reconciliation
  sim.py                 Investment simulation engine
  providers/             One module per data source
  web/                   Front end (vanilla JS/CSS single-page app, SVG flags)
engine/                  Older PowerShell + C# disclosure engine, still used for exchange disclosures and OCR
config/                  Versioned configuration (no credentials)
data/seed/               Starting data copied into data/ on first start (the rest of data/ is local only)
scripts/                 Utilities: legacy engine launchers, restart-when-idle, browser checks, dev helpers
tests/                   Automated tests (unittest)
docs/                    Guides, reports, verification evidence, archive, README images
```

## Development and tests

```bat
rem all tests (isolated temporary databases; the live database is never touched)
python -m unittest discover -s tests -v

rem one area
python -m unittest tests.test_sim -v

rem a test instance on a copy of the database, extraction disabled
set ERP_PORT=8766
set ERP_EXTRACTION_DISABLED=1
set ERP_DB=D:\copies\research.db
python -m app --no-auto --no-prices --no-rosters --no-sim --no-browser
```

Browser checks drive the real app through Chrome's DevTools protocol (`scripts/browser/cdp.mjs`). See
[docs/development.md](docs/development.md).

## Documentation

| Document | For |
|---|---|
| [docs/user-guide.md](docs/user-guide.md) | Using every part of the desk in detail |
| [docs/operations.md](docs/operations.md) | Running, restarting, test instances, backups, migrations, data locations |
| [docs/architecture.md](docs/architecture.md) | How the pieces fit together |
| [docs/data-sources.md](docs/data-sources.md) | Every source, what it gives, delays and known gaps |
| [docs/simulation.md](docs/simulation.md) | Simulation rules: execution, wallets, contributions, returns |
| [docs/development.md](docs/development.md) | Tests, browser checks, conventions |
| [docs/reports/](docs/reports/) | Dated audit and verification reports |
| [CLAUDE.md](CLAUDE.md) | Working rules for AI coding agents and maintainers |

No license has been chosen for this repository yet. All rights are reserved by the owner until one is added.
