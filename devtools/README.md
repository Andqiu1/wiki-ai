# Developer tools

Checks and helpers beyond the pytest suite in `tests/`. None of them need a real model, real Ollama or internet:
they use `devtools/mock_ollama.py` and the small test Wikipedia built by `tests/make_zim.py`. Run them from the
repository root with the same Python as the app (needs the packages in requirements.txt). Temporary files go to
`$WIKIAI_DEV_TMP` (default: `<system temp>/wikiai-dev`).

| Tool | What it does |
|---|---|
| `e2e_check.py [APP_FOLDER]` | The real app server and Ollama client against the mock, in the five Ollama setups seen so far. Pass an unzipped edition from `dist-release/` to check a release. |
| `ui_checks.py [names]` | The app's window in a real browser (Playwright): `smoke`, `links`, `plan`, `render`, `download`, `offline`. Needs `pip install playwright` and `python -m playwright install chromium` (or `CHROME_PATH`). Screenshots in `$WIKIAI_SHOTS`. |
| `replay.py REPLY.txt` | Feeds a model reply (pasted from a screenshot) through the real question loop and prints the tool calls, the Thinking box and the answer. `samples/` has deepseek-r1:14b's reply from the emu screenshot (2.5.0). |
| `exit_check.py` | Quitting with SIGHUP / SIGINT / SIGTERM must make Ollama unload the model. Mac and Linux. |
| `dump_requests.py OUT` | Saves the exact /api/chat requests the loop sends in four situations, for the template tools. |
| `render_with_template.py T.jinja REQ.json` | Renders a saved request through a model's own Jinja chat template (what newer Ollama does). |
| `ollama-harness/` | Go programs that run `wikiai/deepseek_tools.gotmpl` through Ollama's own template and parser code. See its README. |
| `offline.sh CMD...` | Runs a command with no network at all (Linux only, uses `unshare -n`). |
| `mock_ollama.py [PORT]` | The fake Ollama. Its docstring lists the environment switches and the trigger words (EMUPLAN, PLANJSON, ...). |
| `common.py` | Shared helpers: start the mock and the app, build the test Wikipedia, find a browser. |

Typical full check before a release:

```bash
python -m pytest -q tests
python devtools/e2e_check.py
python devtools/ui_checks.py
python devtools/exit_check.py
python release/package.py
python devtools/e2e_check.py dist-release/wiki-ai-2-keep-existing
```

## Scoring real models: `eval.py`

The one tool here that needs the real thing (Ollama with the models, and a Wikipedia in `~/Wikipedia`):

```bash
python devtools/eval.py --model deepseek-r1:8b --model qwen3.5:9b
python devtools/eval.py --model qwen3.5:9b --only emu,africa
```

It starts the app with its own settings folder, asks every question in `eval_questions.json` (facts the answer must
contain, articles it should link, follow-ups, questions the model has to look up itself, one that can't be
answered), and prints PASS/FAIL per question with the time, the model's own lookups and the tokens read and written
(from Ollama's timings, also in the app's log after every answer), then a summary per model. Everything, answers
included, is saved as JSON. About 20 questions take 30-40 minutes per model on a 16 GB Mac. Run it before and after
any change to prompts, lookups or the question loop, and when choosing the default model.

`retrieval_check.py` asks no model: it runs only the app's own lookups for every question in
`eval_questions.json` against the real Wikipedia and says whether the answer's facts are in what the model would be
given (anywhere, and in the first three search results). It takes about a minute, so use it while working on
searching; `--show ID` prints everything the model would get for one question.

With a real Ollama running (on the Mac), the app itself is the best check: `python -m wikiai --browser` and ask
questions; the line under each answer says which model, how many tool calls, how they were made and the version.

## Training the model: `lora/`

Data and scripts for LoRA training of DeepSeek-R1 8B on how to use the app's lookups (answering from passages, and
copying Qwen 3.5 9B's checked answers), with mlx-lm on Apple silicon. See `lora/README.md`.

## Results

`results/` keeps the scoring runs (`eval.py`, `retrieval_check.py`) and test logs, all from the second Mac
(MacBook Pro M1, 16 GB). Its README lists each run and how to add one.
