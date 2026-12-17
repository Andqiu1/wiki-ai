"""
Finding the Wikipedia articles that answer a question (what the model gets back from search_wikipedia).

Wikipedia's own full-text ranking (libzim/Xapian) prefers pages whose titles repeat the words: "Red Planet Hotels"
for "red planet", lists of mountains for "tallest mountain africa". So its results are only a starting pool:

1. `candidates` gathers articles from several directions: titles matching the query, articles named by part of the
   query or of the question, each keyword's own article, full-text hits for the query (also with synonyms, and for
   pairs of its most telling words), and the articles linked from the best passages of the best of those.
2. `rank` scores every candidate by the paragraph of it that best matches the query (`Scorer`), plus what its
   title, its size and the other candidates say about it. That paragraph becomes the result's snippet, like a web
   search, so the answer is often in the results themselves.

`devtools/retrieval_check.py` measures all of this without a model. Change a constant here, run it on both question
sets, and keep the change only if the numbers say so: intuition has been wrong about ranking as often as right.
"""

import math
import re
from dataclasses import dataclass, field

# Words a question uses for what an article says another way ("tallest mountain" / "the highest mountain").
SYNONYMS = {
    "tallest": ["highest"], "highest": ["tallest"], "tall": ["high", "height"], "high": ["height"],
    "height": ["tall", "high"], "biggest": ["largest"], "largest": ["biggest"], "big": ["large", "size"],
    "smallest": ["tiniest"], "longest": ["length"], "long": ["length"], "died": ["death"], "invented": ["invention", "inventor"], "invent": ["invention", "inventor"],
    "discovered": ["discovery"], "discover": ["discovery"], "wrote": ["written", "author"], "write": ["author"],
    "painted": ["painting", "painter"], "founded": ["founder", "established"], "built": ["construction"],
    "country": ["state", "nation"], "people": ["population", "inhabitants"], "population": ["inhabitants"],
    "currency": ["money"], "capital": ["seat"], "end": ["ended", "ending"],
    "moon": ["lunar"], "walk": ["step", "walked", "moonwalk"], "sun": ["solar"], "first": ["earliest"],
    "far": ["distance"], "deep": ["depth"], "deepest": ["depth"], "old": ["age"], "fast": ["speed"],
    "causes": ["caused", "cause"], "cause": ["caused", "causes"], "airplanes": ["aircraft"], "airplane": ["aircraft"],
    "painter": ["painted", "painting"], "author": ["wrote", "written"], "composed": ["composer"],
    "directed": ["director"], "developed": ["developer", "development"], "fly": ["flight", "flying"],
    "found": ["discovered", "discovery"], "spoken": ["language"], "held": ["hosted"], "die": ["death"],
    "stand": ["abbreviation", "short"],
}
# Forms of a word that its stem doesn't cover. Unlike a synonym, these count in a title too.
IRREGULAR = {
    "woman": ["women"], "man": ["men"], "child": ["children"], "begin": ["began", "begun", "beginning"],
    "win": ["won"], "fall": ["fell", "fallen"], "shot": ["shoot", "shooting"], "spoken": ["speak", "spoke"],
    "held": ["hold"], "made": ["make"], "sink": ["sank", "sunk"], "build": ["built"], "built": ["build"],
    "die": ["died"], "died": ["die"], "wrote": ["write", "written"], "write": ["wrote", "written"],
    "born": ["birth"], "fly": ["flew", "flown"], "found": ["find"], "people": ["person"], "person": ["people"],
}
QUESTION_WORDS = {"what", "which", "who", "whom", "whose", "when", "where", "why", "how", "the", "and", "was", "were",
                  "is", "are", "does", "did", "do", "its", "his", "her", "their", "that", "this", "with", "for", "from",
                  "about", "into", "than", "then", "can", "could", "would", "should", "much", "many", "you", "tell"}
TITLE_STOPWORDS = {"of", "the", "a", "an", "and", "in", "on", "for", "to", "by", "at", "from", "with", "de", "la"}
WORD_RE = re.compile(r"[\w'\-]+")
SENTENCE_RE = re.compile(r"(?<=[.!?;])\s+")
NAME_PAGE_RE = re.compile(r"\((disambiguation|name|surname|given name|first name)\)$")

