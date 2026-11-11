"""The question-answering loop: DeepSeek calls Wikipedia tools, the app runs them, repeat, answer."""

import datetime as dt
import json
import re
import time

from wikiai import ollama, prompts

TOOLS = [
    {"type": "function", "function": {
        "name": "search_wikipedia",
        "description": prompts.SEARCH_TOOL_DESCRIPTION,
        "parameters": {"type": "object", "required": ["query"], "properties": {
            "query": {"type": "string", "description": prompts.SEARCH_QUERY_DESCRIPTION}}}}},
    {"type": "function", "function": {
        "name": "read_article",
        "description": prompts.READ_TOOL_DESCRIPTION,
        "parameters": {"type": "object", "required": ["title"], "properties": {
            "title": {"type": "string", "description": prompts.READ_TITLE_DESCRIPTION},
            "section": {"type": "string", "description": prompts.READ_SECTION_DESCRIPTION}}}}},
]

FINAL_ONLY = prompts.FINAL_ONLY

STOPWORDS = set("""a an and are as at be been being but by can could did do does doing for from had has have how i
if in into is it its me my of on or our than that the their them then there these they this those to us was we were
what when where which who whom whose why will with would you your about tell explain describe give list please
much many any some
search searches searching find look lookup up summarize summarise summary summaries explain describe show give
raw text full article articles page pages wikipedia wiki info information detail details more also quick brief
briefly short write make get read reading this that it its them those these one ones me please thanks thank""".split())

TOOLCALL_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)
TOOLCALL_OPEN_RE = re.compile(r"<tool_call>\s*(\{.*\})\s*$", re.S)
DS_CALL_RE = re.compile(
    r"<｜tool▁call▁begin｜>\s*(?:function\s*<｜tool▁sep｜>)?\s*([\w.\-]+)\s*(?:<｜tool▁sep｜>)?\s*"
    r"(?:```(?:json)?)?\s*(\{.*?\})\s*(?:```)?\s*<｜tool▁call▁end｜>", re.S)
STRIP_RE = re.compile(r"<tool_call>.*?(</tool_call>|$)|<｜tool▁calls?▁begin｜>.*?(<｜tool▁calls▁end｜>|$)|"
                      r"</?tool_response>", re.S)


def keywords(text, limit=6):
    words = re.findall(r"[\w'\-]+", text.lower())
    kept = [w.strip("'-") for w in words if w not in STOPWORDS and len(w) > 1]
    return list(dict.fromkeys(w for w in kept if w))[:limit]


def _args(raw):
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def parse_text_tool_calls(content):
    """Tool calls written as text (prompted mode, or if Ollama didn't parse them)."""
    calls = []
    for m in TOOLCALL_RE.finditer(content):
        try:
            obj = json.loads(m.group(1))
            calls.append({"name": obj.get("name", ""), "arguments": _args(obj.get("arguments", obj.get("parameters")))})
        except ValueError:
            pass
    if not calls:
        m = TOOLCALL_OPEN_RE.search(content)
        if m:
            try:
                obj = json.loads(m.group(1))
                calls.append({"name": obj.get("name", ""), "arguments": _args(obj.get("arguments"))})
            except ValueError:
                pass
    for m in DS_CALL_RE.finditer(content):
        calls.append({"name": m.group(1), "arguments": _args(m.group(2))})
    return [c for c in calls if c["name"]]


THINK_TAG_RE = re.compile(r"</?think>")


def split_think(raw, assume_open=False):
    """
    Separate a model's reasoning from its answer when both arrive in the normal content.

    Returns (thinking, answer, still_thinking). Some setups (e.g. Ollama running DeepSeek's own chat
    template) start the model inside its reasoning without an opening <think> tag and never separate
    it, so for reasoning models everything before the LAST </think> is treated as thinking.
    """
    if "</think>" in raw:
        before, after = raw.rsplit("</think>", 1)
        return THINK_TAG_RE.sub("", before).strip(), THINK_TAG_RE.sub("", after), False
    s = raw.lstrip()
    if s.startswith("<think>"):
        return THINK_TAG_RE.sub("", s).strip(), "", True
    if s and ("<think>".startswith(s) or "</think>".startswith(s)):
        return "", "", True  # a tag is still arriving
    if assume_open and s:
        return raw.strip(), "", True
    return "", THINK_TAG_RE.sub("", raw), False


def might_be_tool_text(content):
    s = content.lstrip()
    if "<tool_call" in content or "<｜tool" in content:
        return True
    return bool(s) and any(t.startswith(s) for t in ("<tool_call>", "<｜tool▁calls▁begin｜>"))


