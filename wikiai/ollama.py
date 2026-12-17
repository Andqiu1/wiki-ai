"""Talking to Ollama: finding/starting it, pulling models, enabling tool calls, and streaming chats."""

import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from urllib.parse import urlsplit

import requests

from wikiai.paths import PACKAGE_DIR

log = logging.getLogger("wikiai.ollama")

def host_url(value):
    """
    Where Ollama listens, from OLLAMA_HOST the way Ollama itself reads it: the port defaults to 11434, and an
    address that means "every interface" (0.0.0.0, set to share Ollama on a network) is reached on this computer.
    """
    value = (value or "").strip().rstrip("/") or "127.0.0.1"
    if "://" not in value:
        value = "http://" + value
    parts = urlsplit(value)
    try:
        port = parts.port
    except ValueError:
        port = None
    host = parts.hostname or "127.0.0.1"
    if host in ("0.0.0.0", "::"):
        host = "127.0.0.1"
    if ":" in host:
        host = f"[{host}]"
    return f"{parts.scheme}://{host}:{port or (443 if parts.scheme == 'https' else 11434)}"


HOST = host_url(os.environ.get("OLLAMA_HOST"))

MIN_VERSION = (0, 9, 0)  # thinking + streamed tool calls + create-from-model API
DOWNLOAD_URL = "https://ollama.com/download"
TOOL_TEMPLATE = (PACKAGE_DIR / "deepseek_tools.gotmpl").read_text("utf-8").strip()  # no stray newline after <think>


class OllamaError(Exception):
    pass


class ToolsUnsupported(OllamaError):
    pass


class ModelMissing(OllamaError):
    pass


# ---------------------------------------------------------------------------
# Finding and starting Ollama
# ---------------------------------------------------------------------------
def _candidate_paths():
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA", ""))
        return [local / "Programs" / "Ollama" / "ollama.exe"]
    if sys.platform == "darwin":
        return [Path("/Applications/Ollama.app/Contents/Resources/ollama"),
                Path.home() / "Applications/Ollama.app/Contents/Resources/ollama",
                Path("/opt/homebrew/bin/ollama"), Path("/usr/local/bin/ollama")]
    return [Path("/usr/local/bin/ollama"), Path("/usr/bin/ollama")]


def find_executable():
    found = shutil.which("ollama")
    if found:
        return found
    for p in _candidate_paths():
        if p.exists():
            return str(p)
    return None


def version():
    try:
        return requests.get(f"{HOST}/api/version", timeout=2).json().get("version")
    except Exception:
        return None


def parse_version(v):
    nums = [int(x) for x in re.findall(r"\d+", v or "")[:3]]
    return tuple(nums + [0] * (3 - len(nums)))


def _bundle_version(app):
    try:
        import plistlib
        with open(Path(app) / "Contents" / "Info.plist", "rb") as f:
            return parse_version(plistlib.load(f).get("CFBundleShortVersionString", ""))
    except Exception:
        return (0, 0, 0)


def newest_mac_app(places=None):
    """The newest Ollama.app in /Applications or ~/Applications (a user who can't update the one in /Applications
    gets a newer copy in ~/Applications, and that's the one to open)."""
    places = places or (Path("/Applications"), Path.home() / "Applications")
    apps = [p / "Ollama.app" for p in places if (p / "Ollama.app").exists()]
    return max(apps, key=_bundle_version, default=None)


def start():
    """Start the Ollama server in the background. Returns True once it answers."""
    if version():
        return True
    mac_app = newest_mac_app() if sys.platform == "darwin" else None
    try:
        if mac_app:
            # open the app by its path: one that was only just installed isn't known to Launch Services by name yet
            subprocess.Popen(["open", "-g", str(mac_app)])
        elif sys.platform == "win32" and (Path(os.environ.get("LOCALAPPDATA", "")) /
                                          "Programs/Ollama/ollama app.exe").exists():
            app = Path(os.environ["LOCALAPPDATA"]) / "Programs/Ollama/ollama app.exe"
            subprocess.Popen([str(app)], creationflags=0x08000000)  # CREATE_NO_WINDOW
        else:
            exe = find_executable()
            if not exe:
                return False
            kwargs = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
            if sys.platform == "win32":
                kwargs["creationflags"] = 0x08000000 | 0x00000008  # no window, detached
            else:
                kwargs["start_new_session"] = True
            subprocess.Popen([exe, "serve"], **kwargs)
    except OSError as e:
        log.warning("could not start ollama: %s", e)
        return False
    for _ in range(40):
        if version():
            return True
        time.sleep(0.5)
    return False


