#!/usr/bin/env bash
# Run inside the GB10 serving environment with a local, revision-pinned snapshot.
set -eu
weights=${1:?Supply the local MedGemma 2 instruction checkpoint directory}
test -f "$weights/config.json" || { echo "Missing local checkpoint config.json" >&2; exit 1; }
export HF_HUB_OFFLINE=1
exec vllm serve "$weights" --served-model-name "${MEDGEMMA_SERVED_MODEL:-google/medgemma-2-26B-A4B-it}" \
  --host "${MEDGEMMA_BIND:-127.0.0.1}" --port 8000 --dtype bfloat16 --max-num-seqs 1 \
  --max-model-len "${MEDGEMMA_CONTEXT:-16384}" --enable-auto-tool-choice \
  --tool-call-parser gemma4 --reasoning-parser gemma4 --default-chat-template-kwargs '{"enable_thinking":false}'
