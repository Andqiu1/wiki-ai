"""Finding the newest English Wikipedia on Kiwix and downloading it (resumable, checked piece by piece).

download.kiwix.org redirects each request to a mirror picked at random, so the downloader first reads the
file's .meta4: its exact size, its SHA-256, a SHA-1 for every 4 MB piece, and the list of mirrors. It then
fetches pieces over several connections, each request pinned to one mirror, checks every piece before writing
it, and keeps a small record of the verified pieces next to the .part file. A bad piece is fetched again from
another mirror; a resumed or damaged download is checked piece by piece and only the bad pieces are fetched
again, so a 127 GB file never starts over from zero. Without piece hashes (no .meta4) it falls back to one
stream that resumes on the same mirror.
"""

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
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
# Downloads must get the file's bytes exactly as they are (requests asks for gzip by default).
DOWNLOAD_HEADERS = {"Accept-Encoding": "identity"}
CONNECTIONS = 4          # pieces downloaded at the same time, each over its own connection
MIRROR_STRIKES = 3       # failures in a row before a mirror is benched
BENCH_SECONDS = 60       # how long a failing mirror is left alone (doubles each time, up to 10 minutes)
STATE_EVERY = 5.0        # seconds between saves of the verified-pieces record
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
DOWNLOAD_SLEPT_MESSAGE = ("The download stopped because the computer went to sleep (on a laptop, closing the lid "
                          "does this) and the internet connection didn't come back after it woke. Click Resume when "
                          "you're connected; it continues where it stopped. Keep the lid open until it finishes.")
OFFLINE_AFTER = 30   # seconds of nothing but connection errors before a download counts as offline
SLEEP_GRACE = 120    # after the computer wakes up, how long to wait for the Wi-Fi to come back


def _asleep_since(wall, mono):
    """
    Seconds the computer slept since (time.time(), time.monotonic()) were taken. On a Mac the monotonic clock stops
    while the computer sleeps and the wall clock doesn't; on Windows both keep going, so this is always 0 there.
    """
    return max(0.0, (time.time() - wall) - (time.monotonic() - mono))

LOCKED_MESSAGE = ("This Wikipedia file is already being downloaded by another Wiki AI window. Close the other "
                  "window (or let it finish), then try again here.")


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
        with http.get(url, headers={"Range": "bytes=0-0", **DOWNLOAD_HEADERS}, stream=True, timeout=20) as r:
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


