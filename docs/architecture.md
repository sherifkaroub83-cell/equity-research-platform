# Architecture

```text
 browser (app/web: index.html, app.js, app.css, chart.js)
    │  hash routes  #/m/EG  #/c/<issuer>  #/i/<index>  #/compare  #/sims  #/sim/<id>
    ▼
 app/server.py  (FastAPI, 127.0.0.1)  ── JSON API under /api/…
    │
    ├── prices.py ── tradingcal.py           price service: bulk quotes, index levels, history backfill
    ├── activity.py                          volume, traded value, trades: bar merging and repair, share basis, 20-session average
    ├── extract.py ─┬ identity.py            one company run (Extract Financials)
    │               ├ discovery.py / registered.py   find filings (IR pages, registered sources)
    │               ├ statements.py / stmt_rules.py  read statements (text layer, Windows OCR), validate
    │               ├ research.py / governance.py    provider + press cross-checks, leadership
    │               └ providers/legacy_engine.py ──► engine/refresh.ps1 (PowerShell + C#: disclosures, OCR)
    ├── jobs.py                               market-wide extraction queue (market_job, market_job_item)
    ├── rosters.py / markets.py / refdata.py / uae.py   company lists and reconciliation
    ├── marketdata.py / ipos.py               gold, FX, IPO cards
    ├── sim.py                                simulations: wallets, orders, fills, contributions, returns
    ├── newsrank.py / providers/feeds.py      news and announcements
    └── db.py ──► data/research.db (SQLite, WAL)
```

## Processes and loops

One Python process (`python -m app`) runs the web server and several background loops, each in its own thread. Each
loop can be switched off independently:

| Loop | Module | Switch | Schedule |
|---|---|---|---|
| Price service | `prices.py` | `--no-prices` | Trading-calendar driven (10–15 min open, 20 min after close, 6 h closed) |
| Gold / FX / IPOs | `marketdata.py`, `ipos.py` | — | 30 min / 1 h / 6 h |
| Company lists | `rosters.py` | `--no-rosters` | Weekly, or on demand |
| Automatic extraction | `autoextract.py` | `--no-auto` | Stale companies, when idle |
| Market jobs | `jobs.py` | `ERP_EXTRACTION_DISABLED=1` refuses | At most 3 companies at once |
| Simulation | `sim.py` | `--no-sim` | Orders every 30 s; contributions at 00:00 Asia/Riyadh |
| News feeds | `providers/feeds.py` | `--no-feeds` | Periodic |

These services are deliberately separate:
- **Price refresh never reads filings.**
- **Extraction never depends on prices.** It asks the price service for a refresh afterwards.
- **The simulation only reads stored observations.**

## Network access

`app/net.py` paces requests per source, honours `Retry-After`, and backs off on temporary errors. A source that
answers with a bot challenge, asks for a long wait, or fails three times in a row is paused for everyone. The pause is
shown in the UI, and no repeated requests are made. Raw responses are kept under `data/raw/` as an audit trail.

## Data model (main tables)

| Area | Tables |
|---|---|
| Issuers and listings | `issuer`, `listing` (one primary listing per issuer; `resolution` keeps the ticker evidence) |
| Prices | `quote` (observations), `quote_latest` (one current observation per listing, with check and success times), price history |
| Filings and figures | `filing`, `fin_fact` (value, units, period, source page and line, extractor version, status), corrections log |
| Runs and jobs | `extraction_run`, `market_job`, `market_job_item` |
| Simulation (`sim.SCHEMA`) | `sim_profile`, `sim_wallet_m`, `sim_ledger`, `sim_order`, `sim_trade`, `sim_position`, `sim_contrib_m`, `sim_corp`, `sim_snapshot`, `sim_audit` |
| Key/value state | `kv` (for example the one-time legacy import flag) |

The schema is created and migrated in `db.init()` (additive and idempotent).

## Front end

There is no framework and no build step. `app.js` renders each route from JSON API responses, section by section,
with skeleton states, so a page appears before its slow parts load. Charts are drawn by `chart.js`, a small
dependency-free SVG chart. Country flags are local SVG files in `app/web/flags/`.

## The older engine

`engine/` (Windows PowerShell 5.1 scripts in `engine/lib/`; `engine/src/` holds a C# port of the dashboard builder and Refresh Center that the scripts do not need) was the first version of the desk. It still provides:
- exchange disclosure listings for Saudi Arabia and the UAE;
- OCR of scanned PDFs.

The Python app calls it through `app/providers/legacy_engine.py`. It keeps its working files in `data/issuers/`,
`data/listings/` and `config/tracked.json`, and can render a static dashboard to `data/dashboard/START-HERE.html`.
