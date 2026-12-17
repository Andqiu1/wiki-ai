"""The local web server behind the app window: setup, Wikipedia pages, search, and questions."""

import datetime as dt
import html
import json
import logging
import re
import sys
import threading
import time
import webbrowser
from pathlib import Path
from urllib.parse import quote, urlsplit

from flask import Flask, Response, jsonify, redirect, request, send_file, stream_with_context

from wikiai import __version__, chats, install, kiwix, ollama, training
from wikiai.agent import Session
from wikiai.home import build_home
from wikiai.paths import EDITION, LOOKUP_LIMITS, PACKAGE_DIR, load_settings, lookup_limit, save_settings
from wikiai.zimwiki import Wiki, find_newest_zim, safe_snippet

log = logging.getLogger("wikiai.server")

app = Flask(__name__)
app.url_map.merge_slashes = False

STATE = {"wiki": None, "wiki_path": None, "tool_model": {}, "model_adopted": False}
STATE_LOCK = threading.Lock()
TOOL_MODEL_LOCK = threading.Lock()  # the Setup screen polls every second: create the tool-enabled copy only once
DOWNLOAD = kiwix.Download()
PULL = ollama.Pull()
OLLAMA_INSTALL = install.OllamaInstall()
MEMORY_GB = ollama.total_memory_gb()


LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


@app.before_request
def only_this_computer():
    """
    The app's window is the only thing meant to talk to this server. A web page open in the user's browser could
    otherwise post to http://127.0.0.1:8765 (starting a 120 GB download, say) or, with DNS rebinding, read the
    saved chats: so the address asked for must be this computer's, and so must the page that is asking.
    """
    origin = request.headers.get("Origin")
    if urlsplit("//" + request.host).hostname not in LOCAL_HOSTS or (
            origin and urlsplit(origin).hostname not in LOCAL_HOSTS):
        return jsonify(error="Wiki AI only answers its own window."), 403
    return None


def body():
    """The request's JSON object ({} when it isn't one)."""
    data = request.get_json(force=True, silent=True)
    return data if isinstance(data, dict) else {}


def text_field(data, key):
    """A string field of a request, stripped ("" when it's missing or not a string)."""
    value = data.get(key)
    return value.strip() if isinstance(value, str) else ""


# ---------------------------------------------------------------------------
# State helpers
# ---------------------------------------------------------------------------
def load_wiki(force=False):
    settings = load_settings()
    try:
        newest = find_newest_zim(settings["zim_dir"])
    except OSError:
        log.exception("could not look in %s", settings["zim_dir"])
        newest = None
    with STATE_LOCK:
        if newest is None:
            STATE["wiki"], STATE["wiki_path"] = None, None
            return None
        if force or STATE["wiki_path"] != str(newest):
            try:
                STATE["wiki"] = Wiki(newest)
                STATE["wiki_path"] = str(newest)
                log.info("opened %s", newest)
            except Exception:
                log.exception("could not open %s", newest)
                STATE["wiki"], STATE["wiki_path"] = None, None
        return STATE["wiki"]


def wiki():
    return STATE["wiki"]


def tool_model(base):
    """(model, mode) for a base model, creating the tool-enabled DeepSeek copy once."""
    cached = STATE["tool_model"].get(base)
    if cached:
        return cached
    with TOOL_MODEL_LOCK:
        cached = STATE["tool_model"].get(base)
        if cached:
            return cached
        if not ollama.has_model(base):
            return None
        result = ollama.ensure_tool_model(base)
        STATE["tool_model"][base] = result
        return result


def wiki_url(path):
    return "/wiki/" + quote(path, safe="/")


# Wikipedia pages may only use what's on this computer: anything from the internet is blocked, so a page
# looks and works the same with or without a connection (and nothing is fetched from outside behind your back).
OFFLINE_ONLY = ("default-src 'self' data: blob:; script-src 'self' 'unsafe-inline' 'unsafe-eval' data: blob:; "
                "style-src 'self' 'unsafe-inline' data:; img-src 'self' data: blob:; font-src 'self' data:; "
                "media-src 'self' data: blob:; connect-src 'self'; frame-src 'self'; object-src 'none'")


def offline_only(resp):
    resp.headers["Content-Security-Policy"] = OFFLINE_ONLY
    return resp


# ---------------------------------------------------------------------------
# "Keep existing" edition: use the Wikipedia file and model already on this computer
# ---------------------------------------------------------------------------
def _candidate_dirs():
    home = Path.home()
    return [home / "Wikipedia", home / "Downloads", home / "Documents", home / "Desktop", home]


