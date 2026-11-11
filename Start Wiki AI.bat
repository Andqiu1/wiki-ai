@echo off
rem Double-click to start Wiki AI on Windows. The first run installs what it needs (a minute or two).
setlocal EnableExtensions
cd /d "%~dp0"
title Wiki AI

set "PY="
for %%V in (3.13 3.12 3.11) do (
  if not defined PY (
    py -%%V -c "import sys" >nul 2>&1 && set "PY=py -%%V"
  )
)
if not defined PY (
  python -c "import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] < (3, 14) else 1)" >nul 2>&1 && set "PY=python"
)
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe""
if not defined PY (
  echo Wiki AI needs Python 3.12. Installing it with winget...
  winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
  if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe""
)
if not defined PY (
  echo.
  echo Could not find or install Python 3.12.
  echo Install it from https://www.python.org/downloads/windows/ then run this file again.
  start "" https://www.python.org/downloads/windows/
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo First run: setting things up, this takes a minute...
  %PY% -m venv .venv || goto :fail
)
rem Packages are installed once; after that Wiki AI starts and runs without internet.
fc /b requirements.txt .venv\requirements-installed.txt >nul 2>&1
if errorlevel 1 (
  echo Installing Python packages...
  ".venv\Scripts\python.exe" -m pip install --quiet --upgrade pip >nul 2>&1
  ".venv\Scripts\python.exe" -m pip install --quiet -r requirements.txt
  if errorlevel 1 (
    rem No internet? Start anyway if the packages from an earlier install are all there.
    ".venv\Scripts\python.exe" -c "import flask, libzim, requests, bs4, lxml, webview" >nul 2>&1 || goto :fail
    echo Could not update the Python packages, so Wiki AI starts with the ones already installed.
  ) else (
    copy /y requirements.txt .venv\requirements-installed.txt >nul
  )
)

start "" ".venv\Scripts\pythonw.exe" -m wikiai %*
exit /b 0

:fail
echo.
echo Setup failed. The first start needs an internet connection: connect, then run this file again.
pause
exit /b 1
