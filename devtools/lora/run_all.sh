#!/bin/bash
# Option 3 end to end, unattended (e.g. overnight): questions, Qwen's checked answers, LoRA training of
# DeepSeek-R1 8B, export to Ollama, then scoring the trained and the untrained model on the same questions.
#
#   caffeinate -i -s devtools/lora/run_all.sh            # keep the Mac plugged in, lid open
#
# Settings: devtools/lora/work/settings.json, written by the app's Training screen and read at the start of each
# stage (so a change applies from the next stage); an environment variable below overrides it, defaults otherwise.
# Environment variables:
#   END=               when training must stop to leave time for picking and scoring (HH:MM; empty: train the whole
#                      pass, however long it takes)
#   DATA_UNTIL=03:00   stop collecting Qwen's answers then, to leave the rest for training
#   QUESTIONS=800      questions to write per round (round N tops the question file up to N x 800)
#   SEC_PER_STEP=30    training seconds per example (21 measured on a MacBook Air M5, 24 GB, with 16 layers; all 36
#                      layers take longer: sweep.json's timing replaces this once the learning-rate test has run)
#   STUDENT=deepseek-r1:8b-0528-qwen3-q8_0   answers first; Qwen only for what it gets wrong ("" for Qwen only)
#   RUN=devtools/lora/work/run1
# Stages already done are skipped when it's started again (questions and answers resume where they stopped).
# keep_running.sh archives a finished round into work/rounds/rN and starts the next: more questions, all the answers
# so far, a fresh training run, and a model named deepseek-r1-trained:8b-rN (round 1: deepseek-r1-trained:8b).

set -u
cd "$(dirname "$0")/../.." || exit 1
W=devtools/lora/work
RUN=${RUN:-$W/run1}
A=.venv/bin/python
L=devtools/lora/.venv/bin/python
BASE_MODEL=${BASE_MODEL:-$W/base8b/model}          # the downloaded 4-bit DeepSeek (train.py prepare fetches it)
OLLAMA_BASE=${OLLAMA_BASE:-deepseek-r1:8b-0528-qwen3-q8_0}
setting() {  # setting KEY DEFAULT-AS-JSON: the value in work/settings.json (dicts as k=v,k=v; booleans as true/false)
  "$A" -c 'import json, sys
try:
    d = json.load(open(sys.argv[1]))
except Exception:
    d = {}
v = d.get(sys.argv[2], json.loads(sys.argv[3]))
print(",".join(f"{k}={x}" for k, x in v.items()) if isinstance(v, dict) else str(v).lower() if isinstance(v, bool) else v)' \
    "$W/settings.json" "$1" "$2"
}
QUESTIONS=${QUESTIONS:-$(setting questions 800)}
DATA_UNTIL=${DATA_UNTIL:-$(setting data_until '"03:00"')}
END=${END-$(setting end '""')}
ROUND=$(( $(ls -d "$W"/rounds/r* 2>/dev/null | wc -l) + 1 ))
if [ "$ROUND" -eq 1 ]; then NAME=${NAME:-deepseek-r1-trained:8b}; else NAME=${NAME:-deepseek-r1-trained:8b-r$ROUND}; fi
QUESTIONS=$(( QUESTIONS * ROUND ))
SEC_PER_STEP=${SEC_PER_STEP:-30}
if [ -z "${STUDENT+x}" ]; then [ "$(setting student true)" = true ] && STUDENT=$OLLAMA_BASE || STUDENT=""; fi
mkdir -p "$W" "$RUN"

at() {  # epoch seconds of the next HH:MM
  local t
  t=$(date -j -f "%Y-%m-%d %H:%M" "$(date +%Y-%m-%d) $1" +%s)
  [ "$t" -le "$(date +%s)" ] && t=$((t + 86400))
  echo "$t"
}
DATA_TS=$(at "${DATA_UNTIL:-03:00}")
END_TS=""
if [ -n "${END:-}" ]; then
  END_TS=$(at "$END")
  [ "$DATA_TS" -gt "$END_TS" ] && DATA_TS=$((END_TS - 5 * 3600))
fi
log() { echo "[$(date '+%Y-%m-%d %H:%M')] $*"; }
mins_until() { echo $(( ($1 - $(date +%s)) / 60 )); }

log "start; round $ROUND, data until $(date -r "$DATA_TS" '+%H:%M')${END_TS:+, done by $(date -r "$END_TS" '+%H:%M')}"

