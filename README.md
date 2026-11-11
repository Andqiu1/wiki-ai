# Wiki AI 2

A desktop app for Mac and Windows. On the left you read and search an offline copy of English Wikipedia. On the right you ask DeepSeek, which looks things up with real tool calls (`search_wikipedia`, `read_article`), reads the articles it needs, and answers with links. Every answer ends with the articles it searched and the articles it read.

Everything runs on your computer. After the one-time downloads, no internet is needed.

## Start it

**Mac:** double-click `Start Wiki AI.command`.
The first time, macOS may say it can't verify the developer. Either right-click the file and choose Open, or open Terminal in this folder and run `bash "Start Wiki AI.command"`. Keep the Terminal window open while you use the app.

**Windows:** double-click `Start Wiki AI.bat`.
If Windows shows "Windows protected your PC", click More info, then Run anyway. If Python isn't installed, the script installs Python 3.12 with winget.

The first run installs the Python packages (about a minute), then the app window opens on the **Setup** screen:

1. **Ollama**: runs the AI model. If it isn't installed, click Download Ollama, install it, then click Check again.
2. **DeepSeek model**: click Download (deepseek-r1:8b, 5.2 GB). The app then switches on tool calling for it automatically (details below).
3. **English Wikipedia**: the app finds the **newest** snapshot on Kiwix and downloads it into `~/Wikipedia` (Windows: `C:\Users\<you>\Wikipedia`). You can pause and resume, it resumes after a crash or a dropped connection, and it checks the file's checksum when it finishes. Editions: maxi (with images, about 115 GB), nopic (about 49 GB), mini (about 12 GB).

When all three are ticked, click **Open Wiki AI**. Setup stays available from the Setup button, which shows a dot when a newer Wikipedia snapshot is out.

## Using it

