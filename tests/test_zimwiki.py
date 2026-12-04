"""What the model gets back from the Wikipedia tools."""


import pytest

from wikiai import search
from wikiai.zimwiki import Paragraph, find_newest_zim


def test_search_puts_title_matches_first(wiki):
    hits = wiki.lookup_for_model("Charles Babbage")
    assert hits[0]["title"] == "Charles Babbage"
    assert "polymath" in hits[0]["snippet"]
    assert all(h["snippet"] for h in hits)
    assert len({h["path"] for h in hits}) == len(hits)


def test_snippets_have_no_footnote_markers(wiki):
    hits = wiki.lookup_for_model("Ada Lovelace")
    assert hits[0]["title"] == "Ada Lovelace" and "mathematician and writer" in hits[0]["snippet"]
    assert not any("[1]" in h["snippet"] for h in hits)


def test_article_named_in_the_query_comes_first(wiki):
    """Full-text ranking alone puts "Emu" below pages that repeat the words more often."""
    assert [r["title"] for r in wiki.fulltext("emu history Australia", 8)[1]][-1] == "Emu"
    hits = wiki.lookup_for_model("emu history Australia")
    assert hits[0]["title"] == "Emu" and {h["title"] for h in hits[1:3]} == {"Emu Plains", "Emu War"}
    assert hits[0]["via"] == "name" and "flightless bird" in hits[0]["snippet"]


@pytest.mark.parametrize("query,first", [
    ("Ada Lovelace Bernoulli", "Ada Lovelace"),   # a two-word name inside the query
    ("ada lovelace notes", "Ada Lovelace"),       # whatever its capitals
    ("emu war Australia 1932", "Emu War"),        # the longer name wins over "Emu"
    ("history of the internet packet", "History of the Internet"),
])
def test_names_inside_a_query(wiki, query, first):
    assert wiki.lookup_for_model(query)[0]["title"] == first


def test_a_common_word_does_not_drag_in_its_article(wiki):
    # "history" has no article here, but even where one exists only the rarest word's article is added
    assert wiki.key_articles("zebra history") == []
    assert [(name, e.title) for name, e in wiki.key_articles("emu history Australia")] == [("emu", "Emu")]


def test_search_is_full_text(wiki):
    titles = [h["title"] for h in wiki.lookup_for_model("Bernoulli")]
    assert "Ada Lovelace" in titles


def test_read_full_article(wiki):
    text, entry = wiki.read_for_model("Ada Lovelace")
    assert entry.title == "Ada Lovelace"
    assert text.startswith("Article: Ada Lovelace")
    assert "Infobox:" in text and "Born: Augusta Ada Byron" in text
    assert "== Work ==" in text and "Note G" in text
    assert "References" not in text and "See also" not in text and "Navbox" not in text
    assert "[1]" not in text  # footnote markers removed


def test_read_follows_redirects(wiki):
    text, entry = wiki.read_for_model("Lovelace")
    assert entry.title == "Ada Lovelace"


def test_long_article_lists_other_sections_with_tool_instructions(wiki):
    text, entry = wiki.read_for_model("Long Article")
    assert len(text) < 7000
    tail = text.rsplit("\n\n", 1)[-1]
    assert "read_article" in tail and "Topic 12" in tail
    assert "<read>" not in text and "<search>" not in text  # the old text-tag syntax must not leak back in


def test_read_for_a_question_keeps_the_sections_it_is_about(wiki):
    full, _ = wiki.read_for_model("Long Article")
    text, _ = wiki.read_for_model("Long Article", focus=["steam", "locomotives", "article"])
    assert len(text) < len(full) and len(text) <= wiki.FOCUSED_CHARS + 600
    assert "== Topic 9 ==" in text and "Steam locomotives pulled" in text
    assert "Lead paragraph of a very long article" in text  # the introduction always comes first
    tail = text.rsplit("\n\n", 1)[-1]
    assert "read_article" in tail and "Topic 1," in tail and "Topic 9" not in tail


def test_read_for_a_question_about_nothing_in_the_article_reads_it_as_usual(wiki):
    assert wiki.read_for_model("Long Article", focus=["long", "article"])[0] == wiki.read_for_model("Long Article")[0]


def test_disambiguation_pages_are_recognised(wiki):
    assert wiki.is_disambiguation(wiki.find("Mercury")[0].path)
    assert not wiki.is_disambiguation(wiki.find("Mercury (planet)")[0].path)
    assert not wiki.is_disambiguation(wiki.find("Ada Lovelace")[0].path)


def test_missing_article_points_to_search(wiki):
    text, entry = wiki.read_for_model("Qwertyuiop Zxcvbnm")
    assert entry is None
    assert "search_wikipedia" in text and "<search>" not in text


def test_read_one_section(wiki):
    text, _ = wiki.read_for_model("Ada Lovelace", "Biography")
    assert "== Biography ==" in text and "=== Childhood ===" in text and "=== Adult years ===" in text
    assert "Note G" not in text


