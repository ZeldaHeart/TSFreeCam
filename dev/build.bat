@echo off
cd /d "%~dp0"
title TSFreeCam - build

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] python not found in PATH. Install Python first.
    pause
    exit /b 1
)

python -m PyInstaller --clean --noconfirm TSFreeCam.spec
if errorlevel 1 (
    echo.
    echo [ERROR] Build failed. Make sure requirements are installed: pip install -r ..\requirements.txt
    pause
    exit /b 1
)

echo.
echo Done: dev\dist\TSFreeCam.exe  (copy it to the repository root to run)
pause
