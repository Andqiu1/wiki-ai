"""
Shared pieces of the LoRA data tools: opening Wikipedia, asking a teacher model for JSON, picking articles, and
recording exactly what the app sends to the model and what comes back.

Every training example is one model reply: the messages the app sent (its system message, the question with its
note, the app's own lookups, earlier tool calls and results) and the reply as the target. The messages come from
the app's own question loop (agent.Session in prompted mode, the mode the app uses for stock DeepSeek-R1), so the
model is trained on exactly the prompts it will see in the app.
"""

import copy
import hashlib
import json
import re
import sys
from pathlib import Path

import requests

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from wikiai import agent, ollama, prompts  # noqa: E402
from wikiai.zimwiki import Wiki, find_newest_zim  # noqa: E402

HERE = Path(__file__).resolve().parent
WORK = HERE / "work"  # generated data, models and adapters (not committed)

# The app's defaults, so prompts match what a user with default settings gets.
SETTINGS = {"num_ctx": 16384, "max_steps": 6, "app_reads": 2}

SKIP_TITLE_RE = re.compile(r"^(List|Lists|Index|Outline|Timeline|Glossary|Bibliography) of |\(disambiguation\)$|"
                           r"^\d{1,4}( (BC|AD))?$|^(January|February|March|April|May|June|July|August|September|"
                           r"October|November|December) \d{1,2}$")


def open_wiki(zim_dir=None):
    folder = Path(zim_dir).expanduser() if zim_dir else Path.home() / "Wikipedia"
    path = find_newest_zim(folder)
    if not path:
        sys.exit(f"No Wikipedia (.zim) file in {folder}. Pass --zim-dir.")
    return Wiki(path)


def norm(text):
    """Lowercase letters and digits only, single spaces: for checking that one text contains another."""
    return " ".join(re.sub(r"[^\w]+", " ", (text or "").lower()).split())


def contains(haystack, needle):
    return bool(norm(needle)) and norm(needle) in norm(haystack)


def numbers(text):
    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text or "")}


def held_out():
    """Titles and question words of the scoring questions, so generated data never trains on the test."""
    titles, texts = set(), []
    for name in ("eval_questions.json", "retrieval_questions.json", "retrieval_heldout.json"):
        p = REPO / "devtools" / name
        if not p.exists():
            continue
        for q in json.loads(p.read_text("utf-8"))["questions"]:
            texts.append(norm(q["q"]))
            titles.update(norm(t) for t in q.get("cite") or [])
    return titles, texts


def is_held_out(title, held):
    titles, texts = held
    t = norm(title)
    return t in titles or any(f" {t} " in f" {q} " for q in texts)


def random_article(wiki, held, min_paragraphs=6, tries=200):
    """A random real article (not a list, date, disambiguation page or one the scoring questions are about)."""
    main = wiki.main_entry()
    for _ in range(tries):
        e = wiki.resolve(wiki.zim.get_random_entry())
        try:
            if e.get_item().mimetype != "text/html":
                continue
        except Exception:
            continue
        if (main is not None and e.path == main.path) or SKIP_TITLE_RE.search(e.title) or is_held_out(e.title, held):
            continue
        if wiki.is_disambiguation(e.path) or len(wiki.paragraphs(e.path)) < min_paragraphs:
            continue
        return e
    return None


