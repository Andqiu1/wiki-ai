"""Shared test fixtures: a small Wikipedia ZIM, and a scripted stand-in for the Ollama model."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from wikiai import ollama  # noqa: E402
from wikiai.zimwiki import Wiki  # noqa: E402


@pytest.fixture(scope="session")
def zim_path(tmp_path_factory):
    import make_zim
    folder = tmp_path_factory.mktemp("zim")
    out = folder / "wikipedia_en_all_maxi_2026-10.zim"
    make_zim.build(out)
    return out


@pytest.fixture(scope="session")
def wiki(zim_path):
    return Wiki(zim_path)


@pytest.fixture(autouse=True)
def isolated_app_data(tmp_path, monkeypatch):
    """Every test gets its own settings/chats folder, and never talks to a real Ollama."""
    monkeypatch.setenv("WIKIAI_DATA_DIR", str(tmp_path / "appdata"))
    monkeypatch.setattr(ollama, "HOST", "http://127.0.0.1:9")  # nothing listens on port 9
    ollama._caps_cache.clear()
    ollama._no_think.clear()
    ollama._used.clear()


def stream(content="", thinking="", calls=None, size=7, done_reason="stop"):
    """One model reply as Ollama streams it: thinking first, then content, tool calls in the last chunk."""
    chunks = []
    for i in range(0, len(thinking), size):
        chunks.append({"thinking": thinking[i:i + size], "content": "", "tool_calls": [], "done": False})
    for i in range(0, len(content), size):
        chunks.append({"thinking": "", "content": content[i:i + size], "tool_calls": [], "done": False})
    tool_calls = []
    for n, c in enumerate(calls or []):
        name, args = c[0], c[1]
        tc = {"function": {"index": n, "name": name, "arguments": args}}
        if len(c) > 2:
            tc["id"] = c[2]
        tool_calls.append(tc)
    chunks.append({"thinking": "", "content": "", "tool_calls": tool_calls, "done": True, "done_reason": done_reason})
    return chunks


class FakeModel:
    """Replaces ollama.chat_stream with scripted replies, and records every request."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    def __call__(self, model, messages, tools=None, num_ctx=16384, temperature=0.6):
        self.requests.append({"model": model, "messages": json.loads(json.dumps(messages)),
                              "tools": tools, "num_ctx": num_ctx})
        if not self.replies:
            raise AssertionError("the model was called more times than the test scripted")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        yield from reply


@pytest.fixture
def fake_model(monkeypatch):
    def install(*replies):
        fm = FakeModel(replies)
        monkeypatch.setattr(ollama, "chat_stream", fm)
        return fm
    return install


def events(session):
    return [json.loads(line) for line in session.run()]


SETTINGS = {"num_ctx": 16384, "max_steps": 6}
