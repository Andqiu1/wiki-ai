"""The question-answering loop, with a scripted model standing in for DeepSeek."""

import json

import pytest

from conftest import SETTINGS, events, stream
from wikiai import agent, ollama, prompts
from wikiai.agent import Session

R1 = "deepseek-r1:8b"            # a reasoning model (its thinking may arrive in the content)
R1_TOOLS = "deepseek-r1-wiki:8b"  # the app's tool-enabled copy


def of(evs, t):
    return [e for e in evs if e["t"] == t]


def final(evs):
    f = of(evs, "final")
    assert len(f) == 1, evs
    return f[0]


def thinking_text(evs):
    """What the Thinking box would show, following think / think_reset / step like the UI does."""
    text, step_start = "", 0
    for e in evs:
        if e["t"] == "step":
            if e["n"] > 0 and text:
                text += "\n\n. . .\n\n"
            step_start = len(text)
        elif e["t"] == "think":
            text += e["d"]
        elif e["t"] == "think_reset":
            text = text[:step_start] + e["d"]
    return text


def session(wiki, question, model=R1_TOOLS, mode="native", history=None, page=None, auto=False, **settings):
    return Session(wiki, dict(SETTINGS, **settings), model, mode, question, history or [], page, auto)


# ----------------------------------------------------------------------------------------------
# The tool loop
# ----------------------------------------------------------------------------------------------
def test_native_tool_call_then_answer(wiki, fake_model):
    fm = fake_model(
        stream(thinking="I should look up Babbage.", calls=[("search_wikipedia", {"query": "Charles Babbage"})]),
        stream(thinking="Found him.", content="Charles Babbage designed it [[Charles Babbage]]."),
    )
    evs = events(session(wiki, "Who designed the Analytical Engine?"))
    calls = of(evs, "tool_call")
    assert [(c["name"], c["args"]) for c in calls] == [("search_wikipedia", {"query": "Charles Babbage"})]
    assert not calls[0].get("auto")
    assert of(evs, "tool_result")[0]["items"][0]["title"] == "Charles Babbage"
    f = final(evs)
    assert f["text"] == "Charles Babbage designed it [[Charles Babbage]]."
    assert f["cited"] == [{"title": "Charles Babbage", "path": "Charles_Babbage"}]
    assert f["tool_calls"] == 1 and f["mode"] == "native"
    assert [s["query"] for s in f["searches"]] == ["Charles Babbage"]
    assert "I should look up Babbage." in thinking_text(evs) and "Found him." in thinking_text(evs)
    assert evs[-1]["t"] == "done"
    # the second request carries the call and its result, and still offers the tools
    msgs = fm.requests[1]["messages"]
    assert msgs[-2]["role"] == "assistant"
    assert msgs[-2]["tool_calls"][0]["function"] == {"name": "search_wikipedia", "arguments": {"query": "Charles Babbage"}}
    assert msgs[-1]["role"] == "tool" and msgs[-1]["tool_name"] == "search_wikipedia"
    assert "Charles Babbage" in msgs[-1]["content"]
    assert fm.requests[0]["tools"] and fm.requests[1]["tools"]


def test_tool_call_ids_are_passed_back(wiki, fake_model):
    fm = fake_model(
        stream(calls=[("search_wikipedia", {"query": "Charles Babbage"}, "call_7")]),
        stream(content="Done [[Charles Babbage]]."),
    )
    events(session(wiki, "Who was Babbage?"))
    msgs = fm.requests[1]["messages"]
    assert msgs[-2]["tool_calls"][0].get("id") == "call_7"
    assert msgs[-1].get("tool_call_id") == "call_7"


def test_app_lookups_get_ids_that_match_their_results(wiki, fake_model):
    fm = fake_model(stream(content="Answer [[Ada Lovelace]]."))
    events(session(wiki, "Who was Ada Lovelace?", auto=True))
    msgs = fm.requests[0]["messages"]
    pairs = [(m["tool_calls"][0].get("id"), msgs[i + 1].get("tool_call_id"))
             for i, m in enumerate(msgs) if m.get("tool_calls")]
    assert pairs and all(a and a == b for a, b in pairs)
    assert len({a for a, _ in pairs}) == len(pairs)


def test_reasoning_in_content_without_opening_tag(wiki, fake_model):
    """llama-server style: the prompt opens <think>, so the reply starts mid-thought and only closes it."""
    fake_model(
        stream("The user asks about Babbage. I need to search.\n</think>\n\n<tool_call>\n"
               '{"name": "search_wikipedia", "arguments": {"query": "Charles Babbage"}}\n</tool_call>'),
        stream("Now I can answer.\n</think>\n\nCharles Babbage designed it [[Charles Babbage]]."),
    )
    evs = events(session(wiki, "Who designed the Analytical Engine?", model=R1))
    assert [c["name"] for c in of(evs, "tool_call")] == ["search_wikipedia"]
    for d in of(evs, "draft"):
        assert "<tool_call" not in d["text"] and "think>" not in d["text"] and "I need to search" not in d["text"]
    shown = thinking_text(evs)
    assert "I need to search" in shown and "Now I can answer." in shown and "think>" not in shown
    assert final(evs)["text"] == "Charles Babbage designed it [[Charles Babbage]]."


def test_reply_that_never_closes_its_thinking_is_the_answer(wiki, fake_model):
    fake_model(stream("Charles Babbage designed the Analytical Engine [[Charles Babbage]]."))
    evs = events(session(wiki, "Who designed the Analytical Engine?", model=R1))
    assert final(evs)["text"] == "Charles Babbage designed the Analytical Engine [[Charles Babbage]]."
    assert of(evs, "think_reset")[-1]["d"] == ""
    assert thinking_text(evs) == ""


def test_explicit_think_tags(wiki, fake_model):
    fake_model(stream("<think>Plan the answer.</think>\n\nThe answer [[Ada Lovelace]]."))
    evs = events(session(wiki, "Who was Ada?", model="llama3.1:8b"))
    assert final(evs)["text"] == "The answer [[Ada Lovelace]]."
    assert "Plan the answer." in thinking_text(evs)


def test_thinking_separated_by_ollama(wiki, fake_model):
    answer = "Ada Lovelace was an English mathematician [[Ada Lovelace]]. " * 4
    fake_model(stream(thinking="Plan.", content=answer))
    evs = events(session(wiki, "Who was Ada?", model=R1))
    assert final(evs)["text"] == answer.strip()
    assert not of(evs, "think_reset")
    assert thinking_text(evs) == "Plan."
    drafts = of(evs, "draft")
    assert drafts and all(len(d["text"]) >= agent.DRAFT_AFTER and answer.startswith(d["text"]) for d in drafts)


def test_thinking_cut_off_by_context_limit(wiki, fake_model):
    fake_model(stream("Let me think about this for a very long time and", done_reason="length"))
    evs = events(session(wiki, "Who designed the Analytical Engine?", model=R1))
    text = final(evs)["text"]
    assert "ran out of space" in text
    assert "very long time" not in text
    assert "very long time" in thinking_text(evs)


def test_answer_cut_off_by_context_limit_is_kept_with_a_note(wiki, fake_model):
    fake_model(stream(thinking="ok", content="Babbage designed the Analytical", done_reason="length"))
    evs = events(session(wiki, "Who designed the Analytical Engine?", model=R1))
    text = final(evs)["text"]
    assert text.startswith("Babbage designed the Analytical") and "ran out of space" in text


def test_tool_budget_then_final_answer(wiki, fake_model):
    fm = fake_model(
        stream(calls=[("search_wikipedia", {"query": "Ada"})]),
        stream(calls=[("read_article", {"title": "Ada Lovelace"})]),
        stream(content="She wrote Note G [[Ada Lovelace]]."),
    )
    evs = events(session(wiki, "What did Ada write?", max_steps=2))
    assert final(evs)["text"] == "She wrote Note G [[Ada Lovelace]]."
    assert final(evs)["tool_calls"] == 2
    assert len(fm.requests) == 3
    assert fm.requests[2]["tools"] is None
    assert fm.requests[2]["messages"][-1] == {"role": "user", "content": prompts.FINAL_ONLY}


