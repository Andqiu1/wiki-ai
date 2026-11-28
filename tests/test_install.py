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


@pytest.mark.skipif(sys.platform != "darwin", reason="Mac app bundle")
def test_mac_shortcut_says_so_when_it_cant_start(tmp_path):
    folder = tmp_path / "Wiki AI"
    folder.mkdir()
    (folder / "Start Wiki AI.command").write_text("exit 3\n")  # a start that fails
    bundle = install.make_mac_shortcut(app_dir=folder, apps=tmp_path / "Apps")
    script = (bundle / "Contents" / "MacOS" / "Wiki AI").read_text()
    assert "|| osascript" in script and "launcher.log" in script


def test_updating_an_app_never_leaves_none(tmp_path, monkeypatch):
    dest = tmp_path / "Ollama.app"
    (dest / "Contents").mkdir(parents=True)
    (dest / "Contents" / "old").write_text("1")
    new = tmp_path / "new" / "Ollama.app"
    (new / "Contents").mkdir(parents=True)
    (new / "Contents" / "new").write_text("2")
    real_move = install.shutil.move
    monkeypatch.setattr(install.shutil, "move", lambda a, b: (_ for _ in ()).throw(OSError("blocked")))
    with pytest.raises(OSError):
        install._replace_app(new, dest)
    assert (dest / "Contents" / "old").exists()  # the old one is back
    monkeypatch.setattr(install.shutil, "move", real_move)
    install._replace_app(new, dest)
    assert (dest / "Contents" / "new").exists() and not (tmp_path / "Ollama.app.old").exists()


def test_newest_ollama_app_is_the_one_opened(tmp_path):
    def app(folder, version):
        c = tmp_path / folder / "Ollama.app" / "Contents"
        c.mkdir(parents=True)
        (c / "Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": version}))
        return tmp_path / folder
    system, user = app("system", "0.9.2"), app("user", "0.40.16")
    assert ollama.newest_mac_app([system, user]) == user / "Ollama.app"
    assert ollama.newest_mac_app([tmp_path / "none"]) is None


def test_windows_launchers_work_from_a_network_folder_and_check_python():
    for name in ("Start Wiki AI.bat", "Install Wiki AI.bat"):
        text = (ROOT / name).read_text()
        assert 'pushd "%~dp0"' in text and 'cd /d "%~dp0"' not in text
    start = (ROOT / "Start Wiki AI.bat").read_text()
    assert "platform.machine() == 'AMD64'" in start and "<nul" in start  # 64-bit x64 only; py can't wait for input
    assert "--allow-existing" in start and ":notunzipped" in start


def test_mac_launcher_repairs_a_moved_folder_in_place():
    text = (ROOT / "Start Wiki AI.command").read_text()
    assert "--allow-existing" in text and "UV_PYTHON_PREFERENCE=only-managed" in text
    assert text.index("Repairing") < text.index('rm -rf .venv')  # repair before starting over
