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
import multiprocessing
import re
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from wikiai import agent, search  # noqa: E402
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
    return calls, "\n\n".join(texts), sorted(s.read)


_wiki = None


def _init(zim, settings=()):
    global _wiki
    _wiki = Wiki(zim)
    for name, value in settings:
        old = getattr(search, name)
        setattr(search, name, value if isinstance(old, str) else type(old)(value))


def one(job):
    """One question: (line, found, in_top, read_right or None, characters)."""
    item, history = job
    calls, text, read = lookups(_wiki, item["q"], history)
    must = item["must"]
    facts = [any(re.search(p, text, re.I) for p in as_list(f)) for f in must]
    # stricter: in the first three search results alone (what a model sees first, even with no reading)
    first = "\n".join(text.split("\n\n")[0].split("\n")[:3])
    top = all(any(re.search(p, first, re.I) for p in as_list(f)) for f in must)
    right = (item["article"] in read) if item.get("article") else None
    line = (f"{'FOUND' if all(facts) else 'MISS '} {'TOP3' if top else '    '} "
            f"{'' if right is None else 'READ ' if right else 'OTHER'} {item['id']:<17} "
            f"{sum(facts)}/{len(facts)} {len(text):>6} chars  " + " | ".join(c.replace('"', "") for c in calls))
    return line, all(facts), top, right, len(text)


def check(zim, path, show="", workers=1, limit=0, settings=()):
    """Run one question file; returns (found, in_top, read_right, with_article, total, characters, seconds)."""
    questions = json.loads(Path(path).read_text("utf-8"))["questions"]
    by_id = {q["id"]: q for q in questions}
    jobs = []
    for item in questions:
        if (show and item["id"] != show) or item.get("kind") == "can't be answered" or not item.get("must"):
            continue
        jobs.append((item, [{"q": by_id[item["after"]]["q"], "a": ""}] if item.get("after") else []))
    if limit:
        jobs = jobs[:limit]
    t0 = time.time()
    if show:
        _init(zim, settings)
        for item, history in jobs:
            calls, text, _ = lookups(_wiki, item["q"], history)
            print("\n".join(calls), "\n\n", text)
        return 0, 0, 0, 0, 0, 0, 0
    if workers > 1:
        with multiprocessing.get_context("spawn").Pool(workers, _init, (zim, settings)) as pool:
            rows = pool.map(one, jobs, chunksize=4)
    else:
        _init(zim, settings)
        rows = [one(j) for j in jobs]
    for row in rows:
        print(row[0])
    right = [r[3] for r in rows if r[3] is not None]
    return (sum(r[1] for r in rows), sum(r[2] for r in rows), sum(right), len(right), len(rows),
            sum(r[4] for r in rows), time.time() - t0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--zim", default=None, help="a .zim file (default: the newest in ~/Wikipedia)")
    ap.add_argument("--questions", nargs="*", default=[str(REPO / "devtools" / n) for n in QUESTION_FILES],
                    help="question files (default: eval_questions.json and retrieval_questions.json)")
    ap.add_argument("--show", default="", help="a question id: print everything the model would get")
    ap.add_argument("--workers", type=int, default=1, help="questions checked at once (timings are then per worker)")
    ap.add_argument("--set", action="append", default=[], metavar="NAME=VALUE",
                    help="change a constant of wikiai/search.py for this run (EMBED_MODEL=nomic-embed-text)")
    ap.add_argument("--limit", type=int, default=0, help="only the first N questions of each file")
    args = ap.parse_args()
    zim = Path(args.zim) if args.zim else find_newest_zim(Path.home() / "Wikipedia")
    summary = []
    for path in args.questions:
        found, in_top, right, with_article, total, chars, secs = check(zim, path, args.show, args.workers, args.limit,
                                                                     [kv.split("=", 1) for kv in args.set])
        if total:
            summary.append(f"{Path(path).name}: answer in the app's lookups {found}/{total}, in the first three "
                           f"search results {in_top}/{total}" +
                           (f", the app read the answer's article {right}/{with_article}" if with_article else "") +
                           f"; {chars // total:,} characters and {secs * args.workers / total:.1f} s a question")
    if summary:
        print("\n" + "\n".join(summary) + f"\n({zim.name}" + (f"; {', '.join(args.set)}" if args.set else "") + ")")
    return 0


if __name__ == "__main__":
    sys.exit(main())
