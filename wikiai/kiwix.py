"""Finding the newest English Wikipedia on Kiwix and downloading it (resumable, with progress).

download.kiwix.org redirects each download to a nearby mirror. A mirror can be missing a new file
for a while, so on an error the downloader asks Kiwix for the full mirror list (the file's .meta4,
or the web seeds inside its .torrent) and tries the other mirrors, resuming where it left off.
"""

import hashlib
import logging
import os
import re
import shutil
import threading
import time
from pathlib import Path

import requests

from wikiai import __version__

log = logging.getLogger("wikiai.kiwix")

KIWIX_DIR = os.environ.get("WIKIAI_KIWIX_URL", "https://download.kiwix.org/zim/wikipedia/").rstrip("/") + "/"
FLAVOURS = {
    "maxi": "Full articles with images",
    "nopic": "Full articles, no images (about half the size)",
    "mini": "Introductions only (smallest)",
}
NAME_RE = re.compile(r"^wikipedia_en_all_(maxi|nopic|mini)_(\d{4}-\d{2})\.zim$")
CHUNK = 1 << 20
HEADERS = {"User-Agent": f"WikiAI/{__version__} (offline Wikipedia reader)"}
# Public Kiwix mirrors, tried last if Kiwix's own mirror list can't be fetched or none of them work.
FALLBACK_MIRRORS = [
    "https://dumps.wikimedia.org/kiwix/zim/wikipedia/",
    "https://ftp.nluug.nl/pub/kiwix/zim/wikipedia/",
    "https://mirrors.dotsrc.org/kiwix/zim/wikipedia/",
    "https://ftp.fau.de/kiwix/zim/wikipedia/",
]
_latest_cache = {}


OFFLINE_MESSAGE = ("No internet connection, so Wiki AI can't reach Kiwix right now. Everything else in the app "
                   "works offline; try this again when you're connected.")


DOWNLOAD_OFFLINE_MESSAGE = ("The download stopped because there's no internet connection. Click Resume when "
                            "you're connected again; it continues where it stopped.")


class Unavailable(Exception):
    """No server would give us the file (every mirror answered with an error)."""


class Offline(Exception):
    """No server could be reached at all."""


def is_connection_error(e):
    """True when a request failed because nothing could be reached (no internet), not because a server said no."""
    return isinstance(e, (requests.ConnectionError, requests.Timeout)) and getattr(e, "response", None) is None


def _http():
    s = requests.Session()
    s.headers.update(HEADERS)
    return s


def _host(url):
    m = re.match(r"^https?://([^/]+)", url or "")
    return m.group(1) if m else (url or "")


def _describe(resp):
    host = _host(resp.url)
    return f"HTTP {resp.status_code} {resp.reason or ''}".strip() + (f" from {host}" if host else "")


def probe_size(url, http=None):
    """File size in bytes, or 0 if the server won't say."""
    http = http or _http()
    try:
        r = http.head(url, allow_redirects=True, timeout=20)
        if r.ok and int(r.headers.get("Content-Length") or 0) > 1:
            return int(r.headers["Content-Length"])
    except (requests.RequestException, ValueError):
        pass
    try:  # some servers don't answer HEAD properly: ask for one byte instead
        with http.get(url, headers={"Range": "bytes=0-0"}, stream=True, timeout=20) as r:
            m = re.search(r"/(\d+)$", r.headers.get("Content-Range", ""))
            if m:
                return int(m.group(1))
    except requests.RequestException:
        pass
    return 0