def parse_meta4(text):
    """The parts of a .meta4 the downloader uses: mirror URLs (by priority), size, SHA-256 and piece hashes."""
    found = re.findall(r"<url\b([^>]*)>\s*([^<\s]+)\s*</url>", text)

    def prio(attrs):
        m = re.search(r'priority="(\d+)"', attrs)
        return int(m.group(1)) if m else 999
    urls = [u for a, u in sorted(found, key=lambda x: prio(x[0]))]
    m = re.search(r"<size>(\d+)</size>", text)
    size = int(m.group(1)) if m else 0
    m = re.search(r'<hash type="sha-256">([0-9a-fA-F]{64})</hash>', text)
    sha = m.group(1).lower() if m else None
    piece_length, pieces = 0, []
    m = re.search(r"<pieces\b([^>]*)>(.*?)</pieces>", text, re.S)
    if m and re.search(r'type="sha-1"', m.group(1)):
        n = re.search(r'length="(\d+)"', m.group(1))
        piece_length = int(n.group(1)) if n else 0
        pieces = [h.lower() for h in re.findall(r"<hash>\s*([0-9a-fA-F]{40})\s*</hash>", m.group(2))]
    if not (size and piece_length and len(pieces) == -(-size // piece_length)):
        piece_length, pieces = 0, []  # incomplete or inconsistent: don't use them
    return {"urls": urls, "size": size, "sha256": sha, "piece_length": piece_length, "pieces": pieces}


def mirrors(url, http=None):
    """
    Every mirror URL Kiwix lists for this file, plus what the .meta4 says about it: size, SHA-256 and the
    SHA-1 of every piece (piece_length 0 and no pieces when unknown). "reached": did any server answer.
    """
    http = http or _http()
    urls, size, sha, reached, piece_length, pieces = [], 0, None, False, 0, []
    try:
        r = http.get(url + ".meta4", timeout=60)
        reached = True
        if r.ok and "<metalink" in r.text:
            meta = parse_meta4(r.text)
            urls, size, sha = meta["urls"], meta["size"], meta["sha256"]
            piece_length, pieces = meta["piece_length"], meta["pieces"]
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
            "reached": reached, "piece_length": piece_length, "pieces": pieces}


def partial_name(fname):
    """The .zim name behind a partial download (name.zim.part or name.zim.part.corrupt), or None."""
    m = re.match(r"^(.+\.zim)\.part(?:\.corrupt)?$", fname or "")
    return m.group(1) if m else None


def local_files(folder):
    folder = Path(folder).expanduser()
    out = []
    if folder.is_dir():
        for f in sorted(folder.glob("wikipedia_en_*.zim")):
            if f.exists():  # not a link to a drive that was unplugged
                out.append({"name": f.name, "size": f.stat().st_size, "path": str(f)})
        for f in sorted(folder.glob("wikipedia_en_*.zim.part")):
            out.append({"name": f.name, "size": _have(f), "path": str(f), "partial": True})
        for f in sorted(folder.glob("wikipedia_en_*.zim.part.corrupt")):  # repaired piece by piece on the next try
            if f.exists():
                out.append({"name": f.name, "size": f.stat().st_size, "path": str(f), "partial": True,
                            "corrupt": True})
    return out


# ---------------------------------------------------------------------------
# The record of verified pieces, kept next to the .part file
# ---------------------------------------------------------------------------
def _state_path(part):
    return part.with_name(part.name + ".pieces")


def _fingerprint(hashes):
    return hashlib.sha1("".join(hashes).encode()).hexdigest()


def _load_state(part):
    try:
        return json.loads(_state_path(part).read_text("utf-8"))
    except (OSError, ValueError):
        return None


def _done_from_state(state, size, piece_length, hashes):
    """The per-piece "verified" flags from a saved record, or None if it doesn't belong to this file."""
    if not isinstance(state, dict) or state.get("size") != size or state.get("piece_length") != piece_length \
            or state.get("hashes") != _fingerprint(hashes):
        return None
    try:
        bits = bytes.fromhex(state.get("done", ""))
    except ValueError:
        return None
    return bytearray(1 if i // 8 < len(bits) and bits[i // 8] >> (i % 8) & 1 else 0 for i in range(len(hashes)))


def _save_state(part, size, piece_length, hashes, done):
    bits = bytearray((len(done) + 7) // 8)
    for i, d in enumerate(done):
        if d:
            bits[i // 8] |= 1 << (i % 8)
    p = _state_path(part)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps({"size": size, "piece_length": piece_length, "hashes": _fingerprint(hashes),
                               "done": bits.hex()}), "utf-8")
    os.replace(tmp, p)


def _state_bytes(state):
    """Verified bytes according to a saved record (whatever file it belongs to)."""
    try:
        bits = bytes.fromhex(state["done"])
        n = -(-state["size"] // state["piece_length"])
        count = sum(1 for i in range(n) if bits[i // 8] >> (i % 8) & 1)
        last_done = n and bits[(n - 1) // 8] >> ((n - 1) % 8) & 1
        last = state["size"] - (n - 1) * state["piece_length"]
        return count * state["piece_length"] - (state["piece_length"] - last if last_done else 0)
    except (KeyError, TypeError, ValueError, IndexError, ZeroDivisionError):
        return None


def _have(part):
    """How much of a download is done: verified pieces when they're recorded, else the .part's size."""
    if not part.exists():
        return 0
    state = _load_state(part)
    got = _state_bytes(state) if state else None
    return got if got is not None else part.stat().st_size


def _remove(*paths):
    for p in paths:
        try:
            p.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# One download per file across app instances, and no sleeping while downloading
# ---------------------------------------------------------------------------
class _FileLock:
    """An exclusive, non-blocking lock on <part>.lock, so two Wiki AI windows never write the same .part."""

    def __init__(self, path):
        self.path = Path(path)
        self.f = None

    def acquire(self):
        f = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        self.f = f
        return True

    def release(self):
        if self.f is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        self.f.close()
        self.f = None
        _remove(self.path)


class _KeepAwake:
    """Keeps the computer from idle-sleeping (and the Mac app out of App Nap) while a download runs."""

    def __init__(self):
        self.token = self.proc = None
        self.win = False

    def start(self):
        try:
            if sys.platform == "darwin":
                try:
                    from Foundation import NSProcessInfo  # comes with pywebview (pyobjc)
                    # NSActivityUserInitiated (includes NSActivityIdleSystemSleepDisabled)
                    self.token = NSProcessInfo.processInfo().beginActivityWithOptions_reason_(
                        0x00FFFFFF | (1 << 20), "Downloading Wikipedia")
                except Exception:
                    self.proc = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())],
                                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif sys.platform == "win32":
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)  # CONTINUOUS|SYSTEM_REQUIRED
                self.win = True
        except Exception as e:
            log.info("couldn't keep the computer awake during the download: %s", e)

    def stop(self):
        try:
            if self.token is not None:
                from Foundation import NSProcessInfo
                NSProcessInfo.processInfo().endActivity_(self.token)
            if self.proc is not None:
                self.proc.terminate()
            if self.win:
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        except Exception:
            pass
        self.token = self.proc = None
        self.win = False


# ---------------------------------------------------------------------------
# Piece downloads
# ---------------------------------------------------------------------------
class _BadPiece(Exception):
    """A mirror sent something other than the piece asked for."""


class _Gone(Exception):
    """A mirror doesn't have the file (404 and the like)."""


class _Stopped(Exception):
    pass


class _Mirror:
    def __init__(self, url):
        self.url = url
        self.host = _host(url)
        self.strikes = 0
        self.benches = 0
        self.benched_until = 0.0
        self.dead = False
        self.bytes = 0
        self.seconds = 0.0
        self.pieces = 0
        self.errors = 0
        self.last_error = None

    def stats(self):
        speed = self.bytes / self.seconds / 1e6 if self.seconds else 0
        return (f"{self.host}: {self.pieces} pieces, {self.bytes / 1e6:.1f} MB at {speed:.1f} MB/s, "
                f"{self.errors} errors" + (f" (last: {self.last_error})" if self.last_error else "")
                + (" [no file]" if self.dead else ""))


class Download:
    """One background download at a time. Survives restarts through the .part file and its record of pieces."""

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
        flock = _FileLock(part.with_name(part.name + ".lock"))
        if not flock.acquire():
            self.state = self._blank()
            self._set(status="error", name=info["name"], error=LOCKED_MESSAGE)
            return
        have = _have(part)
        corrupt = part.with_name(part.name + ".corrupt")
        if not part.exists() and corrupt.exists():
            have = corrupt.stat().st_size  # a repair rewrites the damaged file in place: no second copy is needed
        need = max(0, (info.get("size") or 0) - have) + (1 << 30)
        free = shutil.disk_usage(folder).free
        if info.get("size") and free < need:
            flock.release()
            self.state = self._blank()
            self._set(status="error", name=info["name"],
                      error=f"Not enough free space in {folder}: need {need / 1e9:.0f} GB, have {free / 1e9:.0f} GB.")
            return
        self.stop_flag.clear()
        self.state = self._blank()
        self._set(status="starting", name=info["name"], dest=str(dest), total=info.get("size") or 0, done=have)
        self.thread = threading.Thread(target=self._run, args=(info, dest, part, verify, on_complete, flock),
                                       daemon=True, name="wikipedia-download")
        self.thread.start()

    def pause(self):
        self.stop_flag.set()

    def _sleep(self, seconds):
        for _ in range(int(seconds * 10)):
            if self.stop_flag.is_set():
                return
            time.sleep(0.1)

    def _run(self, info, dest, part, verify, on_complete, flock):
        http = _http()
        awake = _KeepAwake()
        awake.start()
        self._repairable = False  # set once the file is checked in pieces: a damaged copy can be repaired
        try:
            # The mirror list first: the exact size, the checksums and the mirrors to pin requests to.
            mirror_info = mirrors(info["url"], http)
            if mirror_info.get("pieces"):
                self._repairable = True
                result = self._run_pieces(info, part, mirror_info, http)
            elif _load_state(part) is not None:
                # This download was made in pieces, but Kiwix's list of pieces can't be fetched right now (usually:
                # no internet yet after the computer woke up). One stream could only keep the pieces before the
                # first gap and would throw the rest away, so wait for the list instead.
                if not mirror_info.get("reached"):
                    raise Offline(DOWNLOAD_OFFLINE_MESSAGE)
                raise RuntimeError("Kiwix's list of pieces for this file isn't available right now, so the download "
                                   "can't safely continue. Click Resume to try again in a while.")
            else:
                result = self._run_stream(info, part, mirror_info, http)
            if result == "paused":
                self._set(status="paused", speed=0.0, eta=None)
                return
            if verify:
                self._verify(info["url"], part, mirror_info.get("sha256"), http)
            os.replace(part, dest)
            _remove(_state_path(part))
            self._set(status="done", done=dest.stat().st_size, speed=0.0, eta=None, error=None)
            if on_complete:
                on_complete(dest)
        except Offline as e:
            log.warning("%s", e)
            self._set(status="error", error=str(e), offline=True, speed=0.0, eta=None)
        except Unavailable as e:
            log.error("%s", e)
            if part.exists() and part.stat().st_size == 0:
                _remove(part, _state_path(part))
            self._set(status="error", error=str(e), unavailable=True, speed=0.0, eta=None)
        except Exception as e:
            log.exception("download failed")
            self._set(status="error", error=str(e), speed=0.0, eta=None)
        finally:
            awake.stop()
            flock.release()

    # -- several connections, every piece checked ---------------------------------
    def _check_existing(self, part, size, plen, hashes):
        """
        Check the data already in the .part piece by piece (a download from an older version, a damaged one,
        or one whose record was lost). Returns the per-piece "verified" flags, or None if paused meanwhile.
        """
        done = bytearray(len(hashes))
        if not part.exists():
            return done
        have = min(part.stat().st_size, size)
        if not have:
            return done
        self._set(status="verifying", verify_done=0, total=size, error=None)
        good = 0
        with open(part, "rb") as f:
            for i, expected in enumerate(hashes):
                start = i * plen
                n = min(plen, size - start)
                if start + n > have:
                    break
                if self.stop_flag.is_set():
                    return None
                if hashlib.sha1(f.read(n)).hexdigest() == expected:
                    done[i] = 1
                    good += n
                if i % 16 == 0:
                    self._set(verify_done=start + n)
        log.info("checked the existing download: %.1f of %.1f MB good", good / 1e6, have / 1e6)
        return done

    def _run_pieces(self, info, part, mi, http):
        size, plen, hashes = mi["size"], mi["piece_length"], mi["pieces"]
        n = len(hashes)
        self._set(total=size)
        corrupt = part.with_name(part.name + ".corrupt")
        if not part.exists() and corrupt.exists():  # a download that failed its final check: repair it
            log.info("repairing %s piece by piece", corrupt.name)
            os.replace(corrupt, part)
            _remove(_state_path(part))
        done = _done_from_state(_load_state(part), size, plen, hashes) if part.exists() else None
        if done is not None:
            have = part.stat().st_size
            for i in range(n):  # a record claiming more than the file holds: those pieces aren't there
                if done[i] and i * plen + min(plen, size - i * plen) > have:
                    done[i] = 0
        else:
            done = self._check_existing(part, size, plen, hashes)
            if done is None:
                return "paused"
            if part.exists():
                _save_state(part, size, plen, hashes, done)

        def piece_len(i):
            return min(plen, size - i * plen)

        pending = deque(i for i in range(n) if not done[i])
        mirrors_ = [_Mirror(u) for u in mi["urls"]] or [_Mirror(info["url"])]
        shared = {"lock": threading.Lock(), "pending": pending, "fatal": None, "received": 0, "conn_fail": 0,
                  "last_ok": time.time(), "last_ok_mono": time.monotonic(), "slept": 0.0, "grace_until": 0.0,
                  "active": {}, "tried": {}, "failures": {}, "name": info["name"]}
        verified = [sum(piece_len(i) for i in range(n) if done[i])]
        file_lock = threading.Lock()
        f = None
        if pending:
            if not part.exists():
                open(part, "wb").close()
            f = open(part, "r+b")
        self._set(status="downloading", done=verified[0], total=size, error=None, verify_done=0)
        log.info("downloading %s: %d of %d pieces to fetch, mirrors: %s", info["name"], len(pending), n,
                 ", ".join(m.host for m in mirrors_))

        def write(i, data):
            with file_lock:
                f.seek(i * plen)
                f.write(data)
            with shared["lock"]:
                done[i] = 1
                verified[0] += len(data)

        workers = [threading.Thread(target=self._piece_worker, daemon=True, name=f"piece-{k}",
                                    args=(k, http, mirrors_, shared, hashes, size, plen, piece_len, write))
                   for k in range(min(CONNECTIONS, len(pending)))]
        try:
            for w in workers:
                w.start()
            last_save = last_tick = time.time()
            last_received, speed = 0, 0.0
            while any(w.is_alive() for w in workers):
                time.sleep(0.2)
                now = time.time()
                if now - last_tick >= 1.0:
                    with shared["lock"]:
                        received, have = shared["received"], verified[0]
                        source = ", ".join(sorted(set(shared["active"].values())))
                    inst = (received - last_received) / (now - last_tick)
                    speed = inst if speed == 0 else 0.7 * speed + 0.3 * inst
                    last_received, last_tick = received, now
                    self._set(done=have, speed=speed, eta=(size - have) / speed if speed else None,
                              source=source or None)
                if now - last_save >= STATE_EVERY:
                    # copy the record before flushing, so it never lists a piece whose bytes aren't on disk yet
                    with shared["lock"]:
                        snapshot = bytearray(done)
                    with file_lock:
                        f.flush()
                        os.fsync(f.fileno())
                    try:
                        _save_state(part, size, plen, hashes, snapshot)
                    except OSError as e:
                        # Windows refuses to replace the record while Setup is reading it: the next save will do
                        log.warning("couldn't save the download's record this time: %s", e)
                    last_save = now
        except BaseException as e:
            shared["fatal"] = shared["fatal"] or e  # tell the workers to stop: nobody is watching them any more
            raise
        finally:
            for w in workers:
                w.join()
            if f is not None:
                f.flush()
                os.fsync(f.fileno())
                f.close()
            if part.exists():
                _save_state(part, size, plen, hashes, done)
            for m in mirrors_:
                if m.pieces or m.errors:
                    log.info("mirror %s", m.stats())
        self._set(done=verified[0], speed=0.0, eta=None)
        if shared["fatal"]:
            raise shared["fatal"]
        if self.stop_flag.is_set():
            return "paused"
        if not all(done):
            raise RuntimeError("The download stopped before every piece arrived. Click Resume to continue.")
        if part.stat().st_size > size:
            with open(part, "r+b") as g:
                g.truncate(size)
        return "done"

    def _pick(self, k, mirrors_, tried):
        now = time.time()
        healthy = [m for m in mirrors_ if not m.dead and m.benched_until <= now]
        if not healthy:
            return None
        fresh = [m for m in healthy if m.url not in tried] or healthy
        return fresh[k % len(fresh)]  # spread the connections over the mirrors

    def _piece_worker(self, *args):
        shared = args[3]
        try:
            self._piece_loop(*args)
        except Exception as e:  # e.g. the disk is full: stop the whole download with this error
            log.exception("download worker failed")
            with shared["lock"]:
                shared["fatal"] = shared["fatal"] or e

    def _piece_loop(self, k, http, mirrors_, shared, hashes, size, plen, piece_len, write):
        lock = shared["lock"]
        while not self.stop_flag.is_set():
            with lock:
                if shared["fatal"] or not shared["pending"]:
                    return
                i = shared["pending"].popleft()
                tried = shared["tried"].setdefault(i, set())
                m = self._pick(k, mirrors_, tried)
                if m is None:
                    shared["pending"].appendleft(i)
                    if all(x.dead for x in mirrors_):
                        detail = "; ".join(list(dict.fromkeys(shared["failures"].values()))[:4])
                        shared["fatal"] = Unavailable(
                            f"No Kiwix server would send {shared['name']} ({detail}). The file may "
                            f"not have reached the download mirrors yet, or it was withdrawn.")
                        return
                    wait = min(x.benched_until for x in mirrors_ if not x.dead) - time.time()
                else:
                    shared["active"][k] = m.host
            if m is None:
                self._set(status="retrying", error="Every download mirror is failing right now (last: "
                          + "; ".join(list(dict.fromkeys(shared["failures"].values()))[:2]) + "). Trying again shortly.")
                self._sleep(max(0.1, min(wait, 1.0)))
                continue
            a = i * plen
            b = a + piece_len(i) - 1
            began = time.time()
            try:
                data = self._fetch_piece(http, m, a, b, size, shared)
                if hashlib.sha1(data).hexdigest() != hashes[i]:
                    raise _BadPiece("a piece failed its checksum")
            except _Stopped:
                with lock:
                    shared["pending"].appendleft(i)
                return
            except _Gone as e:
                with lock:
                    m.dead = True
                    m.errors += 1
                    m.last_error = shared["failures"][m.url] = str(e)
                    shared["pending"].appendleft(i)
                log.warning("%s: %s; not using this mirror", m.host, e)
                continue
            except (_BadPiece, requests.RequestException, OSError) as e:
                offline = not isinstance(e, _BadPiece) and (
                    is_connection_error(e) or not isinstance(e, requests.RequestException))
                with lock:
                    tried.add(m.url)
                    m.errors += 1
                    m.strikes += 1
                    m.last_error = shared["failures"][m.url] = f"{e.__class__.__name__}: {e}"[:200]
                    shared["pending"].appendleft(i)
                    if m.strikes >= MIRROR_STRIKES:
                        m.benched_until = time.time() + min(600, BENCH_SECONDS * 2 ** m.benches)
                        m.benches += 1
                        m.strikes = 0
                        log.warning("benching %s for a while after repeated errors (%s)", m.host, m.last_error)
                    if offline:
                        shared["conn_fail"] += 1
                        slept = _asleep_since(shared["last_ok"], shared["last_ok_mono"])
                        if slept > 60:
                            # The computer was asleep (a closed laptop lid): the connection usually comes back a
                            # few seconds after it wakes, so wait for it instead of stopping the download.
                            log.warning("the computer was asleep for about %d minutes; waiting for the connection "
                                        "to come back", round(slept / 60))
                            shared.update(slept=shared["slept"] + slept, conn_fail=0, last_ok=time.time(),
                                          last_ok_mono=time.monotonic(), grace_until=time.time() + SLEEP_GRACE)
                        elif shared["conn_fail"] >= max(12, 4 * len(mirrors_)) and \
                                time.time() - shared["last_ok"] > OFFLINE_AFTER and time.time() > shared["grace_until"]:
                            shared["fatal"] = Offline(DOWNLOAD_SLEPT_MESSAGE if shared["slept"]
                                                      else DOWNLOAD_OFFLINE_MESSAGE)
                            return
                log.info("piece %d from %s failed: %s", i, m.host, e)
                if offline:
                    self._sleep(2)
                continue
            write(i, data)
            if self.snapshot()["status"] == "retrying":
                self._set(status="downloading", error=None)
            with lock:
                m.strikes = 0
                m.bytes += len(data)
                m.seconds += time.time() - began
                m.pieces += 1
                shared["conn_fail"] = 0
                shared["last_ok"], shared["last_ok_mono"] = time.time(), time.monotonic()
                shared["tried"].pop(i, None)

    def _fetch_piece(self, http, m, a, b, size, shared):
        want = b - a + 1
        headers = {"Range": f"bytes={a}-{b}", **DOWNLOAD_HEADERS}
        with http.get(m.url, headers=headers, stream=True, timeout=(20, 60)) as r:
            with shared["lock"]:
                shared["conn_fail"] = 0  # something answered: the internet is there
            if r.status_code in (401, 403, 404, 410, 451):
                raise _Gone(_describe(r))
            if r.status_code != 206:
                raise _BadPiece(f"{_describe(r)} instead of the piece asked for")
            cr = re.match(r"bytes (\d+)-(\d+)/(\d+|\*)", r.headers.get("Content-Range", ""))
            if not cr or int(cr.group(1)) != a or int(cr.group(2)) != b:
                raise _BadPiece(f"{m.host} sent bytes {r.headers.get('Content-Range')!r} instead of {a}-{b}")
            if cr.group(3) != "*" and int(cr.group(3)) != size:
                raise _BadPiece(f"{m.host} has a different copy of the file ({cr.group(3)} bytes, expected {size})")
            buf = bytearray()
            for chunk in r.iter_content(64 * 1024):
                if self.stop_flag.is_set() or shared["fatal"]:
                    raise _Stopped()
                buf += chunk
                with shared["lock"]:
                    shared["received"] += len(chunk)
                if len(buf) > want:
                    raise _BadPiece(f"{m.host} sent more than the piece asked for")
            if len(buf) != want:
                raise _BadPiece(f"{m.host} sent {len(buf)} of {want} bytes")
            return bytes(buf)

    # -- one stream (no piece hashes available) -----------------------------------
    def _run_stream(self, info, part, mi, http):
        state = _load_state(part)
        if state is not None:
            # Left by a download done in pieces: only the verified run at the start can be resumed in one stream.
            keep = 0
            try:
                bits = bytes.fromhex(state["done"])
                n = -(-state["size"] // state["piece_length"])
                k = 0
                while k < n and bits[k // 8] >> (k % 8) & 1:
                    k += 1
                keep = min(k * state["piece_length"], state["size"])
            except (KeyError, TypeError, ValueError, IndexError, ZeroDivisionError):
                keep = 0
            if part.exists() and part.stat().st_size > keep:
                with open(part, "r+b") as g:
                    g.truncate(keep)
            _remove(_state_path(part))
        known = mi.get("size") or 0
        total = known or info.get("size") or 0
        candidates = list(dict.fromkeys([info["url"]] + list(mi.get("urls") or [])))
        failures = {}                    # url -> last error text
        answered = bool(mi.get("reached"))  # did any server answer at all (even with an error)?
        idx = 0
        attempts = 0
        self._set(total=total)
        while True:
            if self.stop_flag.is_set():
                return "paused"
            have = part.stat().st_size if part.exists() else 0
            if total and have >= total:
                if have > total:
                    with open(part, "r+b") as g:
                        g.truncate(total)
                break
            if idx >= len(candidates):
                if not answered:
                    raise Offline(DOWNLOAD_OFFLINE_MESSAGE)
                detail = "; ".join(list(dict.fromkeys(failures.values()))[:4])
                raise Unavailable(f"No Kiwix server would send {info['name']} ({detail}). The file may "
                                  f"not have reached the download mirrors yet, or it was withdrawn.")
            url = candidates[idx]
            start = have
            headers = dict(DOWNLOAD_HEADERS)
            if have:
                headers["Range"] = f"bytes={have}-"
            try:
                with http.get(url, headers=headers, stream=True, timeout=(20, 60)) as r:
                    answered = True
                    host = _host(r.url)
                    if r.status_code == 416:
                        if not total:  # nothing more to send: it was complete
                            break
                        failures[url] = f"{host} has a shorter copy of the file"
                        idx += 1
                        continue
                    if r.status_code in (401, 403, 404, 410, 451):
                        failures[url] = _describe(r)
                        log.warning("%s for %s; trying another mirror", _describe(r), url)
                        idx += 1
                        continue
                    r.raise_for_status()
                    if have and r.status_code != 206:
                        failures[url] = f"{host} can't resume a download"
                        log.warning("%s ignored the range request; trying another mirror", host)
                        idx += 1
                        continue
                    if r.status_code == 206:
                        cr = re.match(r"bytes (\d+)-(\d+)/(\d+|\*)", r.headers.get("Content-Range", ""))
                        if not cr or int(cr.group(1)) != have:
                            failures[url] = f"{host} resumed at the wrong place"
                            log.warning("%s sent %r for bytes=%d-; trying another mirror", host,
                                        r.headers.get("Content-Range"), have)
                            idx += 1
                            continue
                        server_total = int(cr.group(3)) if cr.group(3) != "*" else 0
                    else:
                        server_total = int(r.headers.get("Content-Length") or 0)
                    if known and server_total and server_total != known:
                        failures[url] = f"{host} has a different copy ({server_total} bytes, expected {known})"
                        log.warning("%s", failures[url])
                        idx += 1
                        continue
                    total = known or server_total or total
                    if r.url != url:  # reconnect to this same mirror, not whichever one the redirector picks next
                        candidates[idx] = r.url
                    free = shutil.disk_usage(part.parent).free
                    if total and free < total - have + (1 << 28):
                        raise RuntimeError(f"Not enough free space in {part.parent}: need "
                                           f"{(total - have) / 1e9:.0f} GB, have {free / 1e9:.0f} GB.")
                    self._set(status="downloading", total=total, done=have, error=None, source=host)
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
                    if total and have > total:
                        continue  # trimmed at the top of the loop
                    break
            except (requests.RequestException, ConnectionError, TimeoutError) as e:
                attempts = 1 if have > start else attempts + 1  # progress was made: not a dead server
                code = getattr(getattr(e, "response", None), "status_code", None)
                failures[url] = (f"HTTP {code}" if code else e.__class__.__name__) + f" from {_host(url)}"
                if attempts >= 4:   # this server keeps failing: move on to the next mirror
                    idx += 1
                    attempts = 0
                    continue
                wait = 1 if have > start else min(60, 2 ** (attempts + 1))  # a dropped connection: reconnect soon
                log.warning("download interrupted (%s); retrying in %ss", e, wait)
                self._set(status="retrying",
                          error=f"Connection problem ({failures[url]}), retrying in {wait}s")
                self._sleep(wait)
        return "done"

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
            _remove(_state_path(part))  # the next try checks every piece again
            if getattr(self, "_repairable", False):
                raise RuntimeError(f"The download is damaged (checksum mismatch). It was set aside as {bad.name}. "
                                   "Click Try again: Wiki AI checks it piece by piece and downloads only the "
                                   "damaged parts again.")
            raise RuntimeError(f"The download is damaged (checksum mismatch). It was moved to {bad.name}; "
                               "delete it and download again.")
