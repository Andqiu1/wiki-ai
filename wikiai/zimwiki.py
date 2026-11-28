"""Reading Wikipedia straight from a Kiwix .zim file: search, article text, and serving pages."""

import html
import math
import re
import threading
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote

from bs4 import BeautifulSoup
from libzim.reader import Archive
from libzim.search import Query, Searcher
from libzim.suggestion import SuggestionSearcher

SKIP_SECTIONS = {
    "references", "notes", "external links", "see also", "further reading",
    "bibliography", "sources", "citations", "footnotes", "notes and references",
    "works cited", "general and cited references", "explanatory notes",
}
FLAVOUR_RANK = {"maxi": 3, "nopic": 2, "mini": 1}


def norm_ws(s):
    s = re.sub(r"\s+", " ", s or "").strip()
    s = re.sub(r"\s+([,.;:!?%)\]])", r"\1", s)
    s = re.sub(r"([(\[])\s+", r"\1", s)
    return s


def strip_tags(s):
    return norm_ws(html.unescape(re.sub(r"<[^>]+>", " ", s or "")))


def clean_snippet(s):
    """Plain text for the model: no tags, no footnote markers like [1] or [citation needed]."""
    s = re.sub(r"(?is)<sup[^>]*>.*?</sup>", "", s or "")
    return norm_ws(re.sub(r"\[(?:\d+|[a-z]|citation needed|note \d+)\]", "", strip_tags(s)))


def safe_snippet(s):
    """Keep <b> highlighting from libzim snippets, escape everything else."""
    s = re.sub(r"<(?!/?b>)[^>]*>", "", s or "")
    parts = re.split(r"(</?b>)", s)
    return "".join(p if p in ("<b>", "</b>") else html.escape(html.unescape(p)) for p in parts)


# Words a question uses for what an article says another way ("tallest mountain" / "the highest mountain").
SYNONYMS = {
    "tallest": ["highest"], "highest": ["tallest"], "tall": ["high", "height"], "high": ["height"],
    "height": ["tall", "high"], "biggest": ["largest"], "largest": ["biggest"], "big": ["large", "size"],
    "smallest": ["least"], "longest": ["length"], "long": ["length"], "born": ["birth"], "die": ["death"],
    "died": ["death"], "invented": ["invention", "inventor"], "invent": ["invention", "inventor"],
    "discovered": ["discovery"], "discover": ["discovery"], "wrote": ["written", "author"], "write": ["author"],
    "painted": ["painting", "painter"], "founded": ["founder", "established"], "built": ["construction"],
    "country": ["state", "nation"], "people": ["population", "inhabitants"], "population": ["inhabitants"],
    "currency": ["money"], "stand": ["abbreviation", "short"], "capital": ["seat"], "end": ["ended", "ending"],
    "moon": ["lunar"], "walk": ["step", "walked", "moonwalk"], "sun": ["solar"], "first": ["earliest"],
}
QUESTION_WORDS = {"what", "which", "who", "whom", "whose", "when", "where", "why", "how", "the", "and", "was", "were",
                  "is", "are", "does", "did", "do", "its", "his", "her", "their", "that", "this", "with", "for", "from",
                  "about", "into", "than", "then", "can", "could", "would", "should", "much", "many", "you", "tell"}
TITLE_STOPWORDS = {"of", "the", "a", "an", "and", "in", "on", "for", "to", "by", "at", "from", "with", "de", "la"}
# What a passage answering a question of this kind tends to say.
QUESTION_CUES = {"why": ["because", "due to", "caused by", "result of", "reason"],
                 "how": ["by ", "through", "using", "process"]}
LINK_RE = re.compile(r'<a\s[^>]*href="([^"]+)"', re.I)
PARA_RE = re.compile(r"(?is)<(p|li|dd)\b[^>]*>(.*?)</\1>")
INFOBOX_RE = re.compile(r'(?is)<table[^>]*class="[^"]*infobox.*?</table>')
ROW_RE = re.compile(r"(?is)<tr\b[^>]*>(.*?)</tr>")


