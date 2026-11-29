@echo off
rem Legacy engine: unattended refresh of every company list and tracked company (PowerShell).
cd /d "%~dp0.."
title Equity Research - refresh all
echo Equity Research - unattended refresh: all company lists + all tracked companies
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0..\engine\refresh.ps1" all
echo.
echo Finished. Open data\dashboard\START-HERE.html to see the results. This window closes in 2 minutes.
timeout /t 120 >nul
