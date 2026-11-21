# Wiki AI: notes for Claude

Everything a new session needs to keep working on this project: what it is, how it's built, what has been
learned about DeepSeek, Ollama and Kiwix the hard way, how to test and release, and what's still open.
Last updated 2026-11-20, at version 2.7.0.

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
- **A second Mac (seen 2026-11-18):** 16 GB, admin account on a school-managed Mac, started with no Python,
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
devtools/               developer checks: mock Ollama, end-to-end, browser UI checks, replay, template tools,
                        eval.py (scores real models on eval_questions.json)
release/                package.py, editions.py, readme_template.md (the user-facing README)
build/                  PyInstaller scripts for a standalone .app / .exe
.github/workflows/      GitHub Actions: runs the tests, then builds the Mac and Windows apps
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
   notices are never sent back to the model in later turns (`prompts.answer_for_history`); the question of a
   turn with no answer stays in the history (answer "") only so a follow-up's "she" can find its subject.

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
sends nothing after native tool results → switch to prompted. Empty reply, or a reply that is only thinking (no
text, no call; Qwen 3.5 does this) → ask again (`CONTINUE`), at most twice (not once the lookups are used up). A reply that is only a plan to look something up, without the call (`is_unmade_plan`: opens like a plan,
ends with "Let's try searching...", cites nothing, isn't an offer like "if you like") → the plan goes to Thinking,
and the model gets its plan back plus `PLAN_NOT_MADE` ("make the call or answer"), at most twice; after that a
notice replaces the answer. The owner agreed to this one nudge on 2026-11-19 because the model itself asked to
search; answers that simply didn't search are still never retried. The tool-enabled copy was deleted → create it again. Context too long → older tool results are shortened
first, the shared page last.

**Search** (`zimwiki.lookup_for_model`): title matches for the whole query, then articles named by part of it
(`key_articles`: a 2-3 word name inside the query, or the article named by the rarest word), then full-text
hits. libzim's full-text search needs every word to match, so `Session.search` loosens a query with no matches
step by step.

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
`sources` and the UI shows the passage when the user hovers the link (none when nothing matches: a hint that the
sentence isn't in the article). Follow-ups: he/she/they always, and "it"/"its"/"there" (not "is there"/"there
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
  computers), qwen3.5:9b (not DeepSeek; much better published tool-calling scores).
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

## Scoring (devtools/eval.py)

23 questions in `devtools/eval_questions.json`, on the second Mac (16 GB, Ollama 0.40.16, nopic 2026-06).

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
- Ideas the numbers point to: thinking is most of the time, so a "think less" option (Ollama's `think: false`
  where the model supports it) would be the biggest speed-up, at some cost in accuracy; untested.


## Testing

- `python -m pytest -q tests` (about 230 tests, 30 s; no Ollama, no internet). Must pass before any release.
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
  tokens). See "Scoring" below for results.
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
