@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ==================================================
echo   Background Task Automator - Auto Setup
echo ==================================================

set "PY_CMD="
where python >nul 2>&1
if %errorlevel%==0 (
    set "PY_CMD=python"
) else (
    where py >nul 2>&1
    if %errorlevel%==0 set "PY_CMD=py -3"
)
if "%PY_CMD%"=="" (
    echo [ERROR] Python 3.10+ not found in PATH.
    pause
    exit /b 1
)

if not exist "venv\Scripts\python.exe" (
    echo [1/2] Creating virtual environment...
    %PY_CMD% -m venv venv || (echo [ERROR] venv failed & pause & exit /b 1)
) else (
    echo [1/2] Reusing existing venv\
)

echo [2/2] Installing dependencies...
call "venv\Scripts\python.exe" -m pip install --upgrade pip --quiet
call "venv\Scripts\python.exe" -m pip install -r requirements.txt || (echo [ERROR] pip failed & pause & exit /b 1)

echo.
echo Setup complete. Run run.bat (or run_background.vbs).
endlocal
