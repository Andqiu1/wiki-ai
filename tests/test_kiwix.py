"""Finding and downloading the newest Wikipedia, including when Kiwix's mirrors misbehave."""

import os
import time

import shutil

import pytest

from fake_kiwix import FakeKiwix
from wikiai import kiwix

NEWEST = "wikipedia_en_all_maxi_2026-11.zim"
PREVIOUS = "wikipedia_en_all_maxi_2026-10.zim"


@pytest.fixture
def source(tmp_path):
    folder = tmp_path / "kiwix"
    folder.mkdir()
    for name in (NEWEST, PREVIOUS):
        (folder / name).write_bytes(os.urandom(3_000_000))
    return folder


@pytest.fixture
def kiwix_at(monkeypatch):
    def point(fk):
        url = fk.base + "/zim/wikipedia/"
        monkeypatch.setattr(kiwix, "KIWIX_DIR", url)
        monkeypatch.setenv("WIKIAI_KIWIX_URL", url)  # (also keeps the real public mirrors out of the tests)
        kiwix._latest_cache.clear()
    return point


def download(info, dest):
    d = kiwix.Download()
    d.start(info, dest, verify=True)
    for _ in range(600):
        if not d.running():
            break
        time.sleep(0.05)
    return d.snapshot()


@pytest.mark.parametrize("options", [
    {},
    {"bad_redirect": True},                     # the nearest mirror doesn't have the file yet
    {"bad_redirect": True, "no_meta4": True},   # the mirror list only comes in the .torrent
    {"bad_redirect": True, "drop_once": True},  # and the connection breaks partway
    {"block_default_ua": True},                 # a server that refuses python-requests' own User-Agent
    {"mirrors": ["corrupt", "good"]},           # a mirror sending wrong bytes: those pieces come from the other
    {"mirrors": ["short", "good"]},             # a mirror cutting pieces short
    {"mirrors": ["wrongstart", "good"]},        # a mirror ignoring where a piece starts
    {"mirrors": ["ignore_range", "good"]},      # a mirror answering a piece request with the whole file
    {"mirrors": ["missing", "corrupt", "good"]},
    {"no_pieces": True},                        # no piece hashes: one stream
    {"no_pieces": True, "drop_once": True},
    # one stream, and on reconnecting the mirror sends the wrong part: the next mirror takes over
    {"no_pieces": True, "drop_once": True, "redirect_mode": "wrongstart"},
    {"no_pieces": True, "drop_once": True, "redirect_mode": "ignore_range"},
])
def test_download_succeeds(source, tmp_path, kiwix_at, options):
    with FakeKiwix(source, **options) as fk:
        kiwix_at(fk)
        info = kiwix.latest("maxi", refresh=True)
        assert info["name"] == NEWEST and info["size"] == 3_000_000
        assert info["older"][0] == PREVIOUS
        state = download(info, tmp_path / "out")
        assert state["status"] == "done", state
        assert (tmp_path / "out" / NEWEST).read_bytes() == (source / NEWEST).read_bytes()
        assert [p.name for p in (tmp_path / "out").iterdir()] == [NEWEST]  # no .part, record or lock left
        assert all(not ua.startswith("python-requests") for _, ua in fk.requests)
        if not options.get("no_pieces") and not options.get("block_default_ua") and not options.get("bad_redirect"):
            assert fk.served["mirror"] == 0  # pieces come from the listed mirrors, never the redirector


def test_file_on_no_mirror_offers_the_previous_snapshot(source, tmp_path, kiwix_at):
    with FakeKiwix(source, missing=[NEWEST]) as fk:
        kiwix_at(fk)
        info = kiwix.latest("maxi", refresh=True)
        state = download(info, tmp_path / "out")
        assert state["status"] == "error" and state["unavailable"]
        assert "HTTP 404" in state["error"] and NEWEST in state["error"]
        assert not list((tmp_path / "out").iterdir())  # no empty .part left behind
        state = download(kiwix.file_info(info["older"][0]), tmp_path / "out")
        assert state["status"] == "done"
        assert (tmp_path / "out" / PREVIOUS).exists()


