"""The Ollama client, against a small fake Ollama server."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from wikiai import ollama


class FakeOllama(BaseHTTPRequestHandler):
    routes = {}      # path -> function(body) -> (status, list of JSON objects to send as lines)
    requests = []

    def log_message(self, *a):
        pass

    def _reply(self, status, objs):
        self.send_response(status)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        for o in objs:
            self.wfile.write((json.dumps(o) + "\n").encode())

    def do_GET(self):
        self.requests.append((self.path, None))
        status, objs = self.routes.get(self.path, lambda b: (404, [{"error": "not found"}]))(None)
        self._reply(status, objs)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        self.requests.append((self.path, body))
        status, objs = self.routes.get(self.path, lambda b: (404, [{"error": "not found"}]))(body)
        self._reply(status, objs)


@pytest.fixture
def fake_ollama(monkeypatch):
    FakeOllama.routes, FakeOllama.requests = {}, []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(ollama, "HOST", f"http://127.0.0.1:{srv.server_address[1]}")
    yield FakeOllama
    srv.shutdown()


def chunk(content="", thinking="", done=False, **extra):
    o = {"model": "m", "message": {"role": "assistant", "content": content, "thinking": thinking}, "done": done}
    o.update(extra)
    return o


def test_stream_passes_thinking_content_tool_calls_and_done_reason(fake_ollama):
    call = {"function": {"name": "search_wikipedia", "arguments": {"query": "Ada"}}, "id": "call_1"}
    fake_ollama.routes["/api/chat"] = lambda b: (200, [chunk(thinking="Hm"), chunk(content="Hi"),
                                                     dict(chunk(done=True, done_reason="stop"),
                                                          message={"role": "assistant", "content": "",
                                                                   "tool_calls": [call]})])
    out = list(ollama.chat_stream("m", [{"role": "user", "content": "q"}], tools=[{"type": "function"}]))
    assert [c["thinking"] for c in out] == ["Hm", "", ""]
    assert [c["content"] for c in out] == ["", "Hi", ""]
    assert out[-1]["tool_calls"] == [call] and out[-1]["done"] and out[-1]["done_reason"] == "stop"
    body = fake_ollama.requests[0][1]
    assert body["think"] is True and body["tools"] and body["options"]["num_ctx"] == 16384


def test_model_without_thinking_is_retried_without_it(fake_ollama):
    def chat(body):
        if body.get("think"):
            return 400, [{"error": '"m" does not support thinking'}]
        return 200, [chunk(content="ok", done=True, done_reason="stop")]
    fake_ollama.routes["/api/chat"] = chat
    assert [c["content"] for c in ollama.chat_stream("m", [])] == ["ok"]
    assert [b.get("think") for _, b in fake_ollama.requests] == [True, None]
    list(ollama.chat_stream("m", []))  # remembered: no second failed attempt
    assert [b.get("think") for _, b in fake_ollama.requests] == [True, None, None]


def test_tools_unsupported(fake_ollama):
    fake_ollama.routes["/api/chat"] = lambda b: (400, [{"error": "registry.ollama.ai/library/deepseek-r1:14b does not support tools"}])
    with pytest.raises(ollama.ToolsUnsupported):
        list(ollama.chat_stream("deepseek-r1:14b", [], tools=[{"type": "function"}]))


def test_missing_model(fake_ollama):
    fake_ollama.routes["/api/chat"] = lambda b: (404, [{"error": "model 'x' not found"}])
    with pytest.raises(ollama.OllamaError, match="isn't installed"):
        list(ollama.chat_stream("x", []))


def test_error_in_the_middle_of_a_stream(fake_ollama):
    fake_ollama.routes["/api/chat"] = lambda b: (200, [chunk(content="par"), {"error": "model runner crashed"}])
    with pytest.raises(ollama.OllamaError, match="runner crashed"):
        list(ollama.chat_stream("m", []))


def test_ollama_not_running():
    with pytest.raises(ollama.OllamaError, match="isn't running"):
        list(ollama.chat_stream("m", []))


def test_stock_model_with_tools_is_used_as_is(fake_ollama):
    fake_ollama.routes["/api/show"] = lambda b: (200, [{"capabilities": ["completion", "tools"]}])
    assert ollama.ensure_tool_model("llama3.1:8b") == ("llama3.1:8b", "native")
    assert not any(p == "/api/create" for p, _ in fake_ollama.requests)


@pytest.mark.parametrize("name", ["deepseek-r1:14b", "deepseek-r1:8b", "hf.co/someone/DeepSeek-R1-Distill-Qwen-14B-GGUF:Q4"])
def test_stock_deepseek_on_its_own_template_keeps_lookups_as_text(fake_ollama, name):
    """Its own chat template can't carry tool results (the model goes silent), so no native tool messages."""
    fake_ollama.routes["/api/show"] = lambda b: (200, [{"capabilities": ["completion", "tools", "thinking"]}])
    assert ollama.ensure_tool_model(name) == (name, "prompted")
    assert not any(p == "/api/create" for p, _ in fake_ollama.requests)


