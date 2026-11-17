# Wiki AI: notes for Claude

Everything a new session needs to keep working on this project: what it is, how it's built, what has been
learned about DeepSeek, Ollama and Kiwix the hard way, how to test and release, and what's still open.
Last updated 2026-11-17, at version 2.5.1.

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
  corrupted". See "Open issue" below.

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
  edition.txt           "clean" or "existing" (set by release/package.py)
  web/index.html        the whole UI (HTML, CSS, JS in one file)
tests/                  pytest suite (shipped to users too; no Ollama or internet needed)
devtools/               developer checks: mock Ollama, end-to-end, browser UI checks, replay, template tools
release/                package.py, editions.py, readme_template.md (the user-facing README)
build/                  PyInstaller scripts for a standalone .app / .exe
.github/workflows/      GitHub Actions: runs the tests, then builds the Mac and Windows apps
Start Wiki AI.command   Mac launcher: finds Python 3.11-3.13 (or brew), makes .venv, installs, starts
Start Wiki AI.bat       Windows launcher (CRLF line endings, kept by .gitattributes); winget installs Python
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

settings.json keys (defaults in `paths.py`): `zim_dir`, `base_model` (deepseek-r1:8b), `flavour` (maxi),
`num_ctx` (16384), `max_steps` (6 model tool calls per question), `verify_download`, `model_chosen`,
`folder_chosen`, `adopted`.

## How a question is answered

`POST /api/ask {question, chat_id?, page?, auto?}` streams NDJSON events from `agent.Session.run()`; the server
also saves the turn (with its events) to the chat when it finishes.

1. **App lookups** (`_auto_lookups`, before the model runs; cards labelled "The app searched Wikipedia",
   dashed): if "Include the page I'm reading" is on, read that page; if "Search for me first" is on (the
   default), search the question's keywords (filler words like search/summarize/page dropped; for a follow-up
   with he/she/they, the earlier subject is added) and read an article the question names (the most specific
   title wins).
2. **Model loop** (cards labelled "The AI searched Wikipedia", blue): up to `max_steps` calls. Each reply is
   streamed; thinking comes either in Ollama's `thinking` field or inside the content (see below). A complete
   tool call written as text stops the stream at once so it can run. When the budget is used up, the model is
   told to answer (`FINAL_ONLY`) and given no tools.
