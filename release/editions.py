editions = {
 "existing": dict(
  FOLDER="wiki-ai-2-keep-existing", EDITION_NAME="keep existing downloads",
  MODEL_RM="deepseek-r1-wiki:14b deepseek-r1:14b",
  EDITION_INTRO="""**This edition is for a computer that already has Wikipedia and DeepSeek**, such as one set up with the first version of Wiki AI. It reuses what's there and doesn't download Wikipedia or a model unless you click a Download button. On first start it:

- finds your Wikipedia file in `~/Wikipedia` (it also looks in Downloads, Documents and Desktop),
- uses the DeepSeek model already in Ollama (deepseek-r1:14b if you used the first version),
- uses the Ollama you already have.

For a new computer, use the clean install edition instead.""",
  START_NOTES="""If it finds your Wikipedia file and model, the app opens straight to the Main Page. If something is missing, the Setup screen shows what, and nothing downloads until you click a button there. The first question after starting takes a few extra seconds while Ollama loads the model.""",
  UPGRADE_SECTION="""## Moving over from the first version

You don't need to uninstall anything first; the two versions don't interfere.

1. Quit the old app (Ctrl+C in its Terminal window).
2. Unzip this folder anywhere and double-click `Start Wiki AI.command`.
3. Once you're happy with it, delete the old app folder and run `brew uninstall aria2` (first two lines of the list below). **Keep `~/Wikipedia` and `deepseek-r1:14b`**: this version uses them.

If the old Wikipedia download never finished, there will be a `.aria2` file next to the `.zim`. Delete both and download from Setup.

Optional: deepseek-r1:8b (5.2 GB) is faster and better at tool calls. Pick it in Setup to download it, then run `ollama rm deepseek-r1:14b` to free 9 GB."""),
 "clean": dict(
  FOLDER="wiki-ai-2-clean-install", EDITION_NAME="clean install",
  MODEL_RM="deepseek-r1-wiki:8b deepseek-r1:8b",
  EDITION_INTRO="""**This edition sets everything up from scratch**: Ollama, the DeepSeek model and the newest English Wikipedia. Use it on a computer without Wiki AI, or after removing the first version (see "Uninstalling the first version" below). To keep a Wikipedia file and DeepSeek model you already downloaded, use the keep existing downloads edition instead.""",
  START_NOTES="""Then the app window opens on the **Setup** screen:

1. **Ollama**: runs the AI model. The installer already installed it; if not, click Install Ollama.
2. **AI model**: pick one and click Download. Qwen 3.5 9B (about 7 GB) is suggested for 16 GB of memory or more (it did best in the app's tests); Setup says what each one needs and suggests a smaller DeepSeek model for less memory.
3. **English Wikipedia**: the app finds the newest snapshot on Kiwix and downloads it into `~/Wikipedia` (Windows: `C:\\Users\\<you>\\Wikipedia`).
   - You can pause and resume.
   - It picks up again after a crash or a dropped connection.
   - It checks the file's checksum when it finishes.
   - Editions: maxi (with images, about 115 GB), nopic (about 49 GB), mini (about 12 GB).

When all three are ticked, click **Open Wiki AI**. Setup stays available from the Setup button, which shows a dot when a newer Wikipedia snapshot is out.""",
  UPGRADE_SECTION="""## Coming from the first version

To keep the Wikipedia file and model you already downloaded, use the keep existing downloads edition. For a completely fresh start, remove the first version with the list below first, then start this one."""),
}
