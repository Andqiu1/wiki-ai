"""The question-answering loop: DeepSeek calls Wikipedia tools, the app runs them, repeat, answer."""

import contextlib
import datetime as dt
import json
import logging
import re
import time

from wikiai import __version__, ollama, prompts
from wikiai.paths import lookup_limit

log = logging.getLogger("wikiai.agent")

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
# "there" as in "how many people live there?", not "is there" / "there are"
BE_WORDS = {"is", "are", "was", "were", "be", "been", "has", "have", "had", "will", "would", "might", "may", "can",
            "could", "must", "should", "isn't", "aren't", "wasn't", "weren't"}


def refers_back(question):
    """A follow-up that leans on the earlier questions: "when was she born?", "who designed it?", "who lives there?"."""
    q = question.lower()
    words = re.findall(r"[a-z']+", q)
    if set(words) & PERSONAL_PRONOUNS:
        return True
    if len(keywords(question)) > 2 or proper_names(question):
        return False  # "it" and "there" then point inside the question ("the tallest mountain ... how high is it?")
    if {"it", "its"} & set(words):
        return True
    for i, w in enumerate(words):
        if w == "there" and not (i and words[i - 1] in BE_WORDS) and not (i + 1 < len(words) and words[i + 1] in BE_WORDS):
            return True
    return False

TOOLCALL_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)
TOOLCALL_BLOCK_RE = re.compile(r"<tool_call>(.*?)(?:</tool_call>|$)", re.S)  # closed, or still open at the end
DS_CALL_RE = re.compile(
    r"<｜tool▁call▁begin｜>\s*(?:function\s*<｜tool▁sep｜>)?\s*([\w.\-]+)\s*(?:<｜tool▁sep｜>)?\s*"
    r"(?:```(?:json)?)?\s*(\{.*?\})\s*(?:```)?\s*<｜tool▁call▁end｜>", re.S)
# DeepSeek's format with its special markers lost: a tool name, then the arguments in a ```json block
NAMED_BLOCK_RE = re.compile(r"(search_wikipedia|read_article)\W{0,20}?```(?:json)?\s*(\{.*?\})\s*```", re.S)
# The start of a tool call written as plain text
LOOSE_HINT_RE = re.compile(r'"name"\s*:\s*"(?:functions?\.)?(?:search_wikipedia|read_article)"|'
                           r'(?:search_wikipedia|read_article)\W{0,20}```')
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
    raw = obj.get("arguments", obj.get("parameters"))
    if isinstance(raw, list):  # {"name": "read_article", "arguments": ["Japan"]} (seen with deepseek-r1:1.5b)
        values = [str(v) for v in raw if isinstance(v, (str, int, float))]
        if normalize_call(obj["name"], {})[0] == "search_wikipedia":
            return {"name": obj["name"], "arguments": {"query": " ".join(values)}}
        return {"name": obj["name"], "arguments": dict(zip(("title", "section"), values))}
    return {"name": obj["name"], "arguments": _args(raw)}


def _is_loose_call(obj):
    return (_as_call(obj) is not None and normalize_call(obj["name"], {})[0] in TOOL_NAMES
            and isinstance(obj.get("arguments", obj.get("parameters")), (dict, str, list)))


