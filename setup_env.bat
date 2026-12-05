@echo off
cd /d "%~dp0"

echo.
echo This will create .venv and install Flask / requests.
echo.

python -m venv .venv
if errorlevel 1 goto fail

echo Upgrading pip...
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto fail

echo Installing requirements...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto fail

echo.
echo Done. Double-click start_backend.bat to start the server.
pause
exit /b 0

:fail
echo.
echo Install failed. Check Python and network, then retry.
echo You can also try:
echo   .venv\Scripts\python.exe -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
pause
exit /b 1
