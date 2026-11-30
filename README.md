# Wiki AI

An offline English Wikipedia with a local AI next to it, as a desktop app for Mac and Windows.

- **Left:** read and search an offline copy of Wikipedia (a Kiwix ZIM file), starting from a Wikipedia-style
  Main Page.
- **Right:** ask a local AI (Qwen 3.5 or DeepSeek-R1), running on your own computer through [Ollama](https://ollama.com). It looks things
  up in that Wikipedia with tool calls, shows every search and every article it read, and cites its sources
  (point at a citation to see the passage it rests on).
  Conversations are saved in History.

After the one-time downloads (Ollama, an AI model, Wikipedia), everything works without internet.

Website: [andqiu1.github.io/wiki-ai](https://andqiu1.github.io/wiki-ai/) (about, downloads for Mac and Windows, and
previous versions; built from `docs/`).

## Install

You need a Mac (macOS 11 or newer) or a Windows 10/11 PC, internet for the setup, and free disk space for
Wikipedia: about 14 GB (introductions only), 50 GB (full text, no images) or 120 GB (with images), plus about
5 GB for the AI model. 16 GB of memory or more is best. No administrator password, Python, Homebrew or Xcode is
needed beforehand.

1. **Get this folder.** Either:
   - click the green **Code** button on GitHub, then **Download ZIP**, and unzip it, or
   - clone it: `git clone https://github.com/Andqiu1/wiki-ai.git` (or use GitHub Desktop).
2. **Run the installer.**
   - **Mac:** double-click `Install Wiki AI.command`. If macOS says it can't verify the developer, open System
     Settings > Privacy & Security, scroll down and click **Open Anyway**. Or open Terminal and run:
     `bash ~/path/to/wiki-ai/"Install Wiki AI.command"`
   - **Windows:** double-click `Install Wiki AI.bat`. If Windows shows "Windows protected your PC", click
     **More info**, then **Run anyway**.

   The installer sets up Python and its packages inside this folder (downloading a private copy of Python if the
   computer doesn't have 3.11-3.13), installs Ollama if it's missing, adds a **Wiki AI** shortcut (Mac: the
   Applications folder in your home folder, so it's in Launchpad and Spotlight; Windows: desktop and Start menu)
   and starts the app.
3. **Finish on the Setup screen** that opens: pick an AI model and download it, then pick a Wikipedia size and
   download it. Setup suggests the best model that fits your computer's memory (see "Choosing a model"). You can
   download several and switch between them next to the Ask box. The Wikipedia download takes hours for the big
   editions; you can pause it, quit, and resume later. Keep the computer plugged in and awake (a Mac keeps itself
   awake while the app is downloading, but closing a laptop lid still puts it to sleep).

Afterwards, start Wiki AI from its shortcut, or with `Start Wiki AI.command` / `Start Wiki AI.bat` in this folder
(that way a window shows the app's messages; keep it open while you use the app). If you move this folder, run
the installer again so the shortcut finds it. To update, download or `git pull` the new version into the same
folder and start it: it installs any new packages by itself.

## Choosing a model

Scores are from the app's own 43 test questions, run on a MacBook Pro (M1, 16 GB); answers on a slower computer
take longer.

| Model | Download | Memory needed | Right | Time per answer |
|---|---|---|---|---|
| Qwen 3.5 9B (suggested with 16 GB or more) | about 7 GB | 16 GB | 43 of 43 | about 50 s |
| Qwen 3.5 4B (suggested with 8 to 15 GB) | about 4 GB | 8 GB | 43 of 43 | about 30 s |
| DeepSeek-R1 8B | about 5 GB | 16 GB | 41-42 of 43 | about 75 s |
| DeepSeek-R1 1.5B | about 1 GB | 8 GB | 28-30 of 43 | about 20 s |

Setup also offers a higher-precision DeepSeek 8B and the older 14B (24 GB or more) and the older 7B. The 1.5B is
fast but often misreads the articles it is given and states facts they don't contain; on an 8 GB computer the
Qwen 3.5 4B is the better choice. Qwen isn't a DeepSeek model, but it makes real tool calls the same way.
Not yet checked on a real 8 GB computer: on Apple silicon Ollama's cache made the 4B use up to about 12 GB during
a long session on the 16 GB Mac.

## Using it

- **Reading (left):** the Main Page is laid out like Wikipedia's. Type for title suggestions; Enter opens an exact
  title or searches every article. Back, Forward, Random and Home work as usual.
- **Asking (right):** a status line shows what's happening. Every lookup appears as a card: blue cards are the
  AI's own tool calls, dashed cards are lookups the app made before the AI started ("Search for me first").
  The AI's reasoning is in the collapsible Thinking box, never in the answer.
- **Sources:** the answer cites articles as links (red: not in your snapshot). Below it are the **Articles
  searched** and **Articles read**; bold ones were cited.
- **Checking an answer:** point at a link to see the passage of the article that the sentence rests on. A link or
  number underlined with orange dashes (a link also gets a small "?") was not found in anything the AI read: it
  may come from the model's own memory, which can be wrong, so open the article and check. Small models do this
  most.
- **History:** every conversation is saved. Reopen, search, rename or delete chats; follow-ups continue a chat.
- **Include the page I'm reading** gives the AI the article open on the left ("summarize this").
- **Search for me first** (on by default) has the app search before the AI starts.

## Troubleshooting

- **Slow answers:** Qwen 3.5 thinks less than DeepSeek and answers faster. Without a separate graphics card
  (most Windows laptops) every model is slower.
- **"The model kept writing without finishing... so the app stopped it":** small models sometimes repeat
  themselves endlessly; the app stops them within seconds. Ask again, or pick a larger model in Setup.
- **Wrong or made-up facts:** look for the orange dashed marks, and try a larger model. The 1.5B gets about
  a third of the test questions wrong.
- **"The model looked things up but then didn't write an answer":** ask again; if it keeps happening, tick
  "Search for me first" or switch model in Setup.
- **"Ollama isn't running":** click Start Ollama in Setup, or open the Ollama app.
- **The Wikipedia download fails or retries:** a new snapshot takes a while to reach every mirror; Setup offers
  the previous snapshot instead. A download that lost its connection resumes where it stopped, and Setup shows
  "Repair download" for a damaged one.
- **No app window opens:** run `.venv/bin/python -m wikiai --browser` (Windows: `.venv\Scripts\python -m wikiai
  --browser`) to use your web browser instead.
- **Logs:** `~/Library/Application Support/WikiAI/logs/wikiai.log` on a Mac, `%LOCALAPPDATA%\WikiAI\logs\wikiai.log`
  on Windows.

## Uninstall

Delete this folder, the Wiki AI shortcut, and the app's data folder (`~/Library/Application Support/WikiAI` on a
Mac, `%LOCALAPPDATA%\WikiAI` on Windows). Wikipedia is in the `Wikipedia` folder in your home folder. Ollama and
its models: drag Ollama to the Trash on a Mac (Windows: Settings > Apps > Ollama > Uninstall), then delete the
`.ollama` folder in your home folder.

## Run from source (developers)

Needs Python 3.11-3.13 and Ollama.

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt        # Windows: .venv\Scripts\pip ...
.venv/bin/python -m wikiai                       # or: -m wikiai --browser
```

## Versions

Every release is tagged in this repository (`v2.6.0`, `v2.7.0`, `v2.8.0`, `v2.8.1`, ...): on GitHub open
**Tags** (or **Releases**) to download a specific version. Patch versions (2.8.1, 2.8.2) collect a couple of
fixes at a time; minor versions (2.9.0) bring bigger changes. The window title, Setup and every answer show the
version you are running.

## Releases

Users can also get one of two zips built by `release/package.py`: the **clean install** edition (downloads
Ollama's model and the newest Wikipedia) and the **keep existing downloads** edition (reuses a Wikipedia file and
DeepSeek model already on the computer). The user guide inside each zip is generated from
`release/readme_template.md`. A clone of this repository behaves like the clean install edition.

## For developers

- `CLAUDE.md`: how everything works, what was learned, the open issues and the release steps.
- `LESSONS.md`: what was learned building it, by topic, and the open questions.
- `tests/`: `python -m pytest -q tests` (no Ollama or internet needed).
- `devtools/`: end-to-end and browser checks against a mock Ollama, and tools for replaying model replies.
