"""
Training runs of devtools/lora/run_all.sh (LoRA training of DeepSeek-R1 8B on Qwen 3.5 9B's checked answers), seen
and started from the app's Training screen. Only when the app runs from a copy of the source on a Mac: the release
zips leave devtools/ out, and the training needs Apple silicon (mlx-lm).

Everything shown comes from what the run leaves on disk: its log (work/run1.log), the questions and examples it
wrote, best.json, and the scoring results. So a run started outside the app (in Terminal) shows up too.
"""

import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

from wikiai.paths import PACKAGE_DIR

REPO = PACKAGE_DIR.parent
LORA = REPO / "devtools" / "lora"
SCRIPT = LORA / "run_all.sh"
WORK = LORA / "work"
LOG = WORK / "run1.log"
RUN = WORK / "run1"
NAME = "deepseek-r1-trained:8b"

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]")
STAGE_RE = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d)\] (.*)$")
QUESTION_RE = re.compile(r"^(\d+)/(\d+) \[")
ANSWER_RE = re.compile(r"^(\d+)/(\d+) (kept|dropped)")
STEPS_RE = re.compile(r"^(\d+) examples, (\d+) steps")
VAL_RE = re.compile(r"^\s*(?:Iter\s+)?(\d+):?\s+val(?:\s+loss)?[\s:]+([\d.]+)", re.I)
TRAIN_RE = re.compile(r"^\s*(\d+)\s+([\d.]+)\s+[▼▲=]?\s*(\d+)?")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
SETTINGS_FILE = WORK / "settings.json"

# The run's settings (run_all.sh reads them at the start of each stage, so a change applies from the next one).
SETTINGS = {
    "questions": 800,                 # questions written per round
    "styles": {"named": 2, "indirect": 1, "follow-up": 1},  # shares of each kind of question
    "data_until": "03:00",            # stop collecting answers then
    "end": "",                        # stop training by then ("": the whole pass)
    "student": True,                  # DeepSeek answers first; Qwen only for what it gets wrong
    "layers": -1,                     # -1: all 36 layers; else the last N
    "epochs": 1.0,                    # passes over the examples
    "grad_accum": 4,                  # examples averaged into one update
    "learning_rate": "auto",          # "auto": the learning-rate test's winner; else a number
    "pick": True,                     # pick the checkpoint by score (pick.py), else by validation loss
    "pick_count": 15,                 # questions each candidate checkpoint is scored on
}


LABELS = {"questions": "Questions per round (10 to 5,000)", "styles": "The kinds of question (at least one above 0)",
          "data_until": "Collect answers until", "end": "Stop training by", "student": "DeepSeek answers first",
          "layers": "Layers", "epochs": "Passes over the examples (0.1 to 5)",
          "grad_accum": "Examples per update (1 to 32)", "learning_rate": "Fixed learning rate (like 2e-5)",
          "pick": "Pick the checkpoint by score", "pick_count": "Questions each checkpoint is scored on (3 to 53)"}


def _number(v, lo, hi, kind=float):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi and (kind is float or v == int(v))


def check_settings(new):
    """The error in a settings change, or "" (only the keys given are checked)."""
    for key, v in new.items():
        if key not in SETTINGS:
            return f"Unknown setting {key}."
        ok = {
            "questions": lambda: _number(v, 10, 5000, int),
            "styles": lambda: isinstance(v, dict) and set(v) <= {"named", "indirect", "follow-up"} and
            all(_number(x, 0, 100) for x in v.values()) and sum(v.values()) > 0,
            "data_until": lambda: isinstance(v, str) and bool(TIME_RE.match(v)),
            "end": lambda: isinstance(v, str) and (v == "" or bool(TIME_RE.match(v))),
            "student": lambda: isinstance(v, bool), "pick": lambda: isinstance(v, bool),
            "layers": lambda: _number(v, -1, 36, int) and v != 0,
            "epochs": lambda: _number(v, 0.1, 5),
            "grad_accum": lambda: _number(v, 1, 32, int),
            "learning_rate": lambda: v == "auto" or _number(v, 1e-7, 1e-3),
            "pick_count": lambda: _number(v, 3, 53, int),
        }[key]()
        if not ok:
            return f"Check this setting: {LABELS[key]}."
    return ""