def test_out_of_lookups_without_an_answer(wiki, fake_model):
    fake_model(
        stream(calls=[("search_wikipedia", {"query": "Ada"})]),
        stream('<tool_call>{"name": "search_wikipedia", "arguments": {"query": "Ada Lovelace"}}</tool_call>'),
    )
    evs = events(session(wiki, "What did Ada write?", max_steps=1))
    text = final(evs)["text"]
    assert "without writing an answer" in text and "1 lookup" in text
    assert len(of(evs, "tool_call")) == 1


def test_many_calls_in_one_reply_are_capped(wiki, fake_model):
    fake_model(
        stream(calls=[("search_wikipedia", {"query": q}) for q in ("Ada", "Babbage", "Engine", "Science", "History")]),
        stream(content="Answer."),
    )
    evs = events(session(wiki, "Compare them", max_steps=6))
    assert len(of(evs, "tool_call")) == 3
    assert final(evs)["tool_calls"] == 3


def test_odd_arguments_and_unknown_tools_do_not_crash(wiki, fake_model):
    fake_model(
        stream(calls=[("search_wikipedia", {"query": ["Ada", "Lovelace"]}), ("read_article", {"title": 42}),
                      ("browse_web", {"url": "http://example.org"})]),
        stream(content="Answer [[Ada Lovelace]]."),
    )
    evs = events(session(wiki, "Who was Ada?"))
    results = of(evs, "tool_result")
    assert results[0]["summary"].endswith("results") and results[0]["items"]
    assert results[1]["summary"] == "not found"
    assert results[2]["summary"] == "unknown tool"
    assert final(evs)["text"] == "Answer [[Ada Lovelace]]."


@pytest.mark.parametrize("name", ["functions.search_wikipedia", "search", "wikipedia_search", "Search_Wikipedia"])
def test_tool_name_variants(wiki, fake_model, name):
    fake_model(stream(calls=[(name, {"query": "Ada Lovelace"})]), stream(content="Answer."))
    evs = events(session(wiki, "Who was Ada?"))
    assert of(evs, "tool_call")[0]["name"] == "search_wikipedia"
    assert of(evs, "tool_result")[0]["items"]


def test_deepseek_format_text_tool_call(wiki, fake_model):
    fake_model(
        stream("Searching.</think>\n<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>function<｜tool▁sep｜>search_wikipedia\n"
               '```json\n{"query": "Ada Lovelace"}\n```<｜tool▁call▁end｜><｜tool▁calls▁end｜>'),
        stream("Done.</think>Answer [[Ada Lovelace]]."),
    )
    evs = events(session(wiki, "Who was Ada?", model=R1))
    assert [(c["name"], c["args"]) for c in of(evs, "tool_call")] == [("search_wikipedia", {"query": "Ada Lovelace"})]
    assert final(evs)["text"] == "Answer [[Ada Lovelace]]."


# The reply deepseek-r1:14b gave on a stock Ollama template: a plan with each call in a ```json block, then a
# summary of articles it had not read. The app must run the calls and not show or send back the invented part.
PLAN_REPLY = """I'll help you find articles about Ada Lovelace. Let me search for relevant articles first.

**Step 1: Search for articles about Ada Lovelace**
```json
{
  "name": "search_wikipedia",
  "arguments": {
    "query": "Ada Lovelace"
  }
}
```

**Step 2: Read the top articles**
1. Read the article on **Ada Lovelace** to get an overview.
```json
{ "name": "read_article", "arguments": { "title": "Ada Lovelace" } }
```
2. Read the article on **Charles Babbage**.
```json
{ "name": "read_article", "arguments": { "title": "Charles Babbage" } }
```

**Step 3: Compile the information**
Based on the articles, Ada Lovelace invented the telephone [[Ada Lovelace]]."""


def test_plan_with_calls_in_json_blocks_is_run_not_shown(wiki, fake_model):
    fm = fake_model(
        stream(thinking="From the articles, I gather...", content=PLAN_REPLY),
        stream(thinking="Now read it.", content='```json\n{"name": "read_article", "arguments": {"title": "Ada Lovelace"}}\n```'),
        stream(thinking="Real results now.", content="She wrote Note G [[Ada Lovelace]]."),
    )
    evs = events(session(wiki, "Search and recommend me some articles about Ada Lovelace", model="deepseek-r1:14b"))
    assert [(c["name"], c["args"]) for c in of(evs, "tool_call")] == [
        ("search_wikipedia", {"query": "Ada Lovelace"}), ("read_article", {"title": "Ada Lovelace"})]
    f = final(evs)
    assert f["text"] == "She wrote Note G [[Ada Lovelace]]."
    assert [s["query"] for s in f["searches"]] == ["Ada Lovelace"]
    assert f["read"] == [{"title": "Ada Lovelace", "path": "Ada_Lovelace"}] and f["tool_calls"] == 2
    for d in of(evs, "draft"):
        assert '"name"' not in d["text"] and "telephone" not in d["text"]
    assert not of(evs, "draft")  # none of the plan was ever shown as the answer
    shown = thinking_text(evs)
    assert "I'll help you find articles" in shown and "From the articles, I gather" in shown
    assert "telephone" not in shown and '"name"' not in shown and "```" not in shown and "Step 3" not in shown
    sent_back = fm.requests[1]["messages"][-2]  # the model sees its call, not its plan or what it made up
    assert sent_back["role"] == "assistant" and sent_back["content"] == ""
    assert sent_back["tool_calls"][0]["function"]["name"] == "search_wikipedia"


# What deepseek-r1:14b wrote for "give me a history of emus in Australia": a numbered plan, a "Tool Calls"
# list with each call in a ```json block under a label, then an "Answer" made up without running anything.
EMU_REPLY = """To answer the question about the history of emus in Australia, I will use the following structured approach:

1. **Search for relevant articles**: I will use the search_wikipedia tool with the query "emu history Australia" to find articles that discuss the historical aspects of emus in Australia.

2. **Read the articles**: I will read the articles returned by the search using the read_article tool.

3. **Present the answer**: I will provide a clear and concise answer, starting with the direct answer.

**Tool Calls:**

1. **search_wikipedia**:
```json
{"name": "search_wikipedia", "arguments": {"query": "Charles Babbage engine"}}
```

2. **read_article**:
```json
{"name": "read_article", "arguments": {"title": "Emu (bird)"}}
```

3. **read_article**:
```json
{"name": "read_article", "arguments": {"title": "Emu (bird)", "section": "Threats and conservation"}}
```

**Answer:**

The history of emus in Australia is marked by significant changes due to European settlement. For more details, refer to [[Emu (bird)]] and [[Conservation of Australian birds]]."""


@pytest.mark.parametrize("size", [1, 3, 7, 40, 100000])
def test_plan_with_a_tool_calls_list_runs_the_first_call_and_shows_no_plan(wiki, fake_model, size):
    fm = fake_model(
        stream(thinking="Now, let's proceed to the step-by-step tool calls.", content=EMU_REPLY, size=size),
        stream(thinking="I have results.", content="Babbage designed the engine [[Charles Babbage]].", size=size),
    )
    evs = events(session(wiki, "give me a history of emus in Australia", model="deepseek-r1:14b"))
    # only the first call runs: the reads after it named articles it had guessed before seeing any results
    assert [(c["name"], c["args"]) for c in of(evs, "tool_call")] == [
        ("search_wikipedia", {"query": "Charles Babbage engine"})]
    assert of(evs, "tool_result")[0]["items"]
    f = final(evs)
    assert f["text"] == "Babbage designed the engine [[Charles Babbage]]."
    assert [x["query"] for x in f["searches"]] == ["Charles Babbage engine"] and f["tool_calls"] == 1
    # nothing of the plan, the calls or the made-up answer is shown as the answer, at any point
    for d in of(evs, "draft"):
        assert "structured approach" not in d["text"] and "Tool Calls" not in d["text"]
        assert '"name"' not in d["text"] and "European settlement" not in d["text"]
    # the plan is in the Thinking box instead, without the call's JSON, its label or the made-up answer
    shown = thinking_text(evs)
    assert "proceed to the step-by-step tool calls" in shown and "structured approach" in shown
    assert "Present the answer" in shown and "I have results." in shown
    for leftover in ('"name"', "```", "Tool Calls", "**search_wikipedia**:", "European settlement", "Emu (bird)"):
        assert leftover not in shown, leftover
    sent_back = fm.requests[1]["messages"][-2]
    assert sent_back["content"] == "" and len(sent_back["tool_calls"]) == 1


