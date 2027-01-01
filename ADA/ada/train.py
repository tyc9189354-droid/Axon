"""Training script for AdaCoreModel with progressive/stochastic loop unrolling.

Supports:
- Online HuggingFace datasets via `ada.data` (no synthetic-only offline data).
- Progressive and stochastic loop depth (K) sampling during training.
- Ponder loss (compute penalty on HaltingGate) + MoE auxiliary load-balancing loss.
- AdamW with cosine LR decay and gradient clipping.
- CUDA bf16 + gradient accumulation + periodic checkpointing (`--preset rtx4090`).
- Fast CPU Proof-of-Concept mode (`--preset cpu_poc`) saving `ADA/checkpoints/poc.pt`.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import random
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import torch

from ada.config import AdaCoreConfig
from ada.data import DEFAULT_CACHE_DIR, create_dataloader
from ada.model import AdaCoreModel

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("ada.train")

ADA_ROOT = Path(__file__).resolve().parent.parent


def sample_loop_depth(
    step: int,
    max_steps: int,
    min_loops: int,
    max_loops: int,
    mode: str,
    rng: random.Random,
) -> int:
    """Sample loop depth K for progressive or stochastic loop unrolling."""
    if mode == "fixed":
        return max_loops
    if mode == "stochastic":
        return rng.randint(min_loops, max_loops)
    if mode == "progressive":
        # Linearly expand upper bound from min_loops to max_loops over first 60% of steps
        ramp_steps = max(1, int(0.6 * max_steps))
        progress = min(1.0, step / ramp_steps)
        current_max = min_loops + int(round(progress * (max_loops - min_loops)))
        current_max = max(min_loops, min(max_loops, current_max))
        return rng.randint(min_loops, current_max)
    raise ValueError(f"Unknown loop sampling mode: {mode}")


def lr_lambda(step: int, warmup_steps: int, max_steps: int) -> float:
    """Cosine decay with linear warmup."""
    if step < warmup_steps:
        return float(step + 1) / float(max(1, warmup_steps))
    progress = float(step - warmup_steps) / float(max(1, max_steps - warmup_steps))
    progress = min(1.0, max(0.0, progress))
    return max(0.1, 0.5 * (1.0 + math.cos(math.pi * progress)))


def save_checkpoint(
    path: Path,
    model: AdaCoreModel,
    optimizer: torch.optim.Optimizer,
    config: AdaCoreConfig,
    step: int,
    metrics: Dict[str, Any],
) -> None:
    """Save model, optimizer, config, and training metrics to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "model_state_dict": model.state_dict(),
        "optimizer_state_dict": optimizer.state_dict(),
        "config": config.to_dict(),
        "step": step,
        "metrics": metrics,
    }
    torch.save(payload, path)
    logger.info("Saved checkpoint to %s (step=%d)", path, step)


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Train AdaCoreModel on online datasets.")
    parser.add_argument(
        "--preset",
        type=str,
        default="cpu_poc",
        choices=["cpu_poc", "rtx4090"],
        help="Hardware/model preset.",
    )
    parser.add_argument(
        "--dataset",
        type=str,
        default="gsm8k",
        choices=["gsm8k", "arc_easy", "arc_challenge", "wikitext", "tinystories"],
        help="Online HuggingFace dataset name.",
    )
    parser.add_argument("--split", type=str, default="train", help="Dataset split.")
    parser.add_argument("--max-samples", type=int, default=None, help="Cap dataset samples.")
    parser.add_argument("--max-seq-len", type=int, default=None, help="Override sequence length.")
    parser.add_argument("--batch-size", type=int, default=None, help="Micro-batch size.")
    parser.add_argument("--grad-accum", type=int, default=None, help="Gradient accumulation steps.")
    parser.add_argument("--max-steps", type=int, default=None, help="Total optimizer steps.")
    parser.add_argument("--lr", type=float, default=None, help="Peak learning rate for AdamW.")
    parser.add_argument("--weight-decay", type=float, default=0.01, help="AdamW weight decay.")
    parser.add_argument("--ponder-weight", type=float, default=0.01, help="HaltingGate ponder loss weight.")
    parser.add_argument("--moe-aux-weight", type=float, default=0.01, help="MoE aux loss weight.")
    parser.add_argument(
        "--loop-sampling",
        type=str,
        default="progressive",
        choices=["progressive", "stochastic", "fixed"],
        help="Loop depth K sampling strategy.",
    )
    parser.add_argument("--min-loops", type=int, default=1, help="Minimum sampled loop depth K.")
    parser.add_argument("--max-loops", type=int, default=None, help="Override maximum loop depth K.")
    parser.add_argument("--save-path", type=str, default=None, help="Checkpoint output path.")
    parser.add_argument("--save-every", type=int, default=None, help="Save intermediate checkpoint every N steps.")
    parser.add_argument("--cache-dir", type=str, default=str(DEFAULT_CACHE_DIR), help="Dataset/tokenizer cache dir.")
    parser.add_argument("--seed", type=int, default=42, help="Random seed.")
    parser.add_argument("--log-every", type=int, default=1, help="Log metrics every N steps.")
    return parser.parse_args(argv)


