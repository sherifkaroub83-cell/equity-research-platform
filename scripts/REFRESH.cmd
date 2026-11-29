@echo off
rem Legacy engine "Refresh Center" (PowerShell). The main application is START.cmd in the project folder.
cd /d "%~dp0.."
start "" powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -WindowStyle Hidden -File "%~dp0..\engine\refresh.ps1"