def test_plan_above_an_answer_heading_moves_to_thinking(wiki, fake_model):
    reply = ("To answer this, I will use the search results the app gave me.\n\n1. Check the Ada Lovelace article.\n\n"
             "**Answer:**\n\nShe wrote Note G [[Ada Lovelace]].")
    fake_model(stream(thinking="Thinking it over.", content=reply))
    evs = events(session(wiki, "What did Ada write?", auto=True))
    assert final(evs)["text"] == "She wrote Note G [[Ada Lovelace]]."
    shown = thinking_text(evs)
    assert "Thinking it over." in shown and "I will use the search results" in shown and "Answer:" not in shown
    assert not of(evs, "draft")


@pytest.mark.parametrize("reply,expected", [
    ("**Answer:**\n\nShe wrote Note G.", "She wrote Note G."),                       # a bare label is dropped
    ("### Final Answer\nShe wrote Note G.", "She wrote Note G."),
    ("Ada had two questions.\n\nAnswer:\n\nBoth were about engines.",              # an ordinary answer: untouched
     "Ada had two questions.\n\nAnswer:\n\nBoth were about engines."),
    ("The answer: she wrote Note G.", "The answer: she wrote Note G."),
])
def test_answer_heading(wiki, fake_model, reply, expected):
    fake_model(stream(content=reply))
    assert final(events(session(wiki, "q")))["text"] == expected


def test_opening_that_sounds_like_a_plan_but_is_the_answer_is_kept_whole(wiki, fake_model):
    reply = "Let me find the right words: Ada Lovelace was a mathematician who wrote Note G [[Ada Lovelace]]."
    fake_model(stream(thinking="Hm.", content=reply))
    evs = events(session(wiki, "Who was Ada?"))
    assert final(evs)["text"] == reply
    assert thinking_text(evs) == "Hm."


def test_first_words_wait_so_a_plan_never_flashes_as_the_answer(wiki, fake_model):
    reply = ("To answer the question about the history of emus in Australia, I will use the search tool.\n"
             '<tool_call>\n{"name": "search_wikipedia", "arguments": {"query": "Ada Lovelace"}}\n</tool_call>')
    fake_model(stream(content=reply, size=2), stream(content="Done [[Ada Lovelace]]."))
    evs = events(session(wiki, "emus?"))
    assert not of(evs, "draft")
    assert "I will use the search tool" in thinking_text(evs)


def test_call_left_in_the_thinking_with_an_empty_reply_is_run(wiki, fake_model):
    fake_model(
        stream(thinking='I should search.\n<tool_call>\n{"name": "search_wikipedia", "arguments": {"query": "Ada Lovelace"}}\n</tool_call>'),
        stream(content="She was a mathematician [[Ada Lovelace]]."),
    )
    evs = events(session(wiki, "Who was Ada?"))
    assert [(c["name"], c["args"]) for c in of(evs, "tool_call")] == [("search_wikipedia", {"query": "Ada Lovelace"})]
    assert final(evs)["text"] == "She was a mathematician [[Ada Lovelace]]."


def test_silence_after_native_tool_results_switches_to_plain_text(wiki, fake_model):
    """A chat template that can't carry tool messages makes the model send nothing at all after a lookup."""
    fm = fake_model(
        stream(thinking="I should search.", calls=[("search_wikipedia", {"query": "emu history Australia"})]),
        stream(),  # nothing: no thinking, no text, no call
        stream(thinking="Now I see the results.", content="Emus are flightless birds [[Emu]]."),
    )
    s = session(wiki, "Give me a history of emus in Australia", model="llama3.1:8b")
    evs = events(s)
    f = final(evs)
    assert f["text"] == "Emus are flightless birds [[Emu]]." and f["mode"] == "prompted" and s.fell_back
    assert len(of(evs, "tool_call")) == 1 and f["tool_calls"] == 1  # the search is not run a second time
    assert any(m["role"] == "tool" for m in fm.requests[1]["messages"]) and fm.requests[1]["tools"]
    retry = fm.requests[2]
    assert retry["tools"] is None
    assert not any(m["role"] == "tool" or m.get("tool_calls") for m in retry["messages"])
    assert "<tool_call>" in retry["messages"][0]["content"]  # the tools are described in the instructions
    call, results = retry["messages"][-2:]
    assert call["role"] == "assistant" and '"query": "emu history Australia"' in call["content"]
    assert results["role"] == "user" and results["content"].startswith("<tool_response>\n1. Emu:")
    assert results["content"].endswith(prompts.AFTER_RESULTS.format(question="Give me a history of emus in Australia"))


def test_empty_reply_gets_one_more_chance(wiki, fake_model):
    fm = fake_model(stream(), stream(content="Ada Lovelace was a mathematician [[Ada Lovelace]]."))
    evs = events(session(wiki, "Who was Ada?"))
    assert final(evs)["text"] == "Ada Lovelace was a mathematician [[Ada Lovelace]]."
    assert fm.requests[1]["messages"][-1] == {"role": "user", "content": prompts.CONTINUE}


# Real Qwen 3.5 9B replies (2026-11-20): only thinking, then it stopped without a call or an answer.
QWEN_THINKING_ONLY = ("The user is asking about the tallest mountain in Africa and its height. I need to search "
                      "Wikipedia for this information. Let me search for \"Africa tallest mountain\" or similar keywords.")


def test_reply_that_is_only_thinking_is_asked_again(wiki, fake_model):
    fm = fake_model(stream(thinking=QWEN_THINKING_ONLY),
                    stream(content="Mount Kilimanjaro, 5,895 m [[Emu]]."))
    evs = events(session(wiki, "What is the tallest mountain in Africa and how tall is it?", model="qwen3.5:9b"))
    assert final(evs)["text"] == "Mount Kilimanjaro, 5,895 m [[Emu]]."
    assert fm.requests[1]["messages"][-1] == {"role": "user", "content": prompts.CONTINUE}
    thinking = "".join(e["d"] for e in of(evs, "think"))
    assert "Let me search" in thinking  # kept in Thinking, never shown as the answer


def test_reply_that_is_only_thinking_is_asked_again_twice_at_most(wiki, fake_model):
    fm = fake_model(*[stream(thinking="Key facts: born 1815. Now I can answer.")] * 4)
    evs = events(session(wiki, "Who was Ada Lovelace?", model="qwen3.5:9b"))
    assert len(fm.requests) == 3
    assert final(evs)["text"] in (prompts.NO_ANSWER, prompts.NO_ANSWER_WITH_RESULTS)


def test_empty_reply_note_is_not_repeated_after_the_model_replies(wiki, fake_model):
    fm = fake_model(stream(),
                    stream('<tool_call>\n{"name": "search_wikipedia", "arguments": {"query": "Emu"}}\n</tool_call>'),
                    stream(content="Emus are birds [[Emu]]."))
    evs = events(session(wiki, "emus?", model=R1, mode="prompted"))
    assert final(evs)["text"] == "Emus are birds [[Emu]]."
    assert fm.requests[1]["messages"][-1] == {"role": "user", "content": prompts.CONTINUE}
    last = fm.requests[2]["messages"]
    assert not any(m["content"] == prompts.CONTINUE for m in last)
    assert last[-1]["content"].startswith("<tool_response>")
    assert last[-1]["content"].endswith(prompts.AFTER_RESULTS.format(question="emus?"))


