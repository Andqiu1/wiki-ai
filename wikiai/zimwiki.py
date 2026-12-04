"""Reading Wikipedia straight from a Kiwix .zim file: search, article text, and serving pages."""

import html
import math
import re
import threading
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple
from urllib.parse import unquote

from bs4 import BeautifulSoup
from libzim.reader import Archive
from libzim.search import Query, Searcher
from libzim.suggestion import SuggestionSearcher

from wikiai import search

SKIP_SECTIONS = {
    "references", "notes", "external links", "see also", "further reading",
    "bibliography", "sources", "citations", "footnotes", "notes and references",
    "works cited", "general and cited references", "explanatory notes",
}
FLAVOUR_RANK = {"maxi": 3, "nopic": 2, "mini": 1}
TABLE_ROWS, TABLE_LAST_ROWS = 30, 8  # rows of a table given to the model, and how many of them from its end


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


LINK_RE = re.compile(r'<a\s[^>]*href="([^"]+)"', re.I)
PARA_RE = re.compile(r"(?is)<(p|li|dd)\b[^>]*>(.*?)</\1>")
FIRST_PARAS_RE = re.compile(r"(?is)<p\b[^>]*>(.*?)</p>")
INFOBOX_RE = re.compile(r'(?is)<table[^>]*class="[^"]*infobox.*?</table>')
ROW_RE = re.compile(r"(?is)<tr\b[^>]*>(.*?)</tr>")
STYLE_SCRIPT_RE = re.compile(r"(?is)<(style|script)[^>]*>.*?</\1>")
SMALL_TITLE_WORDS = {"of", "the", "a", "an", "and", "in", "on", "for", "to", "by", "at", "de", "la"}


class Paragraph(NamedTuple):
    """A paragraph of an article as the search scores it."""
    text: str
    low: str          # lowercased once: it is searched for every term of every query
    sentences: tuple  # of `low`
    links: tuple      # paths of the articles it links to
    position: int     # how far down the article it is (0: the opening paragraph; an infobox row counts as 1)


