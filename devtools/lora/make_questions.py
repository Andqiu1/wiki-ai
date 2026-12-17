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

Three kinds of question (--styles sets the shares; each article gets one):
- named (half): the question names its subject, the easy case;
- indirect (a quarter): the question describes its subject without naming it ("Which 2024 Kannada film stars
  Sudeep as a police officer?"), so the subject has to be found from what is said about it;
- follow-up (a quarter): a first question names the subject and a second one, about another fact, says "he", "it"...
  Only the second is answered and trained on, with the first (and its one-sentence answer) as the conversation so
  far, the way the app sends a follow-up.
Questions Wikipedia can't answer are left out: there's no reliable check that an answer really isn't there.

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

PROMPT_INDIRECT = """Article: {title}

Paragraph:
{paragraph}

Write one question that this paragraph answers, WITHOUT naming the article's subject.
- Describe the subject by what the paragraph says about it instead (what kind of thing it is, where, when, who was involved), so that exactly one thing fits the description and it could be looked up.
- Do not use any word of "{title}" in the question.
- The answer is one short fact stated in the paragraph (a name, a date, a number or a place), or the subject's own name.
- Don't give the answer away in the question.
- "quote": the one sentence of the paragraph that the question is built on, copied exactly.
- "answer": the short answer (at most 8 words); copied exactly from the quote unless it is the subject's name.
- "answer_sentence": one plain sentence that answers the question, using only facts in the paragraph."""

PROMPT_FOLLOW_UP = """Article: {title}

Paragraph:
{paragraph}

Write two questions about two DIFFERENT facts in this paragraph. Both name the subject (for example "{title}").
- "first_question" and "first_answer_sentence": the first question, and one plain sentence answering it using only facts in the paragraph.
- "question": the second question. Its answer is one short fact stated in the paragraph: a name, a date, a number or a place. Don't give it away.
- "quote": the one sentence of the paragraph that states the second question's answer, copied exactly.
- "answer": the second question's short answer, copied exactly from the quote (at most 8 words).
- "answer_sentence": one plain sentence that answers the second question, using only facts in the quote."""

# The second step of a follow-up: Qwen keeps the name when asked for a pronoun in one go, but does this small rewrite.
PROMPT_PRONOUN = """Rewrite this question so that it refers to {subject} only with a pronoun, as a follow-up question in a conversation that is already about {subject}. Change nothing else.
- If {subject} is a person, use he/him/his or she/her as the paragraph does.
- Otherwise (a place, a thing, a work, an organisation, an animal...) use it/its, or they/their for a group.

Paragraph it comes from: {paragraph}

Question: {question}"""
PRONOUN_SCHEMA = {"type": "object", "required": ["question"], "properties": {"question": {"type": "string"}}}

STYLES = {"named": PROMPT, "indirect": PROMPT_INDIRECT, "follow-up": PROMPT_FOLLOW_UP}
PRONOUN_RE = re.compile(r"\b(?:he|she|it|its|they|their|them|his|her|him|there)\b", re.I)

SCHEMA = {"type": "object", "required": ["question", "answer", "quote", "answer_sentence"],
          "properties": {k: {"type": "string"} for k in ("question", "answer", "quote", "answer_sentence")}}
SCHEMA_FOLLOW_UP = {"type": "object", "required": SCHEMA["required"] + ["first_question", "first_answer_sentence"],
                    "properties": {k: {"type": "string"} for k in SCHEMA["required"] + ["first_question",
                                                                                         "first_answer_sentence"]}}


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


def check(item, paragraph, title="", style="named"):
    """Why a teacher's question can't be used ("" when it can)."""
    q, a, quote, sent = (item.get(k, "").strip() for k in ("question", "answer", "quote", "answer_sentence"))
    if not (q and a and quote and sent):
        return "a field is empty"
    if not q.endswith("?") or not 15 <= len(q) <= 200:
        return "not a question"
    subject = re.sub(r"\s*\(.*?\)", "", title)
    is_subject = bool(title) and (contains(a, subject) or contains(subject, a))  # "Which film...?" -> its title
    if style == "named" and title and not names_subject(q, title):
        return "question doesn't name its subject"
    if style in ("indirect", "follow-up") and title and names_subject(q, title):
        return "question names its subject"
    if style == "indirect" and re.search(r"\b(?:this|these)\s+\w+", q, re.I):
        return "question points at something it doesn't describe"
    if style == "follow-up":
        first, first_sent = item.get("first_question", "").strip(), item.get("first_answer_sentence", "").strip()
        if not first.endswith("?") or not first_sent:
            return "no first question"
        if title and not names_subject(first, title):
            return "first question doesn't name its subject"
        if not PRONOUN_RE.search(q):
            return "follow-up doesn't refer back"
        if is_subject:
            return "follow-up asks for the subject's own name"
        if not numbers(first_sent) <= numbers(paragraph) | numbers(first):
            return "first answer has numbers the paragraph doesn't"
    if len(a.split()) > 8:
        return "answer too long"
    if not contains(paragraph, quote):
        return "quote isn't in the paragraph"
    if not contains(quote, a) and not (style == "indirect" and is_subject):
        return "answer isn't in the quote"
    if contains(q, a):
        return "question gives the answer away"
    if not contains(sent, a) and not (numbers(a) and numbers(a) <= numbers(sent)):
        return "answer sentence doesn't give the answer"
    if not numbers(sent) <= numbers(paragraph if style == "indirect" else quote) | numbers(q):
        return "answer sentence has numbers the quote doesn't"
    return ""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--count", type=int, default=100, help="questions to add")
    ap.add_argument("--out", default=str(WORK / "questions.jsonl"))
    ap.add_argument("--teacher", default="qwen3.5:9b")
    ap.add_argument("--zim-dir")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--styles", default="named=2,indirect=1,follow-up=1",
                    help="kinds of question and their shares (named, indirect, follow-up)")
    args = ap.parse_args()

    wiki = open_wiki(args.zim_dir)
    held = held_out()
    rng = random.Random(args.seed)
    try:
        seen = {norm(x["title"]) for x in read_jsonl(args.out)}
    except FileNotFoundError:
        seen = set()
    shares = {k: float(v) for k, v in (x.split("=") for x in args.styles.split(","))}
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
        style = rng.choices(list(shares), list(shares.values()))[0]
        item = teacher_json(args.teacher, SYSTEM, STYLES[style].format(title=entry.title, paragraph=paragraph),
                            SCHEMA_FOLLOW_UP if style == "follow-up" else SCHEMA)
        if item and style == "follow-up" and item.get("question"):
            named = item["question"]
            item["question"] = (teacher_json(args.teacher, "Reply with JSON only.", PROMPT_PRONOUN.format(
                subject=re.sub(r"\s*\(.*?\)", "", entry.title), question=named, paragraph=paragraph[:600]),
                PRONOUN_SCHEMA) or {}).get(
                "question", named)
        why = check(item, paragraph, entry.title, style) if item else "teacher gave no JSON"
        if why:
            reasons[f"{style}: {why}"] = reasons.get(f"{style}: {why}", 0) + 1
            continue
        seen.add(norm(entry.title))
        made += 1
        record = {"id": f"q{int(time.time() * 1000)}-{made}", "title": entry.title, "path": entry.path,
                  "paragraph": paragraph, "style": style, **{k: item[k].strip() for k in SCHEMA["properties"]}}
        if style == "follow-up":
            record["history"] = [{"q": item["first_question"].strip(), "a": item["first_answer_sentence"].strip()}]
        append_jsonl(args.out, [record])
        print(f"{made}/{args.count} [{entry.title}] ({style}) " +
              (f"{record['history'][0]['q']} / " if style == "follow-up" else "") +
              f"{record['question']} -> {record['answer']}", flush=True)
    print(f"\n{made} questions from {tries} articles in {time.time() - t0:.0f} s; rejected: {reasons or 'none'}",
          file=sys.stderr)


if __name__ == "__main__":
    main()
