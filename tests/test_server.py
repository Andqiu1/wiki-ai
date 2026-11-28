"""The /api/ask endpoint and chat history, through Flask's test client."""

import json

import pytest

from conftest import stream
from wikiai import chats, ollama, server
from wikiai.paths import load_settings, save_settings

R1 = "deepseek-r1:8b"
R1_TOOLS = "deepseek-r1-wiki:8b"


@pytest.fixture
def app(zim_path, monkeypatch):
    save_settings(zim_dir=str(zim_path.parent), base_model=R1)
    server.STATE.update(wiki=None, wiki_path=None, tool_model={}, model_adopted=False)
    assert server.load_wiki(force=True) is not None
    monkeypatch.setattr(server, "tool_model", lambda base: server.STATE["tool_model"].get(base, (base, "native")))
    return server.app.test_client()


def ask(client, question, **kw):
    r = client.post("/api/ask", json=dict(question=question, **kw))
    assert r.status_code == 200, r.data
    return [json.loads(line) for line in r.data.decode().splitlines() if line.strip()]


def test_ask_streams_events_and_saves_the_turn(app, fake_model):
    fake_model(
        stream("Step one reasoning.\n</think>\n\n<tool_call>\n"
               '{"name": "search_wikipedia", "arguments": {"query": "Charles Babbage"}}\n</tool_call>'),
        stream("Babbage designed the Analytical Engine [[Charles Babbage]]."),
    )
    evs = ask(app, "Who designed the Analytical Engine?", auto=False)
    assert evs[0]["t"] == "chat" and evs[0]["new"]
    assert evs[-1]["t"] == "done"
    final = [e for e in evs if e["t"] == "final"][0]
    assert final["text"] == "Babbage designed the Analytical Engine [[Charles Babbage]]."

    saved = chats.load(evs[0]["id"])
    assert saved["title"] == "Who designed the Analytical Engine?"
    turn = saved["turns"][0]
    assert turn["answer"] == final["text"] and turn["model"] == R1
    kinds = [e["t"] for e in turn["events"]]
    assert kinds == ["think", "tool_call", "tool_result", "final"]
    # the second step's reply turned out to be the answer; that must not wipe the first step's thinking
    assert "Step one reasoning." in turn["events"][0]["d"]
    assert chats.list_chats()[0]["id"] == saved["id"]


def test_follow_up_in_the_same_chat_sends_the_history(app, fake_model):
    fm = fake_model(stream(thinking="a", content="Ada was a mathematician [[Ada Lovelace]]."),
                    stream(thinking="b", content="In 1815 [[Ada Lovelace]]."))
    first = ask(app, "Who was Ada Lovelace?", auto=False)
    chat_id = first[0]["id"]
    second = ask(app, "When was she born?", chat_id=chat_id, auto=False)
    assert second[0]["t"] != "chat"  # same chat, no new one
    msgs = fm.requests[1]["messages"]
    assert {"role": "user", "content": "Who was Ada Lovelace?"} in msgs
    assert {"role": "assistant", "content": "Ada was a mathematician [[Ada Lovelace]]."} in msgs
    assert len(chats.load(chat_id)["turns"]) == 2


def test_tools_unsupported_switches_to_prompted_once(app, fake_model):
    server.STATE["tool_model"][R1] = (R1_TOOLS, "native")
    fake_model(ollama.ToolsUnsupported("does not support tools"),
               stream("ok</think>Ada Lovelace was a mathematician [[Ada Lovelace]]."))
    evs = ask(app, "Who was Ada Lovelace?")
    calls = [e for e in evs if e["t"] == "tool_call"]
    assert len(calls) == len({c["id"] for c in calls}) == 2
    assert [e for e in evs if e["t"] == "final"][0]["mode"] == "prompted"
    assert server.STATE["tool_model"][R1] == (R1, "prompted")


