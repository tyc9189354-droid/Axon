"""Unit tests for ADA (Adaptive Depth Architecture) core model and components."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import torch

# Ensure ADA package root is importable regardless of cwd
ADA_ROOT = Path(__file__).resolve().parents[1]
if str(ADA_ROOT) not in sys.path:
    sys.path.insert(0, str(ADA_ROOT))

from ada.config import AdaCoreConfig
from ada.model import (
    AdaCoreModel,
    AdaModelOutput,
    GatedAnchorInjection,
    GroupedQueryAttention,
    HaltingGate,
    LatentSafetyProbe,
    RotaryEmbedding,
    SparseMoEFFN,
)


def _tiny_config(**overrides) -> AdaCoreConfig:
    defaults = dict(
        vocab_size=128,
        d_model=32,
        n_heads=4,
        n_kv_heads=2,
        d_ff=64,
        max_seq_len=64,
        n_prelude_layers=1,
        n_core_layers=2,
        n_coda_layers=1,
        max_loops=8,
        default_reasoning_effort=2,
        n_experts=4,
        top_k_experts=2,
        halting_threshold=0.99,
        safety_probe_classes=2,
        use_cross_loop_kv_sharing=True,
    )
    defaults.update(overrides)
    return AdaCoreConfig(**defaults)


def test_presets_and_serialization(tmp_path: Path) -> None:
    poc = AdaCoreConfig.from_preset("cpu_poc")
    rtx = AdaCoreConfig.from_preset("rtx4090")
    assert poc.preset_name == "cpu_poc"
    assert rtx.preset_name == "rtx4090"
    assert rtx.d_model > poc.d_model

    yaml_path = tmp_path / "cfg.yaml"
    poc.save_yaml(yaml_path)
    loaded = AdaCoreConfig.load_yaml(yaml_path)
    assert loaded == poc


def test_adacore_model_shapes_and_losses() -> None:
    torch.manual_seed(0)
    cfg = _tiny_config()
    model = AdaCoreModel(cfg)
    model.train()

    bsz, seq_len, effort = 2, 10, 3
    input_ids = torch.randint(0, cfg.vocab_size, (bsz, seq_len))
    attention_mask = torch.ones((bsz, seq_len), dtype=torch.long)
    attention_mask[1, -2:] = 0
    labels = input_ids.clone()
    labels[1, -2:] = -100

    out = model(
        input_ids=input_ids,
        attention_mask=attention_mask,
        labels=labels,
        reasoning_effort=effort,
    )
    assert isinstance(out, AdaModelOutput)
    assert out.logits.shape == (bsz, seq_len, cfg.vocab_size)
    assert out["logits"].shape == (bsz, seq_len, cfg.vocab_size)
    assert out.hidden_states.shape == (bsz, seq_len, cfg.d_model)
    assert out.safety_logits.shape == (bsz, cfg.safety_probe_classes)
    assert out.halting_probs.shape == (bsz, seq_len, effort)
    assert out.steps_executed == effort
    assert out.loss is not None and out.loss.ndim == 0
    assert out.lm_loss is not None and out.lm_loss.ndim == 0
    assert out.moe_aux_loss is not None and out.moe_aux_loss.ndim == 0
    assert out.ponder_loss is not None and out.ponder_loss.ndim == 0

    out.loss.backward()
    assert model.embed_tokens.weight.grad is not None
    assert model.step_embedding.weight.grad is not None

    # Tuple return mode
    tup = model(input_ids=input_ids, return_dict=False)
    assert isinstance(tup, tuple) and len(tup) == 6


def test_gated_anchor_injection() -> None:
    torch.manual_seed(1)
    d_model = 32
    inj = GatedAnchorInjection(d_model=d_model)
    h_state = torch.randn(2, 6, d_model, requires_grad=True)
    h_anchor = torch.randn(2, 6, d_model, requires_grad=True)

    out = inj(h_state, h_anchor)
    assert out.shape == (2, 6, d_model)
    assert torch.isfinite(out).all()

    # Check RMSNorm scale: mean square across last dim should be close to 1 (weight initialized to 1)
    rms = out.pow(2).mean(dim=-1).sqrt()
    assert torch.allclose(rms, torch.ones_like(rms), atol=1e-4)

    out.sum().backward()
    assert h_state.grad is not None and h_state.grad.abs().sum() > 0
    assert h_anchor.grad is not None and h_anchor.grad.abs().sum() > 0


def test_sparse_moe_ffn_routing_and_aux_loss() -> None:
    torch.manual_seed(2)
    cfg = _tiny_config(n_experts=4, top_k_experts=2)
    moe = SparseMoEFFN(cfg)
    x = torch.randn(3, 8, cfg.d_model, requires_grad=True)

    out, aux_loss = moe(x)
    assert out.shape == x.shape
    assert aux_loss.ndim == 0
    assert float(aux_loss) >= 0.0

    loss = out.sum() + aux_loss
    loss.backward()
    assert x.grad is not None
    assert moe.router.weight.grad is not None
    # At least one expert should receive gradient
    expert_grads = [
        sum(p.grad.abs().sum().item() for p in exp.parameters() if p.grad is not None)
        for exp in moe.experts
    ]
    assert sum(expert_grads) > 0


def test_cross_loop_kv_cache_sharing() -> None:
    torch.manual_seed(3)
    cfg_shared = _tiny_config(use_cross_loop_kv_sharing=True)
    cfg_unshared = _tiny_config(use_cross_loop_kv_sharing=False)

    attn_shared = GroupedQueryAttention(cfg_shared)
    attn_unshared = GroupedQueryAttention(cfg_unshared)
    attn_unshared.load_state_dict(attn_shared.state_dict())

    # Set non-zero kv_share_gate so blending differs from 0.5 or current-only
    with torch.no_grad():
        attn_shared.kv_share_gate.fill_(-1.5)
        attn_unshared.kv_share_gate.fill_(-1.5)

    rope = RotaryEmbedding(cfg_shared.head_dim, cfg_shared.max_seq_len)
    x1 = torch.randn(2, 5, cfg_shared.d_model)
    x2 = torch.randn(2, 5, cfg_shared.d_model)
    cos, sin = rope(5, x1.device, x1.dtype)

    _, kv_prev = attn_shared(x1, cos=cos, sin=sin, shared_kv=None)
    out_shared, next_kv_shared = attn_shared(x2, cos=cos, sin=sin, shared_kv=kv_prev)
    out_unshared, next_kv_unshared = attn_unshared(x2, cos=cos, sin=sin, shared_kv=kv_prev)

    assert not torch.allclose(next_kv_shared[0], next_kv_unshared[0])
    assert not torch.allclose(out_shared, out_unshared)

    # Full model gradient check on kv_share_gate when running >1 Core loops
    model = AdaCoreModel(cfg_shared)
    ids = torch.randint(0, cfg_shared.vocab_size, (2, 6))
    out = model(ids, labels=ids, reasoning_effort=3)
    out.loss.backward()
    for block in model.core:
        assert block.attn.kv_share_gate.grad is not None


def test_adaptive_halting_gate_early_exit() -> None:
    torch.manual_seed(4)
    cfg = _tiny_config(max_loops=6, halting_threshold=0.9)
    model = AdaCoreModel(cfg)

    gate = HaltingGate(cfg.d_model)
    p = gate(torch.randn(2, 4, cfg.d_model))
    assert p.shape == (2, 4, 1)
    assert ((p > 0.0) & (p < 1.0)).all()

    # Force HaltingGate to output ~0.99 so cum_halt >= 0.9 on step 1
    with torch.no_grad():
        model.halting_gate.proj.weight.zero_()
        model.halting_gate.proj.bias.fill_(5.0)

    model.eval()
    ids = torch.randint(0, cfg.vocab_size, (2, 6))

    out_adaptive = model(ids, reasoning_effort=6, adaptive_halting=True)
    assert out_adaptive.steps_executed == 1
    assert out_adaptive.halting_probs.shape == (2, 6, 1)

    out_fixed = model(ids, reasoning_effort=6, adaptive_halting=False)
    assert out_fixed.steps_executed == 6
    assert out_fixed.halting_probs.shape == (2, 6, 6)


def test_reasoning_effort_scaling() -> None:
    torch.manual_seed(5)
    cfg = _tiny_config(max_loops=8, default_reasoning_effort=2)
    model = AdaCoreModel(cfg)
    model.eval()
    ids = torch.randint(0, cfg.vocab_size, (1, 8))

    out_1 = model(ids, reasoning_effort=1)
    out_4 = model(ids, reasoning_effort=4)
    out_8 = model(ids, reasoning_effort=8)

    assert out_1.steps_executed == 1
    assert out_4.steps_executed == 4
    assert out_8.steps_executed == 8
    assert float(out_4.ponder_loss) > float(out_1.ponder_loss)
    assert float(out_8.ponder_loss) > float(out_4.ponder_loss)
    assert not torch.allclose(out_1.logits, out_4.logits)
    assert not torch.allclose(out_4.logits, out_8.logits)

    with pytest.raises(ValueError):
        model(ids, reasoning_effort=0)
    with pytest.raises(ValueError):
        model(ids, reasoning_effort=cfg.max_loops + 1)


def test_latent_safety_probe_with_mask() -> None:
    probe = LatentSafetyProbe(d_model=32, num_classes=2)
    h = torch.randn(2, 5, 32)
    mask = torch.tensor([[1, 1, 1, 0, 0], [1, 1, 1, 1, 1]], dtype=torch.long)
    logits = probe(h, attention_mask=mask)
    assert logits.shape == (2, 2)
    assert torch.isfinite(logits).all()