def title_case(text):
    """ "great pyramid of giza" -> "Great Pyramid of Giza": how Wikipedia capitalises a title typed in lowercase."""
    words = text.split()
    return " ".join(w if i and w.lower() in SMALL_TITLE_WORDS else w[:1].upper() + w[1:] for i, w in enumerate(words))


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
        # Caches belong to this file: a new snapshot gets a new Wiki, and the old one's go with it.
        self.count = lru_cache(maxsize=8192)(self._count)
        self.exact_title = lru_cache(maxsize=4096)(self._exact_title)
        self.paragraphs = lru_cache(maxsize=2048)(self._paragraphs)
        self.sections = lru_cache(maxsize=128)(self._sections)
        self.is_disambiguation = lru_cache(maxsize=4096)(self._is_disambiguation)

    clean_snippet = staticmethod(clean_snippet)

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

    def _count(self, q):
        """About how many articles match a full-text query."""
        if not q.strip() or self.searcher is None:
            return 0
        with self.lock:
            return self.searcher.search(Query().set_query(q)).get_estimated_matches()

    def word_weight(self, word):
        """How telling a word is (inverse document frequency): "the" about 1, "kilimanjaro" about 8."""
        return math.log((max(self.zim.article_count, 1) + 1) / (self.count(word) + 1))

    def lookup_for_model(self, query, n=8, question="", entities=()):
        """Search results for the model, best first: see wikiai/search.py."""
        return search.lookup(self, query, n, question, entities)

    # --- an article's text, the quick way (regular expressions, no full parse) ---------
    def _paragraphs(self, path):
        """An article as Paragraphs, infobox rows first."""
        entry = self.entry(path)
        if entry is None:
            return ()
        h = STYLE_SCRIPT_RE.sub(" ", self.html_of(entry))
        found = []  # (text, links, position)
        box = INFOBOX_RE.search(h)
        if box:
            rows = [clean_snippet(r) for r in ROW_RE.findall(box.group(0))]
            rows = [r for r in rows if 3 < len(r) < 200]
            found += [("; ".join(rows[i:i + 4]), (), 1) for i in range(0, len(rows), 4)]
        position = 0
        for m in PARA_RE.finditer(h):
            text = clean_snippet(m.group(2))
            if len(text) > 40 and not text.startswith(("^", "↑")):  # not a footnote
                links = tuple(dict.fromkeys(unquote(x).split("#")[0].removeprefix("./")
                                            for x in LINK_RE.findall(m.group(2)) if not x.startswith(("#", "http"))))
                found.append((text, links, position))
                position += 1
            if len(found) >= 400:
                break
        return tuple(Paragraph(text, text.lower(), tuple(search.SENTENCE_RE.split(text.lower())), links, position)
                     for text, links, position in found)

    def opening(self, entry, limit=400):
        """The first words of an article's text."""
        h = STYLE_SCRIPT_RE.sub(" ", self.html_of(entry))
        out = ""
        for m in FIRST_PARAS_RE.finditer(h):
            out = (out + " " + clean_snippet(m.group(1))).strip()
            if len(out) >= limit:
                break
        return out[:limit]

    def lead(self, entry, limit=300):
        """An article's first real paragraph, as a snippet."""
        h = STYLE_SCRIPT_RE.sub(" ", self.html_of(entry))
        for m in FIRST_PARAS_RE.finditer(h):
            text = clean_snippet(m.group(1))
            if len(text) > 40:
                return text[:limit] + ("..." if len(text) > limit else "")
        return ""

    # --- article text for the model ----------------------------------------------
    def html_of(self, entry):
        return bytes(self.resolve(entry).get_item().content).decode("utf-8", "replace")

    def _sections(self, path):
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
            trs = t.find_all("tr")
            if len(trs) > TABLE_ROWS:  # a long table: its top and its bottom ("largest" and "smallest" are both there)
                trs = trs[:TABLE_ROWS - TABLE_LAST_ROWS] + [None] + trs[-TABLE_LAST_ROWS:]
            rows = []
            for tr in trs:
                if tr is None:
                    rows.append("...")
                    continue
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

    def _is_disambiguation(self, path):
        """A page listing the different meanings of a name ("Capital may refer to: ...")."""
        entry = self.entry(path)
        if entry is None:
            return False
        entry = self.resolve(entry)
        if entry.title.endswith("(disambiguation)"):
            return True
        return bool(re.search(r"\b(may|can|might) (also )?refer to\b", self.opening(entry)))

    FOCUSED_CHARS = 4500   # an article read for a question: the infobox, the introduction and the sections it's about
    INTRO_CHARS = 2000

    @staticmethod
    def _focus_score(name, text, patterns):
        """How much a section is about the question's words: a word in the heading counts most."""
        name, text = name.lower(), text.lower()
        return sum(4 * bool(pat.search(name)) + min(len(pat.findall(text)), 5) for pat in patterns)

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

        # the question's words that the title doesn't already say: those tell the sections apart
        in_title = {search.stem(w) for w in search.words_of(entry.title)}
        words = {search.stem(w): w for w in focus if len(w) > 2 and search.stem(w) not in in_title}
        if words:
            patterns = [re.compile(rf"\b(?:{search.word_pattern(w)})\b") for w in words.values()]
            return self._focused(head, entry, secs, infobox, patterns), entry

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

    def _focused(self, head, entry, secs, infobox, patterns):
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
        scored = sorted(((self._focus_score(s[1], s[2], patterns), i) for i, s in others), key=lambda x: (-x[0], x[1]))
        chosen, chosen_matched = {}, False
        for score, i in scored:
            # Sections that mention the question's words. When none does, the first ones, up to half the room (a
            # short article, or a list whose table is the whole point).
            if score <= 0 and (chosen_matched or used >= budget / 2):
                break
            chosen_matched = chosen_matched or score > 0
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

    # --- articles by name ---------------------------------------------------------
    def _exact_title(self, title, fuzzy=True):
        """
        The article with exactly this title, however it was capitalised ("eiffel tower", "great pyramid of giza"),
        or None. `fuzzy` also asks the title index, which finds odd capitalisations ("iPhone") but is slow.
        """
        for cand in dict.fromkeys([title, title[:1].upper() + title[1:], title_case(title), title.title()]):
            try:
                return self.resolve(self.zim.get_entry_by_title(cand))
            except KeyError:
                pass
        for hit in self.suggest(title, 5) if fuzzy else []:
            if hit["title"].lower() == title.lower():
                return self.entry(hit["path"])
        return None

    def key_articles(self, q, limit=2):
        """
        (name, article) for the articles named by part of a query or question: "Emu" for "emu history Australia",
        "Great Pyramid of Giza" for "who built the great pyramid of giza". A full-text search often ranks the main article on a subject
        below pages that merely repeat the words, so the search adds these itself. Longer names win; among single
        words, only the rarest one (the most specific) is used.
        """
        words = search.words_of(q)
        if len(words) < 2:
            return []  # a one-word query already gets its title matches
        found, used = [], set()
        for size in (4, 3, 2):
            for i in range(len(words) - size + 1):
                span = set(range(i, i + size))
                if size == len(words) or used & span or words[i + size - 1].lower() in SMALL_TITLE_WORDS:
                    continue  # the whole query is handled by the title search; no overlapping names
                name = " ".join(words[i:i + size])
                e = self.exact_title(name, False)
                if e is not None:
                    found.append((name, e))
                    used |= span
        # The rarest word is the query's most specific one ("emu", not "history"): use it if an article has that name.
        singles = [(self.count(w), i, w) for i, w in enumerate(words) if len(w) >= 3]
        if singles:
            _, i, rarest = min(singles)
            e = (self.exact_title(rarest) or self.exact_title(search.singular(rarest))) if i not in used else None
            if e is not None:
                found.append((rarest, e))
        return found[:limit]


def find_newest_zim(folder):
    """Pick the newest wikipedia_en_*_YYYY-MM.zim (maxi preferred over nopic over mini)."""
    best, best_key = None, None
    for f in Path(folder).expanduser().glob("*.zim"):
        if Path(str(f) + ".aria2").exists() or not f.exists():
            continue  # still downloading, or a link to a drive that isn't there
        m = re.match(r"wikipedia_en_(.*?)_?(maxi|nopic|mini)?_(\d{4}-\d{2})\.zim$", f.name)
        if m:
            is_all = m.group(1) == "all"
            key = (is_all, m.group(3), FLAVOUR_RANK.get(m.group(2) or "", 0), f.stat().st_mtime)
        else:
            key = (False, "0000-00", 0, f.stat().st_mtime)
        if best_key is None or key > best_key:
            best, best_key = f, key
    return best
