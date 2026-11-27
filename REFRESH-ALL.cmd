@echo off
cd /d "%~dp0"
title Equity Research - refresh all
echo Equity Research - unattended refresh: all company lists + all tracked companies
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0engine\refresh.ps1" all
echo.
echo Finished. Open START-HERE.html to see the results. This window closes in 2 minutes.
timeout /t 120 >nul
