"""Configuration and hardware presets for the ADA (Adaptive Depth Architecture) model."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass
class AdaCoreConfig:
    """Configuration for :class:`ada.model.AdaCoreModel`.

    Attributes:
        vocab_size: Vocabulary size of the tokenizer.
        d_model: Hidden dimension size across Prelude, Core, and Coda.
        n_heads: Number of query attention heads.
        n_kv_heads: Number of key/value heads for Grouped-Query Attention (GQA).
        d_ff: Intermediate hidden dimension for each SwiGLU MoE expert.
        max_seq_len: Maximum supported sequence length for RoPE and causal masking.
        n_prelude_layers: Number of transformer blocks in the Prelude stage.
        n_core_layers: Number of shared transformer blocks in the recurrent Core.
        n_coda_layers: Number of transformer blocks in the Coda stage.
        max_loops: Maximum number of recurrent Core iterations (step embeddings size).
        default_reasoning_effort: Default number of Core loop iterations when not specified.
        n_experts: Number of experts in each SparseMoEFFN layer.
        top_k_experts: Number of experts routed per token.
        moe_aux_loss_weight: Weight for the MoE load-balancing auxiliary loss.
        halting_threshold: Cumulative halting probability threshold for adaptive early exit.
        ponder_loss_weight: Weight for the Adaptive Halting Gate ponder penalty.
        safety_probe_classes: Number of output logits for the Latent Safety Probe.
        dropout: Dropout probability applied to attention/residual paths.
        rope_theta: Base frequency for Rotary Position Embeddings.
        tie_word_embeddings: Whether to tie input token embeddings with the LM head.
        use_cross_loop_kv_sharing: Whether Core attention shares/blends K/V across loops.
        rms_norm_eps: Epsilon for RMSNorm numerical stability.
        preset_name: Optional preset identifier (e.g. ``"rtx4090"`` or ``"cpu_poc"``).
    """

    vocab_size: int = 50257
    d_model: int = 768
    n_heads: int = 12
    n_kv_heads: int = 4
    d_ff: int = 2048
    max_seq_len: int = 1024
    n_prelude_layers: int = 2
    n_core_layers: int = 4
    n_coda_layers: int = 2
    max_loops: int = 16
    default_reasoning_effort: int = 4
    n_experts: int = 8
    top_k_experts: int = 2
    moe_aux_loss_weight: float = 0.01
    halting_threshold: float = 0.99
    ponder_loss_weight: float = 0.01
    safety_probe_classes: int = 2
    dropout: float = 0.0
    rope_theta: float = 10000.0
    tie_word_embeddings: bool = True
    use_cross_loop_kv_sharing: bool = True
    rms_norm_eps: float = 1e-6
    preset_name: str = "custom"

    def __post_init__(self) -> None:
        if self.d_model % self.n_heads != 0:
            raise ValueError(
                f"d_model ({self.d_model}) must be divisible by n_heads ({self.n_heads})"
            )
        if self.n_heads % self.n_kv_heads != 0:
            raise ValueError(
                f"n_heads ({self.n_heads}) must be divisible by n_kv_heads ({self.n_kv_heads})"
            )
        if self.top_k_experts > self.n_experts:
            raise ValueError(
                f"top_k_experts ({self.top_k_experts}) cannot exceed n_experts ({self.n_experts})"
            )
        if self.default_reasoning_effort < 1 or self.default_reasoning_effort > self.max_loops:
            raise ValueError(
                f"default_reasoning_effort ({self.default_reasoning_effort}) must be in [1, {self.max_loops}]"
            )

    @property
    def head_dim(self) -> int:
        return self.d_model // self.n_heads

    @classmethod
    def from_preset(cls, name: str, **overrides: Any) -> AdaCoreConfig:
        """Instantiate an AdaCoreConfig from a named hardware preset.

        Supported presets:
            - ``"rtx4090"``: Sized for NVIDIA RTX 4090 (24GB VRAM, bf16 training).
            - ``"cpu_poc"``: Lightweight configuration for fast CPU verification.
        """
        key = name.strip().lower()
        presets: dict[str, dict[str, Any]] = {
            "rtx4090": {
                "vocab_size": 50257,
                "d_model": 1024,
                "n_heads": 16,
                "n_kv_heads": 4,
                "d_ff": 2816,
                "max_seq_len": 2048,
                "n_prelude_layers": 2,
                "n_core_layers": 4,
                "n_coda_layers": 2,
                "max_loops": 16,
                "default_reasoning_effort": 8,
                "n_experts": 8,
                "top_k_experts": 2,
                "moe_aux_loss_weight": 0.01,
                "halting_threshold": 0.99,
                "ponder_loss_weight": 0.01,
                "safety_probe_classes": 2,
                "dropout": 0.0,
                "rope_theta": 10000.0,
                "tie_word_embeddings": True,
                "use_cross_loop_kv_sharing": True,
                "preset_name": "rtx4090",
            },
            "cpu_poc": {
                "vocab_size": 50257,
                "d_model": 128,
                "n_heads": 4,
                "n_kv_heads": 2,
                "d_ff": 256,
                "max_seq_len": 256,
                "n_prelude_layers": 1,
                "n_core_layers": 2,
                "n_coda_layers": 1,
                "max_loops": 8,
                "default_reasoning_effort": 2,
                "n_experts": 4,
                "top_k_experts": 2,
                "moe_aux_loss_weight": 0.01,
                "halting_threshold": 0.99,
                "ponder_loss_weight": 0.01,
                "safety_probe_classes": 2,
                "dropout": 0.0,
                "rope_theta": 10000.0,
                "tie_word_embeddings": True,
                "use_cross_loop_kv_sharing": True,
                "preset_name": "cpu_poc",
            },
        }
        if key not in presets:
            raise ValueError(f"Unknown preset '{name}'. Available: {sorted(presets.keys())}")
        params = dict(presets[key])
        params.update(overrides)
        return cls(**params)

    def to_dict(self) -> dict[str, Any]:
        """Serialize configuration to a plain dictionary."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AdaCoreConfig:
        """Deserialize configuration from a dictionary."""
        return cls(**data)

    def save_yaml(self, path: str | Path) -> None:
        """Save configuration to a YAML file."""
        Path(path).write_text(yaml.safe_dump(self.to_dict(), sort_keys=False), encoding="utf-8")

    @classmethod
    def load_yaml(cls, path: str | Path) -> AdaCoreConfig:
        """Load configuration from a YAML file."""
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(data)