def installed_with_homebrew():
    exe = find_executable()
    if not exe:
        return False
    try:
        real = str(Path(exe).resolve())
    except OSError:
        real = exe
    return "Cellar" in real or "homebrew" in real


def status():
    v = version()
    return {
        "homebrew": installed_with_homebrew(),
        "installed": bool(v) or find_executable() is not None,
        "running": bool(v),
        "version": v,
        "version_ok": bool(v) and parse_version(v) >= MIN_VERSION,
        "min_version": ".".join(map(str, MIN_VERSION)),
        "download_url": DOWNLOAD_URL,
    }


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------
def list_models():
    """The installed models, or None when Ollama didn't answer (which isn't the same as having none)."""
    try:
        tags = requests.get(f"{HOST}/api/tags", timeout=5).json()
        return sorted(m["name"] for m in tags.get("models", []))
    except Exception:
        return None


def _norm(name):
    return name if ":" in name else name + ":latest"


def has_model(name, models=None):
    """Whether a model is installed (`models`: a list already fetched with list_models)."""
    if models is None:
        models = list_models() or []
    return _norm(name) in {_norm(m) for m in models}


def show(name):
    r = requests.post(f"{HOST}/api/show", json={"model": name}, timeout=30)
    if r.status_code != 200:
        return None
    return r.json()


def capabilities(name):
    info = show(name) or {}
    return info.get("capabilities") or []


_caps_cache = {}


def is_reasoning_model(name):
    """True for models that think before answering (DeepSeek-R1 and similar)."""
    if re.search(r"(^|[/:\-_])r1([:\-_.]|$)|deepseek-r1|qwq|reason|think", name.lower()):
        return True
    if name not in _caps_cache:
        try:
            _caps_cache[name] = capabilities(name)
        except Exception:
            _caps_cache[name] = []
    return "thinking" in _caps_cache[name]


def tool_variant_name(base):
    repo, _, tag = _norm(base).partition(":")
    return f"{repo.split('/')[-1]}-wiki:{tag}"


def is_deepseek_r1(name):
    """A stock DeepSeek-R1 model (not the app's own tool-enabled copy)."""
    return bool(re.search(r"deepseek[-_ ]?r1", (name or "").lower())) and not is_tool_variant(name)


def is_tool_variant(name):
    """True for the app's own tool-enabled copy of a model (its template describes the tools)."""
    return "-wiki:" in _norm(name or "")


# ---------------------------------------------------------------------------
# Models offered on the Setup screen
# ---------------------------------------------------------------------------
# size: download in GB (Ollama registry, 2026-11-20). memory: the computer's memory (GB) it needs to run well with
# the app's 16k context; on a Mac the GPU gets only about two thirds to three quarters of it.
MODEL_CHOICES = [
    # On Apple silicon Ollama downloads its MLX build of this one (7.6 GB, about 8.6 GB in memory).
    {"name": "qwen3.5:9b", "label": "Qwen 3.5 9B (not DeepSeek)", "recommended": True,
     "size": 7.6 if sys.platform == "darwin" and os.uname().machine == "arm64" else 6.6, "memory": 16,
     "note": "The best model in the app's own tests (43 of 43 questions right, about 50 seconds an answer on a "
             "16 GB Mac): it looks things up by itself far more than DeepSeek. Made by Alibaba's Qwen team."},
    # Suggested below 16 GB. About 4.1 GB in memory at 16k context (MLX build, 4.0 GB download, on Apple silicon).
    {"name": "qwen3.5:4b", "label": "Qwen 3.5 4B (not DeepSeek)", "recommended": True,
     "size": 4.0 if sys.platform == "darwin" and os.uname().machine == "arm64" else 3.3, "memory": 8,
     "note": "The best model for computers with 8 to 15 GB of memory: in the app's tests it got all 43 questions "
             "right in about 30 seconds an answer (on a 16 GB Mac), and makes real tool calls like the 9B."},
    {"name": "deepseek-r1:8b", "label": "DeepSeek-R1 8B", "size": 5.2, "memory": 16,
     "note": "The best DeepSeek model for this app: DeepSeek-R1-0528 distilled onto Qwen3. In the app's tests it "
             "got 41 of 43 right and took about 70 seconds an answer, mostly relying on the app's own lookups."},
    {"name": "deepseek-r1:8b-0528-qwen3-q8_0", "label": "DeepSeek-R1 8B, higher precision", "size": 8.9, "memory": 24,
     "note": "The same model with more exact weights (8-bit instead of 4-bit): a little more accurate, a little slower."},
    {"name": "deepseek-r1:14b", "label": "DeepSeek-R1 14B (older)", "size": 9.0, "memory": 24,
     "note": "Bigger but older (distilled onto Qwen2.5): often describes its lookups instead of making them."},
    {"name": "deepseek-r1:7b", "label": "DeepSeek-R1 7B (older)", "size": 4.7, "memory": 12,
     "note": "Older and weaker than the 8B, a little lighter."},
    {"name": "deepseek-r1:1.5b", "label": "DeepSeek-R1 1.5B (tiny)", "size": 1.1, "memory": 8,
     "note": "Tiny and fast, but in the app's tests it got only 30 of 43 right, often stated facts the articles "
             "don't contain, and sometimes got stuck repeating itself. Qwen 3.5 4B fits the same computers."},
]