def teacher_json(model, system, user, schema, host=None, temperature=0.7):
    """Ask a model (through Ollama) for one JSON object matching `schema`; None if it fails."""
    host = host or ollama.HOST
    payload = {"model": model, "stream": False, "think": False, "format": schema, "keep_alive": "10m",
               "options": {"temperature": temperature, "num_ctx": 8192},
               "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    try:
        r = requests.post(f"{host}/api/chat", json=payload, timeout=(10, 600))
        if r.status_code != 200 and "think" in r.text.lower():
            payload.pop("think")
            r = requests.post(f"{host}/api/chat", json=payload, timeout=(10, 600))
        r.raise_for_status()
        out = json.loads(r.json()["message"]["content"])
        return out if isinstance(out, dict) else None
    except (requests.RequestException, ValueError, KeyError) as e:
        print(f"  teacher failed: {e}", file=sys.stderr)
        return None


def reply_chunk(content, thinking=""):
    """One streamed chunk in the shape ollama.chat_stream yields, for a scripted reply."""
    return {"thinking": thinking, "content": content, "tool_calls": [], "done": True, "done_reason": "stop",
            "usage": {}}


def tool_call_text(name, args):
    """A tool call written the way the app's prompted mode asks for it (prompts.PROMPTED_TOOLS)."""
    return "<tool_call>\n" + json.dumps({"name": name, "arguments": args}, ensure_ascii=False) + "\n</tool_call>"


class Recorder:
    """
    Stands in for ollama.chat_stream while a question runs: records every request the app sends with the reply it
    got. `reply` (messages -> chunks) scripts the replies; without it the real model answers. `view` gives the
    messages to record instead of the ones sent (see prompted_view).
    """

    def __init__(self, reply=None, view=None):
        self.reply = reply
        self.view = view
        self.calls = []

    def __enter__(self):
        self._real = ollama.chat_stream
        ollama.chat_stream = self._stream
        return self

    def __exit__(self, *exc):
        ollama.chat_stream = self._real

    def _stream(self, model, messages, tools=None, num_ctx=16384, temperature=0.6):
        rec = {"messages": self.view() if self.view else copy.deepcopy(messages), "thinking": "", "content": "",
               "tool_calls": []}
        self.calls.append(rec)
        chunks = self.reply(messages) if self.reply else self._real(model, messages, tools, num_ctx, temperature)
        for chunk in chunks:
            rec["thinking"] += chunk.get("thinking") or ""
            rec["content"] += chunk.get("content") or ""
            for tc in chunk.get("tool_calls") or []:
                fn = tc.get("function") or {}
                name, args = agent.normalize_call(fn.get("name", ""), agent._args(fn.get("arguments")))
                rec["tool_calls"].append((name, args))
            yield chunk  # the app may stop reading here (a complete tool call): rec already holds what it got


def prompted_view(s):
    """
    The messages the app would send at this moment in prompted mode (the mode it uses for stock DeepSeek-R1),
    whatever mode the session runs in. Ollama can't run Qwen 3.5 in prompted mode (it fails with "EOF" on any
    <tool_call> text), so a Qwen teacher runs native and its steps are recorded as DeepSeek would see them.
    """
    def view():
        mode = s.mode
        s.mode = "prompted"
        try:
            return copy.deepcopy(s.messages())
        finally:
            s.mode = mode
    return view


def run_question(wiki, model, question, reply=None, settings=None, search_first=True, mode="prompted", history=()):
    """
    Run one question through the app's own loop ("Search for me first" on unless told), recording every step as
    prompted-mode messages. `history`: earlier turns of the conversation, [{"q": ..., "a": ...}].
    """
    s = agent.Session(wiki, dict(SETTINGS, **(settings or {})), model, mode, question, list(history), None,
                      search_first)
    events, errors = [], []
    with Recorder(reply(s) if reply else None, view=prompted_view(s)) as rec:
        try:
            for line in s.run():
                events.append(json.loads(line))
        except Skip:
            errors.append("skipped by the script")
        except Exception as e:  # the server shows these as an error in the chat
            errors.append(f"{type(e).__name__}: {e}")
    final = next((e for e in events if e.get("t") == "final"), None)
    return final, errors, rec.calls, s


class Skip(Exception):
    """A scripted reply has no good move left: drop this question."""


# The app's notices that replace or follow an answer (their opening words, before any {placeholder})
NOTICES = tuple(n.split("{")[0].strip()[:40] for n in (
    prompts.CUT_OFF_NOTE, prompts.RAN_ON_NOTE, prompts.NO_ANSWER_CUT_OFF, prompts.NO_ANSWER_RAN_ON,
    prompts.NO_ANSWER_OUT_OF_LOOKUPS, prompts.NO_ANSWER, prompts.NO_ANSWER_WITH_RESULTS))


def answer_problems(final, short_answer=""):
    """Why an answer isn't good enough to train on (empty list: keep it). Uses the app's own checks."""
    if not final:
        return ["no answer"]
    text = final.get("text") or ""
    out = []
    if not text.strip() or any(n in text for n in NOTICES):
        out.append("a notice instead of an answer")
    if any(x in text for x in ("<think>", "</think>", "<tool_call>", "</tool_call>", "<｜tool")):
        out.append("leaked tags")
    if short_answer and not contains(text, short_answer) and not contains(text, short_answer.split(",")[0]) and \
            not (numbers(short_answer) and numbers(short_answer) <= numbers(text)):
        out.append(f"doesn't contain the answer {short_answer!r}")
    if final.get("unsupported_numbers"):
        out.append(f"numbers found in nothing it read: {final['unsupported_numbers']}")
    if any(passage is None for _, passage in final.get("sources") or []):
        out.append("a citation with no matching passage")
    if not final.get("cited"):
        out.append("no citation")
    return out


def target(rec):
    """
    A recorded reply as DeepSeek-R1 writes it in prompted mode: thinking inside <think></think>, then the reply, with
    tool calls as <tool_call> text. Qwen's thinking comes in Ollama's separate field and its calls as native tool
    calls; a scripted reply already has the tags.
    """
    thinking, content = rec["thinking"].strip(), rec["content"].strip()
    if rec.get("tool_calls"):  # written the way the app sends earlier calls back in prompted mode
        content = (content + "\n" if content else "") + "".join(tool_call_text(n, a) for n, a in rec["tool_calls"][:3])
    if "</think>" in content:
        head, _, tail = content.rpartition("</think>")
        thinking = (thinking + "\n" + head.replace("<think>", "")).strip()
        content = tail.strip()
    if not rec.get("tool_calls") and "<tool_call>" not in content:
        # DeepSeek's own replies often write a call loosely (JSON under a heading, its own call tokens): train on the
        # call the app understood, written cleanly, so the student learns the format the app asks for
        calls = [agent.normalize_call(c.get("name", ""), agent._args(c.get("arguments")))
                 for c in agent.parse_text_tool_calls(content)]
        calls = [(n, a) for n, a in calls if n in ("search_wikipedia", "read_article")]
        if calls:
            content = tool_call_text(*calls[0])
    end = content.find("</tool_call>")
    if end >= 0:  # the app runs the first complete call and drops anything after it
        content = content[:end + len("</tool_call>")]
    return f"<think>\n{thinking}\n</think>\n\n{content}"


def example(rec, meta):
    return {"messages": rec["messages"] + [{"role": "assistant", "content": target(rec)}], "meta": meta}


def done_ids(path):
    """Question ids already in an output file (or its log of skipped ones), so a long run can be resumed."""
    ids = set()
    for p in (Path(path), Path(str(path) + ".skipped")):
        if p.exists():
            for line in p.read_text("utf-8").splitlines():
                try:
                    ids.add(json.loads(line)["meta"]["id"])
                except (ValueError, KeyError, TypeError):
                    pass
    return ids


def append_jsonl(path, items):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for item in items:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")


def search_first_for(item_id, share_off):
    """Whether "Search for me first" is on for this question: off for about `share_off` of them, the same every run."""
    return int(hashlib.sha1(item_id.encode()).hexdigest(), 16) % 1000 >= share_off * 1000


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text("utf-8").splitlines() if line.strip()]
