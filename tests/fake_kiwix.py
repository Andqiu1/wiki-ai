"""A stand-in for download.kiwix.org and its mirrors, with ways to break it like the real thing breaks."""

import hashlib
import re
import threading
import time
from pathlib import Path

from flask import Flask, Response, abort, redirect, request
from werkzeug.serving import make_server


def bencode(x):
    if isinstance(x, int):
        return b"i%de" % x
    if isinstance(x, str):
        x = x.encode()
    if isinstance(x, bytes):
        return b"%d:%s" % (len(x), x)
    if isinstance(x, list):
        return b"l" + b"".join(map(bencode, x)) + b"e"
    return b"d" + b"".join(bencode(k) + bencode(v) for k, v in sorted(x.items())) + b"e"


class FakeKiwix:
    """
    Options: bad_redirect (the redirector sends you to a mirror without the file; the mirror list has a good
    one), missing (file names no mirror has), no_meta4 (only a .torrent lists the mirrors), block_default_ua
    (403 for python-requests' own User-Agent), drop_once (the connection breaks a third of the way through),
    rate (bytes per second each download is limited to).
    """

    def __init__(self, folder, **options):
        self.folder = Path(folder)
        self.o = options
        self.dropped = False
        self.requests = []
        self.app = self._make_app()
        self.server = make_server("127.0.0.1", 0, self.app, threaded=True)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()

    def _make_app(self):
        app = Flask("fake_kiwix")
        o, folder = self.o, self.folder
        missing = set(o.get("missing") or ())

        @app.before_request
        def note():
            self.requests.append((request.path, request.headers.get("User-Agent", "")))
            if o.get("block_default_ua") and request.headers.get("User-Agent", "").startswith("python-requests"):
                abort(403)

        @app.get("/zim/wikipedia/")
        def listing():
            names = ["wikipedia_en_all_maxi_2025-08.zim", "wikipedia_en_all_mini_2026-11.zim",
                     "wikipedia_en_100_2026-08.zim"] + [f.name for f in folder.glob("*.zim")]
            return "<pre>" + "".join(f'<a href="{n}">{n}</a>  10-Nov-2026 12:00  115G\n' for n in names) + "</pre>"

        @app.get("/badmirror/<name>")
        def badmirror(name):
            abort(404)

        @app.route("/zim/wikipedia/<name>", methods=["GET", "HEAD"])
        def file(name):
            real = re.sub(r"\.(meta4|torrent|sha256)$", "", name)
            path = folder / real
            if not path.exists():
                abort(404)
            if name.endswith(".meta4"):
                if o.get("no_meta4"):
                    abort(404)
                urls = [f'<url location="xx" priority="1">{self.base}/badmirror/{real}</url>']
                if real not in missing:
                    urls.append(f'<url location="yy" priority="2">{self.base}/mirror/{real}</url>')
                sha = hashlib.sha256(path.read_bytes()).hexdigest()
                return Response(f'<?xml version="1.0" encoding="UTF-8"?><metalink xmlns="urn:ietf:params:xml:ns:metalink">'
                                f'<file name="{real}"><size>{path.stat().st_size}</size><hash type="sha-256">{sha}</hash>'
                                f'{"".join(urls)}</file></metalink>', mimetype="application/metalink4+xml")
            if name.endswith(".torrent"):
                seeds = [f"{self.base}/badmirror/"] + ([] if real in missing else [f"{self.base}/mirror/"])
                return Response(bencode({"announce": "udp://x", "url-list": seeds,
                                         "info": {"name": real, "length": path.stat().st_size,
                                                  "piece length": 1 << 20, "pieces": b"x" * 20}}),
                                mimetype="application/x-bittorrent")
            if name.endswith(".sha256"):
                return f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {real}\n"
            if real in missing or (o.get("bad_redirect") and not missing):
                return redirect(f"/badmirror/{real}", 302)
            return redirect(f"/mirror/{real}", 302)

        @app.route("/mirror/<name>", methods=["GET", "HEAD"])
        def mirror(name):
            path = folder / name
            size = path.stat().st_size
            start = 0
            if request.headers.get("Range"):
                start = int(re.match(r"bytes=(\d+)-", request.headers["Range"]).group(1))
                if start >= size:
                    return Response(status=416, headers={"Content-Range": f"bytes */{size}"})
            if request.method == "HEAD":
                return Response(status=200, headers={"Content-Length": str(size), "Accept-Ranges": "bytes"})

            def gen():
                sent = 0
                began = time.time()
                with open(path, "rb") as f:
                    f.seek(start)
                    while buf := f.read(64 * 1024):
                        yield buf
                        sent += len(buf)
                        if o.get("rate"):
                            ahead = sent / o["rate"] - (time.time() - began)
                            if ahead > 0:
                                time.sleep(ahead)
                        if o.get("drop_once") and not self.dropped and start + sent > size // 3:
                            self.dropped = True
                            raise ConnectionResetError("simulated network drop")

            headers = {"Content-Length": str(size - start), "Accept-Ranges": "bytes"}
            if start:
                headers["Content-Range"] = f"bytes {start}-{size - 1}/{size}"
            return Response(gen(), status=206 if start else 200, headers=headers, mimetype="application/octet-stream")

        return app
