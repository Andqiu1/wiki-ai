"""
Option 3: copying a better model. Runs every question from make_questions.py through the app's own question loop
with a teacher model (default qwen3.5:9b, the best model in the app's scoring), records each request the app sent and
each reply the teacher wrote, and keeps a question only if its finished answer passes the app's own checks:

- it contains the known answer;
- every [[citation]] has a matching passage in what was read (the check behind the dashed underline);
- no number in it is missing from everything it read;
- no notice instead of an answer, no leaked tags.

Every useful reply of a kept question becomes an example: each tool call, and the final answer. Replies that were
empty or only thinking (which the app answered with a "continue" note) are left out, so the student learns the
good moves only. Thinking is kept as DeepSeek-R1 writes it (<think>...</think> before the reply).

The examples are in prompted mode (tools described in the system message, calls written as <tool_call> text), the
mode the app uses for stock DeepSeek-R1, so they match what the student sees in the app. The teacher itself runs in
native mode, since Ollama fails on Qwen 3.5's <tool_call> text ("EOF"); each step is recorded as the app would have
sent it in prompted mode (common.prompted_view), from the same lookups and results. A share of questions
(--search-first-off, 30% by default) runs with "Search for me first" off, so there are examples of the teacher
searching and reading by itself, not only answering from the app's lookups.

    .venv/bin/python devtools/lora/make_distill.py
    .venv/bin/python devtools/lora/make_distill.py --teacher qwen3.5:9b --limit 50

With --student (run_all.sh passes the original DeepSeek-R1), the student answers first, in the app's prompted mode
as it would for a user, and its own replies are kept when its answer passes the same checks; the teacher answers only
the questions the student gets wrong. Training a model on its own corrected answers keeps its style of thinking and
makes it forget less of what it knew (self-distillation); the teacher's answers teach what it couldn't do. Each
example's meta says which model wrote it ("source": "self" or "distill").

Slow: about a minute a question with qwen3.5:9b on an M-series Mac (1,000 questions: most of a day). Appends to the
output and skips questions already done, so it can be stopped and started again. Keep the Mac plugged in and awake.
"""

import argparse
import sys
import time

from common import WORK, answer_problems, append_jsonl, done_ids, example, open_wiki, read_jsonl, run_question, \
    search_first_for


def useful(rec):
    """A reply worth learning from: it made a tool call or wrote an answer (not empty, not only thinking)."""
    content = rec["content"]
    if "</think>" in content:
        content = content.rpartition("</think>")[2]
    return bool(content.strip() or rec.get("tool_calls"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--questions", default=str(WORK / "questions.jsonl"))
    ap.add_argument("--out", default=str(WORK / "distill.jsonl"))
    ap.add_argument("--teacher", default="qwen3.5:9b")
    ap.add_argument("--student", help="a model to try first (self-distillation): its passing answers are kept")
    ap.add_argument("--zim-dir")
    ap.add_argument("--limit", type=int, help="stop after this many questions")
    ap.add_argument("--minutes", type=float, help="stop starting new questions after this many minutes")
    ap.add_argument("--teacher-mode", default="native", choices=("native", "prompted"),
                    help="how the teacher makes tool calls (Ollama can't run Qwen 3.5 in prompted mode)")
    ap.add_argument("--search-first-off", type=float, default=0.3,
                    help='share of questions run with "Search for me first" off, so the teacher searches itself')
    args = ap.parse_args()

    wiki = open_wiki(args.zim_dir)
    done = done_ids(args.out)
    items = [x for x in read_jsonl(args.questions) if x["id"] not in done][:args.limit]
    kept = dropped = examples = 0
    t0 = time.time()
    for n, item in enumerate(items, 1):
        if args.minutes and time.time() - t0 > args.minutes * 60:
            print(f"time limit reached after {n - 1} questions", flush=True)
            break
        t = time.time()
        first = search_first_for(item["id"], args.search_first_off)
        source, model, problems, good, s, final = "distill", args.teacher, ["not run"], [], None, None
        if args.student:
            final, errors, calls, s = run_question(wiki, args.student, item["question"], search_first=first,
                                                   mode="prompted", history=item.get("history", []))
            problems = errors or answer_problems(final, item["answer"])
            good = [rec for rec in calls if useful(rec)]
            if not problems and good:
                source, model = "self", args.student
            else:
                student_problems = problems or ["no usable replies"]
        if source != "self":
            final, errors, calls, s = run_question(wiki, args.teacher, item["question"], search_first=first,
                                                   mode=args.teacher_mode, history=item.get("history", []))
            if errors:  # Ollama now and then fails to parse a Qwen reply ("EOF"): one more try
                final, errors, calls, s = run_question(wiki, args.teacher, item["question"], search_first=first,
                                                       mode=args.teacher_mode, history=item.get("history", []))
            problems = errors or answer_problems(final, item["answer"])
            good = [rec for rec in calls if useful(rec)]
            if not problems and not good:
                problems = ["no usable replies"]
            if args.student:
                problems = problems and [f"{args.student}: {'; '.join(student_problems)}"] + problems
        secs = time.time() - t
        if problems:
            dropped += 1
            append_jsonl(args.out + ".skipped", [{"meta": {"id": item["id"]}, "problems": problems,
                                                  "answer": (final or {}).get("text", "")}])
            print(f"{n}/{len(items)} dropped in {secs:.0f} s [{item['title']}]: {'; '.join(problems)}", flush=True)
            continue
        kept += 1
        examples += len(good)
        append_jsonl(args.out, [example(rec, {"id": item["id"], "source": source, "step": i, "steps": len(good),
                                              "title": item["title"], "teacher": model})
                                for i, rec in enumerate(good)])
        print(f"{n}/{len(items)} kept ({'own answer' if source == 'self' else model}) in {secs:.0f} s, {len(good)} example{'s' if len(good) > 1 else ''}, "
              f"{s.tool_calls} call{'s' if s.tool_calls != 1 else ''} of its own [{item['title']}]", flush=True)
    print(f"\n{kept} questions kept ({examples} examples), {dropped} dropped, in {time.time() - t0:.0f} s",
          file=sys.stderr)


if __name__ == "__main__":
    main()
