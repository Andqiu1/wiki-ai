"""The Training screen's server side (wikiai/training.py): reading a run's progress, and starting and stopping it."""

import json

import pytest

from wikiai import server, training

# A log like run_all.sh writes (colour codes and a progress bar included), stopped during training
LOG = """[2026-12-15 21:02] start; data until 03:00, done by 08:00
[2026-12-15 21:02] questions: 0, writing 3 more
1/3 [Bitter Rice] Who dubbed Silvana Mangano's voice in Bitter Rice? -> Lydia Simoneschi
2/3 [Julia Robinson] Where was Julia Robinson born? -> St. Louis, Missouri
3/3 [Palm wine] What is the alcohol content? -> 4%
[2026-12-15 21:10] answers: up to 350 minutes
1/3 kept in 10 s, 1 example, 0 calls of its own [Bitter Rice]
2/3 dropped in 5 s [Julia Robinson]: doesn't contain the answer
3/3 kept in 9 s, 2 examples, 1 call of its own [Palm wine]
[2026-12-15 21:20] examples: 3 from 2 questions
{"train": 3}
[2026-12-15 21:21] training: 3 examples, 40 steps
3 examples, 40 steps (about 13.3 passes over the data), validation and a checkpoint every 20 steps
  \x1b[1miter   train_loss     tok/s     tokens\x1b[0m
     1    \x1b[1;35mval\x1b[0m 1.576    4.74s
    10    \x1b[1;32m1.247 ▼\x1b[0m        9      1.0k
    20    val 1.112    4.12s
    20    0.931 ▼       11      2.0k
train ████      50% ·    20/40\r train █████      55% ·    22/40
"""


@pytest.fixture
def work(tmp_path, monkeypatch):
    lora = tmp_path / "devtools" / "lora"
    (lora / "work" / "run1").mkdir(parents=True)
    (lora / "run_all.sh").write_text("#!/bin/bash\n")
    monkeypatch.setattr(training, "SCRIPT", lora / "run_all.sh")
    monkeypatch.setattr(training, "WORK", lora / "work")
    monkeypatch.setattr(training, "LOG", lora / "work" / "run1.log")
    monkeypatch.setattr(training, "RUN", lora / "work" / "run1")
    monkeypatch.setattr(training, "SETTINGS_FILE", lora / "work" / "settings.json")
    monkeypatch.setattr(training, "available", lambda: True)
    monkeypatch.setattr(training, "running", lambda: False)
    monkeypatch.setattr(training, "_pids", lambda: [])
    return lora / "work"


def lines(path, items):
    path.write_text("".join(json.dumps(x) + "\n" for x in items))


def test_progress_of_a_run_stopped_while_training(work):
    (work / "run1.log").write_text(LOG)
    lines(work / "questions.jsonl", [{"id": "a"}, {"id": "b"}, {"id": "c"}])
    lines(work / "distill.jsonl", [{"meta": {"id": "a"}}, {"meta": {"id": "c"}}, {"meta": {"id": "c"}}])
    lines(work / "distill.jsonl.skipped", [{"meta": {"id": "b"}}])
    s = training.status()
    assert s["stage"] == "training" and s["stopped"] and not s["running"]
    assert s["started"] == "2026-12-15 21:02"
    assert s["questions"] == {"done": 3, "target": 3}
    a = s["answers"]
    assert (a["done"], a["of"], a["kept"], a["dropped"], a["examples"], a["until"]) == (3, 3, 2, 1, 3, "03:00")
    t = s["training"]
    assert (t["steps"], t["examples"]) == (40, 3)
    assert t["val"] == [[1, 1.576], [20, 1.112]]
    assert t["loss"] == [[10, 1.247], [20, 0.931]]
    assert t["step"] == 20 and t["best"] is None
    assert not s["exported"] and s["scores"] == []
    assert "\x1b" not in "".join(s["log"]) and s["log"][-1].strip().endswith("22/40")  # a progress bar's last state


def test_finished_run_with_best_checkpoint_and_scores(work):
    (work / "run1.log").write_text(LOG + "Best checkpoint: step 20\n[2026-12-16 06:30] export\n"
                                   "Created deepseek-r1-trained:8b. In Wiki AI, pick it\n"
                                   "[2026-12-16 06:50] scoring deepseek-r1-trained:8b\n[2026-12-16 07:50] done\n")
    (work / "run1" / "best.json").write_text(json.dumps({"step": 20, "val_loss": 1.112,
                                                         "val_loss_before_training": 1.576}))
    (work / "eval-deepseek-r1-trained_8b.json").write_text(json.dumps({"runs": [{"summary": {
        "model": "deepseek-r1-trained:8b", "questions": 43, "passed": 42, "median_secs": 61.5, "notices": 0,
        "answers_with_unsupported_numbers": 5, "unbacked_cites": 9, "cites": 70, "model_lookups": 4}}]}))
    s = training.status()
    assert s["stage"] == "done" and not s["stopped"]
    assert s["training"]["best"]["step"] == 20 and s["exported"]
    assert s["scores"][0]["passed"] == 42 and s["scores"][0]["model"] == "deepseek-r1-trained:8b"


