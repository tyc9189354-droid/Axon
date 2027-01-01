# ADA — Adaptive Depth Architecture

ADA is a looped-depth Mixture-of-Experts language model designed to scale test-time compute via `reasoning_effort` while keeping parameter count compact enough for single-GPU training on an NVIDIA RTX 4090 (24GB VRAM).

## Architecture Overview

`AdaCoreModel` (`ada/model.py`) follows a **Prelude → Looped Core → Coda** topology:

1. **Prelude**: Non-recurrent Transformer blocks with RMSNorm, Rotary Position Embeddings (RoPE), Grouped-Query Attention (GQA), and Top-k `SparseMoEFFN` (SwiGLU experts + load-balancing auxiliary loss). Produces the anchor state $h_{\text{anchor}}$.
2. **Looped Core**: Shared Transformer blocks executed for $K$ iterations (`reasoning_effort`, up to `max_loops`):
   - **Gated Anchor Injection**: Blends $h_{\text{anchor}}$ into each loop state to prevent representation drift across deep unrolling.
   - **Step Embedding**: Adds a learned embedding for the current loop index $t \in [0, K-1]$.
   - **Cross-Loop KV-Cache Sharing**: Blends current loop K/V projections with the previous loop's K/V cache via a learnable per-head gate.
   - **Adaptive Halting Gate**: Predicts per-token halting probabilities $p_t \in (0, 1)$, computes an ACT-style weighted Core output and differentiable `ponder_loss`, and supports early exit during inference (`adaptive_halting=True`).
   - **Latent Safety Probe**: Lightweight classification head attached to the Core latent output.
3. **Coda**: Non-recurrent output Transformer blocks followed by `RMSNorm` and the `lm_head` (weight-tied to `embed_tokens` by default).

## Hardware Presets (`ada/config.py`)

| Preset | `d_model` | Heads (`Q/KV`) | Layers (`Pre/Core/Coda`) | Experts (`top-k`) | `max_seq_len` | `max_loops` | Target |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `rtx4090` | 1024 | 16 / 4 | 2 / 4 / 2 | 8 (top-2) | 2048 | 16 | RTX 4090 24GB (`bf16`) |
| `cpu_poc` | 128 | 4 / 2 | 1 / 2 / 1 | 4 (top-2) | 256 | 8 | CPU VM verification |

## Setup

```bash
python3 -m venv ADA/.venv
ADA/.venv/bin/pip install --index-url https://download.pytorch.org/whl/cpu torch
ADA/.venv/bin/pip install -r ADA/requirements.txt
```

For CUDA on RTX 4090, install the CUDA-enabled PyTorch wheel matching your driver, then run:

```bash
bash ADA/scripts/run_rtx4090.sh
```

## CPU PoC Notes

The `cpu_poc` preset (~8.5M parameters) is sized for fast end-to-end training, unit testing, and multi-effort evaluation on CPU-only environments without GPU acceleration.
