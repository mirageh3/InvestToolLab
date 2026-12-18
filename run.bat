@echo off
cd /d "%~dp0"

where python >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Python not found in PATH.
  echo Install Python 3.10+ and check "Add Python to PATH" during setup.
  pause
  exit /b 1
)

echo Checking dependencies...
python -m pip install -q -r requirements.txt
if errorlevel 1 (
  echo [ERROR] Failed to install dependencies.
  echo Check your network or pip configuration.
  pause
  exit /b 1
)

echo Checking browser runtime for auto login...
echo Auto-login will use installed Edge or Chrome; downloading Chromium as fallback.
python -m playwright install chromium

echo.
echo Server URL: http://127.0.0.1:8765
echo Press Ctrl+C in this window to stop the server.
echo.
start "" http://127.0.0.1:8765
python app.py
echo.
echo Server stopped.
pause
