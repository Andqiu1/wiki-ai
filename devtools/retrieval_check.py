"""
How often the app's own lookups ("Search for me first") hand the model the answer, without running any model.

For every question in devtools/eval_questions.json (the questions real models are scored on) and
devtools/retrieval_questions.json (a second set, for search only) it runs the app's lookups against the real
Wikipedia, exactly as before a question is answered, and checks whether the facts the answer must contain appear in
what the model would be given. A small model mostly answers from what it is handed, so this is a fast way to see where answers
go wrong, and to compare changes to searching in seconds instead of hours.

    .venv/bin/python devtools/retrieval_check.py                # ~/Wikipedia's newest file
    .venv/bin/python devtools/retrieval_check.py --show smallest  # print what the model gets for one question
"""

import argparse
import json
import re
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from wikiai import agent  # noqa: E402
from wikiai.zimwiki import Wiki, find_newest_zim  # noqa: E402


QUESTION_FILES = ("eval_questions.json", "retrieval_questions.json")


def as_list(x):
    return x if isinstance(x, list) else [x]


def lookups(wiki, question, history):
    s = agent.Session(wiki, {"num_ctx": 16384, "max_steps": 6}, "qwen3.5:9b", "native", question, history, None, True)
    calls, texts = [], []
    for name, args, reason, is_page in s._auto_lookups():
        result, items = s.run_tool_once(name, args)
        s.rounds.append({"content": "", "calls": [{"id": "x", "name": name, "args": args, "result": result,
                                                    "page": is_page}]})
        calls.append(f"{name} {json.dumps(args, ensure_ascii=False)}")
        texts.append(result)
    return calls, "\n\n".join(texts)


def check(wiki, path, show=""):
    """Run one question file; returns (found, in_top, total, characters, seconds)."""
    questions = json.loads(Path(path).read_text("utf-8"))["questions"]
    by_id = {q["id"]: q for q in questions}
    found = total = chars = in_top = 0
    t0 = time.time()
    for item in questions:
        must = item.get("must") or []
        if (show and item["id"] != show) or item.get("kind") == "can't be answered" or not must:
            continue
        history = [{"q": by_id[item["after"]]["q"], "a": ""}] if item.get("after") else []
        calls, text = lookups(wiki, item["q"], history)
        if show:
            print("\n".join(calls), "\n\n", text)
            continue
        facts = [any(re.search(p, text, re.I) for p in as_list(f)) for f in must]
        # stricter: in the first three search results alone (what a model sees first, even with no reading)
        first = "\n".join(text.split("\n\n")[0].split("\n")[:3])
        top = all(any(re.search(p, first, re.I) for p in as_list(f)) for f in must)
        found += all(facts)
        in_top += top
        total += 1
        chars += len(text)
        print(f"{'FOUND' if all(facts) else 'MISS '} {'TOP3' if top else '    '} {item['id']:<17} "
              f"{sum(facts)}/{len(facts)} {len(text):>6} chars  " + " | ".join(c.replace('"', "") for c in calls))
    return found, in_top, total, chars, time.time() - t0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--zim", default=None, help="a .zim file (default: the newest in ~/Wikipedia)")
    ap.add_argument("--questions", nargs="*", default=[str(REPO / "devtools" / n) for n in QUESTION_FILES],
                    help="question files (default: eval_questions.json and retrieval_questions.json)")
    ap.add_argument("--show", default="", help="a question id: print everything the model would get")
    args = ap.parse_args()
    zim = Path(args.zim) if args.zim else find_newest_zim(Path.home() / "Wikipedia")
    wiki = Wiki(zim)
    summary = []
    for path in args.questions:
        found, in_top, total, chars, secs = check(wiki, path, args.show)
        if total:
            summary.append(f"{Path(path).name}: answer in the app's lookups {found}/{total}, in the first three "
                           f"search results {in_top}/{total}; {chars // total:,} characters and {secs / total:.1f} s "
                           f"a question")
    if summary:
        print("\n" + "\n".join(summary) + f"\n({zim.name})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