def total_memory_gb():
    """This computer's memory in GB, or None if it can't be told."""
    try:
        if sys.platform == "win32":
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            st = MemoryStatus()
            st.dwLength = ctypes.sizeof(st)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
            total = st.ullTotalPhys
        else:
            total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        # rounded up: Windows reports what's usable (7.4 GB of an 8 GB laptop's memory)
        return math.ceil(total / 2 ** 30 - 0.05) if total > 0 else None
    except (OSError, ValueError, AttributeError):
        return None


def model_options(installed, memory=None):
    """
    The models Setup offers: the choices above, then anything else installed. Each says whether it's installed and
    whether it fits this computer's memory; "suggested" is the one to pick on this computer.
    """
    have = {_norm(m) for m in installed}
    out = []
    for c in MODEL_CHOICES:
        out.append(dict(c, installed=_norm(c["name"]) in have, fits=memory is None or memory >= c["memory"]))
    known = {_norm(c["name"]) for c in MODEL_CHOICES}
    for m in installed:
        if _norm(m) not in known and not is_tool_variant(m):
            out.append({"name": m, "label": m, "size": None, "memory": None, "note": "", "installed": True,
                        "fits": True})
    # The first recommended model that fits (scored best in devtools/eval.py: Qwen 3.5 9B, else 4B), else the
    # largest DeepSeek that fits.
    fitting = [o for o in out if o.get("memory") and o["fits"]]
    best = next((o for o in fitting if o.get("recommended")), None) or \
        max((o for o in fitting if o["name"].startswith("deepseek-r1")), key=lambda o: o["memory"], default=None)
    for o in out:
        o["suggested"] = best is not None and o["name"] == best["name"]
    return out


class Pull:
    """Downloads a model through Ollama in a background thread, with progress."""

    def __init__(self):
        self.lock = threading.Lock()
        self.state = {"model": None, "status": "idle", "completed": 0, "total": 0, "error": None}
        self.thread = None

    def snapshot(self):
        with self.lock:
            return dict(self.state)

    def start(self, model):
        if self.thread and self.thread.is_alive():
            return
        self.state = {"model": model, "status": "starting", "completed": 0, "total": 0, "error": None}
        self.thread = threading.Thread(target=self._run, args=(model,), daemon=True)
        self.thread.start()

    def _run(self, model):
        try:
            with requests.post(f"{HOST}/api/pull", json={"model": model, "stream": True},
                               stream=True, timeout=(10, 600)) as r:
                if r.status_code != 200:
                    raise OllamaError(r.text[:300])
                for line in r.iter_lines():
                    if not line:
                        continue
                    obj = json.loads(line)
                    if obj.get("error"):
                        raise OllamaError(obj["error"])
                    with self.lock:
                        self.state["status"] = obj.get("status", "")
                        if obj.get("total"):
                            self.state["total"] = obj["total"]
                            self.state["completed"] = obj.get("completed", 0)
            with self.lock:
                self.state["status"] = "success"
        except Exception as e:
            log.exception("pull failed")
            with self.lock:
                self.state["status"] = "error"
                self.state["error"] = str(e)


def ensure_tool_model(base):
    """
    Return (model_to_use, mode). mode is "native" when Ollama itself handles tool calls.

    Ollama's stock DeepSeek-R1 models ship a chat template without tool support, so
    Ollama rejects tool calls for them. DeepSeek-R1-0528 was trained with function
    calling, so we create a copy of the model whose template describes the tools and
    marks calls with <tool_call> tags that Ollama's parser understands. Same weights,
    nothing re-downloaded, takes a second.
    """
    caps = capabilities(base)
    if "tools" in caps:
        # Newer Ollama runs the model's own chat template. DeepSeek-R1's own template hands tool calls and
        # their results back with special tokens these models were not trained on, and doesn't start a reply
        # after a result, so the model answers a lookup with silence. For it the app keeps the whole exchange
        # as plain text instead (the tools are described in the instructions either way).
        return (base, "prompted") if is_deepseek_r1(base) else (base, "native")
    variant = tool_variant_name(base)
    info = show(variant)
    if not info or (info.get("template") or "").strip() != TOOL_TEMPLATE.strip():
        r = requests.post(f"{HOST}/api/create", timeout=300,
                          json={"model": variant, "from": base, "template": TOOL_TEMPLATE, "stream": False})
        if r.status_code != 200:
            log.warning("could not create %s: %s", variant, r.text[:300])
            return base, "prompted"
    if "tools" in capabilities(variant):
        return variant, "native"
    return base, "prompted"