# 1. Questions
have=$( [ -f "$W/questions.jsonl" ] && wc -l < "$W/questions.jsonl" | tr -d ' ' || echo 0)
if [ "$have" -lt "$QUESTIONS" ]; then
  log "questions: $have, writing $((QUESTIONS - have)) more"
  $A devtools/lora/make_questions.py --count $((QUESTIONS - have)) --out "$W/questions.jsonl" \
    --styles "$(setting styles '{"named": 2, "indirect": 1, "follow-up": 1}')"
fi

# 2. Answers until DATA_UNTIL: DeepSeek's own when they pass the app's checks, else Qwen's
m=$(mins_until "$DATA_TS")
if [ "$m" -gt 5 ]; then
  log "answers: up to $m minutes"
  $A devtools/lora/make_distill.py --questions "$W/questions.jsonl" --out "$W/distill.jsonl" --minutes "$m" \
    ${STUDENT:+--student "$STUDENT"}
fi
for m in qwen3.5:9b "$OLLAMA_BASE"; do  # free their memory for training
  curl -s http://127.0.0.1:11434/api/generate -d "{\"model\":\"$m\",\"keep_alive\":0}" > /dev/null
done
[ -s "$W/distill.jsonl" ] || { log "no examples, stopping"; exit 1; }
log "examples: $($A -c "import json;x=[json.loads(l)['meta']['id'] for l in open('$W/distill.jsonl')];print(len(x),'from',len(set(x)),'questions')")"

# 3. Training: one pass (or, with END, as much of it as fits, leaving 3 hours to pick the checkpoint and score it)
if [ ! -f "$RUN/best.json" ]; then
  $L devtools/lora/train.py prepare --run "$RUN" --model "$BASE_MODEL" --data "$W/distill.jsonl" || exit 1
  n=$($L -c "import json;print(json.load(open('$RUN/prepare.json'))['train'])")
  if [ "$(setting learning_rate '"auto"')" = auto ] && [ ! -f "$W/sweep.json" ]; then  # once: the learning rate for this setup, shared by later rounds
    log "learning-rate test: 3 rates on 96 examples each"
    $L devtools/lora/train.py sweep --run "$RUN" --steps 96 --val-batches 20 --out "$W/sweep.json" \
      --layers "$(setting layers -1)" --grad-accum "$(setting grad_accum 4)" || \
      log "learning-rate test failed, training at 1e-5"
  fi
  LR=$(setting learning_rate '"auto"')
  [ -f "$W/sweep.json" ] && SEC_PER_STEP=$($L -c "import json;print(int(json.load(open('$W/sweep.json')).get('sec_per_step', $SEC_PER_STEP)))")
  EPOCHS=$(setting epochs 1)
  iters=$($A -c "import math; print(math.ceil($n * $EPOCHS))")
  if [ -n "$END_TS" ]; then
    fit=$(( ($(mins_until "$END_TS") - 180) * 60 / SEC_PER_STEP ))
    iters=$(( iters < fit ? iters : fit ))
    [ "$iters" -lt 100 ] && iters=100
  fi
  log "training: $n examples, $iters steps"
  $L devtools/lora/train.py train --run "$RUN" --iters "$iters" --epochs "$EPOCHS" --learning-rate "$LR" \
    --layers "$(setting layers -1)" --grad-accum "$(setting grad_accum 4)"
  [ -f "$RUN/best.json" ] || { log "training saved no checkpoint, stopping"; exit 1; }
fi

# 4. Export: the checkpoint whose answers score best (pick.py), and the end of training as NAME-last
if ! ollama list | grep -q "^$NAME "; then
  if [ "$(setting pick true)" = true ]; then
    log "export: picking the checkpoint by score"
    picked=0; $L devtools/lora/pick.py --run "$RUN" --name "$NAME" --base "$OLLAMA_BASE" \
      --count "$(setting pick_count 15)" && picked=1
  else
    log "export: the lowest validation loss"; picked=0
  fi
  if [ "$picked" = 0 ]; then
    [ "$(setting pick true)" = true ] && log "export: picking failed, using the lowest validation loss"
    $L devtools/lora/train.py export --run "$RUN" --name "$NAME" --base "$OLLAMA_BASE" || exit 1
  fi
  rm -rf "$RUN"/fused* "$RUN"/model-*.gguf "$RUN"/adapters-[0-9]*  # Ollama keeps its own copy
fi

# 5. Score them on the app's 43 questions
for model in "$NAME" "$NAME-last" "$OLLAMA_BASE"; do
  ollama list | grep -q "^$model " || continue
  out="$W/eval-${model//[:\/]/_}.json"
  [ -f "$out" ] && continue
  log "scoring $model"
  $A devtools/eval.py --model "$model" --out "$out"
done
log "done"