# How much each kind of evidence counts. Word weights (inverse document frequency) run from about 1 ("the") through
# 3.5 ("mountain") to 10 ("stapes"), so a bonus of 3 is worth one ordinary word of the query.
SENTENCE_BONUS = 0.5    # x the weight of the query's words found together in one sentence
LEAD_BONUS = 0.25       # x log2 of how far down the article a paragraph is: the opening usually says the main facts
QUESTION_WORD_SHARE = 0.5  # the question's other words (not in the query), relative to the query's own
TITLE_BONUS = 5.0       # x the share of the query the title covers x the share of the title the query covers
SIZE_BONUS = 3.0        # at most: a substantial article over a stub
NAMED_BONUS = 2.0       # an article named by the question's own wording
LINKED_BONUS = 1.5      # for each of the other best passages that links to it (twice at most)
ENTITY_SHARE = 0.6      # x the word weights of a name the question is about, for that name's article
ENTITY_MAX = 8.0
ENTITY_IN_TITLE = 0.5   # x that head start for a longer title containing the name ("History of the Internet")
LIST_PENALTY = 0.8      # "List of ..." : a main article answers better than a list
MEANINGS_PENALTY = 0.5  # a page of meanings, or of people with that name
POOL_PAIR_HITS = 4      # full-text results taken for each pair of the query's most telling words
MEANINGS = 8            # the meanings of an ambiguous name ("Amazon") that are considered
HOP_FROM = 6            # the best candidates whose passages' links are followed
HOP_LINKS = 5
# Reranking by meaning: the best EMBED_TOP candidates' passages and the question are turned into vectors by a small
# embedding model in Ollama, and each candidate gets EMBED_WEIGHT x how close its passage is to the question. It
# catches what shares no words with the question. Off when EMBED_MODEL is empty or the model isn't installed (the
# search is then as before). nomic-embed-text (274 MB) beat qwen3-embedding:0.6b; weight 100 and the top 10 only both
# lost answers that weight 50 over the top 20 kept.
EMBED_MODEL = "nomic-embed-text"
EMBED_WEIGHT = 50.0
EMBED_TOP = 20
EMBED_CHARS = 1000


def words_of(text):
    return WORD_RE.findall(text)


def singular(word):
    """ "emus" -> "emu", "countries" -> "country": the form an article is titled with."""
    w = word.lower()
    if w.endswith("ies") and len(w) > 4:
        return word[:-3] + "y"
    if w.endswith(("ches", "shes", "sses", "xes", "zes")):
        return word[:-2]
    return word[:-1] if _plural_s(w) else word


def _plural_s(w):
    """Whether a lowercase word ends in a plural "s" ("emus", "wars"; not "class", "virus", "paris", "plus")."""
    if len(w) < 4 or not w.endswith("s") or w.endswith(("ss", "is", "ies", "ches", "shes", "xes", "zes")):
        return False
    return not w.endswith("us") or (len(w) == 4 and w not in ("plus", "thus", "opus", "onus", "anus"))


def stem(word):
    """
    What a word shares with its other forms: "mountains" -> "mountain", "painted" -> "paint", "causes", "caused"
    and "causing" -> "caus", "countries" -> "country". Crude, but the same for every form, which is what counts.
    """
    w = re.sub(r"['’]s$", "", word.lower())
    if not w.isalpha():
        return w
    if _plural_s(w):
        w = w[:-1]  # "emus", "wars"
    if len(w) > 4:
        if w.endswith("ies"):
            w = w[:-3] + "y"
        elif w.endswith(("sses", "ches", "shes", "xes", "zes")):
            w = w[:-2]
        if w.endswith("ing") and len(w) > 6:
            w = w[:-3]
        elif w.endswith("ed") and len(w) > 5:
            w = w[:-2]
        if len(w) > 3 and w[-1] == w[-2] and w[-1] in "bdgmnprt":
            w = w[:-1]  # "stopped" -> "stop"
    if len(w) > 3 and w.endswith("e"):
        w = w[:-1]
    return w


INFLECTIONS = r"(?:s|es|d|ed|ing|ings|er|ers|est|ly|['’]s)?"
RUNNER_UP_RE = re.compile(r"(?:second|third|fourth|fifth|sixth|2nd|3rd|\dth)[- ]$")


