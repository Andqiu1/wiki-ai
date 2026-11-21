"""A stand-in for download.kiwix.org and its mirrors, with ways to break it like the real thing breaks."""

import collections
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

    The .meta4 lists /badmirror/ (404) first, then one mirror per entry of `mirrors` (default ["good"]), each
    behaving as named: good, corrupt (wrong bytes, honest headers), short (half the body, headers claim all),
    wrongstart (ignores the requested start, says so in Content-Range), ignore_range (200 with the whole file),
    missing (404), unreachable (nothing answers: like no internet). It includes a SHA-1 for every piece of `piece_length` bytes (default 256 KiB) unless
    no_pieces. redirect_mode sends the redirector to /m/<mode>/ instead of /mirror/. `served` counts the file
    bytes each mirror behaviour sent, `ranges` the byte ranges asked of it.
    """

    def __init__(self, folder, **options):
        self.folder = Path(folder)
        self.o = options
        self.dropped = False
        self.requests = []
        self.served = collections.Counter()
        self.ranges = []  # (mirror behaviour, first byte, last byte) of every piece request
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
                    for i, mode in enumerate(o.get("mirrors") or ["good"]):
                        base = "http://127.0.0.1:9" if mode == "unreachable" else self.base  # nothing listens there
                        urls.append(f'<url location="yy" priority="{i + 2}">{base}/m/{mode}/{real}</url>')
                data = path.read_bytes()
                sha = hashlib.sha256(data).hexdigest()
                pieces = ""
                if not o.get("no_pieces"):
                    plen = o.get("piece_length", 1 << 18)
                    pieces = (f'<pieces length="{plen}" type="sha-1">' +
                              "".join(f"<hash>{hashlib.sha1(data[i:i + plen]).hexdigest()}</hash>"
                                      for i in range(0, len(data), plen)) + "</pieces>")
                return Response(f'<?xml version="1.0" encoding="UTF-8"?><metalink xmlns="urn:ietf:params:xml:ns:metalink">'
                                f'<file name="{real}"><size>{len(data)}</size><hash type="sha-256">{sha}</hash>'
                                f'{pieces}{"".join(urls)}</file></metalink>', mimetype="application/metalink4+xml")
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
            if o.get("redirect_mode"):
                return redirect(f"/m/{o['redirect_mode']}/{real}", 302)
            return redirect(f"/mirror/{real}", 302)

        @app.route("/m/<mode>/<name>", methods=["GET", "HEAD"])
        def behaving(mode, name):
            path = folder / name
            if mode == "missing" or not path.exists():
                abort(404)
            data = path.read_bytes()
            size = len(data)
            if request.method == "HEAD":
                return Response(status=200, headers={"Content-Length": str(size), "Accept-Ranges": "bytes"})
            m = re.match(r"bytes=(\d+)-(\d*)", request.headers.get("Range", ""))
            headers = {"Accept-Ranges": "bytes"}
            if m and mode != "ignore_range":
                a = int(m.group(1))
                b = min(int(m.group(2)) if m.group(2) else size - 1, size - 1)
                self.ranges.append((mode, a, b))
                if a >= size:
                    return Response(status=416, headers={"Content-Range": f"bytes */{size}"})
                if mode == "wrongstart":
                    a = min(a + 4096, b)
                body, status = data[a:b + 1], 206
                headers["Content-Range"] = f"bytes {a}-{b}/{size}"
                start = a
                if mode == "short":
                    body = body[:len(body) // 2]
            else:
                body, status, start = data, 200, 0
            if mode == "corrupt":
                body = body.translate(bytes(range(255, -1, -1)))

            def gen():
                sent = 0
                began = time.time()
                for i in range(0, len(body), 64 * 1024):
                    buf = body[i:i + 64 * 1024]
                    yield buf
                    sent += len(buf)
                    self.served[mode] += len(buf)
                    if o.get("rate"):
                        ahead = sent / o["rate"] - (time.time() - began)
                        if ahead > 0:
                            time.sleep(ahead)
                    if o.get("drop_once") and not self.dropped and start + sent > size // 3:
                        self.dropped = True
                        raise ConnectionResetError("simulated network drop")

            headers["Content-Length"] = str(len(body))
            return Response(gen(), status=status, headers=headers, mimetype="application/octet-stream")

        @app.route("/mirror/<name>", methods=["GET", "HEAD"])
        def mirror(name):
            path = folder / name
            size = path.stat().st_size
            start, end = 0, size - 1
            if request.headers.get("Range"):
                m = re.match(r"bytes=(\d+)-(\d*)", request.headers["Range"])
                start = int(m.group(1))
                end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
                if start >= size:
                    return Response(status=416, headers={"Content-Range": f"bytes */{size}"})
            if request.method == "HEAD":
                return Response(status=200, headers={"Content-Length": str(size), "Accept-Ranges": "bytes"})

            def gen():
                sent = 0
                began = time.time()
                with open(path, "rb") as f:
                    f.seek(start)
                    while sent < end - start + 1 and (buf := f.read(min(64 * 1024, end - start + 1 - sent))):
                        yield buf
                        sent += len(buf)
                        self.served["mirror"] += len(buf)
                        if o.get("rate"):
                            ahead = sent / o["rate"] - (time.time() - began)
                            if ahead > 0:
                                time.sleep(ahead)
                        if o.get("drop_once") and not self.dropped and start + sent > size // 3:
                            self.dropped = True
                            raise ConnectionResetError("simulated network drop")

            ranged = bool(request.headers.get("Range"))
            headers = {"Content-Length": str(end - start + 1), "Accept-Ranges": "bytes"}
            if ranged:
                headers["Content-Range"] = f"bytes {start}-{end}/{size}"
            return Response(gen(), status=206 if ranged else 200, headers=headers, mimetype="application/octet-stream")

        return app
