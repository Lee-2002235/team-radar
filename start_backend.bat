@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo [ERROR] .venv not found. Please run setup_env.bat first.
  pause
  exit /b 1
)

echo.
echo Starting Team Radar backend...
echo Keep this window open. Press Ctrl+C to stop.
echo.
".venv\Scripts\python.exe" app.py
echo.
echo Server stopped.
pause
