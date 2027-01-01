"""AdaCoreModel: Adaptive Depth Architecture with Looped Sparse-MoE Core."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import torch
import torch.nn as nn
import torch.nn.functional as F

from ada.config import AdaCoreConfig


@dataclass
class AdaModelOutput:
    """Output container returned by :class:`AdaCoreModel.forward`.

    Supports both attribute access and ``dict``-style key lookup (``out["logits"]``).
    """

    logits: torch.Tensor
    loss: torch.Tensor | None = None
    lm_loss: torch.Tensor | None = None
    moe_aux_loss: torch.Tensor | None = None
    ponder_loss: torch.Tensor | None = None
    safety_logits: torch.Tensor | None = None
    halting_probs: torch.Tensor | None = None
    steps_executed: int = 0
    hidden_states: torch.Tensor | None = None

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)

    def keys(self) -> tuple[str, ...]:
        return (
            "logits",
            "loss",
            "lm_loss",
            "moe_aux_loss",
            "ponder_loss",
            "safety_logits",
            "halting_probs",
            "steps_executed",
            "hidden_states",
        )


class RMSNorm(nn.Module):
    """Root Mean Square Layer Normalization."""

    def __init__(self, dim: int, eps: float = 1e-6) -> None:
        super().__init__()
        self.eps = eps
        self.weight = nn.Parameter(torch.ones(dim))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        norm = x.float().pow(2).mean(dim=-1, keepdim=True)
        x_normed = x * torch.rsqrt(norm + self.eps).to(x.dtype)
        return x_normed * self.weight


class RotaryEmbedding(nn.Module):
    """Rotary Position Embedding (RoPE) cache."""

    def __init__(self, head_dim: int, max_seq_len: int = 2048, theta: float = 10000.0) -> None:
        super().__init__()
        self.head_dim = head_dim
        self.max_seq_len = max_seq_len
        self.theta = theta

        inv_freq = 1.0 / (theta ** (torch.arange(0, head_dim, 2).float() / head_dim))
        self.register_buffer("inv_freq", inv_freq, persistent=False)
        self._build_cache(max_seq_len)

    def _build_cache(self, seq_len: int) -> None:
        t = torch.arange(seq_len, device=self.inv_freq.device, dtype=self.inv_freq.dtype)
        freqs = torch.outer(t, self.inv_freq)
        emb = torch.cat((freqs, freqs), dim=-1)
        self.register_buffer("cos_cached", emb.cos(), persistent=False)
        self.register_buffer("sin_cached", emb.sin(), persistent=False)

    def forward(self, seq_len: int, device: torch.device, dtype: torch.dtype) -> tuple[torch.Tensor, torch.Tensor]:
        if seq_len > self.cos_cached.size(0):
            self._build_cache(seq_len)
        cos = self.cos_cached[:seq_len].to(device=device, dtype=dtype)
        sin = self.sin_cached[:seq_len].to(device=device, dtype=dtype)
        return cos, sin


def _rotate_half(x: torch.Tensor) -> torch.Tensor:
    x1, x2 = x.chunk(2, dim=-1)
    return torch.cat((-x2, x1), dim=-1)


def apply_rotary_pos_emb(
    q: torch.Tensor,
    k: torch.Tensor,
    cos: torch.Tensor,
    sin: torch.Tensor,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Apply rotary position embeddings to query and key tensors of shape (B, H, S, D)."""
    cos = cos.unsqueeze(0).unsqueeze(0)
    sin = sin.unsqueeze(0).unsqueeze(0)
    q_embed = (q * cos) + (_rotate_half(q) * sin)
    k_embed = (k * cos) + (_rotate_half(k) * sin)
    return q_embed, k_embed


