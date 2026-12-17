"""
Train a LoRA adapter on the examples from make_passages.py and/or make_distill.py with mlx-lm (Apple silicon),
then turn the result into an Ollama model the app can use.

Runs in its own Python environment, since mlx-lm isn't one of the app's packages:

    python3 -m venv devtools/lora/.venv
    devtools/lora/.venv/bin/pip install mlx-lm

    devtools/lora/.venv/bin/python devtools/lora/train.py prepare --run devtools/lora/work/run1 \\
        --data devtools/lora/work/passages.jsonl devtools/lora/work/distill.jsonl
    devtools/lora/.venv/bin/python devtools/lora/train.py train --run devtools/lora/work/run1
    devtools/lora/.venv/bin/python devtools/lora/train.py export --run devtools/lora/work/run1

prepare: downloads the model (default: DeepSeek-R1-0528-Qwen3-8B in 4-bit, 4.6 GB, the same model as Ollama's
  deepseek-r1:8b), fixes its chat template so the thinking stays in the training examples, checks that, drops examples
  longer than --max-tokens, and splits the rest into training and validation sets by question.
train: LoRA on the 4-bit model (QLoRA), loss only on the model's reply. Prints the training and validation loss as it
  goes, saves a checkpoint at every validation in <run>/adapters, and at the end copies the one with the lowest
  validation loss to <run>/adapters-best (details in best.json), so overtraining late in a run costs nothing.
export: merges the best checkpoint (or --adapter last) into the model, puts the model's original chat template back, converts it to a GGUF file
  with llama.cpp's converter (fetched into devtools/lora/work/llama.cpp the first time, with its Python packages), and
  creates an Ollama model from it with the settings of --base. A GGUF file carries its chat template, which Ollama
  uses as it does for stock DeepSeek-R1; Ollama's own import of the merged model would use Qwen's chat format instead
  (checked with Ollama 0.40.22). The app treats the result like stock DeepSeek-R1 (prompted mode).
"""

import argparse
import hashlib
import json
import math
import random
import re
import shutil
import subprocess
import time
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

# DeepSeek-R1's template keeps only what follows </think> in every assistant message, which would train the model on
# answers without their thinking. The app never sends thinking back in earlier turns, so dropping this rule changes
# nothing else in the prompts.
STRIP_THINK_RE = re.compile(r"\{%-?\s*if\s+'</think>'\s+in\s+content\s*-?%\}\s*\{%-?\s*set\s+content\s*=\s*"
                            r"content\.split\('</think>'\)\[-1\]\s*-?%\}\s*\{%-?\s*endif\s*-?%\}")


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text("utf-8").splitlines() if line.strip()]


def write_jsonl(path, items):
    with open(path, "w", encoding="utf-8") as f:
        for item in items:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")


def run_cmd(cmd, **kw):
    print("$", " ".join(str(c) for c in cmd), flush=True)
    r = subprocess.run([str(c) for c in cmd], **kw)
    if r.returncode:
        sys.exit(f"failed with exit code {r.returncode}")
    return r


def fetch_model(name, run):
    """A local copy of the model in <run>/model (weights linked, not copied, when the model is a local folder)."""
    dest = run / "model"
    if Path(name).expanduser().is_dir():
        if dest.exists():
            return dest
        src = Path(name).expanduser().resolve()
        dest.mkdir(parents=True)
        for f in src.iterdir():
            if f.suffix == ".safetensors":
                (dest / f.name).symlink_to(f)
            elif f.is_file():
                shutil.copy2(f, dest / f.name)
        return dest
    from huggingface_hub import snapshot_download
    snapshot_download(name, local_dir=dest)
    return dest


TEMPLATE_FILES = ("chat_template.jinja", "tokenizer_config.json")


def patch_template(model_dir):
    """
    Remove the rule that drops thinking from assistant messages (for training only); True if it was there. The
    originals are kept as <file>.orig and go back into the model at export.
    """
    found = False
    for name in TEMPLATE_FILES:
        f = model_dir / name
        if not f.exists():
            continue
        orig = model_dir / (name + ".orig")
        if not orig.exists():
            orig.write_text(f.read_text("utf-8"), "utf-8")
        text = orig.read_text("utf-8")
        if name.endswith(".json"):
            data = json.loads(text)
            if not isinstance(data.get("chat_template"), str):
                continue
            data["chat_template"], n = STRIP_THINK_RE.subn("", data["chat_template"])
            new = json.dumps(data, ensure_ascii=False, indent=2)
        else:
            new, n = STRIP_THINK_RE.subn("", text)
        found |= bool(n)
        f.unlink()  # may be a link into the download cache: write a real file
        f.write_text(new, "utf-8")
    return found