def test_silence_after_tool_results_is_remembered_as_text_mode(app, fake_model):
    save_settings(base_model="llama3.1:8b")
    server.STATE["tool_model"]["llama3.1:8b"] = ("llama3.1:8b", "native")
    fake_model(stream(calls=[("search_wikipedia", {"query": "Ada Lovelace"})]), stream(),
               stream(content="Ada Lovelace was a mathematician [[Ada Lovelace]]."))
    evs = ask(app, "Who was Ada Lovelace?", auto=False)
    final = [e for e in evs if e["t"] == "final"][0]
    assert final["text"].startswith("Ada Lovelace was") and final["mode"] == "prompted"
    assert server.STATE["tool_model"]["llama3.1:8b"] == ("llama3.1:8b", "prompted")


def test_ollama_error_is_reported_and_nothing_is_saved(app, fake_model):
    fake_model(ollama.OllamaError("Ollama isn't running. Start it from the Setup screen, then try again."))
    evs = ask(app, "Who was Ada Lovelace?", auto=False)
    errors = [e for e in evs if e["t"] == "error"]
    assert errors and "isn't running" in errors[0]["d"]
    assert chats.list_chats() == []


def test_unexpected_failure_is_reported(app, fake_model):
    fake_model(ValueError("boom"))
    evs = ask(app, "Who was Ada Lovelace?", auto=False)
    assert [e["d"] for e in evs if e["t"] == "error"] == ["ValueError: boom"]


def test_empty_question_is_rejected(app):
    assert app.post("/api/ask", json={"question": "  "}).status_code == 400


def test_go_keeps_the_section_anchor(app):
    r = app.get("/go?title=" + "Ada%20Lovelace%23Work")
    assert r.status_code == 302 and r.headers["Location"].endswith("/wiki/Ada_Lovelace#Work")
    r = app.get("/go?title=Charles%20Babbage")
    assert r.headers["Location"].endswith("/wiki/Charles_Babbage")
    assert app.get("/go?title=Qwertyuiop%20Zxcvbnm").status_code == 404


def test_chat_rename_and_delete(app, fake_model):
    fake_model(stream(content="Answer."))
    chat_id = ask(app, "Who was Ada Lovelace?", auto=False)[0]["id"]
    assert app.patch(f"/api/chats/{chat_id}", json={"title": "Ada"}).get_json()["title"] == "Ada"
    assert app.delete(f"/api/chats/{chat_id}").get_json() == {"ok": True}
    assert app.get(f"/api/chats/{chat_id}").status_code == 404
    assert app.get("/api/chats/../../etc").status_code == 404


def test_history_leaves_out_the_apps_own_notices():
    from wikiai import prompts
    chat = {"turns": [
        {"question": "q1", "answer": "Real answer [[Ada Lovelace]]."},
        {"question": "q2", "answer": prompts.NO_ANSWER},
        {"question": "q3", "answer": prompts.NO_ANSWER_OUT_OF_LOOKUPS.format(n=6, s="s")},
        {"question": "q4", "answer": "Partial answer\n\n" + prompts.CUT_OFF_NOTE},
        {"question": "q5", "answer": prompts.NO_ANSWER_CUT_OFF},
    ]}
    assert chats.history_for_model(chat) == [{"q": "q1", "a": "Real answer [[Ada Lovelace]]."},
                                             {"q": "q2", "a": ""}, {"q": "q3", "a": ""},
                                             {"q": "q4", "a": "Partial answer"}, {"q": "q5", "a": ""}]


# ----------------------------------------------------------------------------------------------
# Without internet
# ----------------------------------------------------------------------------------------------
def test_checking_for_a_newer_wikipedia_offline_says_so(app, monkeypatch):
    import requests
    from wikiai import kiwix

    def no_internet(*a, **k):
        raise requests.ConnectionError("Failed to resolve 'download.kiwix.org'")
    monkeypatch.setattr(kiwix, "latest", no_internet)
    r = app.post("/api/setup/wiki/check", json={"flavour": "maxi"})
    assert r.status_code == 502
    assert r.get_json() == {"error": kiwix.OFFLINE_MESSAGE, "offline": True}
    r = app.post("/api/setup/wiki/download", json={})
    assert r.get_json()["error"] == kiwix.OFFLINE_MESSAGE


