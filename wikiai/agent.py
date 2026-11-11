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
TOOL_NAMES = ("search_wikipedia", "read_article")

FINAL_ONLY = prompts.FINAL_ONLY

STOPWORDS = set("""a an and are as at be been being but by can could did do does doing for from had has have how i
if in into is it its me my mine of on or our ours than that the their theirs them then there these they this those to
us was we were what when where which who whom whose why will with would you your yours about tell explain describe
give list please much many any some he she him her hers his himself herself itself themselves myself
search searches searching find look lookup up summarize summarise summary summaries show
raw text full article articles page pages wikipedia wiki info information detail details more also quick brief
briefly short write make get read reading one ones thanks thank compare comparison difference differences
between versus vs define definition meaning mean means happened happen""".split())
# A follow-up like "when was she born?" refers back to the conversation's subject
PERSONAL_PRONOUNS = {"he", "she", "him", "her", "his", "hers", "they", "them", "their", "theirs"}

TOOLCALL_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)
TOOLCALL_BLOCK_RE = re.compile(r"<tool_call>(.*?)(?:</tool_call>|$)", re.S)  # closed, or still open at the end
DS_CALL_RE = re.compile(
    r"<｜tool▁call▁begin｜>\s*(?:function\s*<｜tool▁sep｜>)?\s*([\w.\-]+)\s*(?:<｜tool▁sep｜>)?\s*"
    r"(?:```(?:json)?)?\s*(\{.*?\})\s*(?:```)?\s*<｜tool▁call▁end｜>", re.S)
# DeepSeek's format with its special markers lost: a tool name, then the arguments in a ```json block
NAMED_BLOCK_RE = re.compile(r"(search_wikipedia|read_article)\W{0,20}?```(?:json)?\s*(\{.*?\})\s*```", re.S)
STRIP_RE = re.compile(r"<tool_call>.*?(</tool_call>|$)|<｜tool▁calls?▁begin｜>.*?(<｜tool▁calls▁end｜>|$)|"
                      r"</?tool_response>", re.S)


def keywords(text, limit=6):
    words = re.findall(r"[\w'\-]+", text.lower())
    words = [re.sub(r"'s$", "", w).strip("'-") for w in words]
    kept = [w for w in words if w not in STOPWORDS and len(w) > 1]
    return list(dict.fromkeys(kept))[:limit]


def _args(raw):
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def normalize_call(name, args):
    """Map the many ways models name and fill in the two tools onto the real ones."""
    raw = (name or "").strip()
    n = re.sub(r"^(functions?|tools?)[.:/]", "", raw.lower())
    if n not in TOOL_NAMES:
        if "search" in n or n in ("find", "lookup", "look_up", "query"):
            n = "search_wikipedia"
        elif "read" in n or "open" in n or "article" in n or n in ("get_page", "fetch_page"):
            n = "read_article"
        else:
            n = raw
    clean = {}
    for k, v in _args(args).items():
        if isinstance(v, (list, tuple)):
            v = " ".join(str(x) for x in v)
        elif isinstance(v, dict):
            v = json.dumps(v, ensure_ascii=False)
        elif v is None:
            v = ""
        clean[str(k)] = v if isinstance(v, str) else str(v)
    return n, clean


def _json_objects(text):
    """Every top-level JSON object in a piece of text, as (object, start, end)."""
    dec, out = json.JSONDecoder(), []
    i = text.find("{")
    while i >= 0:
        try:
            obj, end = dec.raw_decode(text, i)
        except ValueError:
            i = text.find("{", i + 1)
            continue
        out.append((obj, i, end))
        i = text.find("{", end)
    return out


def _as_call(obj):
    """A {"name": ..., "arguments": ...} object as a tool call, or None."""
    if not isinstance(obj, dict) or not isinstance(obj.get("name"), str) or not obj["name"]:
        return None
    return {"name": obj["name"], "arguments": _args(obj.get("arguments", obj.get("parameters")))}


def _is_loose_call(obj):
    return (_as_call(obj) is not None and normalize_call(obj["name"], {})[0] in TOOL_NAMES
            and isinstance(obj.get("arguments", obj.get("parameters")), (dict, str)))


