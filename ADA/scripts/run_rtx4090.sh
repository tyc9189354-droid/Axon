#!/usr/bin/env bash
set -euo pipefail

# Launch ADA full training on a single NVIDIA RTX 4090 (24GB VRAM, bf16).
# Usage:
#   bash scripts/run_rtx4090.sh [extra args passed to ada.train]
# Example:
#   bash scripts/run_rtx4090.sh --dataset gsm8k --max-steps 2000

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ADA_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${ADA_ROOT}"

PYTHON_BIN="${ADA_ROOT}/.venv/bin/python"
if [[ ! -x "${PYTHON_BIN}" ]]; then
  PYTHON_BIN="python3"
fi

export PYTHONPATH="${ADA_ROOT}:${PYTHONPATH:-}"
export TOKENIZERS_PARALLELISM=false

exec "${PYTHON_BIN}" -m ada.train \
  --preset rtx4090 \
  --dataset "${ADA_DATASET:-gsm8k}" \
  --split train \
  --max-steps "${ADA_MAX_STEPS:-1000}" \
  --grad-accum "${ADA_GRAD_ACCUM:-8}" \
  --batch-size "${ADA_BATCH_SIZE:-2}" \
  --lr "${ADA_LR:-3e-4}" \
  --ponder-weight "${ADA_PONDER_WEIGHT:-0.01}" \
  --save-path "${ADA_SAVE_PATH:-checkpoints/ada_rtx4090.pt}" \
  --save-every "${ADA_SAVE_EVERY:-200}" \
  "$@"
