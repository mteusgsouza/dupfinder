@echo off
chcp 65001 >nul
title DupFinder
cd /d "%~dp0"

if exist ".venv\pronto.txt" goto abrir

echo Preparando o DupFinder. Isso só acontece na primeira vez.
set "PY=py -3"
%PY% --version >nul 2>nul || set "PY=python"
%PY% --version >nul 2>nul || goto sem_python
%PY% -m venv .venv || goto falhou
".venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r requirements.txt || goto falhou
echo ok> ".venv\pronto.txt"

:abrir
".venv\Scripts\python.exe" -m dupfinder %*
if errorlevel 1 goto falhou
exit /b

:sem_python
echo.
echo Não encontrei o Python. Instale em https://www.python.org/downloads/ e abra de novo.
pause
exit /b 1

:falhou
echo.
echo Algo deu errado. A mensagem acima explica o motivo.
pause
exit /b 1
