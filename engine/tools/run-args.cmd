@echo off
rem Advanced: runs engine\refresh.ps1 with the arguments written in engine\tools\args.txt
cd /d "%~dp0..\.."
set /p ARGS=<"%~dp0args.txt"
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0..\refresh.ps1" %ARGS%
echo.
echo Done. This window closes in 2 minutes.
timeout /t 120 >nul
