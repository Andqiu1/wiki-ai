"""
Questions with known answers, written from random Wikipedia articles: the input for make_passages.py (option 2)
and make_distill.py (option 3).

For each random article a teacher model (default qwen3.5:9b, through Ollama) gets one paragraph and writes a
question, its short answer, the sentence that states it (copied from the paragraph) and a one-sentence answer.
Code then checks all of it: the quote is really in the paragraph, the answer is really in the quote, the question
doesn't give the answer away, and every number in the answer sentence is in the quote. Most rejected questions fail
one of these. Articles the scoring questions are about are never used, so the scoring stays a fair test.

    .venv/bin/python devtools/lora/make_questions.py --count 500
    .venv/bin/python devtools/lora/make_questions.py --count 20 --out devtools/lora/work/questions-test.jsonl

Appends to the output file, so it can be stopped and run again to add more. About 3-6 s a question on an M-series
Mac with qwen3.5:9b.
"""

import argparse
import random
import re
import sys
import time

from common import WORK, append_jsonl, contains, held_out, norm, numbers, open_wiki, random_article, read_jsonl, \
    teacher_json

SYSTEM = "You write quiz questions from one paragraph of a Wikipedia article. Reply with JSON only."

PROMPT = """Article: {title}

Paragraph:
{paragraph}

Write one question that this paragraph answers.
- The question names its subject (for example "{title}"), so it makes sense on its own to someone who hasn't seen the paragraph and could be looked up.
- The answer is one short fact stated in the paragraph: a name, a date, a number or a place.
- Don't give the answer away in the question.
- "quote": the one sentence of the paragraph that states the answer, copied exactly.
- "answer": the short answer, copied exactly from the quote (at most 8 words).
- "answer_sentence": one plain sentence that answers the question, using only facts in the quote."""

SCHEMA = {"type": "object", "required": ["question", "answer", "quote", "answer_sentence"],
          "properties": {k: {"type": "string"} for k in ("question", "answer", "quote", "answer_sentence")}}


def pick_paragraph(wiki, entry, rng):
    """A paragraph from near the top of the article with a fact in it (a number or a name), not an infobox row."""
    paras = [p for p in wiki.paragraphs(entry.path) if p.links or p.position != 1]  # infobox rows have no links
    good = [p for p in paras[:12] if 150 <= len(p.text) <= 1500 and (re.search(r"\d", p.text) or
                                                                       re.search(r"\s[A-Z][a-z]+", p.text[1:]))]
    if not good:
        return None
    weights = [1 / (1 + i) for i in range(len(good))]  # earlier paragraphs carry the facts people ask about
    return rng.choices(good, weights)[0].text


SMALL = {"the", "and", "for", "from", "with", "of", "in", "on", "at", "by", "to", "a", "an", "list", "season", "series",
         "team", "football", "film", "album", "song", "station", "district", "county", "village", "river", "party"}


def names_subject(question, title):
    """The question names what the article is about: at least half of the title's telling words are in it."""
    words = [w for w in norm(re.sub(r"\(.*?\)", "", title)).split() if w not in SMALL and (len(w) > 2 or w.isdigit())]
    if not words:
        return True
    have = set(norm(question).split())
    return sum(w in have for w in words) * 2 >= len(words)


def check(item, paragraph, title=""):
    """Why a teacher's question can't be used ("" when it can)."""
    q, a, quote, sent = (item.get(k, "").strip() for k in ("question", "answer", "quote", "answer_sentence"))
    if not (q and a and quote and sent):
        return "a field is empty"
    if not q.endswith("?") or not 15 <= len(q) <= 200:
        return "not a question"
    if title and not names_subject(q, title):
        return "question doesn't name its subject"
    if len(a.split()) > 8:
        return "answer too long"
    if not contains(paragraph, quote):
        return "quote isn't in the paragraph"
    if not contains(quote, a):
        return "answer isn't in the quote"
    if contains(q, a):
        return "question gives the answer away"
    if not contains(sent, a) and not (numbers(a) and numbers(a) <= numbers(sent)):
        return "answer sentence doesn't give the answer"
    if not numbers(sent) <= numbers(quote) | numbers(q):
        return "answer sentence has numbers the quote doesn't"
    return ""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--count", type=int, default=100, help="questions to add")
    ap.add_argument("--out", default=str(WORK / "questions.jsonl"))
    ap.add_argument("--teacher", default="qwen3.5:9b")
    ap.add_argument("--zim-dir")
    ap.add_argument("--seed", type=int)
    args = ap.parse_args()

    wiki = open_wiki(args.zim_dir)
    held = held_out()
    rng = random.Random(args.seed)
    try:
        seen = {norm(x["title"]) for x in read_jsonl(args.out)}
    except FileNotFoundError:
        seen = set()
    made = tries = 0
    reasons = {}
    t0 = time.time()
    while made < args.count:
        tries += 1
        entry = random_article(wiki, held)
        if entry is None or norm(entry.title) in seen:
            continue
        paragraph = pick_paragraph(wiki, entry, rng)
        if not paragraph:
            continue
        item = teacher_json(args.teacher, SYSTEM, PROMPT.format(title=entry.title, paragraph=paragraph), SCHEMA)
        why = check(item, paragraph, entry.title) if item else "teacher gave no JSON"
        if why:
            reasons[why] = reasons.get(why, 0) + 1
            continue
        seen.add(norm(entry.title))
        made += 1
        record = {"id": f"q{int(time.time() * 1000)}-{made}", "title": entry.title, "path": entry.path,
                  "paragraph": paragraph, **{k: item[k].strip() for k in SCHEMA["properties"]}}
        append_jsonl(args.out, [record])
        print(f"{made}/{args.count} [{entry.title}] {record['question']} -> {record['answer']}", flush=True)
    print(f"\n{made} questions from {tries} articles in {time.time() - t0:.0f} s; rejected: {reasons or 'none'}",
          file=sys.stderr)


if __name__ == "__main__":
    main()