def word_pattern(word):
    """
    A regular expression (as text) for a word in any of its forms, and nothing else: "win" finds "wins", "winner"
    and "winning" but not "window" or "wine"; "79" doesn't find "790".
    """
    st = stem(word)
    if not st.isalpha():
        return re.escape(st)
    if st.endswith("y") and len(st) > 2:
        return re.escape(st[:-1]) + r"(?:y|ies|ied|ier|iest|ying|y['’]s)"
    silent_e = "e|" if st != re.sub(r"['’]s$", "", word.lower()) else ""  # only where the stem lost something
    return f"{re.escape(st)}(?:{silent_e}{st[-1]})?{INFLECTIONS}"


@dataclass(frozen=True)
class Term:
    """One word of a query and how telling it is."""
    pattern: re.Pattern  # the word in any form, or one of its synonyms: what a passage may say
    own: re.Pattern      # the word itself in any form: what a title must say ("U.S. state" isn't about a country)
    weight: float
    superlative: bool = False  # "largest": then "the second-largest island" doesn't say which is the largest

    def found(self, lowered):
        if not self.superlative:
            return self.pattern.search(lowered) is not None
        return any(not RUNNER_UP_RE.search(lowered, max(0, m.start() - 8), m.start())
                   for m in self.pattern.finditer(lowered))

    def names(self, lowered_title):
        return self.own.search(lowered_title) is not None


def make_terms(wiki, words, scale=1.0, skip=()):
    """Terms for the distinct stems of these words; `skip` holds stems already covered."""
    out, seen = [], set(skip)
    for w in words:
        st = stem(w)
        if len(st) < 2 or st in seen:
            continue
        seen.add(st)
        forms = dict.fromkeys(word_pattern(x) for x in [w] + IRREGULAR.get(w.lower(), []))
        alternatives = dict.fromkeys(list(forms) + [word_pattern(x) for x in SYNONYMS.get(w.lower(), [])])
        out.append(Term(re.compile(r"\b(?:" + "|".join(alternatives) + r")\b"),
                        re.compile(r"\b(?:" + "|".join(forms) + r")\b"), wiki.word_weight(w.lower()) * scale,
                        superlative=w.lower().endswith("est") or w.lower() in ("most", "least")))
    return out


# "Why ...?" is answered by a passage that says "because".
WHY_TERM = Term(re.compile(r"\b(?:because|due to|caused by|as a result|result of|reason)\b"), re.compile(r"(?!)"), 3.0)


# The kind of answer a question wants, and what a passage that gives it contains: "When did ...?" is answered by a
# passage with a date in it, "How many ...?" by one with a number. Off when ANSWER_KIND_WEIGHT is 0. Weight 4 (2 did
# about as well) with the rerank below: see devtools/results/2026-12-16_retrieval-check_rerank.txt.
ANSWER_KIND_WEIGHT = 4.0
MONTHS = r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
DATE_RE = re.compile(r"\b(?:1[0-9]{3}|20[0-9]{2})s?\b|\b" + MONTHS + r"\b|\bcentury\b|\b\d+ (?:bc|ad|bce|ce)\b")
NUMBER_RE = re.compile(r"\b\d[\d,.]*\b|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|twelve|hundred|thousand"
                       r"|million|billion|dozen)\b")
WHEN_RE = re.compile(r"^\s*(?:when\b|(?:in |during )?(?:what|which) (?:year|decade|century|date|month)\b|"
                     r"how long ago\b)", re.I)
HOW_MANY_RE = re.compile(r"^\s*(?:how (?:many|much|tall|high|long|far|deep|big|large|old|fast|heavy|wide)\b|"
                         r"(?:what|which) (?:is|was|are|were) (?:the )?(?:population|height|length|area|size|depth|"
                         r"distance|speed|weight|age|number|elevation|capacity|width|temperature)\b)", re.I)


def answer_kind_term(question):
    """A term for the kind of answer the question wants, or None."""
    if ANSWER_KIND_WEIGHT <= 0:
        return None
    if WHEN_RE.search(question):
        return Term(DATE_RE, re.compile(r"(?!)"), ANSWER_KIND_WEIGHT)
    if HOW_MANY_RE.search(question):
        return Term(NUMBER_RE, re.compile(r"(?!)"), ANSWER_KIND_WEIGHT)
    return None


def score_text(lowered, terms):
    return sum(t.weight for t in terms if t.found(lowered))


