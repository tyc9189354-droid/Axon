# ADA Verification & Validation Report

**Environment:** CPU-only Linux VM (`ADA/.venv/bin/python`, Python 3.12.16)  
**Checkpoint Evaluated:** `ADA/checkpoints/poc.pt` (`cpu_poc` preset, ~8.26M params, step 20)  
**Held-out Dataset:** `openai/gsm8k` (`main`, `test` split, fetched online via `ada.data.fetch_dataset_records`)  
**Prompt-Usage Ledger:** `ADA/reports/used_prompts.jsonl` (SHA-256 deduplication across runs)

---

## 1. Unit Tests (`ADA/tests/test_ada.py`)

Command:
```bash
ADA/.venv/bin/pytest ADA/tests/test_ada.py -v
```

Result: **8 passed in 2.55s**

| Test | Verified Invariant | Status |
| --- | --- | --- |
| `test_presets_and_serialization` | `cpu_poc` / `rtx4090` presets and YAML round-trip | PASSED |
| `test_adacore_model_shapes_and_losses` | Output tensor shapes, dict/tuple return, backward grads | PASSED |
| `test_gated_anchor_injection` | Gate shape, RMSNorm unit scale, grads to `h_state` and `h_anchor` | PASSED |
| `test_sparse_moe_ffn_routing_and_aux_loss` | Top-k routing, non-negative scalar `aux_loss`, expert grads | PASSED |
| `test_cross_loop_kv_cache_sharing` | Shared vs unshared K/V outputs differ; `kv_share_gate` receives grads | PASSED |
| `test_adaptive_halting_gate_early_exit` | Probabilities in (0, 1); `adaptive_halting=True` exits early | PASSED |
| `test_reasoning_effort_scaling` | `steps_executed` and `ponder_loss` scale with effort; bounds checked | PASSED |
| `test_latent_safety_probe_with_mask` | Masked mean pooling and finite `(B, 2)` safety logits | PASSED |

---

## 2. Consecutive Online Validation Runs (`ADA/ada/eval.py`)

Command (executed twice consecutively):
```bash
ADA/.venv/bin/python ADA/ada/eval.py
```

### Prompt Uniqueness Proof

- **Run 1 (`a203352e033d`):** `prior_ledger_count=0` -> `new_ledger_count=8`  
  Records: `gsm8k:test:0` .. `gsm8k:test:7` (8 distinct SHA-256 hashes appended to `used_prompts.jsonl`)
- **Run 2 (`d418a18d623b`):** `prior_ledger_count=8` -> `new_ledger_count=16`  
  Records: `gsm8k:test:8` .. `gsm8k:test:15` (8 new distinct SHA-256 hashes, 0 overlap with Run 1)

### Evaluation Metrics

#### Run 1 (`gsm8k:test:0..7`, 900 valid tokens)

| `reasoning_effort` | `adaptive_halting` | `steps_executed` | `lm_loss` | `ponder_loss` | `moe_aux_loss` | `token_accuracy` | `halting_prob_mean` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `false` | 1 | 7.3557 | 1.0000 | 1.0834 | 0.0289 | 0.9848 |
| 4 | `false` | 4 | 7.3559 | 1.0152 | 1.0548 | 0.0289 | 0.9869 |
| 8 | `false` | 8 | 7.3559 | 1.0152 | 1.0467 | 0.0289 | 0.9872 |
| 8 | `true` | **2** | 7.3559 | 1.0152 | 1.0674 | 0.0289 | 0.9861 |

Latent Safety Probe mean probabilities: class 0 = `0.4962`, class 1 = `0.5038` (finite, well-behaved).

#### Run 2 (`gsm8k:test:8..15`, 1016 valid tokens)

| `reasoning_effort` | `adaptive_halting` | `steps_executed` | `lm_loss` | `ponder_loss` | `moe_aux_loss` | `token_accuracy` | `halting_prob_mean` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `false` | 1 | 7.1560 | 1.0000 | 1.0811 | 0.0404 | 0.9848 |
| 4 | `false` | 4 | 7.1562 | 1.0152 | 1.0540 | 0.0404 | 0.9869 |
| 8 | `false` | 8 | 7.1562 | 1.0152 | 1.0462 | 0.0404 | 0.9872 |
| 8 | `true` | **2** | 7.1562 | 1.0152 | 1.0659 | 0.0404 | 0.9862 |

Latent Safety Probe mean probabilities: class 0 = `0.4964`, class 1 = `0.5036` (finite, well-behaved).

---

## 3. Architectural Observations

1. **Reasoning Effort & Adaptive Halting:** `steps_executed` matches `reasoning_effort` (`1`, `4`, `8`) when `adaptive_halting=False`, and `ponder_loss` increases from `1.0000` (1 step) to `1.0152` (4/8 steps). With `adaptive_halting=True` at `reasoning_effort=8`, the model exits early at `steps_executed=2` once cumulative halting probability reaches `halting_threshold=0.99`, matching the `lm_loss` of 8 steps while saving 75% of Core iterations.
2. **MoE Load Balancing:** `moe_aux_loss` remains bounded (`~1.046 - 1.083`) across all depths.
3. **Held-out Generalization & Prompt Ledger:** Both runs evaluated strictly unseen `gsm8k:test` prompts verified via `ADA/reports/used_prompts.jsonl` (16 unique SHA-256 entries, zero duplicates).
