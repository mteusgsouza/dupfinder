@echo off
chcp 65001 >nul
title DupFinder
cd /d "%~dp0"

if exist ".venv\pronto.txt" goto open

echo Setting up DupFinder. This only happens the first time.
set "PY=py -3"
%PY% --version >nul 2>nul || set "PY=python"
%PY% --version >nul 2>nul || goto no_python
%PY% -m venv .venv || goto failed
".venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r requirements.txt || goto failed
echo ok> ".venv\pronto.txt"

:open
".venv\Scripts\python.exe" -m dupfinder %*
if errorlevel 1 goto failed
exit /b

:no_python
echo.
echo Python was not found. Install it from https://www.python.org/downloads/ and open this file again.
pause
exit /b 1

:failed
echo.
echo Something went wrong. The message above explains why.
pause
exit /b 1