def test_tool_variant_is_created_for_a_model_without_tools(fake_ollama):
    made = {}

    def show(body):
        if body["model"] == "deepseek-r1-wiki:14b":
            if not made:
                return 404, [{"error": "not found"}]
            return 200, [{"capabilities": ["completion", "tools", "thinking"], "template": made["template"]}]
        return 200, [{"capabilities": ["completion", "thinking"]}]

    def create(body):
        made.update(body)
        return 200, [{"status": "success"}]

    fake_ollama.routes.update({"/api/show": show, "/api/create": create})
    assert ollama.ensure_tool_model("deepseek-r1:14b") == ("deepseek-r1-wiki:14b", "native")
    assert made["from"] == "deepseek-r1:14b" and made["template"] == ollama.TOOL_TEMPLATE
    n = len(fake_ollama.requests)
    assert ollama.ensure_tool_model("deepseek-r1:14b") == ("deepseek-r1-wiki:14b", "native")
    assert not any(p == "/api/create" for p, _ in fake_ollama.requests[n:])  # up to date: not recreated


def test_prompted_mode_when_the_variant_cannot_be_made(fake_ollama):
    fake_ollama.routes.update({"/api/show": lambda b: (200 if b["model"] == "old:1b" else 404, [{"capabilities": ["completion"]}]),
                               "/api/create": lambda b: (500, [{"error": "unsupported"}])})
    assert ollama.ensure_tool_model("old:1b") == ("old:1b", "prompted")


@pytest.mark.parametrize("name,expected", [
    ("deepseek-r1:8b", True), ("deepseek-r1-wiki:14b", True), ("qwq:32b", True),
    ("hf.co/someone/R1-distill:latest", True), ("llama3.1:8b", False), ("mistral-r10:7b", False)])
def test_reasoning_model_names(name, expected):
    assert ollama.is_reasoning_model(name) is expected


def test_variant_names():
    assert ollama.tool_variant_name("deepseek-r1:14b") == "deepseek-r1-wiki:14b"
    assert ollama.tool_variant_name("deepseek-r1") == "deepseek-r1-wiki:latest"
    assert ollama.tool_variant_name("hf.co/user/model:Q4") == "model-wiki:Q4"


def test_version_parsing():
    assert ollama.parse_version("0.40.16") == (0, 40, 16)
    assert ollama.parse_version("0.9") == (0, 9, 0)
    assert ollama.parse_version("0.12.0-rc1") >= ollama.MIN_VERSION


def test_models_are_unloaded_when_the_app_closes(fake_ollama):
    fake_ollama.routes["/api/chat"] = lambda b: (200, [chunk(content="ok", done=True, done_reason="stop")])
    fake_ollama.routes["/api/generate"] = lambda b: (200, [{"done": True, "done_reason": "unload"}])
    list(ollama.chat_stream("deepseek-r1:14b", []))
    assert fake_ollama.requests[0][1]["keep_alive"] == ollama.KEEP_ALIVE == "10m"
    assert ollama.release_models() == ["deepseek-r1:14b"]
    assert fake_ollama.requests[-1] == ("/api/generate", {"model": "deepseek-r1:14b", "keep_alive": 0})
    assert ollama.release_models() == []  # nothing left to release


def test_release_without_ollama_running_is_harmless():
    ollama._used.add("deepseek-r1:8b")
    assert ollama.release_models(timeout=1) == []


@pytest.mark.parametrize("value, url", [
    (None, "http://127.0.0.1:11434"), ("", "http://127.0.0.1:11434"), ("127.0.0.1", "http://127.0.0.1:11434"),
    ("0.0.0.0", "http://127.0.0.1:11434"), ("0.0.0.0:8080", "http://127.0.0.1:8080"),
    ("http://192.168.1.5:11434/", "http://192.168.1.5:11434"), ("localhost:1234", "http://localhost:1234"),
    ("https://ollama.example", "https://ollama.example:443"), ("[::1]:11434", "http://[::1]:11434"),
])
def test_ollama_host_is_read_the_way_ollama_reads_it(value, url):
    assert ollama.host_url(value) == url


def test_memory_is_rounded_up_to_what_the_computer_was_sold_with(monkeypatch):
    monkeypatch.setattr(ollama.sys, "platform", "linux")
    for reported, expected in ((7.35, 8), (8.0, 8), (15.6, 16), (16.0, 16)):
        monkeypatch.setattr(ollama.os, "sysconf", lambda key, r=reported: 4096 if key == "SC_PAGE_SIZE"
                            else int(r * 2 ** 30 / 4096))
        assert ollama.total_memory_gb() == expected


def test_list_models_says_when_ollama_did_not_answer(monkeypatch):
    def down(*a, **k):
        raise requests.ConnectionError("refused")
    monkeypatch.setattr(ollama.requests, "get", down)
    assert ollama.list_models() is None and ollama.has_model("deepseek-r1:8b") is False
