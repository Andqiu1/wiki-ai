# Wiki AI

An offline English Wikipedia with a local AI next to it, as a desktop app for Mac and Windows.

- **Left:** read and search an offline copy of Wikipedia (a Kiwix ZIM file), starting from a Wikipedia-style
  Main Page.
- **Right:** ask a local AI (Qwen 3.5 or DeepSeek-R1), running on your own computer through [Ollama](https://ollama.com). It looks things
  up in that Wikipedia with tool calls, shows every search and every article it read, and cites its sources
  (point at a citation to see the passage it rests on).
  Conversations are saved in History.

After the one-time downloads (Ollama, a DeepSeek model, Wikipedia), everything works without internet.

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
   download it. On a computer with 16 GB of memory or more the suggested model is Qwen 3.5 9B (about 7 GB), which
   answered all 23 of the app's test questions correctly and fastest; DeepSeek-R1 8B (about 5 GB) got 21 of 23.
   Setup also offers a higher-precision DeepSeek 8B and the older 14B for 24 GB or more, and smaller DeepSeek models
   for computers with less memory (it suggests one). You can download several and switch between them next to the
   Ask box. The Wikipedia download takes hours for the big editions; you can pause it,
   quit, and resume later. Keep the computer plugged in and awake (a Mac keeps itself awake while the app is
   downloading, but closing a laptop lid still puts it to sleep).

Afterwards, start Wiki AI from its shortcut, or with `Start Wiki AI.command` / `Start Wiki AI.bat` in this folder
(that way a window shows the app's messages; keep it open while you use the app). If you move this folder, run
the installer again so the shortcut finds it. To update, download or `git pull` the new version into the same
folder and start it: it installs any new packages by itself.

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

## Releases

Users can also get one of two zips built by `release/package.py`: the **clean install** edition (downloads
Ollama's model and the newest Wikipedia) and the **keep existing downloads** edition (reuses a Wikipedia file and
DeepSeek model already on the computer). The user guide inside each zip is generated from
`release/readme_template.md`. A clone of this repository behaves like the clean install edition.

## For developers

- `CLAUDE.md`: how everything works, what was learned, the open issues and the release steps.
- `tests/`: `python -m pytest -q tests` (no Ollama or internet needed).
- `devtools/`: end-to-end and browser checks against a mock Ollama, and tools for replaying model replies.