class Session:
    """One question: runs the tool loop and yields UI events."""

    def __init__(self, wiki, settings, model, mode, question, history, page_path, auto_lookup=True):
        self.wiki = wiki
        self.model = model
        self.mode = mode  # "native" or "prompted"
        self.num_ctx = int(settings.get("num_ctx", 16384))
        self.max_steps = int(settings.get("max_steps", 6))
        self.question = question
        self.history = history or []
        self.page_path = page_path
        self.auto_lookup = auto_lookup
        self.reasoning = ollama.is_reasoning_model(model)
        self.searches = []  # [{"query", "used_query", "results": [{"title","path"}]}]
        self.read = {}      # title -> path
        self.tool_calls = 0

    # -- tools --------------------------------------------------------------
    def search(self, query):
        query = (query or "").strip()[:200]
        tried = [query]
        hits = self.wiki.lookup_for_model(query) if query else []
        used = query
        if not hits:
            # libzim needs every word to match, so loosen the query step by step
            kw = keywords(query)
            candidates = [" ".join(kw[:n]) for n in range(len(kw), 1, -1)]
            candidates += sorted(kw, key=len, reverse=True)[:4]
            for q2 in candidates:
                if not q2 or q2 in tried:
                    continue
                tried.append(q2)
                hits = self.wiki.lookup_for_model(q2)
                if hits:
                    used = q2
                    break
        items = [{"title": h["title"], "path": h["path"]} for h in hits]
        self.searches.append({"query": query, "used_query": used, "results": items})
        if not hits:
            return f'No articles matched "{query}". Try other keywords.', items
        lines = [f"{i}. {h['title']}: {h['snippet']}" for i, h in enumerate(hits, 1)]
        head = "" if used == query else f'No exact matches for "{query}". Results for "{used}":\n'
        return head + "\n".join(lines), items

    def read_article(self, title, section=""):
        title = (title or "").strip()
        if "#" in title and not section:
            title, _, section = title.partition("#")
        text, entry = self.wiki.read_for_model(title, section or "")
        items = []
        if entry is not None:
            self.read[entry.title] = entry.path
            items = [{"title": entry.title, "path": entry.path}]
        return text, items

    def run_tool(self, name, args):
        if name == "search_wikipedia":
            return self.search(args.get("query") or args.get("q") or args.get("keywords") or "")
        if name == "read_article":
            return self.read_article(args.get("title") or args.get("name") or args.get("article") or "",
                                     args.get("section") or "")
        return f"Unknown tool {name}. Available tools: search_wikipedia, read_article.", []

    # -- messages -------------------------------------------------------------
    def build_messages(self):
        """System message describing the app and tools, past turns, then the question with a reminder appended."""
        w = self.wiki
        system = prompts.SYSTEM.format(title=w.title, date=w.date, articles=f"{w.zim.article_count:,}",
                                       today=dt.date.today().strftime("%B %d, %Y").replace(" 0", " "),
                                       max_steps=self.max_steps)
        if self.mode == "prompted":
            system += prompts.PROMPTED_TOOLS.format(tools="\n".join(json.dumps(t) for t in TOOLS))
        msgs = [{"role": "system", "content": system}]
        for h in self.history[-4:]:
            if h.get("q") and h.get("a"):
                msgs += [{"role": "user", "content": h["q"]}, {"role": "assistant", "content": h["a"]}]
        question = self.question
        if self.page_path:
            e = w.entry(self.page_path)
            if e is not None:
                question += prompts.PAGE_NOTE.format(page=w.resolve(e).title)
        question += prompts.QUESTION_NOTE.format(date=w.date)
        msgs.append({"role": "user", "content": question})
        return msgs

    def trim(self, messages):
        budget = int((self.num_ctx - 4000) * 3.5)
        total = sum(len(m.get("content") or "") for m in messages)
        for m in messages:
            if total <= budget:
                break
            if m["role"] == "tool" and len(m["content"]) > 900:
                total -= len(m["content"]) - 800
                m["content"] = m["content"][:800] + "\n[older result shortened to save space]"
        return messages

    # -- main loop ------------------------------------------------------------
    def _call_message(self, name, args):
        """The assistant turn that represents a tool call, in the format the model expects."""
        if self.mode == "native":
            return {"role": "assistant", "content": "",
                    "tool_calls": [{"function": {"name": name, "arguments": args}}]}
        return {"role": "assistant", "content": "<tool_call>\n" + json.dumps({"name": name, "arguments": args})
                + "\n</tool_call>"}

    def _auto_lookups(self):
        """
        Lookups the app makes before the model starts, so answers are grounded even when the model
        doesn't call tools itself. Yields (name, args, reason); search results decide the follow-up read.
        """
        if self.page_path:
            e = self.wiki.entry(self.page_path)
            if e is not None:
                yield "read_article", {"title": self.wiki.resolve(e).title}, "the page you're reading"
        if not self.auto_lookup:
            return
        kw = keywords(self.question, limit=4)
        if not kw:
            return
        yield "search_wikipedia", {"query": " ".join(kw)}, "your question"
        q = " " + re.sub(r"[^\w]+", " ", self.question.lower()) + " "
        for s in self.searches[-1:]:
            for hit in s["results"][:5]:
                t = " " + re.sub(r"[^\w]+", " ", hit["title"].lower()).strip() + " "
                if len(t.strip()) >= 3 and t in q and hit["title"] not in self.read:
                    yield "read_article", {"title": hit["title"]}, "an article named in your question"
                    return

    def run(self):
        def ev(**k):
            return json.dumps(k, ensure_ascii=False) + "\n"

        messages = self.build_messages()
        call_id = 0

        for name, args, reason in self._auto_lookups():
            call_id += 1
            yield ev(t="tool_call", id=call_id, name=name, args=args, auto=True, reason=reason)
            result, items = self.run_tool(name, args)
            yield ev(t="tool_result", id=call_id, name=name, items=items, summary=self._summary(name, result, items))
            messages.append(self._call_message(name, args))
            messages.append(self._tool_message(name, result))

        step = 0
        while True:
            final_only = self.tool_calls >= self.max_steps
            tools = TOOLS if (self.mode == "native" and not final_only) else None
            yield ev(t="step", n=step)
            step += 1
            thinking_field, raw, calls = "", "", []
            sent_think, last_draft, last_sent = "", None, 0.0
            assume_open = None  # decided when the first answer text arrives
            for chunk in ollama.chat_stream(self.model, self.trim(messages), tools, self.num_ctx):
                thinking_field += chunk["thinking"]
                raw += chunk["content"]
                for tc in chunk["tool_calls"]:
                    fn = tc.get("function") or {}
                    calls.append({"name": fn.get("name", ""), "arguments": _args(fn.get("arguments"))})
                if assume_open is None and raw.strip():
                    # Reasoning model whose thinking Ollama didn't separate: text is thinking until </think>.
                    assume_open = self.reasoning and not thinking_field.strip()
                tag_think, content, _ = split_think(raw, bool(assume_open))
                think_all = (thinking_field.strip() + ("\n\n" if thinking_field.strip() and tag_think else "")
                             + tag_think)
                if think_all != sent_think:
                    if think_all.startswith(sent_think):
                        yield ev(t="think", d=think_all[len(sent_think):])
                    else:
                        yield ev(t="think_reset", d=think_all)
                    sent_think = think_all
                if not final_only and TOOLCALL_RE.search(content):
                    break  # a complete text tool call; stop generating
                if not calls and content.strip() and not might_be_tool_text(content) and content != last_draft:
                    now = time.time()
                    if now - last_sent > 0.08:
                        yield ev(t="draft", text=content)
                        last_draft, last_sent = content, now
            tag_think, content, still_thinking = split_think(raw, bool(assume_open))
            if still_thinking and assume_open and "<think>" not in raw:
                # It never closed its "thinking": it was the answer all along.
                content = THINK_TAG_RE.sub("", raw)
                if sent_think and not thinking_field.strip():
                    yield ev(t="think_reset", d="")
            if not calls and not final_only:
                calls = parse_text_tool_calls(content)
            answer = STRIP_RE.sub("", content).strip()

            if calls and not final_only:
                calls = calls[: max(1, self.max_steps - self.tool_calls)][:3]
                if self.mode == "native":
                    messages.append({"role": "assistant", "content": answer, "tool_calls": [
                        {"function": {"name": c["name"], "arguments": c["arguments"]}} for c in calls]})
                else:
                    messages.append({"role": "assistant", "content": "".join(
                        "<tool_call>\n" + json.dumps({"name": c["name"], "arguments": c["arguments"]})
                        + "\n</tool_call>" for c in calls)})
                for c in calls:
                    call_id += 1
                    yield ev(t="tool_call", id=call_id, name=c["name"], args=c["arguments"])
                    result, items = self.run_tool(c["name"], c["arguments"])
                    self.tool_calls += 1
                    yield ev(t="tool_result", id=call_id, name=c["name"], items=items,
                             summary=self._summary(c["name"], result, items))
                    messages.append(self._tool_message(c["name"], result))
                if self.tool_calls >= self.max_steps:
                    messages.append({"role": "user", "content": FINAL_ONLY})
                continue

            # The model answered (with or without calling tools itself): keep its answer as it is.
            if not answer:
                answer = "The model finished without writing an answer. Try asking again or rephrasing."
            cited = []
            for t in dict.fromkeys(re.findall(r"\[\[([^\]|#]+)", answer)):
                e, _ = self.wiki.find(t)
                if e is not None:
                    cited.append({"title": t, "path": e.path})
            yield ev(t="final", text=answer, cited=cited, searches=self.searches,
                     read=[{"title": t, "path": p} for t, p in self.read.items()],
                     tool_calls=self.tool_calls, mode=self.mode, model=self.model)
            break
        yield ev(t="done")

    def _tool_message(self, name, result):
        if self.mode == "native":
            return {"role": "tool", "tool_name": name, "content": result}
        return {"role": "user", "content": f"<tool_response>\n{result}\n</tool_response>"}

    @staticmethod
    def _summary(name, result, items):
        if name == "search_wikipedia":
            n = len(items)
            return f"{n} result{'' if n == 1 else 's'}"
        if name == "read_article":
            return f"{len(result):,} characters" if items else "not found"
        return "unknown tool"
