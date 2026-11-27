@echo off
cd /d "%~dp0"
start "" powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -WindowStyle Hidden -File "%~dp0engine\refresh.ps1"
