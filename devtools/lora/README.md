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
- `train` runs QLoRA on all 36 layers (rank 8, loss on the reply only), one pass, four examples averaged into each
  update, with a warm-up over the first 5% of updates and a cosine taper to a tenth. `--learning-rate auto` (the
  default) uses the winner of `sweep`, which tries 1e-5, 2e-5 and 5e-5 on the first 96 examples (a higher rate has to
  win by 2%). It validates and saves a checkpoint 12 times over the run, and copies the one with the lowest validation
  loss to `<run>/adapters-best` (`best.json`).
- `pick.py` then chooses by score instead: the checkpoints with the two lowest validation losses and the end of
  training are exported and scored by `eval.py` on 15 questions of `retrieval_questions.json` (so the 43 scoring
  questions stay a fair test), and the winner becomes the model (`pick.json`). `export --adapter` takes `best`,
  `last` or a step.
- `export` merges the adapter, puts the original template back, converts to GGUF (q8_0, 8.7 GB) with llama.cpp's
  converter, and creates `deepseek-r1-trained:8b` in Ollama with deepseek-r1:8b's settings (`--base`). The first
  export clones github.com/ggml-org/llama.cpp into `work/` and installs its Python packages (gguf, torch) into this
  environment. A GGUF is needed: Ollama 0.40.22 imports the merged safetensors with Qwen's chat format, not DeepSeek's
  (seen in its debug log, and in the prompt's token count).

Then score it like any model:

```bash
.venv/bin/python devtools/eval.py --model deepseek-r1-trained:8b
```

## All of option 3 unattended

```bash
caffeinate -i -s devtools/lora/run_all.sh > devtools/lora/work/run1.log 2>&1
```

Questions, Qwen's answers until `DATA_UNTIL` (03:00), training for as many steps as fit before `END` (08:00, at most
2 passes, `SEC_PER_STEP` 11), export of the best checkpoint as `deepseek-r1-trained:8b`, then `eval.py` on the trained
model and on the untrained one (`OLLAMA_BASE`), results in `work/eval-*.json`. Done stages are skipped when it's
started again. Keep the Mac plugged in with the lid open.

`keep_running.sh` (also under `caffeinate`) watches it: a run that stops without finishing is started again after 5
minutes, a finished one is archived in `work/rounds/rN` and the next round starts (800 more questions, training on all
answers so far, model `deepseek-r1-trained:8b-rN`), and a run stopped with the app's Stop button stays stopped. Stop
it with `pkill -f devtools/lora/keep_running.sh`.

The app's **Training** button (next to Setup, shown only when running from source on a Mac) shows the same run: each
stage's progress, the loss chart with the best checkpoint, the scores and the log, with Start and Stop
(`wikiai/training.py`, `/api/training`). It reads only what the run writes to `work/`, so a run started in Terminal
shows up too.

## What was tested (2026-12-15, MacBook Air M5, 24 GB)

- Questions, option 2 and option 3 on 18 real questions (maxi 2026-08, qwen3.5:9b teacher).
- `prepare`, `train` and `export` end to end with a tiny model (`mlx-community/Qwen3-0.6B-4bit`): the loss fell from
  1.0 to 0.5 in 30 steps; the exported model shows `template source gguf_chat_template` in `ollama show`, the same as
  stock deepseek-r1:8b-0528-qwen3-q8_0, and answered with its thinking separated. The template fix (removed for
  training, original back at export) was checked against DeepSeek-R1-0528-Qwen3-8B's real tokenizer.
- The 8B: 12 steps on the test data trained at about 10 s a step within 24 GB, validation loss 1.58 to 0.91, and the
  best checkpoint was picked. Whether the trained model scores better: the first overnight run (2026-12-15) will tell.

## Changes after the first run (2026-12-16)

Round 1 (791 Qwen examples, 16 layers, 1e-5, 2 passes) gave a model that answered in half the time and backed its
citations far better (2 of 55 not found, against 11 of 58 for the original), passing 40 of 43 against 41. Validation
loss bottomed out 0.6 of the way through the first pass, and the student took on Qwen's short thinking (a median of
311 characters in the examples; DeepSeek writes 1,500-5,000). What changed, from the research behind each:

1. **DeepSeek answers first** (`make_distill.py --student`, on by default in `run_all.sh`): its own answers are kept
   when they pass the app's checks, Qwen answers only what it gets wrong. Self-distillation keeps the student's style
   and makes it forget less (Yang et al. 2024, "Self-Distillation Bridges Distribution Gap"; TraceForge 2026). Its
   loosely written calls are trained as the clean `<tool_call>` the app understood (`common.target`).
2. **All layers** (Thinking Machines, "LoRA Without Regret": LoRA on every layer, MLP included, beats attention-only
   or partial; more rank doesn't make up for it).
3. **One pass, warm-up and taper, four examples an update, a learning-rate test** (same source: LoRA's best rate is
   about 10x full fine-tuning's, so 1e-5 may be low).
4. **Harder questions** (`make_questions.py --styles`): a quarter describe their subject without naming it, a quarter
   are follow-ups that say "he" or "it" (two requests: Qwen won't drop the name when asked in one, but rewrites a
   question to a pronoun when asked on its own). Questions Wikipedia can't answer are left out: nothing checks that.
5. **Pick by score** (`pick.py`): validation loss measures copying, not right answers.

The Training screen in the app sets all of these (`work/settings.json`, read by `run_all.sh` at each stage).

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