def _loose_spans(content):
    """
    Tool calls written without the <tool_call> tags, as (call, start, end): JSON objects naming a tool (often
    in ```json blocks, sometimes in the middle of a plan the model wrote), or a tool name followed by a
    ```json block of arguments (DeepSeek's own format with its special markers lost). An answer about
    Wikipedia never contains {"name": "search_wikipedia", "arguments": ...} for any other reason.
    """
    found = [({"name": m.group(1), "arguments": _args(m.group(2))}, m.start(), m.end())
             for m in NAMED_BLOCK_RE.finditer(content)]
    if not found:
        for obj, a, b in _json_objects(content):
            if _is_loose_call(obj):
                fence = re.search(r"```(?:json)?[ \t]*\n?[ \t]*$", content[:a])  # include a surrounding ``` block
                if fence:
                    a = fence.start()
                    after = re.match(r"\s*```", content[b:])
                    if after:
                        b += after.end()
                found.append((_as_call(obj), a, b))
    return found


def _loose_calls(content):
    return [c for c, _, _ in _loose_spans(content)]


def text_before_calls(content):
    """The model's words before its first tool call. Anything after it was written without the results."""
    starts = [i for i in (content.find("<tool_call>"), content.find("<｜tool▁calls▁begin｜>"),
                          content.find("<｜tool▁call▁begin｜>")) if i >= 0]
    starts += [a for _, a, _ in _loose_spans(content)[:1]]
    return (content[:min(starts)] if starts else content).strip()


def strip_tool_text(content):
    """An answer with any tool calls written into it taken out."""
    for _, a, b in reversed(_loose_spans(content)):
        content = content[:a] + content[b:]
    return STRIP_RE.sub("", content).strip()


def parse_text_tool_calls(content):
    """Tool calls written as text (prompted mode, a stock template, or calls Ollama didn't parse)."""
    calls = []
    for block in TOOLCALL_BLOCK_RE.finditer(content):  # one or more JSON calls per <tool_call> block
        calls += [c for c in (_as_call(obj) for obj, _, _ in _json_objects(block.group(1))) if c]
    for m in DS_CALL_RE.finditer(content):
        calls.append({"name": m.group(1), "arguments": _args(m.group(2))})
    if calls or "<tool_call>" in content:
        return calls
    return _loose_calls(content)


THINK_TAG_RE = re.compile(r"</?think>")
PARTIAL_TAG_RE = re.compile(r"</?(?:t(?:h(?:i(?:n(?:k)?)?)?)?)?$")  # "<", "</", "</th", ... at the very end


def split_think(raw, assume_open=False):
    """
    Separate a model's reasoning from its answer when both arrive in the normal content.

    Returns (thinking, answer, still_thinking). Some setups (e.g. Ollama running DeepSeek's own chat
    template) start the model inside its reasoning without an opening <think> tag and never separate
    it, so for reasoning models everything before the LAST </think> is treated as thinking. While the
    thinking is still open, a tag that is only partly received is held back.
    """
    if "</think>" in raw:
        before, after = raw.rsplit("</think>", 1)
        return THINK_TAG_RE.sub("", before).strip(), THINK_TAG_RE.sub("", after), False
    s = raw.lstrip()
    if s.startswith("<think>"):
        return PARTIAL_TAG_RE.sub("", THINK_TAG_RE.sub("", s)).strip(), "", True
    if s and ("<think>".startswith(s) or "</think>".startswith(s)):
        return "", "", True  # a tag is still arriving
    if assume_open and s:
        return PARTIAL_TAG_RE.sub("", raw).strip(), "", True
    return "", THINK_TAG_RE.sub("", raw), False


LOOSE_HINT_RE = re.compile(r'"name"\s*:\s*"(?:functions?\.)?(?:search_wikipedia|read_article)"|'
                           r'(?:search_wikipedia|read_article)\W{0,20}```')


def might_be_tool_text(content):
    s = content.lstrip()
    if "<tool_call" in content or "<｜tool" in content or LOOSE_HINT_RE.search(content):
        return True
    return bool(s) and any(t.startswith(s) for t in ("<tool_call>", "<｜tool▁calls▁begin｜>"))


def _norm_words(s):
    return " " + re.sub(r"[^\w]+", " ", s.lower()).strip() + " "