def test_model_that_stays_silent_after_a_lookup(wiki, fake_model):
    fm = fake_model(stream('<tool_call>\n{"name": "search_wikipedia", "arguments": {"query": "Emu"}}\n</tool_call>'),
                    stream(), stream(), stream())
    evs = events(session(wiki, "emus?", model=R1, mode="prompted"))
    assert final(evs)["text"] == prompts.NO_ANSWER_WITH_RESULTS
    assert len(fm.requests) == 4 and len(of(evs, "tool_call")) == 1  # asked again twice, then gave up


def test_text_mode_reminds_the_model_of_the_question_after_results(wiki, fake_model):
    fm = fake_model(stream(content="Answer [[Ada Lovelace]]."))
    events(session(wiki, 'What did Ada Lovelace "publish"?\nPlease be brief.', model=R1, mode="prompted", auto=True))
    msgs = fm.requests[0]["messages"]
    results = [m for m in msgs if m["role"] == "user" and m["content"].startswith("<tool_response>")]
    assert len(results) == 2  # the app's search and its read
    reminder = prompts.AFTER_RESULTS.format(question="What did Ada Lovelace 'publish'? Please be brief.")
    assert results[-1]["content"].endswith(reminder) and reminder not in results[0]["content"]
    assert msgs[-1] is results[-1]


def test_repeated_call_is_answered_with_a_reminder_not_run_again(wiki, fake_model):
    fm = fake_model(
        stream(calls=[("search_wikipedia", {"query": "Ada Lovelace"})]),
        stream(calls=[("search_wikipedia", {"query": "ada lovelace"})]),
        stream(content="She was a mathematician [[Ada Lovelace]]."),
    )
    evs = events(session(wiki, "Who was Ada?"))
    f = final(evs)
    assert f["tool_calls"] == 2 and len(f["searches"]) == 1  # listed once under "Articles searched"
    first, second = [m["content"] for m in fm.requests[2]["messages"] if m["role"] == "tool"]
    reminder = "\n\n" + prompts.NATIVE_AFTER_RESULTS.format(question="Who was Ada?")
    assert not first.startswith("[You already") and second == prompts.REPEATED_CALL + first + reminder
    assert reminder not in first  # only the latest result carries the question


def test_final_event_says_how_the_calls_were_made(wiki, fake_model):
    fake_model(stream(calls=[("search_wikipedia", {"query": "Ada Lovelace"})]),
               stream('```json\n{"name": "read_article", "arguments": {"title": "Ada Lovelace"}}\n```'),
               stream(content="Answer [[Ada Lovelace]]."))
    f = final(events(session(wiki, "Who was Ada?")))
    assert (f["tool_calls"], f["text_calls"]) == (2, 1) and f["version"]


def test_two_tagged_calls_in_one_reply_both_run(wiki, fake_model):
    reply = ('<tool_call>\n{"name": "search_wikipedia", "arguments": {"query": "Ada Lovelace"}}\n'
             '{"name": "search_wikipedia", "arguments": {"query": "Charles Babbage"}}\n</tool_call>')
    fake_model(stream(content=reply, size=100000), stream(content="Both [[Ada Lovelace]] [[Charles Babbage]]."))
    evs = events(session(wiki, "Compare Ada and Babbage"))
    assert [c["args"]["query"] for c in of(evs, "tool_call")] == ["Ada Lovelace", "Charles Babbage"]


def test_last_reply_with_calls_and_labels_written_in_is_cleaned_up(wiki, fake_model):
    reply = ("**Tool Calls:**\n\n1. **read_article**:\n```json\n"
             '{"name": "read_article", "arguments": {"title": "Ada"}}\n```\n\n**Answer:**\n\nHere you go [[Ada Lovelace]].')
    fake_model(stream(calls=[("search_wikipedia", {"query": "Ada"})]), stream(reply))
    evs = events(session(wiki, "Who was Ada?", max_steps=1))
    assert final(evs)["text"] == "Here you go [[Ada Lovelace]]."


def test_last_reply_with_a_call_written_in_is_cleaned_up(wiki, fake_model):
    fake_model(
        stream(calls=[("search_wikipedia", {"query": "Ada"})]),
        stream("Here you go [[Ada Lovelace]].\n```json\n" '{"name": "read_article", "arguments": {"title": "Ada"}}' "\n```"),
    )
    evs = events(session(wiki, "Who was Ada?", max_steps=1))
    assert final(evs)["text"] == "Here you go [[Ada Lovelace]]."


def test_tools_unsupported_falls_back_to_prompted_without_repeating_lookups(wiki, fake_model):
    fm = fake_model(
        ollama.ToolsUnsupported('registry.ollama.ai/library/deepseek-r1:8b does not support tools'),
        stream("Ok.</think>Ada Lovelace was a mathematician [[Ada Lovelace]]."),
    )
    s = Session(wiki, SETTINGS, R1_TOOLS, "native", "Who was Ada Lovelace?", [], None, True, fallback_model=R1)
    evs = events(s)
    ids = [e["id"] for e in of(evs, "tool_call")]
    assert len(ids) == len(set(ids)) == 2  # the app's search and read, once each
    assert final(evs)["text"] == "Ada Lovelace was a mathematician [[Ada Lovelace]]."
    assert final(evs)["mode"] == "prompted" and s.mode == "prompted" and s.model == R1
    retry = fm.requests[1]
    assert retry["model"] == R1 and retry["tools"] is None
    assert "<tool_call>" in retry["messages"][0]["content"]
    assert not any(m["role"] == "tool" or m.get("tool_calls") for m in retry["messages"])
    assert any("<tool_response>" in m["content"] for m in retry["messages"] if m["role"] == "user")


def test_deleted_tool_variant_is_made_again(wiki, fake_model, monkeypatch):
    made = []
    monkeypatch.setattr(ollama, "ensure_tool_model", lambda base: made.append(base) or (R1_TOOLS, "native"))
    fm = fake_model(ollama.ModelMissing("Model deepseek-r1-wiki:8b isn't installed."), stream(content="Answer."))
    s = Session(wiki, SETTINGS, R1_TOOLS, "native", "Who was Ada?", [], None, False, fallback_model=R1)
    assert final(events(s))["text"] == "Answer."
    assert made == [R1] and s.recreated and len(fm.requests) == 2


def test_missing_stock_model_is_reported(wiki, fake_model):
    fake_model(ollama.ModelMissing("Model deepseek-r1:8b isn't installed."))
    with pytest.raises(ollama.ModelMissing):
        events(Session(wiki, SETTINGS, R1, "native", "Who was Ada?", [], None, False))


# ----------------------------------------------------------------------------------------------
# What the model is sent
# ----------------------------------------------------------------------------------------------
def test_system_message_and_question_note(wiki, fake_model):
    fm = fake_model(stream(content="Answer."))
    events(session(wiki, "Who was Ada?"))
    msgs = fm.requests[0]["messages"]
    system = msgs[0]["content"]
    assert msgs[0]["role"] == "system"
    assert "offline" in system and "2026-10-01" in system and "search_wikipedia" in system
    assert msgs[-1]["role"] == "user" and msgs[-1]["content"].startswith("Who was Ada?")
    assert msgs[-1]["content"].endswith(prompts.QUESTION_NOTE.format(date="2026-10-01"))


def test_stock_model_is_told_how_to_write_tool_calls(wiki, fake_model):
    """Ollama's stock DeepSeek templates don't describe the tools, so the system message must."""
    fm = fake_model(stream(content="Answer."), stream(content="Answer."))
    events(session(wiki, "Who was Ada?", model=R1))
    assert "<tool_call>" in fm.requests[0]["messages"][0]["content"]
    events(session(wiki, "Who was Ada?", model=R1_TOOLS))  # our own template already describes them
    assert "<tool_call>" not in fm.requests[1]["messages"][0]["content"]


def test_model_with_its_own_tool_template_is_not_told_twice(wiki, fake_model):
    """Qwen's template describes the tools for native calls: the long text description would only cost time."""
    fm = fake_model(stream(content="Answer."))
    events(session(wiki, "Who was Ada?", model="qwen3.5:9b"))
    system = fm.requests[0]["messages"][0]["content"]
    assert "<tool_call>" not in system and "search_wikipedia" in system