def latest(flavour="maxi", refresh=False):
    """Newest wikipedia_en_all_<flavour>_YYYY-MM.zim on Kiwix: {name, url, size, date, older}."""
    if flavour not in FLAVOURS:
        raise ValueError(f"unknown flavour {flavour}")
    hit = _latest_cache.get(flavour)
    if hit and not refresh and time.time() - hit[0] < 600:
        return hit[1]
    http = _http()
    listing = http.get(KIWIX_DIR, timeout=20)
    if not listing.ok:
        raise RuntimeError(f"Kiwix file list unavailable ({_describe(listing)})")
    dates = sorted(set(re.findall(rf"wikipedia_en_all_{flavour}_(\d{{4}}-\d{{2}})\.zim", listing.text)))
    if not dates:
        raise RuntimeError("No English Wikipedia files found in the Kiwix listing.")
    info = file_info(f"wikipedia_en_all_{flavour}_{dates[-1]}.zim", http)
    info["older"] = [f"wikipedia_en_all_{flavour}_{d}.zim" for d in reversed(dates[:-1])][:3]
    _latest_cache[flavour] = (time.time(), info)
    return info


def file_info(name, http=None):
    m = NAME_RE.match(name)
    if not m:
        raise ValueError(f"not a Wikipedia file name: {name}")
    url = KIWIX_DIR + name
    size = probe_size(url, http) or mirrors(url, http)["size"]  # the mirror list states the size too
    return {"name": name, "url": url, "size": size, "date": m.group(2), "flavour": m.group(1)}


def _bdecode(data, i=0):
    """Minimal bencode decoder (enough to read a .torrent)."""
    c = data[i:i + 1]
    if c == b"i":
        j = data.index(b"e", i)
        return int(data[i + 1:j]), j + 1
    if c == b"l":
        i, out = i + 1, []
        while data[i:i + 1] != b"e":
            v, i = _bdecode(data, i)
            out.append(v)
        return out, i + 1
    if c == b"d":
        i, out = i + 1, {}
        while data[i:i + 1] != b"e":
            k, i = _bdecode(data, i)
            v, i = _bdecode(data, i)
            out[k] = v
        return out, i + 1
    j = data.index(b":", i)
    n = int(data[i:j])
    return data[j + 1:j + 1 + n], j + 1 + n


def mirrors(url, http=None):
    """Every mirror URL Kiwix lists for this file, plus size and SHA-256 when given."""
    http = http or _http()
    urls, size, sha, reached = [], 0, None, False
    try:
        r = http.get(url + ".meta4", timeout=20)
        reached = True
        if r.ok and "<metalink" in r.text:
            found = re.findall(r"<url\b([^>]*)>\s*([^<\s]+)\s*</url>", r.text)

            def prio(attrs):
                m = re.search(r'priority="(\d+)"', attrs)
                return int(m.group(1)) if m else 999
            urls = [u for a, u in sorted(found, key=lambda x: prio(x[0]))]
            m = re.search(r"<size>(\d+)</size>", r.text)
            size = int(m.group(1)) if m else 0
            m = re.search(r'<hash type="sha-256">([0-9a-fA-F]{64})</hash>', r.text)
            sha = m.group(1).lower() if m else None
    except requests.RequestException as e:
        log.info("no .meta4 mirror list: %s", e)
    if not urls:
        try:
            r = http.get(url + ".torrent", timeout=20)
            reached = True
            if r.ok and r.content[:1] == b"d":
                meta, _ = _bdecode(r.content)
                seeds = meta.get(b"url-list") or []
                seeds = [seeds] if isinstance(seeds, bytes) else seeds
                name = url.rsplit("/", 1)[1]
                for s in seeds:
                    s = s.decode("utf-8", "replace")
                    urls.append(s if s.endswith(name) else s.rstrip("/") + "/" + name)
                size = size or (meta.get(b"info") or {}).get(b"length", 0)
        except (requests.RequestException, ValueError, IndexError) as e:
            log.info("no .torrent web seeds: %s", e)
    if not os.environ.get("WIKIAI_KIWIX_URL"):  # (tests point the app at a fake Kiwix instead)
        name = url.rsplit("/", 1)[1]
        urls += [m + name for m in FALLBACK_MIRRORS]
    return {"urls": [u for u in dict.fromkeys(urls) if u.startswith("http")], "size": size, "sha256": sha,
            "reached": reached}


