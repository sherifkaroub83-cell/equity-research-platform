# CLAUDE.md — working on the Equity Research Desk

Guidance for AI coding agents and maintainers. Read this before changing code, data or the running installation.
User-facing documentation is in [README.md](README.md) and [docs/](docs/).

## Purpose and architecture

This is a local, single-user equity research application for Egypt (EGX), Saudi Arabia (Tadawul and Nomu), the UAE
(ADX, DFM and Nasdaq Dubai) and the USA. It stores prices, index levels, company lists, filings, extracted statements,
research and simulations in one SQLite database. Every value carries its source, observation time and method.

| Part | Where | Notes |
|---|---|---|
| Entry point | `START.cmd` → `python -m app` → [app/__main__.py](app/__main__.py) | Single-instance handling on port 8765, background services, `--no-*` flags |
| HTTP API | [app/server.py](app/server.py) | FastAPI, serves `app/web/` as static files; binds 127.0.0.1 only |
| Database | [app/db.py](app/db.py) | SQLite in WAL mode, `data/research.db`; schema and additive migrations in `db.init()` |
| Front end | `app/web/` (`index.html`, `app.js`, `app.css`, `chart.js`, `flags/`) | Vanilla JS single-page app with hash routes `#/m/EG`, `#/c/<issuer>`, `#/i/<index>`, `#/compare`, `#/sims`, `#/sim/<id>` |
| Providers | `app/providers/` | One module per source; switches and priority in `config/providers.json` |
| Price service | [app/prices.py](app/prices.py), [app/tradingcal.py](app/tradingcal.py) | Bulk quote refresh, session-aware quote states |
| Extraction | `extract.py`, `discovery.py`, `statements.py`, `stmt_rules.py`, `research.py`, `governance.py`, `identity.py`, `registered.py` | One company run; `jobs.py` queues market-wide runs |
| Company lists | [app/rosters.py](app/rosters.py), `markets.py`, `refdata.py`, `uae.py` | Reconciliation against official lists |
| Simulation | [app/sim.py](app/sim.py) | Named simulations, wallets, orders, fills, contributions |
| Legacy engine | `engine/` (PowerShell 5.1 + C#) | Still active: exchange disclosures and OCR. Driven by `app/providers/legacy_engine.py` and `scripts/REFRESH*.cmd` |
| Tests | `tests/` | `unittest`; each suite uses its own temporary database |

## Repository root and the active installation

- The repository root is the folder that contains `START.cmd`. Every launcher resolves paths from its own location.
  Never hard-code an absolute path, and never depend on a sibling worktree or another checkout.
- The user's working installation is the main checkout of this repository. Its `data/research.db` is real user data:
  prices, months of extraction results and simulations. Treat it as production.
- Other worktrees or copies may exist next to it. Before you run or inspect anything, check which copy you are in:
  `git rev-parse --show-toplevel`, and the footer's *About this installation* panel, which shows the project folder and
  absolute database path.

## Commands

```bat
START.cmd                                         rem start or restart (port 8765)
python -m unittest discover -s tests -v           rem all tests
python -m unittest tests.test_sim -v              rem one suite
python -m app.diagnose <filing_id> income         rem inspect one filing's extraction
python scripts\dev\run_timings.py <run_id>        rem per-stage timings of a run (read-only)
python scripts\dev\market_state.py <name>         rem facts, filings and runs of Egyptian issuers matching a name (read-only)
node scripts\browser\cdp.mjs launch               rem headless Chrome for browser checks
set CDP_APP=http://127.0.0.1:8766/ & node scripts\browser\cdp.mjs run steps.json out\
```

A test instance must never touch the user's database:

```bat
set ERP_PORT=8766
set ERP_EXTRACTION_DISABLED=1
set ERP_DB=<path to a COPY of research.db>
python -m app --no-auto --no-prices --no-rosters --no-sim --no-feeds --no-browser
```

Make the copy with SQLite's backup API, opening the source read-only (`file:...?mode=ro`). Do not copy the file while
the app is writing.

## Before changing code or restarting

1. **Check for active work in the running installation.** Look for running market jobs (`market_job` with status
   `running` or `cancelling`), extraction runs in progress (`extraction_run` without `finished_at`), price jobs, roster
   checks and pending simulation orders. Through the API: `/api/jobs`. Read-only SQL is fine.
2. **Do not restart a busy app.** `START.cmd` already refuses to replace a busy copy. Use
   `scripts\ACTIVATE-WHEN-IDLE.cmd` or `python -m app --when-idle` so the restart waits.
3. **Prepare structural changes separately.** If moving files would disrupt running jobs, work in a separate
   worktree or test instance first.
4. **Never create, submit or cancel simulation orders, deposits or settings in the live database** as part of a
   check. Use a test instance or the `is_test` profiles in `tests/test_sim.py`.

## Migrations and backups

- Schema changes are **additive** and live in `db.init()`: new tables, and `ALTER TABLE ... ADD COLUMN` guarded by
  a column check. They must be idempotent and safe to run on every start.
- **Back up first.** Before any migration that rewrites or relabels existing rows (such as the simulation v1 → v2
  migration), back up the database with the SQLite backup API into `backups/<date>-<purpose>/`. Do the same before any
  bulk change to files in `data/`.
- Data migrations must be repeatable and must never delete user records. Relabel and audit instead.
- `backups/` is ignored by Git and can be large. Never delete backups without the user's approval.

## Keep the three services separate

- **Price refresh** (`prices.py`) updates quotes and index levels only. It does not read filings.
- **Financial extraction** (`extract.py` and the job queue) reads filings, statements, profile, leadership and
  research. It must keep working when no price provider or ticker mapping is available. Afterwards it may *ask* the
  price service to refresh that company.
- **Simulation** (`sim.py`) reads stored price observations and never fetches prices itself, except to request a
  refresh for listings with pending orders while their market is open. Opening a page never evaluates orders.
- Each service has its own loop, its own flag (`--no-prices`, `--no-auto`, `--no-sim`) and its own tests. Do not
  couple them.

## Data rules

- **Currency.** Store the currency the source reports. Statement figures keep the filing's reporting currency, and
  quotes keep the listing's trading currency. Convert only for display or reporting, and show the rate, its source and
  its date.
- **Scale.** Read units from the statement heading ("EGP '000", "$ millions", "AED million"). Store values with their
  units resolved, and never guess a scale.
- **Period.** A value is accepted only when its column heading resolves to a period. Note interim versus annual,
  year-to-date versus quarter, and consolidated versus standalone. Comparative columns belong to the prior period.
- **Provenance.** Every figure keeps source, document, page and line, extractor version, and whether it is
  published, calculated or an estimate. Headlines are leads, never figures.
- **Freshness.**
  - Label data with its own observation or session date, and keep *last checked* separate from *last success*.
  - "No data" is never shown as current.
  - A missing price or change is unknown, never zero.
  - Change is always versus the previous session's close.
- **Trading activity.** Rules are in `app/activity.py` and `docs/data-sources.md`.
  - Share volume, traded value (with its currency) and trade count are separate fields, each taken from the source.
    Never compute traded value as price × volume.
  - Session totals are cumulative snapshots: keep each one, display the latest, and never add them together.
  - Bars carry their basis (*as traded* or *split-adjusted at retrieval*). Convert for display, and never rewrite a
    stored bar for a split.
- **Uncertainty.**
  - Anything uncertain is stored as *awaiting review* or *disputed*.
  - Accepted figures are never deleted by a retry.
  - Corrections go to the corrections log with a reason.
  - Price series are reviewed and flagged, never silently deleted.
- **Identity.** Resolve tickers by ISIN evidence first. Store the evidence in `listing.resolution`.

## Simulation invariants

- **Isolation.** Simulations are isolated from each other, and each wallet belongs to one market in that market's
  currency. Money never moves between wallets implicitly. Conversions are explicit and show their rate, sources and
  spread.
- **Single transactions.** Orders, cancellations, fills, conversions and Start run under one lock inside one database
  transaction. Concurrent requests must not spend the same cash or sell the same shares.
- **Idempotency.**
  - Submissions are idempotent per ticket key.
  - Start funds each wallet once (`<sim>:initial:<currency>`).
  - Contributions are keyed `profile:currency:YYYY-MM`.
  - Corporate actions are recorded once.
- **Fills** use only observations made after submission, in the listing's trading currency, and store the quote id,
  time, provider, rule and fees.
- **The ledger is the source of truth.** Wallet balances must equal the ledger sum. Positions must equal the trade
  history. Net worth is cash plus holdings, and reserved cash is never counted twice.
- **Settings changes apply prospectively** and are written to `sim_audit`.

## UI conventions and verification

- **Plain vanilla JS and CSS.** No framework and no build step. Design tokens are CSS variables in `app.css`. Pages
  load section by section from saved data, with skeleton states. Expensive work never runs on page load.
- **Data labels.**
  - Show source, time and basis next to the number, for example "price date 29 Nov · mubasher".
  - Explain gaps in the UI rather than hiding them.
- **Accessibility.**
  - Keyboard focus must be visible and buttons need labels.
  - The sidebar collapses to an icon rail with tooltips (Ctrl+[).
  - Below 900 px the sidebar is a drawer.
- **Verify UI changes in a real browser** on a test instance: `scripts/browser/cdp.mjs` with a steps file, and
  screenshots at 1440, 1024, 768 and 390 px wide. Check for overlap and horizontal scroll. Keep evidence under
  `docs/evidence/<date>-<topic>/`. Checks against the live installation go in a `-live` folder, which is not versioned.
- **Screenshots must not show** personal paths, account names, credentials or the footer's database path. Hide the
  footer and the job panel when capturing images for docs.

## Generated and local-only files (never commit)

- **Runtime data.** Everything in `data/` except `data/seed/`:
  - the database and its `-wal`/`-shm` files;
  - filings, raw responses, OCR cache and logs;
  - inbox pages;
  - engine output (`data/issuers`, `data/listings`, `data/snapshot`);
  - the generated dashboard `data/dashboard/START-HERE.html`.
- **Engine state.** `config/tracked.json`, which the legacy engine rewrites. The versioned seed is
  `config/tracked.example.json`.
- **Backups.** `backups/`.
- **Credentials and local settings.** `.env`, `.claude/settings.local.json`.
- **Local evidence.** `docs/evidence/*-live/` and third-party documents under `docs/evidence/*/docs/`.

`importer.materialize_seed()` copies `data/seed/` and `config/tracked.example.json` into place on first start and
never overwrites existing files. To change what a fresh clone starts with, edit `data/seed/`.

## Git practice

- `main` is the default branch on GitHub. Commit with descriptive messages that say what changed for the user.
- **Review changes one by one before staging**, especially anything under `data/`, `config/` or `docs/evidence/`.
  The legacy engine modifies `config/tracked.json` and `data/` during normal use, and those files must stay untracked.
- Use `git rm --cached` to stop tracking files that should be local. That keeps the user's copy. Never rewrite
  history, never force-push, and never change repository visibility or licensing.
- No license has been chosen. Leave that decision to the owner.
- A folder name such as "to delete" is not authorization to delete. Archive into `docs/archive/` and ask.

## Documentation

| Topic | File |
|---|---|
| Overview, setup, use | [README.md](README.md) |
| Detailed user guide | [docs/user-guide.md](docs/user-guide.md) |
| Operations: start, restart, test instances, backup, migrations | [docs/operations.md](docs/operations.md) |
| Architecture | [docs/architecture.md](docs/architecture.md) |
| Sources, delays, known gaps | [docs/data-sources.md](docs/data-sources.md) |
| Simulation rules | [docs/simulation.md](docs/simulation.md) |
| Tests and browser checks | [docs/development.md](docs/development.md) |
| Dated reports and evidence | `docs/reports/`, `docs/evidence/` |
| Older engine and unreviewed files | `docs/archive/` |
