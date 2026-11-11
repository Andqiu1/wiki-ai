"""Finding and downloading the newest Wikipedia, including when Kiwix's mirrors misbehave."""

import os
import time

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
        assert not list((tmp_path / "out").glob("*.part"))
        assert all(not ua.startswith("python-requests") for _, ua in fk.requests)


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
