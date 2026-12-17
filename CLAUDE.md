# Wiki AI: notes for Claude

Everything a new session needs to keep working on this project: what it is, how it's built, what has been
learned about DeepSeek, Ollama and Kiwix the hard way, how to test and release, and what's still open.
Last updated 2026-11-30, at version 2.8.1.

**Read LESSONS.md too.** It is the short version of everything learned so far (why things are built the way they
are, what was measured, what failed, the open questions), grouped by topic. This file is the detailed reference.
When you learn something that would change how the next person works on this project, add it there.

## Work in progress (stopped 2026-12-04, mid-task: the owner switched computers)

The owner asked to improve the search, make the AI smarter, patch bugs, tidy the code, and restyle the app's UI
with design tokens. This commit holds the first part. `__version__` is still 2.8.1: nothing here is released.

**Done, with tests (292 pass):**

- **Search rewritten in `wikiai/search.py`** (the ranking left `zimwiki.py`; the "Search" paragraph further down
  still describes the old code). Read that module's docstring first. What changed: a word in an article's title
  counts for the article instead of against it ("Tide" for "what causes the tides?"); words match their own forms
  only ("win" finds "winner", not "window"; `stem`, `word_pattern`, `IRREGULAR`); synonyms count in passages but
  not in titles; the name a redirect was found under counts as a title (`Candidate.alias`); every meaning of an
  ambiguous name is a candidate ("Amazon"); articles that the other best passages link to get a bonus; a list
  that is about the question isn't penalised; "second-largest" doesn't match "largest"; title lookups and word
  counts are cached, so a search takes about half the time. `Wiki.is_disambiguation` now takes a path.
- **Reading:** a focused read with no matching section takes the first sections up to half its room, and long
  tables keep their last rows (22 first, 8 last), so "smallest country" finds Vatican City in the list.
- **Measuring:** `devtools/retrieval_check.py` runs several question files. New: `retrieval_questions.json` (53,
  used for tuning with `eval_questions.json`) and `retrieval_heldout.json` (34, written after the rewrite; looked
  at twice to fix general flaws, so add fresh ones before trusting it again).

  | answer in the app's lookups / in the first three results | 2.8.1 | now |
  |---|---|---|
  | eval_questions.json (42) | 41 / 27 | 42 / 29 |
  | retrieval_questions.json (53) | 50 / 40 | 53 / 43 |
  | retrieval_heldout.json (34) | 31 / 25 | 33 / 23 |

  About 1.0 s a question instead of 2.0. These are from the last full run, before the "second-largest" fix: its
  run was interrupted, so run `retrieval_check.py` again. A sweep of the weights (`SENTENCE_BONUS`, `TITLE_BONUS`,
  `LEAD_BONUS`, `LINKED_BONUS`, `SIZE_BONUS`) moved results by one or two questions at most: they aren't touchy.