def adopt_existing_wikipedia():
    if EDITION != "existing":
        return
    settings = load_settings()
    changes = {}
    folder = settings["zim_dir"]
    if not settings.get("folder_chosen") and find_newest_zim(folder) is None:
        for cand in _candidate_dirs():
            if cand.is_dir() and find_newest_zim(cand) is not None:
                folder = str(cand)
                changes["zim_dir"] = folder
                break
    newest = find_newest_zim(folder)
    if newest is not None and not settings.get("adopted"):
        m = re.search(r"_(maxi|nopic|mini)_\d{4}-\d{2}\.zim$", newest.name)
        if m:
            changes["flavour"] = m.group(1)
        changes["adopted"] = True
    if changes:
        save_settings(**changes)
        log.info("using existing Wikipedia: %s", newest)


def adopt_existing_model(installed):
    """Pick an installed DeepSeek model instead of downloading one (once per run, never over a user choice)."""
    if EDITION != "existing" or STATE["model_adopted"] or not installed:
        return
    STATE["model_adopted"] = True
    settings = load_settings()
    if settings.get("model_chosen") or ollama.has_model(settings["base_model"]):
        return
    prefs = ["deepseek-r1:14b", "deepseek-r1:8b", "deepseek-r1:32b", "deepseek-r1:7b", "deepseek-r1:latest"]
    pick = next((m for m in prefs if m in installed), None)
    pick = pick or next((m for m in installed if m.startswith("deepseek-r1")), None)
    pick = pick or next((m for m in installed if "deepseek" in m), None)
    if pick:
        save_settings(base_model=pick)
        log.info("using existing model: %s", pick)


def not_ready():
    return jsonify(error="Wikipedia isn't set up yet. Open Setup to download it."), 409


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
@app.get("/")
def index():
    return send_file(PACKAGE_DIR / "web" / "index.html")


@app.get("/favicon.ico")
def favicon():
    return "", 204


@app.get("/api/info")
def api_info():
    w = wiki()
    if w is None:
        return jsonify(ready=False, version=__version__)
    me = w.main_entry()
    return jsonify(ready=True, version=__version__, title=w.title, date=w.date, name=w.name,
                   file=Path(w.path).name, articles=w.zim.article_count, fulltext=w.searcher is not None,
                   main="/home", kiwix_main=wiki_url(me.path) if me else None)


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------
@app.get("/api/setup/status")
def setup_status():
    settings = load_settings()
    ost = ollama.status()
    models = ollama.list_models() if ost["running"] else None
    known = models is not None  # Ollama answered: an empty list then really means no models
    # not the tool-enabled copies, and not embedding models (they can't answer; search may use one to rerank)
    bases = [m for m in models or [] if "-wiki:" not in m and "embed" not in m.split(":")[0]]
    if known:
        adopt_existing_model(bases)
        settings = load_settings()
    base = settings["base_model"]
    if known and not settings.get("model_chosen") and not ollama.has_model(base, models):
        # Nothing picked and nothing to use yet (a fresh install): start from the model suggested for this computer.
        pick = next((o["name"] for o in ollama.model_options(bases, MEMORY_GB) if o["suggested"]), None)
        if pick and pick != base:
            settings = save_settings(base_model=pick)
            base = pick
    pull = PULL.snapshot()
    model_present = known and ollama.has_model(base, models)
    tm, model_error = None, None
    if model_present and ost["version_ok"]:
        try:
            tm = tool_model(base)
        except Exception as e:
            log.exception("tool model setup failed")
            model_error = f"Couldn't enable tool calls: {e}"
    w = wiki()
    cached_latest = kiwix._latest_cache.get(settings["flavour"])
    latest = cached_latest[1] if cached_latest else None
    current = Path(STATE["wiki_path"]).name if STATE["wiki_path"] else None
    update_available = bool(latest and current and latest["date"] > _date_of(current))
    ready = bool(w is not None and tm and ost["running"])
    return jsonify(
        ready=ready, version=__version__, edition=EDITION,
        ollama=dict(ost, install=OLLAMA_INSTALL.snapshot(), can_install=sys.platform in ("darwin", "win32")),
        model={"base": base, "present": bool(model_present), "installed": bases, "memory": MEMORY_GB,
               "options": ollama.model_options(bases, MEMORY_GB),
               "using": tm[0] if tm else None, "tools": tm[1] if tm else None, "pull": pull, "error": model_error},
        limits={key: {"value": lookup_limit(settings, key), "min": lo, "max": hi}
                for key, (lo, hi) in LOOKUP_LIMITS.items()},
        wiki={"dir": settings["zim_dir"], "flavour": settings["flavour"], "flavours": kiwix.FLAVOURS,
              "current": current, "current_date": w.date if w else None,
              "local": kiwix.local_files(settings["zim_dir"]), "latest": latest,
              "update_available": update_available, "download": DOWNLOAD.snapshot()},
    )