def test_read_section_by_partial_name(wiki):
    text, _ = wiki.read_for_model("Ada Lovelace", "adult")
    assert "In 1835 she married" in text


@pytest.mark.parametrize("name", ["Introduction", "introduction (rest)"])
def test_read_introduction_section_only(wiki, name):
    text, _ = wiki.read_for_model("Long Article", name)
    assert "Lead paragraph" in text
    assert "Topic 1" not in text


def test_unknown_section_lists_the_sections(wiki):
    text, _ = wiki.read_for_model("Ada Lovelace", "Legacy")
    assert 'No section named "Legacy"' in text and "Biography" in text and "Work" in text


def test_closest_title_is_marked(wiki):
    text, entry = wiki.read_for_model("Ada Lovelac")
    assert entry is not None and entry.title == "Ada Lovelace"
    assert 'closest match for "Ada Lovelac"' in text


def test_find_is_case_and_underscore_tolerant(wiki):
    for t in ("ada lovelace", "Ada_Lovelace", "[[Ada Lovelace]]", "  Ada   Lovelace "):
        e, exact = wiki.find(t)
        assert e is not None and e.title == "Ada Lovelace" and exact, t


def test_newest_zim_is_preferred(tmp_path):
    for name in ("wikipedia_en_all_maxi_2025-08.zim", "wikipedia_en_all_nopic_2026-06.zim",
                 "wikipedia_en_all_maxi_2026-06.zim", "wikipedia_en_100_maxi_2026-09.zim"):
        (tmp_path / name).write_bytes(b"x")
    (tmp_path / "wikipedia_en_all_maxi_2026-10.zim").write_bytes(b"x")
    (tmp_path / "wikipedia_en_all_maxi_2026-10.zim.aria2").write_bytes(b"x")  # still downloading
    assert find_newest_zim(tmp_path).name == "wikipedia_en_all_maxi_2026-06.zim"


def test_search_shows_the_passage_that_matches(wiki):
    hits = wiki.lookup_for_model("steam locomotives")
    long = next(h for h in hits if h["title"] == "Long Article")
    assert "Steam locomotives pulled the first trains" in long["snippet"]
    assert long["match"] == 1.0


def _paragraph(text):
    return Paragraph(text, text.lower(), tuple(search.SENTENCE_RE.split(text.lower())), (), 0)


def test_question_words_match_what_articles_say_another_way(wiki):
    terms = search.make_terms(wiki, ["tallest", "mountain"])
    assert search.score_text("it is the highest mountain in africa", terms) == sum(t.weight for t in terms)


def test_sentence_holding_every_word_beats_words_far_apart(wiki):
    terms = search.make_terms(wiki, ["tallest", "building", "world"])
    together = _paragraph("It is the tallest building in the world. It opened in 2010.")
    apart = _paragraph("The tallest tree is here. A building stands nearby. The world is big.")
    assert search.score_paragraph(together, terms) > search.score_paragraph(apart, terms)


def test_an_article_named_by_the_query_beats_one_that_mentions_it(wiki):
    # "Tide" for "causes tides", not a page that happens to say both words
    scorer = search.Scorer(wiki, "emu war")
    assert scorer.title_bonus("Emu War") > scorer.title_bonus("Emu") > scorer.title_bonus("Emu Plains") > 0
    assert scorer.title_bonus("Sydney") == 0


def test_titles_typed_in_lowercase_are_found(wiki):
    assert wiki.exact_title("ada lovelace").title == "Ada Lovelace"
    assert wiki.exact_title("history of the internet").title == "History of the Internet"
    assert wiki.exact_title("no such article anywhere") is None


def test_a_name_in_the_question_gives_its_article_a_head_start(wiki):
    hits = wiki.lookup_for_model("history internet", question="Tell me the history of the Internet",
                                 entities=["Internet"])
    assert hits[0]["title"] == "History of the Internet"


def test_words_match_their_own_forms_and_nothing_else(wiki):
    def matches(word, text):
        return search.make_terms(wiki, [word])[0].found(text)
    assert matches("win", "she wins") and matches("win", "the winner") and not matches("win", "a window")
    assert matches("tides", "the tide") and matches("causes", "caused by") and matches("emus", "an emu")
    assert matches("countries", "a country") and matches("fly", "it flies") and not matches("79", "790")
    assert matches("woman", "the first women")  # an irregular form


def test_the_runner_up_is_not_the_answer_to_a_superlative(wiki):
    largest = search.make_terms(wiki, ["largest"])[0]
    assert largest.found("it is the largest island") and largest.found("the world's largest")
    assert not largest.found("the second-largest island") and not largest.found("the 4th largest lake")


def test_synonyms_count_in_a_passage_but_not_in_a_title(wiki):
    country = search.make_terms(wiki, ["country"])[0]
    assert country.found("the smallest sovereign state") and not country.names("u.s. state")
    assert country.names("list of countries by area")