def load_settings():
    try:
        saved = json.loads(SETTINGS_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        saved = {}
    saved = {k: v for k, v in saved.items() if k in SETTINGS and not check_settings({k: v})}
    return {**SETTINGS, **saved}


def save_settings(new):
    """Save a change (an error message, or "")."""
    error = check_settings(new)
    if error:
        return error
    merged = {**load_settings(), **new}
    WORK.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(merged, indent=1), "utf-8")
    os.replace(tmp, SETTINGS_FILE)
    return ""


def available():
    return SCRIPT.exists() and sys.platform == "darwin"


def _pids():
    """The run's own processes: run_all.sh (and the caffeinate wrapping it)."""
    r = subprocess.run(["pgrep", "-f", "devtools/lora/run_all.sh"], capture_output=True, text=True)
    return [int(p) for p in r.stdout.split() if p.strip().isdigit() and int(p) != os.getpid()]


def _children(pid):
    r = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True)
    kids = [int(p) for p in r.stdout.split() if p.strip().isdigit()]
    return kids + [g for k in kids for g in _children(k)]


def running():
    return bool(_pids())


def start(**changes):
    """Start a run in the background (it outlives the app) with these setting changes; an error message, or None."""
    if not available():
        return "Training isn't available in this copy of Wiki AI."
    if running():
        return "A training run is already going."
    error = save_settings(changes) if changes else ""
    if error:
        return error
    st = load_settings()
    with open(LOG, "a", encoding="utf-8") as log:
        log.write(f"[{time.strftime('%Y-%m-%d %H:%M')}] started from the app: {st['questions']} questions, "
                  f"answers until {st['data_until']}" + (f", done by {st['end']}" if st["end"] else "") + "\n")
        log.flush()
        # its own session, so it isn't stopped with the app; caffeinate keeps the Mac awake while it runs
        subprocess.Popen(["caffeinate", "-i", "-s", str(SCRIPT)], cwd=REPO, stdout=log,
                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    return None


def stop():
    """Stop the run and everything it started. Finished work stays; starting again goes on from there."""
    pids = _pids()
    every = [c for p in pids for c in _children(p)]  # collected first: the script must not start its next stage
    for p in pids + every:
        try:
            os.kill(p, signal.SIGTERM)
        except OSError:
            pass
    if pids:
        with open(LOG, "a", encoding="utf-8") as log:
            log.write(f"[{time.strftime('%Y-%m-%d %H:%M')}] stopped from the app\n")
    return bool(pids)


def _lines(path):
    """A log's lines as a terminal shows them: colours removed, progress bars (\\r) reduced to their last state."""
    try:
        text = Path(path).read_text("utf-8", errors="replace")
    except OSError:
        return []
    return [ANSI_RE.sub("", line.split("\r")[-1]).rstrip() for line in text.split("\n")]


def _jsonl_ids(path):
    ids, n = set(), 0
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                n += 1
                try:
                    ids.add(json.loads(line)["meta"]["id"])
                except (ValueError, KeyError, TypeError):
                    pass
    except OSError:
        pass
    return n, ids


def _own_answers(path):
    """How many kept questions were answered by DeepSeek itself (self-distillation) rather than Qwen."""
    ids = set()
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if '"source": "self"' in line:
                    try:
                        ids.add(json.loads(line)["meta"]["id"])
                    except (ValueError, KeyError, TypeError):
                        pass
    except OSError:
        pass
    return len(ids)


def _count_lines(path):
    try:
        with open(path, "rb") as f:
            return sum(1 for _ in f)
    except OSError:
        return 0


def _json(path):
    try:
        return json.loads(Path(path).read_text("utf-8"))
    except (OSError, ValueError):
        return None


def _pick(path):
    """pick.py's result: each candidate checkpoint's step, validation loss and score."""
    p = _json(path)
    if not p:
        return None
    rows = [{"step": int(step), "val_loss": c.get("val_loss"), **{k: (c.get("summary") or {}).get(k) for k in (
        "passed", "questions", "unbacked_cites", "cites", "answers_with_unsupported_numbers", "median_secs")}}
            for step, c in (p.get("candidates") or {}).items()]
    return {"best": p.get("best"), "last": p.get("last"), "candidates": sorted(rows, key=lambda r: r["step"])}


def status():
    lines = _lines(LOG)
    # The latest run only: from its last start line
    start_at = max([i for i, l in enumerate(lines) if STAGE_RE.match(l) and STAGE_RE.match(l).group(2).startswith(
        ("start", "started from the app"))] or [0])
    lines = lines[start_at:]
    stages = [(m.group(1), m.group(2)) for m in map(STAGE_RE.match, lines) if m]
    section, by_section = "", {}
    for line in lines:
        m = STAGE_RE.match(line)
        if m:
            section = m.group(2).split(":")[0].split(" ")[0]
            continue
        by_section.setdefault(section, []).append(line)

    # Questions
    target = 0
    for _, text in stages:
        m = re.match(r"questions: (\d+), writing (\d+) more", text)
        if m:
            target = int(m.group(1)) + int(m.group(2))
    for line in by_section.get("questions", []):
        m = QUESTION_RE.match(line)
        if m:
            target = max(target, int(m.group(2)))
    questions = {"done": _count_lines(WORK / "questions.jsonl"), "target": target}

    # Qwen's answers
    examples, kept_ids = _jsonl_ids(WORK / "distill.jsonl")
    own = _own_answers(WORK / "distill.jsonl")
    answers = {"kept": len(kept_ids), "examples": examples, "own": own,
               "dropped": _count_lines(WORK / "distill.jsonl.skipped"),
               "done": 0, "of": 0, "until": None}
    for line in by_section.get("answers", []):
        m = ANSWER_RE.match(line)
        if m:
            answers["done"], answers["of"] = int(m.group(1)), int(m.group(2))
    for _, text in stages:
        m = re.search(r"data until (\d\d:\d\d)", text)
        if m:
            answers["until"] = m.group(1)

    # Training
    train = {"step": 0, "steps": 0, "examples": 0, "loss": [], "val": [], "best": _json(RUN / "best.json")}
    for line in by_section.get("training", []):
        m = STEPS_RE.match(line)
        if m:
            train["examples"], train["steps"] = int(m.group(1)), int(m.group(2))
            continue
        m = VAL_RE.match(line)
        if m:
            train["val"].append([int(m.group(1)), float(m.group(2))])
            train["step"] = max(train["step"], int(m.group(1)))
            continue
        m = TRAIN_RE.match(line)
        if m and train["steps"]:
            train["loss"].append([int(m.group(1)), float(m.group(2))])
            train["step"] = max(train["step"], int(m.group(1)))

    # Export and scoring
    created = [m.group(1) for m in (re.search(r"Created (deepseek-r1-trained\S*?)\.?(?:\s|$)", line)
                                    for line in by_section.get("export", [])) if m]
    exported = bool(created)
    m = next((re.search(r"round (\d+)", t) for _, t in stages if re.search(r"round (\d+)", t)), None)
    rnd = int(m.group(1)) if m else 1
    name = created[-1] if created else NAME if rnd == 1 else f"{NAME}-r{rnd}"
    scores = []
    for path in sorted(WORK.glob("eval-*.json")):
        report = _json(path) or {}
        for r in report.get("runs", []):
            s = r.get("summary") or {}
            scores.append({k: s.get(k) for k in ("model", "questions", "passed", "median_secs", "notices",
                                                 "answers_with_unsupported_numbers", "unbacked_cites", "cites",
                                                 "model_lookups")})

    is_running = running()
    last = stages[-1][1] if stages else ""
    stage = ("done" if last == "done" else
             "scoring" if last.startswith("scoring") else
             "export" if last.startswith("export") else
             "training" if last.startswith(("training", "learning-rate")) or (last.startswith("examples") and is_running)
             else
             "answers" if last.startswith("answers") else
             "questions" if last.startswith(("questions", "start")) else "")
    stopped = (not is_running and last != "done" and bool(stages))
    return {
        "available": True, "running": is_running, "stage": stage, "stopped": stopped,
        "started": stages[0][0] if stages else None, "stages": [{"at": a, "text": t} for a, t in stages],
        "questions": questions, "answers": answers, "training": train, "exported": exported, "model": name, "round": rnd,
        "scores": scores, "settings": load_settings(), "sweep": _json(WORK / "sweep.json"),
        "pick": _pick(RUN / "pick.json"), "log": [line for line in lines if line.strip()][-80:],
    }