def _date_of(name):
    m = re.search(r"(\d{4}-\d{2})", name or "")
    return m.group(1) if m else "0000-00"


@app.post("/api/setup/ollama/start")
def setup_start_ollama():
    ok = ollama.start()
    return jsonify(ok=ok)


@app.post("/api/setup/ollama/install")
def setup_install_ollama():
    """Download and install Ollama (Mac and Windows), then start it; progress shows in the setup status."""
    OLLAMA_INSTALL.start()
    return jsonify(ok=True)


@app.post("/api/setup/model")
def setup_model():
    data = body()
    base = text_field(data, "base")
    if not base:
        return jsonify(error="no model"), 400
    if ollama.has_model(base):
        save_settings(base_model=base, model_chosen=True)
    elif data.get("download", True):  # a model that isn't here yet becomes the choice once its download starts
        save_settings(base_model=base, model_chosen=True)
        PULL.start(base)
    else:
        return jsonify(error="not installed"), 409
    return jsonify(ok=True)


@app.post("/api/setup/limits")
def setup_limits():
    """The lookup limits set with the sliders in Setup: {max_steps?, app_reads?}, whole numbers in their range."""
    data = body()
    changes = {}
    for key, (lo, hi) in LOOKUP_LIMITS.items():
        if key not in data:
            continue
        value = data[key]
        if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
            return jsonify(error=f"{key} must be a whole number from {lo} to {hi}"), 400
        changes[key] = value
    if not changes:
        return jsonify(error="nothing to change"), 400
    settings = save_settings(**changes)
    return jsonify(ok=True, **{key: lookup_limit(settings, key) for key in LOOKUP_LIMITS})


@app.get("/api/training")
def training_status():
    """The LoRA training run (devtools/lora/run_all.sh), when this copy of the app has the training tools."""
    if not training.available():
        return jsonify(available=False)
    return jsonify(training.status())


@app.post("/api/training/start")
def training_start():
    data = body()
    error = training.start(**data) if isinstance(data, dict) else "Bad request."
    return (jsonify(error=error), 400) if error else jsonify(ok=True)


@app.post("/api/training/settings")
def training_settings():
    """Save the run's settings; run_all.sh reads them at the start of each stage."""
    if not training.available():
        return jsonify(error="Training isn't available in this copy of Wiki AI."), 400
    data = body()
    error = training.save_settings(data) if isinstance(data, dict) and data else "Nothing to save."
    return (jsonify(error=error), 400) if error else jsonify(ok=True, settings=training.load_settings())


@app.post("/api/training/stop")
def training_stop():
    if not training.available():
        return jsonify(error="Training isn't available in this copy of Wiki AI."), 400
    return jsonify(ok=True, stopped=training.stop())


@app.post("/api/setup/wiki/check")
def setup_wiki_check():
    data = body()
    flavour = data.get("flavour") or load_settings()["flavour"]
    if not isinstance(flavour, str) or flavour not in kiwix.FLAVOURS:
        return jsonify(error="That isn't a Wikipedia edition."), 400
    save_settings(flavour=flavour)
    try:
        return jsonify(latest=kiwix.latest(flavour, refresh=bool(data.get("refresh"))))
    except Exception as e:
        return jsonify(error=_kiwix_error(e), offline=kiwix.is_connection_error(e)), 502


def _kiwix_error(e):
    return kiwix.OFFLINE_MESSAGE if kiwix.is_connection_error(e) else f"Couldn't reach Kiwix: {e}"