class GroupedQueryAttention(nn.Module):
    """Grouped-Query Attention with optional Cross-Loop KV-Cache Sharing."""

    def __init__(self, config: AdaCoreConfig) -> None:
        super().__init__()
        self.n_heads = config.n_heads
        self.n_kv_heads = config.n_kv_heads
        self.head_dim = config.head_dim
        self.n_rep = self.n_heads // self.n_kv_heads
        self.use_cross_loop_kv_sharing = config.use_cross_loop_kv_sharing
        self.dropout = config.dropout

        self.q_proj = nn.Linear(config.d_model, self.n_heads * self.head_dim, bias=False)
        self.k_proj = nn.Linear(config.d_model, self.n_kv_heads * self.head_dim, bias=False)
        self.v_proj = nn.Linear(config.d_model, self.n_kv_heads * self.head_dim, bias=False)
        self.o_proj = nn.Linear(self.n_heads * self.head_dim, config.d_model, bias=False)

        # Learnable per-KV-head gate blending current loop K/V with shared previous loop K/V.
        self.kv_share_gate = nn.Parameter(torch.zeros(1, self.n_kv_heads, 1, 1))

    def forward(
        self,
        x: torch.Tensor,
        cos: torch.Tensor,
        sin: torch.Tensor,
        attention_mask: torch.Tensor | None = None,
        shared_kv: tuple[torch.Tensor, torch.Tensor] | None = None,
    ) -> tuple[torch.Tensor, tuple[torch.Tensor, torch.Tensor]]:
        bsz, seq_len, _ = x.shape

        q = self.q_proj(x).view(bsz, seq_len, self.n_heads, self.head_dim).transpose(1, 2)
        k_curr = self.k_proj(x).view(bsz, seq_len, self.n_kv_heads, self.head_dim).transpose(1, 2)
        v_curr = self.v_proj(x).view(bsz, seq_len, self.n_kv_heads, self.head_dim).transpose(1, 2)

        q, k_curr = apply_rotary_pos_emb(q, k_curr, cos, sin)

        if shared_kv is not None and self.use_cross_loop_kv_sharing:
            k_prev, v_prev = shared_kv
            alpha = torch.sigmoid(self.kv_share_gate).to(dtype=k_curr.dtype)
            k = alpha * k_curr + (1.0 - alpha) * k_prev
            v = alpha * v_curr + (1.0 - alpha) * v_prev
        else:
            k, v = k_curr, v_curr

        next_kv = (k, v)

        if self.n_rep > 1:
            k_attn = k.repeat_interleave(self.n_rep, dim=1)
            v_attn = v.repeat_interleave(self.n_rep, dim=1)
        else:
            k_attn, v_attn = k, v

        dropout_p = self.dropout if self.training else 0.0

        if attention_mask is None:
            attn_out = F.scaled_dot_product_attention(
                q, k_attn, v_attn, attn_mask=None, dropout_p=dropout_p, is_causal=True
            )
        else:
            # attention_mask expected as (B, S) with 1 for valid tokens, 0 for padding
            causal = torch.triu(
                torch.full((seq_len, seq_len), float("-inf"), device=x.device, dtype=q.dtype),
                diagonal=1,
            ).unsqueeze(0).unsqueeze(0)
            pad_mask = (1.0 - attention_mask[:, None, None, :].to(dtype=q.dtype)) * torch.finfo(q.dtype).min
            combined_mask = causal + pad_mask
            attn_out = F.scaled_dot_product_attention(
                q, k_attn, v_attn, attn_mask=combined_mask, dropout_p=dropout_p, is_causal=False
            )

        attn_out = attn_out.transpose(1, 2).contiguous().view(bsz, seq_len, self.n_heads * self.head_dim)
        return self.o_proj(attn_out), next_kv


class SwiGLUExpert(nn.Module):
    """Single SwiGLU feed-forward expert."""

    def __init__(self, d_model: int, d_ff: int) -> None:
        super().__init__()
        self.gate_proj = nn.Linear(d_model, d_ff, bias=False)
        self.up_proj = nn.Linear(d_model, d_ff, bias=False)
        self.down_proj = nn.Linear(d_ff, d_model, bias=False)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.down_proj(F.silu(self.gate_proj(x)) * self.up_proj(x))


