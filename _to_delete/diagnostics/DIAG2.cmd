@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0engine\tools\pdfdebug.ps1" > diag2.txt 2>&1
