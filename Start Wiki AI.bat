@echo off
rem Double-click to start Wiki AI on Windows. The first run installs what it needs (a few minutes).
rem "Install Wiki AI.bat" runs this file with --install, which also installs Ollama and adds shortcuts.
setlocal EnableExtensions
cd /d "%~dp0"
title Wiki AI

set "INSTALL="
if /i "%~1"=="--install" (set "INSTALL=1" & shift)
rem uv (https://github.com/astral-sh/uv) fetches a private copy of Python into .tools when none is installed.
rem It needs no administrator rights, and deleting this folder removes it.
set "UV_VERSION=0.13.9"
set "UV_PYTHON_INSTALL_DIR=%CD%\.tools\python"
set "UV_CACHE_DIR=%CD%\.tools\cache"

".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 goto :packages

echo First run: setting things up, this takes a few minutes...
if exist ".venv" rmdir /s /q ".venv"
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
if defined PY (
  %PY% -m venv .venv
  goto :checkvenv
)
if not exist ".tools\uv.exe" (
  echo Downloading a private copy of Python for Wiki AI, about 50 MB...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; New-Item -ItemType Directory -Force .tools | Out-Null; Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/astral-sh/uv/releases/download/%UV_VERSION%/uv-x86_64-pc-windows-msvc.zip' -OutFile '.tools\uv.zip'; Expand-Archive -Force '.tools\uv.zip' '.tools\uvzip'; Copy-Item (Get-ChildItem '.tools\uvzip' -Recurse -Filter uv.exe | Select-Object -First 1).FullName '.tools\uv.exe'; Remove-Item -Recurse -Force '.tools\uvzip', '.tools\uv.zip'"
)
if exist ".tools\uv.exe" (
  ".tools\uv.exe" venv --seed --python 3.12 .venv
) else (
  echo Installing Python 3.12 with winget...
  winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
  if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" -m venv .venv
)

:checkvenv
".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 11) else 1)" >nul 2>&1
if errorlevel 1 (
  if exist ".venv" rmdir /s /q ".venv"
  echo.
  echo Could not set up Python. The first start needs an internet connection: connect, then run this file again.
  echo Or install Python 3.12 from https://www.python.org/downloads/windows/ and run this file again.
  pause
  exit /b 1
)

:packages
rem Packages are installed once; after that Wiki AI starts and runs without internet.
fc /b requirements.txt .venv\requirements-installed.txt >nul 2>&1
if errorlevel 1 (
  echo Installing Python packages...
  ".venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check --upgrade pip >nul 2>&1
  ".venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r requirements.txt
  if errorlevel 1 (
    rem No internet? Start anyway if the packages from an earlier install are all there.
    ".venv\Scripts\python.exe" -c "import flask, libzim, requests, bs4, lxml, webview" >nul 2>&1 || goto :fail
    echo Could not update the Python packages, so Wiki AI starts with the ones already installed.
  ) else (
    copy /y requirements.txt .venv\requirements-installed.txt >nul
  )
)

if defined INSTALL (
  ".venv\Scripts\python.exe" -m wikiai.install
  echo Press any key to start Wiki AI.
  pause >nul
)

start "" ".venv\Scripts\pythonw.exe" -m wikiai %1 %2 %3 %4
exit /b 0

:fail
echo.
echo Setup failed. The first start needs an internet connection: connect, then run this file again.
pause
exit /b 1
