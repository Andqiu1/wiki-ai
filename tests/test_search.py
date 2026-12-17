"""wikiai/search.py: the kind of answer a question wants, and reranking by meaning (with a fake embedding model)."""

import pytest

from wikiai import ollama, search


@pytest.mark.parametrize("question, kind", [
    ("When did the Titanic sink?", "date"), ("In what year was the Analytical Engine designed?", "date"),
    ("How many people live in Tokyo?", "number"), ("What is the population of Japan?", "number"),
    ("How tall is Mount Everest?", "number"), ("Who was Ada Lovelace?", None), ("Where is Sydney?", None),
])
def test_answer_kind(monkeypatch, question, kind):
    monkeypatch.setattr(search, "ANSWER_KIND_WEIGHT", 3.0)
    term = search.answer_kind_term(question)
    assert (None if term is None else "date" if term.pattern is search.DATE_RE else "number") == kind
    monkeypatch.setattr(search, "ANSWER_KIND_WEIGHT", 0.0)
    assert search.answer_kind_term(question) is None


def test_dates_and_numbers_in_passages():
    assert search.DATE_RE.search("it sank on 15 april 1912") and search.DATE_RE.search("in the 1840s")
    assert not search.DATE_RE.search("a mountain 5,895 metres high")
    assert search.NUMBER_RE.search("5,895 metres") and search.NUMBER_RE.search("two million people")


def test_rerank_by_meaning_moves_the_closest_passage_up(wiki, monkeypatch):
    calls = []

    def fake_embed(model, texts, timeout=30):
        calls.append((model, texts))
        # the question, then one vector per passage: the one about the war is the closest
        return [[1.0, 0.0]] + [[1.0, 0.0] if t.startswith("search_document: Emu War:") else [0.0, 1.0] for t in texts[1:]]

    monkeypatch.setattr(ollama, "embed", fake_embed)
    plain = [r["title"] for r in wiki.lookup_for_model("emu australia", question="What happened with emus in 1932?")]
    monkeypatch.setattr(search, "EMBED_MODEL", "nomic-embed-text")
    monkeypatch.setattr(search, "EMBED_WEIGHT", 1000.0)
    ranked = [r["title"] for r in wiki.lookup_for_model("emu australia", question="What happened with emus in 1932?")]
    assert ranked[0] == "Emu War" and "Emu War" in plain
    model, texts = calls[0]
    assert model == "nomic-embed-text" and texts[0] == "search_query: What happened with emus in 1932?"
    assert all(t.startswith("search_document: ") for t in texts[1:])


def test_rerank_does_nothing_without_the_model(wiki, monkeypatch):
    plain = wiki.lookup_for_model("emu australia")
    monkeypatch.setattr(ollama, "embed", lambda model, texts, timeout=30: None)
    monkeypatch.setattr(search, "EMBED_MODEL", "nomic-embed-text")
    assert wiki.lookup_for_model("emu australia") == plain
