# What we learned building Wiki AI

The lessons from building Wiki AI (versions 2.3.1 to 2.8.1, November 2026), grouped by topic. CLAUDE.md is the
reference for how everything works today; this file is the "why": what went wrong, what we measured, and what to
remember next time. Numbers come from runs on the second Mac (MacBook Pro, M1, 16 GB, Ollama 0.40.16) unless they
say otherwise. The raw results are in `devtools/results/`.

## 1. "The model is too dumb" is usually something else

A friend called the AI "too dumb": slow, wrong answers, and facts the article didn't contain. Three separate causes
were behind it, and none was fixed by a smarter prompt alone.

- **The app handed it the wrong articles.** Before 2.8.0, the app's own lookup read the longest title made of the
  question's words: "Sink" for the Titanic, "Chemical symbol" for gold, "Sky blue" (the colour) for "why is the sky
  blue". A small model answers from what it's given, so a bad lookup becomes a bad answer. Fixing search moved the
  answer into what the model receives from 37 to 41 of 42 test questions.
- **The model was the smallest one.** The friend used DeepSeek-R1 1.5B, which Setup then suggested on 8 GB
  computers. It gets 28 to 30 of 43 test questions right, against 43 for Qwen 3.5 4B on the same memory.
- **Replies that never ended.** The 1.5B sometimes repeats itself forever (see section 3). One answer ran for
  69 minutes on the M1; on a slower computer it would look like the app had hung.

Lesson: when users say "dumb", check retrieval, the model choice and the speed before touching the prompt. Ask which
version and model they use.

## 2. Small models: how they fail

Every failure below was seen on real models and is now a test that replays the exact reply.

| What happened | Model | What the app does now |
|---|---|---|
| `<think>` text and reasoning shown as the answer | DeepSeek-R1 | Text is thinking until the last `</think>`; a reply that never closes it was the answer |
| A numbered plan ("I will use search_wikipedia...") instead of a call | DeepSeek 14B | Plans go to Thinking; the model is asked once or twice to make the call it described |
| Calls written as JSON inside a plan, then an "Answer:" about articles never read | DeepSeek 14B | Only the first loose call runs; everything after it is dropped |
| Silence after tool results | stock DeepSeek-R1 on newer Ollama | Its own template never opens an assistant turn after tool output, so stock DeepSeek uses tools described in the prompt ("prompted mode") |
| A reply that is only thinking | Qwen 3.5 | Asked again, at most twice |
| A reply that repeats forever | DeepSeek 1.5B | Stopped within seconds, one copy kept, a note added (section 3) |
| `"arguments": ["Japan"]` (a list) | DeepSeek 1.5B | Mapped to the tool's first parameters |
| `[[Exact Article Title]]`, `[[Exact Article Title: Mars]]`, `[[Wiki AI: search result]]` | Qwen 3.5 4B | Copied from the instructions' own example; dropped or turned into `[[Mars]]` |
| A wrong number taken from the wrong search result ("3,107 feet" for Kilimanjaro, from Drakensberg's snippet) | DeepSeek 1.5B | Not caught: the number was in what it read. Better retrieval and bigger models are the fix |
| `**"Ada Lovelace"**` instead of a link | DeepSeek 8B | Titles of articles it read are turned into links |
| Cites the same article twice in a sentence | Qwen 3.5 9B | The repeat is dropped |

Lessons:

- **Small models copy examples.** Anything shaped like an example in the prompt can come back verbatim. Keep
  placeholders out of prompts, or clean them up afterwards.
- **Never discard an answer because it didn't search** (the owner's rule). The only nudge allowed is for a reply
  that is nothing but a plan to search.
- **Qwen 3.5 makes real tool calls; the DeepSeek-R1 distills mostly don't.** Qwen 3.5 9B made 18 lookups of its own
  across 43 questions; DeepSeek 8B made 3. The app's own lookups ("Search for me first") carry DeepSeek.
- **Model choice beat everything else.** Qwen 3.5 9B and 4B both got 43 of 43; DeepSeek 8B got 41 or 42; the 1.5B
  28 to 30. Qwen 3.5 is now suggested everywhere it fits; DeepSeek stays one click away.

## 3. Ollama

- **A looping reply never stops by itself.** When the context fills, Ollama drops the oldest part and keeps going,
  up to ten times the context: the 1.5B wrote 163,840 tokens for one question. The app now caps each reply
  (`num_predict` 6,144; real answers used at most about 2,300) and checks every 400 characters whether the last 120
  characters appeared 4 times in the last 6,000. That check had no false alarms on 16,309 saved real replies.