def restore_template(model_dir, into):
    """Put the model's original chat template into the merged model, so the app's prompts render as with stock."""
    for name in TEMPLATE_FILES:
        orig = model_dir / (name + ".orig")
        if orig.exists():
            shutil.copyfile(orig, into / name)


def render(tok, messages, **kw):
    return tok.apply_chat_template(messages, tokenize=False, **kw)


def check_example(tok, messages):
    """The thinking survives the template, and the prompt is the start of the whole example (for the loss mask)."""
    target = messages[-1]["content"]
    thinking = target.split("</think>")[0].replace("<think>", "").strip()
    full = render(tok, messages)
    problems = []
    if thinking and thinking[:60] not in full:
        problems.append("the chat template drops the thinking from the reply")
    prompt = render(tok, messages[:-1], add_generation_prompt=True)
    if not full.startswith(prompt):
        problems.append("the prompt as rendered alone isn't the start of the whole example")
    return problems, full


def prepare(args):
    from transformers import AutoTokenizer
    run = Path(args.run).resolve()
    run.mkdir(parents=True, exist_ok=True)
    model_dir = fetch_model(args.model, run)
    patched = patch_template(model_dir)
    print("chat template: removed the rule that drops thinking" if patched else
          "chat template: no thinking rule found (fine if the check below passes)")
    tok = AutoTokenizer.from_pretrained(model_dir)

    examples = [x for path in args.data for x in read_jsonl(path)]
    if not examples:
        sys.exit("no examples")
    problems, rendered = check_example(tok, examples[0]["messages"])
    if problems:
        print(rendered[-2000:])
        sys.exit("Can't train on this model as it is: " + "; ".join(problems))
    print("check: the thinking stays in the training text, and the prompt mask lines up")

    kept, too_long, lengths = [], 0, []
    for x in examples:
        n = len(tok.apply_chat_template(x["messages"], tokenize=True, return_dict=False))
        if n > args.max_tokens:
            too_long += 1
            continue
        lengths.append(n)
        kept.append(x)
    valid, train = [], []
    for x in kept:  # by question, so no question is in both sets
        h = int(hashlib.sha1(x["meta"]["id"].encode()).hexdigest(), 16) % 1000
        (valid if h < args.valid_share * 1000 else train).append({"messages": x["messages"]})
    if not valid and len(train) > 1:
        valid.append(train.pop())
    random.Random(0).shuffle(train)
    data = run / "data"
    data.mkdir(exist_ok=True)
    write_jsonl(data / "train.jsonl", train)
    write_jsonl(data / "valid.jsonl", valid)
    sources = {}
    for x in kept:
        sources[x["meta"].get("source", "?")] = sources.get(x["meta"].get("source", "?"), 0) + 1
    info = {"model": str(model_dir), "model_name": args.model, "max_tokens": args.max_tokens, "train": len(train),
            "valid": len(valid), "dropped_too_long": too_long, "sources": sources,
            "tokens_mean": round(sum(lengths) / max(1, len(lengths))), "tokens_max": max(lengths, default=0)}
    (run / "prepare.json").write_text(json.dumps(info, indent=2), "utf-8")
    print(json.dumps(info, indent=2))


VAL_RE = re.compile(r"^\s*(?:Iter\s+)?(\d+):?\s+val(?:\s+loss)?[\s:]+([\d.]+)", re.I)
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]")