3. **Final answer:** shown as written, minus any tool-call text, with a plan above an "Answer:" heading moved to
   Thinking. Notices replace an empty answer (cut off, out of lookups, looked up but didn't answer). These
   notices are never sent back to the model in later turns (`prompts.answer_for_history`).

Event types: `chat` (new chat id), `step` (a new model reply), `think`, `think_reset` (replace this step's
thinking), `draft` (answer so far; empty text takes it back), `tool_call` (`auto`/`reason` for app lookups),
`tool_result`, `final` (text, cited, searches, read, tool_calls, text_calls, mode, model, version), `error`,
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
sends nothing after native tool results → switch to prompted. Empty reply → ask again (`CONTINUE`), at most
twice. The tool-enabled copy was deleted → create it again. Context too long → older tool results are shortened
first, the shared page last.

**Search** (`zimwiki.lookup_for_model`): title matches for the whole query, then articles named by part of it
(`key_articles`: a 2-3 word name inside the query, or the article named by the rarest word), then full-text
hits. libzim's full-text search needs every word to match, so `Session.search` loosens a query with no matches
step by step.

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
- **deepseek-r1:8b** (distilled from R1-0528 onto Qwen3, trained with function calling) is the recommended
  model and makes real tool calls far more often.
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

## Open issue: the friend's corrupted, slow downloads (not yet fixed)

Reported 2026-11-17: on a Mac, maxi took about 12 hours and "the installation keeps getting corrupted". Version
unknown. 127 GB in 12 hours is about 3 MB/s. Not confirmed yet; the friend's log would settle it
(`~/Library/Application Support/WikiAI/logs/wikiai.log`; also ask for the version shown under answers, whether a
`.part.corrupt` file exists, and whether the Mac slept or the app was open twice).

What the 2.5.1 downloader (`kiwix.Download._run`) does wrong, found by reading the code:

1. **One connection.** A single HTTP stream; many mirrors cap per-connection speed. The first version used
   aria2 (several connections, metalink), which is faster.
2. **Mirrors get mixed.** Every reconnect goes back to the load balancer, which may pick another mirror, so one
   file can be stitched from several servers with nothing checking that their bytes agree.
3. **Trusts whatever size a server reports** (Content-Range/Content-Length) instead of the size in the meta4.
   A short or stale copy makes it "finish" early. It also never checks that a 206 starts at the offset asked for.
4. **All or nothing.** It checks only the whole-file SHA-256 at the end; a mismatch moves all 127 GB to
   `.part.corrupt` and the next attempt starts from zero. The meta4's 4 MB piece hashes are ignored.
5. **No lock.** Two app instances (the app takes another port if 8765 is busy) would both append to the same
   `.part`, which always corrupts it.
6. **Mac sleep / App Nap.** Nothing keeps the Mac awake during a long download, and when the window is in the
   background App Nap may throttle the process (pywebview runs the app's NSApplication in-process). Unverified.
7. requests asks servers for gzip by default; downloads should send `Accept-Encoding: identity`.

Planned fix (agreed direction, not started):

- Read the meta4 first: size, SHA-256, piece hashes, mirror list.
- Download in pieces over several connections (4-8), each pinned to one mirror URL, spread across mirrors.
- Check each 4 MB piece's SHA-1 as it lands; refetch bad pieces from a different mirror.
- Keep a small state file of verified pieces next to the `.part`, so resuming never trusts unverified bytes.
- Check every response: 206, the right start offset, the meta4 size.
- Lock the `.part` (fcntl on Mac, msvcrt on Windows) so only one app instance can download it.
- Keep the Mac awake and out of App Nap while downloading: `NSProcessInfo.beginActivityWithOptions_reason_`
  (pyobjc comes with pywebview) or `caffeinate -i -w <pid>`. On Windows use `SetThreadExecutionState`.
- Add "Repair" for an existing `.part.corrupt` or bad `.zim`: check it piece by piece and refetch only the bad
  pieces instead of 127 GB.
- Keep the final SHA-256 check.
- Log per-mirror speed and errors.
- Test it with tests/fake_kiwix.py: mirrors serving different bytes, short files, wrong offsets, two instances.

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

## Testing

- `python -m pytest -q tests` (about 160 tests, 15 s; no Ollama, no internet). Must pass before any release.
  - `conftest.py`: `zim_path`/`wiki` fixtures (a small ZIM from `make_zim.py`), `fake_model` (scripted
    replies, records every request), `stream(content, thinking, calls, size, done_reason)` to script one
    streamed reply, and per-test settings folders.
  - `make_zim.py` builds the test Wikipedia: Ada Lovelace (with sections and an infobox), Charles Babbage,
    Analytical Engine, Main Page, date pages, Long Article (12 topics), Internet / History of the Internet,
    Mercury disambiguation, Emu / Emu War / Emu Plains / Sydney, and more.
  - `fake_kiwix.py`: a fake download.kiwix.org with mirrors, meta4, torrent and sha256, plus failure modes
    (`bad_redirect`, `missing`, `no_meta4`, `block_default_ua`, `drop_once`, `rate`).
  - Test files: test_agent (the loop, parsing, thinking, recovery; many tests replay real model replies from
    screenshots), test_server, test_ollama (against a tiny fake Ollama HTTP server), test_zimwiki, test_kiwix,
    test_template.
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
2. Run the checks (pytest, devtools/e2e_check.py, devtools/ui_checks.py).
3. `python release/package.py` → `dist-release/wiki-ai-2-keep-existing.zip` and `wiki-ai-2-clean-install.zip`.
   These are copies without devtools/, release/ or CLAUDE.md, with `wikiai/edition.txt` set and README.md
   generated. Run `python devtools/e2e_check.py dist-release/wiki-ai-2-keep-existing` on the result.
4. Tell users how to update. Mac: quit, move the old folder to the Trash, unzip, start. Unzipping next to the
   old folder makes "<name> 2" and the old version keeps running. Settings, chats, model and Wikipedia are
   outside the folder.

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
