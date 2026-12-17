"""
Pick a training run's checkpoint by how its answers score, not by validation loss. Validation loss measures how
closely the student copies the examples; what matters is whether the app's answers come out right.

The candidates are the checkpoints with the lowest and second-lowest validation loss and the end of training. Each is
exported to Ollama (train.py export) and scored by devtools/eval.py on the same questions, taken from
devtools/retrieval_questions.json so that the 43 scoring questions (eval_questions.json) stay a fair test of the
winner. The winner becomes --name ("best" in the app's model menu), the end of training becomes --name plus "-last",
and the other candidates are removed from Ollama. Ranking: questions passed, then fewer citations not found in what
was read, then fewer answers with numbers not found, then lower validation loss.

    devtools/lora/.venv/bin/python devtools/lora/pick.py --run devtools/lora/work/run1 \\
        --name deepseek-r1-trained:8b --base deepseek-r1:8b-0528-qwen3-q8_0

About 25 minutes a candidate (export 10, scoring 15). Writes <run>/pick.json.
"""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
APP_PYTHON = REPO / ".venv" / "bin" / "python"


def candidates(run):
    vals = {int(k): v for k, v in json.loads((run / "val_losses.json").read_text("utf-8")).items()}
    saved = sorted(int(f.name.split("_")[0]) for f in (run / "adapters").glob("*_adapters.safetensors"))
    if not saved:
        sys.exit(f"no checkpoints in {run / 'adapters'}")
    by_loss = sorted((v, s) for s, v in vals.items() if s in saved)
    out = [s for _, s in by_loss[:2]] + [saved[-1]]
    return list(dict.fromkeys(out)), vals, saved[-1]


def question_ids(path, count):
    qs = json.loads(Path(path).read_text("utf-8"))["questions"]
    return [q["id"] for q in qs if q.get("must") and not q.get("after")][:count]


def score(summary, val):
    return (summary["passed"], -summary["unbacked_cites"], -summary["answers_with_unsupported_numbers"], -val)


def run(cmd, **kw):
    print("$", " ".join(map(str, cmd)), flush=True)
    return subprocess.run([str(c) for c in cmd], **kw).returncode


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True)
    ap.add_argument("--name", required=True, help="the winner's Ollama name; the end of training gets -last")
    ap.add_argument("--base", required=True, help="Ollama model whose chat template and settings to copy")
    ap.add_argument("--questions", default=str(REPO / "devtools" / "retrieval_questions.json"))
    ap.add_argument("--count", type=int, default=15)
    ap.add_argument("--port", type=int, default=8797, help="for eval.py's copy of the app (8795 is eval.py's own)")
    args = ap.parse_args()
    run_dir = Path(args.run).resolve()
    steps, vals, last = candidates(run_dir)
    ids = ",".join(question_ids(args.questions, args.count))
    tag = args.name.split(":")[1] if ":" in args.name else "8b"
    results = {}
    for step in steps:
        cand = f"deepseek-r1-candidate:{tag}-s{step}"
        print(f"\ncandidate: step {step} (validation loss {vals.get(step, float('nan')):.3f}) as {cand}", flush=True)
        if run([sys.executable, HERE / "train.py", "export", "--run", run_dir, "--adapter", str(step),
                "--name", cand, "--base", args.base]):
            print(f"export of step {step} failed", flush=True)
            continue
        for f in list(run_dir.glob(f"fused-{step}")) + list(run_dir.glob(f"model-{step}-*.gguf")) + \
                list(run_dir.glob(f"adapters-{step}")):
            shutil.rmtree(f) if f.is_dir() else f.unlink()  # Ollama keeps its own copy
        out = run_dir / f"pick-s{step}.json"
        run([APP_PYTHON, REPO / "devtools" / "eval.py", "--model", cand, "--questions", args.questions,
             "--only", ids, "--out", out, "--port", str(args.port)])
        try:
            summary = json.loads(out.read_text("utf-8"))["runs"][-1]["summary"]
        except (OSError, ValueError, KeyError, IndexError):
            print(f"scoring of step {step} failed", flush=True)
            continue
        results[step] = {"model": cand, "val_loss": vals.get(step), "summary": summary}
        print(f"pick: step {step}: passed {summary['passed']}/{summary['questions']}, citations not found "
              f"{summary['unbacked_cites']}/{summary['cites']}, answers with numbers not found "
              f"{summary['answers_with_unsupported_numbers']}, median {summary['median_secs']:.0f} s", flush=True)
    if not results:
        sys.exit("no candidate could be scored")
    best = max(results, key=lambda s: score(results[s]["summary"], results[s]["val_loss"] or 0))
    for name in (args.name, f"{args.name}-last"):
        subprocess.run(["ollama", "rm", name], capture_output=True)
    run(["ollama", "cp", results[best]["model"], args.name])
    if last in results:
        run(["ollama", "cp", results[last]["model"], f"{args.name}-last"])
    for step, r in results.items():
        run(["ollama", "rm", r["model"]], capture_output=True)
    (run_dir / "pick.json").write_text(json.dumps({"best": best, "last": last, "questions": ids.split(","),
                                                   "candidates": results}, indent=1), "utf-8")
    print(f"\nCreated {args.name}. Picked step {best} (validation loss {results[best]['val_loss']}) by score; "
          f"{args.name}-last is the end of training (step {last}).", flush=True)


if __name__ == "__main__":
    main()