- **Per-token work must stay cheap.** The app re-parsed the whole reply on every token. For a 160,000-token reply that
  took hours more after the model had stopped. The cap fixes it in practice.
- **Ollama's qwen3.5 tool-call parser sometimes fails with "EOF".** It happened twice in about 200 Qwen answers. The
  app asks again, then falls back to text calls.
- **Newer Ollama runs stock models with the GGUF's own template**, and the stock DeepSeek-R1 then reports "tools" but
  goes silent after tool results. Older Ollama needed a copy of the model with our own template
  (`deepseek-r1-wiki:<tag>`). Check `ollama show` and render the template before trusting either.
- **On Apple silicon the MLX runner's cache grows.** Qwen 3.5 4B went from 3.8 GB to about 12 GB held over a long
  run on the 16 GB Mac. Whether it stays inside 8 GB on an 8 GB Mac is unknown; the GGUF build
  (`qwen3.5:4b-q4_K_M`) has a fixed size if it doesn't.
- **The app overrides the model's temperature** (0.6 for all). Qwen 3.5's own recommendation for thinking mode is
  1.0 with presence penalty 1.5; untested here.
- Unload the model on quit (`keep_alive: 0`): the owner saw 10 GB still in use after closing the app.

## 4. Retrieval (search)

- **libzim's full-text ranking prefers titles that repeat the words** ("Red Planet Hotels" for "red planet"). Its
  results are a starting pool, not an answer.
- **What worked (2.8.0):** gather candidates from several queries (title matches, each keyword's own article, names
  in the question, full-text hits for pairs of keywords, and the articles linked from the best passages), then rank
  each by its best paragraph, weighting words by how rare they are, with synonyms (tallest/highest) and a bonus for
  words in one sentence. Show that paragraph as the snippet, like a web search. Answer in the first three results:
  22 to 27 of 42; anywhere in the app's lookups: 37 to 41 of 42. A search takes about 1.7 s instead of 0.4 s.
- **What didn't:** a bonus for query words standing close together (a phrase bonus) cut the result to 38 of 42 and
  was taken out. Measure every ranking idea; intuition was wrong as often as right.
- **Known misses:** "smallest country" never reaches Vatican City; "tallest mountain in Africa" reads Lesotho
  ("the highest peak in southern Africa") though Mount Kilimanjaro is second with the answer.
- **Read only the part that matters.** Reading the infobox, the introduction and the sections that mention the
  question's words cut prompts by 16 to 30% without losing answers.
- `devtools/retrieval_check.py` measures retrieval in about a minute without any model. Use it before the
  hour-long model runs.

## 5. Making answers trustworthy

- **"Find the facts first."** Asking the model to find, in its thinking, the sentence in the results that states
  each fact cut citations with no matching passage from 35% to 20% (DeepSeek 1.5B) and from 40% to 30%
  (DeepSeek 8B), with no change for Qwen 3.5 4B. It cost the 8B about 7 seconds an answer. The idea comes from
  Anthropic's long-context study (quoting the relevant passages first).
- **Remind the model of the question after the results**, in both modes. A long article pushes the question far
  back.
- **Check the answer in code, and show the check.** Each citation gets the passage it rests on (shown on hover).
  Citations with no matching passage, and numbers found in nothing the model read, are underlined with orange
  dashes. A line of links only ("Sources: [[Gold]]") has nothing to check and must not be marked; that was most of
  the first false alarms.
- **Untested ideas, most promising first:** DeepSeek's own search template (results as
  `[webpage X begin]...[webpage X end]`, citations as `[citation:X]`, which the 8B was trained on); one worked
  example of a tool call in prompted mode (small models call tools much better with examples, but they copy them);
  no system message for the old DeepSeek distills (1.5B, 7B, 14B), as DeepSeek recommends; Qwen at its own
  temperature; a 32K context.

## 6. Measuring

- **Score real models on fixed questions** (`devtools/eval.py`, 43 questions with regexes for the facts). Prompt and
  loop changes are judged by these runs, not by one good-looking answer.
- **One run is noisy.** Pass counts moved by 1 or 2 between identical runs. Look at rates over many answers (unbacked
  citations, numbers not found) rather than single passes, and run twice when it matters.
- **Check the checker.** Two "failures" were correct answers the regex missed ("122,950,000" without "million",
  "I cannot answer"). Read every failure before believing it.
- **Freeze the code under test.** Copy the tree to a scratch folder before a long run, so edits made meanwhile don't
  change what is being measured. Note in the results which commit was scored.
- **Keep the Mac awake** for long runs (`caffeinate -i`); two answers once took two hours each because the Mac slept.
- **Save the results with the machine named** (`devtools/results/`), and remove local paths before committing.
- Tests that replay real model replies (from screenshots and logs) are what keep fixed bugs fixed.

