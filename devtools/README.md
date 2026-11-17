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

With a real Ollama running (on the Mac), the app itself is the best check: `python -m wikiai --browser` and ask
questions; the line under each answer says which model, how many tool calls, how they were made and the version.