def score_paragraph(par, terms, given=0.0):
    """
    The weight of the terms in a paragraph, plus SENTENCE_BONUS again for those found together in one sentence (a
    sentence that says "the tallest building in the world" beats a paragraph that mentions the words far apart).
    `given` is the weight of terms the article's title already supplies: they count as said in every sentence.
    """
    found = [t for t in terms if t.found(par.low)]
    total = given + sum(t.weight for t in found)
    if len(found) < 2 or len(par.sentences) == 1:
        return total * (1 + SENTENCE_BONUS)
    return total + SENTENCE_BONUS * (given + max(score_text(s, found) for s in par.sentences))


def excerpt(passage, terms, limit=320):
    """The sentences of a passage that carry the most terms, up to `limit` characters."""
    if len(passage) <= limit:
        return passage
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(\"])", passage)
    order = sorted(range(len(sentences)), key=lambda i: (-score_text(sentences[i].lower(), terms), i))
    keep, used = set(), 0
    for i in order:
        if used + len(sentences[i]) > limit and keep:
            break
        keep.add(i)
        used += len(sentences[i]) + 1
    text = " ".join(sentences[i] for i in sorted(keep))
    return text[:limit] + ("..." if len(text) > limit else "")


def title_words(title):
    """The words of a title that say what it's about: no "of", "the", and nothing in brackets."""
    return [w for w in words_of(re.sub(r"\s*\(.*\)$", "", title).lower()) if w not in TITLE_STOPWORDS]


@dataclass
class Candidate:
    title: str
    path: str
    via: str               # how it was found: "title", "name", "word", "text", "part" or "link"
    snippet: str = ""      # libzim's own snippet, used when no passage of the article matches
    alias: str = ""        # the name it was found under, when that isn't its title ("smallest country": a redirect)
    score: float = 0.0
    match: float = 0.0     # the share of the query its best passage (with its title) covers, 0 to 1
    passage: str = ""
    links: tuple = field(default=(), repr=False)
    closeness: float = 0.0  # cosine of its passage and the question (when reranking by meaning)

    def as_result(self):
        return {"title": self.title, "path": self.path, "snippet": self.snippet, "via": self.via,
                "score": self.score, "match": self.match}


