"""
Quitting Wiki AI must have Ollama unload DeepSeek (it holds ~10 GB otherwise). Starts the app against the mock
Ollama, asks a question, quits it with SIGHUP (Terminal window closed), SIGINT (Ctrl-C) and SIGTERM, and checks
that each time Ollama got {"keep_alive": 0} for the model. Mac and Linux only. Closing the app window (Cmd-Q) runs
the same clean-up through pywebview's closing event, which needs a real window to test.

    python devtools/exit_check.py
"""
import json
import signal
import sys
import time

import requests

import common

ok = True
for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
    log = common.TMP / "exit-mock.jsonl"
    mock = common.start_mock(11700, log=log, MOCK_MODELS="deepseek-r1:14b")
    app, base, _ = common.start_app(8771, 11700, edition="existing")
    try:
        requests.post(base + "/api/ask", json={"question": "Who was Ada Lovelace?", "auto": False}, timeout=60).content
        app.send_signal(sig)
        try:
            app.wait(10)
            exited = True
        except Exception:
            exited = False
        time.sleep(0.3)
        unloads = [json.loads(line)["body"] for line in log.read_text().splitlines() if '"generate"' in line]
        good = exited and any(u.get("keep_alive") == 0 for u in unloads)
        ok &= good
        print(f"{'OK  ' if good else 'FAIL'} {sig.name}: app {'exited' if exited else 'still running'}; "
              f"unload requests: {[u.get('model') for u in unloads if u.get('keep_alive') == 0] or 'none'}")
    finally:
        common.stop(app, mock)
sys.exit(0 if ok else 1)
