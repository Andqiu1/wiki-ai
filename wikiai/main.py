"""Start Wiki AI: run the local server and open it in a native window (or the browser as a fallback)."""

import argparse
import atexit
import logging
import os
import signal
import socket
import sys
import threading
import time
import webbrowser
from logging.handlers import RotatingFileHandler

from werkzeug.serving import make_server

from wikiai import __version__
from wikiai.paths import app_data_dir

log = logging.getLogger("wikiai")


def setup_logging():
    logdir = app_data_dir() / "logs"
    logdir.mkdir(exist_ok=True)
    handlers = [RotatingFileHandler(logdir / "wikiai.log", maxBytes=2_000_000, backupCount=2, encoding="utf-8")]
    if sys.stderr is not None:  # windowed builds have no console
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s",
                        handlers=handlers)


def free_port(preferred=8765):
    for port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("no free port")


class JsApi:
    """Functions the page can call when running inside the native window."""

    def __init__(self):
        self._window = None  # private: pywebview exposes public attributes to the page

    def choose_folder(self):
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "FOLDER", None) or webview.FOLDER_DIALOG
        result = self._window.create_file_dialog(kind)
        return result[0] if result else None


_released = threading.Event()


def release_memory():
    """On the way out: have Ollama unload DeepSeek now instead of holding its memory for minutes after."""
    if _released.is_set():
        return
    _released.set()
    from wikiai import ollama
    names = ollama.release_models()
    if names:
        log.info("asked Ollama to free the memory of %s", ", ".join(names))


def watch_quit_signals():
    """
    Closing the Terminal window (SIGHUP) or being stopped (SIGTERM) would otherwise end the app without freeing
    the model's memory. The main thread may be busy running the app window, so a helper thread does the
    clean-up: Python writes each signal's number to a pipe, and the thread reads it there.
    """
    if os.name != "posix":
        return  # on Windows, closing the window is the way to quit
    nums = {signal.SIGHUP, signal.SIGTERM}
    r, w = os.pipe()
    os.set_blocking(w, False)
    signal.set_wakeup_fd(w)
    for n in nums:
        signal.signal(n, lambda *a: None)  # handled by the thread below

    def wait():
        while True:
            data = os.read(r, 64)
            if any(b in nums for b in data):
                release_memory()
                os._exit(0)

    threading.Thread(target=wait, daemon=True, name="quit-signals").start()


def main():
    ap = argparse.ArgumentParser(description="Wiki AI: offline Wikipedia + local DeepSeek")
    ap.add_argument("--browser", action="store_true", help="open in your web browser instead of an app window")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-open", action="store_true", help="just run the server (for testing)")
    args = ap.parse_args()

    setup_logging()
    from wikiai import install, ollama, server  # imported after logging is configured
    install.use_system_certificates()

    log.info("Wiki AI %s starting", __version__)
    print(f"Wiki AI {__version__}", flush=True)  # so the Terminal window shows which version this is
    atexit.register(release_memory)
    watch_quit_signals()
    server.adopt_existing_wikipedia()
    server.load_wiki()
    threading.Thread(target=ollama.start, daemon=True).start()  # start Ollama early if it's installed

    port = free_port(args.port)
    httpd = make_server("127.0.0.1", port, server.app, threaded=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}/"
    log.info("serving on %s", url)

    if args.no_open:
        print(url, flush=True)
        _wait_forever(httpd)
        return

    if not args.browser:
        try:
            import webview
            api = JsApi()
            window = webview.create_window(f"Wiki AI {__version__}", url, width=1440, height=920, min_size=(900, 600), js_api=api,
                                           text_select=True)  # pywebview blocks selecting text unless told
            api._window = window
            window.events.closing += release_memory  # closing the window or quitting (Cmd-Q) frees DeepSeek's memory
            webview.start()  # returns when the window is closed
            release_memory()
            httpd.shutdown()
            return
        except Exception as e:  # no GUI toolkit available: use the browser
            log.warning("native window unavailable (%s); opening the browser instead", e)

    webbrowser.open(url)
    print(f"Wiki AI is running at {url}  (close this window or press Ctrl+C to quit)", flush=True)
    _wait_forever(httpd)


def _wait_forever(httpd):
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        release_memory()
        httpd.shutdown()


if __name__ == "__main__":
    main()