def test_app_does_not_read_a_disambiguation_page(wiki, fake_model):
    fake_model(stream(content="Mercury is the first planet [[Mercury (planet)]]."))
    evs = events(session(wiki, "Tell me about Mercury", auto=True))
    reads = [c["args"]["title"] for c in of(evs, "tool_call") if c["name"] == "read_article"]
    assert "Mercury" not in reads


def test_articles_are_read_for_the_question(wiki, fake_model):
    fm = fake_model(stream(calls=[("read_article", {"title": "Long Article"})]), stream(content="Answer."))
    events(session(wiki, "What does the long article say about steam locomotives?"))
    result = fm.requests[1]["messages"][-1]["content"]
    assert "Steam locomotives pulled" in result and "== Topic 1 ==" not in result


def test_history_is_limited_to_recent_turns(wiki, fake_model):
    fm = fake_model(stream(content="Answer."))
    history = [{"q": f"question {i}", "a": f"answer {i}"} for i in range(6)]
    events(session(wiki, "Next?", history=history))
    msgs = fm.requests[0]["messages"]
    assert [m["content"] for m in msgs[1:-1]] == [x for i in range(2, 6) for x in (f"question {i}", f"answer {i}")]


def test_shared_page_is_read_first(wiki, fake_model):
    fm = fake_model(stream(content="It is about Ada [[Ada Lovelace]]."))
    evs = events(session(wiki, "Summarize this page", page="Ada_Lovelace", auto=False))
    calls = of(evs, "tool_call")
    assert [(c["name"], c["args"], c.get("auto")) for c in calls] == [("read_article", {"title": "Ada Lovelace"}, True)]
    assert "page you're reading" in calls[0]["reason"]
    q = fm.requests[0]["messages"]
    assert "[[Ada Lovelace]]" in [m for m in q if m["role"] == "user"][-1]["content"]
    assert "Augusta Ada King" in q[-1]["content"]


def test_app_reads_the_article_named_in_the_question(wiki, fake_model):
    fake_model(stream(content="Answer."))
    evs = events(session(wiki, "Who was Ada Lovelace?", auto=True))
    calls = [(c["name"], c["args"]) for c in of(evs, "tool_call")]
    assert calls[0][0] == "search_wikipedia" and calls[0][1]["query"] == "ada lovelace"
    assert calls[1] == ("read_article", {"title": "Ada Lovelace"})


def test_app_prefers_the_most_specific_title(wiki, fake_model):
    fake_model(stream(content="Answer."))
    evs = events(session(wiki, "Tell me the history of the Internet", auto=True))
    reads = [c["args"]["title"] for c in of(evs, "tool_call") if c["name"] == "read_article"]
    assert reads == ["History of the Internet"]


def test_follow_up_question_searches_for_the_earlier_subject(wiki, fake_model):
    fake_model(stream(content="She was born in 1815 [[Ada Lovelace]]."))
    history = [{"q": "What did Ada Lovelace publish about Bernoulli numbers?", "a": "Note G [[Ada Lovelace]]."}]
    evs = events(session(wiki, "And when was she born?", history=history, auto=True))
    query = of(evs, "tool_call")[0]["args"]["query"]
    assert "ada" in query and "lovelace" in query and "born" in query and "she" not in query.split()
    read = of(evs, "tool_call")[1]
    assert read["args"] == {"title": "Ada Lovelace"} and read["reason"] == "what the conversation is about"


def test_follow_up_after_a_question_that_got_no_answer(wiki, fake_model):
    fm = fake_model(stream(content="She was born in 1815 [[Ada Lovelace]]."))
    history = [{"q": "Who was Ada Lovelace and what is she known for?", "a": ""}]
    evs = events(session(wiki, "When was she born?", history=history, auto=True))
    query = of(evs, "tool_call")[0]["args"]["query"]
    assert "ada" in query and "lovelace" in query
    assert {"title": "Ada Lovelace"} in [c["args"] for c in of(evs, "tool_call")]
    msgs = fm.requests[0]["messages"]
    assert [m["role"] for m in msgs[:2]] == ["system", "user"]  # the unanswered turn isn't sent to the model
    assert msgs[1]["content"].startswith("When was she born?")


def test_new_topic_in_the_same_chat_is_searched_as_asked(wiki, fake_model):
    fake_model(stream(content="Answer."))
    history = [{"q": "What did Ada Lovelace publish?", "a": "Note G [[Ada Lovelace]]."}]
    evs = events(session(wiki, "What is the tallest mountain and how high is it?", history=history, auto=True))
    assert of(evs, "tool_call")[0]["args"]["query"] == "tallest mountain high"
    assert not [c for c in of(evs, "tool_call") if c["name"] == "read_article"]


def test_follow_up_uses_the_last_cited_article_when_questions_name_nothing(wiki, fake_model):
    fake_model(stream(content="Answer."))
    history = [{"q": "who designed the analytical engine?", "a": "It was [[Charles Babbage]]."}]
    evs = events(session(wiki, "when did he die?", history=history, auto=True))
    query = of(evs, "tool_call")[0]["args"]["query"]
    assert "babbage" in query and "die" in query


def test_trimming_shortens_older_results_before_the_shared_page(wiki):
    s = session(wiki, "Summarize this", page="Long_Article", num_ctx=6000)  # room for about 7,000 characters
    page = {"role": "tool", "tool_name": "read_article", "content": "P" * 3000}
    later = [{"role": "tool", "tool_name": "read_article", "content": c * 3000} for c in "ABC"]
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "q"}, page] + later
    s.page_message = page
    s.trim(msgs)
    assert len(page["content"]) == 3000
    assert len(msgs[3]["content"]) < 1000 and len(msgs[4]["content"]) < 1000
    assert sum(len(m["content"]) for m in msgs) <= 7000


def test_trimming_shortens_the_shared_page_only_as_a_last_resort(wiki):
    s = session(wiki, "Summarize this", page="Long_Article", num_ctx=6000)
    page = {"role": "tool", "tool_name": "read_article", "content": "P" * 20000}
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "q"}, page]
    s.page_message = page
    s.trim(msgs)
    assert 2000 <= len(page["content"]) <= 7000


# ----------------------------------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("raw,assume_open,expected", [
    ("Hello", False, ("", "Hello", False)),
    ("<think>abc</think>Answer", False, ("abc", "Answer", False)),
    ("<think>still going", False, ("still going", "", True)),
    ("<thi", False, ("", "", True)),
    ("</thi", True, ("", "", True)),
    ("reasoning here", True, ("reasoning here", "", True)),
    ("reasoning</think>\n\nAnswer", True, ("reasoning", "\n\nAnswer", False)),
    ("a</think>b</think>Answer", True, ("ab", "Answer", False)),
    ("<think></think>Answer", False, ("", "Answer", False)),
    ("reasoning</thi", True, ("reasoning", "", True)),       # a closing tag still arriving is held back
    ("<think>abc</th", False, ("abc", "", True)),
])
def test_split_think(raw, assume_open, expected):
    assert agent.split_think(raw, assume_open) == expected