@app.post("/api/setup/wiki/download")
def setup_wiki_download():
    settings = load_settings()
    name = ((request.get_json(silent=True) or {}).get("name") or "").strip()
    try:
        if name:  # a specific snapshot, e.g. the previous one when the newest isn't on the mirrors yet
            if not kiwix.NAME_RE.match(name):
                return jsonify(error="That isn't a Wikipedia file name."), 400
            info = kiwix.file_info(name)
        else:
            # resume a half-finished download of this edition before starting anything new
            # (a damaged .part.corrupt counts too: downloading it again repairs it piece by piece)
            parts = [n for n in (kiwix.partial_name(f["name"]) for f in kiwix.local_files(settings["zim_dir"])
                                 if f.get("partial") and f["size"] > 0)
                     if n and kiwix.NAME_RE.match(n) and kiwix.NAME_RE.match(n).group(1) == settings["flavour"]]
            info = kiwix.file_info(parts[-1]) if parts else kiwix.latest(settings["flavour"])
    except Exception as e:
        return jsonify(error=_kiwix_error(e), offline=kiwix.is_connection_error(e)), 502
    try:
        DOWNLOAD.start(info, settings["zim_dir"], verify=settings.get("verify_download", True),
                       on_complete=lambda dest: load_wiki())
    except OSError as e:  # the folder can't be made or written to (a drive that was unplugged, say)
        return jsonify(error=f"The download could not start: {e}"), 500
    return jsonify(ok=True)


@app.post("/api/setup/wiki/pause")
def setup_wiki_pause():
    DOWNLOAD.pause()
    return jsonify(ok=True)


@app.post("/api/setup/folder")
def setup_folder():
    folder = text_field(body(), "zim_dir")
    if not folder:
        return jsonify(error="no folder"), 400
    if DOWNLOAD.running():  # the download would finish in the old folder, where the app no longer looks
        return jsonify(error="Wikipedia is downloading into the current folder. Pause it before changing folders."), 409
    try:
        p = Path(folder).expanduser()
        p.mkdir(parents=True, exist_ok=True)
    except (OSError, RuntimeError) as e:  # RuntimeError: "~nosuchuser"
        return jsonify(error=str(e)), 400
    save_settings(zim_dir=str(p), folder_chosen=True)
    load_wiki(force=True)
    return jsonify(ok=True)


@app.post("/api/setup/reload")
def setup_reload():
    load_wiki(force=True)
    return jsonify(ok=wiki() is not None)


@app.post("/api/open-external")
def open_external():
    url = text_field(body(), "url")
    if url.startswith(("http://", "https://")):
        webbrowser.open(url)
        return jsonify(ok=True)
    return jsonify(error="bad url"), 400


# ---------------------------------------------------------------------------
# Wikipedia
# ---------------------------------------------------------------------------
@app.get("/api/suggest")
def api_suggest():
    w = wiki()
    if w is None:
        return jsonify([])
    return jsonify([dict(h, url=wiki_url(h["path"])) for h in w.suggest(request.args.get("q", ""), 10)])


@app.get("/api/search")
def api_search():
    w = wiki()
    if w is None:
        return not_ready()
    try:
        start = min(max(0, int(request.args.get("start", 0))), 100_000)
    except ValueError:
        start = 0
    total, res = w.fulltext(request.args.get("q", ""), 25, start)
    return jsonify(total=total, start=start, results=[
        {"title": r["title"], "url": wiki_url(r["path"]), "snippet": safe_snippet(r["snippet"])} for r in res])


@app.get("/api/random")
def api_random():
    w = wiki()
    if w is None:
        return jsonify(url=None)
    for _ in range(20):
        e = w.resolve(w.zim.get_random_entry())
        try:
            if e.get_item().mimetype.startswith("text/html"):
                return jsonify(url=wiki_url(e.path), title=e.title)
        except Exception:
            pass
    return jsonify(url=None)


@app.get("/go")
def go():
    w = wiki()
    title, _, section = request.args.get("title", "").partition("#")  # "Title#Section" from an answer's link
    e = w.find(title)[0] if w else None
    if e is None:
        return (f"<p style='font:16px system-ui;padding:2em'>No article called <b>{html.escape(title)}</b> "
                f"in this snapshot.</p>", 404)
    anchor = "#" + quote(section.strip().replace(" ", "_"), safe="") if section.strip() else ""
    return redirect(wiki_url(e.path) + anchor)


@app.get("/home")
def home_page():
    w = wiki()
    if w is None:
        return ("<p style='font:16px system-ui;padding:2em'>Wikipedia isn't set up yet. Open Setup.</p>", 404)
    day = dt.date.today()
    if request.args.get("date"):
        try:
            day = dt.date.fromisoformat(request.args["date"])
        except ValueError:
            return "Not a date (use YYYY-MM-DD).", 400
    try:
        return offline_only(Response(build_home(w, day), mimetype="text/html"))
    except Exception:
        log.exception("home page failed")
        me = w.main_entry()
        return redirect(wiki_url(me.path)) if me else ("Main page unavailable.", 500)


