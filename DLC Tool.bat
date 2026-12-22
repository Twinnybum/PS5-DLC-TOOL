@echo off
rem PS5 DLC Tool: double-click to open the menu. Keep this file next to dlc_tool.py.
setlocal
cd /d "%~dp0"
set "PY="
py -3 --version >nul 2>&1 && set "PY=py -3"
if not defined PY (
    python --version >nul 2>&1 && set "PY=python"
)
if not defined PY (
    echo Python 3 isn't installed, or Windows can't find it.
    echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
    echo.
    pause
    exit /b 1
)
%PY% -I dlc_tool.py %*
echo.
pause
