@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows-launch.ps1"
set "launchCode=%ERRORLEVEL%"
if not "%launchCode%"=="0" pause
exit /b %launchCode%
