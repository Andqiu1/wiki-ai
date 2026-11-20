"""
End to end over HTTP: the real app server and its real Ollama client against devtools/mock_ollama.py, in the five
Ollama setups seen so far (older Ollama with the app's deepseek-r1-wiki copy, newer Ollama running DeepSeek's own
template with reasoning in the content or separated, an Ollama that can't create the copy, and one that refuses
tool calls). No real model or internet needed. Usage:

    python devtools/e2e_check.py [APP_FOLDER]     (default: this repository; pass an unzipped edition to check a release)
"""
import sys
from pathlib import Path

import requests

import common

APP = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else common.REPO
APP_PORT, MOCK_PORT = 8766, 11500
B = ""  # the running app's address


def ask(q, **kw):
    return common.ask(B, q, **kw)


def check(label, evs, expect_calls=None, expect_text=None):
    problems = []
    final = [e for e in evs if e["t"] == "final"]
    errors = [e for e in evs if e["t"] == "error"]
    if errors: problems.append(f"error: {errors}")
    if len(final) != 1: problems.append(f"{len(final)} final events")
    text = final[0]["text"] if final else ""
    for bad in ("<think>", "</think>", "<tool_call", "tool_response", "Let me look through", "telephone", '"name"'):
        if bad in text: problems.append(f"answer contains {bad!r}")
    for d in (e["text"] for e in evs if e["t"] == "draft"):
        for bad in ("</think>", "<tool_call", "Let me look through", "I'll search"):
            if bad in d: problems.append(f"draft contains {bad!r}: {d[:80]!r}"); break
    ai_calls = [e["name"] for e in evs if e["t"] == "tool_call" and not e.get("auto")]
    app_calls = [e["name"] for e in evs if e["t"] == "tool_call" and e.get("auto")]
    if expect_calls is not None and ai_calls != expect_calls: problems.append(f"AI calls {ai_calls} != {expect_calls}")
    if expect_text and expect_text not in text: problems.append(f"answer lacks {expect_text!r}: {text[:120]!r}")
    think = "".join(e["d"] for e in evs if e["t"] == "think")
    print(f"{'OK  ' if not problems else 'FAIL'} {label}: app={app_calls} ai={ai_calls} mode={final[0]['mode'] if final else '-'} "
          f"model={final[0]['model'] if final else '-'} thinking={len(think)} chars")
    for p in problems: print("      -", p)
    return not problems

ok = True
for label, env in [("variant template (older Ollama)", {}),
                   ("stock DeepSeek on its own template (silent on tool messages), reasoning in content",
                    {"MOCK_STOCK_TOOLS": "1", "MOCK_OPENTHINK": "1", "MOCK_SILENT_AFTER_TOOLS": "1"}),
                   ("stock DeepSeek on its own template (silent on tool messages), thinking separated",
                    {"MOCK_STOCK_TOOLS": "1", "MOCK_SILENT_AFTER_TOOLS": "1"}),
                   ("old Ollama that can't make the variant (prompted)", {"MOCK_CREATE_FAIL": "1"}),
                   ("Ollama refuses tool calls at question time (falls back)", {"MOCK_REJECT_TOOLS": "1"})]:
    print(f"== {label}")
    mock = common.start_mock(MOCK_PORT, **env)
    app, B, _ = common.start_app(APP_PORT, MOCK_PORT, app_dir=APP)
    try:
        st = requests.get(B + "/api/setup/status").json()["model"]
        print(f"   setup: using {st['using']} ({st['tools']})")
        ok &= check("full tool loop", ask("What did Ada Lovelace publish about Bernoulli numbers?", auto=False),
                    ["search_wikipedia", "read_article", "read_article"], "Bernoulli")
        ok &= check("with app lookups", ask("What did Ada Lovelace publish about Bernoulli numbers?"),
                    None, "Bernoulli")
        ok &= check("text tool calls", ask("TEXTCALL What did Ada Lovelace publish?", auto=False),
                    ["search_wikipedia", "read_article", "read_article"], "Bernoulli")
        ok &= check("tool budget", ask("LOOP engines", auto=False), None, "ran out of tool calls")
        emu = ask("EMUPLAN history of Ada", auto=False)
        ok &= check("plan, labelled json calls and a made-up answer (14b)", emu, ["search_wikipedia", "read_article"], "Bernoulli")
        f = [e for e in emu if e["t"] == "final"][0]["text"]
        think = "".join(e["d"] for e in emu if e["t"] in ("think", "think_reset"))
        shown = [e["text"] for e in emu if e["t"] == "draft"] + [f]
        bad = [w for w in ("structured approach", "Tool Calls", "Answer:", "```", "I will", "Ada (bird)") if any(w in t for t in shown)]
        # (the mock writes **Ada Lovelace**; the app turns a read article's bold title into a link)
        if bad or not f.startswith("[[Ada Lovelace]] published") or "structured approach" not in think:
            ok = False; print("      - plan leaked into the answer:", bad, "| answer starts:", f[:50], "| plan in thinking:", "structured approach" in think)
        ok &= check("calls written in json blocks inside a plan", ask("PLANJSON articles about Ada", auto=False),
                    ["search_wikipedia", "read_article"], "Bernoulli")
        ok &= check("answers from memory", ask("STUBBORN who was Ada?", auto=False), [], "From memory")
        if env.get("MOCK_OPENTHINK"):
            ok &= check("never closes thinking", ask("NOCLOSE STUBBORN who was Ada?", auto=False), [], "From memory")
            ok &= check("closes thinking twice", ask("DOUBLE STUBBORN who was Ada?", auto=False), [], "From memory")
    finally:
        common.stop(app, mock)
print("ALL OK" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
