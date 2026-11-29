@echo off
rem Activates an installed update without interrupting extraction: waits until no market job or extraction run is
rem in progress in the running copy, then restarts it with the current code. Close this window to stop waiting.
setlocal
cd /d "%~dp0.."
set "ERP_DB="
set "PYTHONPATH=%~dp0.."
title Equity Research Desk - waiting to activate the update
python -m app --when-idle
if errorlevel 1 pause