@pytest.mark.parametrize("text,expected", [
    ('<tool_call>\n{"name": "search_wikipedia", "arguments": {"query": "Ada"}}\n</tool_call>',
     [("search_wikipedia", {"query": "Ada"})]),
    ('<tool_call>{"name": "read_article", "arguments": "{\\"title\\": \\"Ada Lovelace\\"}"}</tool_call>',
     [("read_article", {"title": "Ada Lovelace"})]),
    ('<tool_call>{"name": "search_wikipedia", "parameters": {"query": "Ada"}}</tool_call>',
     [("search_wikipedia", {"query": "Ada"})]),
    ('<tool_call>{"name": "search_wikipedia", "arguments": {"query": "Ada"}}',  # never closed
     [("search_wikipedia", {"query": "Ada"})]),
    ('<tool_call>{"name": "search_wikipedia", "arguments": {"query": "A"}}</tool_call>\n'
     '<tool_call>{"name": "read_article", "arguments": {"title": "B"}}</tool_call>',
     [("search_wikipedia", {"query": "A"}), ("read_article", {"title": "B"})]),
    ('<tool_call>\n{"name": "search_wikipedia", "arguments": {"query": "A"}}\n'
     '{"name": "read_article", "arguments": {"title": "B"}}\n</tool_call>',  # how the template shows past calls
     [("search_wikipedia", {"query": "A"}), ("read_article", {"title": "B"})]),
    ('```json\n{"name": "read_article", "arguments": {"title": "Ada Lovelace"}}\n```',
     [("read_article", {"title": "Ada Lovelace"})]),
    ('I will look that up.\n{"name": "search_wikipedia", "arguments": {"query": "Ada Lovelace"}}',
     [("search_wikipedia", {"query": "Ada Lovelace"})]),
    ('functionsearch_wikipedia\n```json\n{"query": "Ada Lovelace"}\n```',  # DeepSeek markers stripped
     [("search_wikipedia", {"query": "Ada Lovelace"})]),
    ("Ada Lovelace was a mathematician.", []),
    ('<tool_call>{not json}</tool_call>', []),
    ('1. **search_wikipedia**:\n```json\n{"name": "search_wikipedia", "arguments": {"query": "emu"}}\n```',
     [("search_wikipedia", {"query": "emu"})]),  # a label naming the tool above a complete call
    ('I will use the search_wikipedia tool with the query "emu".', []),  # talking about a tool is not a call
])
def test_parse_text_tool_calls(text, expected):
    assert [(c["name"], c["arguments"]) for c in agent.parse_text_tool_calls(text)] == expected


def test_calls_in_a_plan_with_an_invented_summary_are_still_found():
    reply = ("I'll search first.\n```json\n" + '{"name": "search_wikipedia", "arguments": {"query": "Ada Lovelace"}}'
             + "\n```\nBased on the articles, Ada Lovelace wrote programs. " + "More detail. " * 40)
    assert [c["name"] for c in agent.parse_text_tool_calls(reply)] == ["search_wikipedia"]
    assert agent.text_before_calls(reply) == "I'll search first."
    assert agent.strip_tool_text(reply).startswith("I'll search first.\n\nBased on the articles")


@pytest.mark.parametrize("text,expected", [
    ("What did Ada Lovelace's notes say?", ["ada", "lovelace", "notes", "say"]),
    ("When was she born?", ["born"]),
    ("Search Wikipedia for the Analytical Engine please", ["analytical", "engine"]),
    ("AC/DC 1973", ["ac", "dc", "1973"]),
])
def test_keywords(text, expected):
    assert agent.keywords(text) == expected


def test_search_loosens_a_query_with_no_matches(wiki):
    s = session(wiki, "q")
    text, items = s.search("Ada Lovelace zebra")
    assert items and items[0]["title"] == "Ada Lovelace"
    assert text.startswith('No exact matches for "Ada Lovelace zebra". Results for "ada lovelace"')
    assert s.searches[-1]["used_query"] == "ada lovelace"


def test_search_with_no_results_at_all(wiki):
    s = session(wiki, "q")
    text, items = s.search("qwertyuiop zxcvbnm")
    assert items == [] and "No articles matched" in text


def test_read_article_with_section_in_title(wiki):
    s = session(wiki, "q")
    text, items = s.read_article("Ada Lovelace#Work")
    assert items == [{"title": "Ada Lovelace", "path": "Ada_Lovelace"}]
    assert "== Work ==" in text and "Note G" in text and "Childhood" not in text


def test_citations_with_sections_and_labels(wiki, fake_model):
    fake_model(stream(content="See [[Ada Lovelace#Work]], [[Charles Babbage|Babbage]] and [[No Such Article]]."))
    f = final(events(session(wiki, "q")))
    assert [c["title"] for c in f["cited"]] == ["Ada Lovelace", "Charles Babbage"]


def test_events_are_json_lines(wiki, fake_model):
    fake_model(stream(content="Answer."))
    lines = list(session(wiki, "q").run())
    assert all(line.endswith("\n") and json.loads(line) for line in lines)


# --- seen with the real deepseek-r1:8b on 2026-11-18 ----------------------------------------------------------------
def test_app_reads_each_article_a_comparison_names(wiki, fake_model):
    """'Compare the populations of Tokyo and Delhi' read only Delhi, so Tokyo's figure came from somewhere else."""
    fake_model(stream(content="Answer."))
    evs = events(session(wiki, "Compare Ada Lovelace and Charles Babbage.", auto=True))
    reads = [c["args"]["title"] for c in of(evs, "tool_call") if c["name"] == "read_article"]
    assert sorted(reads) == ["Ada Lovelace", "Charles Babbage"]
    assert all(c["reason"] == "an article named in your question" for c in of(evs, "tool_call")
               if c["name"] == "read_article")


def test_app_reads_at_most_two_named_articles(wiki, fake_model):
    fake_model(stream(content="Answer."))
    evs = events(session(wiki, "Compare Ada Lovelace, Charles Babbage and the Analytical Engine.", auto=True))
    assert len([c for c in of(evs, "tool_call") if c["name"] == "read_article"]) == 2


def test_app_reads_follow_the_setup_slider(wiki, fake_model):
    question = "Compare Ada Lovelace, Charles Babbage and the Analytical Engine."
    for app_reads, expected in ((3, 3), (1, 1), (0, 0), (99, 3)):  # 99 (hand-edited settings) is held to the range
        fake_model(stream(content="Answer."))
        evs = events(session(wiki, question, auto=True, app_reads=app_reads))
        calls = of(evs, "tool_call")
        assert len([c for c in calls if c["name"] == "read_article"]) == expected
        assert [c for c in calls if c["name"] == "search_wikipedia"]  # the app still searches with 0 reads


def test_tool_call_limit_is_held_to_its_range(wiki):
    assert session(wiki, "Who was Ada?", max_steps=0).max_steps == 1
    assert session(wiki, "Who was Ada?", max_steps="lots").max_steps == 6
    assert session(wiki, "Who was Ada?", max_steps=50).max_steps == 12


def test_proper_names():
    assert agent.proper_names("Compare the populations of Tokyo and Delhi.") == ["Tokyo", "Delhi"]
    assert agent.proper_names("When did the Emu War happen?") == ["Emu War"]
    assert agent.proper_names("Is the Statue of Liberty taller than Big Ben?") == ["Statue of Liberty", "Big Ben"]
    assert agent.proper_names("who was ada lovelace") == []


def test_articles_named_without_brackets_become_links(wiki, fake_model):
    """The real 8b wrote 'from the article titled **"Ada Lovelace"**' and the answer had no link."""
    fake_model(stream(content='Ada Lovelace was a mathematician. These facts are from the article titled '
                              '**"Ada Lovelace"** from the offline Wikipedia snapshot.'))
    f = final(events(session(wiki, "Who was Ada Lovelace?", auto=True)))
    assert f["text"] == ('Ada Lovelace was a mathematician. These facts are from the article titled '
                         '[[Ada Lovelace]] from the offline Wikipedia snapshot.')
    assert [c["title"] for c in f["cited"]] == ["Ada Lovelace"]


def test_first_plain_mention_of_a_read_article_becomes_a_link(wiki, fake_model):
    fake_model(stream(content="The Emu War happened in late 1932. The Emu War did not reduce the emus."))
    f = final(events(session(wiki, "When did the Emu War happen?", auto=True)))
    assert f["text"] == "The [[Emu War]] happened in late 1932. The Emu War did not reduce the emus."


def test_linking_leaves_code_existing_links_and_unread_titles_alone():
    text = 'Use `Ada Lovelace` here. See [[Ada Lovelace#Early life]]. Charles Babbage too.'
    assert agent.link_titles(text, {"Ada Lovelace": "Ada_Lovelace"}) == text
    assert agent.link_titles("Ada Lovelaces notes", {"Ada Lovelace": "x"}) == "Ada Lovelaces notes"


PLAN_ONLY_REPLY = ('I need to look up the tallest mountain in Africa and its height. The search results provided earlier '
                   'don\'t clearly identify it. I should search again with keywords like "African mountain Kilimanjaro" '
                   'or "Mount Kilimanjaro height". If I find the article about Mount Kilimanjaro, I can read it to '
                   'confirm it\'s Africa\'s tallest mountain and get its exact height.\n\n'
                   'Let\'s try searching again with more specific keywords.')  # the real 8b, word for word


