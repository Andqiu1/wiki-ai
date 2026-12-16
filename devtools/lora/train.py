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
  goes; the adapter is saved every 100 steps in <run>/adapters.
export: merges the adapter into the model, puts the model's original chat template back, converts it to a GGUF file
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


def train(args):
    run = Path(args.run).resolve()
    info = json.loads((run / "prepare.json").read_text("utf-8"))
    iters = args.iters or math.ceil(info["train"] * args.epochs / args.batch_size)
    config = {
        "model": info["model"], "train": True, "data": str(run / "data"), "fine_tune_type": "lora",
        "mask_prompt": True,  # learn the reply only, not the prompt
        "batch_size": args.batch_size, "iters": iters, "learning_rate": args.learning_rate,
        "num_layers": args.layers, "max_seq_length": info["max_tokens"], "grad_checkpoint": True,
        "adapter_path": str(run / "adapters"), "save_every": 100, "steps_per_report": 10,
        "steps_per_eval": max(50, iters // 10), "val_batches": min(25, info["valid"]) or 1,
        "lora_parameters": {"rank": args.rank, "dropout": 0.05, "scale": 20.0}, "seed": 0,
    }
    if (run / "adapters" / "adapters.safetensors").exists() and args.resume:
        config["resume_adapter_file"] = str(run / "adapters" / "adapters.safetensors")
    path = run / "lora_config.yaml"
    path.write_text(json.dumps(config, indent=2), "utf-8")  # JSON is valid YAML
    print(f"{info['train']} examples, {iters} steps (about {iters * args.batch_size / max(1, info['train']):.1f} "
          f"passes over the data)")
    run_cmd([sys.executable, "-m", "mlx_lm", "lora", "-c", path])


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
    fused = run / "fused"
    if not fused.exists():
        run_cmd([sys.executable, "-m", "mlx_lm", "fuse", "--model", info["model"], "--adapter-path",
                 run / "adapters", "--save-path", fused, "--dequantize"])
    restore_template(Path(info["model"]), fused)
    gguf_file = run / f"model-{args.outtype}.gguf"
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
    p.add_argument("--epochs", type=float, default=2, help="passes over the training examples")
    p.add_argument("--iters", type=int, help="steps (instead of --epochs)")
    p.add_argument("--batch-size", type=int, default=1)
    p.add_argument("--learning-rate", type=float, default=1e-5)
    p.add_argument("--rank", type=int, default=8)
    p.add_argument("--layers", type=int, default=16, help="how many of the last layers get an adapter")
    p.add_argument("--resume", action="store_true", help="go on from the saved adapter")
    p = sub.add_parser("export", help="merge the adapter and create an Ollama model")
    p.add_argument("--run", required=True)
    p.add_argument("--name", default="deepseek-r1-trained:8b",
                   help="Ollama name; keep 'deepseek-r1' in it so the app treats it as DeepSeek-R1")
    p.add_argument("--base", default="deepseek-r1:8b", help="Ollama model whose chat template and settings to copy")
    p.add_argument("--outtype", default="q8_0", choices=("q8_0", "bf16", "f16"),
                   help="GGUF precision (q8_0: 8.7 GB for the 8B, like Ollama's deepseek-r1:8b-0528-qwen3-q8_0)")
    args = ap.parse_args()
    {"prepare": prepare, "train": train, "export": export}[args.cmd](args)


if __name__ == "__main__":
    main()
