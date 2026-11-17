# Wiki AI

An offline English Wikipedia with a local AI next to it, as a desktop app for Mac and Windows.

- **Left:** read and search an offline copy of Wikipedia (a Kiwix ZIM file), starting from a Wikipedia-style
  Main Page.
- **Right:** ask DeepSeek-R1, running on your own computer through [Ollama](https://ollama.com). It looks things
  up in that Wikipedia with tool calls, shows every search and every article it read, and cites its sources.
  Conversations are saved in History.

After the one-time downloads (Ollama, a DeepSeek model, Wikipedia), everything works without internet.

## Run from source

Needs Python 3.11 or newer and Ollama.

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt        # Windows: .venv\Scripts\pip ...
.venv/bin/python -m wikiai                       # or: -m wikiai --browser
```

Or double-click `Start Wiki AI.command` (Mac) / `Start Wiki AI.bat` (Windows), which do the same. The Setup
screen downloads whatever is missing.

## For users

Users get one of two zips built by `release/package.py`: the **clean install** edition (downloads Ollama's model
and the newest Wikipedia) and the **keep existing downloads** edition (reuses a Wikipedia file and DeepSeek model
already on the computer). The user guide inside each zip is generated from `release/readme_template.md`.

## For developers

- `CLAUDE.md`: how everything works, what was learned, the open issues and the release steps.
- `tests/`: `python -m pytest -q tests` (no Ollama or internet needed).
- `devtools/`: end-to-end and browser checks against a mock Ollama, and tools for replaying model replies.
