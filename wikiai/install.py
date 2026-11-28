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
    """Quit a running Ollama (any copy), so its files can be replaced."""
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
        if ollama.version():  # an Ollama is running (maybe an older copy elsewhere): quit it first
            _quit_ollama_mac()
        _replace_app(app, dest)
        log.info("installed %s", dest)
        return dest


def _replace_app(new, dest):
    """Put the new app bundle at dest. An old one is set aside first and deleted last, and put back if anything
    fails, so a failed update never leaves the computer without Ollama."""
    old = dest.with_name(dest.name + ".old")
    if old.exists():
        shutil.rmtree(old, ignore_errors=True)
    if dest.exists():
        dest.rename(old)
    try:
        shutil.move(str(new), str(dest))
    except Exception:
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        if old.exists():
            old.rename(dest)
        raise
    shutil.rmtree(old, ignore_errors=True)


def _install_windows(progress, step):
    # ignore_cleanup_errors: antivirus may still be scanning the installer when it's deleted; that's no failure
    with tempfile.TemporaryDirectory(prefix="wikiai-ollama-", ignore_cleanup_errors=True) as tmp:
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


def use_system_certificates():
    """Trust the computer's own certificates for downloads (a school or company network that inspects HTTPS adds its
    certificate there; Python's own list doesn't have it). Harmless when truststore isn't installed."""
    try:
        import truststore
        truststore.inject_into_ssl()
    except Exception:
        pass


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
        with self.lock:  # two clicks at once start one install
            if self.thread is not None and self.thread.is_alive():
                return
            self.state.update(status="starting", done=0, total=0, error=None)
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
# No Terminal window here, so if starting fails (no internet on the first start, or macOS was refused access to
# the folder), say so instead of doing nothing.
/bin/bash {launcher} >>"$LOG/launcher.log" 2>&1 || osascript -e 'display alert "Wiki AI could not start" message "The details are in the file launcher.log in the folder Library/Application Support/WikiAI/logs in your home folder. Starting it by double-clicking Start Wiki AI.command in the Wiki AI folder shows them too. If macOS asked whether Wiki AI may use a folder, click Allow."'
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
    # The paths go in through environment variables, so no quoting can break: PowerShell treats curly quotes
    # (O’Brien) as quotes too.
    ps = (
        "$s = New-Object -ComObject WScript.Shell;"
        "foreach ($d in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {"
        "  $l = $s.CreateShortcut((Join-Path $d 'Wiki AI.lnk'));"
        "  $l.TargetPath = $env:WIKIAI_LNK_TARGET; $l.WorkingDirectory = $env:WIKIAI_LNK_DIR;"
        "  $l.WindowStyle = 7; $l.Description = 'Offline Wikipedia with a local AI'; $l.Save() }")
    env = dict(os.environ, WIKIAI_LNK_TARGET=str(target), WIKIAI_LNK_DIR=str(app_dir))
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                       capture_output=True, text=True, env=env)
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
    use_system_certificates()
    print(f"Installing Wiki AI {__version__}\n")

    print("1. Ollama (runs the AI model on this computer)")
    st = ollama.status()
    started = st["installed"] and not st["running"] and ollama.start()
    if started:
        st = ollama.status()
    if st["running"] and st["version_ok"]:
        print(f"   Ollama {st['version']} is " + ("installed; started it." if started else "already installed and running."))
    elif st["installed"] and not st["running"]:
        # installed but slow to start (or broken): don't download and install it all again
        print("   Ollama is installed but didn't start. Open the Ollama app once; if it won't open, use the")
        print("   Install Ollama button on Wiki AI's Setup screen to install it again.")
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
    print("   - Setup step 2 downloads the AI model it suggests for this computer (Qwen 3.5 9B, about 7 GB, with")
    print("     16 GB of memory or more; a smaller DeepSeek model otherwise). You can pick another one there.")
    print("   - Setup step 3 downloads English Wikipedia. Pick a size first: maxi (with images, about 120 GB),")
    print("     nopic (about 50 GB) or mini (introductions only, about 14 GB). Keep the computer plugged in;")
    print("     the download pauses if it sleeps and picks up where it stopped.")
    print()


if __name__ == "__main__":
    main()
