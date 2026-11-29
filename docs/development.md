# Development

See [CLAUDE.md](../CLAUDE.md) for the rules that protect the running installation and its data.

## Setup

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Run from the repository root with `python -m app` (options: `--no-browser --no-auto --no-prices --no-rosters --no-sim
--no-feeds --when-idle`).

## Tests

```bat
python -m unittest discover -s tests -v
```

| Suite | Covers |
|---|---|
| `test_regressions.py` | Statement extraction rules, units, periods, identity. Some cases need a local PDF under `docs/evidence/2026-11-27d/docs/` and are skipped without it |
| `test_market_jobs.py` | Market-wide extraction queue: selection rules, pause, resume, cancel, retry, restart recovery |
| `test_market_page.py` | Market page API, directory queries, coverage counts |
| `test_marketdata.py` | Gold, FX, IPO cards |
| `test_prices.py` | Price service, quote states, trading calendar, change calculation |
| `test_rosters.py` | Company-list reconciliation |
| `test_sim.py` | Simulation engine: setup, Start idempotency, fills, wallets, contributions, isolation, migration |

Each suite points `db.DB_PATH` at a temporary database, so the tests never touch `data/research.db`. Tests that would
need the network use fixtures or deterministic test quotes (provider `test-sim`).

## Diagnostics

```bat
python -m app.diagnose <filing_id> [income|balance|cashflow]   rem how one filing was read
python scripts\dev\run_timings.py <run_id>                     rem per-stage timings of a run
python scripts\dev\market_state.py <name>                      rem facts, filings and runs of matching Egyptian issuers
```

The `scripts\dev` helpers open the database read-only.

## Browser checks

`scripts/browser/cdp.mjs` drives Chrome through the DevTools protocol. It needs Node.js 22 or newer and no npm
packages. It expects Playwright's Chromium build under `%LOCALAPPDATA%\ms-playwright\`. Change the `CH` constant in
the script to use another Chrome.

```bat
node scripts\browser\cdp.mjs launch
set CDP_APP=http://127.0.0.1:8766/
node scripts\browser\cdp.mjs run steps.json docs\evidence\2026-12-01-topic
```

A steps file is a JSON list. Supported steps:

| Step | Example |
|---|---|
| Set the viewport | `{"viewport":[1440,900]}` |
| Open a route | `{"open":"#/m/EG"}` |
| Reload | `{"reload":true}` |
| Wait for a condition | `{"until":"js expression","timeout":30000}` |
| Wait a fixed time | `{"wait":1000}` |
| Click | `{"click":"css selector"}` |
| Type | `{"type":["css","text"]}` |
| Evaluate and log | `{"eval":"js","label":"…"}` |
| Screenshot | `{"shot":"name"}` |

Run browser checks against a **test instance** (see [operations.md](operations.md#test-instance)), not against the
live installation. Check layouts at 1440, 1024, 768 and 390 px wide.

The `capture*.py` scripts in `scripts/browser/` are earlier Playwright captures, kept so the dated evidence folders can
be regenerated.

## Evidence and reports

- `docs/evidence/<date>-<topic>/` holds the screenshots and check output of a verification. Checks against the live
  installation (`*-live`) and third-party documents (`*/docs/`) stay local.
- `docs/reports/` holds dated audit and design reports. `make_directory_audit.py` regenerates the directory audit.

## README images

`docs/images/` holds the README screenshots. Recapture them from a test instance on a database copy. Before taking the
screenshots, hide the footer (it shows the database path) and the job panel, and use a neutral simulation name.
