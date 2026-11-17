"""
Record the exact /api/chat requests the question loop sends in a few situations, as JSON files, so they can be
rendered through a chat template: Ollama's Go template engine (devtools/ollama-harness) or a model's own Jinja
template (devtools/render_with_template.py). Usage:

    python devtools/dump_requests.py OUT_FOLDER
"""
import json
import sys
from pathlib import Path

import common
from conftest import FakeModel, stream
from wikiai import agent, ollama
from wikiai.zimwiki import Wiki

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else common.TMP / "requests")
OUT.mkdir(parents=True, exist_ok=True)
ollama.HOST = "http://127.0.0.1:9"
WIKI = Wiki(next(common.test_zim_dir().glob("*.zim")))


def run(name, replies, model="deepseek-r1-wiki:8b", mode="native", question="Who was Ada Lovelace?", history=(),
        page=None, auto=True, max_steps=6):
    fm = FakeModel(replies)
    ollama.chat_stream = fm
    s = agent.Session(WIKI, {"num_ctx": 16384, "max_steps": max_steps}, model, mode, question, list(history), page, auto)
    events = [json.loads(line) for line in s.run()]
    for i, req in enumerate(fm.requests):
        (OUT / f"{name}_{i}.json").write_text(json.dumps({"messages": req["messages"], "tools": req["tools"] or []},
                                                         ensure_ascii=False, indent=1))
    print(name, "->", [e["name"] for e in events if e["t"] == "tool_call"], f"{len(fm.requests)} request(s)")


run("A_native_two_calls", [stream(thinking="hm", calls=[("search_wikipedia", {"query": "Charles Babbage"}, "call_x"),
                                                        ("read_article", {"title": "Analytical Engine"}, "call_y")]),
                           stream(thinking="ok", content="Answer [[Ada Lovelace]].")])
run("B_out_of_lookups", [stream(calls=[("search_wikipedia", {"query": "Babbage"})]), stream(content="Final.")],
    auto=False, max_steps=1)
run("C_follow_up_with_page", [stream(content="She was born in 1815.")], question="And when was she born?",
    history=[{"q": "What did Ada Lovelace publish?", "a": "Note G [[Ada Lovelace]]."}], page="Ada_Lovelace")
run("D_prompted_stock_model", [stream('<tool_call>\n{"name": "search_wikipedia", "arguments": {"query": "Babbage"}}\n</tool_call>'),
                               stream(content="Final.")], model="deepseek-r1:14b", mode="prompted", auto=False)
print("wrote", OUT)
