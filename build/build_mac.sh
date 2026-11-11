#!/bin/bash
# Builds "Wiki AI.app" (a standalone Mac app) into dist/. Run on a Mac:  bash build/build_mac.sh
set -euo pipefail
cd "$(dirname "$0")/.."

PY=""
for c in python3.12 python3.13 python3.11 /opt/homebrew/bin/python3.12 python3; do
  if command -v "$c" >/dev/null 2>&1 &&
     "$c" -c 'import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] < (3, 14) else 1)' 2>/dev/null; then
    PY="$(command -v "$c")"; break
  fi
done
[ -n "$PY" ] || { echo "Python 3.11-3.13 is required (brew install python@3.12)"; exit 1; }

"$PY" -m venv .build-venv
.build-venv/bin/python -m pip install --quiet --upgrade pip
.build-venv/bin/python -m pip install --quiet -r requirements.txt pyinstaller

.build-venv/bin/pyinstaller --noconfirm --clean --windowed --name "Wiki AI" \
  --osx-bundle-identifier org.wikiai.app \
  --add-data "wikiai/web:wikiai/web" \
  --add-data "wikiai/deepseek_tools.gotmpl:wikiai" \
  --add-data "wikiai/edition.txt:wikiai" \
  --collect-all libzim \
  launcher.py

rm -f dist/WikiAI-mac.zip
ditto -c -k --keepParent "dist/Wiki AI.app" dist/WikiAI-mac.zip
echo
echo "Built: dist/Wiki AI.app  (drag it into Applications)"
echo "Zip:   dist/WikiAI-mac.zip"
