"""
Option 2: answering from passages. Training examples that teach the model to answer only from what the lookups
returned, quoting the sentence that states the fact, citing [[Title]], and to look further when the results don't
state it.

Each question from make_questions.py runs through the app's own question loop with "Search for me first" on, exactly
as in the app, but the model's replies are written by this script, which knows the answer and the sentence that
states it:

- the sentence is in what the lookups returned: think by quoting it, then answer with the citation;
- the article that has it is in the search results but wasn't read: think that the results don't state it, then
  call read_article on it;
- otherwise: call search_wikipedia for that article's title, then go on as above.

Every reply is one example (the exact messages the app sent, and the reply). A question whose answer can't be
reached in four steps, or whose finished answer fails the app's own checks (a citation with no passage, a number
found in nothing read), is dropped. Most questions end in one step, since the app's lookups usually find the
article. So a share of questions (--search-first-off, 30% by default) runs with "Search for me first" off, as for a
user who turned it off: the model has to search itself.

    .venv/bin/python devtools/lora/make_passages.py
    .venv/bin/python devtools/lora/make_passages.py --questions devtools/lora/work/test/questions.jsonl \\
        --out devtools/lora/work/test/passages.jsonl

Needs no model: about 1-3 s a question (the app's searches).
"""

import argparse
import random
import sys
import time

from common import WORK, Skip, answer_problems, append_jsonl, contains, done_ids, example, open_wiki, read_jsonl, \
    reply_chunk, run_question, search_first_for, tool_call_text

MODEL = "deepseek-r1:8b"  # only names the student: nothing is sent to Ollama

FOUND = [
    'The question asks: {q}\nThe result from [[{title}]] states: "{quote}"\nThat answers it: {answer}.',
    'Looking through the results for the sentence that answers this, [[{title}]] says: "{quote}"\nSo the answer is '
    '{answer}, exactly as written there.',
    'Which result states this? [[{title}]]: "{quote}"\nThe answer is {answer}. I will keep it as written.',
]
READ = [
    "The question asks: {q}\nNone of the results state this. The search results list [[{title}]], which is the "
    "article about it, so I will read it.",
    "The snippets don't give the answer. [[{title}]] is in the results and should have it: read it.",
]
FIRST = [
    "The question asks: {q}\nNothing has been looked up yet. The article about {title} should have this: search for it.",
    "I need to look this up before answering. Search for {title}.",
]
SEARCH = [
    "The question asks: {q}\nNothing in the results states this, and the article about it isn't among them. I will "
    "search for {title} directly.",
    "These results don't answer the question. Search for the article on {title}.",
]


def cite(sentence, title):
    """The answer sentence with its citation before the final full stop."""
    s = sentence.strip()
    end = s[-1] if s[-1:] in ".!" else ""
    return f"{s[:-1] if end else s} [[{title}]]{end or '.'}"


def script(item, rng):
    """The replies for one question, as a function of the app's session (common.run_question)."""
    q, title, quote, answer = item["question"], item["title"], item["quote"], item["answer"]
    fill = dict(q=q, title=title, quote=quote, answer=answer)

    def for_session(s):
        def reply(messages):
            given = "\n".join(m["content"] for m in messages[1:] if m["role"] == "user")
            searched_for_title = any(x["query"].lower() == title.lower() for x in s.searches)
            listed = any(r["title"] == title for x in s.searches for r in x["results"])
            if contains(given, quote):
                thinking = rng.choice(FOUND).format(**fill)
                yield reply_chunk(f"<think>\n{thinking}\n</think>\n\n{cite(item['answer_sentence'], title)}")
            elif listed and title not in s.read:
                thinking = rng.choice(READ).format(**fill)
                yield reply_chunk(f"<think>\n{thinking}\n</think>\n\n" + tool_call_text("read_article", {"title": title}))
            elif not searched_for_title and title not in s.read:
                thinking = rng.choice(SEARCH if "<tool_response>" in given else FIRST).format(**fill)
                yield reply_chunk(f"<think>\n{thinking}\n</think>\n\n" + tool_call_text("search_wikipedia",
                                                                                          {"query": title}))
            else:
                raise Skip  # read the article and still no quote (a section further down): not worth scripting
        return reply
    return for_session


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--questions", default=str(WORK / "questions.jsonl"))
    ap.add_argument("--out", default=str(WORK / "passages.jsonl"))
    ap.add_argument("--zim-dir")
    ap.add_argument("--search-first-off", type=float, default=0.3,
                    help='share of questions run with "Search for me first" off, so the model must search itself')
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    wiki = open_wiki(args.zim_dir)
    rng = random.Random(args.seed)
    done = done_ids(args.out)
    # the scripted model reads the question's subject from the question: only questions that name it
    items = [x for x in read_jsonl(args.questions) if x["id"] not in done and x.get("style", "named") == "named"]
    kept = dropped = multi = examples = 0
    t0 = time.time()
    for n, item in enumerate(items, 1):
        final, errors, calls, s = run_question(wiki, MODEL, item["question"], reply=script(item, rng),
                                               settings={"max_steps": 4},
                                               search_first=search_first_for(item["id"], args.search_first_off))
        problems = errors or answer_problems(final, item["answer"])
        one_step = len(calls) == 1
        if problems:
            dropped += 1
            append_jsonl(args.out + ".skipped", [{"meta": {"id": item["id"]}, "problems": problems}])
            print(f"{n}/{len(items)} dropped [{item['title']}]: {'; '.join(problems)}", flush=True)
            continue
        kept += 1
        multi += 0 if one_step else len(calls)
        examples += len(calls)
        append_jsonl(args.out, [example(rec, {"id": item["id"], "source": "passages", "step": i,
                                              "steps": len(calls), "title": item["title"]})
                                for i, rec in enumerate(calls)])
        print(f"{n}/{len(items)} {len(calls)} step{'s' if len(calls) > 1 else ''} [{item['title']}]", flush=True)
    print(f"\n{kept} questions kept ({examples} examples, {multi} from questions that looked further), {dropped} "
          f"dropped, in {time.time() - t0:.0f} s", file=sys.stderr)


if __name__ == "__main__":
    main()