## 7. Downloading Wikipedia (Kiwix)

- `download.kiwix.org` redirects each request to a random mirror. The `.meta4` file next to every download lists the
  exact size, the SHA-256, a SHA-1 for every 4 MB piece and the mirrors.
- **Verify every piece.** The friend's "keeps getting corrupted" came from a downloader that mixed mirrors without
  checking, trusted sizes from servers, and threw away 127 GB on a checksum mismatch. Now pieces are checked as they
  arrive, bad ones refetched from another mirror, and a damaged file repaired piece by piece.
- **A Mac with its lid closed sleeps**, whatever the app does to stay awake. The app notices the clock jumped and
  waits for the network instead of failing, and Setup asks to keep the lid open.
- **Resume must never shrink the file.** A resume while offline once fell back to a simple download path that cut
  the file to its first missing piece, losing 1.3 GB of verified data. A download with a piece record now never
  falls back.
- Measured: 52.7 GB at about 6.8 to 12.5 MB/s from four US mirrors; the slow mirrors simply get fewer pieces.

## 8. Installers

- **Assume nothing is installed.** A school-managed Mac had no Python, Homebrew, Xcode tools or Ollama.
  `/usr/bin/python3` on such a Mac only opens the "install developer tools" dialog, so the launcher skips it and
  fetches a private Python with uv. No admin password anywhere.
- **Folders move, get renamed and contain spaces and apostrophes.** A moved folder's `.venv` is repaired in place
  (tested with "José's Wiki AI": 4 s, no downloads). Paths go to PowerShell through environment variables.
- **People run things from inside the zip** and from network shares; the launchers say so or `pushd` there.
- **School networks inspect HTTPS**: use the system's certificates (`truststore`, `UV_NATIVE_TLS`).
- **Updating Ollama**: quit it first, set the old app aside and put it back if the update fails.
- **Windows is the least tested part.** Most Windows changes since 2.6.0 have never run on a Windows PC.

## 9. The website (GitHub Pages)

- **A private repository can't serve Pages or downloads** on a free plan, and the GitHub API returns nothing for it.
  The site and its download links only work once the repository is public and the tags are pushed.
- **A tag's zip unzips to a folder named after the version** (`wiki-ai-2.8.1`). "Replace the old folder" update
  steps don't work with that; running the installer in the new folder does, because it replaces the shortcut.
- **Design tokens** (`docs/tokens.json` built into CSS) keep colours and sizes in one place; a test fails on any
  hard-coded colour.
- **Style the owner wants:** not like a generated landing page (no slogans, numbered cards, feature grids,
  accordions or advice paragraphs), but not bare either. A wiki-like layout (tabs, infobox, contents box, framed
  figures, grey-headed tables) with readable text: 17 px, line height 1.7, lines of at most 70 characters.
- **Previewing**: a page opened as a file in the browser pane loses its relative stylesheets; serve the folder over
  HTTP (`python -m http.server`) to check it. The pane's screenshots are too small to use as product screenshots.

## 10. Working on this project

- **The owner's style:** short, plain replies (1 to 3 sentences per point), no em dashes, honest about what was and
  wasn't tested. The same goes for the website and README.
- **Say what was tested where.** Most model fixes were tested against a mock Ollama first; say so, and run the real
  models before claiming a fix works.
- **Check facts about the project before writing them down.** CLAUDE.md said nothing older than 2.5.1 was in the
  repository; `git log` showed 2.3.1 to 2.4.3. The tags were fixed on 2026-11-30.
- **Commit only when asked; the owner pushes** from GitHub Desktop (the terminal has no GitHub credentials).
  Annotated tags travel with `git push --follow-tags`; otherwise `git push --tags`.
- **Version every couple of changes** (patch), a minor version for bigger features, and tag each one.
- **No user data in the repository**: no names, emails, home-folder paths or IP addresses, including in saved results.
- **Long runs**: run model scoring in the background and keep working; don't poll. A run of 43 questions takes 20
  minutes (Qwen 4B) to about an hour (DeepSeek 8B) on the M1.

## Open questions

- Does Qwen 3.5 4B stay inside 8 GB on a real 8 GB Mac, and how fast is it there?
- Do the Windows installer and launcher changes since 2.6.0 work on a real Windows PC?
- Has the friend's corrupted-download problem gone away with the piece-checked downloader?
- Would DeepSeek's own search template, or one worked example, improve DeepSeek's lookups and citations?
- A warning when the app's folder is inside OneDrive or iCloud Drive (not built).