def test_damaged_download_is_set_aside(source, tmp_path, kiwix_at, monkeypatch):
    with FakeKiwix(source) as fk:
        kiwix_at(fk)
        info = kiwix.latest("maxi", refresh=True)
        monkeypatch.setattr(kiwix, "mirrors", lambda url, http=None: {"urls": [], "size": 0, "sha256": "0" * 64})
        real_verify = kiwix.Download._verify
        monkeypatch.setattr(kiwix.Download, "_verify",
                            lambda self, url, part, expected, http: real_verify(self, url, part, "0" * 64, http))
        state = download(info, tmp_path / "out")
        assert state["status"] == "error" and "checksum" in state["error"]
        assert (tmp_path / "out" / (NEWEST + ".part.corrupt")).exists()


def test_bencode_reader():
    data = b"d8:url-listl3:ab14:cd/ee4:infod6:lengthi42eee"
    assert kiwix._bdecode(data)[0] == {b"url-list": [b"ab1", b"cd/e"], b"info": {b"length": 42}}


def test_download_without_internet_keeps_the_partial_file(tmp_path, kiwix_at, monkeypatch):
    class Nowhere:  # a "Kiwix" that can't be reached: nothing listens on this port
        base = "http://127.0.0.1:9"
    kiwix_at(Nowhere)
    monkeypatch.setattr(kiwix.Download, "_sleep", lambda self, s: None)  # don't wait between retries
    out = tmp_path / "out"
    out.mkdir()
    (out / (NEWEST + ".part")).write_bytes(b"x" * 1000)  # what an earlier session already downloaded
    state = download(kiwix.file_info(NEWEST), out)
    assert state["status"] == "error" and state["offline"] and not state["unavailable"]
    assert state["error"] == kiwix.DOWNLOAD_OFFLINE_MESSAGE
    assert (out / (NEWEST + ".part")).stat().st_size == 1000
    with pytest.raises(Exception) as e:
        kiwix.latest("maxi", refresh=True)
    assert kiwix.is_connection_error(e.value)


PIECE = 1 << 18  # the fake Kiwix's piece size: 3,000,000 bytes is 12 pieces (the last one shorter)


def _piece_download_with_a_gap(out):
    """A .part left by a download in pieces: pieces 0 and 2-5 verified, piece 1 still missing."""
    out.mkdir()
    part = out / (NEWEST + ".part")
    part.write_bytes(b"x" * (6 * PIECE))
    done = bytearray(12)
    done[0] = 1
    done[2:6] = b"\x01" * 4
    kiwix._save_state(part, 3_000_000, PIECE, ["0" * 40] * 12, done)
    return part


def test_resume_while_offline_keeps_every_verified_piece(tmp_path, kiwix_at, monkeypatch):
    """Seen on a real Mac: Resume clicked before the internet was back cut the file at its first missing piece."""
    class Nowhere:
        base = "http://127.0.0.1:9"
    kiwix_at(Nowhere)
    monkeypatch.setattr(kiwix.Download, "_sleep", lambda self, s: None)
    part = _piece_download_with_a_gap(tmp_path / "out")
    state = download(kiwix.file_info(NEWEST), tmp_path / "out")
    assert state["status"] == "error" and state["offline"], state
    assert part.stat().st_size == 6 * PIECE and kiwix._state_path(part).exists()


def test_sleep_is_noticed_by_the_clocks(monkeypatch):
    monkeypatch.setattr(kiwix.time, "time", lambda: 1000.0 + 900)       # 15 minutes passed on the wall clock...
    monkeypatch.setattr(kiwix.time, "monotonic", lambda: 50.0 + 60)     # ...but the computer was awake for one
    assert kiwix._asleep_since(1000.0, 50.0) == 840


