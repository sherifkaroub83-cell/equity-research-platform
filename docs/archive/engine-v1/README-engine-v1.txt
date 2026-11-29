EQUITY RESEARCH PLATFORM - how to use
=====================================

BROWSE (offline)
  Double-click START-HERE.html. It opens in your browser with no internet and no server.
  Opening screen = Markets. Choose a market card, search a company, open its profile.
  The saved stc / Mobily v1 analysis is still there under "Saved analysis".

REFRESH (needs internet)
  Double-click REFRESH.cmd  -> opens the Refresh Center window:
     1. Refresh company lists (Egypt, Saudi Arabia, UAE, USA)
     2. Check a company for new financials (search, select, click Check)
        - "Check all tracked companies" re-checks every company you have checked before
     3. Rebuild / open the dashboard
  Each job opens a small progress window; when it finishes, reload START-HERE.html.

  Double-click REFRESH-ALL.cmd -> does everything unattended (all lists + all tracked companies).

  SAUDI EXCHANGE AND EGX LISTS (browser-assisted)
  Both sites block scripted downloads of their company lists (Saudi Exchange answers
  "Access Denied", EGX returns a bot-check page). The engine does not try to get around
  that. Instead, in the Refresh Center (section 4):
     - click "Open Saudi company list" (it opens saudiexchange.sa first, then the list),
       press Ctrl+S in the browser and save it (Downloads is fine);
     - click "Open EGX list (English)", wait for the table, press Ctrl+S and save;
     - click "Import pages saved from browser".
  The engine looks in Downloads and data\inbox for saved files from the last 45 days.
  Those lists are labelled "browser-assisted import". Saudi company financials
  (the profile tables) are still fetched automatically.

SCANNED REPORTS (Egypt)
  Many Egyptian statements are scanned images. For pages with no text, the engine uses the
  OCR built into Windows 10/11 (Windows.Media.Ocr; English OCR language must be present,
  which it is on an English Windows). An OCR amount is used only when it is a well-formed
  number that sits under a recognised year column and agrees in size with its comparative.
  Otherwise the figure is left blank with the reason. OCR figures are marked as such.

PREREQUISITE
  Windows PowerShell 5.1 (built into Windows 10/11). Nothing to install, nothing compiled.
  The launchers run engine\refresh.ps1 with "-ExecutionPolicy RemoteSigned" for that one
  process only; no system setting is changed. Your antivirus scans the scripts normally.

WHERE THINGS ARE STORED
  data\listings\   one file per exchange (company lists, never deleted on a failed check)
  data\issuers\    one file per company (filings found, figures extracted, change history)
  data\docs\       downloaded statement PDFs (kept so figures can be traced to the page)
  data\runs.jsonl  one line per refresh run (what was checked, when, result, counts, errors)
  data\status.json last attempt / last success per source
  data\logs\       plain-text log per day
  data\snapshot\   the original stc / Mobily v1 data (manual import, original dates kept)
  config\tracked.json        companies re-checked by "Check all tracked companies"
  config\issuer-sources.json registered investor-relations pages (used for Egypt)
  config\settings.json       SEC contact string (SEC requires one in every request)

Results: "checked, no change" = source reached, nothing new. "check failed" = source not
reached; the last good data is kept and shown. Running the same refresh twice never
creates duplicates.

engine\src\*.cs is the earlier compiled version (blocked by the antivirus). It is no longer
used and can be deleted.
