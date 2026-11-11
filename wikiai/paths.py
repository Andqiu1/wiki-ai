"""Where Wiki AI keeps its settings, logs and Wikipedia files on Mac and Windows."""

import json
import os
import sys
import threading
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
    "max_steps": 6,
    "verify_download": True,
    "model_chosen": False,   # set once the user picks a model, so it's never changed automatically
    "folder_chosen": False,
    "adopted": False,
}

_lock = threading.Lock()


def settings_path() -> Path:
    return app_data_dir() / "settings.json"


def load_settings() -> dict:
    s = dict(DEFAULTS)
    try:
        s.update(json.loads(settings_path().read_text("utf-8")))
    except (OSError, ValueError):
        pass
    return s


def save_settings(**changes) -> dict:
    with _lock:
        s = load_settings()
        s.update({k: v for k, v in changes.items() if k in DEFAULTS})
        tmp = settings_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(s, indent=2), "utf-8")
        os.replace(tmp, settings_path())
        return s
