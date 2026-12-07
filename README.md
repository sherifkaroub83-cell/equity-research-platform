# Equity Research Desk

A research desk for listed companies in **Egypt, Saudi Arabia, the United Arab Emirates and the United States** that
runs on your own Windows PC. You use it in your web browser, but nothing is hosted online. Its data goes into one
database file inside the project folder: prices, company lists, company filings, financial statements read from those
filings, news and your practice portfolios. Every number keeps its source, the time it was observed and how it was
obtained.

> Virtual money only. Nothing in this application places real orders, and none of it is investment advice.

![Home: markets, index levels and recent extraction runs](docs/images/home.png)

## Contents

1. [What the desk does](#what-the-desk-does)
2. [What you need](#what-you-need)
3. [Install it (first time)](#install-it-first-time)
4. [Start, stop and restart](#start-stop-and-restart)
5. [Update the app and Python](#update-the-app-and-python)
6. [Your data and privacy](#your-data-and-privacy)
7. [Troubleshooting](#troubleshooting)
8. [Using the desk](#using-the-desk)
9. [Limitations](#limitations)
10. [For developers and advanced users](#for-developers-and-advanced-users)
11. [Documentation](#documentation)
12. [About the creator](#about-the-creator)

## What the desk does

| Market | Exchanges | Company list sources | Prices |
|---|---|---|---|
| Egypt | EGX (main market and SMEs) | EGX listed-stocks page, EGX SME page (saved from a browser), reference lists | EGX market watch (official, about 15 min delayed), Mubasher, Yahoo, stockanalysis.com |
| Saudi Arabia | Tadawul main market, Nomu | Saudi Exchange securities list (saved from a browser) | Yahoo, stockanalysis.com |
| UAE | ADX, DFM, Nasdaq Dubai | DFM directory service; ADX from reference lists | Yahoo, stockanalysis.com |
| United States | NYSE, Nasdaq, NYSE American and other venues | NasdaqTrader symbol directory, SEC company tickers | Yahoo, stockanalysis.com |

What works today:

- **Market pages.** Index cards; gold per gram in local currency; the US dollar exchange rate; IPOs. Each market has
  a searchable company directory with daily change, and optional volume and traded-value columns.
- **Market data.** Prices and index levels refresh on a schedule that follows each exchange's trading hours, or when
  you ask. Each price shows its trading session and its source.
- **Financial extraction.** **Extract Financials** looks for a company's published reports, reads its income
  statement, balance sheet and cash-flow statement, and stores each figure with the document, page and line it came
  from.
  - Arabic reports are supported.
  - Scanned pages are read with the text-recognition (OCR) engine built into Windows.
  - Anything uncertain is stored as *awaiting review*, never as a confirmed figure.
- **Market-wide extraction.** One job can queue every company in a market, or only those with missing or outdated
  data. Jobs can be paused, resumed, cancelled and retried, and they survive restarts.
- **Company comparisons.** Companies side by side on matching fiscal years, with ratios worked out the same way for
  every company.
- **Investment simulations.** Practice portfolios with virtual money:
  - one wallet per market, in that market's currency;
  - market, limit and stop orders, which fill only at prices observed after you place them;
  - optional monthly top-ups;
  - a full audit trail.

What it does **not** do is summarised under [Limitations](#limitations). In short:
- financial statements are found only for companies whose reports can be located;
- prices are delayed;
- some exchanges must be read from pages you save yourself;
- the app runs on Windows only.

| | |
|---|---|
| ![Egypt market page](docs/images/market-egypt.png) | ![Company page](docs/images/company.png) |
| **Market page.** Price freshness and refresh control, index cards, gold, the US dollar rate and IPOs | **Company page.** Verified identity, session-aware quote, key indicators traced to filings |
| ![EGX 30 index page](docs/images/index.png) | ![Comparison of three Saudi telecoms](docs/images/compare.png) |
| **Index page.** Level history with its sources, plus constituents | **Comparison.** Fiscal-year figures in each company's reporting currency |

![Simulation dashboard with four market wallets](docs/images/simulation-dashboard.png)

*Simulation dashboard: one wallet per market in its own currency, totals reported in a currency you choose. The
screenshots come from a test copy of a working database.*

## What you need

| You need | Why |
|---|---|
| **Windows 10 or 11, 64-bit** | The app uses the Windows OCR engine and Windows PowerShell 5.1, which come with Windows |
| **Python 3.12, 64-bit** | The app is written in Python. 3.12 is the version this desk is used and tested with |
| **An internet connection** | Prices, company lists and reports come from public websites. No accounts or API keys are needed |
| **A web browser** | Edge, Chrome or Firefox. The app opens in your default browser |
| **About 1 GB of free disk space** | The database and downloaded reports grow as you use the desk (an established installation can exceed 1 GB) |

You do **not** need Claude, VS Code, Node.js, Docker or a C++ compiler to install or run the app. **Git** is optional:
it only makes updating easier (see [Get the app](#3-get-the-app)).

**Reading scanned Arabic reports** needs the Arabic text-recognition component of Windows. Without it, Windows reads
scanned Arabic pages with an English engine and they are not usable. English reports and reports with a text layer
are not affected. To add it:
1. Open **Settings → Time & language → Language & region**.
2. Under *Add a language*, choose **Arabic** (for example *Arabic (Saudi Arabia)*). It downloads the language
   features, including optical character recognition.

To check which OCR languages Windows has, paste this into CMD. The list should include `ar-SA` or another `ar-` entry:

```bat
powershell -NoProfile -Command "[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null; [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag }"
```

## Install it (first time)

Follow the steps in order. Type or paste each command into **Command Prompt (CMD)** and press Enter. **If a step shows
an error, stop there** and look it up in [Troubleshooting](#troubleshooting). Do not continue to the next step or try
to start the app.

### 1. Check for Python 3.12

Open CMD: press the Windows key, type `cmd` and press Enter. Then run:

```bat
py -3.12 --version
```

- If it prints `Python 3.12.something`, Python 3.12 is installed. Go to [step 3](#3-get-the-app).
- If it says *No suitable Python runtime found*, or *'py' is not recognized*, install Python 3.12 in step 2.

> Use `py -3.12`, not plain `python`. A PC can have several Python versions, and plain `python` may start another
> version or open the Microsoft Store. `py` is the Python launcher for Windows, and `-3.12` asks it for version 3.12
> specifically.

### 2. Install Python 3.12

**With winget** (included with current Windows 10 and 11):

```bat
winget install --exact --id Python.Python.3.12 --source winget
```

Accept the prompts. When it finishes, **close CMD and open a new CMD window**, because a window opened before the
install does not see the new program. Then check again:

```bat
py -3.12 --version
```

**Without winget**, use the official installer:
1. Download the *Windows installer (64-bit)* for the latest Python 3.12 release that has one, from
   [python.org/downloads/windows](https://www.python.org/downloads/windows/).
2. Run it. Keep **Use admin privileges when installing py.exe** and the *py launcher* option ticked; ticking *Add
   python.exe to PATH* is optional for this desk.
3. Open a new CMD window and run `py -3.12 --version`.

More detail: [Using Python on Windows](https://docs.python.org/3.12/using/windows.html) and
[Use winget to install and manage applications](https://learn.microsoft.com/windows/package-manager/winget/).

Installing Python 3.12 does not make it the default `python` on your PC. That is why every command below names the
interpreter explicitly.

### 3. Get the app

Choose **one** of the two options. If the repository is private, you must be signed in to GitHub with an account the
owner has invited.

**Option A: download a ZIP (no Git needed).**
1. Open the repository page on GitHub, click the green **Code** button, then **Download ZIP**.
2. **Before extracting**, right-click the downloaded ZIP, choose **Properties**, tick **Unblock** at the bottom of the
   *General* tab, and click **OK**. Windows marks files extracted from a downloaded ZIP as coming from the internet.
   The app's PowerShell scripts then refuse to run; extracting after *Unblock* avoids that. If the checkbox is not
   shown, the file is not blocked.
3. Right-click the ZIP and choose **Extract All…**. Pick a simple location, for example `C:\EquityResearchDesk`
   (example path).

**Option B: clone with Git** (Git for Windows must be installed; `winget install --exact --id Git.Git --source winget`
installs it):

```bat
cd /d C:\
git clone https://github.com/sherifkaroub83-cell/equity-research-platform.git EquityResearchDesk
```

This creates `C:\EquityResearchDesk` (example path).

### 4. Open CMD inside the project folder

**This is the most important step.** Every following command must run inside the **project folder**: the folder that
directly contains `START.cmd`, `requirements.txt` and the `app` folder.

> A ZIP often extracts into a folder inside another folder, for example
> `C:\EquityResearchDesk\equity-research-platform-main\`. The project folder is the inner one that shows `START.cmd`.

The easiest way:
1. Open the project folder in File Explorer, so you can see `START.cmd`, `requirements.txt` and `app`.
2. Click once in the **address bar** at the top, type `cmd`, and press Enter.

CMD opens already inside that folder.

Or type the path yourself. Use `cd /d` (it also changes drive), and keep the quotes when the path contains spaces.
This is an example path; use your own:

```bat
cd /d "C:\Users\YourName\Documents\Equity Research Desk"
```

Then check that you are in the right place:

```bat
if exist app\__main__.py (echo OK - this is the project folder) else (echo WRONG FOLDER - see step 4)
```

It must print `OK - this is the project folder`. If it prints `WRONG FOLDER`, go back to the start of this step.

### 5. Create the app's own Python environment

A *virtual environment* is a private copy of Python for this project, kept in a folder named `.venv` inside the
project folder. It keeps the app's packages separate from anything else on your PC.

Run these four commands **in the project folder**, one at a time. Wait for each to finish.

```bat
py -3.12 -m venv .venv
```

```bat
.venv\Scripts\python.exe -m pip install --upgrade pip
```

```bat
.venv\Scripts\python.exe -m pip install --only-binary=lxml -r requirements.txt
```

```bat
.venv\Scripts\python.exe -c "import fastapi, uvicorn, httpx, bs4, lxml, pypdf, pypdfium2, psutil, tzdata; print('All packages are installed')"
```

The last command must print `All packages are installed`.
- The first command creates `.venv` **in the folder CMD is in**. That is why step 4 matters: if CMD was in
  `C:\Users\YourName`, the environment ends up there and the app cannot use it.
- `--only-binary=lxml` makes pip use a ready-made package for lxml instead of trying to compile it, which would need a
  C++ compiler. Ready-made packages exist for 64-bit Python 3.12.

Optional: if you will extract US companies, open `config\settings.json` in Notepad and replace
`research@example.com` with your own e-mail address. The SEC asks automated tools to identify themselves.

### 6. Start the desk for the first time

Still in the project folder:

```bat
.venv\Scripts\python.exe -m app
```

The window prints the project folder and the database it uses, then
`Equity Research Platform running at http://127.0.0.1:8765/`. Your browser opens that address.

On the very first start the app:
- creates its database, `data\research.db`;
- copies in a small set of starting data: company lists for nine exchanges and nine sample companies;
- starts the background services, which fill in prices, company lists, gold, exchange rates, IPOs and news over the
  first minutes.

Financial statements are extracted only when you ask, for one company or for a whole market.

## Start, stop and restart

### Everyday start

1. Open CMD in the project folder ([step 4](#4-open-cmd-inside-the-project-folder)).
2. Run:

```bat
.venv\Scripts\python.exe -m app
```

3. Use the desk at **[http://127.0.0.1:8765/](http://127.0.0.1:8765/)**. The browser normally opens it for you.

**Keep the CMD window open** while you use the desk. It is the server: closing it stops the app. You can minimise it.

**About `START.cmd`.** `START.cmd` runs whichever `python` comes first on your PC's PATH; it does **not** look for
`.venv`. Double-clicking it therefore uses your system Python, not the app's environment. If packages are missing
there, it installs them into that system Python with `pip install --user`. To use `START.cmd` with the app's
environment, activate the environment first, in a CMD window opened in the project folder:

```bat
.venv\Scripts\activate.bat
```

```bat
START.cmd
```

The prompt starts with `(.venv)` while the environment is active.

### Check which copy and database you are using

At the bottom of every page, click **About this installation**. It shows:
- the **Project folder** the server runs from;
- the **Database** file it uses;
- the **Python** program it runs on, which should end in `\.venv\Scripts\python.exe`;
- the build and the time the server started.

The CMD window prints the project folder and database at start-up too.

### Stop

Close the CMD window that runs the server, or click in it and press **Ctrl+C**.

If an extraction is running when you stop:
- a single-company extraction is marked *Interrupted*. Data from the stages it had finished is kept, and you can run
  it again;
- a market-wide job is paused. At the next start, open the app and click **Resume** in the job panel.

### Restart

Run the start command again. If the app is still running from the same folder:
- **Same version, already running:** nothing is restarted; the browser opens the running app.
- **Code updated, app idle:** the old copy is stopped and the new code starts.
- **Code updated, extraction running:** the running copy is **left alone** so the extraction continues, and the window
  explains this. To restart automatically as soon as it is idle, run:

```bat
.venv\Scripts\python.exe -m app --when-idle
```

Keep that window open. It checks every two minutes and restarts the app when no extraction is running.
`scripts\ACTIVATE-WHEN-IDLE.cmd` does the same, but like `START.cmd` it uses the first `python` on PATH, so activate
`.venv` before running it.

To run on a different port (for example when another program uses 8765):

```bat
set ERP_PORT=8766
```

```bat
.venv\Scripts\python.exe -m app
```

Then open `http://127.0.0.1:8766/`. The setting lasts only for that CMD window.

## Update the app and Python

Updating the app, updating pip and updating Python are separate steps. Do only the ones you need.

### Before any update: back up

An update can change the structure of the database. The app does that automatically and only adds to it, but a
backup lets you go back. With the app **stopped**, run this in the project folder:

```bat
if not exist backups mkdir backups
```

```bat
copy data\research.db backups\research-before-update.db
```

If `data\research.db-wal` exists, copy it too, as `backups\research-before-update.db-wal`. To keep downloaded reports
as well, also copy the `data\docs` folder somewhere safe. More options are in
[Backups](#backups).

### Update the app (Git)

If you installed with Git (option B), stop the app, open CMD in the project folder, and first check for local
changes:

```bat
git status
```

- **`nothing to commit, working tree clean`:** update:

```bat
git pull --ff-only
```

- **Files are listed** (for example `config/settings.json`, if you added your e-mail address): those are your own
  changes. `git pull --ff-only` keeps them and only refuses if the same file also changed on GitHub. **Never** run
  commands that discard changes, such as `git reset --hard` or `git checkout -- .`. If the pull refuses, stop and ask
  for help.

Your data is not affected: `data\research.db`, downloaded reports and `.venv` are not part of the repository, so
`git pull` never touches them.

Then update the packages and start the app again:

```bat
.venv\Scripts\python.exe -m pip install --only-binary=lxml -r requirements.txt
```

```bat
.venv\Scripts\python.exe -m app
```

### Update the app (ZIP)

A ZIP update means a fresh download in a **new** folder, followed by moving your data into it. Keep the old folder
until the new one works.

1. Stop the app and make a [backup](#before-any-update-back-up).
2. Download the new ZIP, **Unblock** it, and extract it to a new folder. The paths below are examples: old
   `C:\EquityResearchDesk`, new `C:\EquityResearchDesk-new`.
3. Copy your data from the old project folder to the new one:
   - everything inside `data\` **except** the `seed` folder: `research.db`, plus `research.db-wal` and
     `research.db-shm` if present, and the folders `docs`, `raw`, `cache`, `logs`, `inbox`, `issuers`, `listings`,
     `snapshot` and `dashboard`;
   - `config\tracked.json`;
   - the `backups` folder, if you have one.

   In CMD (example paths; `robocopy` is built into Windows):

```bat
robocopy "C:\EquityResearchDesk\data" "C:\EquityResearchDesk-new\data" /E /XD seed
```

```bat
copy "C:\EquityResearchDesk\config\tracked.json" "C:\EquityResearchDesk-new\config\"
```

4. If you had put your e-mail address in `config\settings.json`, put it into the new copy of that file again.
5. Create a **new** environment in the new folder: open CMD there and repeat
   [step 5](#5-create-the-apps-own-python-environment). Do not copy `.venv`: an environment only works in the folder
   where it was created.
6. Start the app from the new folder. Check under **About this installation** that the project folder and database
   are the new ones.

### Update pip

pip is the tool that installs Python packages. Updating it is harmless and fixes some install errors:

```bat
.venv\Scripts\python.exe -m pip install --upgrade pip
```

### Update Python 3.12

```bat
winget upgrade --exact --id Python.Python.3.12 --source winget
```

winget installs the newest Python 3.12 that has a **Windows installer**. Python 3.12 now receives security fixes as
source code only, without new Windows installers, so winget can stay on an earlier 3.12 release (for example 3.12.10)
while newer 3.12 versions are listed on python.org. See
[Status of Python versions](https://devguide.python.org/versions/).

To check the installed Python and the version the app's environment uses:

```bat
py -3.12 --version
```

```bat
.venv\Scripts\python.exe --version
```

An update within 3.12 (for example 3.12.9 to 3.12.10) normally keeps `.venv` working. If the second command fails
after a Python update, recreate the environment.

### Recreate the environment safely

This replaces only `.venv`. Your data in `data\` is not touched. Stop the app first, then in the project folder:

```bat
ren .venv .venv-old
```

```bat
py -3.12 -m venv .venv
```

```bat
.venv\Scripts\python.exe -m pip install --upgrade pip
```

```bat
.venv\Scripts\python.exe -m pip install --only-binary=lxml -r requirements.txt
```

```bat
.venv\Scripts\python.exe -m app
```

When the app works, you can delete the `.venv-old` folder; it holds no data. If something goes wrong instead, delete
the new `.venv` and rename `.venv-old` back to `.venv`.

## Your data and privacy

### Where your data is stored

Everything the app writes stays inside the project folder:

| Path | Contents |
|---|---|
| `data\research.db` | The database: prices and price history, company lists, filings, extracted financial figures, extraction runs and jobs, simulations and their ledgers, and the app's own settings (such as the automatic price refresh) |
| `data\research.db-wal`, `data\research.db-shm` | Working files of the database while the app runs. They belong with `research.db` |
| `data\docs\` | Downloaded reports (PDF) |
| `data\raw\` | A raw copy of every data-provider response, kept as an audit trail |
| `data\cache\`, `data\logs\` | Text-recognition (OCR) results and run logs |
| `data\inbox\` | Exchange pages you saved from your browser for the company-list refresh |
| `data\issuers\`, `data\listings\`, `data\snapshot\`, `data\dashboard\` | Working files of the older disclosure engine |
| `config\tracked.json` | The older engine's list of tracked companies |
| `backups\` | Backups you or an update made |
| `.venv\` | The app's Python environment (no data) |

Small display preferences, such as whether the volume chart is shown, are kept by your browser.

### What comes from GitHub, and what stays on your PC

The repository contains the program, the configuration in `config\`, the documentation and the small starting data in
`data\seed\`. **It does not contain anyone's database.** Everything in the table above, except `data\seed\`, is
excluded from Git. A new download therefore starts with an almost empty database. It does not include the prices,
extracted financials or simulations built up on another PC, and it fills itself as you use it.

To move an existing database to another PC, copy it as described under [Backups](#backups). Nothing in the repository
does this.

The app talks only to your own PC: the server listens on `127.0.0.1`, so other computers cannot open it, and it has no
login. It fetches data from public websites (exchanges, data providers, news sites and the SEC). Those sites see
ordinary web requests from your internet connection. The e-mail address in `config\settings.json` is sent with
requests to the SEC.

### Backups

`data\research.db` holds everything important. Downloaded reports in `data\docs\` can be fetched again, but keeping
them saves time.

**With the app stopped (simplest):** copy `data\research.db` and, if they exist, `research.db-wal` and
`research.db-shm`.

**With the app running:** do not copy the file in File Explorer. While the app is writing, recent changes sit in
`research.db-wal`, and a plain copy can be incomplete or damaged. Use SQLite's online backup instead, in the project
folder:

```bat
if not exist backups mkdir backups
```

```bat
.venv\Scripts\python.exe -c "import sqlite3; s=sqlite3.connect('file:data/research.db?mode=ro', uri=True); d=sqlite3.connect('backups/research-backup.db'); s.backup(d); d.close(); print('Backup written to backups\\research-backup.db')"
```

**To restore:** stop the app, put the backup in place as `data\research.db`, delete any `research.db-wal` and
`research.db-shm` next to it, and start again. More detail:
[docs/operations.md](docs/operations.md#backup-and-restore).

## Troubleshooting

### `Microsoft Visual C++ 14.0 or greater is required` (while installing lxml)

pip found no ready-made lxml package for your Python and tried to compile it. You do not need to install Visual C++.
Usually Python is not 64-bit 3.12. Check:

```bat
.venv\Scripts\python.exe -c "import sys, struct; print(sys.version, struct.calcsize('P') * 8, 'bit')"
```

It should show `3.12` and `64 bit`. If not, install 64-bit Python 3.12 ([step 2](#2-install-python-312)) and
[recreate the environment](#recreate-the-environment-safely). Then install with
`--only-binary=lxml` as in [step 5](#5-create-the-apps-own-python-environment).

### `No module named uvicorn` (or `fastapi`, `httpx`, …)

The Python that started the app does not have the packages. Usually the app was started with a different Python, such
as plain `python`, or by double-clicking `START.cmd`. Start it with
`.venv\Scripts\python.exe -m app` from the project folder. If the error remains, repeat the install command from
[step 5](#5-create-the-apps-own-python-environment).

### `Could not open requirements file`

CMD is not in the project folder. Go back to [step 4](#4-open-cmd-inside-the-project-folder) and run its folder
check.

### `No module named app`

Same cause: the command ran outside the project folder. Open CMD in the folder that contains `app` and `START.cmd`.

### `The system cannot find the path specified` (for `.venv\Scripts\python.exe`)

There is no `.venv` in the folder CMD is in. Either CMD is in the wrong folder, or the environment was created
somewhere else.

A common mistake is creating `.venv` in your user folder (for example `C:\Users\YourName`), because a new CMD window
starts there. Check:

```bat
if exist .venv\Scripts\python.exe (echo .venv found here) else (echo No .venv in this folder)
```

If it prints `No .venv in this folder`, open CMD in the project folder ([step 4](#4-open-cmd-inside-the-project-folder)) and
create the environment there ([step 5](#5-create-the-apps-own-python-environment)). An environment created in the
wrong place is not used by the app. You can delete it from that other folder; it holds no data.

### `'py' is not recognized` or `'winget' is not recognized`

- **`py`:** the Python launcher is not installed, or CMD was opened before Python was installed. Open a new CMD
  window. If it still fails, run the python.org installer with the *py launcher* option ticked
  ([step 2](#2-install-python-312)).
- **`winget`:** install or update **App Installer** from the Microsoft Store, or use the python.org installer instead.

### Wrong Python version, or `python` opens the Microsoft Store

Plain `python` can start a different version, or the Microsoft Store's *app execution alias*, which opens the Store or
prints *Python was not found*. This guide never relies on plain `python`: it uses `py -3.12` to create the
environment and `.venv\Scripts\python.exe` to run the app.

To list the Python versions the launcher knows:

```bat
py -0p
```

You can turn the Store alias off under **Settings → Apps → Advanced app settings → App execution aliases** (switch off
`python.exe` and `python3.exe`). See
[Python on Windows FAQs](https://learn.microsoft.com/windows/python/faqs).

If `py -3.12` is missing but Python 3.12 is installed in the default place for a single user, you can call it
directly to create the environment:

```bat
"%LOCALAPPDATA%\Programs\Python\Python312\python.exe" -m venv .venv
```

### `Port 8765 is used by another program, not this installation`, or another copy is running

Only one program can use port 8765.
- **The same project folder is already running:** starting again just opens the browser, or restarts the old copy as
  described in [Restart](#restart).
- **A different program, or another copy of the desk in another folder, holds the port:** the window prints which.
  Close that program's window, or start this copy on another port with `set ERP_PORT=8766`.

Use **About this installation** to see which folder and database a browser tab is talking to.

### The browser cannot connect (`This site can't be reached`)

- Check that the CMD window running the app is still open and shows
  `Equity Research Platform running at http://127.0.0.1:8765/`. If it closed or shows an error, start it again and
  read the error.
- Use `http://`, not `https://`, and the exact address `http://127.0.0.1:8765/` (or the port you chose).
- On the very first start, the app prepares its database before it starts the server. Wait until the *running at*
  line appears, then reload the page.

### The older engine's PowerShell scripts are blocked (ZIP installs)

If disclosure extraction for Saudi or UAE companies fails and the run mentions *running scripts is disabled* or *not
digitally signed*, the files were extracted from a ZIP without *Unblock*. In the project folder:

```bat
powershell -NoProfile -Command "Get-ChildItem -Recurse -Include *.ps1 | Unblock-File"
```

See [about Execution Policies](https://learn.microsoft.com/powershell/module/microsoft.powershell.core/about/about_execution_policies).

## Using the desk

The sidebar holds **Markets** (Egypt, Saudi Arabia, UAE, USA), **My Simulations**, **Comparison**, **Activity**,
**Sources & coverage** and **About**. Press `/` anywhere to search companies by English or Arabic name, ticker, ISIN or index.

**Markets.**
- A market page shows how many prices are current, from an older session or missing. Below that come the index
  cards and the gold, US dollar and IPO cards.
- The company directory can be sorted by daily change, by volume or by traded value, across the whole filtered list.
- *Refresh company list* reconciles the directory with each exchange's official list. Nothing is deleted; missing
  rows are reported.
- For Egypt's SME board and for Saudi Arabia, the exchange blocks automated access. Save the exchange page from your
  browser into `data\inbox\`, and the next refresh reads it. See the
  [user guide](docs/user-guide.md#company-lists).

**Prices.** *Refresh prices* updates every listing of the market, plus index levels, in a few bulk requests.
Automatic refresh, switched on or off on the market page, runs:

| When | How often |
|---|---|
| Exchange open | every 10 min (15 min for the USA) |
| Two hours after the close | every 20 min |
| Market closed | every 6 h |

Each quote shows its session, source time and when it was last checked. Change always means *versus the previous
session's close*.

**Company research.**
- Open a company and press **Extract Financials**. The run confirms the company's identity, finds filings, reads the
  statements, and updates the profile and leadership. For Egypt it also cross-checks figures against a data provider
  and the financial press.
- Progress shows in a side panel while you keep browsing.
- *Scope* chooses the latest reports or a historical range.
- The *Data & sources* tab lists every filing, extracted line, retry and source record. Clicking a figure opens its
  trace: document, page, line and check result.

**Market extraction.**
- *Extract Financials…* on a market page queues all companies, only those with missing or outdated data, or the
  current directory filter. The count is shown before anything starts.
- The job panel (bottom right) shows progress per company, with *Pause*, *Resume*, *Cancel remaining* and *Retry
  failed*.
- At most three companies run at once. Sources that push back are paused rather than retried.

**Comparison.** Add companies with *+ Compare* on a company page, or search on the Comparison page. Figures are aligned
on fiscal years and shown in each company's reporting currency. Click a value to open its document.

**Simulations.**
- *My Simulations → New* opens a four-step setup: markets; budgets and optional monthly top-ups; name and conditions;
  review. Nothing is funded until **Start Simulation**.
- On a company page, *Trade* opens an order ticket for the simulation shown in the header.
- Orders fill only at a price observed after you submit them. Each market has its own wallet; a USD-quoted listing
  needs a USD balance, funded by an explicit conversion.

See the [user guide](docs/user-guide.md) for every screen, and [docs/simulation.md](docs/simulation.md) for the exact
simulation rules.

## Limitations

- **Prices are delayed and sometimes end-of-day.**
  - Egypt's official market watch is about 15 minutes behind, and Yahoo quotes typically 15–20 minutes.
  - stockanalysis.com exchange lists give the session date only; those prices are labelled *inferred*.
  - A quote from an earlier session is marked *older session*. A missing price is shown as missing, never as zero.
- **Some exchanges block automated access.**
  - egx.com.eg and saudiexchange.sa answer automated requests with challenges, so their official lists are read from
    pages you save in a browser.
  - ADX's own list requires a website token, so ADX comes from reference lists.
- **Index constituents are partial.**
  - EGX index membership is rebuilt from official review notices, so long-standing members can be missing.
  - TASI, Nomu, FADGI, DFMGI and the Dow Jones have no constituent lists.
- **Short index history.** EGX 30 and TASI history before the last few months is not available from free sources.
- **Financial statements only where filings can be found.**
  - Sources: investor-relations pages for Egypt; exchange disclosures for Saudi Arabia and the UAE; the SEC for the
    USA.
  - A company whose reports cannot be located, or whose documents cannot be matched to it with certainty, has no
    figures.
- **Volume and traded value.** Traded value and the number of trades are published only by the EGX market watch; other
  markets show share volume only.
- **Windows only.** Text recognition uses the Windows OCR engine, and the older disclosure engine uses PowerShell.
- **Single user, on one PC.** No login and no access from other computers.

Every source, its delays and its known gaps are listed in [docs/data-sources.md](docs/data-sources.md).

## For developers and advanced users

Ordinary use does not need anything in this section.

### Start-up options

Options go after the start command, for example `.venv\Scripts\python.exe -m app --no-browser`. `START.cmd` passes
them on too.

| Option | Effect |
|---|---|
| `--no-browser` | Do not open a browser window |
| `--no-auto` | No automatic background refresh of market membership and news on start |
| `--no-prices` | No scheduled price refresh |
| `--no-rosters` | No weekly company-list refresh |
| `--no-sim` | No simulation order evaluation or contributions |
| `--no-feeds` | No gold, exchange-rate and IPO refresh |
| `--when-idle` | Wait until a running copy of this folder is idle, then replace it |

### Environment variables

| Variable | Effect |
|---|---|
| `ERP_PORT` | Port to serve on (default 8765) |
| `ERP_DB` | Use another database file, such as a test copy. `START.cmd` clears it, so `START.cmd` always uses its own `data\research.db`; `python -m app` does not clear it |
| `ERP_EXTRACTION_DISABLED=1` | Refuse company and market extraction (for test instances) |

### Configuration

All configuration is in `config\` and is versioned. None of it holds credentials.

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

### Repository map

```text
START.cmd                Windows launcher (uses the first python on PATH)
requirements.txt         Python dependencies (minimum versions)
app/                     The application (Python, FastAPI + SQLite)
  __main__.py            Start-up, single-instance handling, background services
  server.py              HTTP API
  db.py                  Schema, migrations, database helpers
  prices.py, tradingcal.py, activity.py   Price service, trading calendar, volume and traded value
  extract.py, statements.py, discovery.py, research.py   Financial extraction pipeline
  jobs.py                Market-wide extraction jobs
  rosters.py             Company-list reconciliation
  sim.py                 Investment simulation engine
  providers/             One module per data source
  web/                   Front end (vanilla JS/CSS single-page app)
engine/                  Older PowerShell + C# disclosure engine, still used for exchange disclosures and OCR
config/                  Versioned configuration (no credentials)
data/seed/               Starting data copied into data/ on first start (the rest of data/ is local only)
scripts/                 Utilities: legacy engine launchers, restart-when-idle, browser checks, dev helpers
tests/                   Automated tests (unittest)
docs/                    Guides, reports, verification evidence, archive, README images
```

### Tests and test instances

```bat
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

A test instance on a **copy** of the database, with extraction disabled (example path for the copy):

```bat
set ERP_PORT=8766
set ERP_EXTRACTION_DISABLED=1
set ERP_DB=D:\copies\research.db
.venv\Scripts\python.exe -m app --no-auto --no-prices --no-rosters --no-sim --no-feeds --no-browser
```

Browser checks use Node.js 22+ and Chrome's DevTools protocol (`scripts/browser/cdp.mjs`). See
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

## About the creator

Sherif Karoub is an Egyptian finance professional based in Riyadh, with experience in financial management, budgeting
and business analysis. He is pursuing an MBA focused on AI applications in business and enjoys turning financial ideas
into practical tools. He built Equity Research Desk through vibe coding: AI-assisted development guided by his
financial experience and product ideas, with human direction and iterative testing.

| Contact | |
|---|---|
| Email | [SherifKaroub83@gmail.com](mailto:SherifKaroub83@gmail.com) |
| WhatsApp, Saudi Arabia | [+966 56 531 8694](https://wa.me/966565318694) |
| WhatsApp, Egypt | [+20 109 525 3921](https://wa.me/201095253921) |
| LinkedIn | [linkedin.com/in/sherif-karoub](https://www.linkedin.com/in/sherif-karoub/) |

The app has the same information on its **About** page (sidebar → *About*, or `http://127.0.0.1:8765/#/about`). That
page is part of the application. It is separate from the short *About* description and topics shown on the GitHub
repository page, which are set in the repository settings on GitHub, not in this file.

No license has been chosen for this repository yet. All rights are reserved by the owner until one is added.
