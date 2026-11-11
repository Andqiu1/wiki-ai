@echo off
rem Builds "Wiki AI.exe" (a standalone Windows app) into dist\Wiki AI\. Run on Windows: build\build_windows.bat
setlocal EnableExtensions
cd /d "%~dp0\.."

set "PY="
for %%V in (3.12 3.13 3.11) do (
  if not defined PY (
    py -%%V -c "import sys" >nul 2>&1 && set "PY=py -%%V"
  )
)
if not defined PY (
  python -c "import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] < (3, 14) else 1)" >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo Python 3.11-3.13 is required: winget install -e --id Python.Python.3.12
  exit /b 1
)

%PY% -m venv .build-venv || exit /b 1
".build-venv\Scripts\python.exe" -m pip install --quiet --upgrade pip || exit /b 1
".build-venv\Scripts\python.exe" -m pip install --quiet -r requirements.txt pyinstaller || exit /b 1

".build-venv\Scripts\pyinstaller.exe" --noconfirm --clean --windowed --name "Wiki AI" ^
  --add-data "wikiai/web;wikiai/web" ^
  --add-data "wikiai/deepseek_tools.gotmpl;wikiai" ^
  --add-data "wikiai/edition.txt;wikiai" ^
  --collect-all libzim ^
  launcher.py || exit /b 1

if exist dist\WikiAI-windows.zip del dist\WikiAI-windows.zip
powershell -NoProfile -Command "Compress-Archive -Path 'dist\Wiki AI' -DestinationPath 'dist\WikiAI-windows.zip'"
echo.
echo Built: dist\Wiki AI\Wiki AI.exe
echo Zip:   dist\WikiAI-windows.zip