class Scorer:
    """Scores articles against one query (see the module's docstring)."""

    def __init__(self, wiki, query, question="", entities=()):
        self.wiki = wiki
        self.words = words_of(query)
        self.query_terms = make_terms(wiki, self.words)
        self.query_weight = sum(t.weight for t in self.query_terms) or 1.0
        self.query_stems = {stem(w) for w in self.words}
        # The question's other words count too, for less: a search for "person walk moon" made for "Who was the
        # first person to walk on the Moon?" should still prefer the passage that says "first".
        extra = [w for w in words_of(question.lower()) if w not in QUESTION_WORDS and len(w) > 2]
        self.terms = self.query_terms + [t for t in make_terms(wiki, extra, QUESTION_WORD_SHARE, self.query_stems)
                                         if t.weight > QUESTION_WORD_SHARE]
        if question.lstrip().lower().startswith("why"):
            self.terms.append(WHY_TERM)
        kind = answer_kind_term(question)
        if kind:
            self.terms.append(kind)
        self.entity_bonus = {}   # path -> head start for the article of a name the question is about
        self.entity_names = []   # (name, head start): for titles that contain the name ("History of the Internet")
        self.linked = {}         # path -> how many of the other best passages link to it
        self._entities = entities

    def entity_articles(self):
        """(name, article) for the names the question is about; works out each one's head start."""
        out = []
        for name in self._entities:
            entry = self.wiki.exact_title(name)
            if entry is None:
                continue
            entries = [entry]
            if self.wiki.is_disambiguation(entry.path):
                # A page of meanings ("Amazon may refer to: the rainforest, the river, the company..."): each of the
                # first few is a candidate, and the passages decide which one the question is about.
                links = dict.fromkeys(link for par in self.wiki.paragraphs(entry.path) for link in par.links)
                entries = [e for e in map(self.wiki.entry, list(links)[:MEANINGS]) if e is not None]
            # "Ada Lovelace" is what the question is about; "Earth" in "how long does sunlight take to reach
            # Earth?" only sets the scene: the more distinctive the name, the bigger the head start
            weight = sum(self.wiki.word_weight(w.lower()) for w in words_of(name) if w.lower() not in TITLE_STOPWORDS)
            bonus = min(ENTITY_MAX, ENTITY_SHARE * weight)
            self.entity_names.append((name.lower(), bonus))
            for e in entries:
                e = self.wiki.resolve(e)
                self.entity_bonus[e.path] = bonus
                out.append((name, e))
        return out

    def best_passage(self, cand):
        """(score, paragraph, share of the query covered) for the paragraph of an article that matches best."""
        title = f"{cand.title} {cand.alias}".lower()
        in_title = [t for t in self.terms if t.names(title)]
        rest = [t for t in self.terms if t not in in_title]
        given = sum(t.weight for t in in_title)
        best_score, best = 0.0, None
        for par in self.wiki.paragraphs(cand.path):
            sc = score_paragraph(par, rest, given) - LEAD_BONUS * math.log2(1 + par.position)
            if sc > best_score:
                best_score, best = sc, par
        if best is None:
            return 0.0, None, 0.0
        covered = sum(t.weight for t in self.query_terms if t in in_title or t.found(best.low))
        return best_score, best, covered / self.query_weight

    def title_bonus(self, title):
        """An article whose title is made of the query's words is about what was asked: "Tide" for "causes tides",
        "History of the Internet" over "Internet" for "history internet"."""
        recall = sum(t.weight for t in self.query_terms if t.names(" ".join(title_words(title)))) / self.query_weight
        return TITLE_BONUS * self.title_precision(title) * recall

    def title_precision(self, title):
        """The share of a title's words that are the query's ("List of" aside)."""
        words = [w for w in title_words(title) if w != "list"]
        return sum(any(t.names(w) for t in self.query_terms) for w in words) / len(words) if words else 0.0

    def score(self, cand):
        sc, par, cand.match = self.best_passage(cand)
        cand.passage, cand.links = (par.text, par.links) if par else ("", ())
        if sc > 0:
            sc += max(self.title_bonus(cand.title), self.title_bonus(cand.alias))
            sc += min(SIZE_BONUS, math.log2(1 + len(self.wiki.paragraphs(cand.path)) / 10))
            if cand.via == "name":
                sc += NAMED_BONUS
            sc += self.entity_bonus.get(cand.path) or ENTITY_IN_TITLE * max(
                (b for name, b in self.entity_names if "(" not in cand.title
                 and re.search(r"\b" + re.escape(name) + r"\b", cand.title.lower())), default=0.0)
            sc += LINKED_BONUS * min(2, self.linked.get(cand.path, 0))
            if cand.title.startswith("List of"):
                if not cand.alias and self.title_precision(cand.title) < 0.6:
                    sc *= LIST_PENALTY  # unless it lists the very thing asked ("List of time zones by country")
            elif NAME_PAGE_RE.search(cand.title) or self.wiki.is_disambiguation(cand.path):
                sc *= MEANINGS_PENALTY
        cand.score = sc
        return sc


def full_text_queries(wiki, words):
    """
    The full-text searches made for a query, as (query, results wanted, via): the query itself, the query with each
    word's synonyms as alternatives ("(tallest OR highest) mountain africa"), and pairs of its most telling words.
    libzim needs every word of a query to match, and a question's words are rarely all in the answer.
    """
    query = " ".join(words)
    out = [(query, 8, "text")]
    with_synonyms = " ".join(f"({' OR '.join([w] + SYNONYMS[w.lower()])})" if w.lower() in SYNONYMS else w
                             for w in words)
    if with_synonyms != query:
        out.append((with_synonyms, 6, "text"))
    telling = sorted((w for w in dict.fromkeys(words) if len(w) > 2), key=lambda w: -wiki.word_weight(w.lower()))[:4]
    if len(telling) > 2:  # with two words the pair is the query
        out += [(f"{a} {b}", POOL_PAIR_HITS, "part") for i, a in enumerate(telling) for b in telling[i + 1:]]
    return out


class Pool(dict):
    """The candidates found so far, by path."""

    def __init__(self, wiki):
        super().__init__()
        self.wiki = wiki

    def add(self, entry, via, snippet="", alias=""):
        """Add an article (given as an entry or a path) unless it's already there. Returns the new candidate."""
        if isinstance(entry, str):
            entry = self.wiki.entry(entry)
        if entry is None:
            return None
        entry = self.wiki.resolve(entry)
        if entry.path in self or entry.path.startswith("-/") or not entry.title:
            return None
        if alias.lower() == entry.title.lower():
            alias = ""
        self[entry.path] = Candidate(entry.title, entry.path, via, snippet, alias)
        return self[entry.path]