def stem(word):
    word = word.lower()
    return re.sub(r"(ies|es|s|ing|ed)$", "", word) if len(word) > 4 else word


def term_patterns(stems):
    return [re.compile(r"\b" + re.escape(st)) for st in stems]


# ----------------------------------------------------------------------------
# Wikipedia (.zim) access
# ----------------------------------------------------------------------------
class Wiki:
    def __init__(self, path):
        self.path = str(path)
        self.zim = Archive(self.path)
        self.lock = threading.Lock()  # libzim search objects are not shared across threads safely
        self.searcher = Searcher(self.zim) if self.zim.has_fulltext_index else None
        self.suggester = SuggestionSearcher(self.zim) if self.zim.has_title_index else None
        self.title = self.meta("Title") or Path(self.path).stem
        self.date = self.meta("Date") or "unknown date"
        self.name = self.meta("Name") or Path(self.path).stem

    def meta(self, key):
        try:
            return self.zim.get_metadata(key).decode("utf-8", "replace")
        except Exception:
            return ""

    # --- entries -------------------------------------------------------------
    def resolve(self, entry):
        for _ in range(10):
            if not entry.is_redirect:
                return entry
            entry = entry.get_redirect_entry()
        return entry

    def entry(self, path):
        try:
            return self.zim.get_entry_by_path(path)
        except KeyError:
            return None

    def main_entry(self):
        return self.resolve(self.zim.main_entry) if self.zim.has_main_entry else None

    def find(self, title):
        """Article title -> (entry, exact_match). Falls back to the closest title match."""
        t = norm_ws(title.strip().strip("[]").replace("_", " "))
        if not t:
            return None, False
        for cand in dict.fromkeys([t, t[:1].upper() + t[1:]]):
            try:
                return self.resolve(self.zim.get_entry_by_title(cand)), True
            except KeyError:
                pass
            p = cand.replace(" ", "_")
            for path in ([p] if self.zim.has_new_namespace_scheme else [p, "A/" + p]):
                e = self.entry(path)
                if e is not None:
                    return self.resolve(e), True
        best = self.suggest(t, 5)
        for b in best:
            if b["title"].lower() == t.lower():
                return self.entry(b["path"]), True
        if best:
            return self.entry(best[0]["path"]), False
        return None, False

    # --- search ----------------------------------------------------------------
    def suggest(self, q, n=10):
        """Title matches (fast, like the search box on wikipedia.org)."""
        if not q.strip() or self.suggester is None:
            return []
        with self.lock:
            paths = list(self.suggester.suggest(q).get_results(0, n * 2))
        out, seen = [], set()
        for p in paths:
            e = self.entry(p)
            if e is None:
                continue
            r = self.resolve(e)
            if r.path in seen:
                continue
            seen.add(r.path)
            out.append({"title": r.title, "path": r.path})
            if len(out) >= n:
                break
        return out

    def fulltext(self, q, n=20, start=0):
        """Full-text search with snippets. Returns (estimated_total, results)."""
        if not q.strip() or self.searcher is None:
            return 0, []
        with self.lock:
            s = self.searcher.search(Query().set_query(q))
            total = s.get_estimated_matches()
            res = [(r.path, r.title, r.snippet) for r in s.get_results(start, n)]
        return total, [{"path": p, "title": t, "snippet": sn or ""} for p, t, sn in res]

    def count(self, q):
        """About how many articles match a full-text query."""
        if not q.strip() or self.searcher is None:
            return 0
        with self.lock:
            return self.searcher.search(Query().set_query(q)).get_estimated_matches()

    # --- passages: the part of an article that answers a question -------------------
    @lru_cache(maxsize=4096)
    def word_weight(self, word):
        """How telling a word is (inverse document frequency): "the" ~0, "kilimanjaro" high."""
        n = max(self.zim.article_count, 1)
        return math.log((n + 1) / (self.count(word) + 1))

    def terms(self, words):
        """[(patterns, weight)] for the distinct stems of these words, each with its synonyms as alternatives."""
        out, seen = [], set()
        for w in words:
            st = stem(w)
            if len(st) < 2 or st in seen:
                continue
            seen.add(st)
            alts = [st] + [stem(x) for x in SYNONYMS.get(w.lower(), [])]
            out.append((term_patterns(alts), self.word_weight(w.lower())))
        return out

    @lru_cache(maxsize=1024)
    def _paragraphs(self, path):
        """An article as (plain-text paragraph, the articles it links to), infobox rows first. Quick: no full parse."""
        entry = self.entry(path)
        if entry is None:
            return ()
        h = re.sub(r"(?is)<(style|script)[^>]*>.*?</\1>", " ", self.html_of(entry))
        out = []
        box = INFOBOX_RE.search(h)
        if box:
            rows = [clean_snippet(r) for r in ROW_RE.findall(box.group(0))]
            rows = [r for r in rows if 3 < len(r) < 200]
            out += [("; ".join(rows[i:i + 4]), ()) for i in range(0, len(rows), 4)]
        for m in PARA_RE.finditer(h):
            t = clean_snippet(m.group(2))
            if len(t) > 40 and not t.startswith(("^", "↑")):  # a footnote, not the article's text
                links = tuple(dict.fromkeys(unquote(x).split("#")[0].removeprefix("./")
                                            for x in LINK_RE.findall(m.group(2)) if not x.startswith(("#", "http"))))
                out.append((t, links))
            if len(out) >= 400:
                break
        return tuple(out)

    def paragraphs(self, path):
        return tuple(t for t, _ in self._paragraphs(path))

    @staticmethod
    def score_text(text, terms):
        low = text.lower()
        return sum(w for pats, w in terms if any(p.search(low) for p in pats))

    @staticmethod
    def score_passage(text, terms):
        """The terms in a paragraph, plus half again for those found together in one sentence (a sentence that
        says "the tallest building in the world" beats a paragraph that mentions the words far apart)."""
        sc = Wiki.score_text(text, terms)
        if sc:
            sc += 0.5 * max(Wiki.score_text(x, terms) for x in re.split(r"(?<=[.!?;])\s+", text))
        return sc

    def best_passage(self, path, terms, title="", with_links=False):
        """(score, passage) of the paragraph that best matches the terms. Words in the title count for every
        paragraph (an article about Vatican City needn't repeat "Vatican" in the sentence that answers).
        with_links: (score, passage, the articles that passage links to)."""
        best = (0.0, "", ())
        if terms:
            in_title = [(pats, w) for pats, w in terms if any(p.search(title.lower()) for p in pats)]
            # a word in the title counts, but less than a passage that says it
            weighted = [(pats, w * 0.5 if (pats, w) in in_title else w) for pats, w in terms]
            for i, (para, links) in enumerate(self._paragraphs(path)):
                sc = self.score_passage(para, weighted)
                sc += sum(w * 0.5 for pats, w in in_title if not any(p.search(para.lower()) for p in pats))
                sc -= i * 0.002  # earlier paragraphs win ties
                if sc > best[0]:
                    best = (sc, para, links)
        return best if with_links else best[:2]

    @staticmethod
    def excerpt(passage, terms, limit=320):
        """The sentences of a passage that carry the most terms, up to `limit` characters."""
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(\"])", passage)
        if len(passage) <= limit:
            return passage
        scored = sorted(range(len(sentences)), key=lambda i: (-Wiki.score_text(sentences[i], terms), i))
        keep, used = set(), 0
        for i in scored:
            if used + len(sentences[i]) > limit and keep:
                break
            keep.add(i)
            used += len(sentences[i]) + 1
        text = " ".join(sentences[i] for i in sorted(keep))
        return text[:limit] + ("..." if len(text) > limit else "")

    # --- article text for the model ----------------------------------------------
    def html_of(self, entry):
        return bytes(self.resolve(entry).get_item().content).decode("utf-8", "replace")

    def lead(self, entry, limit=300):
        h = re.sub(r"(?is)<(style|script)[^>]*>.*?</\1>", " ", self.html_of(entry))
        for m in re.finditer(r"(?is)<p[^>]*>(.*?)</p>", h):
            text = clean_snippet(m.group(1))
            if len(text) > 40:
                return text[:limit] + ("..." if len(text) > limit else "")
        return ""

    @lru_cache(maxsize=128)
    def sections(self, path):
        """Parse an article into [(level, heading, text)], plus infobox text."""
        entry = self.entry(path)
        soup = BeautifulSoup(self.html_of(entry), "lxml")
        root = soup.select_one("#mw-content-text") or soup.body or soup
        for sel in ["style", "script", "noscript", "sup.reference", "sup.mw-ref", ".mw-editsection",
                    ".navbox", ".navbox-styles", ".hatnote", ".metadata", ".mw-empty-elt", "figure",
                    ".thumb", ".reflist", ".references", ".mw-references-wrap", "table.ambox",
                    ".sistersitebox", ".noprint"]:
            for el in root.select(sel):
                el.decompose()

        infobox_lines = []
        for t in root.select("table.infobox"):
            for tr in t.select("tr"):
                if tr.find_parent("table") is not t:
                    continue  # nested table rows are covered by their parent row
                cells = [norm_ws(c.get_text(" ")) for c in tr.find_all(["th", "td"], recursive=False)]
                cells = [c for c in cells if c]
                if len(cells) == 2:
                    infobox_lines.append(f"{cells[0]}: {cells[1]}")
                elif len(cells) == 1 and tr.find("th", recursive=False):
                    infobox_lines.append(f"[{cells[0]}]")
                elif cells:
                    infobox_lines.append(" | ".join(cells))
            while infobox_lines and infobox_lines[-1].startswith("["):
                infobox_lines.pop()  # drop trailing headers with nothing under them
            t.decompose()

        for t in root.find_all("table"):  # other tables become pipe-separated rows
            rows = []
            for tr in t.find_all("tr")[:40]:
                cells = [norm_ws(c.get_text(" ")) for c in tr.find_all(["th", "td"])]
                if any(cells):
                    rows.append(" | ".join(cells))
            new = soup.new_tag("pre")
            new.string = "\n".join(rows)
            t.replace_with(new)

        sections = [(1, "Introduction", [])]
        skipping = False
        skip_level = 9
        for el in root.find_all(["h2", "h3", "h4", "p", "li", "dd", "pre"]):
            if el.name in ("h2", "h3", "h4"):
                level = int(el.name[1])
                name = norm_ws(el.get_text(" "))
                if skipping and level > skip_level:
                    continue
                skipping = name.lower() in SKIP_SECTIONS
                skip_level = level
                if not skipping:
                    sections.append((level, name, []))
                continue
            if skipping:
                continue
            if el.name != "li" and el.find_parent(["p", "li", "dd", "pre"]):
                continue
            if el.name in ("p", "dd") and el.find_parent(["p", "dd", "pre"]):
                continue
            if el.name == "li":
                parts = [c.get_text() if hasattr(c, "get_text") else str(c)
                         for c in el.children if getattr(c, "name", None) not in ("ul", "ol", "dl")]
                text = norm_ws("".join(parts))
                if text:
                    text = "- " + text
            elif el.name == "pre":
                text = el.get_text().strip()
            else:
                text = norm_ws(el.get_text())
            if text:
                sections[-1][2].append(text)

        out = [(lvl, name, "\n".join(parts)) for lvl, name, parts in sections]
        return out, "\n".join(infobox_lines)

    @staticmethod
    def block(level, name, text):
        if name == "Introduction":
            return text
        bar = "=" * max(2, level)
        return f"{bar} {name} {bar}" + (f"\n{text}" if text else "")

    def is_disambiguation(self, entry):
        """A page listing the different meanings of a name ("Capital may refer to: ...")."""
        entry = self.resolve(entry)
        if entry.title.endswith("(disambiguation)"):
            return True
        secs, _ = self.sections(entry.path)
        opening = secs[0][2][:400] if secs else ""
        return bool(re.search(r"\b(may|can|might) (also )?refer to\b|\bis a list of\b", opening))

    FOCUSED_CHARS = 4500   # an article read for a question: the infobox, the introduction and the sections it's about
    INTRO_CHARS = 2000

    @staticmethod
    def _stem(word):
        return re.sub(r"(ies|es|s|ing|ed)$", "", word) if len(word) > 4 else word

    def _focus_score(self, name, text, stems):
        """How much a section is about the question's words: a word in the heading counts most."""
        name, text = name.lower(), text.lower()
        score = 0
        for st in stems:
            pat = re.compile(r"\b" + re.escape(st))
            score += 4 * bool(pat.search(name)) + min(len(pat.findall(text)), 5)
        return score

    def read_for_model(self, title, section="", read_chars=6000, focus=()):
        """
        An article as text for the model. With `focus` (the question's keywords) it's shorter: the infobox, the
        introduction and the sections that mention those words, in article order, then the names of the rest.
        Shorter prompts are read much faster (a few thousand tokens take DeepSeek 8B tens of seconds).
        """
        entry, exact = self.find(title)
        if entry is None:
            hits = self.suggest(title, 5)
            alt = ", ".join(h["title"] for h in hits) or "none"
            return (f'No article titled "{title}". Closest titles: {alt}. '
                    f"Use search_wikipedia if none of these fit."), None
        secs, infobox = self.sections(entry.path)
        budget = read_chars
        head = f"Article: {entry.title}"
        if not exact:
            head += f'  (closest match for "{title}")'
        if section:
            want = re.sub(r"\s*\(rest\)$", "", section.strip().lower())
            idx = next((i for i, s in enumerate(secs) if s[1].lower() == want), None)
            if idx is None:
                idx = next((i for i, s in enumerate(secs) if want in s[1].lower()), None)
            if idx is None:
                names = ", ".join(s[1] for s in secs)
                return f'{head}\nNo section named "{section}". Sections: {names}', entry
            lvl = secs[idx][0]
            chunk = [secs[idx]]
            for s in secs[idx + 1:] if idx > 0 else []:  # the introduction has no subsections
                if s[0] <= lvl:
                    break
                chunk.append(s)
            body = "\n\n".join(self.block(lv, n, t) for lv, n, t in chunk)
            if len(body) > budget:
                body = body[:budget] + "\n[section truncated]"
            return f"{head}\n\n{body}", entry

        title_words = {self._stem(w) for w in re.findall(r"\w+", entry.title.lower())}
        stems = [st for st in dict.fromkeys(self._stem(w.lower()) for w in focus) if st not in title_words and len(st) > 2]
        if stems:
            return self._focused(head, entry, secs, infobox, stems), entry

        parts, used, rest = [head], len(head), []
        if infobox:
            box = "Infobox:\n" + infobox[:1500]
            parts.append(box)
            used += len(box)
        for lvl, name, text in secs:
            block = self.block(lvl, name, text)
            if used + len(block) <= budget:
                parts.append(block)
                used += len(block)
            elif name == "Introduction" or used < budget * 0.6:
                room = max(500, budget - used)
                parts.append(block[:room] + " [...]")
                used += room
                rest.append(name if name != "Introduction" else "Introduction (rest)")
            else:
                rest.append(name)
        if rest:
            parts.append(f'Other sections (to read one, call read_article with title "{entry.title}" and the '
                         f"section name): " + ", ".join(rest))
        return "\n\n".join(parts), entry

    def _focused(self, head, entry, secs, infobox, stems):
        budget = self.FOCUSED_CHARS
        parts, used = [head], len(head)
        if infobox:
            box = "Infobox:\n" + infobox[:1200]
            parts.append(box)
            used += len(box)
        intro = secs[0][2] if secs and secs[0][1] == "Introduction" else ""
        rest = []
        if intro:
            if len(intro) > self.INTRO_CHARS:
                parts.append(intro[:self.INTRO_CHARS] + " [...]")
                rest.append("Introduction (rest)")
            else:
                parts.append(intro)
            used += min(len(intro), self.INTRO_CHARS)
        others = [(i, s) for i, s in enumerate(secs) if s[1] != "Introduction"]
        scored = sorted(((self._focus_score(s[1], s[2], stems), i) for i, s in others), key=lambda x: (-x[0], x[1]))
        chosen = {}
        for score, i in scored:
            if score <= 0:
                break
            lvl, name, text = secs[i]
            block = self.block(lvl, name, text)
            room = budget - used
            if room < 500:
                break
            if len(block) > room:
                block = block[:room] + " [...]"
            chosen[i] = block
            used += len(block)
        top = min((s[0] for _, s in others), default=2)
        for i, s in others:
            if i in chosen:
                parts.append(chosen[i])
                if chosen[i].endswith(" [...]"):
                    rest.append(f"{s[1]} (rest)")
            elif s[0] == top:  # only the main sections: the list is for finding one to read, and costs time
                rest.append(s[1])
        if rest:
            parts.append(f'Other sections (to read one, call read_article with title "{entry.title}" and the '
                         f"section name): " + ", ".join(rest))
        return "\n\n".join(parts)

    def exact_title(self, title):
        """The article with exactly this title (ignoring case), or None."""
        for cand in dict.fromkeys([title, title[:1].upper() + title[1:], title.title()]):
            try:
                return self.resolve(self.zim.get_entry_by_title(cand))
            except KeyError:
                pass
        for hit in self.suggest(title, 5):
            if hit["title"].lower() == title.lower():
                return self.entry(hit["path"])
        return None

    def key_articles(self, q, limit=2):
        """
        Articles named by part of a query: "Emu" for "emu history Australia", "Ada Lovelace" for "Ada Lovelace
        Bernoulli". A full-text search often ranks the main article on a subject below pages that merely
        repeat the words, so these are put at the top of the results. Longer names win; among single words,
        only the rarest one (the most specific) is used.
        """
        words = re.findall(r"[\w'\-]+", q)
        if len(words) < 2:
            return []  # a one-word query already gets its title matches
        found, used = [], set()
        for size in (3, 2):
            for i in range(len(words) - size + 1):
                if size == len(words) or used & set(range(i, i + size)):
                    continue  # the whole query is handled by the title search; no overlapping names
                e = self.exact_title(" ".join(words[i:i + size]))
                if e is not None:
                    found.append(e)
                    used |= set(range(i, i + size))
        # The rarest word is the query's most specific one ("emu", not "history"): use it if an article has that name.
        singles = [(self.count(w), i, w) for i, w in enumerate(words) if len(w) >= 3]
        if singles:
            _, i, rarest = min(singles)
            e = self.exact_title(rarest) if i not in used else None
            if e is not None:
                found.append(e)
        return found[:limit]

    def lookup_for_model(self, q, n=8, names="", entities=()):
        """
        What the model gets back from search_wikipedia, best first. Candidates: title matches for the whole query,
        articles named by part of it (or by `names`, the question's own wording), full-text hits for the query and
        for its most telling pairs of words, and the articles linked from the best-matching passages of those
        (Wikipedia's own full-text ranking prefers titles that repeat the words: "Red Planet Hotels" for "red
        planet", lists of mountains for "tallest mountain africa"). Each is scored by its best passage, and that
        passage is its snippet, like a web search, so the answer is often right there. "via" says how it was
        found ("title", "name", "text" or "link"); "score" how well it matched. `entities` are the names the question
        is about (capitalised in it: "Ada Lovelace", "Emu War"): their own articles get a head start.
        """
        words = re.findall(r"[\w'\-]+", q)
        terms = self.terms(words)
        if not terms:
            return self._lookup(q, n)
        # The question's other words count too, at half weight: a search for "person walk moon" made for "Who was
        # the first person to walk on the Moon?" should still prefer the passage that says "first".
        have = {stem(w) for w in words}
        extra = [w for w in re.findall(r"[\w'\-]+", names.lower())
                 if w not in QUESTION_WORDS and len(w) > 2 and stem(w) not in have]
        terms += [(pats, w * 0.5) for pats, w in self.terms(extra) if w > 1.0]
        cue = QUESTION_CUES.get((re.findall(r"[a-z]+", names.lower()) or [""])[0])
        if cue:  # "why ...?" is answered by a passage that says "because"
            terms.append((term_patterns(cue), 3.0))
        pool = {}

        def add(entry, via, snippet=""):
            if entry is None:
                return
            e = self.resolve(entry)
            if e.path in pool or e.path.startswith("-/") or not e.title:
                return
            pool[e.path] = {"title": e.title, "path": e.path, "snippet": snippet, "via": via}

        for hit in self._lookup(q, n):
            add(self.entry(hit["path"]), hit["via"], hit["snippet"])
        for e in self.key_articles(names, limit=3) if names else []:
            add(e, "name")
        for w in dict.fromkeys(words):  # each word's own article ("Gold" for "chemical symbol gold atomic")
            if len(w) > 2:
                add(self.exact_title(w), "word")
        entity_bonus, entity_names = {}, []
        for name in entities:
            e = self.exact_title(name)
            if e is not None and self.is_disambiguation(e):
                # a page of meanings ("Red Planet may refer to: Mars, ..."): the first meaning is usually the main one
                first = next((link for _, links in self._paragraphs(self.resolve(e).path) for link in links), None)
                e = self.entry(first) if first else None
            if e is not None:
                add(e, "name")
                # "Ada Lovelace" is what the question is about; "Earth" in "how long does sunlight take to reach
                # Earth?" only sets the scene: the more distinctive the name, the bigger the head start
                weight = sum(self.word_weight(w.lower()) for w in re.findall(r"[\w'\-]+", name)
                             if w.lower() not in TITLE_STOPWORDS)
                entity_bonus[self.resolve(e).path] = min(8.0, 0.6 * weight)
                entity_names.append((name.lower(), min(8.0, 0.6 * weight)))
        top = [w for w, _ in sorted(((w, self.word_weight(w.lower())) for w in dict.fromkeys(words)
                                     if len(w) > 2), key=lambda x: -x[1])][:4]
        for a in range(len(top)):
            for b in range(a + 1, len(top)):
                for r in self.fulltext(f"{top[a]} {top[b]}", 4)[1]:
                    add(self.entry(r["path"]), "part", clean_snippet(r["snippet"])[:250])

        stems = {stem(w) for w in words} | {stem(x) for w in words for x in SYNONYMS.get(w.lower(), [])}

        query_weight = sum(w for _, w in terms[:len(self.terms(words))]) or 1.0

        def score(hit):
            sc, passage, links = self.best_passage(hit["path"], terms, hit["title"], with_links=True)
            # how much of the query the passage (with the title) covers: the app reads a result only if it's real
            covered = sum(w for pats, w in terms[:len(self.terms(words))]
                          if any(p.search((passage + " " + hit["title"]).lower()) for p in pats))
            hit["match"] = covered / query_weight
            if sc <= 0:
                hit["score"], hit["passage"], hit["links"] = 0.0, "", ()
                return 0.0
            # Among articles whose passages match equally, prefer the one the question is about (its title is
            # made of the question's words) and a substantial article over a stub or a list.
            title_words = [t for t in re.findall(r"[\w'\-]+", re.sub(r"\s*\(.*\)$", "", hit["title"]).lower())
                           if t not in TITLE_STOPWORDS]
            if title_words:
                hits = sum(stem(t) in stems for t in title_words)
                sc += 3 * hits / len(title_words) + max(0, hits - 1)  # "History of the Internet" over "Internet"
                if len(have) > 1 and all(st in {stem(t) for t in title_words} for st in have):
                    sc += 3  # every word of the query is in the title
            sc += min(4.0, math.log2(1 + len(self._paragraphs(hit["path"])) / 10))
            if hit["via"] == "name":
                sc += 2
            # the article about a name in the question, or one more specific about it ("History of the Internet")
            sc += entity_bonus.get(hit["path"]) or max(
                (b for name, b in entity_names if re.search(r"\b" + re.escape(name) + r"\b", hit["title"].lower())
                 and not re.search(r"\(", hit["title"])), default=0.0)
            if hit["title"].startswith("List of"):
                sc *= 0.8  # a main article answers better than a list
            if re.search(r"\((disambiguation|name|surname|given name|first name)\)$", hit["title"]):
                sc *= 0.5  # a page of meanings or of people with that name
            if re.search(r"\b(may|can) (also )?refer to\b", passage[:200]):
                sc *= 0.5
            hit["score"], hit["passage"], hit["links"] = sc, passage, links
            return sc

        ranked = sorted(pool.values(), key=lambda h: -score(h))
        for h in ranked[:6]:  # one hop: what the best passages point to
            for link in h["links"][:5]:
                before = len(pool)
                add(self.entry(link), "link")
                if len(pool) > before:
                    score(list(pool.values())[-1])
        ranked = sorted(pool.values(), key=lambda h: -h["score"])[:n]
        best = max((w for _, w in terms), default=0)
        for h in ranked:
            if h["passage"] and h["score"] >= best * 0.99:
                h["snippet"] = self.excerpt(h["passage"], terms)
            elif not h["snippet"]:
                h["snippet"] = self.lead(self.entry(h["path"]), 250)
            del h["passage"], h["links"]
            h.setdefault("match", 0.0)
        return ranked

    def _lookup(self, q, n=8):
        out, seen = [], set()
        for hit in self.suggest(q, 3):
            if hit["path"] in seen:
                continue
            seen.add(hit["path"])
            e = self.entry(hit["path"])
            out.append({"title": hit["title"], "path": hit["path"], "snippet": self.lead(e, 250), "via": "title"})
        for e in self.key_articles(q):
            if e.path not in seen:
                seen.add(e.path)
                out.append({"title": e.title, "path": e.path, "snippet": self.lead(e, 250), "via": "name"})
        _, ft = self.fulltext(q, n)
        for r in ft:
            if len(out) >= n:
                break
            e = self.entry(r["path"])
            if e is None:
                continue
            e = self.resolve(e)
            if e.path in seen:
                continue
            seen.add(e.path)
            out.append({"title": e.title, "path": e.path, "snippet": clean_snippet(r["snippet"])[:250], "via": "text"})
        return out


def find_newest_zim(folder):
    """Pick the newest wikipedia_en_*_YYYY-MM.zim (maxi preferred over nopic over mini)."""
    best, best_key = None, None
    for f in Path(folder).expanduser().glob("*.zim"):
        if Path(str(f) + ".aria2").exists():
            continue  # still downloading
        m = re.match(r"wikipedia_en_(.*?)_?(maxi|nopic|mini)?_(\d{4}-\d{2})\.zim$", f.name)
        if m:
            is_all = m.group(1) == "all"
            key = (is_all, m.group(3), FLAVOUR_RANK.get(m.group(2) or "", 0), f.stat().st_mtime)
        else:
            key = (False, "0000-00", 0, f.stat().st_mtime)
        if best_key is None or key > best_key:
            best, best_key = f, key
    return best
