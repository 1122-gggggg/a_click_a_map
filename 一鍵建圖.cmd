@echo off
setlocal
pushd "%~dp0" || exit /b 1
if exist "dist\ACAM\ACAM.exe" (
    start "" "dist\ACAM\ACAM.exe"
    exit /b
)
where uv >nul 2>nul
if errorlevel 1 (
    echo Please download ACAM-Windows-x64 and extract the entire folder, or install uv.
    echo https://github.com/1122-gggggg/a_click_a_map/actions/workflows/native.yml
    pause
    exit /b 1
)
uv run --project quickmap --locked --no-dev python quick_map.py
if errorlevel 1 pause
popd