def candidates(wiki, query, question, scorer):
    """Articles that might answer the query, before ranking: see the module's docstring."""
    pool = Pool(wiki)
    words = scorer.words
    for hit in wiki.suggest(query, 3):
        pool.add(hit["path"], "title")
    named = wiki.key_articles(query) + (wiki.key_articles(question, limit=3) if question else [])
    for name, entry in named + scorer.entity_articles():
        pool.add(entry, "name", alias=name)
    for w in dict.fromkeys(words):  # each word's own article ("Gold" for "chemical symbol gold atomic")
        if len(w) > 2:
            pool.add(wiki.exact_title(w) or wiki.exact_title(singular(w)), "word", alias=w)
    for text, wanted, via in full_text_queries(wiki, words):
        for r in wiki.fulltext(text, wanted)[1]:
            pool.add(r["path"], via, wiki.clean_snippet(r["snippet"])[:250])
    return pool


def _embed_texts(question, cands):
    """The texts to embed, in the form each model was trained on."""
    docs = [f"{c.title}: {c.passage[:EMBED_CHARS]}" for c in cands]
    if EMBED_MODEL.startswith("nomic-embed"):
        return [f"search_query: {question}"] + [f"search_document: {d}" for d in docs]
    if EMBED_MODEL.startswith("qwen3-embedding"):
        return [f"Instruct: Given a question, retrieve Wikipedia passages that answer it\nQuery: {question}"] + docs
    return [question] + docs


def rerank(cands, question):
    """Adds EMBED_WEIGHT x the closeness (cosine) of each candidate's passage to the question. Nothing changes if
    the embedding model can't be reached."""
    from wikiai import ollama
    cands = [c for c in cands if c.passage and c.score > 0]
    if len(cands) < 2:
        return
    vectors = ollama.embed(EMBED_MODEL, _embed_texts(question, cands))
    if not vectors:
        return
    q = vectors[0]
    for cand, v in zip(cands, vectors[1:]):
        cand.closeness = sum(a * b for a, b in zip(q, v))
        cand.score += EMBED_WEIGHT * cand.closeness


class Results(list):
    """Search results, best first: [{"title", "path", "snippet", "via", "score", "match"}]."""
    whole = False  # an article matched the query as a whole (its title, or every word in its text)


def lookup(wiki, query, n=8, question="", entities=()):
    """
    Search results for the model. `question` is the user's own wording (its other words help choose the passage),
    `entities` the names it is about ("Ada Lovelace", "Emu War"): their own articles get a head start.
    """
    scorer = Scorer(wiki, query, question, entities)
    pool = candidates(wiki, query, question, scorer)
    whole = any(c.via in ("title", "text") for c in pool.values())
    for cand in pool.values():
        scorer.score(cand)
    # One hop: the articles that the best passages point to. An article several of them link to is probably what
    # they are all talking about ("Mount Kilimanjaro" in passages about the highest mountain in Africa).
    best = sorted(pool.values(), key=lambda c: -c.score)[:HOP_FROM]
    for cand in best:
        for link in cand.links[:HOP_LINKS]:
            entry = wiki.entry(link)
            if entry is None:
                continue
            path = wiki.resolve(entry).path
            if path != cand.path:
                scorer.linked[path] = scorer.linked.get(path, 0) + 1
            pool.add(entry, "link")
    for path in scorer.linked:
        if path in pool:
            scorer.score(pool[path])
    if EMBED_MODEL:
        rerank(sorted(pool.values(), key=lambda c: -c.score)[:EMBED_TOP], question or query)
    ranked = sorted(pool.values(), key=lambda c: -c.score)[:n]
    strongest = max((t.weight for t in scorer.terms), default=0.0)
    for cand in ranked:
        if cand.passage and cand.score >= strongest:
            cand.snippet = excerpt(cand.passage, scorer.terms)
        elif not cand.snippet:
            cand.snippet = wiki.lead(wiki.entry(cand.path), 250)
    results = Results(c.as_result() for c in ranked)
    results.whole = whole
    return results
