"""Start Wiki AI: run the local server and open it in a native window (or the browser as a fallback)."""

import argparse
import logging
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


def main():
    ap = argparse.ArgumentParser(description="Wiki AI: offline Wikipedia + local DeepSeek")
    ap.add_argument("--browser", action="store_true", help="open in your web browser instead of an app window")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-open", action="store_true", help="just run the server (for testing)")
    args = ap.parse_args()

    setup_logging()
    from wikiai import ollama, server  # imported after logging is configured

    log.info("Wiki AI %s starting", __version__)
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
            window = webview.create_window("Wiki AI", url, width=1440, height=920, min_size=(900, 600), js_api=api)
            api._window = window
            webview.start()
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
        httpd.shutdown()


if __name__ == "__main__":
    main()
