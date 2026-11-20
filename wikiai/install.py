"""
Installing what Wiki AI needs besides its Python packages: Ollama, and a shortcut that starts the app.

Used two ways:
  - "Install Wiki AI.command" / "Install Wiki AI.bat" run `python -m wikiai.install` in a console, then start the app.
  - The Setup screen's "Install Ollama" button runs OllamaInstall in the background and shows its progress.

Nothing here needs an administrator password: on a Mac, Ollama goes into /Applications when this user may write
there and into ~/Applications otherwise; on Windows, Ollama's own installer installs for this user only.
"""

import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import requests

from wikiai import __version__, ollama

log = logging.getLogger("wikiai.install")

OLLAMA_MAC_URL = "https://ollama.com/download/Ollama-darwin.zip"
OLLAMA_WINDOWS_URL = "https://ollama.com/download/OllamaSetup.exe"
LINUX_HINT = "On Linux, install Ollama in a terminal with:  curl -fsSL https://ollama.com/install.sh | sh"
APP_DIR = Path(__file__).resolve().parents[1]  # the folder with "Start Wiki AI.command" / ".bat"
HEADERS = {"User-Agent": f"WikiAI/{__version__} (installer)", "Accept-Encoding": "identity"}


class InstallError(Exception):
    pass


def _download(url, dest, progress):
    """Download url to dest, calling progress(done, total) along the way."""
    with requests.get(url, headers=HEADERS, stream=True, timeout=(20, 120)) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
                done += len(chunk)
                progress(done, total)
    if total and done != total:
        raise InstallError(f"The download of {url} stopped early ({done:,} of {total:,} bytes). Try again.")


def mac_target_dir():
    """Where Ollama.app goes: /Applications if this user may write there, else ~/Applications."""
    system = Path("/Applications")
    return system if os.access(system, os.W_OK) else Path.home() / "Applications"


def _quit_ollama_mac():
    subprocess.run(["osascript", "-e", 'quit app "Ollama"'], capture_output=True, timeout=20)
    for _ in range(20):
        if not ollama.version():
            return
        time.sleep(0.5)


def _install_mac(progress, step):
    with tempfile.TemporaryDirectory(prefix="wikiai-ollama-") as tmp:
        z = Path(tmp) / "Ollama-darwin.zip"
        step("downloading")
        _download(OLLAMA_MAC_URL, z, progress)
        step("installing")
        out = Path(tmp) / "unzipped"
        # ditto (not Python's zipfile) keeps the app bundle's symlinks, permissions and code signature intact
        subprocess.run(["ditto", "-x", "-k", str(z), str(out)], check=True, capture_output=True)
        app = out / "Ollama.app"
        if not app.is_dir():
            raise InstallError("The Ollama download didn't contain Ollama.app.")
        target = mac_target_dir()
        target.mkdir(parents=True, exist_ok=True)
        dest = target / "Ollama.app"
        if dest.exists():  # an older Ollama: quit it and replace it
            _quit_ollama_mac()
            shutil.rmtree(dest)
        shutil.move(str(app), str(dest))
        log.info("installed %s", dest)
        return dest


def _install_windows(progress, step):
    with tempfile.TemporaryDirectory(prefix="wikiai-ollama-") as tmp:
        exe = Path(tmp) / "OllamaSetup.exe"
        step("downloading")
        _download(OLLAMA_WINDOWS_URL, exe, progress)
        step("installing")
        # Ollama's installer (Inno Setup) installs for the current user without asking for an admin password.
        # /SILENT shows only its progress window.
        r = subprocess.run([str(exe), "/SILENT", "/NORESTART", "/SUPPRESSMSGBOXES"])
        if r.returncode != 0:
            raise InstallError(f"Ollama's installer stopped with code {r.returncode}.")
        return Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama"


def install_ollama(progress=lambda done, total: None, step=lambda name: None):
    """Download and install the newest Ollama for this computer, then start it. Returns True once it answers."""
    if sys.platform == "darwin":
        _install_mac(progress, step)
    elif sys.platform == "win32":
        _install_windows(progress, step)
    else:
        raise InstallError(LINUX_HINT)
    step("starting")
    for _ in range(3):  # a freshly installed app can take a moment before it can be opened
        if ollama.start():
            return True
        time.sleep(2)
    return False


class OllamaInstall:
    """Installs Ollama in a background thread for the Setup screen, with progress."""

    def __init__(self):
        self.lock = threading.Lock()
        self.thread = None
        self.state = {"status": "idle", "done": 0, "total": 0, "error": None}

    def snapshot(self):
        with self.lock:
            return dict(self.state)

    def _set(self, **kw):
        with self.lock:
            self.state.update(kw)

    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self):
        if self.running():
            return
        self._set(status="starting", done=0, total=0, error=None)
        self.thread = threading.Thread(target=self._run, daemon=True, name="install-ollama")
        self.thread.start()

    def _run(self):
        try:
            ok = install_ollama(progress=lambda d, t: self._set(done=d, total=t), step=lambda s: self._set(status=s))
            if ok:
                self._set(status="done")
            else:
                self._set(status="error", error="Ollama was installed but didn't start. Open the Ollama app once, "
                                                "then click Check again.")
        except Exception as e:
            log.exception("installing Ollama failed")
            msg = str(e)
            if isinstance(e, requests.RequestException):
                msg = "Couldn't download Ollama. Check the internet connection and try again."
            self._set(status="error", error=msg)


# ---------------------------------------------------------------------------
# A shortcut that starts Wiki AI
# ---------------------------------------------------------------------------
MAC_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>Wiki AI</string>
  <key>CFBundleDisplayName</key><string>Wiki AI</string>
  <key>CFBundleIdentifier</key><string>org.wikiai.launcher</string>
  <key>CFBundleVersion</key><string>{version}</string>
  <key>CFBundleShortVersionString</key><string>{version}</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>Wiki AI</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