- **Thirteen bugs from a review** (all Mac-tested by pytest only): the model picked in Setup is now the one
  questions go to; the server refuses requests that don't come from its own window (`only_this_computer`: Host and
  Origin must be this computer's); bad request bodies get a 400 instead of a crash; a bad edition isn't saved; the
  folder can't change during a download; a download that can't start says why; an Ollama hiccup no longer
  switches the model (`list_models` returns None when Ollama doesn't answer); `OLLAMA_HOST` is read the way Ollama
  reads it; memory is rounded up (7.4 GB "usable" is an 8 GB computer); a link to a missing Wikipedia file no
  longer stops the app; repairing a damaged download needs no second copy's worth of space; a failed save of the
  download record (Windows) no longer ends the progress loop; JSON saves retry on Windows (`paths.write_json`);
  `[[Schrödinger's cat]]` displays correctly; Setup says why tool calls couldn't be enabled.

- **Search: answer kind and rerank by meaning (2026-12-16, the owner's request):** `search.answer_kind_term` (a "when"
  question favours passages with a date, "how many/tall..." ones with a number; `ANSWER_KIND_WEIGHT` 4) and
  `search.rerank` (the top 20 candidates' passages and the question embedded by `nomic-embed-text` in Ollama,
  `ollama.embed`; `EMBED_WEIGHT` 50 x cosine; off when the model isn't installed). Measured with
  `retrieval_check.py --workers 4 --set NAME=VALUE` on the three question sets and `retrieval_generated.json` (776
  questions Qwen wrote for the LoRA data, each with its source article; easier than real ones): see
  `devtools/results/2026-12-16_retrieval-check_rerank.txt`. Setup doesn't download nomic-embed-text yet (only this Mac
  has it); embedding models are hidden from the model menu. Speed with the GPU free is unmeasured.
- **Lookup sliders (2026-12-14, the owner's request):** Setup's model step has two sliders: "Lookups the AI can
  make per question" (`max_steps`, 1-12) and "Articles the app reads first" (`app_reads`, 0-4; 0 = the app's search
  only). Ranges in `paths.LOOKUP_LIMITS`, read through `paths.lookup_limit` (clamped), saved by
  `POST /api/setup/limits`, sent as `limits` in the setup status. Tested with pytest (295 pass) and in the browser
  pane; no model run with other values yet.

- **LoRA training tools (2026-12-15, the owner's request):** `devtools/lora/` (see its README): questions from random
  articles (`make_questions.py`), option 2 "answering from passages" (`make_passages.py`, a scripted model walking to
  the answer through the app's real lookups), option 3 "copying Qwen 9B" (`make_distill.py`, only answers passing the
  app's checks), and `train.py` (mlx-lm QLoRA, export through GGUF to Ollama). Tested on 18 questions, and prepare, train and
  export end to end with a 0.6B model; training the 8B is untested. Found on the way: Ollama 0.40.22 fails with "EOF" on any
  `<tool_call>` text from Qwen 3.5, so the app's native-to-prompted fallback can't work for Qwen.
  `devtools/lora/run_all.sh` runs option 3 unattended and keeps the checkpoint with the lowest validation loss
  (`adapters-best`, `best.json`). A Training screen in the app (`wikiai/training.py`, only from source on a Mac) shows
  and starts or stops it. First overnight run started 2026-12-15.
  Round 1 (2026-12-16): the best checkpoint passed 40/43 (original 41) in half the time, with 2 of 55 citations not
  found (original 11 of 58). From round 2 (see devtools/lora/README.md, "Changes after the first run"): DeepSeek
  answers first and Qwen only what it gets wrong, all layers, one pass with warm-up and taper, a learning-rate test,
  indirect and follow-up questions, the checkpoint picked by score (`pick.py`), and every setting on the Training
  screen (`work/settings.json`). Tested on the 0.6B model only; the 8B with these settings is untested.

**Not done yet:**

- Score real models on the new search (`devtools/eval.py`, compare with "Scoring"), and save the results.
- "Make the AI smarter": nothing tried yet. Ideas are in "Research" (DeepSeek's own search template, one worked
  example of a tool call, Qwen at its own temperature, a bigger context).
- Tidy `agent.py` (`Session.run` is one 200-line function) and the rest; `zimwiki.py` is done.
- The app's UI (`wikiai/web/index.html`) restyled with design tokens, as the website has (`docs/tokens.json`).
  The release zips leave `docs/` out, so the app needs its own tokens file.
- Bump the version, update this file's "Search" paragraph, LESSONS.md, the READMEs and `docs/assets/versions.js`.

## What it is

A desktop app for Mac and Windows with two halves:

- **Left: an offline English Wikipedia.** A Kiwix ZIM file (maxi with images, nopic, or mini) read with
  python-libzim, with a Wikipedia-style Main Page, title suggestions, full-text search, Back/Forward/Random.
- **Right: a local DeepSeek-R1 (through Ollama) that answers from that Wikipedia** by calling two tools,
  `search_wikipedia` and `read_article`. Every answer shows the lookups as cards, the reasoning in a collapsible
  Thinking box, `[[Title]]` citations as links, and "Articles searched" / "Articles read" lists. Every
  conversation is saved in History.

Everything runs on the user's computer and works with no internet once Wikipedia, Ollama and the model are
downloaded. Stack: Python 3.11+, Flask (local server), pywebview 6 (the window: WebKit on Mac, WebView2 on
Windows; `--browser` falls back to the web browser), libzim 4, requests, BeautifulSoup/lxml. One HTML file is
the whole UI.

## Working with the owner

- **Reply style:** about 1-3 sentences per point, no em dashes, minimal formatting (code blocks only for
  commands). Plain, direct, no recap of steps.
- **Be honest about what was tested.** Fixes for model behaviour have mostly been tested against
  `devtools/mock_ollama.py`, not the real model. Say so, and say what still needs trying on the real machine.
- **Things the owner explicitly asked for, keep them true:**
  - Always the newest Wikipedia snapshot from Kiwix (with a fallback to the previous one when the newest isn't
    on the mirrors yet).
  - DeepSeek uses real tool calls, and the answer lists the articles it searched and read.
  - The model is told what app it's part of and how to search (system message plus a note on every question).
  - Never discard or replace the model's answer because it didn't search; no forced tool calls or "nudges".
    One agreed exception (2026-11-19): a reply that is only a plan to search, with no call and no answer, is
    asked once or twice to make the call it described.
  - `<think>` tags and reasoning never appear in the answer; plans about searching go to Thinking.
  - Show when the AI searches (cards, status line).
  - The whole app works without internet.
  - Two editions: one for a fresh computer, one that reuses an existing Wikipedia file and model.
  - Chat history; a standard Wikipedia-style home page.
- **Releases from a cloud (claude.ai) session:** build both edition zips and send both; then update the doc
  `wiki-ai/README.md` in the claude.ai Project "Wikipedia download" with the keep-existing edition's README.
  From a local Claude Code session on the owner's Mac, commit and push; the owner can run from source.

## The owner's machines (and a friend's)

- **Mac (main):** MacBook Air M5, 24 GB unified memory. Wikipedia in `~/Wikipedia` (a maxi file of about 115 GB
  downloaded by the first version with aria2). Ollama with `deepseek-r1:14b` (about 10 GB in memory while loaded;
  shows as `llama-server`). Uses the keep-existing edition. This Ollama behaves like the "newer Ollama" described
  below: the stock 14b reports the "tools" capability.
- **Windows PC:** 32 GB RAM, Intel Iris Xe graphics (no discrete GPU, so answers are slow), Ollama 0.40.16,
  `deepseek-r1:8b`, nopic edition, clean-install edition, Wikipedia in the home folder's `Wikipedia`.
- **A friend's Mac:** clean install; maxi took about 12 hours to download and "the installation keeps getting
  corrupted". See "The downloader" below (fixed in 2.6.0, not yet confirmed by the friend).
- **A second Mac (seen 2026-11-18):** MacBook Pro (13-inch, M1, 2020, `MacBookPro17,1`), macOS 26.5.1, 16 GB, admin account on a school-managed Mac, started with no Python,
  Homebrew, Xcode tools, Ollama or Wikipedia. Used to test the installer from a fresh copy of the repo.

## Repository layout

```
wikiai/                 the app (a Python package; run with `python -m wikiai`)
  __init__.py           __version__ (shown in the window title, Setup and under every answer)
  __main__.py, main.py  start-up: logging, port, window (pywebview) or --browser, quitting frees the model
  server.py             Flask routes: Setup, Wikipedia pages, search, chats, /api/ask (streams events)
  agent.py              the question loop: app lookups, model calls, tool-call parsing, thinking split
  prompts.py            every text the model sees (system message, notes, tool descriptions, notices)
  ollama.py             Ollama client: status/start, models, pull, the tool-enabled copy, chat streaming
  deepseek_tools.gotmpl chat template for the tool-enabled copy (deepseek-r1-wiki:<tag>), for older Ollama
  zimwiki.py            the Wiki class: find, suggest, full-text search, article text for the model
  home.py               the Main Page (from the snapshot's own Main Page, plus "On this day")
  kiwix.py              finding the newest snapshot, mirrors, the resumable download, checksum
  chats.py              saved chats (one JSON file per chat)
  paths.py              edition, settings folder, settings.json defaults
  install.py            installer: Ollama (download + install, no admin), the Wiki AI shortcut; `python -m wikiai.install`
  edition.txt           "clean" or "existing" (set by release/package.py)
  web/index.html        the whole UI (HTML, CSS, JS in one file)
tests/                  pytest suite (shipped to users too; no Ollama or internet needed)
docs/                   the website (GitHub Pages): index.html, tokens.json (design tokens), build_tokens.py
devtools/               developer checks: mock Ollama, end-to-end, browser UI checks, replay, template tools,
                        eval.py (scores real models on eval_questions.json)
release/                package.py, editions.py, readme_template.md (the user-facing README)
build/                  PyInstaller scripts for a standalone .app / .exe
.github/workflows/      GitHub Actions: runs the tests, then builds the Mac and Windows apps
LESSONS.md              what was learned, by topic (models, Ollama, search, measuring, downloads, installers,
                        website, process) and the open questions
Install Wiki AI.command Mac installer: runs Start Wiki AI.command --install
Install Wiki AI.bat     Windows installer: runs Start Wiki AI.bat --install
Start Wiki AI.command   Mac launcher: finds Python 3.11-3.13 or fetches one with uv into .tools/, makes .venv,
                        installs packages, (--install: runs wikiai.install), starts
Start Wiki AI.bat       Windows launcher (CRLF line endings, kept by .gitattributes); Python from py/python, else uv
                        into .tools\, else winget
launcher.py             entry point for PyInstaller
```

Run from source: `python -m wikiai` (window) or `python -m wikiai --browser [--port N] [--no-open]`.
Environment variables: `WIKIAI_EDITION` (clean/existing), `WIKIAI_DATA_DIR` (settings, chats, logs),
`ZIM_DIR` (Wikipedia folder), `OLLAMA_HOST`, `WIKIAI_KIWIX_URL` (a different Kiwix; also turns off the public
fallback mirrors, which keeps tests off the internet).

Where things live on a user's machine:

| What | Mac | Windows |
|---|---|---|
| Wikipedia | `~/Wikipedia` | `%USERPROFILE%\Wikipedia` |
| Settings, chats, logs | `~/Library/Application Support/WikiAI` (`logs/wikiai.log`) | `%LOCALAPPDATA%\WikiAI` |
| Models | `~/.ollama/models` | `%USERPROFILE%\.ollama\models` |

settings.json keys (defaults in `paths.py`): `zim_dir`, `base_model` (deepseek-r1:8b; a fresh install switches
to the model Setup suggests, Qwen 3.5 9B on 16 GB+), `flavour` (maxi),
`num_ctx` (16384), `max_steps` (6 model tool calls per question), `verify_download`, `model_chosen`,
`folder_chosen`, `adopted`.

## Installing (fresh computer, or a clone of the repo)

`Install Wiki AI.command` / `.bat` → the Start launcher with `--install`:

1. **Python:** a Python 3.11-3.13 already installed, else uv (pinned `UV_VERSION`, downloaded from GitHub
   releases into `.tools/`) fetches python-build-standalone 3.12 into `.tools/python` and makes `.venv` with
   `uv venv --seed` (so pip works as before). No admin, Homebrew or Xcode tools. The Mac launcher skips
   `/usr/bin/python3`: on a Mac without Xcode's tools it only pops up the "install developer tools" dialog.
   A `.venv` whose Python no longer runs (folder moved, Python removed) is rebuilt.
2. **Packages:** pip install -r requirements.txt once (stamp file), as before.
3. **`python -m wikiai.install`:** Ollama if missing (Mac: `Ollama-darwin.zip` unpacked with `ditto` into
   /Applications if writable, else ~/Applications, then opened by path; Windows: `OllamaSetup.exe /SILENT`, a
   per-user install), then a shortcut (Mac: `~/Applications/Wiki AI.app`, a tiny bundle whose executable runs
   `Start Wiki AI.command` with output in `logs/launcher.log`; Windows: Desktop and Start menu `.lnk`).
4. Starts the app; the Setup screen does the model and Wikipedia. Setup also has an **Install Ollama** button
   (`/api/setup/ollama/install`, same code, progress in the status's `ollama.install`).

Tested on 2026-11-18 on a Mac with no Python, Homebrew, Xcode tools or Ollama (macOS 26.5, M-series, school
managed but admin): a fresh copy in a folder with a space in its name started in about two minutes; the Ollama
download/unpack (0.40.16, signature intact) and the shortcut bundle were tested into a scratch folder. The
Windows launcher changes are untested.

**2.8.0 fixes from a review of the installers** (Windows still untested): the launchers repair a moved folder's
`.venv` in place (`uv venv --allow-existing`, or `python -m venv` over it), keeping the packages, so a moved folder
still starts offline (tested on the Mac with a copy in "José's Wiki AI": 4 s, no downloads); `pushd "%~dp0"` so
the .bat files work from a network share; a clear message when run from inside the zip; only 64-bit x64 Pythons on
Windows, and `py` gets `<nul` so a Python install manager prompt can't hang it; uv uses only its own Pythons and the
system's certificates (`UV_PYTHON_PREFERENCE=only-managed`, `UV_NATIVE_TLS=1`), and the app and installer use the
system's certificates too (`truststore`, for school networks that inspect HTTPS). `install.py`: any running Ollama
is quit before an update, an old Ollama.app is set aside and put back if the update fails (`_replace_app`),
`ollama.start` opens the newest of /Applications and ~/Applications, an installed Ollama that's slow to start isn't
reinstalled, the Windows temp folder's cleanup can't fail an install, the Setup button can't start two installs,
shortcut paths go to PowerShell through environment variables (curly apostrophes), and the Mac shortcut shows an
alert pointing to `launcher.log` when the start fails. Not done: warning about OneDrive/iCloud-synced folders.

## How a question is answered

`POST /api/ask {question, chat_id?, page?, auto?}` streams NDJSON events from `agent.Session.run()`; the server
also saves the turn (with its events) to the chat when it finishes.

1. **App lookups** (`_auto_lookups`, before the model runs; cards labelled "The app searched Wikipedia",
   dashed): if "Include the page I'm reading" is on, read that page; if "Search for me first" is on (the
   default), search the question's four most telling keywords (by `word_weight`; filler words dropped; for a
   follow-up, the earlier subject is added), then read the best-ranked result among the top three if its passage
   covers at least half the query (`match` >= 0.5; nothing after a loosened search), and the articles of names in
   the question (`entities`: capitalised names via `proper_names`, "X and Y" joined when that's a title, a
   trailing 's dropped), up to `MAX_APP_READS` = 2. Until 2.7.0 it read the longest title made of the question's
   words, which picked "Sink" for the Titanic and "Chemical symbol" for gold.
2. **Model loop** (cards labelled "The AI searched Wikipedia", blue): up to `max_steps` calls. Each reply is
   streamed; thinking comes either in Ollama's `thinking` field or inside the content (see below). A complete
   tool call written as text stops the stream at once so it can run. When the budget is used up, the model is
   told to answer (`FINAL_ONLY`) and given no tools.
3. **Final answer:** shown as written, minus any tool-call text, with a plan above an "Answer:" heading moved to
   Thinking. Notices replace an empty answer (cut off, out of lookups, looked up but didn't answer). These
   notices are never sent back to the model in later turns (`prompts.answer_for_history`); the question of a
   turn with no answer stays in the history (answer "") only so a follow-up's "she" can find its subject.

Event types: `chat` (new chat id), `step` (a new model reply), `think`, `think_reset` (replace this step's
thinking), `draft` (answer so far; empty text takes it back), `tool_call` (`auto`/`reason` for app lookups),
`tool_result`, `final` (text, cited, searches, read, tool_calls, text_calls, mode, model, version, usage, sources,
`unsupported_numbers`), `error`,
`done`.

**Two modes** (`(model, mode)` from `server.tool_model` / `ollama.ensure_tool_model`, cached per run):

- `native`: tools passed to Ollama; calls come back as `tool_calls`; results go back as `role: tool` messages.
- `prompted`: no tools passed. The tools are described in the system message (`PROMPTED_TOOLS`, Qwen-style
  `<tool_call>{json}</tool_call>`), the model writes calls as text, and results go back as a user message of
  `<tool_response>` blocks ending with `AFTER_RESULTS` (a reminder of the question). Used for stock DeepSeek-R1
  (since 2.5.1), when the tool-enabled copy can't be created, and as a fallback mid-question.

**Text tool calls are always parsed** (`parse_text_tool_calls`), in either mode: `<tool_call>` blocks (several
JSON objects per block too), DeepSeek's own `<｜tool▁call▁begin｜>` format, and "loose" calls: a JSON object
naming a tool (often in a ```json block under a label like `1. **search_wikipedia**:`), or a tool name followed by
a ```json block of arguments. Only the first loose call in a reply is run (later ones named guessed titles), and
everything after it is dropped, never shown or sent back. Tool names are normalized (`functions.search`,
`wikipedia_search`, ...). An exact repeat of an earlier call isn't re-run; the model gets the result again with
`REPEATED_CALL` in front.

**Thinking split** (`split_think`): for a reasoning model whose thinking Ollama didn't separate, text is
thinking until the last `</think>` (no opening tag needed); a partly received tag is held back; a reply that
never closes its "thinking" was the answer. A reply that talks about its tools or opens with "I will search..."
goes to Thinking (`looks_like_planning`), and nothing is shown as a draft until 120 characters have arrived.

**Recovery:** Ollama says "does not support tools" → switch to prompted (remembered for the run). The model
sends nothing after native tool results → switch to prompted. Empty reply, or a reply that is only thinking (no
text, no call; Qwen 3.5 does this) → ask again (`CONTINUE`), at most twice (not once the lookups are used up). A reply that is only a plan to look something up, without the call (`is_unmade_plan`: opens like a plan,
ends with "Let's try searching...", cites nothing, isn't an offer like "if you like") → the plan goes to Thinking,
and the model gets its plan back plus `PLAN_NOT_MADE` ("make the call or answer"), at most twice; after that a
notice replaces the answer. The owner agreed to this one nudge on 2026-11-19 because the model itself asked to
search; answers that simply didn't search are still never retried. The tool-enabled copy was deleted → create it again. Context too long → older tool results are shortened
first, the shared page last. **A reply that loops** (2.8.0): every reply is capped at `ollama.MAX_REPLY_TOKENS`
(6,144; `num_predict`), and while streaming the app checks every 400 characters whether the last 120 characters
of the content or thinking occur 4 times in its last 6,000 (`repeating`); if so it stops the reply, keeps one copy
(`trim_loop`), and adds `RAN_ON_NOTE` (or `NO_ANSWER_RAN_ON` if there was no answer). Without this Ollama never
stops a loop: it drops the oldest part of the context and goes on to 10x `num_ctx` (deepseek-r1:1.5b wrote 163,840
tokens in 69 minutes for one question, and the per-chunk parsing, which is quadratic, took hours more). No false
stop on 16,309 saved real answers and thinking texts.

**Search** (`zimwiki.lookup_for_model`, rewritten in 2.8.0): libzim's own full-text ranking favours titles that
repeat the words ("Red Planet Hotels" for "red planet", lists of mountains for "tallest mountain africa"), so the
main article was often missing. Now a pool of candidates is gathered: title matches for the whole query, articles
named by part of it (`key_articles`, also over the question itself), each keyword's own article ("Gold"), the
question's names (`entities`), full-text hits for the query and for every pair of its four most telling words
(via "part"), and one hop: the articles linked from the best passages of the top six. Each candidate is scored by
its best paragraph (`_paragraphs`: a quick regex over the HTML, infobox rows included, footnotes skipped): the sum
of `word_weight` (inverse document frequency from libzim's match counts, cached) of the query's words it contains,
with `SYNONYMS` as alternatives (tallest/highest, moon/lunar...), half again for words found together in one
sentence, the question's other words at half weight, title words at half weight, plus: title coverage (up to 3,
+1 per extra matched word, +3 if the title holds the whole query), article size (up to 4), +2 for a named article,
the name head start (0.6 x the name's word weights, up to 8, also for titles containing the name), x0.8 for
lists, x0.5 for disambiguation/name pages; "why" questions add "because/due to" as a term (`QUESTION_CUES`). The
snippet is the best passage cut to about 320 characters (`excerpt`), so results read like a web search and the
answer is often in them. A search takes 0.3-4 s (1.7 s on average for the app's own search). `Session.search`
still loosens a query that matched nothing as a whole (no "title" or "text" hit).
`devtools/retrieval_check.py` measures this without a model (see "Scoring").

**Reading for the question** (`zimwiki.read_for_model(..., focus=)`, 2.7.0): every article read (the app's and the
model's) gets the question's keywords as `focus`. The model then gets the infobox (1,200 characters), the
introduction (2,000) and the sections that mention those words most (a word in the heading counts 4), up to 4,500
characters in article order, then the names of the other main sections. With no keyword in any section it reads
as before (6,000 characters from the top). The app never reads a disambiguation page itself (`is_disambiguation`:
"may refer to" in the opening). On the real snapshot this cut prompts by 16-30%.

**After the answer:** `link_titles` links read articles named without [[ ]], then `dedupe_links` drops a citation
that repeats a link made earlier in the same sentence ("[[Tokyo]]: 14 million [[Tokyo]]"). `source_passages`
finds, for every [[link]] in order, the passage of what the model was given (read text, else the search snippet)
that best matches the sentence citing it (shared words, numbers count 3); the final event carries them as
`sources` and the UI shows the passage when the user hovers the link. When nothing matches (None) the link is
marked "not found in what the AI read" (dashed orange, a small "?", an explanation on hover, a note under the
answer); a line of links only ("Sources: [[Gold]]") has nothing to check (""). Numbers in the answer found in
nothing the model was given (`unsupported_numbers`; also checking "299 792 458", and leaving out link titles, the
question and the snapshot date) get the same dashed underline. Limit: a number taken from the wrong article's
snippet isn't caught (the 1.5b gave Kilimanjaro "3,107 feet" from Drakensberg's snippet). Follow-ups: he/she/they always, and "it"/"its"/"there" (not "is there"/"there
are") when the question has at most two keywords of its own and no names (`refers_back`).

**Timing:** `chat_stream` passes Ollama's token counts and durations on; the final event has `usage` (steps,
prompt tokens and seconds, output tokens and seconds) and the log has a line per answer.

## DeepSeek and Ollama: what was learned

- **Older Ollama (Go templates):** the stock deepseek-r1 templates have no tool support, so Ollama refuses
  tools. The app creates `deepseek-r1-wiki:<tag>` from the same weights with `deepseek_tools.gotmpl`
  (`/api/create {model, from, template}`; nothing downloads). Rules that template must keep (checked by
  tests/test_template.py and devtools/ollama-harness):
  - Ollama takes the tool-call tag from the first text inside `{{ if .ToolCalls }}`: it must be `<tool_call>`.
  - With thinking on, the prompt must end with `<think>\n`, so Ollama's thinking parser starts inside the
    thinking and separates it. With thinking off, it ends with an empty `<think>\n\n</think>\n\n`.
  - The template is sent stripped (no trailing newline after `<think>`).
- **Newer Ollama (seen with 0.40.x, and on the owner's Mac):** stock models run in llama-server with the GGUF's
  own Jinja template, the stock deepseek-r1 reports "tools", and reasoning arrives in the content with only a
  closing `</think>`. DeepSeek-R1's own template never describes the tools, and after tool results it ends the
  prompt with `<｜tool▁outputs▁end｜>` without opening an assistant turn (verified by rendering the llama.cpp
  copy, `deepseek-ai-DeepSeek-R1-Distill-Qwen-32B.jinja`, with devtools/render_with_template.py). The model then
  replies with nothing. That's why 2.5.1 uses prompted mode for any stock DeepSeek-R1.
- **deepseek-r1:14b** (an older distill onto Qwen2.5) almost never makes a clean tool call. It writes a
  numbered plan ("I will use the search_wikipedia tool..."), lists calls as ```json blocks, and then writes an
  "Answer:" about articles it never read. Everything in agent.py about loose calls, plans and answer headings
  exists because of it. The app's own lookups ("Search for me first") matter most with this model.
- **deepseek-r1:8b** (distilled from R1-0528 onto Qwen3, trained with function calling) is the best DeepSeek
  model and makes real tool calls far more often.
- **Real 8b run (2026-11-18, the second Mac, 16 GB, Ollama 0.40.16, nopic 2026-06, prompted mode):** five
  questions, 1-3 minutes each, no errors, no `<think>` or tool-call text in any answer. With "Search for me first"
  on it answered from the app's lookups and made no calls itself; with it off it made one text call
  (`search_wikipedia "African mountains height"`) and answered from the snippets without reading. Weak spots:
  it often cites as `**"Ada Lovelace"**` instead of `[[Ada Lovelace]]` (no link), and for "Compare the
  populations of Tokyo and Delhi" the app read only Delhi, so Tokyo's figure came from elsewhere (metro vs city).
  Fixed the same day: `link_titles` turns a read article's title written as `**"X"**`, `"X"`, `*X*` (or, failing
  that, its first plain mention) into `[[X]]`, and `_auto_lookups` also reads capitalized names in the question
  (`proper_names`, up to `MAX_APP_READS` = 2 reads). Rerun on the real 8b: every answer linked its articles, and
  the Tokyo/Delhi answer read both and separated city proper from metro area correctly.
  Also seen: with "Search for me first" off, one reply was only a plan ("I should search again with keywords like
  'Mount Kilimanjaro height'... Let's try searching again") with no call, and it was shown as the answer. The
  owner chose (2026-11-19) to retry with a message: see `is_unmade_plan` under Recovery.
- **Model choices (2.6.0, `ollama.MODEL_CHOICES`; Qwen suggested since 2.7.0, see "Scoring"):** deepseek-r1:8b, deepseek-r1:8b-0528-qwen3-q8_0
  (same model, 8-bit, 24 GB+), deepseek-r1:14b (older, 24 GB+), deepseek-r1:7b (older), deepseek-r1:1.5b (8 GB
  computers), qwen3.5:9b (not DeepSeek; much better published tool-calling scores), and since 2.8.0 qwen3.5:4b
  (suggested on 8-15 GB; 4.0 GB MLX download on Apple silicon, 3.3 GB GGUF elsewhere, 4.1 GB in memory at 16k
  context, reports tools, thinking and vision, runs native). The friend with the "too dumb" model was on the 1.5b.
  Sizes from the Ollama registry on 2026-11-20; on Apple silicon Ollama 0.40 downloads qwen3.5:9b's MLX build
  (7.6 GB, 8.6 GB in memory at 16k context, runner "mlx"), elsewhere the 6.6 GB GGUF. Setup marks what doesn't fit this computer's memory
  (`total_memory_gb`) and suggests one; picking a model that isn't downloaded downloads nothing until Download is
  clicked (`/api/setup/model {download: false}` answers 409). A survey on 2026-11-19 found nothing newer and small
  from DeepSeek: everything after R1-0528 (V3.x, V4, V4.1-Flash) is a huge MoE, cloud-only on Ollama or 128 GB+
  locally; DeepSeek-VL2 can't run in Ollama at all.
- **Real qwen3.5:9b run (2026-11-20, the second Mac, Ollama 0.40.16, MLX, nopic 2026-06):** reports tools,
  thinking and vision, so it runs in native mode (`tool_calls` come back cleanly; thinking in Ollama's field).
  First run of the five questions: two good answers, but twice it stopped after thinking only (once with the
  whole answer drafted in its thinking, once after "Let me search...") and got a notice, and the follow-up "When
  was she born?" lost its subject because that unanswered turn was dropped from the history. Fixed both (see
  Recovery and Final answer). Second run: all five answered correctly with links and no leaks, 30 s to 4 min
  each; with "Search for me first" off it made two real native calls (search, then read Mount Kilimanjaro), and
  with it on it once read a section itself. One thinking-only reply was retried and then answered. Weak spots:
  the Emu War answer mixed up the first withdrawal (8 November) with the end, and it repeats `[[X]]` after
  already linking X. Much better at tool calls than the 8b, but slower and a bigger download.
- Ollama keeps a model loaded `keep_alive` after the last request (the app uses 10 minutes). On quit (window
  close, Cmd-Q, Ctrl-C, Terminal closed: SIGHUP/SIGTERM) the app sends `keep_alive: 0` to unload it, because the
  owner saw 10 GB still used after closing.
- `/api/chat` with `think: true` on a model without thinking fails; the client retries without it and
  remembers. `done_reason: "length"` means the context ran out.

## Kiwix (checked 2026-11-17 in the browser)

- `download.kiwix.org` redirects to `lb.download.kiwix.org`, a MirrorBrain 2.19 load balancer. Each request
  for a file is redirected to one mirror, picked at random by weight among the mirrors for the client's country.
- English files then: maxi 2026-08 (119G, 127,418,087,648 bytes, dated 2026-09-08), nopic 2026-06 (49G), mini
  2026-09 (13G); older maxi 2026-02 (115G), nopic 2026-03, mini 2026-06. "Newest" can differ per edition.
- Next to every file: `.sha256`, `.sha1`, `.md5`, `.meta4`, `.metalink`, `.torrent`, `.magnet` and a
  `.mirrorlist` HTML page.
- **The `.meta4` has everything a careful downloader needs:** size, md5/sha-1/sha-256, a
  `<pieces length="4194304" type="sha-1">` list (30,379 piece hashes for maxi 2026-08) and the mirror URLs with
  priority and country (generated per client location).
- US mirrors and weights for maxi 2026-08: ny.mirror.driftle.ss 10000, wi.mirror.driftle.ss 6000,
  ftpmirror.your.org 4416, dumps.wikimedia.org 100; elsewhere ftp.nluug.nl (nl), mirror.download.kiwix.org (fr),
  mirrors.dotsrc.org (dk). Mirrors copy from the master with rsync.
- In a browser, only mirror.download.kiwix.org allows cross-origin requests; to test another mirror from the
  built-in browser, open a page on that mirror first. From a terminal there's no such limit.
- The cloud sandbox can't reach download.kiwix.org at all (proxy). The owner's Mac and its built-in browser can.

## The downloader (2.6.0; fixes the friend's corrupted, slow downloads)

Reported 2026-11-17: on a Mac, maxi took about 12 hours and "the installation keeps getting corrupted" (version
unknown, never confirmed with the friend's log). The 2.5.1 downloader used one connection, mixed mirrors on
reconnects without checking them, trusted server-reported sizes, never checked a 206's offset, threw away all
127 GB on a checksum mismatch, had no lock against two app instances, and didn't keep the Mac awake.
`kiwix.Download` now:

- reads the `.meta4` first (`parse_meta4`): exact size, SHA-256, SHA-1 per 4 MB piece, mirrors by priority;
- downloads pieces in ascending order over `CONNECTIONS` (4) connections, each request to one listed mirror, with
  `Accept-Encoding: identity`; a piece is kept only if it's a 206 with the exact Content-Range, the meta4's
  total, the right length and the right SHA-1. Bad pieces are refetched from another mirror; 3 failures in a
  row bench a mirror (60 s, doubling to 10 min); 404/403 drops it. Per-mirror stats go to the log;
- records verified pieces in `<name>.zim.part.pieces` (copied, then the data fsynced, then saved, every 5 s);
- checks an older sequential `.part` with no record, or a `.part.corrupt`, piece by piece ("verifying") and
  refetches only bad pieces. Setup shows "Repair download" for a `.part.corrupt`;
- locks `<part>.lock` (fcntl / msvcrt) so a second window gets an error instead of writing the same file;
- keeps the computer awake: NSProcessInfo activity on Mac (falls back to `caffeinate`), SetThreadExecutionState
  on Windows. A closed MacBook lid still sleeps: when connections fail and the wall clock has run ahead of
  `time.monotonic()` (which stops while a Mac sleeps; `_asleep_since`), the download waits `SLEEP_GRACE` (2 min)
  for the Wi-Fi instead of stopping, and if it never comes back says the computer slept
  (`DOWNLOAD_SLEPT_MESSAGE`). Setup shows "keep the lid open" while downloading. Not detectable on Windows;
- still checks the whole-file SHA-256 at the end;
- without piece hashes (no meta4), streams as before but checks the 206 offset and size, and pins reconnects to
  the mirror the redirect chose.

Tested against `tests/fake_kiwix.py` (corrupt, short, wrong-offset and range-ignoring mirrors, resume, repair,
pause, two instances) and on 2026-11-18 against the real Kiwix from the owner's Mac: `wikipedia_en_100_2026-08.zim`
(333 MB, 80 pieces) in 43 s from four US mirrors, sha256 matched; a copy with one flipped byte, set aside as
`.part.corrupt`, was repaired by refetching one piece. Not yet seen: a full maxi download, the Windows lock and
keep-awake.

**First full real download (2026-11-18, the second Mac, nopic 2026-06, 52.7 GB, 12,563 pieces):** finished,
passed the SHA-256 and opened. About 6.8 MB/s overall (ftpmirror.your.org 6-8 MB/s, dumps.wikimedia.org 3 MB/s,
the driftle.ss mirrors under 1 MB/s; the shared piece queue gives slow mirrors fewer pieces). After 1 h 45 min the
network went away (all mirrors timed out, then DNS failures in bursts about 17 minutes apart: the Mac was
asleep, most likely a closed lid, which keep-awake can't prevent). The app declared "offline" after about 70
minutes. Resume while still offline hit a bug, fixed since: with the meta4 unreachable `_run` fell back to the
single-stream path, which truncated the `.part` to its first missing piece (lost 1.3 GB of verified pieces
here; could have been most of the file). Now a download with a `.pieces` record never falls back to one stream:
it reports offline (or "list of pieces isn't available") and keeps everything. The next Resume, once online,
re-checked 43 GB in under a minute and fetched the remaining 2,283 pieces at about 12.5 MB/s.

## Version history

- **First version (not in this repo):** `setup.sh` / `run.sh`, Homebrew, aria2 download of maxi into
  `~/Wikipedia`, deepseek-r1:14b. The keep-existing edition exists for computers set up with it.
- **2.0-2.3.0:**
  - Built the desktop app, with Mac and Windows launchers and PyInstaller/GitHub Actions builds.
  - Tool calls through the deepseek-r1-wiki copy, with answers listing the articles searched and read.
  - Uninstall and update instructions.
  - Chat history and the Wikipedia-style Main Page.
  - The two editions.
  - The model told what it's part of (system message and question note).
  - Removed the old "discard the answer if it didn't search" logic, replaced by the app's own lookups.
  - Fixed `<think>` leaking into answers, and made searches visible as cards plus a status line.
- **2.3.1:** Windows download failure (HTTP error, size 0 MB).
  - Proper User-Agent and real error messages.
  - Other mirrors tried (meta4 / torrent web seeds / known public mirrors).
  - "Download the previous snapshot instead" button.
  - Size from the mirror list.
- **2.4.0:** review of the AI code with a pytest suite.
  - Old `<read>`/`<search>` text removed from tool results.
  - Odd tool arguments no longer crash.
  - Saved chats keep every step's thinking.
  - The fallback no longer repeats lookups.
  - "Introduction" reads only the introduction.
  - `[[Title#Section]]` links work.
  - A deleted copy is made again.
  - The tools are described when the template doesn't.
  - The copy's template starts in thinking.
  - Follow-ups search for the earlier subject.
  - Notices are kept out of the history.
  - CI runs the tests.
- **2.4.1:** whole app checked with the network cut off.
  - Clear offline messages in Setup.
  - A download that loses the internet stops and resumes later.
  - Wikipedia pages can't load anything from the internet (CSP).
  - Launchers start offline with the packages already installed.
- **2.4.2:** quitting frees DeepSeek's memory (keep_alive 0); keep_alive lowered to 10 minutes.
- **2.4.3:** the 14b's calls written as JSON in a plan are run, and its invented summary is dropped. A note
  under answers made without lookups. Code blocks and list numbering in answers.
- **2.5.0:**
  - Plans go to Thinking, never the answer.
  - Labelled JSON calls are understood, and only the first loose call runs.
  - "Answer:" headings are split off.
  - The answer is held back for its first 120 characters.
  - Repeated calls aren't re-run.
  - The version appears in the title, Setup and the answer footer.
  - README covers updating on a Mac (the " 2" folder trap).
- **2.5.1:**
  - Stock DeepSeek-R1 uses prompted mode, because its own template made it go silent after tool results.
  - Silence after tool results switches modes, and empty replies are retried twice.
  - A question reminder follows the results.
  - The article named in a search comes first (Emu before Emu Plains).

- **2.6.0:**
  - Installer: `Install Wiki AI.command` / `.bat` (Python via uv when missing, Ollama, a shortcut), and an
    Install Ollama button in Setup. The Mac launcher no longer triggers the Xcode tools dialog.
  - The downloader rework above (pieces, several mirrors, repair, lock, keep-awake); Resume while offline keeps
    every verified piece.
  - The "empty reply" note is sent once, not after every later round of results.
  - The tool-enabled copy is created once even while Setup polls; Setup polls don't pile up.
  - Bad `start`/`date` URL values give a 400 instead of a server error.
  - Articles the model read but named without [[ ]] become links; a question naming two things reads both.
  - A reply that only plans a lookup goes to Thinking and the model is asked to make the call (twice at most).
  - Setup offers six models with sizes and memory needs, and picking one no longer starts a download by itself.
  - Qwen 3.5 9B tested: a reply that is only thinking is asked again, and a follow-up after an unanswered
    question still finds its subject.
- **2.7.0:**
  - `devtools/eval.py`: real models scored on questions with known answers; token counts and timings per answer
    (final event `usage`, and the log).
  - Articles read for the question (infobox, introduction, matching sections), no disambiguation pages read by
    the app, and no doubled tool description for native-tool models: prompts 16-30% shorter.
  - Hovering a citation shows the passage it rests on (`sources` in the final event).
  - Repeated citations in one sentence dropped; "it"/"there" follow-ups find their subject.
  - Downloads wait out a sleeping Mac and say so; Setup asks to keep the lid open.
  - Qwen 3.5 9B is the suggested model on 16 GB+ (23/23 in the scoring, against 21/23 for DeepSeek 8B), and a
    fresh install starts on it.
- **2.8.1:** (committed 2026-11-29) "find the facts first" prompts and the native question reminder; citations
  and numbers not found in what the AI read are marked in the answer; Ollama "EOF" tool-call errors retried; list
  arguments run; placeholder citations cleaned up; scoring and test results saved in `devtools/results/`; the
  root README covers models, using the app, checking answers and troubleshooting. The 2.8.0 entry below lists
  some of these too, as they were made before the version was bumped.
- **Website (8090fc0 on 2026-11-29, 30b5cf8 and this commit on 2026-11-30, still 2.8.1):** GitHub Pages in `docs/`:
  About, Download (with every earlier version in a dropdown), "Your download has started", and Mac and Windows
  install guides; design tokens; tags for every version back to 2.3.1; LESSONS.md.
- **2.8.0:** (a friend found the model "too dumb": mostly the app handed it the wrong articles)
  - Search rewritten: candidates from several queries and one hop of links, ranked by their best passage, and
    the passage is the snippet. The app reads the best match instead of a title made of the question's words.
  - `devtools/retrieval_check.py` and 20 harder questions (43 in all).
  - Installer and launcher fixes (see Installing).
  - Qwen 3.5 4B added and suggested on 8-15 GB computers (instead of deepseek-r1:1.5b).
  - A reply that repeats itself is stopped, and every reply has a length limit (see Recovery).
  - A copied "[[Exact Article Title]]" (the instructions' example) is dropped from answers; "[[Exact Article
    Title: Mars]]" becomes [[Mars]] and "[[Wiki AI: ...]]" is dropped.
  - "Find the facts first": the system message and question note ask the model to find, in its thinking, the
    sentence in the results that states each fact, and keep names, dates and numbers as written; native mode now
    also gets a reminder of the question after the latest result (`NATIVE_AFTER_RESULTS`). See "Research".
  - Ollama failing to parse a native tool call ("EOF", qwen3.5) is asked again twice, then falls back to prompted.
  - A loose call with its arguments as a list (`"arguments": ["Japan"]`, deepseek-r1:1.5b) is run.
  - Citations and numbers not found in what the AI read are marked in the answer (see "After the answer").
  - Known miss: for "tallest mountain in Africa" the app reads Lesotho (its passage: "the highest peak in southern
    Africa"), though Mount Kilimanjaro is second with the answer in its passage. A bonus for query words standing
    close together fixed nothing and cut the retrieval check from 41/42 to 38/42, so it was taken out.
  - `eval.py` reports made-up facts: numbers in the answer found in nothing the model was given (the final
    event's `unsupported_numbers`), and citations with no matching passage (`sources` entries that are None).

## Scoring (devtools/eval.py)

23 questions in `devtools/eval_questions.json` (43 since 2.8.0). Every run below was on a Mac: the second Mac
(MacBook Pro M1, 16 GB, Ollama 0.40.16, nopic 2026-06); none on Windows. Runs from 2026-11-26 on are saved, with
every answer, in `devtools/results/` (its README has a table of them).

- **deepseek-r1:8b, 2.6.0 code (2026-11-20):** 21/23 passed, no leaks or notices, about 85 s per answer
  (45-139 s). Prompts of 2,200-6,600 tokens took 7-55 s to read (about 150 tokens/s); writing ran at about
  10 tokens/s, and the thinking makes up most of it (320-1,100 tokens), so writing is the larger half of the
  time. It made its own lookups only where "Search for me first" was off (3 questions, one call each). Failures:
  the Emu War answer said when but not clearly how it ended; "Ada Lovelace's father" was answered as "George
  Byron, a Member of Parliament", made up (the articles read say Lord Byron, the poet). Three answers cited a
  different article than expected (gold, Japan, sky) but had the facts.
- **2.7.0 code (2026-11-20):**
  - deepseek-r1:8b: 21/23 again. On the 21 questions timed in both runs: prompts 9% fewer tokens, 19% less time
    reading them; median answer 83 s → 70 s. (Two answers took about 2 hours each: the Mac slept during the run.)
    Byron now right (Lord Byron, poet). New failure: "Why is the sky blue?" the app's lookup reads "Sky blue" (the
    colour) and the 8b honestly said that article doesn't explain it, without searching further (2.6.0 got the
    same article and answered from memory). The Emu War answer still gives dates but not clearly how it ended.
  - qwen3.5:9b: 23/23, no leaks or notices, median 49 s (23-187 s). It made 20 lookups of its own (the 8b: 4),
    e.g. searching "Rayleigh scattering" after the "Sky blue" article didn't explain. Reads more (8,500 prompt
    tokens a question on average, read at about 250 tokens/s) but writes far less thinking (370 tokens at about
    12/s).
  - **Decision:** Qwen 3.5 9B is now the suggested model wherever it fits (16 GB+; `recommended` in
    `MODEL_CHOICES`, listed first), and a fresh install starts on the suggested model (`setup_status`: only while
    nothing is chosen and the current base isn't installed, so existing setups keep their model). Below 16 GB the
    largest DeepSeek that fits is suggested. The app is still built around DeepSeek's quirks, and DeepSeek stays
    one click away; the owner's rules about DeepSeek (real tool calls, lists of articles) hold for every model.
- **2.8.0 code (2026-11-26, 43 questions; the copy scored was taken just before the last two search tweaks:
  a keyword's own article via "word", and a disambiguation name passing its bonus to its first meaning):**
  - Retrieval (`retrieval_check.py`, no model): the answer is in the first three results for 27/42 questions
    (2.7.0: 22/42) and anywhere in the app's lookups for 41/42 (2.7.0: 37/42). The only miss is "smallest
    country" (Vatican City never reached; Qwen found it with its own searches). A search takes about 1.7 s
    (0.4 s before).
  - qwen3.5:9b: 43/43, no leaks or notices, median 48 s, 18 lookups of its own. On the 20 new questions 2.7.0
    also passed 20/20 (median 42.5 s against 47.5 s), so for Qwen the rewrite shows in what it is handed, not
    the score.
  - deepseek-r1:8b: 41/43, no leaks or notices, median 67 s, 3 lookups of its own; all 20 new questions passed,
    and "Why is the sky blue?" passes again (the app now reads the right article). Failures: the Emu War answer
    still doesn't say how it ended, and "How many people live there?" wrote "122,950,000" without "million"
    (a correct answer; the check now accepts the number).
- **Small models for 8 GB computers (2026-11-27, 2.8.0 code, 43 questions, the same 16 GB Mac):**
  - qwen3.5:4b: 43/43, no leaks or notices, median 27 s (14-74 s), 12 lookups of its own. Made-up facts: 7 of 43
    answers had a number found in nothing it was given (mostly rounded or converted figures), 7 of 96 citations
    had no matching passage, 3 of them the copied "[[Exact Article Title]]" (now dropped).
  - deepseek-r1:1.5b: 30/43, median 21 s, 24 lookups of its own. 9 of 43 answers had numbers not in the articles
    and 15 of 44 citations had no matching passage (e.g. "Tangurana Mountain" for Africa's tallest, Drakensberg for
    the Nile). It looped in 3 of 86 answers over two runs: the first run's loop ran 69 minutes; with the loop stop
    the other two ended after 12-14 s with `NO_ANSWER_RAN_ON`.
  - **Decision:** qwen3.5:4b is suggested on 8-15 GB (listed second, `recommended`); the 1.5b stays a choice.
    Untested on a real 8 GB computer: 4.1 GB in memory should fit, but speed there is unknown.
- **"Find the facts first" (2026-11-28, same Mac, 43 questions; base = commit 6858f3e):**

  | model | passed base / new | citations with no matching passage, base / new | median s |
  |---|---|---|---|
  | deepseek-r1:1.5b | 30, 28 / 30 | 15/44, 14/38 / 8/41 | 21, 19 / 18 |
  | qwen3.5:4b | 43 / 41 (a correct refusal the check missed, an Ollama "EOF"; both fixed) | 4/93 / 8/90 (placeholders left out) | 27 / 26 |
  | deepseek-r1:8b | 42 / 41 | 27/68 / 18/61 | 74 / 81 |

  Answers with a number found in nothing the model was given: 8-9 / 8 (1.5b), 7 / 7 (4b), 7 / 7 (8b). One run per
  setting (two for the 1.5b base), so pass counts differ by noise; the citation numbers are the signal. Kept.
- Ideas the numbers point to: thinking is most of the time, so a "think less" option (Ollama's `think: false`
  where the model supports it) would be the biggest speed-up, at some cost in accuracy; untested.


## Research: making the model better (2026-11-28)

What the model makers and the literature say, against what the app does. Tested items are marked.

- **Sampling.** The app sends `temperature` 0.6 to every model (`ollama.chat_stream`) and leaves the rest to the
  model's own Ollama parameters. Qwen 3.5's card recommends, for thinking mode on general tasks, temperature 1.0,
  top_p 0.95, top_k 20, presence_penalty 1.5 (Ollama's qwen3.5 models carry exactly these, so only the temperature
  is overridden); 0.6 with presence_penalty 0 is its setting for precise coding. DeepSeek recommends 0.6 with
  top_p 0.95 (Ollama's deepseek-r1 models have them). Untested: Qwen at its own 1.0.
- **Context.** Qwen 3.5 advises at least 128K context "to preserve thinking capabilities"; the app uses 16K. Its
  hybrid attention keeps the KV cache small, so 32K may cost little. Untested.
- **No thinking in history** (Qwen's card): already so (`answer_for_history`).
- **DeepSeek-R1-0528 (the 8b)** supports a system prompt, and its card gives the exact template it was trained on
  for answering from web search: results as `[webpage X begin]...[webpage X end]`, citations as `[citation:X]`,
  plus "not all results are relevant, filter them". Presenting the app's lookups that way in prompted mode and
  mapping `[citation:X]` back to `[[Title]]` is the most promising untested idea for DeepSeek's grounding.
- **The original R1 distills (1.5b, 7b, 14b)** are meant to get no system prompt, with every instruction in the
  user message; the app sends a system message. Folding it into the question for those models is untested.
- **Find the facts first** (Anthropic's long-context study: pulling the relevant quotes before answering cut
  errors by about a third). Tested and kept, see "Scoring": fewer unbacked citations for both DeepSeeks.
- **Few-shot tool calls.** Small models call tools far better with worked examples (Meta-Tool, ACL 2026 Findings:
  +21.5% for a 3B model; LangChain: 16% to 52% with 3 examples). The app gives none. One short example exchange
  in prompted mode is worth trying, but small models copy examples (they copied "[[Exact Article Title]]"), so its
  facts should be obviously unrelated to any question. Untested.
- **Check the answer in code.** Practitioners check quotes verbatim against the sources and drop unsupported
  sentences rather than whole answers. The app already finds each citation's passage (`source_passages`) and the
  numbers it can't find (`numbers_not_given`). Built in 2.8.0: the UI marks them "not found in what the AI read"
  (see "After the answer"). Checked by hand in the browser pane with the 1.5b; `ui_checks.py` not run (no
  Playwright in the .venv).
- **Tool-tuned fine-tunes** of Qwen 3.5 4B on Hugging Face scored lower on BFCL than the base model: not worth it.
- **Ollama quirks seen here:** qwen3.5 tool-call parsing fails now and then ("EOF"; now retried). On Apple silicon
  the MLX runner's prefix cache grew the 4B from 3.8 GB to about 12 GB held over a 43-question run on the 16 GB Mac
  (it levels off there); whether it stays inside 8 GB on an 8 GB Mac is unknown. The GGUF tag
  `qwen3.5:4b-q4_K_M` (3.3 GB, llama.cpp runner, fixed KV cache) is the fallback if it doesn't. Untested.

## Testing

- `python -m pytest -q tests` (256 tests, 30 s; no Ollama, no internet). Must pass before any release.
  - `conftest.py`: `zim_path`/`wiki` fixtures (a small ZIM from `make_zim.py`), `fake_model` (scripted
    replies, records every request), `stream(content, thinking, calls, size, done_reason)` to script one
    streamed reply, and per-test settings folders.
  - `make_zim.py` builds the test Wikipedia: Ada Lovelace (with sections and an infobox), Charles Babbage,
    Analytical Engine, Main Page, date pages, Long Article (12 topics), Internet / History of the Internet,
    Mercury disambiguation, Emu / Emu War / Emu Plains / Sydney, and more.
  - `fake_kiwix.py`: a fake download.kiwix.org with mirrors, meta4, torrent and sha256, plus failure modes
    (`bad_redirect`, `missing`, `no_meta4`, `block_default_ua`, `drop_once`, `rate`) and mirror behaviours
    (good, corrupt, short, wrongstart, ignore_range, missing, unreachable).
  - Test files: test_agent (the loop, parsing, thinking, recovery; many tests replay real model replies from
    screenshots), test_server, test_ollama (against a tiny fake Ollama HTTP server), test_zimwiki, test_kiwix,
    test_template, test_install (shortcut, launchers' line endings and executable bits).
- `devtools/eval.py` scores real models on `devtools/eval_questions.json` (facts, links, leaks, notices, time,
  tokens). `devtools/retrieval_check.py` runs only the app's lookups for the same questions (about a minute, no
  model) and says whether the answer is in what the model would get. See "Scoring" below for results.
- `devtools/` (see its README): `e2e_check.py` (five Ollama setups end to end), `ui_checks.py` (Playwright),
  `replay.py` (paste a reply from a screenshot and see what the app does with it), `exit_check.py`, template
  tools, `offline.sh`.
- **What can only be tested on the owner's machines:** the real models and Ollama, real Kiwix downloads, the
  pywebview window (closing, Cmd-Q, App Nap), Windows. When a screenshot shows the model doing something new,
  first add it as a test (replay its exact text), then fix.

## Releasing

1. Bump `wikiai/__init__.py`; update `release/readme_template.md`. Its placeholders `{VERSION}`, `{FOLDER}`,
   `{EDITION_NAME}`, `{MODEL_RM}`, `{EDITION_INTRO}`, `{START_NOTES}` and `{UPGRADE_SECTION}` are filled from
   `release/editions.py`.
2. Run the checks (pytest, devtools/e2e_check.py, devtools/ui_checks.py), and on the Mac devtools/eval.py with
   the default model when prompts or the question loop changed (compare with "Scoring").
3. `python release/package.py` → `dist-release/wiki-ai-2-keep-existing.zip` and `wiki-ai-2-clean-install.zip`.
   These are copies without devtools/, docs/, release/, CLAUDE.md or LESSONS.md, with `wikiai/edition.txt` set and README.md
   generated. Run `python devtools/e2e_check.py dist-release/wiki-ai-2-keep-existing` on the result.
4. Tell users how to update. Mac: quit, move the old folder to the Trash, unzip, start. Unzipping next to the
   old folder makes "<name> 2" and the old version keeps running. Settings, chats, model and Wikipedia are
   outside the folder.
5. Add the version at the top of `docs/assets/versions.js` (date and a one-line note) and update the version in
   `docs/index.html` and `docs/download.html` (tests/test_docs.py fails until they match `__version__`).
6. Save scoring runs in `devtools/results/` (local paths removed, a row in its README) and a pytest and e2e log.
7. Commit, then tag: `git tag -a vX.Y.Z -m "Wiki AI X.Y.Z: <one line>"` on the commit that sets `__version__`.
   Annotated tags, so GitHub Desktop pushes them with the commits (if a tag doesn't show on GitHub, run
   `git push --tags`). The terminal has no GitHub credentials; the owner pushes.

**Versions and tags (from 2026-11-29, the owner's request):** every version gets a tag. A patch release
(2.8.1, 2.8.2) every couple of small changes or fixes; a minor release (2.9.0) for bigger features. Bump
`__version__` with each. Tags set retroactively (each on the last commit with that version): v2.3.1 (866d681),
v2.4.1 (be40a61), v2.4.2 (2ed8884), v2.4.3 (543ebb7), v2.5.1 (79eaf21, repository setup), v2.6.0 (5dd4222), v2.7.0
(fe2ca53, 2.7.0 with its docs and the Qwen suggestion), v2.8.0 (6858f3e), v2.8.1 (7a78e22). The history starts at
2.3.1 (866d681, 2026-11-10); the first version (setup.sh/run.sh) isn't in it. An earlier note here said nothing
before 2.5.1 was in the repository: wrong, check `git log` before writing history down. GitHub Releases (with the zips) need `gh` with credentials, which this
machine's terminal doesn't have: the owner can make one from a tag on GitHub.

## Website (docs/, GitHub Pages)

Three pages, published by GitHub Pages from the `docs` folder of `main` (Settings > Pages > Deploy from a branch >
main, /docs; `.nojekyll` keeps GitHub from running Jekyll), laid out like most app download sites:

- `index.html`, the About page: what it is, a drawing of the window, how it works, which model, questions.
- `download.html`: a Mac and a Windows download (the same zip; the visitor's system is pointed out), what you
  need, and **Previous versions**: a dropdown of every older version with its date and one-line notes, plus Mac or
  Windows, and a Download button.
- `install-mac.html`, `install-windows.html` (the Install tab; a Mac/Windows switch at the top): step-by-step
  guides with a Contents box: check the computer, download and unzip, run the installer (Gatekeeper and SmartScreen
  warnings, what the installer does), Setup (Ollama, model, Wikipedia edition with sizes and download times worked
  out at 10 MB/s), starting, updating (unzip the new version and run its installer, which repoints the shortcut,
  because a tag zip's folder name has the version in it), uninstalling (a table of paths) and common problems.
  They describe what `install.py`, the launchers and Setup do: change them when those change.
- `thanks.html?os=mac|windows&v=X.Y.Z`: "Your download has started". It starts the zip after 0.8 s (served as an
  attachment, so the page stays), shows a direct link if it didn't start, and the next steps for that system.
- `assets/versions.js` lists every version back to 2.3.1 (newest first, with date and notes; `installer: false`
  for those before 2.6.0, which start with `Start Wiki AI` and need Python 3.11+ and Ollama installed first; the
  dropdown and the download-started page say so) and asks the GitHub API for tags
  added since. **Add a line at the top with each release** (tests/test_docs.py checks it matches `__version__`).

- **Design tokens:** `docs/tokens.json` (W3C Design Tokens format) is the source of truth for every colour, font,
  type size, space, radius and shadow: primitives (`color.blue.500`, `space.4`) and a `theme` group of semantic
  colours for light and dark (`bg`, `text`, `accent`, `warn`...). `python docs/build_tokens.py` writes
  `docs/assets/tokens.css` (CSS custom properties; dark applies with the system setting or `data-theme="dark"`).
  `docs/assets/site.css` uses only those variables: tests/test_docs.py fails on a hard-coded colour, an unknown
  variable or a stale tokens.css. The colours match the app's own (`wikiai/web/index.html`).
- **Downloads** link to the tag's source zip (`archive/refs/tags/vX.Y.Z.zip`, both installers inside). The page
  also asks the GitHub API for the newest `vX.Y.Z` tag and updates the link, so it doesn't go stale between
  releases.
- **Style (the owner, 2026-11-29: "make the style and content less AI", then "keeping the wikipedia scheme is
  fine, but don't make it look like we forgot to include formatting"):** laid out like a wiki page: a masthead,
  page tabs (About, Download; Source on GitHub on the right), a framed content area, serif h1/h2 with a rule under
  them, an infobox and a Contents box on the About page, a framed figure with a caption, `wikitable` tables, boxes
  with tinted headers on the Download page, a notice box on the download-started page. No hero slogan, eyebrow
  labels, numbered cards, feature grids, shadows or accordions, and no Wikipedia logo or name as branding (the
  footer says it isn't connected to Wikipedia). Readability (2026-11-30, the owner: "make everything more readable"): 17 px
  text, line height 1.7, lines at most 70 characters (`layout.measure`), generous spacing between sections. Copy in the owner's reply style: plain sentences, facts and real
  numbers, no em dashes, no marketing words, no advice paragraphs the owner didn't ask for (they removed the "use
  Qwen 9B if you have 16 GB..." paragraph under the model table).
- The app window on the page is drawn in HTML and CSS (a real screenshot would be better; the browser pane's
  screenshots are too small).
- **The repository was private on 2026-11-29** (github.com/Andqiu1/wiki-ai answered 404 without signing in). Pages
  on a private repository needs a paid GitHub plan, and the download links and the tag lookup only work for
  visitors once the repository is public.
- Checked in the browser pane on 2026-11-29: desktop, phone width (375 px, no sideways scroll), light and dark;
  the download-started page sent the browser to the right tag zip (a 404 then, since the repository was private
  and the tags not yet pushed; a missing zip leaves the page for GitHub's 404).

## Gotchas

- `Start Wiki AI.bat` must keep CRLF line endings (enforced by .gitattributes and checked by package.py), and
  `Start Wiki AI.command` must stay executable.
- Python 3.11+ is needed for libzim 4 wheels. pywebview 6 depends on `proxy_tools` (pure Python, no wheel);
  pip resolves it fine.
- The app prefers port 8765 but takes a random free port if it's busy. Read the real address from the log
  ("serving on ...") rather than assuming 8765; devtools/common.py does this.
- The UI and the server's saved events must build the Thinking box the same way: per-step text,
  `think_reset` replaces the current step, and ". . ." separates steps.
- requests' `iter_content(1 MiB)` only yields every MiB, so download progress and speed update per MiB.
- Don't put user data (emails, Windows user names, IP addresses) in this repo.
