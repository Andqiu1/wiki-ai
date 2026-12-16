# Training DeepSeek-R1 8B with LoRA

Tools for teaching the model how to use Wiki AI's lookups, not new facts. Two kinds of training data:

- **Option 2, answering from passages** (`make_passages.py`): a script plays the model and walks to a known answer
  through the app's real lookups. It quotes the sentence that states the fact in its thinking, answers with a
  `[[Title]]` citation, and searches or reads further when the results don't state it. No model is needed, about
  1-3 s a question.
- **Option 3, copying Qwen 3.5 9B** (`make_distill.py`): Qwen answers each question in the app, and only answers that
  pass the app's own checks are kept (the known answer is in it, every citation has a matching passage, no number
  from nowhere). Every search, read and answer it made becomes an example. About 10-60 s a question.

Both run the question through the app's own loop (`agent.Session`) and record exactly the prompts the app sends in
prompted mode, the mode it uses for stock DeepSeek-R1. Each example is one model reply: the messages so far, then the
reply with its thinking in `<think>...</think>`. 30% of questions run with "Search for me first" off, so there are
examples of the model searching by itself.

All output goes to `devtools/lora/work/` (not committed).

## 1. Questions (app's .venv, Ollama running)

```bash
.venv/bin/python devtools/lora/make_questions.py --count 1000
```

Picks random articles, has qwen3.5:9b write a question from one paragraph, and checks it in code: the quoted sentence
is really in the paragraph, the answer is in the sentence, the question names its subject and doesn't give the answer
away. About 3-5 s a question. Articles that the scoring questions (`devtools/*.json`) are about are never used.

## 2. Training examples

```bash
.venv/bin/python devtools/lora/make_passages.py
```

```bash
.venv/bin/python devtools/lora/make_distill.py
```

Both append and skip questions already done, so they can be stopped and restarted. Dropped questions and why are in
`<out>.skipped`.

## 3. Training (its own environment, Apple silicon)

```bash
python3 -m venv devtools/lora/.venv && devtools/lora/.venv/bin/pip install mlx-lm
```

```bash
devtools/lora/.venv/bin/python devtools/lora/train.py prepare --run devtools/lora/work/run1 --data devtools/lora/work/passages.jsonl devtools/lora/work/distill.jsonl
```

```bash
devtools/lora/.venv/bin/python devtools/lora/train.py train --run devtools/lora/work/run1
```

```bash
devtools/lora/.venv/bin/python devtools/lora/train.py export --run devtools/lora/work/run1
```

- `prepare` downloads `mlx-community/DeepSeek-R1-0528-Qwen3-8B-4bit` (4.6 GB; the same model as Ollama's
  deepseek-r1:8b). DeepSeek's chat template deletes the thinking from assistant messages, so the run's copy has that
  rule removed for training (the app never sends thinking back, so prompts are otherwise the same). It then checks one
  example: the thinking survives and the loss mask lines up.
- `train` runs QLoRA (rank 8, last 16 layers, learning rate 1e-5, 2 passes, loss on the reply only).
- `export` merges the adapter, puts the original template back, converts to GGUF (q8_0, 8.7 GB) with llama.cpp's
  converter, and creates `deepseek-r1-trained:8b` in Ollama with deepseek-r1:8b's settings (`--base`). The first
  export clones github.com/ggml-org/llama.cpp into `work/` and installs its Python packages (gguf, torch) into this
  environment. A GGUF is needed: Ollama 0.40.22 imports the merged safetensors with Qwen's chat format, not DeepSeek's
  (seen in its debug log, and in the prompt's token count).

Then score it like any model:

```bash
.venv/bin/python devtools/eval.py --model deepseek-r1-trained:8b
```

## What was tested (2026-12-15, MacBook Air M5, 24 GB)

- Questions, option 2 and option 3 on 18 real questions (maxi 2026-08, qwen3.5:9b teacher).
- `prepare`, `train` and `export` end to end with a tiny model (`mlx-community/Qwen3-0.6B-4bit`): the loss fell from
  1.0 to 0.5 in 30 steps; the exported model shows `template source gguf_chat_template` in `ollama show`, the same as
  stock deepseek-r1:8b-0528-qwen3-q8_0, and answered with its thinking separated. The template fix (removed for
  training, original back at export) was checked against DeepSeek-R1-0528-Qwen3-8B's real tokenizer.
- Not yet: training the 8B (memory use at 8,192 tokens and speed are unknown), and whether the trained model scores
  better.

## Things learned

- Ollama 0.40.22 fails with "EOF" whenever Qwen 3.5 writes `<tool_call>` text, even with no tools passed. So Qwen can't
  run in prompted mode: `make_distill.py` runs it native and records each step as prompted-mode messages
  (`common.prompted_view`, built from the same lookups). It also means the app's fallback from native to prompted
  mode can't work for Qwen 3.5.
- Ollama's own import of a merged Qwen3-architecture model picks the `qwen3-coder` renderer and ignores the
  Modelfile's TEMPLATE; `RENDERER` names that don't exist are accepted at create and fail at chat.
- A teacher's question often doesn't say what it's about ("Who appoints the members of the Cabinet?" from Premier of
  Nova Scotia). The check now requires half of the title's words in the question; without it, the scripted replies
  searched for a title the question never named.