def lora_config(run, info, iters, lr, layers, rank, grad_accum, every, adapter_path):
    """
    mlx-lm's settings. Learning rate: a warm-up over the first 5% of updates, then a cosine taper to a tenth. An
    update comes every `grad_accum` examples (the steady average of several examples, instead of one example's
    noisy pull), so the schedule counts updates, not steps (a step is one example).
    """
    updates = max(1, iters // grad_accum)
    warmup = max(1, round(updates * 0.05))
    return {
        "model": info["model"], "train": True, "data": str(run / "data"), "fine_tune_type": "lora",
        "mask_prompt": True,  # learn the reply only, not the prompt
        "batch_size": 1, "grad_accumulation_steps": grad_accum, "iters": iters, "learning_rate": lr,
        "lr_schedule": {"name": "cosine_decay", "warmup": warmup, "warmup_init": lr / 20,
                        "arguments": [lr, max(1, updates - warmup), lr / 10]},
        "num_layers": layers, "max_seq_length": info["max_tokens"], "grad_checkpoint": True,
        # a checkpoint at every validation, so the best one can be kept (pick_best)
        "adapter_path": str(adapter_path), "save_every": every, "steps_per_eval": every, "steps_per_report": 10,
        "val_batches": min(50, info["valid"]) or 1,
        "lora_parameters": {"rank": rank, "dropout": 0.05, "scale": 20.0}, "seed": 0,
    }


def run_mlx(path):
    """Run mlx-lm with a config file, echoing its output; returns (exit code, {step: validation loss})."""
    cmd = [sys.executable, "-m", "mlx_lm", "lora", "-c", str(path)]
    print("$", " ".join(cmd), flush=True)
    vals = {}
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1) as proc:
        for line in proc.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            m = VAL_RE.match(ANSI_RE.sub("", line))
            if m:
                vals[int(m.group(1))] = float(m.group(2))
    return proc.returncode, vals


def learning_rate(run, value):
    """--learning-rate: a number, or "auto" for the winner of `sweep` (this run's, else work/sweep.json; else 1e-5)."""
    if value != "auto":
        return float(value)
    for sweep in (run / "sweep.json", HERE / "work" / "sweep.json"):
        if sweep.exists():
            return json.loads(sweep.read_text("utf-8"))["best"]
    return 1e-5