# ---------------------------------------------------------------------------
# Chat
# ---------------------------------------------------------------------------
_no_think = set()
# Ollama keeps a model in memory this long after the last question, so follow-ups start quickly. When Wiki AI
# closes it asks Ollama to free the memory straight away (see release_models); this is only the fallback.
KEEP_ALIVE = "10m"
_used = set()  # models this run has loaded


def release_models(timeout=5):
    """Ask Ollama to unload the models Wiki AI used, freeing their memory (several GB). Returns their names."""
    released = []
    for model in sorted(_used):
        try:
            r = requests.post(f"{HOST}/api/generate", json={"model": model, "keep_alive": 0}, timeout=timeout)
            if r.ok:
                released.append(model)
        except requests.RequestException:
            pass  # Ollama isn't running: nothing is loaded
    _used.clear()
    return released


# The most a single reply may write (thinking included). Real answers in devtools/eval.py took at most about 2,300.
# Without a limit, a model stuck repeating itself never stops: Ollama makes room by dropping the oldest part of the
# conversation and goes on, up to ten times the context (163,840 tokens, 69 minutes, seen with deepseek-r1:1.5b).
MAX_REPLY_TOKENS = 6144


def embed(model, texts, timeout=30):
    """Embedding vectors for texts (unit length), or None when Ollama or the model isn't there."""
    try:
        r = requests.post(f"{HOST}/api/embed", json={"model": model, "input": list(texts), "keep_alive": "10m"},
                          timeout=timeout)
        if r.status_code != 200:
            return None
        vectors = r.json().get("embeddings") or None
    except (requests.RequestException, ValueError):
        return None
    if not vectors or len(vectors) != len(texts):
        return None
    out = []
    for v in vectors:
        n = sum(x * x for x in v) ** 0.5 or 1.0
        out.append([x / n for x in v])
    return out


def chat_stream(model, messages, tools=None, num_ctx=16384, temperature=0.6):
    """Yield dicts with keys thinking, content, tool_calls (list), done, done_reason ("stop", "length"...)."""
    think = model not in _no_think
    _used.add(model)
    payload = {"model": model, "messages": messages, "stream": True, "keep_alive": KEEP_ALIVE,
               "options": {"num_ctx": num_ctx, "temperature": temperature, "num_predict": MAX_REPLY_TOKENS}}
    if tools:
        payload["tools"] = tools
    if think:
        payload["think"] = True
    try:
        r = requests.post(f"{HOST}/api/chat", json=payload, stream=True, timeout=(10, 900))
    except requests.ConnectionError:
        raise OllamaError("Ollama isn't running. Start it from the Setup screen, then try again.")
    try:
        if r.status_code != 200:
            text = r.text
            low = text.lower()
            if think and re.search(r"(does not|doesn't) support think|think(ing)? (is )?not supported|"
                                   r"invalid think|unknown field \W*think", low):
                _no_think.add(model)
                r.close()
                yield from chat_stream(model, messages, tools, num_ctx, temperature)
                return
            if "does not support tools" in low:
                raise ToolsUnsupported(text[:300])
            if r.status_code == 404:
                raise ModelMissing(f"Model {model} isn't installed. Download it on the Setup screen.")
            raise OllamaError(f"Ollama error {r.status_code}: {text[:300]}")
        for line in r.iter_lines():
            if not line:
                continue
            obj = json.loads(line)
            if obj.get("error"):
                raise OllamaError(obj["error"])
            msg = obj.get("message") or {}
            out = {"thinking": msg.get("thinking") or "", "content": msg.get("content") or "",
                   "tool_calls": msg.get("tool_calls") or [], "done": bool(obj.get("done")),
                   "done_reason": obj.get("done_reason") or ""}
            if obj.get("done"):  # how much it read and wrote, and how long each took (nanoseconds)
                out["usage"] = {k: obj.get(k) or 0 for k in ("prompt_eval_count", "prompt_eval_duration",
                                                              "eval_count", "eval_duration")}
            yield out
            if obj.get("done"):
                break
    finally:
        r.close()