# A line that only labels the call under it, like "1. **search_wikipedia**:" or "Step 1: Search for articles"
CALL_LABEL = r"[ \t]*(?:[-*•][ \t]*|\d+[.)][ \t]*)?[*_`]*(?:search_wikipedia|read_article)[*_`]*[ \t]*:?[*_`]*[ \t]*"
LABEL_BEFORE_RE = re.compile(r"(?:^|\n)" + CALL_LABEL + r"\n?[ \t]*$")
FENCE_BEFORE_RE = re.compile(r"```(?:json)?[ \t]*\n?[ \t]*$")
TOOL_HEADING_RE = re.compile(r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?[*_]{0,2}tool[ _]calls?[*_]{0,2}[ \t]*:?[*_]{0,2}[ \t]*$\n?")


def _loose_spans(content):
    """
    Tool calls written without the <tool_call> tags, as (call, start, end). Mostly JSON objects naming a tool,
    often in ```json blocks and sometimes in the middle of a plan the model wrote; failing that, a tool name
    followed by a ```json block holding just the arguments (DeepSeek's own format with its special markers
    lost). An answer about Wikipedia never contains {"name": "search_wikipedia", "arguments": ...} for any
    other reason. A span covers the call's ``` fence and a label line right above it.
    """
    found = []
    for obj, a, b in _json_objects(content):
        if _is_loose_call(obj):
            fence = FENCE_BEFORE_RE.search(content[:a])
            if fence:
                a = fence.start()
                after = re.match(r"\s*```", content[b:])
                if after:
                    b += after.end()
            label = LABEL_BEFORE_RE.search(content[:a])
            if label:
                a = label.start()
            found.append((_as_call(obj), a, b))
    if not found:
        for m in NAMED_BLOCK_RE.finditer(content):
            args = _args(m.group(2))
            if args and "name" not in args:
                found.append(({"name": m.group(1), "arguments": args}, m.start(), m.end()))
    return found


def _loose_calls(content):
    return [c for c, _, _ in _loose_spans(content)]


def text_before_calls(content):
    """
    The model's own words before its first tool call (complete, or still arriving). They go to the Thinking
    box. Anything after a call was written without the results, so it is dropped.
    """
    cut = len(content)
    for marker in ("<tool_call", "<｜tool"):
        i = content.find(marker)
        if i >= 0:
            cut = min(cut, i)
    spans = _loose_spans(content)
    if spans:
        cut = min(cut, spans[0][1])
    hint = LOOSE_HINT_RE.search(content)
    if hint and hint.start() < cut:  # a call that is still arriving: back up over the lines that open it
        cut = content.rfind("\n", 0, hint.start()) + 1
        while cut > 0:
            prev = content.rfind("\n", 0, cut - 1) + 1
            line = content[prev:cut].strip()
            if line in ("", "{") or re.fullmatch(r"```\w*", line) or re.fullmatch(CALL_LABEL, line):
                cut = prev
            else:
                break
    return TOOL_HEADING_RE.sub("", content[:cut]).strip()


def strip_tool_text(content):
    """An answer with any tool calls written into it taken out."""
    for _, a, b in reversed(_loose_spans(content)):
        content = content[:a] + content[b:]
    return TOOL_HEADING_RE.sub("", STRIP_RE.sub("", content)).strip()


# The model describing the lookups it is about to make ("I will use the search_wikipedia tool...")
TOOL_TALK_RE = re.compile(r"search_wikipedia|read_article|\btool[ _]calls?\b", re.I)
PLAN_PHRASE_RE = re.compile(
    r"\b(?:i will|i'll|i need to|i should|i am going to|i'm going to|let me|let's|i can|i must)\b[^.\n]{0,60}"
    r"\b(?:search|look up|look for|look into|find|read|check|use|call)\b", re.I)
ANSWER_HEADING_RE = re.compile(
    r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?[*_]{0,2}(?:final[ \t]+)?answer[*_]{0,2}[ \t]*:?[*_]{0,2}[ \t]*$")


TOOL_PARSE_ERROR_RE = re.compile(r"(?:^|:)\s*(?:unexpected\s+)?EOF\s*$|tool call pars|parse tool call", re.I)

LOOP_TAIL, LOOP_WINDOW, LOOP_TIMES = 120, 6000, 4  # see repeating()


def repeating(text):
    """
    True when the end of a reply is a loop: its last LOOP_TAIL characters occur LOOP_TIMES times in its last
    LOOP_WINDOW. Small models sometimes write the same sentence or paragraph over and over and never stop.
    """
    if len(text) < LOOP_TAIL * LOOP_TIMES:
        return False
    window = text[-LOOP_WINDOW:]
    return window.count(window[-LOOP_TAIL:]) >= LOOP_TIMES


def trim_loop(text):
    """A reply that ended in a loop, cut after the first time the repeated part was written."""
    tail = text[-LOOP_TAIL:]
    first = text.find(tail)
    second = text.find(tail, first + 1)
    if first < 0 or second < 0:
        return text
    period = second - first  # the length of the part written over and over
    start = first
    while start > 0 and text[start - 1] == text[start - 1 + period]:
        start -= 1  # back to where the repeating began
    return text[:start + period].rstrip()


DRAFT_AFTER = 120  # characters of a reply to see before showing it as the answer being written


def looks_like_planning(content):
    """True when a reply talks about its tools, or opens by saying what it is going to look up."""
    return bool(TOOL_TALK_RE.search(content) or PLAN_PHRASE_RE.search(content[:400]))


# The last sentence of a reply that is only a plan: "Let's try searching again with more specific keywords."
PLAN_END_RE = re.compile(
    r"\b(?:i will|i'll|i need to|i should|i must|i am going to|i'm going to|let me|let's|let us|next,? i)\b"
    r"[^.!?\n]{0,100}\b(?:search|look|find|read|check|call|try|query)\w*\b[^.!?\n]*[.!:]?\s*$", re.I)


def is_unmade_plan(text):
    """
    True when a whole reply is a plan to look something up that never made the call: it opens like a plan, ends by
    saying what it will look up next, and cites nothing. Seen with the real deepseek-r1:8b: "I need to look up the
    tallest mountain in Africa... Let's try searching again with more specific keywords." An answer that offers
    more ("I can look this up if you like") isn't one.
    """
    t = (text or "").strip()
    if not t or "[[" in t:
        return False
    last = re.split(r"(?<=[.!?])\s+|\n+", t)[-1]
    if "if you" in last.lower() or last.rstrip().endswith("?"):
        return False
    return looks_like_planning(t[:400]) and bool(PLAN_END_RE.search(last))


def join_thinking(*parts):
    return "\n\n".join(p for p in parts if p)


def split_answer_heading(text):
    """
    Some models write their plan and then an "Answer:" heading. Returns (what came before, the answer); the
    part before goes to the Thinking box when it is about looking things up. No heading: ("", text).
    """
    last = None
    for last in ANSWER_HEADING_RE.finditer(text):
        pass
    if last is None:
        return "", text
    before, after = text[:last.start()].strip(), text[last.end():].strip()
    if not after:
        return "", text
    if before and not looks_like_planning(before):
        return "", text  # an ordinary answer that happens to have an "Answer" heading inside it
    return before, after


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


def might_be_tool_text(content):
    s = content.lstrip()
    if "<tool_call" in content or "<｜tool" in content or LOOSE_HINT_RE.search(content):
        return True
    return bool(s) and any(t.startswith(s) for t in ("<tool_call>", "<｜tool▁calls▁begin｜>"))


def norm_question(q, limit=300):
    q = re.sub(r"\s+", " ", q).strip().replace('"', "'")
    return q if len(q) <= limit else q[:limit].rsplit(" ", 1)[0] + "..."


def _norm_words(s):
    return " " + re.sub(r"[^\w]+", " ", s.lower()).strip() + " "


MAX_APP_READS = 2  # default for the articles the app reads before the model starts (besides the page you're reading);
                   # set in Setup as "app_reads"
NAME_RE = re.compile(r"[A-Z][\w'’\-]*(?:[ \t]+(?:(?:of|the|de|von|van|la|le|du|del|da|upon|on)[ \t]+)?[A-Z0-9][\w'’\-]*)*")


def proper_names(text):
    """
    Capitalized names in a question, as written: "Tokyo", "Delhi", "Emu War", "Statue of Liberty". A capitalized
    filler word that opens a sentence ("Compare", "When", "The") is left off.
    """
    out = []
    for m in NAME_RE.finditer(text):
        words = m.group(0).split()
        while words and words[0].lower() in STOPWORDS:
            words.pop(0)
        if words and len(" ".join(words)) >= 2:
            out.append(" ".join(words))
    return list(dict.fromkeys(out))


LINK_QUOTES = "\"“”'‘’"


def join_names(question, names, wiki):
    """Names that belong together around "and" when that's a title: "Pride and Prejudice", not "Tokyo and Delhi"."""
    names = list(dict.fromkeys(re.sub(r"['’]s$", "", n) for n in names))  # "Ada Lovelace's father"
    out = list(names)
    for a, b in zip(names, names[1:]):
        joined = f"{a} and {b}"
        if joined in question and wiki.exact_title(joined) is not None:
            out = [x for x in out if x not in (a, b)] + [joined]
    return out


def link_titles(answer, titles):
    """
    Turn the articles the model read into links when it named them without [[ ]]: as **"Ada Lovelace"**, "Emu War",
    *Delhi*, or failing that, the first plain mention of the title. Only exact titles of articles that were read;
    code is left alone. Nothing is removed from the answer except the bold or quotes around a title it links.
    """
    titles = sorted({t for t in titles if t and len(t) >= 3}, key=len, reverse=True)
    if not titles:
        return answer
    parts = re.split(r"(```[\s\S]*?```|`[^`\n]*`)", answer)  # odd entries are code: untouched

    def linked(t):
        return any(re.search(r"\[\[\s*" + re.escape(t) + r"\s*(?:[#|][^\]]*)?\]\]", p) for p in parts[::2])

    q = "[" + LINK_QUOTES + "]"
    for t in titles:
        tt = re.escape(t)
        decorated = re.compile(rf"(?<!\[)(?:\*\*|\*|__)\s*{q}?{tt}{q}?\s*(?:\*\*|\*|__)|{q}\**{tt}\**{q}")
        for i in range(0, len(parts), 2):
            parts[i] = decorated.sub(f"[[{t}]]", parts[i])
        if linked(t):
            continue
        plain = re.compile(rf"(?<![\w\[|#]){tt}(?![\w\]])")
        for i in range(0, len(parts), 2):
            outside = re.split(r"(\[\[[^\]]*\]\])", parts[i])  # not inside another link
            done = False
            for j in range(0, len(outside), 2):
                new, n = plain.subn(f"[[{t}]]", outside[j], count=1)
                if n:
                    outside[j], done = new, True
                    break
            parts[i] = "".join(outside)
            if done:
                break
    return "".join(parts)


CITE_RE = re.compile(r"\[\[\s*([^\]|#]+?)\s*(#[^\]|]*)?(\|[^\]]*)?\]\]")
CODE_SPLIT_RE = re.compile(r"(```[\s\S]*?```|`[^`\n]*`)")  # odd entries after a split are code


PLACEHOLDER_LINK_RE = re.compile(r"[ \t]*\[\[\s*(?:exact\s+)?(?:article\s+)?title\s*\]\]", re.I)
PLACEHOLDER_PREFIX_RE = re.compile(r"\[\[\s*(?:exact\s+)?(?:article\s+)?title\s*:\s*([^\]]+?)\s*\]\]", re.I)
APP_LINK_RE = re.compile(r"[ \t]*\[\[\s*wiki ai\b[^\]]*\]\]", re.I)


def drop_placeholder_links(answer):
    """
    The instructions' own example copied as a citation (seen with qwen3.5:4b): "[[Exact Article Title]]" is dropped,
    "[[Exact Article Title: Mars]]" becomes [[Mars]], and "[[Wiki AI: search result]]" (the app's notes) is dropped.
    """
    answer = PLACEHOLDER_PREFIX_RE.sub(lambda m: f"[[{m.group(1)}]]", answer)
    return APP_LINK_RE.sub("", PLACEHOLDER_LINK_RE.sub("", answer))


def dedupe_links(answer):
    """
    Drop a citation that repeats a link made earlier in the same sentence: "[[Tokyo]]: 14 million (2025) [[Tokyo]]"
    becomes "[[Tokyo]]: 14 million (2025)". Only a citation is dropped ([[X]] before punctuation, another link or the
    end of the line), never a link that is part of the sentence's wording.
    """
    parts = CODE_SPLIT_RE.split(answer)
    for i in range(0, len(parts), 2):
        lines = parts[i].split("\n")
        for k, line in enumerate(lines):
            out, pos, seen = [], 0, set()
            for m in CITE_RE.finditer(line):
                between = line[pos:m.start()]
                if re.search(r"[.!?](\s|$)", between):
                    seen = set()  # a new sentence
                key = (m.group(1).lower(), (m.group(2) or "").lower())
                is_citation = re.match(r"\s*([.,;:!?)]|\[\[|$)", line[m.end():])
                if key in seen and is_citation and not m.group(3):
                    out.append(between.rstrip(" "))
                else:
                    out.append(between + m.group(0))
                    seen.add(key)
                pos = m.end()
            out.append(line[pos:])
            lines[k] = "".join(out)
        parts[i] = "\n".join(lines)
    return "".join(parts)


NUMBER_RE = re.compile(r"\d[\d,.]*\d|\d")
SENTENCE_END_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\[*\"(])")


def _stems(text):
    words = (re.sub(r"'s$", "", w) for w in re.findall(r"[\w'\-]+", text.lower()))
    return {re.sub(r"(ies|es|s|ing|ed)$", "", w) if len(w) > 4 else w
            for w in words if w not in STOPWORDS and len(w) > 2 and not w.isdigit()}


def _numbers(text):
    return {n.replace(",", "").rstrip(".") for n in NUMBER_RE.findall(text)}


def _passages(text):
    """What the model was given, cut into passages of a sentence or two (infobox rows on their own)."""
    out = []
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith(("Article:", "Other sections", "Infobox:", "[", "No exact matches")) \
                or re.match(r"^=+ .* =+$", line):
            continue
        line = re.sub(r"^\d+\. ", "", line)  # a numbered search result
        sentences = SENTENCE_END_RE.split(line)
        chunk = ""
        for sent in sentences:
            if chunk and len(chunk) + len(sent) > 320:
                out.append(chunk)
                chunk = ""
            chunk = (chunk + " " + sent).strip()
        if chunk:
            out.append(chunk)
    return out


LABEL_WORDS_RE = re.compile(r"(?i)\b(?:sources?|see(?: also)?|references?|read more|more|articles?|from|wikipedia|"
                            r"and|cited|citations?)\b")


def source_passages(answer, texts):
    """
    For every [[Title]] in the answer, in order: [title, passage], where the passage is the part of what the model
    was given about that article that best matches the sentence citing it, None when nothing matches well (the UI
    marks it "not found in what the AI read"), or "" when there is no claim to check (a line of links only).
    Shown when the user hovers a citation, so a fact can be checked against the article at a glance.
    """
    out = []
    cache = {}
    for part in CODE_SPLIT_RE.split(answer)[::2]:
        for line in part.split("\n"):
            for m in CITE_RE.finditer(line):
                title = m.group(1).strip()
                # the sentence this link is in (and, for a link that opens a line like "[[Tokyo]]: 14 million", the
                # rest of the line)
                start = max([0] + [e.end() for e in SENTENCE_END_RE.finditer(line[:m.start()])])
                nxt = SENTENCE_END_RE.search(line, m.end())
                sentence = CITE_RE.sub(lambda x: x.group(3)[1:] if x.group(3) else x.group(1),
                                       line[start:nxt.start() if nxt else len(line)])
                if not LABEL_WORDS_RE.sub("", CITE_RE.sub("", line[start:nxt.start() if nxt else len(line)])).strip(
                        " \t*_-|,;:.()[]•"):
                    out.append([title, ""])  # only links ("Source: [[Gold]]", a list of articles): nothing to check
                    continue
                key = next((t for t in texts if t.lower() == title.lower()), None)
                if key is None:
                    out.append([title, None])
                    continue
                if key not in cache:
                    cache[key] = [(p, _stems(p), _numbers(p)) for p in _passages(texts[key])]
                skip = _stems(title)
                claim, nums = _stems(sentence) - skip, _numbers(sentence)
                best, best_score = None, 0
                for p, st, ns in cache[key]:
                    score = len(claim & st) + 3 * len(nums & ns)
                    if score > best_score:
                        best, best_score = p, score
                out.append([title, best if best_score >= 2 else None])
    return out


SPACED_DIGITS_RE = re.compile(r"(?<=\d)[ \u00a0\u2009\u202f](?=\d{3}(?!\d))")


def numbers_not_given(answer, texts, question=""):
    """
    The numbers in the answer (years, sizes, counts; two digits or more) that appear nowhere in what the model was
    given or in the question: a sign it stated a fact the articles don't contain. Rounded or converted figures
    ("8,849 m" from "8,848.86") count too, so this is a measure to compare models, not proof.
    """
    given = _numbers(question)
    for t in texts.values():
        given |= _numbers(t) | _numbers(SPACED_DIGITS_RE.sub("", t))  # "299 792 458" in an article
    text = CITE_RE.sub(" ", "".join(CODE_SPLIT_RE.split(answer)[::2]))  # not the numbers in titles: [[Apollo 11]]
    return sorted(n for n in _numbers(text) if len(n.replace(".", "")) >= 2 and n not in given)


class Session:
    """One question: runs the tool loop and yields UI events."""

    def __init__(self, wiki, settings, model, mode, question, history, page_path, auto_lookup=True,
                 fallback_model=None):
        self.wiki = wiki
        self.model = model
        self.mode = mode  # "native" or "prompted"
        self.fallback_model = fallback_model or model  # used in prompted mode if Ollama refuses tool calls
        self.num_ctx = int(settings.get("num_ctx", 16384))
        self.max_steps = lookup_limit(settings, "max_steps")
        self.app_reads = lookup_limit(settings, "app_reads")
        self.question = question
        self.history = history or []
        self.page_path = page_path
        self.auto_lookup = auto_lookup
        self.reasoning = ollama.is_reasoning_model(model)
        self.searches = []  # [{"query", "used_query", "results": [{"title","path"}]}]
        self.read = {}      # title -> path
        self.tool_calls = 0  # calls the model made (the app's own lookups don't count)
        self.text_calls = 0  # how many of those it wrote as text instead of making a real tool call
        self.results = {}    # (tool, arguments) -> result, to answer a repeated call without running it again
        self.rounds = []    # [{"content", "calls": [{"id", "name", "args", "result", "page"}]}]
        self.page_message = None
        self.fell_back = False   # switched to tools described in the prompt
        self.nudge = False       # the model sent an empty reply: ask it to go on
        self.empty_replies = 0
        self.unmade_plan = None  # its whole reply was a plan to look something up, without the call: ask for it
        self.plan_retries = 0
        self.parse_errors = 0  # Ollama couldn't parse a tool call the model wrote
        self.recreated = False   # the app's tool-enabled copy had been deleted and was made again
        self.read_text = {}  # title -> everything the model was given from that article (for source passages)
        self.snippets = {}   # title -> its search snippet
        self.match = {}      # path -> how much of the search query its best passage covered (0-1)
        # The names the question is about (for follow-ups like "when was she born?", the earlier question's too):
        # their articles get a head start in searches.
        self.entities = join_names(question, proper_names(question), wiki)
        if self.history and refers_back(question):
            self.entities += [n for n in proper_names(self.history[-1].get("q") or "") if n not in self.entities]
        self.focus = keywords(norm_question(question), limit=8)  # what an article read is cut down to
        self.usage = {}          # tokens read and written by the model, and the time each took, over all steps
        self._ids = set()

    @property
    def describe_tools(self):
        """Ollama's stock DeepSeek templates don't tell the model about tools, so the system message must. Other
        models with native tool calls (Qwen) have them described by their own template: saying it twice costs time."""
        return self.mode == "prompted" or ollama.is_deepseek_r1(self.model)

    # -- tools --------------------------------------------------------------
    def search(self, query):
        query = (query or "").strip()[:200]
        tried = {query.lower()}
        hits = self.wiki.lookup_for_model(query, question=self.question, entities=self.entities) if query else []
        used = query
        if query and not hits.whole:  # nothing matched the query as a whole
            # libzim needs every word to match, so loosen the query step by step
            kw = keywords(query)
            candidates = [" ".join(kw[:n]) for n in range(len(kw), 1, -1)]
            candidates += sorted(kw, key=len, reverse=True)[:4]
            named = hits  # articles named by part of the query: keep them on top
            for q2 in candidates:
                if not q2 or q2.lower() in tried:
                    continue
                tried.add(q2.lower())
                looser = self.wiki.lookup_for_model(q2, question=self.question, entities=self.entities)
                if looser:
                    used = q2
                    paths = {h["path"] for h in named}
                    hits = (named + [h for h in looser if h["path"] not in paths])[:8]
                    break
        items = [{"title": h["title"], "path": h["path"]} for h in hits]
        self.searches.append({"query": query, "used_query": used, "results": items})
        for h in hits:
            self.snippets.setdefault(h["title"], h["snippet"])
            self.match.setdefault(h["path"], h.get("match", 1.0))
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
        text, entry = self.wiki.read_for_model(title, section or "", focus=self.focus)
        items = []
        if entry is not None:
            self.read[entry.title] = entry.path
            self.read_text[entry.title] = (self.read_text.get(entry.title, "") + "\n" + text).strip()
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

    def run_tool_once(self, name, args):
        """Run a tool; an exact repeat of an earlier call gets the same result back with a reminder to move on."""
        key = (name, json.dumps(args, sort_keys=True, ensure_ascii=False).lower())
        if key in self.results:
            result, items = self.results[key]
            return prompts.REPEATED_CALL + result, items
        self.results[key] = self.run_tool(name, args)
        return self.results[key]

    def _new_id(self, given=None, prefix="call"):
        """A unique id linking a tool call to its result (the model's own id when it gave one)."""
        cid = given if isinstance(given, str) and given and given not in self._ids else f"{prefix}_{len(self._ids) + 1}"
        while cid in self._ids:
            cid += "_"
        self._ids.add(cid)
        return cid

    def usage_summary(self, steps):
        """Tokens and seconds over the whole question: reading the prompt, and writing (thinking included)."""
        u = self.usage
        return {"steps": steps, "prompt_tokens": u.get("prompt_eval_count", 0),
                "prompt_secs": round(u.get("prompt_eval_duration", 0) / 1e9, 1),
                "output_tokens": u.get("eval_count", 0), "output_secs": round(u.get("eval_duration", 0) / 1e9, 1)}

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
        # Questions that got no answer are in the history only to find what a follow-up is about.
        for h in [h for h in self.history if h.get("q") and h.get("a")][-4:]:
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
        last_result = None
        for rnd in self.rounds:
            msgs += self._round_messages(rnd)
            last_result = msgs[-1]
        final_only = self.tool_calls >= self.max_steps
        if final_only:
            msgs.append({"role": "user", "content": FINAL_ONLY})
        elif self.unmade_plan:
            how = prompts.PLAN_HOW_NATIVE if self.mode == "native" else prompts.PLAN_HOW_PROMPTED
            msgs += [{"role": "assistant", "content": self.unmade_plan},
                     {"role": "user", "content": prompts.PLAN_NOT_MADE.format(how=how)}]
        elif self.nudge:
            msgs.append({"role": "user", "content": prompts.CONTINUE})
        msgs = self.trim(msgs)
        if last_result is not None and not final_only:
            # after trimming, so the reminder itself is never cut
            after = prompts.AFTER_RESULTS if self.mode == "prompted" else prompts.NATIVE_AFTER_RESULTS
            last_result["content"] += "\n\n" + after.format(question=norm_question(self.question))
        return msgs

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
        kw = keywords(self.question, limit=8)
        if len(kw) > 4:  # the four most telling words, in the question's order ("civil war", not "during")
            keep = set(sorted(kw, key=lambda w: -self.wiki.word_weight(w))[:4])
            kw = [w for w in kw if w in keep]
        subject = []
        if self.history and (refers_back(self.question) or len(kw) < 2):
            subject = [w for w in self._subject_words() if w not in kw]
        # the question's own words first, so that loosening a query with no matches drops the subject first
        query = kw[:4 - len(subject)] + subject
        if not query:
            return
        yield "search_wikipedia", {"query": " ".join(query)}, "your question", False
        # Read the best match: search results are ranked by how well their text answers the question (see
        # Wiki.lookup_for_model), which beats picking a title made of the question's words ("Chemical symbol" for
        # "What is the chemical symbol for gold?", "Sink" for "When did the Titanic sink?").
        loosened = bool(self.searches) and self.searches[-1]["used_query"] != self.searches[-1]["query"]
        best = next((hit for hit in (self.searches[-1]["results"][:3] if self.searches and not loosened else [])
                     if hit["title"] not in self.read and not self.wiki.is_disambiguation(hit["path"])
                     and self.match.get(hit["path"], 1.0) >= 0.5), None)  # only a real match is worth reading
        chosen = []
        if best and self.app_reads > 0:
            t = _norm_words(best["title"])
            reason = ("an article named in your question" if t in _norm_words(self.question) else
                      "what the conversation is about" if subject and t in _norm_words(" ".join(subject)) else
                      "the best match for your question")
            chosen.append(best["title"])
            yield "read_article", {"title": best["title"]}, reason, False
        # A question about several things ("Compare Tokyo and Delhi") names several articles: read those too, so the
        # answer doesn't rest on one article and a guess. Names inside a title already read don't count again
        # ("Internet" after "History of the Internet").
        for name in self.entities:
            if len(chosen) >= self.app_reads:
                break
            if any(_norm_words(name) in _norm_words(t) for t in chosen):
                continue
            e = self.wiki.exact_title(name)
            if e is None or e.title in self.read or e.title in chosen or self.wiki.is_disambiguation(e.path):
                continue
            chosen.append(e.title)
            yield "read_article", {"title": e.title}, ("an article named in your question" if name in self.question
                                                       else "what the conversation is about"), False

    # -- main loop ------------------------------------------------------------
    def _fall_back(self):
        """Native tool calls don't work with this model (Ollama refused them, or the model went silent on
        their results): describe the tools in the prompt and keep the whole exchange as plain text instead."""
        self.mode = "prompted"
        self.model = self.fallback_model
        self.reasoning = ollama.is_reasoning_model(self.model)
        self.fell_back = True

    def run(self):
        def ev(**k):
            return json.dumps(k, ensure_ascii=False) + "\n"

        def think_event(new, sent):
            """The Thinking box's text for this step changed: send what was added, or all of it if it changed."""
            return ev(t="think", d=new[len(sent):]) if new.startswith(sent) else ev(t="think_reset", d=new)

        call_id = 0
        for name, args, reason, is_page in self._auto_lookups():
            call_id += 1
            yield ev(t="tool_call", id=call_id, name=name, args=args, auto=True, reason=reason)
            result, items = self.run_tool_once(name, args)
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
            looped, checked_at, reply_tokens = False, 0, 0
            assume_open = None  # decided when the first answer text arrives
            narrating = False   # the reply is describing its lookups: that belongs in Thinking, not the answer
            try:
                # closing() ends the request the moment the loop stops, so Ollama stops writing right away
                replies = contextlib.closing(ollama.chat_stream(self.model, self.messages(), tools, self.num_ctx))
                with replies as chunks:
                    for chunk in chunks:
                        thinking_field += chunk["thinking"]
                        raw += chunk["content"]
                        done_reason = chunk.get("done_reason") or done_reason
                        for k, v in (chunk.get("usage") or {}).items():
                            self.usage[k] = self.usage.get(k, 0) + v
                        reply_tokens += (chunk.get("usage") or {}).get("eval_count", 0)
                        if len(thinking_field) + len(raw) - checked_at >= 400:
                            checked_at = len(thinking_field) + len(raw)
                            if repeating(raw) or repeating(thinking_field):
                                looped = True
                                log.warning("%s was repeating itself; stopped its reply", self.model)
                                raw = trim_loop(raw) if repeating(raw) else raw
                                thinking_field = trim_loop(thinking_field) if repeating(thinking_field) else \
                                    thinking_field
                                break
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
                        if not final_only and not narrating and (
                                calls or looks_like_planning(content) or "<tool_call" in content or "<｜tool" in content):
                            narrating = True
                            if last_draft:  # take back what was shown as the start of an answer
                                yield ev(t="draft", text="")
                                last_draft = None
                        think_all = join_thinking(THINK_TAG_RE.sub("", thinking_field).strip(), tag_think,
                                                  text_before_calls(content) if narrating else "")
                        if think_all != sent_think:
                            yield think_event(think_all, sent_think)
                            sent_think = think_all
                        if not final_only and (TOOLCALL_RE.search(content) or "<｜tool▁calls▁end｜>" in content or
                                               (LOOSE_HINT_RE.search(content) and _loose_spans(content))):
                            break  # a complete tool call written as text: stop, and run it before the model goes on
                        # The first words wait a moment, so an opening like "I will search for..." is never
                        # shown as the start of an answer.
                        if not narrating and not calls and len(content.strip()) >= DRAFT_AFTER \
                                and not might_be_tool_text(content) and content != last_draft:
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
            except ollama.OllamaError as e:
                # Ollama couldn't parse a tool call the model wrote and ended the reply with an error like "EOF"
                # (seen with qwen3.5:4b and 9b): ask again, then switch to tool calls written as text.
                if self.mode != "native" or not TOOL_PARSE_ERROR_RE.search(str(e)) or calls:
                    raise
                self.parse_errors += 1
                log.warning("Ollama couldn't parse %s's tool call (%s); %s", self.model, e,
                            "asking again" if self.parse_errors <= 2 else "switching to plain-text lookups")
                if self.parse_errors > 2:
                    self._fall_back()
                continue

            # stopped by the app (a loop) or by the limit on one reply: it ran on, not out of room
            ran_on = looped or (done_reason == "length" and reply_tokens >= ollama.MAX_REPLY_TOKENS)
            cut_off = done_reason == "length" or looped
            tag_think, content, still_thinking = split_think(raw, bool(assume_open))
            if still_thinking and assume_open and "<think>" not in raw and not cut_off:
                # It never closed its "thinking": it was the reply all along.
                tag_think, content = "", THINK_TAG_RE.sub("", raw)
            thought = join_thinking(THINK_TAG_RE.sub("", thinking_field).strip(), tag_think)
            as_text = not calls
            if not calls and not final_only:
                calls = parse_text_tool_calls(content)
                if calls and "<tool_call>" not in content and "<｜tool▁call▁begin｜>" not in content:
                    calls = calls[:1]  # written into a plan: the later ones were guesses made before any results
                if not calls and not strip_tool_text(content):
                    calls = parse_text_tool_calls(thought)[-1:]  # an empty reply with the call left in its thinking

            nothing = not raw.strip() and not thinking_field.strip()
            if not calls and not cut_off and (nothing or (not content.strip() and not final_only)):
                # No answer and no call: either nothing at all, or only thinking (Qwen 3.5 sometimes thinks "let me
                # search..." or even drafts the answer in its thinking, then stops). The thinking stays in Thinking.
                if nothing and self.mode == "native" and self.rounds and not self.fell_back:
                    # It went silent on lookup results sent as tool messages, which its chat template evidently
                    # can't carry. Send the same exchange again as plain text.
                    log.warning("%s sent nothing after tool results; switching to plain-text lookups", self.model)
                    self._fall_back()
                    continue
                self.empty_replies += 1
                if self.empty_replies <= 2:  # ask again, twice at most
                    self.nudge = True
                    time.sleep(0.3 * self.empty_replies)
                    continue
            # It replied, so the "you sent an empty reply" message is no longer true: don't send it again (it would
            # otherwise follow every later round of results and bury the reminder of the question).
            self.nudge = False
            self.unmade_plan = None

            if calls and not final_only:
                # What it wrote before the call (its plan) goes to Thinking. Text after a call, like a summary of
                # articles it hasn't read yet, was written without the results: it isn't shown or sent back.
                think_all = join_thinking(thought, text_before_calls(content))
                if think_all != sent_think:
                    yield think_event(think_all, sent_think)
                calls = calls[: max(1, self.max_steps - self.tool_calls)][:3]
                rnd = {"content": "", "calls": []}
                for c in calls:
                    name, args = normalize_call(c["name"], c["arguments"])
                    call_id += 1
                    yield ev(t="tool_call", id=call_id, name=name, args=args)
                    result, items = self.run_tool_once(name, args)
                    self.tool_calls += 1
                    self.text_calls += as_text
                    yield ev(t="tool_result", id=call_id, name=name, items=items,
                             summary=self._summary(name, result, items))
                    rnd["calls"].append({"id": self._new_id(c.get("id")), "name": name, "args": args,
                                         "result": result})
                self.rounds.append(rnd)
                continue

            # The model answered (with or without calling tools itself). Nothing it wrote is thrown away: a plan
            # written above an "Answer:" heading moves to Thinking, and the rest is the answer as it is.
            preamble, answer = split_answer_heading(strip_tool_text(content))
            if not final_only and not cut_off and is_unmade_plan(answer):
                # The whole reply was a plan to look something up, and the call never came. A plan never shows as
                # the answer: it goes to Thinking, and the model is asked (twice at most) to make the call or answer.
                think_all = join_thinking(thought, preamble, answer)
                if think_all != sent_think:
                    yield think_event(think_all, sent_think)
                if last_draft:
                    yield ev(t="draft", text="")
                if self.plan_retries < 2:
                    self.plan_retries += 1
                    self.unmade_plan = answer
                    log.info("%s only described a lookup; asking it to make the call or answer", self.model)
                    continue
                thought, preamble, answer = think_all, "", ""  # already in Thinking; a notice replaces the answer
            think_all = join_thinking(thought, preamble)
            if think_all != sent_think:
                yield think_event(think_all, sent_think)
            if answer:  # the model's own answer (not a notice): link the articles it read but didn't cite as links
                answer = dedupe_links(link_titles(drop_placeholder_links(answer), self.read))
            if cut_off and answer:
                answer += "\n\n" + (prompts.RAN_ON_NOTE if ran_on else prompts.CUT_OFF_NOTE)
            elif not answer:
                n = self.tool_calls
                answer = (prompts.NO_ANSWER_RAN_ON if ran_on else prompts.NO_ANSWER_CUT_OFF if cut_off else
                          prompts.NO_ANSWER_OUT_OF_LOOKUPS.format(n=n, s="" if n == 1 else "s") if final_only else
                          prompts.NO_ANSWER_WITH_RESULTS if self.searches or self.read else
                          prompts.NO_ANSWER)
            cited = []
            for t in dict.fromkeys(x.strip() for x in re.findall(r"\[\[([^\]|#]+)", answer)):
                e, exact = self.wiki.find(t)
                if e is not None and exact:
                    cited.append({"title": t, "path": e.path})
            log.info("%s answered (%s mode): %s", self.model, self.mode, self.usage_summary(step))
            yield ev(t="final", text=answer, cited=cited, searches=self.searches,
                     read=[{"title": t, "path": p} for t, p in self.read.items()],
                     tool_calls=self.tool_calls, text_calls=self.text_calls, mode=self.mode, model=self.model,
                     version=__version__, usage=self.usage_summary(step),
                     sources=source_passages(answer, {**self.snippets, **self.read_text}),
                     unsupported_numbers=numbers_not_given(answer, {**self.snippets, **self.read_text},
                                                           f"{self.question} {self.wiki.date}"))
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