def train(args: argparse.Namespace) -> Dict[str, Any]:
    """Run ADA training and return summary metrics."""
    random.seed(args.seed)
    torch.manual_seed(args.seed)
    rng = random.Random(args.seed)

    is_poc = args.preset == "cpu_poc"
    device = torch.device("cuda" if (not is_poc and torch.cuda.is_available()) else "cpu")
    use_bf16 = device.type == "cuda" and torch.cuda.is_bf16_supported()

    # Preset-aware defaults
    max_seq_len = args.max_seq_len if args.max_seq_len is not None else (96 if is_poc else 512)
    batch_size = args.batch_size if args.batch_size is not None else (4 if is_poc else 2)
    grad_accum = args.grad_accum if args.grad_accum is not None else (1 if is_poc else 8)
    max_steps = args.max_steps if args.max_steps is not None else (24 if is_poc else 1000)
    max_samples = args.max_samples if args.max_samples is not None else (96 if is_poc else None)
    lr = args.lr if args.lr is not None else (3e-3 if is_poc else 3e-4)
    save_every = args.save_every if args.save_every is not None else (0 if is_poc else 200)

    default_save = ADA_ROOT / "checkpoints" / ("poc.pt" if is_poc else "ada_rtx4090.pt")
    save_path = Path(args.save_path) if args.save_path is not None else default_save
    if not save_path.is_absolute():
        save_path = ADA_ROOT / save_path

    config_overrides: Dict[str, Any] = {
        "ponder_loss_weight": args.ponder_weight,
        "moe_aux_loss_weight": args.moe_aux_weight,
    }
    if args.max_loops is not None:
        config_overrides["max_loops"] = args.max_loops
    if max_seq_len is not None:
        config_overrides["max_seq_len"] = max(max_seq_len, 256 if is_poc else 2048)

    config = AdaCoreConfig.from_preset(args.preset, **config_overrides)
    effective_max_loops = min(config.max_loops, 4 if is_poc and args.max_loops is None else config.max_loops)

    logger.info(
        "Starting ADA training | preset=%s | device=%s | bf16=%s | dataset=%s | seq_len=%d | steps=%d",
        args.preset,
        device,
        use_bf16,
        args.dataset,
        max_seq_len,
        max_steps,
    )

    loader, tokenizer, records = create_dataloader(
        dataset_name=args.dataset,
        split=args.split,
        max_samples=max_samples,
        max_seq_len=max_seq_len,
        batch_size=batch_size,
        shuffle=True,
        vocab_size=config.vocab_size,
        cache_dir=args.cache_dir,
    )
    logger.info(
        "Loaded %d online records from %s (split=%s, vocab=%d)",
        len(records),
        args.dataset,
        args.split,
        len(tokenizer),
    )

    model = AdaCoreModel(config).to(device)
    model.train()
    total_params = sum(p.numel() for p in model.parameters())
    logger.info("Initialized AdaCoreModel with %.2fM parameters", total_params / 1e6)

    optimizer = torch.optim.AdamW(
        model.parameters(),
        lr=lr,
        betas=(0.9, 0.95),
        weight_decay=args.weight_decay,
    )
    warmup_steps = max(1, min(10, max_steps // 5))
    scheduler = torch.optim.lr_scheduler.LambdaLR(
        optimizer,
        lr_lambda=lambda s: lr_lambda(s, warmup_steps=warmup_steps, max_steps=max_steps),
    )

    data_iter = iter(loader)

    def next_batch() -> Dict[str, torch.Tensor]:
        nonlocal data_iter
        try:
            return next(data_iter)
        except StopIteration:
            data_iter = iter(loader)
            return next(data_iter)

    loss_history: List[float] = []
    lm_loss_history: List[float] = []
    ponder_history: List[float] = []
    k_history: List[int] = []
    t0 = time.perf_counter()

    for step in range(1, max_steps + 1):
        optimizer.zero_grad(set_to_none=True)
        step_loss = 0.0
        step_lm_loss = 0.0
        step_ponder_loss = 0.0
        step_aux_loss = 0.0

        sampled_k = sample_loop_depth(
            step=step - 1,
            max_steps=max_steps,
            min_loops=args.min_loops,
            max_loops=effective_max_loops,
            mode=args.loop_sampling,
            rng=rng,
        )
        k_history.append(sampled_k)

        for _ in range(grad_accum):
            batch = next_batch()
            input_ids = batch["input_ids"].to(device)
            attention_mask = batch["attention_mask"].to(device)
            labels = batch["labels"].to(device)

            if use_bf16:
                with torch.amp.autocast("cuda", dtype=torch.bfloat16):
                    out = model(
                        input_ids=input_ids,
                        attention_mask=attention_mask,
                        labels=labels,
                        reasoning_effort=sampled_k,
                        adaptive_halting=False,
                    )
                    loss = out.loss / grad_accum
            else:
                out = model(
                    input_ids=input_ids,
                    attention_mask=attention_mask,
                    labels=labels,
                    reasoning_effort=sampled_k,
                    adaptive_halting=False,
                )
                loss = out.loss / grad_accum

            loss.backward()
            step_loss += float(out.loss.detach().cpu()) / grad_accum
            step_lm_loss += float(out.lm_loss.detach().cpu()) / grad_accum
            step_ponder_loss += float(out.ponder_loss.detach().cpu()) / grad_accum
            step_aux_loss += float(out.moe_aux_loss.detach().cpu()) / grad_accum

        torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=1.0)
        optimizer.step()
        scheduler.step()

        loss_history.append(step_loss)
        lm_loss_history.append(step_lm_loss)
        ponder_history.append(step_ponder_loss)

        if step % args.log_every == 0 or step == max_steps:
            logger.info(
                "step %d/%d | K=%d | loss=%.4f | lm=%.4f | ponder=%.4f | aux=%.4f | lr=%.2e",
                step,
                max_steps,
                sampled_k,
                step_loss,
                step_lm_loss,
                step_ponder_loss,
                step_aux_loss,
                scheduler.get_last_lr()[0],
            )

        if save_every > 0 and step % save_every == 0 and step < max_steps:
            save_checkpoint(
                path=save_path.with_name(f"{save_path.stem}_step{step}{save_path.suffix}"),
                model=model,
                optimizer=optimizer,
                config=config,
                step=step,
                metrics={"loss": step_loss, "lm_loss": step_lm_loss, "ponder_loss": step_ponder_loss},
            )

    elapsed = time.perf_counter() - t0
    window = max(1, min(3, len(loss_history) // 4))
    initial_loss_avg = sum(loss_history[:window]) / window
    final_loss_avg = sum(loss_history[-window:]) / window
    initial_lm_avg = sum(lm_loss_history[:window]) / window
    final_lm_avg = sum(lm_loss_history[-window:]) / window

    metrics: Dict[str, Any] = {
        "preset": args.preset,
        "device": str(device),
        "bf16": use_bf16,
        "dataset": args.dataset,
        "split": args.split,
        "num_records": len(records),
        "max_steps": max_steps,
        "total_params": total_params,
        "loop_sampling": args.loop_sampling,
        "k_min_sampled": min(k_history),
        "k_max_sampled": max(k_history),
        "initial_loss_avg": round(initial_loss_avg, 4),
        "final_loss_avg": round(final_loss_avg, 4),
        "initial_lm_loss_avg": round(initial_lm_avg, 4),
        "final_lm_loss_avg": round(final_lm_avg, 4),
        "final_ponder_loss": round(ponder_history[-1], 4),
        "loss_decreased": final_loss_avg < initial_loss_avg,
        "elapsed_sec": round(elapsed, 2),
        "checkpoint_path": str(save_path),
    }

    save_checkpoint(
        path=save_path,
        model=model,
        optimizer=optimizer,
        config=config,
        step=max_steps,
        metrics=metrics,
    )

    logger.info("Training complete: %s", json.dumps(metrics))
    return metrics


def main() -> None:
    args = parse_args()
    metrics = train(args)
    if args.preset == "cpu_poc" and not metrics["loss_decreased"]:
        raise RuntimeError(
            f"Expected loss to decrease during cpu_poc run, but initial={metrics['initial_loss_avg']} "
            f"vs final={metrics['final_loss_avg']}"
        )


if __name__ == "__main__":
    main()