def test_a_reply_that_is_only_a_plan_is_asked_to_make_the_call(wiki, fake_model):
    fm = fake_model(
        stream('<tool_call>\n{"name": "search_wikipedia", "arguments": {"query": "Ada"}}\n</tool_call>'),
        stream(PLAN_ONLY_REPLY),
        stream('<tool_call>\n{"name": "read_article", "arguments": {"title": "Ada Lovelace"}}\n</tool_call>'),
        stream("She was a mathematician [[Ada Lovelace]]."))
    evs = events(session(wiki, "Who was Ada?", model=R1, mode="prompted"))
    assert final(evs)["text"] == "She was a mathematician [[Ada Lovelace]]."
    retry = fm.requests[2]["messages"]
    assert retry[-2] == {"role": "assistant", "content": PLAN_ONLY_REPLY}
    assert retry[-1]["content"] == prompts.PLAN_NOT_MADE.format(how=prompts.PLAN_HOW_PROMPTED)
    assert not any(m["content"].startswith("[Wiki AI: your last reply") for m in fm.requests[3]["messages"])
    thinking = "".join(e["d"] for e in evs if e["t"] in ("think", "think_reset"))
    assert "Let's try searching again" in thinking


def test_a_plan_that_never_turns_into_a_call_never_becomes_the_answer(wiki, fake_model):
    fm = fake_model(
        stream('<tool_call>\n{"name": "search_wikipedia", "arguments": {"query": "Ada"}}\n</tool_call>'),
        stream(PLAN_ONLY_REPLY), stream(PLAN_ONLY_REPLY), stream(PLAN_ONLY_REPLY))
    evs = events(session(wiki, "Who was Ada?", model=R1, mode="prompted"))
    assert len(fm.requests) == 4  # asked twice, then gave up
    assert final(evs)["text"] == prompts.NO_ANSWER_WITH_RESULTS
    assert not [e for e in evs if e["t"] == "draft" and "Let's try" in e["text"]]


@pytest.mark.parametrize("text", [
    "Kilimanjaro is the tallest mountain in Africa at 5,895 m. I can look up more if you like.",
    "Kilimanjaro is 5,895 m high. Let me know if you want me to search for more.",
    "I will answer from the search: Kilimanjaro is 5,895 m high [[Mount Kilimanjaro]]. Let me check nothing else.",
    "Kilimanjaro, in Tanzania, is 5,895 m high.",
])
def test_ordinary_answers_are_not_taken_for_plans(text):
    assert not agent.is_unmade_plan(text)


def test_plan_only_reply_is_recognised():
    assert agent.is_unmade_plan(PLAN_ONLY_REPLY)
    assert agent.is_unmade_plan("I will search for the Emu War article. Let me search for it now.")


# ----------------------------------------------------------------------------------------------
# Repeated links and the source passage behind each citation
# ----------------------------------------------------------------------------------------------
from wikiai.agent import dedupe_links, source_passages  # noqa: E402


@pytest.mark.parametrize("text,expected", [
    # real Qwen 3.5 output (2026-11-20): the title was linked, then cited again at the end of the line
    ("- [[Tokyo]]: 14,254,039 (May 2025) [[Tokyo]]", "- [[Tokyo]]: 14,254,039 (May 2025)"),
    ("Delhi is large [[Delhi]] [[Delhi]].", "Delhi is large [[Delhi]]."),
    ("City proper: Tokyo is larger. [[Tokyo]] [[Delhi]]", "City proper: Tokyo is larger. [[Tokyo]] [[Delhi]]"),
    # a new sentence may cite the same article again
    ("It is [[Mount Kilimanjaro]], in Tanzania. It is 5,895 m tall [[Mount Kilimanjaro]].",
     "It is [[Mount Kilimanjaro]], in Tanzania. It is 5,895 m tall [[Mount Kilimanjaro]]."),
    # a link that is part of the wording stays
    ("[[Ada Lovelace]] worked with Babbage; [[Ada Lovelace]] wrote Note G.",
     "[[Ada Lovelace]] worked with Babbage; [[Ada Lovelace]] wrote Note G."),
    # different sections of one article are different citations
    ("Born 1815 [[Ada Lovelace#Early life]] [[Ada Lovelace]].", "Born 1815 [[Ada Lovelace#Early life]] [[Ada Lovelace]]."),
    ("`[[Emu]] [[Emu]]`", "`[[Emu]] [[Emu]]`"),
])
def test_repeated_citations_in_one_sentence_are_dropped(text, expected):
    assert dedupe_links(text) == expected


KILI = ("Article: Mount Kilimanjaro\n\nInfobox:\n[Highest point]\nElevation: 5,895 m (19,341 ft)\n\n"
        "Mount Kilimanjaro is a large dormant volcano in Tanzania. It has three volcanic cones.\n\n"
        "== Climbing ==\nThe first recorded ascent was in 1889 by Hans Meyer and Ludwig Purtscheller.")


def test_each_citation_gets_the_passage_it_rests_on():
    answer = ("The tallest mountain in Africa is [[Mount Kilimanjaro]], at 5,895 m. "
              "It was first climbed in 1889 by Hans Meyer [[Mount Kilimanjaro]]. It has a café [[Mount Kilimanjaro]].")
    got = source_passages(answer, {"Mount Kilimanjaro": KILI})
    assert got[0] == ["Mount Kilimanjaro", "Elevation: 5,895 m (19,341 ft)"]
    assert got[1] == ["Mount Kilimanjaro", "The first recorded ascent was in 1889 by Hans Meyer and Ludwig Purtscheller."]
    assert got[2] == ["Mount Kilimanjaro", None]  # nothing in the article says so: no passage


def test_citation_of_an_article_never_looked_up_has_no_passage():
    assert source_passages("Emus are birds [[Emu]].", {"Mount Kilimanjaro": KILI}) == [["Emu", None]]


def test_final_event_carries_source_passages(wiki, fake_model):
    fake_model(stream(calls=[("read_article", {"title": "Ada Lovelace"})]),
               stream(content="Ada Lovelace was born in London in 1815 [[Ada Lovelace]]."))
    evs = events(session(wiki, "When was Ada Lovelace born?"))
    [[title, passage]] = final(evs)["sources"]
    assert title == "Ada Lovelace" and "1815" in passage


@pytest.mark.parametrize("question,follow_up", [
    ("When was she born?", True), ("Who designed it?", True), ("What is its population?", True),
    ("How many people live there?", True), ("How tall is it in feet?", True),
    ("What is the tallest mountain and how high is it?", False), ("Is Paris big, and who lives there?", False),
    ("Is there a museum about emus?", False), ("Are there tigers in India?", False),
    ("There are many emus; why?", False), ("Who designed the Eiffel Tower?", False),
])
def test_follow_ups_that_lean_on_earlier_questions(question, follow_up):
    assert agent.refers_back(question) is follow_up


def test_follow_up_with_it_searches_for_the_earlier_subject(wiki, fake_model):
    fake_model(stream(content="It was designed by Babbage [[Analytical Engine]]."))
    history = [{"q": "What was the Analytical Engine?", "a": "A mechanical computer [[Analytical Engine]]."}]
    evs = events(session(wiki, "Who designed it?", history=history, auto=True))
    query = of(evs, "tool_call")[0]["args"]["query"]
    assert "analytical" in query and "engine" in query



def test_names_that_belong_together_stay_together(wiki):
    q = "Who wrote Pride and Prejudice?"
    assert agent.join_names(q, ["Pride", "Prejudice"], type("W", (), {"exact_title": staticmethod(
        lambda t: object() if t == "Pride and Prejudice" else None)})()) == ["Pride and Prejudice"]
    assert agent.join_names("Compare Tokyo and Delhi", ["Tokyo", "Delhi"], wiki) == ["Tokyo", "Delhi"]
    assert agent.join_names("Who was Ada Lovelace's father?", ["Ada Lovelace's"], wiki) == ["Ada Lovelace"]


