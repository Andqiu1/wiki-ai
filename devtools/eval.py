"""
Score real models on questions with known answers (devtools/eval_questions.json).

Starts the app (browser mode, its own settings folder) against the real Ollama and the real Wikipedia, asks every
question, and checks each answer for the facts it must contain, the articles it should link, leaked thinking or
tool-call text, and the app's "no answer" notices. Prints a table per model and a summary, and saves everything
(answers included) as JSON.

    .venv/bin/python devtools/eval.py --model deepseek-r1:8b --model qwen3.5:9b
    .venv/bin/python devtools/eval.py --model qwen3.5:9b --only ada,ada-born --out /tmp/qwen.json

Needs Ollama running with the models downloaded, and a Wikipedia in ~/Wikipedia (or --zim-dir). A model is
asked about 20 questions, so a run takes half an hour or more per model.
"""

import argparse
import json
import re
import statistics
import sys
import time
from pathlib import Path

import requests

from common import REPO, TMP, start_app, stop

from wikiai import prompts

LEAKS = ("<think>", "</think>", "<tool_call>", "</tool_call>", "<｜tool", '"name": "search_wikipedia"',
         '"name": "read_article"', "read_article(", "search_wikipedia(")


def as_list(x):
    return x if isinstance(x, list) else [x]


def ask(base, question, chat_id=None, auto=True):
    t = time.time()
    r = requests.post(base + "/api/ask", json={"question": question, "chat_id": chat_id, "auto": auto},
                      stream=True, timeout=3600)
    events = [json.loads(line) for line in r.iter_lines() if line]
    return events, time.time() - t


def score(item, events, secs):
    final = next((e for e in events if e["t"] == "final"), None) or {}
    answer = final.get("text") or ""
    facts = [any(re.search(p, answer, re.I) for p in as_list(f)) for f in item.get("must", [])]
    cited = [c["title"] for c in final.get("cited", [])]
    want = item.get("cite") or []
    calls = [e for e in events if e["t"] == "tool_call"]
    out = {
        "id": item["id"], "kind": item.get("kind", ""), "q": item["q"],
        "answer": answer,
        "notice": bool(answer) and not prompts.answer_for_history(answer),
        "facts": f"{sum(facts)}/{len(facts)}",
        "facts_ok": all(facts),
        "cited_ok": (not want) or any(w.lower() == c.lower() for w in want for c in cited),
        "cited": cited,
        "leaks": [s for s in LEAKS if s in answer],
        "errors": [e.get("d") for e in events if e["t"] == "error"],
        "secs": round(secs),
        "app_lookups": [f'{c["name"]} {json.dumps(c["args"], ensure_ascii=False)}' for c in calls if c.get("auto")],
        "model_lookups": [f'{c["name"]} {json.dumps(c["args"], ensure_ascii=False)}' for c in calls
                          if not c.get("auto")],
        # facts the articles don't hold: numbers found in nothing the model was given, and citations with no
        # passage in the cited article that matches their sentence (what hovering a link shows)
        "unsupported_numbers": final.get("unsupported_numbers") or [],
        "unbacked_cites": [t for t, passage in final.get("sources") or [] if passage is None],
        "cites": len(final.get("sources") or []),
        "mode": final.get("mode"),
        "usage": final.get("usage") or {},
    }
    out["pass"] = out["facts_ok"] and not out["leaks"] and not out["notice"] and not out["errors"]
    return out


def run_model(model, questions, zim_dir, port):
    safe = re.sub(r"[^\w.-]", "_", model)
    data = Path(TMP) / f"eval-{safe}-{int(time.time())}"
    data.mkdir(parents=True)
    (data / "settings.json").write_text(json.dumps({"base_model": model, "model_chosen": True}))
    proc, base, _ = start_app(port, 11434, zim_dir=zim_dir, data_dir=data)
    results, chats = [], {}
    try:
        status = requests.get(base + "/api/setup/status", timeout=300).json()
        print(f"\n== {model}: {status['model']['using']} ({status['model']['tools']} mode), "
              f"{status['wiki']['current']}", flush=True)
        for item in questions:
            chat_id = chats.get(item["after"]) if item.get("after") else None
            events, secs = ask(base, item["q"], chat_id, item.get("auto", True))
            chats[item["id"]] = next((e["id"] for e in events if e["t"] == "chat"), chat_id)
            res = score(item, events, secs)
            results.append(res)
            u = res["usage"]
            print(f"{'PASS' if res['pass'] else 'FAIL'} {res['id']:<12} facts {res['facts']} "
                  f"cited {'ok' if res['cited_ok'] else 'no'} {res['secs']:>4}s "
                  f"model lookups {len(res['model_lookups'])} steps {u.get('steps', '?')} "
                  f"prompt {u.get('prompt_tokens', '?')} tok/{u.get('prompt_secs', '?')}s "
                  f"output {u.get('output_tokens', '?')} tok/{u.get('output_secs', '?')}s"
                  + (f" numbers not in the articles {res['unsupported_numbers']}" if res["unsupported_numbers"] else "")
                  + (f" unbacked {res['unbacked_cites']}" if res["unbacked_cites"] else "")
                  + (" NOTICE" if res["notice"] else "") + (f" LEAK {res['leaks']}" if res["leaks"] else "")
                  + (f" ERROR {res['errors']}" if res["errors"] else ""), flush=True)
            if not res["pass"]:
                print("     " + res["answer"][:300].replace("\n", " "), flush=True)
    finally:
        stop(proc)
        proc.wait(30)
    return results


