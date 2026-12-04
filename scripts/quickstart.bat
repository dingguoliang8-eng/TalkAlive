@echo off
setlocal

set "SCRIPT_DIR=%~dp0"
set "PS_SCRIPT=%SCRIPT_DIR%quickstart.ps1"

if not exist "%PS_SCRIPT%" (
    echo [quickstart] ERROR: Missing script "%PS_SCRIPT%".
    exit /b 1
)

set "PS_EXE="
where powershell.exe >nul 2>&1 && set "PS_EXE=powershell.exe"
if not defined PS_EXE if exist "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" (
    set "PS_EXE=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
)
if not defined PS_EXE (
    where pwsh.exe >nul 2>&1 && set "PS_EXE=pwsh.exe"
)

if not defined PS_EXE (
    echo [quickstart] ERROR: PowerShell was not found.
    echo Please run with Python ^>= 3.11 manually:
    echo   py -3 -m venv .venv
    echo   .venv\Scripts\python.exe -m pip install -e .
    echo   .venv\Scripts\python.exe -m uvicorn runtime.server:app --host 0.0.0.0 --port 8000
    exit /b 1
)

"%PS_EXE%" -NoProfile -ExecutionPolicy Bypass -File "%PS_SCRIPT%" %*
exit /b %ERRORLEVEL%