def test_app_reads_only_a_result_that_really_matches(wiki, fake_model):
    fake_model(stream(content="Answer."))
    evs = events(session(wiki, "What is the tallest mountain on Venus?", auto=True))
    assert not [c for c in of(evs, "tool_call") if c["name"] == "read_article"]


def test_numbers_the_articles_dont_hold_are_reported():
    texts = {"Eiffel Tower": "The tower is 330 metres (1,083 ft) tall and was finished in 1889."}
    answer = "The [[Eiffel Tower]] is 330 m tall, finished in 1889 and visited by 7 million people in 2015.\n\n1. Paris"
    assert agent.numbers_not_given(answer, texts, "How tall is it, 2 things?") == ["2015"]
    assert agent.numbers_not_given("It is 1083 ft tall.", texts) == []  # commas don't matter
    assert agent.numbers_not_given("```\nx = 12345\n```\nIn 1889.", texts) == []  # code is skipped


# ----------------------------------------------------------------------------------------------
# A reply stuck in a loop (deepseek-r1:1.5b once wrote 163,840 tokens for one answer)
# ----------------------------------------------------------------------------------------------
LOOP = "The Emu War was fought in Western Australia in 1932 against the emus that were eating the wheat crops. "


def test_a_loop_is_recognised_and_trimmed_to_one_copy():
    text = "Answer: the war began in November 1932. " + LOOP * 12
    assert agent.repeating(text) and not agent.repeating("Answer: " + LOOP + "It ended in December.")
    assert agent.trim_loop(text).startswith("Answer: the war began in November 1932. " + LOOP[:60])
    assert agent.trim_loop(text).count("Western Australia") == 1


def _endless(content="", thinking="", counter=None):
    def chat_stream(model, messages, tools=None, num_ctx=16384, temperature=0.6):
        while True:  # never says done: only the app can stop it
            counter.append(1)
            yield {"thinking": thinking, "content": content, "tool_calls": [], "done": False, "done_reason": ""}
    return chat_stream


def test_an_answer_that_repeats_itself_is_stopped_with_a_note(wiki, monkeypatch):
    n = []
    monkeypatch.setattr(ollama, "chat_stream", _endless(content=LOOP, counter=n))
    f = final(events(session(wiki, "How did the Emu War end?", model="qwen3.5:9b")))
    assert len(n) < 100  # stopped soon after the loop began
    assert f["text"].count("Western Australia") == 1 and f["text"].endswith(prompts.RAN_ON_NOTE)
    assert prompts.answer_for_history(f["text"]).count("Western Australia") == 1


def test_thinking_that_repeats_itself_is_stopped_with_a_notice(wiki, monkeypatch):
    n = []
    monkeypatch.setattr(ollama, "chat_stream", _endless(thinking="Wait, let me check the date again. " * 3, counter=n))
    f = final(events(session(wiki, "How did the Emu War end?", model="qwen3.5:9b")))
    assert len(n) < 100 and f["text"] == prompts.NO_ANSWER_RAN_ON
    assert prompts.answer_for_history(f["text"]) == ""


def test_every_reply_has_a_length_limit(monkeypatch):
    sent = {}

    class R:
        status_code = 200

        def iter_lines(self):
            yield json.dumps({"message": {"content": "hi"}, "done": True, "done_reason": "stop"}).encode()

        def close(self):
            pass

    monkeypatch.setattr(ollama.requests, "post", lambda url, json=None, **k: sent.update(json) or R())
    list(ollama.chat_stream("m", []))
    assert sent["options"]["num_predict"] == ollama.MAX_REPLY_TOKENS


def test_the_example_citation_copied_from_the_instructions_is_dropped():
    answer = ("- [[Jupiter]] is the **largest planet** in the Solar System [[Exact Article Title]]\n"
              "His legacy lasted [[Exact Article Title]]. See [[Title]] and [[Lord Byron]].")
    assert agent.drop_placeholder_links(answer) == ("- [[Jupiter]] is the **largest planet** in the Solar System\n"
                                                    "His legacy lasted. See and [[Lord Byron]].")


def test_a_call_with_its_arguments_as_a_list_is_run(wiki, fake_model):
    # deepseek-r1:1.5b, shown as the answer before
    reply = ('```json\n{\n  "name": "read_article",\n  "arguments": ["Japan"],\n  "details": "The article titled '
             '\'Japan\' provides detailed information about Japan, including the capital. The capital of Japan is '
             'Tokyo."\n}\n```')
    assert agent.parse_text_tool_calls(reply) == [{"name": "read_article", "arguments": {"title": "Japan"}}]
    assert agent.parse_text_tool_calls('{"name": "search_wikipedia", "arguments": ["Ada", "Lovelace"]}') == \
        [{"name": "search_wikipedia", "arguments": {"query": "Ada Lovelace"}}]
    fake_model(stream(content=reply), stream(content="Its capital is Tokyo [[Japan]]."))
    f = final(events(session(wiki, "What is the capital of Japan?", model="deepseek-r1:1.5b", mode="prompted")))
    assert f["tool_calls"] == 1 and "read_article" not in f["text"]


def test_other_copies_of_the_example_citation_are_cleaned_up():
    assert agent.drop_placeholder_links("It is red [[Exact Article Title: Mars]]. Found by [[Wiki AI: search result]].") \
        == "It is red [[Mars]]. Found by."


def _failing_then(replies, error="EOF", times=1):
    state = {"n": 0}
    requests = []

    def chat_stream(model, messages, tools=None, num_ctx=16384, temperature=0.6):
        requests.append({"model": model, "tools": tools})
        state["n"] += 1
        if state["n"] <= times:
            yield {"thinking": "Let me search.", "content": "", "tool_calls": [], "done": False, "done_reason": ""}
            raise ollama.OllamaError(error)
        yield from replies[state["n"] - times - 1]
    return chat_stream, requests


def test_ollama_failing_to_parse_a_tool_call_is_asked_again(wiki, monkeypatch):
    fn, reqs = _failing_then([stream(content="Ada Lovelace was a mathematician [[Ada Lovelace]].")])
    monkeypatch.setattr(ollama, "chat_stream", fn)
    evs = events(session(wiki, "Who was Ada Lovelace?", model="qwen3.5:4b"))
    assert not of(evs, "error") and "mathematician" in final(evs)["text"] and len(reqs) == 2


def test_repeated_parse_failures_switch_to_text_calls(wiki, monkeypatch):
    fn, reqs = _failing_then([stream(content="Ada Lovelace was a mathematician [[Ada Lovelace]].")],
                             error="Ollama error 500: EOF", times=3)
    monkeypatch.setattr(ollama, "chat_stream", fn)
    f = final(events(session(wiki, "Who was Ada Lovelace?", model="qwen3.5:4b")))
    assert f["mode"] == "prompted" and reqs[-1]["tools"] is None and "mathematician" in f["text"]


def test_other_ollama_errors_still_show(wiki, monkeypatch):
    fn, _ = _failing_then([], error="model runner has unexpectedly stopped")
    monkeypatch.setattr(ollama, "chat_stream", fn)
    with pytest.raises(ollama.OllamaError):
        events(session(wiki, "Who was Ada Lovelace?", model="qwen3.5:4b"))


def test_a_line_of_links_has_nothing_to_check():
    answer = "It is 5,895 m tall [[Mount Kilimanjaro]].\n\nSources: [[Mount Kilimanjaro]], [[Tanzania]]\n\n[[Africa]] | [[Mount Kilimanjaro]]"
    got = source_passages(answer, {"Mount Kilimanjaro": KILI})
    assert got[0][1].startswith("Elevation") and [p for _, p in got[1:]] == ["", "", "", ""]


def test_numbers_written_with_spaces_or_in_titles_or_the_snapshot_date_count_as_given():
    texts = {"Speed of light": "It is exactly 299 792 458 metres per second."}
    answer = "Light travels at 299,792,458 m/s, as of 2026-06-17 [[Speed of light]] (see [[Apollo 11]])."
    assert agent.numbers_not_given(answer, texts, "How fast is light? 2026-06-17") == []