def test_download_after_the_computer_slept_waits_then_says_why(source, tmp_path, kiwix_at, monkeypatch):
    """Seen on a real Mac: a closed lid cut the connection, and the download stopped as if offline."""
    sleeps = iter([1800.0])
    monkeypatch.setattr(kiwix, "_asleep_since", lambda wall, mono: next(sleeps, 0.0))
    monkeypatch.setattr(kiwix, "OFFLINE_AFTER", 0.2)
    monkeypatch.setattr(kiwix, "SLEEP_GRACE", 0.5)
    monkeypatch.setattr(kiwix, "BENCH_SECONDS", 0.01)
    monkeypatch.setattr(kiwix.Download, "_sleep", lambda self, s: time.sleep(0.02))
    with FakeKiwix(source, mirrors=["unreachable"]) as fk:
        kiwix_at(fk)
        t = time.time()
        state = download(kiwix.file_info(NEWEST), tmp_path / "out")
    assert state["status"] == "error" and state["offline"], state
    assert state["error"] == kiwix.DOWNLOAD_SLEPT_MESSAGE
    assert time.time() - t >= 0.5  # it waited for the connection to come back first


def test_resume_without_the_piece_list_keeps_every_verified_piece(source, tmp_path, kiwix_at):
    with FakeKiwix(source, no_meta4=True) as fk:
        kiwix_at(fk)
        part = _piece_download_with_a_gap(tmp_path / "out")
        state = download(kiwix.file_info(NEWEST), tmp_path / "out")
        assert state["status"] == "error" and "Resume" in state["error"], state
        assert part.stat().st_size == 6 * PIECE and kiwix._state_path(part).exists()


def test_resume_from_an_old_download_refetches_only_bad_pieces(source, tmp_path, kiwix_at):
    """A .part from 2.5.1 (one stream, no record of pieces) with damage in the middle."""
    data = (source / NEWEST).read_bytes()
    out = tmp_path / "out"
    out.mkdir()
    part = bytearray(data[:2_000_000])  # 7 whole pieces and part of the 8th
    part[600_000] ^= 0xFF               # piece 2 is damaged
    (out / (NEWEST + ".part")).write_bytes(part)
    with FakeKiwix(source, mirrors=["good"]) as fk:
        kiwix_at(fk)
        state = download(kiwix.file_info(NEWEST), out)
        assert state["status"] == "done", state
        assert (out / NEWEST).read_bytes() == data
        assert fk.served["good"] == len(data) - 7 * PIECE + PIECE  # pieces 7-11, and piece 2 again


def test_corrupt_download_is_repaired_piece_by_piece(source, tmp_path, kiwix_at, monkeypatch):
    data = (source / NEWEST).read_bytes()
    out = tmp_path / "out"
    out.mkdir()
    bad = bytearray(data)
    bad[10] ^= 1
    bad[5 * PIECE + 7] ^= 1
    (out / (NEWEST + ".part.corrupt")).write_bytes(bad)
    assert [f["name"] for f in kiwix.local_files(out)] == [NEWEST + ".part.corrupt"]
    assert kiwix.partial_name(NEWEST + ".part.corrupt") == NEWEST
    # a disk with room for little more than the file itself: a repair needs no second copy
    usage = shutil.disk_usage(out)
    monkeypatch.setattr(kiwix.shutil, "disk_usage", lambda folder: usage._replace(free=(1 << 30) + 4096))
    with FakeKiwix(source, mirrors=["good"]) as fk:
        kiwix_at(fk)
        state = download(kiwix.file_info(NEWEST), out)
        assert state["status"] == "done", state
        assert (out / NEWEST).read_bytes() == data
        assert fk.served["good"] == 2 * PIECE
        assert [p.name for p in out.iterdir()] == [NEWEST]