def train(args):
    run = Path(args.run).resolve()
    info = json.loads((run / "prepare.json").read_text("utf-8"))
    passes = math.ceil(info["train"] * args.epochs)
    iters = min(args.iters, passes) if args.iters else passes  # more than --epochs passes only overfits
    every = args.eval_every or max(25, iters // 12)
    every = max(args.grad_accum, every // args.grad_accum * args.grad_accum)  # checkpoints fall on an update
    lr = learning_rate(run, args.learning_rate)
    config = lora_config(run, info, iters, lr, args.layers, args.rank, args.grad_accum, every, run / "adapters")
    if (run / "adapters" / "adapters.safetensors").exists() and args.resume:
        config["resume_adapter_file"] = str(run / "adapters" / "adapters.safetensors")
    path = run / "lora_config.yaml"
    path.write_text(json.dumps(config, indent=2), "utf-8")  # JSON is valid YAML
    print(f"{info['train']} examples, {iters} steps (about {iters / max(1, info['train']):.1f} "
          f"passes over the data), validation and a checkpoint every {every} steps; learning rate {lr:g}, "
          f"{'all' if args.layers < 0 else args.layers} layers, {args.grad_accum} examples an update", flush=True)
    code, vals = run_mlx(path)
    (run / "val_losses.json").write_text(json.dumps(vals, indent=2), "utf-8")
    pick_best(run, vals, iters)
    if code:
        sys.exit(f"training stopped with exit code {code} (the best checkpoint so far is kept)")


def sweep(args):
    """
    Try learning rates on a short stretch of the same training (the first --steps examples, from scratch each
    time) and keep the one with the lowest validation loss at the end, for `train --learning-rate auto`. Short
    runs favour high rates a little: a higher rate has to win by 2% or more to be taken over the lowest.
    """
    run = Path(args.run).resolve()
    info = json.loads((run / "prepare.json").read_text("utf-8"))
    iters = min(args.steps, info["train"])
    results, secs = {}, []
    for lr in args.rates:
        folder = run / "sweep" / f"lr{lr:g}"
        folder.mkdir(parents=True, exist_ok=True)
        half = max(args.grad_accum, iters // 2 // args.grad_accum * args.grad_accum)
        config = lora_config(run, info, iters, lr, args.layers, args.rank, args.grad_accum, half, folder)
        config["val_batches"] = min(args.val_batches, info["valid"]) or 1
        path = folder / "lora_config.yaml"
        path.write_text(json.dumps(config, indent=2), "utf-8")
        print(f"learning rate {lr:g}: {iters} steps", flush=True)
        t0 = time.time()
        code, vals = run_mlx(path)
        secs.append((time.time() - t0) / iters)
        if code or not vals:
            print(f"learning rate {lr:g} failed (exit code {code})", flush=True)
            continue
        results[lr] = {"end": vals[max(vals)], "half": vals.get(half), "before": vals.get(1)}
        print(f"sweep: learning rate {lr:g}: validation loss {results[lr]['end']:.3f}", flush=True)
    if not results:
        sys.exit("no learning rate finished")
    best = min(results, key=lambda r: results[r]["end"])
    cautious = min(results)
    if best != cautious and results[cautious]["end"] - results[best]["end"] < 0.02 * results[cautious]["end"]:
        best = cautious  # a higher rate that wins by under 2% isn't worth its risk over a longer run
    out = Path(args.out) if args.out else run / "sweep.json"
    out.write_text(json.dumps({"best": best, "steps": iters, "sec_per_step": round(max(secs) * 1.15, 1),
                               "results": {f"{r:g}": v for r, v in results.items()}}, indent=2))
    print(f"Best learning rate: {best:g} ({out}); about {max(secs):.0f} s a step", flush=True)


def pick_best(run, vals, iters):
    """
    Copy the checkpoint with the lowest validation loss to <run>/adapters-best (export uses it). Validation at step n
    is measured just before that step's update, and the checkpoint is saved just after it: one step apart.
    """
    adapters = run / "adapters"
    saved = {int(f.name.split("_")[0]): f for f in adapters.glob("*_adapters.safetensors")}
    if (adapters / "adapters.safetensors").exists():
        saved.setdefault(iters, adapters / "adapters.safetensors")
    scored = [(loss, step) for step, loss in vals.items() if step in saved]
    if not scored:
        print("No validation losses matched a checkpoint: export will use the last adapter.")
        return
    loss, step = min(scored)
    best = run / "adapters-best"
    best.mkdir(exist_ok=True)
    shutil.copyfile(saved[step], best / "adapters.safetensors")
    shutil.copyfile(adapters / "adapter_config.json", best / "adapter_config.json")
    start = vals.get(1)
    record = {"step": step, "val_loss": loss, "val_loss_before_training": start, "val_losses": vals}
    (run / "best.json").write_text(json.dumps(record, indent=2), "utf-8")
    print(f"\nBest checkpoint: step {step}, validation loss {loss:.3f}"
          + (f" (before training: {start:.3f})" if start is not None else "") + f". Saved in {best}.")
    if start is not None and loss >= start:
        print("Warning: no checkpoint did better than the untrained model on the validation examples.")


def ollama_modelfile(base):
    """The base model's Modelfile without its FROM and LICENSE: chat template, stop words, parameters."""
    r = subprocess.run(["ollama", "show", "--modelfile", base], capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"ollama show --modelfile {base} failed: {r.stderr.strip()}\nPass --base with a DeepSeek-R1 model "
                 f"you have (ollama list).")
    out, skip = [], False
    for line in r.stdout.splitlines():
        if skip:
            skip = not line.rstrip().endswith('"""')
            continue
        if line.startswith("LICENSE"):
            skip = line.count('"""') == 1
            continue
        if line.startswith("FROM") or line.startswith("#"):
            continue
        out.append(line)
    return "\n".join(out).strip() + "\n"


LLAMA_CPP = HERE / "work" / "llama.cpp"


def converter():
    """llama.cpp's HF-to-GGUF converter, fetched and set up on first use."""
    script = LLAMA_CPP / "convert_hf_to_gguf.py"
    if not script.exists():
        run_cmd(["git", "clone", "--depth", "1", "https://github.com/ggml-org/llama.cpp", LLAMA_CPP])
    try:
        import gguf  # noqa: F401
        import torch  # noqa: F401
    except ImportError:
        run_cmd([sys.executable, "-m", "pip", "install", LLAMA_CPP / "gguf-py", "torch", "sentencepiece", "protobuf"])
    return script


def export(args):
    run = Path(args.run).resolve()
    info = json.loads((run / "prepare.json").read_text("utf-8"))
    if args.adapter.isdigit():  # one checkpoint ("468"): see `pick` in run_all.sh
        saved = run / "adapters" / f"{int(args.adapter):07d}_adapters.safetensors"
        if not saved.exists():
            sys.exit(f"No checkpoint at step {args.adapter} in {run / 'adapters'}")
        adapter = run / f"adapters-{int(args.adapter)}"
        adapter.mkdir(exist_ok=True)
        shutil.copyfile(saved, adapter / "adapters.safetensors")
        shutil.copyfile(run / "adapters" / "adapter_config.json", adapter / "adapter_config.json")
    else:
        adapter = run / ("adapters-best" if args.adapter == "best" and (run / "adapters-best").exists()
                         else "adapters")
    fused = run / f"fused-{args.adapter}"  # one folder and GGUF per choice, so --adapter last never reuses the best
    if not fused.exists():
        print(f"Merging {adapter.name}" + (f" (step {json.loads((run / 'best.json').read_text())['step']})"
                                            if adapter.name == "adapters-best" else ""), flush=True)
        run_cmd([sys.executable, "-m", "mlx_lm", "fuse", "--model", info["model"], "--adapter-path",
                 adapter, "--save-path", fused, "--dequantize"])
    restore_template(Path(info["model"]), fused)
    gguf_file = run / f"model-{args.adapter}-{args.outtype}.gguf"
    if not gguf_file.exists():
        run_cmd([sys.executable, converter(), fused, "--outfile", gguf_file, "--outtype", args.outtype])
    modelfile = run / "Modelfile"
    modelfile.write_text(f"FROM {gguf_file}\n" + ollama_modelfile(args.base), "utf-8")
    run_cmd(["ollama", "create", args.name, "-f", modelfile])
    print(f"\nCreated {args.name}. In Wiki AI, pick it in Setup or next to Ask; score it with\n"
          f"  .venv/bin/python devtools/eval.py --model {args.name}\n"
          f"Ollama keeps its own copy: {fused} and {gguf_file.name} can be deleted now.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare", help="download the model, check the template, build the data sets")
    p.add_argument("--run", required=True, help="folder for this training run")
    p.add_argument("--data", nargs="+", required=True, help="example files from make_passages.py / make_distill.py")
    p.add_argument("--model", default="mlx-community/DeepSeek-R1-0528-Qwen3-8B-4bit",
                   help="Hugging Face name or local folder of an MLX model")
    p.add_argument("--max-tokens", type=int, default=8192, help="drop longer examples (memory grows with this)")
    p.add_argument("--valid-share", type=float, default=0.1)
    p = sub.add_parser("train", help="train the LoRA adapter")
    p.add_argument("--run", required=True)
    p.add_argument("--epochs", type=float, default=1,
                   help="passes over the training examples (the first run's validation loss stopped falling at 0.6)")
    p.add_argument("--iters", type=int, help="at most this many steps (one example each)")
    p.add_argument("--learning-rate", default="auto", help='a number, or "auto": the winner of `sweep` (else 1e-5)')
    p.add_argument("--rank", type=int, default=8)
    p.add_argument("--layers", type=int, default=-1, help="how many of the last layers get an adapter (-1: all)")
    p.add_argument("--grad-accum", type=int, default=4, help="examples averaged into one update")
    p.add_argument("--resume", action="store_true", help="go on from the saved adapter")
    p.add_argument("--eval-every", type=int, help="steps between validations and checkpoints (default: 12 in all)")
    p = sub.add_parser("sweep", help="try learning rates on a short stretch of training (for --learning-rate auto)")
    p.add_argument("--run", required=True)
    p.add_argument("--rates", type=float, nargs="+", default=[1e-5, 2e-5, 5e-5])
    p.add_argument("--steps", type=int, default=160, help="examples each rate trains on")
    p.add_argument("--val-batches", type=int, default=25)
    p.add_argument("--out", help="where to write the result (default <run>/sweep.json)")
    p.add_argument("--rank", type=int, default=8)
    p.add_argument("--layers", type=int, default=-1)
    p.add_argument("--grad-accum", type=int, default=4)
    p = sub.add_parser("export", help="merge the adapter and create an Ollama model")
    p.add_argument("--run", required=True)
    p.add_argument("--name", default="deepseek-r1-trained:8b",
                   help="Ollama name; keep 'deepseek-r1' in it so the app treats it as DeepSeek-R1")
    p.add_argument("--base", default="deepseek-r1:8b", help="Ollama model whose chat template and settings to copy")
    p.add_argument("--adapter", default="best",
                   help="best (lowest validation loss, or the one run_all.sh picked by score), last (the end of "
                        "training), or a step with a saved checkpoint")
    p.add_argument("--outtype", default="q8_0", choices=("q8_0", "bf16", "f16"),
                   help="GGUF precision (q8_0: 8.7 GB for the 8B, like Ollama's deepseek-r1:8b-0528-qwen3-q8_0)")
    args = ap.parse_args()
    {"prepare": prepare, "train": train, "sweep": sweep, "export": export}[args.cmd](args)


if __name__ == "__main__":
    main()