def test_wikipedia_pages_cannot_load_anything_from_the_internet(app):
    for url in ("/wiki/Ada_Lovelace", "/home"):
        csp = app.get(url).headers.get("Content-Security-Policy", "")
        assert "default-src 'self'" in csp and "connect-src 'self'" in csp and "http" not in csp, url


def test_the_app_window_uses_nothing_from_the_internet():
    import re
    from wikiai.paths import PACKAGE_DIR
    page = (PACKAGE_DIR / "web" / "index.html").read_text("utf-8")
    assert not re.search(r"""(src|href)\s*=\s*["']?(https?:)?//""", page)
    assert not re.search(r"@import|url\(\s*['\"]?(https?:)?//", page)


def test_picking_a_model_that_isnt_downloaded_downloads_nothing(app, monkeypatch):
    started = []
    monkeypatch.setattr(ollama, "has_model", lambda name: name == "deepseek-r1:8b")
    monkeypatch.setattr(server.PULL, "start", started.append)
    r = app.post("/api/setup/model", json={"base": "deepseek-r1:14b", "download": False})
    assert r.status_code == 409 and not started
    assert load_settings()["base_model"] == "deepseek-r1:8b"
    assert app.post("/api/setup/model", json={"base": "deepseek-r1:14b", "download": True}).status_code == 200
    assert started == ["deepseek-r1:14b"] and load_settings()["base_model"] == "deepseek-r1:14b"
    app.post("/api/setup/model", json={"base": "deepseek-r1:8b", "download": False})  # installed: chosen at once
    assert load_settings()["base_model"] == "deepseek-r1:8b" and started == ["deepseek-r1:14b"]


def test_model_options_say_what_fits_this_computer():
    opts = {o["name"]: o for o in ollama.model_options(["deepseek-r1:8b", "llama3:8b", "deepseek-r1-wiki:8b"], 16)}
    assert opts["deepseek-r1:8b"]["installed"] and opts["qwen3.5:9b"]["suggested"]  # best in devtools/eval.py
    assert sum(o["suggested"] for o in opts.values()) == 1
    mid = {o["name"]: o for o in ollama.model_options([], 12)}
    assert mid["qwen3.5:4b"]["suggested"] and not mid["qwen3.5:9b"]["fits"] and mid["deepseek-r1:7b"]["fits"]
    assert not opts["deepseek-r1:14b"]["fits"] and opts["deepseek-r1:1.5b"]["fits"]
    assert "llama3:8b" in opts and "deepseek-r1-wiki:8b" not in opts  # the app's own copy isn't a choice
    small = {o["name"]: o for o in ollama.model_options([], 8)}
    assert small["qwen3.5:4b"]["suggested"] and not small["deepseek-r1:8b"]["fits"]
    assert not any(o["suggested"] for o in ollama.model_options([], 6))  # nothing fits: nothing suggested
    assert all(o["fits"] for o in ollama.model_options([], None))  # memory unknown: don't warn


def _status_with(monkeypatch, models, memory):
    monkeypatch.setattr(ollama, "version", lambda: "0.40.16")
    monkeypatch.setattr(ollama, "list_models", lambda: list(models))
    monkeypatch.setattr(ollama, "has_model", lambda name: name in models)
    monkeypatch.setattr(server, "MEMORY_GB", memory)


def test_fresh_install_starts_on_the_model_suggested_for_this_computer(app, monkeypatch):
    _status_with(monkeypatch, [], 16)
    app.get("/api/setup/status")
    assert load_settings()["base_model"] == "qwen3.5:9b"
    _status_with(monkeypatch, [], 8)
    app.get("/api/setup/status")
    assert load_settings()["base_model"] == "qwen3.5:4b"


def test_a_model_already_in_use_or_picked_is_kept(app, monkeypatch):
    _status_with(monkeypatch, ["deepseek-r1:8b"], 16)  # set up with an earlier version
    app.get("/api/setup/status")
    assert load_settings()["base_model"] == "deepseek-r1:8b"
    from wikiai.paths import save_settings
    save_settings(base_model="deepseek-r1:14b", model_chosen=True)  # picked, not downloaded yet
    _status_with(monkeypatch, [], 16)
    app.get("/api/setup/status")
    assert load_settings()["base_model"] == "deepseek-r1:14b"
