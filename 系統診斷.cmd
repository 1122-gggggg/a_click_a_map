@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows-launch.ps1" -Diagnose
set "diagnoseCode=%ERRORLEVEL%"
pause
exit /b %diagnoseCode%
