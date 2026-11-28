#!/bin/bash
# Double-click to start Wiki AI on a Mac. The first run installs what it needs (a few minutes).
# Keep this window open while you use the app; closing it quits Wiki AI.
# "Install Wiki AI.command" runs this file with --install, which also installs Ollama and adds Wiki AI to Applications.
cd "$(dirname "$0")" || exit 1

INSTALL=0
if [ "$1" = "--install" ]; then INSTALL=1; shift; fi

# uv (https://github.com/astral-sh/uv) fetches a private copy of Python into .tools when this Mac has no suitable
# Python. It needs no administrator password, no Homebrew and no Xcode tools, and deleting this folder removes it.
UV_VERSION=0.13.9
export UV_PYTHON_INSTALL_DIR="$PWD/.tools/python" UV_CACHE_DIR="$PWD/.tools/cache"
# uv: only its own Pythons (never /usr/bin/python3, which pops up the Xcode tools dialog), and the Mac's own
# certificates (a school or company network that inspects HTTPS adds its certificate there)
export UV_PYTHON_PREFERENCE=only-managed UV_NATIVE_TLS=1

pause_and_exit() {
  [ -t 0 ] && read -n 1 -s -r -p "Press any key to close."
  exit 1
}

find_python() {
  # /usr/bin/python3 is left out: on a Mac without Xcode's tools it only pops up an "install developer tools"
  # dialog, and with them it's Python 3.9, too old for the Wikipedia reader (libzim).
  for c in python3.13 python3.12 python3.11 /opt/homebrew/bin/python3.12 /usr/local/bin/python3.12 \
           /Library/Frameworks/Python.framework/Versions/3.13/bin/python3 \
           /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 python3; do
    p="$(command -v "$c" 2>/dev/null)" || continue
    [ "$p" = /usr/bin/python3 ] && continue
    if "$p" -c 'import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] < (3, 14) else 1)' 2>/dev/null; then
      echo "$p"; return 0
    fi
  done
  return 1
}

get_uv() {
  [ -x .tools/uv ] && return 0
  case "$(uname -m)" in arm64) arch=aarch64 ;; *) arch=x86_64 ;; esac
  echo "Downloading a private copy of Python for Wiki AI (about 50 MB)..."
  mkdir -p .tools
  curl -fL --retry 3 --progress-bar -o .tools/uv.tar.gz \
    "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-$arch-apple-darwin.tar.gz" &&
    tar -xzf .tools/uv.tar.gz -C .tools --strip-components 1 "uv-$arch-apple-darwin/uv" &&
    rm -f .tools/uv.tar.gz && [ -x .tools/uv ]
}

if [ ! -f requirements.txt ] || [ ! -d wikiai ]; then
  echo "This file must be run from the Wiki AI folder. If you opened it inside the zip, unzip the whole folder first."
  pause_and_exit
fi

venv_ok() { .venv/bin/python -c 'import sys; sys.exit(0 if sys.version_info[:2] >= (3, 11) else 1)' 2>/dev/null; }

if ! venv_ok && [ -d .venv ]; then
  # The folder was moved (or its Python updated): repair the environment in place, keeping the packages, so the
  # app still starts without internet.
  echo "Repairing the Python setup after the folder moved..."
  PY="$(find_python)"
  if [ -x .tools/uv ]; then
    .tools/uv venv --allow-existing --python 3.12 .venv >/dev/null 2>&1
  elif [ -n "$PY" ]; then
    "$PY" -m venv .venv >/dev/null 2>&1
  fi
  if venv_ok && ! .venv/bin/python -c "import flask, libzim, requests, bs4, lxml, webview" 2>/dev/null; then
    rm -f .venv/requirements-installed.txt  # a different Python: install the packages again
  fi
fi

if ! venv_ok; then
  echo "First run: setting things up (a few minutes)..."
  rm -rf .venv
  PY="$(find_python)"
  if [ -n "$PY" ]; then
    "$PY" -m venv .venv
  elif get_uv; then
    .tools/uv venv --seed --python 3.12 .venv
    rm -rf .tools/cache
  fi
  if ! venv_ok; then
    rm -rf .venv
    echo
    echo "Couldn't set up Python. The first start needs an internet connection: connect and try again."
    echo "Or install Python 3.12 from https://www.python.org/downloads/macos/ and double-click this file again."
    pause_and_exit
  fi
fi

# Packages are installed once; after that Wiki AI starts and runs without internet.
STAMP=.venv/requirements-installed.txt
if [ ! -f "$STAMP" ] || ! cmp -s requirements.txt "$STAMP"; then
  echo "Installing Python packages..."
  .venv/bin/python -m pip install --quiet --disable-pip-version-check --upgrade pip >/dev/null 2>&1
  if .venv/bin/python -m pip install --quiet --disable-pip-version-check -r requirements.txt; then
    cp requirements.txt "$STAMP"
  elif .venv/bin/python -c "import flask, libzim, requests, bs4, lxml, webview" 2>/dev/null; then
    echo "Couldn't update the Python packages (no internet?), so Wiki AI starts with the ones already installed."
  else
    echo "Installing the Python packages failed (the messages above say why). The first start needs an internet"
    echo "connection: connect and try again."
    pause_and_exit
  fi
fi

if [ "$INSTALL" = 1 ]; then
  .venv/bin/python -m wikiai.install
fi

echo "Starting Wiki AI. Keep this window open; close it (or press Ctrl+C) to quit."
exec .venv/bin/python -m wikiai "$@"
