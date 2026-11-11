#!/bin/bash
# Double-click to start Wiki AI on a Mac. The first run installs what it needs (a minute or two).
# Keep this window open while you use the app; closing it quits Wiki AI.
cd "$(dirname "$0")" || exit 1

find_python() {
  for c in python3.13 python3.12 python3.11 /opt/homebrew/bin/python3.12 /usr/local/bin/python3.12 \
           /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 python3; do
    if command -v "$c" >/dev/null 2>&1 &&
       "$c" -c 'import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] < (3, 14) else 1)' 2>/dev/null; then
      command -v "$c"; return 0
    fi
  done
  return 1
}

PY="$(find_python)"
if [ -z "$PY" ] && command -v brew >/dev/null 2>&1; then
  echo "Installing Python 3.12 with Homebrew..."
  brew install python@3.12 && PY="$(find_python)"
fi
if [ -z "$PY" ]; then
  echo "Wiki AI needs Python 3.12. Opening the download page: install it, then double-click this file again."
  open "https://www.python.org/downloads/macos/"
  read -n 1 -s -r -p "Press any key to close."
  exit 1
fi

if [ ! -x .venv/bin/python ]; then
  echo "First run: setting things up (about a minute)..."
  "$PY" -m venv .venv || exit 1
fi
# Packages are installed once; after that Wiki AI starts and runs without internet.
STAMP=.venv/requirements-installed.txt
if [ ! -f "$STAMP" ] || ! cmp -s requirements.txt "$STAMP"; then
  echo "Installing Python packages..."
  .venv/bin/python -m pip install --quiet --upgrade pip >/dev/null 2>&1
  if .venv/bin/python -m pip install --quiet -r requirements.txt; then
    cp requirements.txt "$STAMP"
  elif .venv/bin/python -c "import flask, libzim, requests, bs4, lxml, webview" 2>/dev/null; then
    echo "Couldn't update the Python packages (no internet?), so Wiki AI starts with the ones already installed."
  else
    echo "Installing packages failed. The first start needs an internet connection: connect and try again."
    read -n 1 -s -r -p "Press any key to close."
    exit 1
  fi
fi

echo "Starting Wiki AI. Keep this window open; close it (or press Ctrl+C) to quit."
exec .venv/bin/python -m wikiai "$@"
