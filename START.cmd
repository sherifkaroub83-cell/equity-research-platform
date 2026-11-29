@echo off
rem Equity Research Desk - double-click to start. Opens http://127.0.0.1:8765/ in your browser.
rem Every path is taken from this file's own folder, so it always starts THIS copy and its data\research.db.
setlocal
cd /d "%~dp0"
set "ERP_DB="
set "PYTHONPATH=%~dp0"
title Equity Research Desk (close this window to stop)
where python >nul 2>nul
if errorlevel 1 (
  echo Python 3.10+ is required. Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  pause
  exit /b 1
)
python -c "import fastapi, uvicorn, httpx, bs4, lxml, pypdf, pypdfium2, psutil, tzdata" 2>nul
if errorlevel 1 (
  echo Installing required Python packages ^(one time^)...
  python -m pip install --user -r "%~dp0requirements.txt"
)
rem options are passed through, e.g. START.cmd --no-browser
python -m app %*
if errorlevel 1 pause
