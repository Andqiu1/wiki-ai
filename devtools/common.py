"""Shared helpers for the developer checks: a test Wikipedia, a mock Ollama, the app server, a browser."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests

REPO = Path(__file__).resolve().parents[1]
DEVTOOLS = REPO / "devtools"
for p in (str(REPO), str(REPO / "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

TMP = Path(os.environ.get("WIKIAI_DEV_TMP") or Path(tempfile.gettempdir()) / "wikiai-dev")
TMP.mkdir(parents=True, exist_ok=True)
SHOTS = Path(os.environ.get("WIKIAI_SHOTS") or TMP / "shots")


def test_zim_dir():
    """A folder holding the small test Wikipedia (built once from tests/make_zim.py)."""
    folder = TMP / "zim"
    zim = folder / "wikipedia_en_all_maxi_2026-10.zim"
    if not zim.exists():
        folder.mkdir(exist_ok=True)
        import make_zim
        make_zim.build(zim)
    return folder


def start_mock(port, log=None, **env):
    """devtools/mock_ollama.py on a port. Options are env vars (see that file), e.g. MOCK_MODELS="deepseek-r1:14b"."""
    log = log or TMP / f"mock-{port}.jsonl"
    Path(log).write_text("")
    proc = subprocess.Popen([sys.executable, str(DEVTOOLS / "mock_ollama.py"), str(port)],
                            env=dict(os.environ, MOCK_LOG=str(log), **{k: str(v) for k, v in env.items()}),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait_for(f"http://127.0.0.1:{port}/api/version")
    return proc


def start_app(port, ollama_port, app_dir=REPO, zim_dir=None, edition="clean", data_dir=None, ready=True, **env):
    """
    The real app (browser mode, no window) with its own settings folder. Returns (process, base_url, data_dir).
    The app takes another port when the one asked for is busy, so the address is read from its log.
    """
    data_dir = Path(data_dir or tempfile.mkdtemp(prefix="wikiai-data-", dir=TMP))
    log = TMP / f"app-{port}.log"
    proc = subprocess.Popen(
        [sys.executable, "-m", "wikiai", "--browser", "--no-open", "--port", str(port)], cwd=str(app_dir),
        env=dict(os.environ, WIKIAI_EDITION=edition, WIKIAI_DATA_DIR=str(data_dir),
                 ZIM_DIR=str(zim_dir or test_zim_dir()), OLLAMA_HOST=f"http://127.0.0.1:{ollama_port}",
                 **{k: str(v) for k, v in env.items()}),
        stdout=subprocess.DEVNULL, stderr=open(log, "w"))
    for _ in range(120):
        m = re.search(r"serving on (http://127\.0\.0\.1:\d+)", log.read_text())
        if m:
            try:
                status = requests.get(m.group(1) + "/api/setup/status", timeout=2).json()
                if status["ready"] or not ready:
                    return proc, m.group(1), data_dir
            except (requests.RequestException, ValueError):
                pass
        if proc.poll() is not None:
            break
        time.sleep(0.25)
    proc.terminate()
    raise SystemExit(f"the app on port {port} did not become ready:\n" + log.read_text()[-3000:])


def stop(*procs):
    for p in procs:
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()


def wait_for(url, tries=80):
    for _ in range(tries):
        try:
            requests.get(url, timeout=1)
            return
        except requests.RequestException:
            time.sleep(0.1)
    raise SystemExit(f"{url} never answered")


def ask(base, question, **kw):
    """POST /api/ask and return the streamed events."""
    r = requests.post(f"{base}/api/ask", json=dict(question=question, **kw), stream=True, timeout=120)
    return [json.loads(line) for line in r.iter_lines() if line]


def launch_browser(p):
    """Chromium for Playwright: CHROME_PATH, an installed Google Chrome, or Playwright's own Chromium."""
    path = os.environ.get("CHROME_PATH") or shutil.which("google-chrome") or shutil.which("chromium")
    mac_chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    if not path and os.path.exists(mac_chrome):
        path = mac_chrome
    return p.chromium.launch(executable_path=path, args=["--no-sandbox"]) if path else p.chromium.launch()
