"""Where Wiki AI keeps its settings, logs and Wikipedia files on Mac and Windows."""

import json
import os
import sys
import threading
import time
from pathlib import Path

APP_NAME = "WikiAI"
PACKAGE_DIR = Path(__file__).resolve().parent


def _edition():
    try:
        return (PACKAGE_DIR / "edition.txt").read_text("utf-8").strip() or "clean"
    except OSError:
        return "clean"


# "clean": set everything up from scratch. "existing": reuse Wikipedia/models already on this computer.
EDITION = os.environ.get("WIKIAI_EDITION") or _edition()


def app_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    d = Path(os.environ.get("WIKIAI_DATA_DIR") or base / APP_NAME)
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_zim_dir() -> Path:
    # Same folder the first version of the app used, so an existing download is picked up.
    return Path(os.environ.get("ZIM_DIR") or Path.home() / "Wikipedia")


DEFAULTS = {
    "zim_dir": str(default_zim_dir()),
    "base_model": "deepseek-r1:8b",
    "flavour": "maxi",
    "num_ctx": 16384,
    "max_steps": 6,          # tool calls the model can make per question
    "app_reads": 2,          # articles the app reads before the model starts ("Search for me first")
    "verify_download": True,
    "model_chosen": False,   # set once the user picks a model, so it's never changed automatically
    "folder_chosen": False,
    "adopted": False,
}

# The range each lookup limit can be set to in Setup (the sliders under the model).
LOOKUP_LIMITS = {"max_steps": (1, 12), "app_reads": (0, 4)}


def lookup_limit(settings, key):
    """A lookup limit from settings, kept inside its range (a hand-edited settings.json can hold anything)."""
    lo, hi = LOOKUP_LIMITS[key]
    try:
        value = int(settings.get(key, DEFAULTS[key]))
    except (TypeError, ValueError):
        value = DEFAULTS[key]
    return min(hi, max(lo, value))


_lock = threading.Lock()


def settings_path() -> Path:
    return app_data_dir() / "settings.json"


def write_json(path: Path, data, **dumps_options):
    """
    Save JSON so that a reader never sees half a file: write a temporary file, then put it in place. Windows
    refuses the swap while another thread has the file open for reading, so it is tried a few times.
    """
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, **dumps_options), "utf-8")
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05 * (attempt + 1))


def load_settings() -> dict:
    s = dict(DEFAULTS)
    try:
        saved = json.loads(settings_path().read_text("utf-8"))
        if isinstance(saved, dict):
            s.update(saved)
    except (OSError, ValueError):
        pass
    return s


def save_settings(**changes) -> dict:
    with _lock:
        s = load_settings()
        s.update({k: v for k, v in changes.items() if k in DEFAULTS})
        write_json(settings_path(), s, indent=2)
        return s
