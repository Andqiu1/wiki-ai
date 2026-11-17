"""
Replay a model reply through the real question loop (wikiai.agent.Session) without Ollama, to see what the app
does with it: which tool calls run, what goes to Thinking, what is shown as the answer. Handy for screenshots:
paste what the model wrote into a text file and replay it.

    python devtools/replay.py samples/14b_emu_plan.txt --thinking samples/14b_emu_plan.thinking.txt
    python devtools/replay.py reply.txt --model deepseek-r1:14b --mode prompted --question "Who was Ada Lovelace?"

The reply is streamed in small chunks (--chunk), like Ollama does. After the replayed reply, every later turn of
the "model" answers with --then (default: a short answer citing [[Ada Lovelace]]). Uses the small test Wikipedia.
"""
import argparse
import json
import sys

import common
from conftest import FakeModel, stream
from wikiai import agent, ollama
from wikiai.zimwiki import Wiki


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("reply", help="text file with what the model wrote (its normal output)")
    ap.add_argument("--thinking", help="text file with what Ollama returned as separate thinking, if any")
    ap.add_argument("--question", default="give me a history of emus in Australia")
    ap.add_argument("--model", default="deepseek-r1:14b")
    ap.add_argument("--mode", default="native", choices=["native", "prompted"])
    ap.add_argument("--chunk", type=int, default=7, help="characters per streamed chunk")
    ap.add_argument("--then", default="She wrote the first published algorithm [[Ada Lovelace]].")
    ap.add_argument("--auto", action="store_true", help='as if "Search for me first" were ticked')
    a = ap.parse_args()

    reply = open(a.reply, encoding="utf-8").read()
    thinking = open(a.thinking, encoding="utf-8").read() if a.thinking else ""
    later = [stream(content=a.then, size=a.chunk) for _ in range(8)]
    fm = FakeModel([stream(thinking=thinking, content=reply, size=a.chunk)] + later)
    ollama.chat_stream = fm
    ollama.HOST = "http://127.0.0.1:9"  # nothing real is contacted
    wiki = Wiki(next(common.test_zim_dir().glob("*.zim")))
    s = agent.Session(wiki, {"num_ctx": 16384, "max_steps": 6}, a.model, a.mode, a.question, [], None, a.auto)
    evs = [json.loads(line) for line in s.run()]

    think, step_start = "", 0
    for e in evs:
        if e["t"] == "step":
            think += "\n\n. . .\n\n" if e["n"] and think else ""
            step_start = len(think)
        elif e["t"] == "think":
            think += e["d"]
        elif e["t"] == "think_reset":
            think = think[:step_start] + e["d"]
        elif e["t"] == "tool_call":
            print(f"TOOL CALL ({'app' if e.get('auto') else 'model'}): {e['name']}({json.dumps(e['args'])})")
        elif e["t"] == "tool_result":
            print(f"  -> {e['summary']}: {[i['title'] for i in e['items']][:6]}")
    think = think.removesuffix("\n\n. . .\n\n")  # as the window shows it
    drafts = [e["text"] for e in evs if e["t"] == "draft"]
    final = next(e for e in evs if e["t"] == "final")
    print(f"\nTHINKING BOX ({len(think)} characters):\n{think}\n")
    print(f"DRAFTS SHOWN WHILE WRITING: {len(drafts)}" + (f"; longest begins {max(drafts, key=len)[:80]!r}" if drafts else ""))
    print(f"\nANSWER (mode {final['mode']}, {final['tool_calls']} model calls, {final['text_calls']} written as text):")
    print(final["text"])
    print(f"\nTHE MODEL WAS CALLED {len(fm.requests)} TIME(S)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
