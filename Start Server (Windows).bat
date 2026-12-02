@echo off
REM Double-click: starts the server and opens the example scene in the editor. Keep this window open while you work.
cd /d "%~dp0"
set URL=https://localhost:8443/?project=rain_is_coming_key.json
where py >nul 2>nul
if %errorlevel%==0 (
  start "" powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep 3; Start-Process '%URL%'"
  py -3 server.py
  goto end
)
python -c "import sys" >nul 2>nul
if %errorlevel%==0 (
  start "" powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep 3; Start-Process '%URL%'"
  python server.py
  goto end
)
echo.
echo Python is not installed on this computer.
echo Install it from https://www.python.org/downloads/ and TICK "Add python.exe to PATH",
echo then double-click this file again.
start "" https://www.python.org/downloads/
:end
echo.
pause