class SparseMoEFFN(nn.Module):
    """Top-k Sparse Mixture-of-Experts Feed-Forward Network with load-balancing loss."""

    def __init__(self, config: AdaCoreConfig) -> None:
        super().__init__()
        self.n_experts = config.n_experts
        self.top_k = config.top_k_experts
        self.router = nn.Linear(config.d_model, self.n_experts, bias=False)
        self.experts = nn.ModuleList(
            [SwiGLUExpert(config.d_model, config.d_ff) for _ in range(self.n_experts)]
        )

    def forward(self, x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        bsz, seq_len, d_model = x.shape
        x_flat = x.view(-1, d_model)
        n_tokens = x_flat.size(0)

        router_logits = self.router(x_flat)
        router_probs = F.softmax(router_logits, dim=-1, dtype=torch.float32)

        topk_probs, topk_indices = torch.topk(router_probs, self.top_k, dim=-1)
        topk_weights = (topk_probs / (topk_probs.sum(dim=-1, keepdim=True) + 1e-9)).to(x.dtype)

        # Switch-style load-balancing auxiliary loss: n_experts * sum_i(f_i * P_i)
        expert_mask = F.one_hot(topk_indices, num_classes=self.n_experts).float()
        tokens_per_expert = expert_mask.sum(dim=1).mean(dim=0) / max(self.top_k, 1)
        mean_router_prob = router_probs.mean(dim=0)
        aux_loss = self.n_experts * torch.sum(tokens_per_expert * mean_router_prob)

        out_flat = torch.zeros_like(x_flat)
        for expert_idx, expert in enumerate(self.experts):
            # Find (token_idx, k_slot) pairs assigned to this expert
            token_idx, k_slot = torch.where(topk_indices == expert_idx)
            if token_idx.numel() == 0:
                continue
            expert_in = x_flat[token_idx]
            expert_out = expert(expert_in)
            weights = topk_weights[token_idx, k_slot].unsqueeze(-1)
            out_flat.index_add_(0, token_idx, expert_out * weights)

        return out_flat.view(bsz, seq_len, d_model), aux_loss


class AdaTransformerBlock(nn.Module):
    """Pre-norm Transformer block with GQA and SparseMoEFFN."""

    def __init__(self, config: AdaCoreConfig) -> None:
        super().__init__()
        self.attn_norm = RMSNorm(config.d_model, eps=config.rms_norm_eps)
        self.attn = GroupedQueryAttention(config)
        self.ffn_norm = RMSNorm(config.d_model, eps=config.rms_norm_eps)
        self.moe = SparseMoEFFN(config)
        self.dropout = nn.Dropout(config.dropout) if config.dropout > 0 else nn.Identity()

    def forward(
        self,
        x: torch.Tensor,
        cos: torch.Tensor,
        sin: torch.Tensor,
        attention_mask: torch.Tensor | None = None,
        shared_kv: tuple[torch.Tensor, torch.Tensor] | None = None,
    ) -> tuple[torch.Tensor, torch.Tensor, tuple[torch.Tensor, torch.Tensor]]:
        attn_out, next_kv = self.attn(
            self.attn_norm(x),
            cos=cos,
            sin=sin,
            attention_mask=attention_mask,
            shared_kv=shared_kv,
        )
        x = x + self.dropout(attn_out)
        moe_out, aux_loss = self.moe(self.ffn_norm(x))
        x = x + self.dropout(moe_out)
        return x, aux_loss, next_kv


class GatedAnchorInjection(nn.Module):
    """Gated injection of the Prelude anchor representation into recurrent Core states."""

    def __init__(self, d_model: int, rms_norm_eps: float = 1e-6) -> None:
        super().__init__()
        self.gate_proj = nn.Linear(d_model * 2, d_model)
        self.anchor_proj = nn.Linear(d_model, d_model, bias=False)
        self.norm = RMSNorm(d_model, eps=rms_norm_eps)

    def forward(self, h_state: torch.Tensor, h_anchor: torch.Tensor) -> torch.Tensor:
        gate = torch.sigmoid(self.gate_proj(torch.cat([h_state, h_anchor], dim=-1)))
        injected = h_state + gate * self.anchor_proj(h_anchor)
        return self.norm(injected)


class HaltingGate(nn.Module):
    """Adaptive Halting Gate predicting per-token stop probabilities at each Core step."""

    def __init__(self, d_model: int) -> None:
        super().__init__()
        self.proj = nn.Linear(d_model, 1)
        # Initialize bias slightly negative so early training explores multiple loops.
        nn.init.constant_(self.proj.bias, -1.0)

    def forward(self, h_state: torch.Tensor) -> torch.Tensor:
        return torch.sigmoid(self.proj(h_state))


class LatentSafetyProbe(nn.Module):
    """Lightweight latent-space safety classifier attached to the Core output."""

    def __init__(self, d_model: int, num_classes: int = 2) -> None:
        super().__init__()
        hidden = max(d_model // 2, 32)
        self.net = nn.Sequential(
            nn.Linear(d_model, hidden),
            nn.SiLU(),
            nn.Linear(hidden, num_classes),
        )

    def forward(
        self,
        h_state: torch.Tensor,
        attention_mask: torch.Tensor | None = None,
    ) -> torch.Tensor:
        if attention_mask is not None:
            mask = attention_mask.unsqueeze(-1).to(dtype=h_state.dtype)
            pooled = (h_state * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1.0)
        else:
            pooled = h_state.mean(dim=1)
        return self.net(pooled)


class AdaCoreModel(nn.Module):
    """ADA Core Model: Prelude -> Looped Core -> Coda.

    The recurrent Core combines SparseMoEFFN layers, Gated Anchor Injection,
    Step Embeddings, Cross-Loop KV-Cache Sharing, an Adaptive Halting Gate,
    and a Latent Safety Probe.
    """

    def __init__(self, config: AdaCoreConfig) -> None:
        super().__init__()
        self.config = config

        self.embed_tokens = nn.Embedding(config.vocab_size, config.d_model)
        self.rope = RotaryEmbedding(
            head_dim=config.head_dim,
            max_seq_len=config.max_seq_len,
            theta=config.rope_theta,
        )

        self.prelude = nn.ModuleList(
            [AdaTransformerBlock(config) for _ in range(config.n_prelude_layers)]
        )
        self.core = nn.ModuleList(
            [AdaTransformerBlock(config) for _ in range(config.n_core_layers)]
        )
        self.coda = nn.ModuleList(
            [AdaTransformerBlock(config) for _ in range(config.n_coda_layers)]
        )

        self.anchor_injection = GatedAnchorInjection(config.d_model, rms_norm_eps=config.rms_norm_eps)
        self.step_embedding = nn.Embedding(config.max_loops, config.d_model)
        self.halting_gate = HaltingGate(config.d_model)
        self.safety_probe = LatentSafetyProbe(config.d_model, config.safety_probe_classes)

        self.norm = RMSNorm(config.d_model, eps=config.rms_norm_eps)
        self.lm_head = nn.Linear(config.d_model, config.vocab_size, bias=False)

        if config.tie_word_embeddings:
            self.lm_head.weight = self.embed_tokens.weight

        self.apply(self._init_weights)

    @staticmethod
    def _init_weights(module: nn.Module) -> None:
        if isinstance(module, nn.Linear):
            nn.init.normal_(module.weight, mean=0.0, std=0.02)
            if module.bias is not None and module is not None:
                # Preserve HaltingGate's negative bias initialization
                if module.bias.shape == (1,) and torch.all(module.bias == -1.0):
                    return
                nn.init.zeros_(module.bias)
        elif isinstance(module, nn.Embedding):
            nn.init.normal_(module.weight, mean=0.0, std=0.02)

    def count_parameters(self) -> int:
        """Return total trainable parameter count."""
        return sum(p.numel() for p in self.parameters() if p.requires_grad)

    def forward(
        self,
        input_ids: torch.Tensor,
        attention_mask: torch.Tensor | None = None,
        labels: torch.Tensor | None = None,
        reasoning_effort: int | None = None,
        adaptive_halting: bool = False,
        return_dict: bool = True,
    ) -> AdaModelOutput | tuple[torch.Tensor, ...]:
        """Run forward pass through Prelude, Looped Core, and Coda.

        Args:
            input_ids: Token IDs of shape ``(B, S)``.
            attention_mask: Optional mask of shape ``(B, S)`` (1=keep, 0=pad).
            labels: Optional target token IDs of shape ``(B, S)`` for causal LM loss.
            reasoning_effort: Number of Core loop iterations ``K`` in ``[1, max_loops]``.
                Defaults to ``config.default_reasoning_effort``.
            adaptive_halting: If True during eval, allows early exit when cumulative
                halting probability reaches ``config.halting_threshold``.
            return_dict: If True, returns :class:`AdaModelOutput`; otherwise returns a tuple.
        """
        bsz, seq_len = input_ids.shape
        effort = reasoning_effort if reasoning_effort is not None else self.config.default_reasoning_effort
        if effort < 1 or effort > self.config.max_loops:
            raise ValueError(f"reasoning_effort ({effort}) must be in [1, {self.config.max_loops}]")

        h = self.embed_tokens(input_ids)
        cos, sin = self.rope(seq_len, device=h.device, dtype=h.dtype)

        total_aux_loss = torch.zeros((), device=h.device, dtype=torch.float32)

        # 1. Prelude
        for block in self.prelude:
            h, aux_loss, _ = block(h, cos=cos, sin=sin, attention_mask=attention_mask, shared_kv=None)
            total_aux_loss = total_aux_loss + aux_loss

        h_anchor = h

        # 2. Looped Core with Gated Anchor Injection, Step Embedding, Cross-Loop KV Sharing & HaltingGate
        acc_h = torch.zeros_like(h)
        cum_halt = torch.zeros((bsz, seq_len, 1), device=h.device, dtype=h.dtype)
        ponder_cost = torch.zeros((bsz, seq_len, 1), device=h.device, dtype=torch.float32)
        halting_probs_list: list[torch.Tensor] = []
        core_kv_cache: list[tuple[torch.Tensor, torch.Tensor] | None] = [None] * len(self.core)

        steps_executed = 0
        for step_idx in range(effort):
            steps_executed = step_idx + 1
            step_ids = torch.full((bsz, seq_len), step_idx, device=h.device, dtype=torch.long)
            h_step = self.anchor_injection(h, h_anchor) + self.step_embedding(step_ids)

            for layer_idx, block in enumerate(self.core):
                h_step, aux_loss, next_kv = block(
                    h_step,
                    cos=cos,
                    sin=sin,
                    attention_mask=attention_mask,
                    shared_kv=core_kv_cache[layer_idx],
                )
                core_kv_cache[layer_idx] = next_kv
                total_aux_loss = total_aux_loss + aux_loss

            h = h_step
            p_t = self.halting_gate(h)
            halting_probs_list.append(p_t.squeeze(-1))

            ponder_cost = ponder_cost + (1.0 - cum_halt.float())

            if step_idx == effort - 1:
                w_t = 1.0 - cum_halt
                acc_h = acc_h + w_t * h
                cum_halt = cum_halt + w_t
            else:
                w_t = torch.minimum(p_t, 1.0 - cum_halt)
                acc_h = acc_h + w_t * h
                cum_halt = cum_halt + w_t

                if adaptive_halting and not self.training:
                    if bool((cum_halt >= self.config.halting_threshold).all()):
                        rem = 1.0 - cum_halt
                        if float(rem.max()) > 0.0:
                            acc_h = acc_h + rem * h
                        break

        h_core = acc_h
        halting_probs = torch.stack(halting_probs_list, dim=-1)  # (B, S, steps_executed)

        # Latent Safety Probe on Core output
        safety_logits = self.safety_probe(h_core, attention_mask=attention_mask)

        # 3. Coda
        h_coda = h_core
        for block in self.coda:
            h_coda, aux_loss, _ = block(
                h_coda, cos=cos, sin=sin, attention_mask=attention_mask, shared_kv=None
            )
            total_aux_loss = total_aux_loss + aux_loss

        h_final = self.norm(h_coda)
        logits = self.lm_head(h_final)

        n_moe_calls = len(self.prelude) + steps_executed * len(self.core) + len(self.coda)
        moe_aux_loss = total_aux_loss / max(n_moe_calls, 1)
        ponder_loss = ponder_cost.mean()

        lm_loss = None
        total_loss = None
        if labels is not None:
            shift_logits = logits[:, :-1, :].contiguous()
            shift_labels = labels[:, 1:].contiguous()
            lm_loss = F.cross_entropy(
                shift_logits.view(-1, self.config.vocab_size),
                shift_labels.view(-1),
                ignore_index=-100,
            )
            total_loss = (
                lm_loss
                + self.config.moe_aux_loss_weight * moe_aux_loss
                + self.config.ponder_loss_weight * ponder_loss
            )

        if not return_dict:
            return (logits, total_loss, lm_loss, moe_aux_loss, ponder_loss, safety_logits)

        return AdaModelOutput(
            logits=logits,
            loss=total_loss,
            lm_loss=lm_loss,
            moe_aux_loss=moe_aux_loss,
            ponder_loss=ponder_loss,
            safety_logits=safety_logits,
            halting_probs=halting_probs,
            steps_executed=steps_executed,
            hidden_states=h_final,
        )