def wait_for(cond, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_pause_and_resume(source, tmp_path, kiwix_at):
    data = (source / NEWEST).read_bytes()
    out = tmp_path / "out"
    with FakeKiwix(source, mirrors=["good"], rate=300_000) as fk:
        kiwix_at(fk)
        info = kiwix.file_info(NEWEST)
        d = kiwix.Download()
        d.start(info, out)
        assert wait_for(lambda: d.snapshot()["done"] >= 2 * PIECE), d.snapshot()  # (failed once, flaky: say why)
        began = time.time()
        d.pause()
        assert wait_for(lambda: not d.running(), 5), d.snapshot()
        assert time.time() - began < 2, time.time() - began  # stops promptly
        state = d.snapshot()
        assert state["status"] == "paused", state
        kept = state["done"]
        assert kept >= 2 * PIECE and (out / (NEWEST + ".part.pieces")).exists()
        assert kiwix.local_files(out)[0]["size"] == kept  # progress counts verified pieces only
        asked_before = len(fk.ranges)
        fk.o["rate"] = None
        d.start(info, out)
        assert wait_for(lambda: not d.running()), d.snapshot()
        assert d.snapshot()["status"] == "done", d.snapshot()
        assert (out / NEWEST).read_bytes() == data
        assert sum(b - a + 1 for _, a, b in fk.ranges[asked_before:]) == len(data) - kept  # nothing fetched twice
        assert [p.name for p in out.iterdir()] == [NEWEST]


def test_only_one_download_of_a_file_at_a_time(source, tmp_path, kiwix_at):
    with FakeKiwix(source, mirrors=["good"], rate=200_000) as fk:
        kiwix_at(fk)
        info = kiwix.file_info(NEWEST)
        first, second = kiwix.Download(), kiwix.Download()  # as if two Wiki AI windows were open
        first.start(info, tmp_path / "out")
        second.start(info, tmp_path / "out")
        state = second.snapshot()
        assert state["status"] == "error" and "another Wiki AI window" in state["error"]
        assert not second.running()
        first.pause()
        assert wait_for(lambda: not first.running())
        second.start(info, tmp_path / "out")  # free again once the first has stopped
        second.pause()
        assert wait_for(lambda: not second.running())
        assert second.snapshot()["status"] == "paused"


def test_every_mirror_bad_ends_in_an_error_not_a_hang(source, tmp_path, kiwix_at, monkeypatch):
    monkeypatch.setattr(kiwix, "BENCH_SECONDS", 0.2)
    with FakeKiwix(source, mirrors=["corrupt"]) as fk:
        kiwix_at(fk)
        d = kiwix.Download()
        d.start(kiwix.file_info(NEWEST), tmp_path / "out")
        time.sleep(1.5)
        state = d.snapshot()
        assert d.running() and state["done"] == 0  # nothing bad is ever written as done
        assert state["status"] == "retrying" and "checksum" in state["error"]
        d.pause()
        assert wait_for(lambda: not d.running(), 5)
        assert d.snapshot()["status"] == "paused"


def test_meta4_parsing():
    text = (
        '<metalink><file name="x.zim"><size>10</size><hash type="sha-256">' + "a" * 64 + '</hash>'
        '<pieces length="4" type="sha-1"><hash>' + "1" * 40 + "</hash><hash>" + "2" * 40 + "</hash><hash>"
        + "3" * 40 + '</hash></pieces><url location="us" priority="2">https://b/x.zim</url>'
        '<url location="us" priority="1">https://a/x.zim</url></file></metalink>')
    m = kiwix.parse_meta4(text)
    assert m["urls"] == ["https://a/x.zim", "https://b/x.zim"] and m["size"] == 10 and m["sha256"] == "a" * 64
    assert m["piece_length"] == 4 and m["pieces"] == ["1" * 40, "2" * 40, "3" * 40]
    # a piece list that doesn't cover the file is ignored rather than trusted
    assert kiwix.parse_meta4(text.replace("<size>10</size>", "<size>20</size>"))["pieces"] == []
