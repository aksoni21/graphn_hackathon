#!/usr/bin/env bash
# Runs ON the Lightning GPU studio. Installs needle into the studio's conda env
# (Studios forbid venvs; jax[cuda12] is already present), finetunes one checkpoint
# per dataset on its *_train.jsonl, then evaluates BASE vs FINETUNED on *_test.jsonl.
#
# Usage: bash remote_finetune.sh issues tasks
# Env:   EPOCHS (default 3)
set -uo pipefail

BASE="$(pwd)"
DATA_DIR="$BASE/needle_data"
EPOCHS="${EPOCHS:-3}"
echo "RUNNING" > "$BASE/finetune.status"

PY="$(command -v python)"
PIP="$(command -v pip)"
echo "[remote] python: $($PY --version 2>&1) at $PY  |  base: $BASE"
nvidia-smi -L 2>/dev/null || true

# --- clone + install needle into the studio conda env (no venv) ---
if [ ! -d "$BASE/needle" ]; then
  git clone --depth 1 https://github.com/cactus-compute/needle.git "$BASE/needle"
fi
cd "$BASE/needle"
$PIP install -e . -q 2>&1 | tail -2

NEEDLE="$(command -v needle)"
echo "[remote] needle at: ${NEEDLE:-NOT FOUND}"
$PY -c "import jax; print('[remote] jax devices:', jax.devices())" || true

# resolve the auto-downloaded base checkpoint once (shared across datasets)
BASE_CKPT="$($PY -c 'from needle.training.finetune import _resolve_checkpoint; print(_resolve_checkpoint(None))' 2>/dev/null | tail -1)"
echo "[remote] base checkpoint: ${BASE_CKPT:-UNKNOWN}"

mkdir -p "$BASE/ckpts"
fail=0
for ds in "$@"; do
  TRAIN="$DATA_DIR/${ds}_train.jsonl"
  TEST="$DATA_DIR/${ds}_test.jsonl"
  OUT="$BASE/ckpts/${ds}"; mkdir -p "$OUT"

  echo "===== FINETUNE START: $ds  ($(wc -l < "$TRAIN") train / $(wc -l < "$TEST") test, epochs=$EPOCHS) ====="
  if "$NEEDLE" finetune "$TRAIN" --epochs "$EPOCHS" --checkpoint-dir "$OUT"; then
    echo "===== FINETUNE DONE: $ds ====="
    ls -la "$OUT" || true
  else
    echo "===== FINETUNE FAILED: $ds ====="; fail=1; continue
  fi

  FT="$(ls -t "$OUT"/needle_finetuned_*_best.pkl 2>/dev/null | head -1)"
  if [ -z "$FT" ]; then
    echo "[remote] no finetuned checkpoint found for $ds"; fail=1; continue
  fi
  echo "===== HOLDOUT EVAL: $ds  (finetuned=$FT) ====="
  if ! $PY "$BASE/eval_holdout.py" --base "$BASE_CKPT" --finetuned "$FT" \
        --data "$TEST" --label "$ds" 2>&1 | tee "$OUT/eval.txt"; then
    echo "[remote] eval failed for $ds"; fail=1
  fi
done

if [ "$fail" = "0" ]; then echo "OK" > "$BASE/finetune.status"; else echo "FAILED:$fail" > "$BASE/finetune.status"; fi
echo "[remote] ALL DONE (fail=$fail)"