def test_only_the_latest_run_counts(work):
    (work / "run1.log").write_text(LOG + "[2026-12-16 09:00] stopped from the app\n"
                                   "[2026-12-16 09:05] started from the app: 100 questions, answers until 03:00, done "
                                   "by 08:00\n[2026-12-16 09:05] start; data until 03:00, done by 08:00\n")
    s = training.status()
    assert s["started"] == "2026-12-16 09:05" and s["stage"] == "questions" and s["training"]["steps"] == 0


def test_nothing_run_yet(work):
    s = training.status()
    assert s["stage"] == "" and not s["stopped"] and s["log"] == [] and s["questions"]["done"] == 0


def test_start_checks_its_settings_and_runs_the_script_in_the_background(work, monkeypatch):
    started = []
    monkeypatch.setattr(training.subprocess, "Popen", lambda cmd, **kw: started.append((cmd, kw)))
    assert training.start(questions=5) and training.start(questions="800") and training.start(questions=True)
    assert training.start(data_until="3am") and training.start(end="25:00") and training.start(nonsense=1)
    assert not started and not (work / "settings.json").exists()
    assert training.start(questions=200, data_until="02:30", end="") is None
    cmd, kw = started[0]
    assert cmd == ["caffeinate", "-i", "-s", str(training.SCRIPT)] and kw["start_new_session"]
    saved = json.loads((work / "settings.json").read_text())
    assert (saved["questions"], saved["data_until"], saved["end"], saved["student"]) == (200, "02:30", "", True)
    assert "started from the app: 200 questions, answers until 02:30\n" in (work / "run1.log").read_text()
    monkeypatch.setattr(training, "running", lambda: True)
    assert "already" in training.start()


def test_settings_are_checked_and_kept(work):
    assert training.load_settings() == training.SETTINGS
    for bad in ({"layers": 0}, {"layers": 40}, {"epochs": 0}, {"grad_accum": 2.5}, {"learning_rate": "fast"},
                {"learning_rate": 1.0}, {"styles": {"named": 0}}, {"styles": {"odd": 1}}, {"pick": "yes"},
                {"pick_count": 100}, {"student": 1}):
        assert training.save_settings(bad), bad
    assert training.save_settings({"layers": 16, "learning_rate": 2e-5, "student": False,
                                   "styles": {"named": 1, "indirect": 0, "follow-up": 1}}) == ""
    st = training.load_settings()
    assert (st["layers"], st["learning_rate"], st["student"], st["epochs"]) == (16, 2e-5, False, 1.0)
    (work / "settings.json").write_text('{"layers": 99, "epochs": 2}')  # a bad value saved by hand is ignored
    assert training.load_settings()["layers"] == -1 and training.load_settings()["epochs"] == 2


def test_status_shows_own_answers_learning_rate_test_and_picked_checkpoint(work):
    (work / "run1.log").write_text(LOG)
    lines(work / "distill.jsonl", [{"meta": {"id": "a", "source": "self"}}, {"meta": {"id": "a", "source": "self"}},
                                   {"meta": {"id": "c", "source": "distill"}}])
    (work / "sweep.json").write_text(json.dumps({"best": 2e-5, "steps": 96, "results": {"1e-05": {"end": 0.5}}}))
    (work / "run1" / "pick.json").write_text(json.dumps({"best": 468, "last": 1412, "candidates": {
        "468": {"model": "x", "val_loss": 0.41, "summary": {"passed": 14, "questions": 15, "unbacked_cites": 1,
                                                            "cites": 20, "answers_with_unsupported_numbers": 0,
                                                            "median_secs": 30}},
        "1412": {"model": "y", "val_loss": 0.43, "summary": {"passed": 13, "questions": 15}}}}))
    s = training.status()
    assert s["answers"]["own"] == 1 and s["answers"]["kept"] == 2
    assert s["sweep"]["best"] == 2e-5 and s["settings"]["grad_accum"] == 4
    assert s["pick"]["best"] == 468 and [c["step"] for c in s["pick"]["candidates"]] == [468, 1412]
    assert s["pick"]["candidates"][0]["passed"] == 14


def test_stop_ends_the_script_before_its_children(work, monkeypatch):
    killed = []
    monkeypatch.setattr(training, "_pids", lambda: [100, 101])
    monkeypatch.setattr(training, "_children", lambda p: {100: [], 101: [200, 300]}[p])
    monkeypatch.setattr(training.os, "kill", lambda p, sig: killed.append(p))
    assert training.stop()
    assert killed == [100, 101, 200, 300]
    assert "stopped from the app" in (work / "run1.log").read_text()


def test_training_routes(work, monkeypatch):
    client = server.app.test_client()
    monkeypatch.setattr(training.subprocess, "Popen", lambda cmd, **kw: None)
    assert client.get("/api/training").get_json()["available"]
    assert client.post("/api/training/start", json={"questions": 3}).status_code == 400
    assert client.post("/api/training/start", json={"questions": 300}).get_json() == {"ok": True}
    assert client.post("/api/training/stop").get_json() == {"ok": True, "stopped": False}
    assert client.post("/api/training/settings", json={"layers": 0}).status_code == 400
    assert client.post("/api/training/settings", json={}).status_code == 400
    r = client.post("/api/training/settings", json={"layers": 16})
    assert r.status_code == 200 and r.get_json()["settings"]["layers"] == 16
    monkeypatch.setattr(training, "available", lambda: False)
    assert client.get("/api/training").get_json() == {"available": False}
    assert client.post("/api/training/stop").status_code == 400
