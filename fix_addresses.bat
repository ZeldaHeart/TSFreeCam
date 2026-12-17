@echo off
cd /d "%~dp0"
title TSFreeCam - fix addresses

echo Rescanning game exe, this updates freecam_addrs.json in this folder.
echo Close any running TSFreeCam window first. Needs Python + numpy.
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] python not found in PATH. Install Python and numpy first.
    pause
    exit /b 1
)

python "%~dp0src\rescan.py"

echo.
echo Result lines:
echo   "no update needed"  :  address table is correct, nothing to fix.
echo   "locate failed"     :  game code changed structurally, needs manual work.
echo.
pause