@app.get("/wiki/")
def wiki_home():
    w = wiki()
    me = w.main_entry() if w else None
    return redirect(wiki_url(me.path)) if me else ("No Wikipedia file is open yet.", 404)


@app.get("/wiki/<path:path>")
def wiki_content(path):
    w = wiki()
    e = w.entry(path) if w else None
    if e is None:
        return (f"<p style='font:16px system-ui;padding:2em'>Not in this snapshot: {html.escape(path)}</p>", 404)
    if e.is_redirect:
        return redirect(wiki_url(w.resolve(e).path))
    item = e.get_item()
    resp = Response(bytes(item.content), mimetype=item.mimetype)
    if item.mimetype.startswith("text/html"):
        return offline_only(resp)
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


# ---------------------------------------------------------------------------
# Chat history
# ---------------------------------------------------------------------------
@app.get("/api/chats")
def chats_list():
    return jsonify(chats.list_chats())


@app.get("/api/chats/<chat_id>")
def chats_get(chat_id):
    try:
        return jsonify(chats.load(chat_id))
    except KeyError:
        return jsonify(error="not found"), 404


@app.patch("/api/chats/<chat_id>")
def chats_rename(chat_id):
    try:
        c = chats.rename(chat_id, text_field(body(), "title"))
        return jsonify(id=c["id"], title=c["title"])
    except KeyError:
        return jsonify(error="not found"), 404


@app.delete("/api/chats/<chat_id>")
def chats_delete(chat_id):
    try:
        chats.delete(chat_id)
        return jsonify(ok=True)
    except KeyError:
        return jsonify(error="not found"), 404


# ---------------------------------------------------------------------------
# Questions
# ---------------------------------------------------------------------------
@app.post("/api/ask")
def api_ask():
    w = wiki()
    if w is None:
        return not_ready()
    data = body()
    question = text_field(data, "question")
    if not question:
        return jsonify(error="empty question"), 400
    settings = load_settings()
    base = text_field(data, "model") or settings["base_model"]
    chat = None
    if text_field(data, "chat_id"):
        try:
            chat = chats.load(text_field(data, "chat_id"))
        except KeyError:
            chat = None
    history = chats.history_for_model(chat) if chat else []
    page = text_field(data, "page") or None
    auto = data.get("auto", True) is not False

    def run_session():
        tm = tool_model(base)
        if tm is None:
            raise ollama.OllamaError(f"Model {base} isn't installed. Download it on the Setup screen.")
        model, mode = tm
        session = Session(w, settings, model, mode, question, history, page, auto, fallback_model=base)
        yield from session.run()
        if session.fell_back or session.recreated:  # remember what worked for the next question
            STATE["tool_model"][base] = (session.model, session.mode)

    def gen():
        nonlocal chat
        if chat is None:
            chat = chats.create(question)
            yield json.dumps({"t": "chat", "id": chat["id"], "title": chat["title"], "new": True}) + "\n"
        steps, saved, answer = [""], [], None  # thinking per model step, as the Thinking box shows it
        try:
            for line in run_session():
                ev = json.loads(line)
                if ev["t"] == "step" and ev["n"] > 0:
                    steps.append("")
                elif ev["t"] == "think":
                    steps[-1] += ev["d"]
                elif ev["t"] == "think_reset":
                    steps[-1] = ev["d"]
                elif ev["t"] in ("tool_call", "tool_result", "note", "final"):
                    saved.append(ev)
                    if ev["t"] == "final":
                        answer = ev["text"]
                yield line
        except ollama.OllamaError as e:
            yield json.dumps({"t": "error", "d": str(e)}) + "\n"
        except Exception as e:
            log.exception("ask failed")
            yield json.dumps({"t": "error", "d": f"{type(e).__name__}: {e}"}) + "\n"
        if answer is not None:
            thinking = "\n\n. . .\n\n".join(t for t in steps if t.strip())
            events = ([{"t": "think", "d": thinking}] if thinking else []) + saved
            chats.append_turn(chat["id"], {"question": question, "answer": answer, "events": events,
                                           "time": time.time(), "model": base})

    return Response(stream_with_context(gen()), mimetype="application/x-ndjson",
                    headers={"Cache-Control": "no-cache"})
