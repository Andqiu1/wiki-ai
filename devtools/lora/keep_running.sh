#!/bin/bash
# Keeps run_all.sh going until this script is stopped:
#   - a run that ended without finishing (crash, Ollama hiccup) is started again after 5 minutes and goes on from
#     where it stopped;
#   - a finished run is archived into work/rounds/rN (its run folder, log and scores) and the next round starts:
#     more questions, a fresh training on all the answers so far, a new model deepseek-r1-trained:8b-rN;
#   - a finished run also gets its most recent checkpoint into Ollama, named like the best one plus "-last"
#     (deepseek-r1-trained:8b-last), and scored, so the two can be compared;
#   - a run stopped with the app's Stop button is left stopped until it's started again.
#
#   nohup caffeinate -i -s devtools/lora/keep_running.sh > devtools/lora/work/keep_running.log 2>&1 &
# Stop it with: pkill -f devtools/lora/keep_running.sh

set -u
cd "$(dirname "$0")/../.." || exit 1
W=devtools/lora/work
LOG=$W/run1.log
RUN_ALL=${RUN_ALL:-devtools/lora/run_all.sh}   # (overridable for testing)
POLL=${POLL:-60}; WAIT=${WAIT:-300}
OLLAMA_BASE=${OLLAMA_BASE:-deepseek-r1:8b-0528-qwen3-q8_0}
L=${L:-devtools/lora/.venv/bin/python}; A=${A:-.venv/bin/python}
EXPORT_LAST=${EXPORT_LAST:-1}
log() { echo "[$(date '+%Y-%m-%d %H:%M')] $*"; }
running() { pgrep -f "$RUN_ALL" > /dev/null; }
last_stage() { grep -E '^\[[0-9-]+ [0-9:]+\] ' "$LOG" 2>/dev/null | tail -1 | sed -E 's/^\[[^]]*\] //'; }
start() {
  log "starting run_all.sh ($1)"
  echo "[$(date '+%Y-%m-%d %H:%M')] started by keep_running.sh: $1" >> "$LOG"
  nohup caffeinate -i -s "$RUN_ALL" >> "$LOG" 2>&1 < /dev/null &
  sleep $(( POLL / 2 ))
}

log "watching"
while true; do
  if ! running; then
    stage=$(last_stage)
    case "$stage" in
      done)
        n=$(( $(ls -d "$W"/rounds/r* 2>/dev/null | wc -l) + 1 ))
        dest=$W/rounds/r$n
        best=$(grep -o "Created deepseek-r1-trained[^ ]*" "$LOG" | tail -1 | cut -d' ' -f2 | sed 's/\.$//')
        if [ "$EXPORT_LAST" = 1 ] && [ -n "$best" ]; then
          last="$best-last"
          curl -s http://127.0.0.1:11434/api/generate -d "{\"model\":\"$OLLAMA_BASE\",\"keep_alive\":0}" > /dev/null
          if ! ollama list | grep -q "^$last "; then
            log "exporting the most recent checkpoint as $last"
            $L devtools/lora/train.py export --run "$W/run1" --adapter last --name "$last" --base "$OLLAMA_BASE" >> "$LOG" 2>&1 \
              && rm -rf "$W/run1"/fused* "$W/run1"/model-*.gguf
          fi
          out="$W/eval-${last//[:\/]/_}.json"
          if ollama list | grep -q "^$last " && [ ! -f "$out" ]; then
            log "scoring $last"
            $A devtools/eval.py --model "$last" --out "$out" >> "$LOG" 2>&1
          fi
        fi
        mkdir -p "$dest"
        mv "$W/run1" "$LOG" "$dest/"
        for f in "$W"/eval-deepseek-r1-trained*.json; do [ -e "$f" ] && mv "$f" "$dest/"; done  # the untrained model's score is kept
        log "round $n finished, archived in $dest"
        start "round $((n + 1))"
        ;;
      "stopped from the app")
        ;;  # the user stopped it: wait until it's started again
      *)
        log "run_all.sh isn't running (last: ${stage:-nothing}); restarting in $((WAIT / 60)) minutes"
        sleep "$WAIT"
        running || [ "$(last_stage)" = "stopped from the app" ] || start "resume"
        ;;
    esac
  fi
  sleep "$POLL"
done