class Session:
    """One question: runs the tool loop and yields UI events."""

    def __init__(self, wiki, settings, model, mode, question, history, page_path, auto_lookup=True,
                 fallback_model=None):
        self.wiki = wiki
        self.model = model
        self.mode = mode  # "native" or "prompted"
        self.fallback_model = fallback_model or model  # used in prompted mode if Ollama refuses tool calls
        self.num_ctx = int(settings.get("num_ctx", 16384))
        self.max_steps = int(settings.get("max_steps", 6))
        self.question = question
        self.history = history or []
        self.page_path = page_path
        self.auto_lookup = auto_lookup
        self.reasoning = ollama.is_reasoning_model(model)
        self.searches = []  # [{"query", "used_query", "results": [{"title","path"}]}]
        self.read = {}      # title -> path
        self.tool_calls = 0  # calls the model made (the app's own lookups don't count)
        self.rounds = []    # [{"content", "calls": [{"id", "name", "args", "result", "page"}]}]
        self.page_message = None
        self.fell_back = False   # switched to tools described in the prompt
        self.recreated = False   # the app's tool-enabled copy had been deleted and was made again
        self._ids = set()

    @property
    def describe_tools(self):
        """Ollama's stock DeepSeek templates don't tell the model about tools, so the system message must."""
        return self.mode == "prompted" or not ollama.is_tool_variant(self.model)

    # -- tools --------------------------------------------------------------
    def search(self, query):
        query = (query or "").strip()[:200]
        tried = {query.lower()}
        hits = self.wiki.lookup_for_model(query) if query else []
        used = query
        if not hits:
            # libzim needs every word to match, so loosen the query step by step
            kw = keywords(query)
            candidates = [" ".join(kw[:n]) for n in range(len(kw), 1, -1)]
            candidates += sorted(kw, key=len, reverse=True)[:4]
            for q2 in candidates:
                if not q2 or q2.lower() in tried:
                    continue
                tried.add(q2.lower())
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
        if not title:
            return "No title given. Pass the exact title of an article from the search results.", []
        text, entry = self.wiki.read_for_model(title, section or "")
        items = []
        if entry is not None:
            self.read[entry.title] = entry.path
            items = [{"title": entry.title, "path": entry.path}]
        return text, items

    def run_tool(self, name, args):
        if name == "search_wikipedia":
            return self.search(args.get("query") or args.get("q") or args.get("keywords") or
                               args.get("search") or args.get("term") or "")
        if name == "read_article":
            return self.read_article(args.get("title") or args.get("name") or args.get("article") or
                                     args.get("page") or "", args.get("section") or "")
        return f"Unknown tool {name}. Available tools: search_wikipedia, read_article.", []

    def _new_id(self, given=None, prefix="call"):
        """A unique id linking a tool call to its result (the model's own id when it gave one)."""
        cid = given if isinstance(given, str) and given and given not in self._ids else f"{prefix}_{len(self._ids) + 1}"
        while cid in self._ids:
            cid += "_"
        self._ids.add(cid)
        return cid

    # -- messages -------------------------------------------------------------
    def build_messages(self):
        """System message describing the app and tools, past turns, then the question with a reminder appended."""
        w = self.wiki
        system = prompts.SYSTEM.format(title=w.title, date=w.date, articles=f"{w.zim.article_count:,}",
                                       today=dt.date.today().strftime("%B %d, %Y").replace(" 0", " "),
                                       max_steps=self.max_steps)
        if self.describe_tools:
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

    def _round_messages(self, rnd):
        """One round of tool calls and their results, in the format the current mode expects."""
        calls = rnd["calls"]
        if self.mode == "native":
            out = [{"role": "assistant", "content": rnd["content"], "tool_calls": [
                {"id": c["id"], "function": {"name": c["name"], "arguments": c["args"]}} for c in calls]}]
            for c in calls:
                m = {"role": "tool", "tool_name": c["name"], "tool_call_id": c["id"], "content": c["result"]}
                out.append(m)
                if c.get("page"):
                    self.page_message = m
            return out
        text = "".join("<tool_call>\n" + json.dumps({"name": c["name"], "arguments": c["args"]}, ensure_ascii=False)
                       + "\n</tool_call>" for c in calls)
        result = {"role": "user", "content": "\n".join(f"<tool_response>\n{c['result']}\n</tool_response>"
                                                      for c in calls)}
        if any(c.get("page") for c in calls):
            self.page_message = result
        return [{"role": "assistant", "content": (rnd["content"] + "\n" if rnd["content"] else "") + text}, result]

    def messages(self):
        msgs = self.build_messages()
        self.page_message = None
        for rnd in self.rounds:
            msgs += self._round_messages(rnd)
        if self.tool_calls >= self.max_steps:
            msgs.append({"role": "user", "content": FINAL_ONLY})
        return self.trim(msgs)

    SHORTENED = "\n[older result shortened to save space]"

    def trim(self, messages):
        """Keep the request inside the context window: shorten older tool results first, the shared page last."""
        budget = int((self.num_ctx - 4000) * 3.5)
        total = sum(len(m.get("content") or "") for m in messages)
        for m in messages:
            if total <= budget:
                break
            is_result = m["role"] == "tool" or (m["role"] == "user" and m["content"].startswith("<tool_response>"))
            if is_result and m is not self.page_message and len(m["content"]) > 900:
                total -= len(m["content"]) - 800 - len(self.SHORTENED)
                m["content"] = m["content"][:800] + self.SHORTENED
        p = self.page_message
        if total > budget and p is not None and any(m is p for m in messages) and len(p["content"]) > 2000:
            keep = max(2000, len(p["content"]) - (total - budget) - len(self.SHORTENED))
            p["content"] = p["content"][:keep] + self.SHORTENED
        return messages

    # -- the app's own lookups -------------------------------------------------
    def _subject_words(self):
        """For follow-ups like "when was she born?": what the conversation is about."""
        for h in reversed(self.history[-3:]):
            caps = re.findall(r"\b[A-Z][\w'\-]*", h.get("q") or "")
            kw = keywords(" ".join(caps))
            if kw:
                return kw[:2]
        if self.history:
            m = re.search(r"\[\[([^\]|#]+)", self.history[-1].get("a") or "")
            if m:
                return keywords(m.group(1))[:2]
        return []

    def _auto_lookups(self):
        """
        Lookups the app makes before the model starts, so answers are grounded even when the model
        doesn't call tools itself. Yields (name, args, reason, is_page); search results decide the follow-up read.
        """
        if self.page_path:
            e = self.wiki.entry(self.page_path)
            if e is not None:
                yield "read_article", {"title": self.wiki.resolve(e).title}, "the page you're reading", True
        if not self.auto_lookup:
            return
        kw = keywords(self.question, limit=4)
        subject = []
        words = set(re.findall(r"[a-z]+", self.question.lower()))
        if self.history and (words & PERSONAL_PRONOUNS or len(kw) < 2):
            subject = [w for w in self._subject_words() if w not in kw]
        # the question's own words first, so that loosening a query with no matches drops the subject first
        query = kw[:4 - len(subject)] + subject
        if not query:
            return
        yield "search_wikipedia", {"query": " ".join(query)}, "your question", False
        named = _norm_words(self.question) + _norm_words(" ".join(subject))
        best = None
        for hit in self.searches[-1]["results"][:5] if self.searches else []:
            t = _norm_words(hit["title"])
            if len(t.strip()) >= 3 and t in named and hit["title"] not in self.read:
                if best is None or len(t.split()) > len(_norm_words(best["title"]).split()):
                    best = hit
        if best:
            in_question = _norm_words(best["title"]) in _norm_words(self.question)
            yield "read_article", {"title": best["title"]}, (
                "an article named in your question" if in_question else "what the conversation is about"), False

    # -- main loop ------------------------------------------------------------
    def _fall_back(self):
        """Ollama refused tool calls for this model: describe the tools in the prompt instead."""
        self.mode = "prompted"
        self.model = self.fallback_model
        self.reasoning = ollama.is_reasoning_model(self.model)
        self.fell_back = True

    def run(self):
        def ev(**k):
            return json.dumps(k, ensure_ascii=False) + "\n"

        call_id = 0
        for name, args, reason, is_page in self._auto_lookups():
            call_id += 1
            yield ev(t="tool_call", id=call_id, name=name, args=args, auto=True, reason=reason)
            result, items = self.run_tool(name, args)
            yield ev(t="tool_result", id=call_id, name=name, items=items, summary=self._summary(name, result, items))
            self.rounds.append({"content": "", "calls": [{"id": self._new_id(prefix="app"), "name": name, "args": args,
                                                          "result": result, "page": is_page}]})

        step = 0
        while True:
            final_only = self.tool_calls >= self.max_steps
            tools = TOOLS if (self.mode == "native" and not final_only) else None
            yield ev(t="step", n=step)
            step += 1
            thinking_field, raw, calls, done_reason = "", "", [], None
            sent_think, last_draft, last_sent = "", None, 0.0
            assume_open = None  # decided when the first answer text arrives
            try:
                for chunk in ollama.chat_stream(self.model, self.messages(), tools, self.num_ctx):
                    thinking_field += chunk["thinking"]
                    raw += chunk["content"]
                    done_reason = chunk.get("done_reason") or done_reason
                    for tc in chunk["tool_calls"]:
                        fn = tc.get("function") or {}
                        calls.append({"name": fn.get("name", ""), "arguments": _args(fn.get("arguments")),
                                      "id": tc.get("id")})
                    if assume_open is None and raw.strip():
                        # Reasoning model whose thinking Ollama didn't separate (it runs the model's own chat
                        # template): the text is thinking until </think>. The app's tool-enabled copy uses
                        # Ollama's template engine, which always separates the thinking itself.
                        assume_open = (self.reasoning and not thinking_field.strip()
                                       and not ollama.is_tool_variant(self.model))
                    tag_think, content, _ = split_think(raw, bool(assume_open))
                    field = THINK_TAG_RE.sub("", thinking_field).strip()
                    think_all = field + ("\n\n" if field and tag_think else "") + tag_think
                    if think_all != sent_think:
                        if think_all.startswith(sent_think):
                            yield ev(t="think", d=think_all[len(sent_think):])
                        else:
                            yield ev(t="think_reset", d=think_all)
                        sent_think = think_all
                    if not final_only and (TOOLCALL_RE.search(content) or "<｜tool▁calls▁end｜>" in content or
                                           (LOOSE_HINT_RE.search(content) and _loose_spans(content))):
                        break  # a complete tool call written as text: stop, and run it before the model goes on
                    if not calls and content.strip() and not might_be_tool_text(content) and content != last_draft:
                        now = time.time()
                        if now - last_sent > 0.08:
                            yield ev(t="draft", text=content)
                            last_draft, last_sent = content, now
            except ollama.ToolsUnsupported:
                if self.mode != "native" or raw or calls:
                    raise
                self._fall_back()
                continue
            except ollama.ModelMissing:
                # the tool-enabled copy was removed (e.g. with "ollama rm") while the app was running
                if raw or calls or self.recreated or not ollama.is_tool_variant(self.model):
                    raise
                self.recreated = True
                self.model, self.mode = ollama.ensure_tool_model(self.fallback_model)
                self.reasoning = ollama.is_reasoning_model(self.model)
                continue

            cut_off = done_reason == "length"
            tag_think, content, still_thinking = split_think(raw, bool(assume_open))
            if still_thinking and assume_open and "<think>" not in raw and not cut_off:
                # It never closed its "thinking": it was the answer all along.
                content = THINK_TAG_RE.sub("", raw)
                if sent_think and not thinking_field.strip():
                    yield ev(t="think_reset", d="")
            if not calls and not final_only:
                calls = parse_text_tool_calls(content)
            answer = strip_tool_text(content)

            if calls and not final_only:
                calls = calls[: max(1, self.max_steps - self.tool_calls)][:3]
                # Keep only what it wrote before its first call: text after a call (like a summary of articles
                # it hasn't read yet) was written without the results, so it isn't shown or sent back.
                rnd = {"content": strip_tool_text(text_before_calls(content))[:800], "calls": []}
                for c in calls:
                    name, args = normalize_call(c["name"], c["arguments"])
                    call_id += 1
                    yield ev(t="tool_call", id=call_id, name=name, args=args)
                    result, items = self.run_tool(name, args)
                    self.tool_calls += 1
                    yield ev(t="tool_result", id=call_id, name=name, items=items,
                             summary=self._summary(name, result, items))
                    rnd["calls"].append({"id": self._new_id(c.get("id")), "name": name, "args": args,
                                         "result": result})
                self.rounds.append(rnd)
                continue

            # The model answered (with or without calling tools itself): keep its answer as it is.
            if cut_off and answer:
                answer += "\n\n" + prompts.CUT_OFF_NOTE
            elif not answer:
                n = self.tool_calls
                answer = (prompts.NO_ANSWER_CUT_OFF if cut_off else
                          prompts.NO_ANSWER_OUT_OF_LOOKUPS.format(n=n, s="" if n == 1 else "s") if final_only else
                          prompts.NO_ANSWER)
            cited = []
            for t in dict.fromkeys(x.strip() for x in re.findall(r"\[\[([^\]|#]+)", answer)):
                e, exact = self.wiki.find(t)
                if e is not None and exact:
                    cited.append({"title": t, "path": e.path})
            yield ev(t="final", text=answer, cited=cited, searches=self.searches,
                     read=[{"title": t, "path": p} for t, p in self.read.items()],
                     tool_calls=self.tool_calls, mode=self.mode, model=self.model)
            break
        yield ev(t="done")

    @staticmethod
    def _summary(name, result, items):
        if name == "search_wikipedia":
            n = len(items)
            return f"{n} result{'' if n == 1 else 's'}"
        if name == "read_article":
            return f"{len(result):,} characters" if items else "not found"
        return "unknown tool"