def summary(model, results):
    n = len(results)
    secs = [r["secs"] for r in results]
    tot = lambda k: sum(r["usage"].get(k, 0) for r in results)
    return {
        "model": model, "questions": n,
        "passed": sum(r["pass"] for r in results),
        "facts_ok": sum(r["facts_ok"] for r in results),
        "cited_ok": sum(r["cited_ok"] for r in results),
        "notices": sum(r["notice"] for r in results),
        "leaks": sum(bool(r["leaks"]) for r in results),
        "model_lookups": sum(len(r["model_lookups"]) for r in results),
        "answers_with_unsupported_numbers": sum(bool(r["unsupported_numbers"]) for r in results),
        "unbacked_cites": sum(len(r["unbacked_cites"]) for r in results),
        "cites": sum(r["cites"] for r in results),
        "median_secs": statistics.median(secs) if secs else 0,
        "total_secs": sum(secs),
        "prompt_tokens": tot("prompt_tokens"), "prompt_secs": round(tot("prompt_secs")),
        "output_tokens": tot("output_tokens"), "output_secs": round(tot("output_secs")),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", action="append", required=True, help="an installed Ollama model (repeatable)")
    ap.add_argument("--questions", default=str(REPO / "devtools" / "eval_questions.json"))
    ap.add_argument("--only", default="", help="comma-separated question ids (follow-ups bring their first question)")
    ap.add_argument("--zim-dir", default=str(Path.home() / "Wikipedia"))
    ap.add_argument("--port", type=int, default=8795)
    ap.add_argument("--out", default=str(Path(TMP) / f"eval-{time.strftime('%Y%m%d-%H%M%S')}.json"))
    args = ap.parse_args()

    questions = json.loads(Path(args.questions).read_text("utf-8"))["questions"]
    if args.only:
        want = set(args.only.split(","))
        want |= {q["after"] for q in questions if q["id"] in want and q.get("after")}
        questions = [q for q in questions if q["id"] in want]

    report = {"questions": args.questions, "runs": []}
    for model in args.model:
        results = run_model(model, questions, args.zim_dir, args.port)
        report["runs"].append({"summary": summary(model, results), "results": results})
        Path(args.out).write_text(json.dumps(report, indent=1, ensure_ascii=False))

    print("\nmodel                          passed  facts  cited  notices  leaks  model lookups  median s  total s  "
          "prompt tok (s)   output tok (s)")
    for run in report["runs"]:
        s = run["summary"]
        print(f"{s['model']:<30} {s['passed']:>3}/{s['questions']:<3} {s['facts_ok']:>4}  {s['cited_ok']:>5}  "
              f"{s['notices']:>7}  {s['leaks']:>5}  {s['model_lookups']:>13}  {s['median_secs']:>8}  "
              f"{s['total_secs']:>7}  {s['prompt_tokens']:>8} ({s['prompt_secs']})  "
              f"{s['output_tokens']:>8} ({s['output_secs']})")
    print("\nmade-up facts: answers with numbers found in nothing the model was given; citations whose sentence "
          "matches no passage of the cited article")
    for run in report["runs"]:
        s = run["summary"]
        print(f"{s['model']:<30} {s['answers_with_unsupported_numbers']:>3}/{s['questions']} answers, "
              f"{s['unbacked_cites']}/{s['cites']} citations")
    print(f"\nsaved {args.out}")
    return 0 if all(r["summary"]["leaks"] == 0 for r in report["runs"]) else 1


if __name__ == "__main__":
    sys.exit(main())
