@echo off
cd /d "%~dp0"
title TS Free Camera

if exist "%~dp0TSFreeCam.exe" (
    "%~dp0TSFreeCam.exe"
) else (
    python "%~dp0src\ts_freecam.py"
)

echo.
echo [TSFreeCam closed]  Press Enter to close this window.
pause >nul
