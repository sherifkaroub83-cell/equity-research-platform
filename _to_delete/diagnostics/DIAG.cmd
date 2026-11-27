@echo off
cd /d "%~dp0"
set /p ARGS=<"%~dp0engine\tools\args.txt"
echo args: %ARGS% > diag.txt
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0engine\refresh.ps1" %ARGS% >> diag.txt 2>&1
echo exit %errorlevel% >> diag.txt