def local_files(folder):
    folder = Path(folder).expanduser()
    out = []
    if folder.is_dir():
        for f in sorted(folder.glob("wikipedia_en_*.zim")):
            out.append({"name": f.name, "size": f.stat().st_size, "path": str(f)})
        for f in sorted(folder.glob("wikipedia_en_*.zim.part")):
            out.append({"name": f.name, "size": f.stat().st_size, "path": str(f), "partial": True})
    return out


class Download:
    """One background download at a time. Survives restarts through the .part file."""

    def __init__(self):
        self.lock = threading.Lock()
        self.thread = None
        self.stop_flag = threading.Event()
        self.state = self._blank()

    @staticmethod
    def _blank():
        return {"status": "idle", "name": None, "dest": None, "done": 0, "total": 0, "speed": 0.0,
                "eta": None, "error": None, "verify_done": 0, "source": None, "unavailable": False,
                "offline": False}

    def snapshot(self):
        with self.lock:
            return dict(self.state)

    def _set(self, **kw):
        with self.lock:
            self.state.update(kw)

    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self, info, folder, verify=True, on_complete=None):
        if self.running():
            return
        folder = Path(folder).expanduser()
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / info["name"]
        part = dest.with_name(dest.name + ".part")
        have = part.stat().st_size if part.exists() else 0
        need = max(0, (info.get("size") or 0) - have) + (1 << 30)
        free = shutil.disk_usage(folder).free
        if info.get("size") and free < need:
            self.state = self._blank()
            self._set(status="error", name=info["name"],
                      error=f"Not enough free space in {folder}: need {need / 1e9:.0f} GB, have {free / 1e9:.0f} GB.")
            return
        self.stop_flag.clear()
        self.state = self._blank()
        self._set(status="starting", name=info["name"], dest=str(dest), total=info.get("size") or 0, done=have)
        self.thread = threading.Thread(target=self._run, args=(info, dest, part, verify, on_complete), daemon=True)
        self.thread.start()

    def pause(self):
        self.stop_flag.set()

    def _sleep(self, seconds):
        for _ in range(int(seconds * 10)):
            if self.stop_flag.is_set():
                return
            time.sleep(0.1)

    def _run(self, info, dest, part, verify, on_complete):
        http = _http()
        candidates = [info["url"]]       # the redirector first: it picks a nearby mirror
        mirror_info = None
        failures = {}                    # url -> last error text
        answered = False                 # did any server answer at all (even with an error)?
        idx = 0
        attempts = 0
        try:
            while True:
                if self.stop_flag.is_set():
                    self._set(status="paused", speed=0.0, eta=None)
                    return
                have = part.stat().st_size if part.exists() else 0
                total = self.snapshot()["total"]
                if total and have >= total:
                    break
                if idx >= len(candidates):
                    if mirror_info is None:  # ask Kiwix for every mirror, once
                        self._set(status="retrying", error="Looking for another download mirror...")
                        mirror_info = mirrors(info["url"], http)
                        answered = answered or mirror_info["reached"]
                        if not answered:  # nothing at all can be reached: offline, so don't wait on every mirror
                            raise Offline(DOWNLOAD_OFFLINE_MESSAGE)
                        new = [u for u in mirror_info["urls"] if u not in candidates]
                        candidates += new
                        if mirror_info["size"] and not total:
                            self._set(total=mirror_info["size"])
                        if new:
                            continue
                    if not answered:
                        raise Offline(DOWNLOAD_OFFLINE_MESSAGE)
                    detail = "; ".join(list(dict.fromkeys(failures.values()))[:4])
                    raise Unavailable(f"No Kiwix server would send {info['name']} ({detail}). The file may "
                                      f"not have reached the download mirrors yet, or it was withdrawn.")
                url = candidates[idx]
                start = have
                headers = {"Range": f"bytes={have}-"} if have else {}
                try:
                    with http.get(url, headers=headers, stream=True, timeout=(20, 60)) as r:
                        answered = True
                        if r.status_code == 416:  # already complete
                            break
                        if r.status_code in (401, 403, 404, 410, 451):
                            failures[url] = _describe(r)
                            log.warning("%s for %s; trying another mirror", _describe(r), url)
                            idx += 1
                            continue
                        r.raise_for_status()
                        if have and r.status_code != 206:
                            have = 0  # server ignored the range; start over
                        if r.status_code == 206:
                            m = re.search(r"/(\d+)$", r.headers.get("Content-Range", ""))
                            if m:
                                total = int(m.group(1))
                        elif r.headers.get("Content-Length"):
                            total = int(r.headers["Content-Length"])
                        source = _host(r.url)
                        free = shutil.disk_usage(part.parent).free
                        if total and free < total - have + (1 << 28):
                            raise RuntimeError(f"Not enough free space in {part.parent}: need "
                                               f"{(total - have) / 1e9:.0f} GB, have {free / 1e9:.0f} GB.")
                        self._set(status="downloading", total=total, done=have, error=None, source=source)
                        window_t, window_b, speed = time.time(), 0, 0.0
                        with open(part, "ab" if have else "wb") as f:
                            for chunk in r.iter_content(CHUNK):
                                if self.stop_flag.is_set():
                                    break
                                f.write(chunk)
                                have += len(chunk)
                                window_b += len(chunk)
                                now = time.time()
                                if now - window_t >= 1.0:
                                    inst = window_b / (now - window_t)
                                    speed = inst if speed == 0 else 0.7 * speed + 0.3 * inst
                                    window_t, window_b = now, 0
                                    eta = (total - have) / speed if speed and total else None
                                    self._set(done=have, speed=speed, eta=eta)
                        self._set(done=have)
                        attempts = 0
                    if self.stop_flag.is_set():
                        continue
                    if not total or have >= total:
                        break
                except (requests.RequestException, ConnectionError, TimeoutError) as e:
                    attempts = 1 if have > start else attempts + 1  # progress was made: not a dead server
                    code = getattr(getattr(e, "response", None), "status_code", None)
                    failures[url] = (f"HTTP {code}" if code else e.__class__.__name__) + f" from {_host(url)}"
                    if attempts >= 4:   # this server keeps failing: move on to the next mirror
                        idx += 1
                        attempts = 0
                        continue
                    wait = min(60, 2 ** (attempts + 1))
                    log.warning("download interrupted (%s); retrying in %ss", e, wait)
                    self._set(status="retrying",
                              error=f"Connection problem ({failures[url]}), retrying in {wait}s")
                    self._sleep(wait)

            if verify:
                self._verify(info["url"], part, (mirror_info or {}).get("sha256"), http)
            os.replace(part, dest)
            self._set(status="done", speed=0.0, eta=None, error=None)
            if on_complete:
                on_complete(dest)
        except Offline as e:
            log.warning("%s", e)
            self._set(status="error", error=str(e), offline=True, speed=0.0, eta=None)
        except Unavailable as e:
            log.error("%s", e)
            if part.exists() and part.stat().st_size == 0:
                part.unlink()
            self._set(status="error", error=str(e), unavailable=True, speed=0.0, eta=None)
        except Exception as e:
            log.exception("download failed")
            self._set(status="error", error=str(e), speed=0.0, eta=None)

    def _verify(self, url, part, expected, http):
        if not expected:
            try:
                r = http.get(url + ".sha256", timeout=20)
                expected = r.text.split()[0].lower() if r.ok and r.text.split() else None
            except requests.RequestException:
                expected = None
        if not expected or not re.fullmatch(r"[0-9a-f]{64}", expected):
            log.info("no checksum available; skipping verification")
            return
        self._set(status="verifying", verify_done=0)
        h = hashlib.sha256()
        done = 0
        with open(part, "rb") as f:
            while True:
                buf = f.read(8 * CHUNK)
                if not buf:
                    break
                h.update(buf)
                done += len(buf)
                if done % (256 * CHUNK) < 8 * CHUNK:
                    self._set(verify_done=done)
        if h.hexdigest() != expected:
            bad = part.with_name(part.name + ".corrupt")
            os.replace(part, bad)
            raise RuntimeError(f"The download is damaged (checksum mismatch). It was moved to {bad.name}; "
                               "delete it and download again.")
