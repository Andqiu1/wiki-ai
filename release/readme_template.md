# Wiki AI {VERSION} ({EDITION_NAME})

A desktop app for Mac and Windows. On the left you read and search an offline copy of English Wikipedia, starting from a Wikipedia-style Main Page. On the right you ask DeepSeek, which looks things up with real tool calls (`search_wikipedia`, `read_article`), reads the articles it needs, and answers with links. Every answer ends with the articles it searched and read, and every conversation is saved in History.

Everything runs on your computer. After the one-time downloads, no internet is needed.

{EDITION_INTRO}

## Install it

**Mac:** double-click `Install Wiki AI.command`.
The first time, macOS may say it can't verify the developer. Open System Settings > Privacy & Security, scroll down and click Open Anyway, or open Terminal in this folder and run `bash "Install Wiki AI.command"`.

**Windows:** double-click `Install Wiki AI.bat`.
If Windows shows "Windows protected your PC", click More info, then Run anyway.

The installer needs internet and no administrator password. It:

- sets up Python and the app's packages inside this folder (if the computer has no Python 3.11-3.13, it downloads a private copy into the `.tools` folder here),
- downloads and installs Ollama, which runs the AI model (skipped if it's already installed),
- adds a **Wiki AI** shortcut (Mac: in the Applications folder in your home folder, so it shows in Launchpad and Spotlight; Windows: on the desktop and in the Start menu),
- starts Wiki AI.

After that, start Wiki AI with the shortcut, or with `Start Wiki AI.command` / `Start Wiki AI.bat` in this folder (which shows a window with the app's messages; keep it open while you use the app). If you move this folder later, run the installer again from its new place so the shortcut finds it.

{START_NOTES}

## Without internet

Wiki AI runs entirely on this computer, so once it's set up everything works with no internet connection: reading and searching Wikipedia, the Main Page, asking DeepSeek and your chat history. Wikipedia pages are never allowed to load anything from the internet, so they look and work the same offline and online.

Internet is needed only for the first start (it installs a few Python packages, and Python itself if it's missing), for downloading Ollama, the model and Wikipedia, and for checking for or downloading a newer Wikipedia. Links in articles that point to other websites open in your web browser, so those need internet too. When you're offline, Setup says so instead of checking for a newer Wikipedia, and a download that loses its connection resumes where it stopped.

Updating the app in place keeps the installed packages, so it still starts offline (see "Updating this version later"). If a new version needs newer packages while you're offline, it starts with the ones already installed and updates them the next time you start it with internet.

To set up a computer that never has internet, build the standalone app (see "Make a standalone app" below) on a computer that does, then copy it over together with the Ollama installer, the `.ollama` folder from your home folder (the model) and the Wikipedia `.zim` file.

## Using it

- **Main Page:** the left pane opens on a page laid out like Wikipedia's front page.
  - The featured article, Did you know, In the news and featured picture come from your snapshot's own Main Page. "In the news" is as of the snapshot date.
  - On this day uses today's date, from the article for that date.
  - If your file has no Main Page, these are picked from your articles instead.
  - The Home button returns to it.
- **Reading:** type for title suggestions; Enter opens an exact title or searches every article. Back, Forward and Random work as usual. Drag the divider to resize.
- **Asking:** a status line under your question shows what's happening, such as "The AI searched for "Ada Lovelace" (3 results). Thinking..." or "Writing the answer...".
  - Every lookup appears as a card, for example `search_wikipedia(query: "Ada Lovelace Bernoulli") -> 3 results`.
  - Cards labelled **The AI searched Wikipedia** or **The AI opened an article** (blue edge) are DeepSeek's own tool calls.
  - Dashed cards labelled **The app searched Wikipedia** are lookups the app made before DeepSeek started.
  - DeepSeek's reasoning goes in the collapsible Thinking box, never in the answer. So does any plan it writes about what it is going to search for.
  - The answer cites articles as links; red means the article isn't in the snapshot.
  - Below the answer: **Articles searched** (each query and every article it returned) and **Articles read**. Bold ones were cited.
- **History:** every conversation is saved automatically.
  - Click History to see your chats grouped by day, search them, reopen one with all its tool calls and sources, rename it or delete it.
  - Follow-up questions in a reopened chat continue it, and the model sees the earlier questions and answers.
  - New chat starts a fresh one.
- **Include the page I'm reading** gives the model the article open on the left, so "summarize this" or "give me the raw text of this article" work.
- **Search for me first** has the app search before the model starts. Untick it to send your question as it is; the setting is remembered.

## How searching works

Before DeepSeek starts, the app looks things up for it. These lookups show as dashed cards labelled "The app searched Wikipedia" or "The app opened an article":

- If **Include the page I'm reading** is ticked, it reads that article.
- If **Search for me first** is ticked (the default), it searches Wikipedia for the meaningful words in your question. Filler words like "search", "summarize" or "page" are dropped. It also reads any article your question names, preferring the most specific title ("History of the Internet" over "Internet").
- For a follow-up like "When was she born?" or "Who designed it?", it adds the earlier question's subject to the search, so it looks up "born ada lovelace" rather than "she born".
- Search results are ranked by how well each article's text answers your question, not just by its title, and each result shows the passage that matches best, like a web search. So "What is the chemical symbol for gold?" finds the Gold article (not "Chemical symbol"), and "Which planet is known as the Red Planet?" finds Mars. The app then reads the best result, if it really matches.
- It never reads a disambiguation page ("Capital may refer to...") for you, and it gives the AI the parts of an article that are about your question (the infobox, the introduction and the matching sections) rather than the whole thing, which makes answers quicker. The AI can still ask for any other section.

**Checking an answer:** point at a link in the answer to see the passage from the article that the sentence rests on. A link or number underlined with orange dashes (a link also gets a small "?") was not found in anything the AI read: it may come from the model's own memory, which can be wrong, so open the article and check. Small models do this most.

Search results start with the article the search names. A plain full-text search for "emu history Australia" ranks pages that repeat those words (Emu Plains, Emu War) above the Emu article itself, so the app puts the article named by the most specific word, or by a name inside the query such as "Ada Lovelace", at the top.

DeepSeek can then search and read more on its own with real tool calls (`search_wikipedia`, `read_article`), up to 6 per question. These show as "The AI searched Wikipedia" cards. Its final answer is always shown as it wrote it: the app never throws an answer away because the model didn't search.

Smaller models, deepseek-r1:14b especially, often don't make real tool calls. They write a plan ("I will use the search_wikipedia tool..."), put the calls underneath as JSON in code blocks, and then write an answer about articles they never read. The app handles that like this:

- It recognises a call written as text and runs it. The card for it looks the same, and the line under the answer says "written as text and run by the app".
- It stops the model at its first call. Later calls in the same reply named articles it had only guessed at, and anything after them was made up, so none of that is run, shown or sent back.
- The plan goes into the Thinking box, not the answer. So does a plan written above an "Answer:" heading.
- The model then gets the real results and carries on: another call, or the answer.
- A call that exactly repeats an earlier one isn't run again; the model gets the same result back with a reminder to move on.
- When an answer was written without any lookups, a note under it says DeepSeek answered from memory.

The limit of 6 keeps a model that keeps searching from looping forever and keeps the articles it reads within its memory. When it's reached, the model is asked to answer with what it found. To change it, edit `max_steps` in `settings.json` in the settings folder (see "Where things are stored"); the next question uses the new value.

How the tool calls reach DeepSeek depends on your Ollama version:

- **Older Ollama** rejects tool calls for the stock DeepSeek-R1 models, because their chat template has no tool support. The app creates a copy of your model whose template describes the tools, for example `deepseek-r1-wiki:14b`. It uses the same files, so nothing downloads, and if the copy is ever deleted the app makes it again.
- **Newer Ollama** runs the model's own chat template and accepts tool calls for the stock DeepSeek-R1 models. But DeepSeek-R1's own template never describes the tools to the model, and it hands lookup results back in a format these models answer with silence (an empty reply). So for stock DeepSeek-R1 the app keeps the whole exchange as plain text: the tools are explained in its instructions, the model writes its calls as text, and the results come back as an ordinary message that ends with a reminder of your question. The status next to the model name then reads "Ready" rather than "Ready, native tool calls".
- If Ollama refuses tool calls at question time, or any model sends back nothing at all after a lookup, the app switches that model to the plain-text way and remembers it for later questions. An empty reply is also retried, up to twice.

deepseek-r1:8b is the newer model (distilled from DeepSeek-R1-0528) and should be better at calling tools than the 14B, which rarely makes a clean tool call; with the 14B, the app's own lookups ("Search for me first") do much of the work.

Qwen 3.5 9B (`qwen3.5:9b`, the suggested model on computers with 16 GB of memory or more) isn't a DeepSeek model. Ollama passes its tool calls through directly ("Ready, native tool calls"), and in the app's own tests it answered all 43 questions correctly, looked things up by itself far more often, and was faster (about 50 seconds an answer on a 16 GB Mac, against about 70 for deepseek-r1:8b, which got 41 right).

Qwen 3.5 4B (`qwen3.5:4b`, the suggested model on computers with 8 to 15 GB) is its smaller sibling: a 4 GB download that uses about 4 GB of memory. It also answered all 43 test questions correctly, in about 30 seconds each. On an 8 GB computer it is a much better choice than deepseek-r1:1.5b, which is fast but often misreads the articles it is given and states facts they don't contain.

## What the model is told

Every request starts with a system message that explains:

- **Wiki AI itself:** the two halves of the window, that the model runs offline through Ollama with no internet, the snapshot's date and article count, and today's date.
- **Its job:** answer from Wikipedia, and look facts up before answering.
- **How to use its tools:** plan in its thinking, then reply with either a tool call or the final answer, never a description of its plan. One call at a time, and no guessing article titles before seeing search results.
- **How to search:**
  - Use 2 to 4 keywords, because an article must contain every word to match.
  - Title matches come first.
  - Retry with other words, and search each thing separately for comparisons.
- **How to read:** use exact titles, read sections of long articles, and skip past disambiguation pages.
- **How to answer:** cite articles as `[[Title]]`, don't add a sources list (the app adds one), and say so when Wikipedia doesn't cover something.
- **How to write a tool call:** only when the model's own chat template doesn't explain it (see above).

It's also told that the app may already have looked things up, and that those results appear as tool calls already made. Each question also has a short reminder appended with the model's role and how to search, because the older DeepSeek-R1 models often ignore system messages. All of this text is in `wikiai/prompts.py`; edit it to change how the model behaves.

## Checking that it works (tests)

The `tests` folder has automated tests for the question-answering loop, the Wikipedia tools, chat history, the Ollama connection and the Wikipedia download. They use a small built-in Wikipedia file and a scripted stand-in for DeepSeek, so they need neither Ollama nor the big download, and take about 15 seconds.

- **Mac:** `.venv/bin/python -m pip install pytest`, then `.venv/bin/python -m pytest tests`
- **Windows:** `.venv\Scripts\python -m pip install pytest`, then `.venv\Scripts\python -m pytest tests`

(The `.venv` folder appears after the first start.) The GitHub build runs the same tests before building the apps.

## Make a standalone app (optional)

- **Mac:** `bash build/build_mac.sh` creates `dist/Wiki AI.app`. Drag it to Applications.
- **Windows:** run `build\build_windows.bat` to create `dist\Wiki AI\Wiki AI.exe`.
- **Both, from GitHub:** push this folder to a GitHub repository, open Actions, choose "Build Wiki AI", then Run workflow. The zips appear on the run page. Downloaded apps are unsigned; on a Mac, run `xattr -cr "/Applications/Wiki AI.app"` once before opening it.

{UPGRADE_SECTION}

## Uninstalling the first version (setup.sh / run.sh) on a Mac

Run only the lines you want. Skip the Wikipedia and model lines if you're keeping them for this version.

```bash
rm -rf ~/Downloads/wiki-ai          # the old app folder (use wherever you unzipped it)
brew uninstall aria2                # downloader used by the old setup.sh
ollama rm deepseek-r1:14b           # the old model (9 GB)
rm -rf ~/Wikipedia                  # the Wikipedia download (about 115 GB)
brew services stop ollama; brew uninstall ollama; rm -rf ~/.ollama   # Ollama and ALL its models
rm -f ~/Library/Logs/ollama.log
```

The old setup.sh may also have run `brew install python@3.12`. This version uses that Python too, so keep it. If you remove Wiki AI completely and don't use Python 3.12 for anything else, you can run `brew uninstall python@3.12`.

## Uninstalling this version

**Mac**

```bash
rm -rf ~/Downloads/{FOLDER} "/Applications/Wiki AI.app"   # app folder and/or built app
rm -rf ~/Library/Application\ Support/WikiAI              # settings, logs and saved chats
ollama rm {MODEL_RM}                                       # the models
rm -rf ~/Wikipedia                                          # Wikipedia (optional)
```

**Windows** (PowerShell)

```powershell
Remove-Item -Recurse -Force "$HOME\Downloads\{FOLDER}"     # app folder (wherever you unzipped it)
Remove-Item -Recurse -Force "$env:LOCALAPPDATA\WikiAI"     # settings, logs and saved chats
ollama rm {MODEL_RM}                                       # the models
Remove-Item -Recurse -Force "$HOME\Wikipedia"              # Wikipedia (optional)
```

To remove Ollama too, use Settings > Apps > Installed apps > Ollama > Uninstall on Windows, or drag it to the Trash on a Mac. Then delete the `.ollama` folder in your home folder.

## Updating this version later

- **Wikipedia:** open Setup and click "Check for a newer version". Nothing downloads until you click "Download the update". The app switches to the new file when the download finishes; you can then delete the old `.zim`.
- **The app:** quit Wiki AI, then put the new version in place of this folder. Your settings, saved chats, model and Wikipedia are stored elsewhere and stay as they are.
  - **Mac:** move the old `{FOLDER}` folder to the Trash, double-click the new zip, and start Wiki AI from the new folder. Don't unzip next to the old folder: the Mac then makes a second folder ending in " 2" and the old one keeps running the old version. The first start reinstalls the Python packages (about a minute, needs internet).
  - **Mac, keeping the packages (works offline):** in Terminal, `unzip -o ~/Downloads/{FOLDER}.zip -d ~/Downloads` writes the new files over a folder in Downloads. Change the last part if your folder is somewhere else.
  - **Windows:** right-click the zip, choose Extract All, pick the folder that contains `{FOLDER}`, and choose to replace the files.
- **Which version am I running?** It's in the window title, at the top of Setup, and at the end of the line under every answer ("Wiki AI {VERSION}").
- **Other versions:** every version is tagged on GitHub (github.com/Andqiu1/wiki-ai, under Tags), so you can download a specific one. Patch versions (like 2.8.1) collect a couple of fixes; minor versions (like 2.9.0) bring bigger changes.

## Where things are stored

| What | Mac | Windows |
|---|---|---|
| Wikipedia | `~/Wikipedia` (changeable in Setup) | `C:\Users\<you>\Wikipedia` |
| Settings, logs, saved chats | `~/Library/Application Support/WikiAI` | `%LOCALAPPDATA%\WikiAI` |
| Models | `~/.ollama` | `C:\Users\<you>\.ollama` |

## Troubleshooting

- **The Wikipedia download fails or keeps retrying:** Kiwix sends each download to a nearby mirror, and a brand new snapshot can take a while to reach every mirror. The app now tries Kiwix's other mirrors by itself. If none of them has the file yet, Setup shows the exact error and a button to download the previous snapshot instead; you can update later with "Download the update".
- **Copying Wikipedia from another computer instead:** copy the `wikipedia_en_all_...zim` file (from `~/Wikipedia` on a Mac) into the Wikipedia folder shown in Setup, then click Use folder. A file you downloaded yourself from download.kiwix.org works the same way.
- **Nothing happens on Windows:** check `%LOCALAPPDATA%\WikiAI\logs\wikiai.log`.
- **"The model looked things up but then didn't write an answer":** DeepSeek sent back nothing, even after being asked again twice. Ask the question again; if it keeps happening, tick "Search for me first" or switch to deepseek-r1:8b in Setup.
- **"Ollama is not running":** open Setup and click Start Ollama, or open the Ollama app. If Setup says Ollama is too old and you installed it with Homebrew, run `brew upgrade ollama`.
- **Memory after closing:** while Wiki AI is open, Ollama keeps DeepSeek loaded (it shows as `llama-server`, about 10 GB for the 14B model) so answers start quickly. Closing Wiki AI frees it right away. If Wiki AI was stopped some other way, Ollama frees it 10 minutes after the last question, or run `ollama ps` to see what's loaded and `ollama stop <name>` to free it now.
- **Slow answers:** Qwen 3.5 4B and 9B write much less hidden "thinking" than DeepSeek and answer faster; deepseek-r1:8b is the fastest DeepSeek option. The 14B model needs 16 GB of memory or more.
- **"The model kept writing without finishing... so the app stopped it":** small models sometimes get stuck repeating themselves. The app now notices this and stops them (before 2.8.0 such an answer could run for an hour or more). Ask again, or pick a larger model in Setup.
- **No app window opens:** run `.venv/bin/python -m wikiai --browser` (Mac) or `.venv\Scripts\python -m wikiai --browser` (Windows) to use your web browser instead.
