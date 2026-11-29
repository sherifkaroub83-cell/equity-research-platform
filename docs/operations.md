# Operations

Running, restarting, testing and backing up an installation of the Equity Research Desk.

## Starting

`START.cmd` (repository root) does the following:

1. It changes to its own folder and clears any inherited `ERP_DB`, so it always uses *this* copy's
   `data\research.db`. You can run it from any working directory, or from a shortcut.
2. It checks that Python is on `PATH`.
3. It installs `requirements.txt` with `pip install --user` if a package is missing.
4. It runs `python -m app` with any options you pass, for example `START.cmd --no-browser`.

**On start-up** the app:

1. Checks port 8765 (or `ERP_PORT`):

   | What holds the port | What happens |
   |---|---|
   | An older copy of **this** app | It is restarted, but only if it is idle |
   | Another program | Nothing is stopped; the app says so and exits |

2. On first start, copies `data/seed/` into place and imports it (see [Fresh installation](#fresh-installation)).
3. Runs the additive schema migrations in `db.init()`.
4. Starts the background services. Each has its own switch:

   | Service | Switch |
   |---|---|
   | Automatic extraction of stale companies | `--no-auto` |
   | News feeds | `--no-feeds` |
   | Price service | `--no-prices` |
   | Simulation evaluation and contributions | `--no-sim` |
   | Weekly company-list refresh | `--no-rosters` |

5. Opens the browser (unless `--no-browser`).

The server listens on `http://127.0.0.1:<port>/` only.

## Stopping and restarting

- **Stop:** close the console window. Running extraction stops at once. Jobs are stored in the database and show as
  *interrupted* next time, with their unfinished companies queued. Click *Resume*.
- **Restart with new code:** run `START.cmd` again. If an extraction or market job is running, the running copy is
  left alone and the update stays pending.
- **Restart as soon as it is idle:** run `scripts\ACTIVATE-WHEN-IDLE.cmd`, or `python -m app --when-idle`. It waits
  until no market job is running or cancelling and no extraction run is in progress, then restarts.

Before restarting by hand, check for active work:

```bat
curl http://127.0.0.1:8765/api/jobs
```

The *Activity* page lists running extraction runs.

## Test instance

A second instance on a copy of the database, with extraction disabled:

```bat
python -c "import sqlite3; s=sqlite3.connect('file:data/research.db?mode=ro', uri=True); d=sqlite3.connect(r'D:\copies\research.db'); s.backup(d)"
set ERP_PORT=8766
set ERP_EXTRACTION_DISABLED=1
set ERP_DB=D:\copies\research.db
python -m app --no-auto --no-prices --no-rosters --no-sim --no-feeds --no-browser
```

With `ERP_EXTRACTION_DISABLED=1`, company and market extraction requests are refused. Jobs can still be created, but
no worker starts. Never point a test instance at the live database.

## Fresh installation

A fresh clone contains code, configuration and `data/seed/`. It has no database and no downloaded documents. On first
start, `app/importer.py`:

1. Copies seed files into place:
   - `data/seed/listings/` → `data/listings/` (nine exchanges);
   - `data/seed/issuers/` → `data/issuers/` (nine sample issuers);
   - `data/seed/snapshot/` → `data/snapshot/`;
   - `config/tracked.example.json` → `config/tracked.json`.

   A file that already exists is never overwritten.
2. Creates `data/research.db` and imports the listings, issuer documents, snapshot and run log, keeping their original
   dates and sources. A database flag records that this import ran, so it runs once.
3. The background services then fill the database:
   - company lists from official sources;
   - prices;
   - index levels;
   - gold, FX and IPOs;
   - news.

## Data locations

| Path | Contents | Versioned |
|---|---|---|
| `data/research.db` (+ `-wal`, `-shm`) | The database | no |
| `data/docs/<issuer>/` | Downloaded statement PDFs | no |
| `data/raw/` | Raw copy of every provider response | no |
| `data/cache/` | OCR and request caches | no |
| `data/inbox/` | Exchange pages saved from a browser | no |
| `data/logs/`, `data/runs.jsonl`, `data/status.json` | Logs and legacy engine run log | no |
| `data/listings/`, `data/issuers/`, `data/snapshot/` | Legacy engine working files | no (seeded from `data/seed/`) |
| `data/dashboard/START-HERE.html` | Legacy engine's static dashboard | no |
| `config/tracked.json` | Legacy engine's tracked-company list | no (seeded from `config/tracked.example.json`) |
| `data/seed/` | Starting data for a fresh clone | **yes** |
| `config/*.json` (others) | Configuration | **yes** |
| `backups/` | Backups | no |

## Backup and restore

The database uses WAL mode. Back it up in one of two ways:

- **With the app stopped:** copy `data\research.db`. If they exist, copy `research.db-wal` and `research.db-shm` too.
- **With the app running:** use SQLite's online backup, which is consistent and safe while the app writes:

  ```bat
  python -c "import sqlite3; s=sqlite3.connect('file:data/research.db?mode=ro', uri=True); d=sqlite3.connect('backups/research-backup.db'); s.backup(d); d.close()"
  ```

To keep the evidence behind every figure, also copy `data\docs\` (the PDFs). `data\raw\` and `data\cache\` can be
rebuilt.

**Restore:**
1. Stop the app.
2. Replace `data\research.db` and delete any `research.db-wal` and `research.db-shm` next to it.
3. Start again.

## Migrations

- **Schema migrations** are additive (new tables; new columns guarded by a column check). They run on every start in
  `db.init()` and are idempotent.
- **Data migrations.** A migration that relabels existing records, such as simulation v1 → v2, must:
  - be repeatable;
  - never delete user records;
  - be preceded by a backup in `backups/<date>-<purpose>/`.

## The older disclosure engine

`engine/` is the earlier PowerShell + C# extractor. It is still used for exchange disclosures (Saudi Arabia, UAE) and
OCR, and the app calls it through `app/providers/legacy_engine.py`. You can also run it directly:

| Launcher | What it does |
|---|---|
| `scripts\REFRESH.cmd` | Opens the engine's *Refresh Center* window |
| `scripts\REFRESH-ALL.cmd` | Unattended refresh of every company list and tracked company |
| `engine\tools\run-args.cmd` | Runs `engine\refresh.ps1` with the arguments in `engine\tools\args.txt` |

The engine writes `data/issuers/`, `data/listings/` and `config/tracked.json`, and rebuilds
`data/dashboard/START-HERE.html`. These files are local and not versioned.
