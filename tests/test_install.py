"""The installer's pieces that can be checked without installing anything: shortcuts, progress, launchers."""

import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

from wikiai import install, ollama

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(sys.platform != "darwin", reason="Mac app bundle")
def test_mac_shortcut_starts_this_folder(tmp_path):
    folder = tmp_path / "it's a folder"
    bundle = install.make_mac_shortcut(app_dir=folder, apps=tmp_path / "Apps")
    info = plistlib.loads((bundle / "Contents" / "Info.plist").read_bytes())
    assert info["CFBundleExecutable"] == "Wiki AI" and info["CFBundlePackageType"] == "APPL"
    exe = bundle / "Contents" / "MacOS" / "Wiki AI"
    assert exe.stat().st_mode & 0o111
    subprocess.run(["bash", "-n", str(exe)], check=True)  # quoting survives a path with a quote and spaces
    assert "Start Wiki AI.command" in exe.read_text()
    install.make_mac_shortcut(app_dir=folder, apps=tmp_path / "Apps")  # running the installer again replaces it


def test_background_install_reports_errors(monkeypatch):
    def fail(progress, step):
        step("downloading")
        progress(5, 10)
        raise install.InstallError("no luck")
    monkeypatch.setattr(install, "install_ollama", fail)
    job = install.OllamaInstall()
    job.start()
    job.thread.join(5)
    assert job.snapshot() == {"status": "error", "done": 5, "total": 10, "error": "no luck"}


def test_background_install_done(monkeypatch):
    monkeypatch.setattr(install, "install_ollama", lambda progress, step: True)
    job = install.OllamaInstall()
    job.start()
    job.thread.join(5)
    assert job.snapshot()["status"] == "done"


def test_ollama_urls_point_at_ollama():
    assert install.OLLAMA_MAC_URL.startswith("https://ollama.com/") and ollama.DOWNLOAD_URL.startswith("https://")
    assert install.OLLAMA_WINDOWS_URL.startswith("https://ollama.com/")


def test_launchers():
    for name in ("Start Wiki AI.bat", "Install Wiki AI.bat"):
        data = (ROOT / name).read_bytes()
        assert b"\n" not in data.replace(b"\r\n", b""), f"{name} must use CRLF line endings"
    for name in ("Start Wiki AI.command", "Install Wiki AI.command"):
        path = ROOT / name
        if sys.platform != "win32":
            assert path.stat().st_mode & 0o111, f"{name} must be executable"
            subprocess.run(["bash", "-n", str(path)], check=True)
    mac = (ROOT / "Start Wiki AI.command").read_text()
    assert '[ "$p" = /usr/bin/python3 ] && continue' in mac  # never trigger the Xcode tools dialog