</dict>
</plist>
"""

# The app's executable: run the same launcher as the .command file, without a Terminal window. Its output goes to
# the log folder, so a failed start can still be looked into.
MAC_SCRIPT = """#!/bin/bash
LOG="$HOME/Library/Application Support/WikiAI/logs"
mkdir -p "$LOG"
if [ ! -f {launcher} ]; then
  osascript -e 'display alert "Wiki AI" message "The Wiki AI folder was moved or deleted. Run Install Wiki AI again from its new place."'
  exit 1
fi
exec /bin/bash {launcher} >>"$LOG/launcher.log" 2>&1
"""


def _sh_quote(s):
    return "'" + str(s).replace("'", "'\\''") + "'"


def make_mac_shortcut(app_dir=APP_DIR, apps=None):
    """~/Applications/Wiki AI.app, which starts this copy of Wiki AI (it shows up in Launchpad and Spotlight)."""
    apps = apps or Path.home() / "Applications"
    bundle = apps / "Wiki AI.app"
    if bundle.exists():
        shutil.rmtree(bundle)
    macos = bundle / "Contents" / "MacOS"
    macos.mkdir(parents=True)
    (bundle / "Contents" / "Info.plist").write_text(MAC_PLIST.format(version=__version__), "utf-8")
    exe = macos / "Wiki AI"
    exe.write_text(MAC_SCRIPT.format(launcher=_sh_quote(Path(app_dir) / "Start Wiki AI.command")), "utf-8")
    exe.chmod(0o755)
    # tell Launchpad/Spotlight about it right away (harmless if this fails)
    lsregister = ("/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/"
                  "Support/lsregister")
    if Path(lsregister).exists():
        subprocess.run([lsregister, "-f", str(bundle)], capture_output=True)
    return bundle


def make_windows_shortcuts(app_dir=APP_DIR):
    """Desktop and Start menu shortcuts to Start Wiki AI.bat."""
    target = Path(app_dir) / "Start Wiki AI.bat"
    ps = (
        "$s = New-Object -ComObject WScript.Shell;"
        "foreach ($d in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {"
        "  $l = $s.CreateShortcut((Join-Path $d 'Wiki AI.lnk'));"
        f"  $l.TargetPath = '{str(target).replace(chr(39), chr(39) * 2)}';"
        f"  $l.WorkingDirectory = '{str(app_dir).replace(chr(39), chr(39) * 2)}';"
        "  $l.WindowStyle = 7; $l.Description = 'Offline Wikipedia with a local AI'; $l.Save() }")
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise InstallError(r.stderr.strip() or "PowerShell couldn't create the shortcuts.")


# ---------------------------------------------------------------------------
# The console installer
# ---------------------------------------------------------------------------
def _bar(done, total, width=30):
    if not total:
        return f"{done / 1e6:.0f} MB"
    n = int(width * done / total)
    return f"[{'#' * n}{'.' * (width - n)}] {done / 1e6:.0f} of {total / 1e6:.0f} MB"


def main():
    print(f"Installing Wiki AI {__version__}\n")

    print("1. Ollama (runs the AI model on this computer)")
    st = ollama.status()
    if st["running"] and st["version_ok"]:
        print(f"   Ollama {st['version']} is already installed and running.")
    elif st["installed"] and not st["running"] and ollama.start() and ollama.status()["version_ok"]:
        print(f"   Ollama {ollama.version()} is installed; started it.")
    elif st["homebrew"]:
        print("   Ollama was installed with Homebrew and is too old or won't start. In Terminal run:")
        print("     brew upgrade ollama && brew services start ollama")
    else:
        last = [0.0]

        def progress(done, total):
            if time.time() - last[0] > 0.5 or done == total:
                last[0] = time.time()
                print("\r   Downloading Ollama " + _bar(done, total), end="", flush=True)

        def step(name):
            if name != "downloading":
                print()
                print({"installing": "   Installing...", "starting": "   Starting Ollama..."}.get(name, name))
        try:
            ok = install_ollama(progress, step)
            print("   Ollama is installed and running." if ok else
                  "   Ollama is installed but didn't start yet. Open the Ollama app once if Wiki AI says it isn't running.")
        except Exception as e:
            print(f"\n   Couldn't install Ollama: {e}")
            print(f"   Install it yourself from {ollama.DOWNLOAD_URL} and Wiki AI will find it.")

    print("\n2. A shortcut to start Wiki AI")
    try:
        if sys.platform == "darwin":
            where = make_mac_shortcut()
            print(f"   Added {where}. Open it from Launchpad, Spotlight or the Applications folder in Finder.")
        elif sys.platform == "win32":
            make_windows_shortcuts()
            print("   Added Wiki AI to the desktop and the Start menu.")
        else:
            print(f"   Start Wiki AI with: {APP_DIR / '.venv' / 'bin' / 'python'} -m wikiai")
    except Exception as e:
        print(f"   Couldn't add a shortcut ({e}). Start Wiki AI with the Start Wiki AI file in {APP_DIR}.")

    print("\n3. Next, in the Wiki AI window that opens now:")
    print("   - Setup step 2 downloads the DeepSeek model (deepseek-r1:8b, about 5 GB).")
    print("   - Setup step 3 downloads English Wikipedia. Pick a size first: maxi (with images, about 120 GB),")
    print("     nopic (about 50 GB) or mini (introductions only, about 14 GB). Keep the computer plugged in;")
    print("     the download pauses if it sleeps and picks up where it stopped.")
    print()


if __name__ == "__main__":
    main()
