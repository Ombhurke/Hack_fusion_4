@echo off
setlocal
cd /d "%~dp0"

set "PY=%~dp0..\backend\.venv\Scripts\python.exe"
if not exist "%PY%" (
    set "PY=python"
)

echo Starting LokSuno Voice private console (ports 8765 dashboard / 8766 webhook)...
echo Press Ctrl+C in this window to stop both servers.
echo.
"%PY%" "%~dp0start.py"
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
    echo.
    echo LokSuno Voice exited with code %EXIT_CODE%.
    pause
)
exit /b %EXIT_CODE%