- **Left pane:** type for title suggestions; Enter opens an exact title or searches every article. Back, Forward, Home and Random work as usual. Drag the divider to resize.
- **Right pane:** ask a question. Each tool call appears as it happens, for example `search_wikipedia(query: "Ada Lovelace Bernoulli") -> 3 results`. The answer cites articles as links (red means the article isn't in the snapshot). Below it are **Articles searched** (each query and every article it returned) and **Articles read**; bold ones were cited.
- **Include the page I'm reading** points the model at the article open on the left.

## How DeepSeek's tool calls work

Ollama's stock DeepSeek-R1 models reject tool calls because their chat template has no tool support. DeepSeek-R1-0528, which deepseek-r1:8b is distilled from, was trained with function calling. So on first use the app creates a copy, `deepseek-r1-wiki:8b`, with a chat template that describes the tools. It uses the same weights, so nothing is downloaded again. Ollama then accepts the `tools` parameter and returns structured `tool_calls`, which the app runs against the Wikipedia file.

Every question gets at least one tool call:

- If the model tries to answer without searching, the app tells it to search first.
- If it still won't, the app runs the search for it and feeds back the results. That call is marked "made by the app".
- If it searched but never opened an article, the app asks it once to read one.
- It's capped at 6 tool calls per question, then it must answer.

If your Ollama can't create the tool-enabled copy, the app falls back to describing the tools in the prompt and reading the model's tool calls itself. The status line says which mode is in use.

## Make a standalone app (optional)

- **Mac:** `bash build/build_mac.sh` creates `dist/Wiki AI.app`. Drag it to Applications.
- **Windows:** run `build\build_windows.bat` to create `dist\Wiki AI\Wiki AI.exe`.
- **Both, without a second computer:** push this folder to a GitHub repository, open Actions, choose "Build Wiki AI", then Run workflow. The Mac and Windows zips appear as downloads on the run page. Apps downloaded this way are unsigned. On a Mac, run `xattr -cr "/Applications/Wiki AI.app"` once before opening it.

## Updating from the first version (setup.sh / run.sh)

Your Wikipedia download is kept, so you don't need to download it again.

1. Quit the old app (Ctrl+C in its Terminal window).
2. Delete the old `wiki-ai` folder (wherever you unzipped it, e.g. `rm -rf ~/Downloads/wiki-ai`).
3. Unzip this version and double-click `Start Wiki AI.command`.
4. In Setup, Ollama is already ticked and Wikipedia is found in `~/Wikipedia`. (If the old download never finished, there will be a `.aria2` file next to the `.zim`; delete both and download from Setup.) Download the deepseek-r1:8b model (5.2 GB). If Kiwix has a newer Wikipedia, click "Download the update".
5. Optional cleanup:
   - `ollama rm deepseek-r1:14b` frees 9 GB. You can also keep it and pick it in the model menu; it gets tool calls the same way.
   - `brew uninstall aria2`: the new version doesn't use it.
   - After an update finishes, delete the older `.zim` in `~/Wikipedia`.

## Uninstalling the first version completely (Mac)

Run only the lines you want:

```bash
rm -rf ~/Downloads/wiki-ai          # the app folder (use wherever you unzipped it)
ollama rm deepseek-r1:14b           # the model (9 GB)
rm -rf ~/Wikipedia                  # the Wikipedia download (about 115 GB)
brew uninstall aria2                # downloader used by setup.sh
brew services stop ollama; brew uninstall ollama; rm -rf ~/.ollama   # Ollama and ALL its models
rm -f ~/Library/Logs/ollama.log
```

setup.sh may also have run `brew install python@3.12`. Leave it if you use Python 3.12 for anything else, such as class notebooks. Otherwise remove it with `brew uninstall python@3.12`. If you installed Ollama as the Mac app rather than with Homebrew, quit it from the menu bar, drag Ollama from Applications to the Trash, and run `rm -rf ~/.ollama`.

## Uninstalling this version

**Mac**

```bash
rm -rf ~/Downloads/wiki-ai "/Applications/Wiki AI.app"   # app folder and/or built app
rm -rf ~/Library/Application\ Support/WikiAI               # settings and logs
ollama rm deepseek-r1-wiki:8b deepseek-r1:8b               # the models (5.2 GB)
rm -rf ~/Wikipedia                                          # Wikipedia (optional)
```

**Windows** (PowerShell)

```powershell
Remove-Item -Recurse -Force "$HOME\Downloads\wiki-ai"     # app folder (wherever you unzipped it)
Remove-Item -Recurse -Force "$env:LOCALAPPDATA\WikiAI"     # settings and logs
ollama rm deepseek-r1-wiki:8b deepseek-r1:8b               # the models
Remove-Item -Recurse -Force "$HOME\Wikipedia"              # Wikipedia (optional)
```

To remove Ollama too, use Settings > Apps > Installed apps > Ollama > Uninstall on Windows, or drag it to the Trash on a Mac. Then delete the `.ollama` folder in your home folder.

## Updating this version later

- **Wikipedia:** open Setup and click "Check for a newer version". The app switches to the new file when the download finishes.
- **The app:** replace the folder with the new one; your settings, model and Wikipedia stay where they are.

## Where things are stored

| What | Mac | Windows |
|---|---|---|
| Wikipedia | `~/Wikipedia` (changeable in Setup) | `C:\Users\<you>\Wikipedia` |
| Settings and logs | `~/Library/Application Support/WikiAI` | `%LOCALAPPDATA%\WikiAI` |
| Models | `~/.ollama` | `C:\Users\<you>\.ollama` |

## Troubleshooting

- **Nothing happens on Windows:** check `%LOCALAPPDATA%\WikiAI\logs\wikiai.log`.
- **"Ollama is not running":** open Setup and click Start Ollama, or open the Ollama app.
- **Slow answers:** deepseek-r1:8b is the fastest DeepSeek option. A 14B model needs 16 GB of memory or more.
- **No app window opens:** run `.venv/bin/python -m wikiai --browser` (Mac) or `.venv\Scripts\python -m wikiai --browser` (Windows) to use your web browser instead.

## Files

- `wikiai/`: the app (`main.py` window, `server.py` web server, `agent.py` tool-calling loop, `ollama.py`, `kiwix.py` downloader, `zimwiki.py` Wikipedia reader, `web/index.html` interface, `deepseek_tools.gotmpl` the tool-calling chat template)
- `Start Wiki AI.command`, `Start Wiki AI.bat`: launchers
- `build/`, `.github/workflows/build.yml`: standalone app builds
