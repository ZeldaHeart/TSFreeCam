@echo off
cd /d "%~dp0"
title TSFreeCam - status

if exist "%~dp0TSFreeCam.exe" (
    "%~dp0TSFreeCam.exe" status
) else (
    python "%~dp0src\ts_freecam.py" status
)

echo.
echo If the last line reads  dt ... pause/slowmo OK , the tool is connected and pause works.
echo If it shows a version mismatch or dt abnormal, run fix_addresses.bat.
echo.
pause
