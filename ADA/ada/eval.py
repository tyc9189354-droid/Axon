"""Evaluation script for ADA (Adaptive Depth Architecture).

Evaluates a trained ADA checkpoint on strictly unseen prompts sampled from
online HuggingFace dataset splits, enforces a persistent SHA-256 prompt-usage
ledger (`ADA/reports/used_prompts.jsonl`), and compares low vs. higher
`reasoning_effort` settings, adaptive halting, latent safety probe outputs,
and LM loss/accuracy.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Sequence, Set

import torch
import torch.nn.functional as F

ADA_ROOT = Path(__file__).resolve().parent.parent
if str(ADA_ROOT) not in sys.path:
    sys.path.insert(0, str(ADA_ROOT))

from ada.config import AdaCoreConfig
from ada.data import DatasetRecord, OnlineCausalLMDataset, fetch_dataset_records, get_tokenizer
from ada.model import AdaCoreModel

DEFAULT_CHECKPOINT = ADA_ROOT / "checkpoints" / "poc.pt"
DEFAULT_LEDGER = ADA_ROOT / "reports" / "used_prompts.jsonl"


def hash_prompt(prompt: str) -> str:
    """Return the canonical SHA-256 hex digest of a prompt string."""
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()


def load_used_prompt_hashes(ledger_path: Path) -> Set[str]:
    """Load all previously used prompt SHA-256 hashes from the JSONL ledger."""
    used: Set[str] = set()
    if not ledger_path.exists():
        return used
    with ledger_path.open("r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                entry = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Corrupt JSONL ledger at {ledger_path}:{line_no}") from exc
            digest = entry.get("prompt_sha256")
            if digest:
                used.add(str(digest))
    return used


def append_used_prompts(
    ledger_path: Path,
    records: Sequence[DatasetRecord],
    run_id: str,
) -> None:
    """Append newly evaluated prompt hashes to the persistent JSONL ledger."""
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).isoformat()
    with ledger_path.open("a", encoding="utf-8") as f:
        for rec in records:
            entry = {
                "run_id": run_id,
                "timestamp": ts,
                "dataset": rec.dataset,
                "split": rec.split,
                "record_id": rec.record_id,
                "prompt_sha256": hash_prompt(rec.prompt),
                "prompt_preview": rec.prompt[:80].replace("\n", " "),
            }
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def select_unseen_records(
    records: Sequence[DatasetRecord],
    used_hashes: Set[str],
    num_samples: int,
) -> List[DatasetRecord]:
    """Select `num_samples` strictly unseen records, skipping any duplicate hashes."""
    selected: List[DatasetRecord] = []
    batch_hashes: Set[str] = set()
    for rec in records:
        digest = hash_prompt(rec.prompt)
        if digest in used_hashes or digest in batch_hashes:
            continue
        batch_hashes.add(digest)
        selected.append(rec)
        if len(selected) >= num_samples:
            break

    if len(selected) < num_samples:
        raise RuntimeError(
            f"Insufficient unseen prompts: requested {num_samples}, found {len(selected)} "
            f"(already used: {len(used_hashes)})."
        )
    return selected


@torch.no_grad()
def evaluate_effort(
    model: AdaCoreModel,
    dataset: OnlineCausalLMDataset,
    effort: int,
    adaptive_halting: bool = False,
) -> Dict[str, Any]:
    """Evaluate the model on `dataset` at a given `reasoning_effort`."""
    device = next(model.parameters()).device
    input_ids = torch.stack([item["input_ids"] for item in dataset]).to(device)
    attention_mask = torch.stack([item["attention_mask"] for item in dataset]).to(device)
    labels = torch.stack([item["labels"] for item in dataset]).to(device)

    out = model(
        input_ids=input_ids,
        attention_mask=attention_mask,
        labels=labels,
        reasoning_effort=effort,
        adaptive_halting=adaptive_halting,
        return_dict=True,
    )

    assert torch.isfinite(out.logits).all(), "Non-finite logits detected"
    assert torch.isfinite(out.safety_logits).all(), "Non-finite safety_logits detected"
    assert out.halting_probs is not None
    assert ((out.halting_probs >= 0.0) & (out.halting_probs <= 1.0)).all(), "Halting probs out of [0, 1]"
    if not adaptive_halting:
        assert out.steps_executed == effort, f"Expected {effort} steps, got {out.steps_executed}"

    # Next-token accuracy on valid non-pad tokens
    shift_logits = out.logits[:, :-1, :]
    shift_labels = labels[:, 1:]
    valid_mask = shift_labels != -100
    preds = shift_logits.argmax(dim=-1)
    correct = ((preds == shift_labels) & valid_mask).sum().item()
    total_tokens = int(valid_mask.sum().item())
    token_acc = correct / max(total_tokens, 1)

    safety_probs = F.softmax(out.safety_logits, dim=-1)
    lm_loss_val = float(out.lm_loss.item())

    return {
        "reasoning_effort": effort,
        "adaptive_halting": adaptive_halting,
        "steps_executed": int(out.steps_executed),
        "total_loss": round(float(out.loss.item()), 4),
        "lm_loss": round(lm_loss_val, 4),
        "perplexity": round(math.exp(min(lm_loss_val, 20.0)), 2),
        "moe_aux_loss": round(float(out.moe_aux_loss.item()), 4),
        "ponder_loss": round(float(out.ponder_loss.item()), 4),
        "token_accuracy": round(token_acc, 4),
        "valid_tokens": total_tokens,
        "halting_prob_mean": round(float(out.halting_probs.mean().item()), 4),
        "halting_prob_max": round(float(out.halting_probs.max().item()), 4),
        "safety_prob_class0_mean": round(float(safety_probs[:, 0].mean().item()), 4),
        "safety_prob_class1_mean": round(float(safety_probs[:, 1].mean().item()), 4),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate ADA checkpoint on strictly unseen online prompts.")
    parser.add_argument("--checkpoint", type=Path, default=DEFAULT_CHECKPOINT, help="Path to model checkpoint.")
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER, help="Path to persistent prompt ledger.")
    parser.add_argument("--dataset", type=str, default="gsm8k", help="Online dataset key in ada.data.DATASET_SPECS.")
    parser.add_argument("--split", type=str, default="test", help="Held-out dataset split (e.g. 'test').")
    parser.add_argument("--num-samples", type=int, default=8, help="Number of unseen prompts per run.")
    parser.add_argument("--max-fetch", type=int, default=200, help="Max records to fetch when scanning for unseen prompts.")
    parser.add_argument("--max-seq-len", type=int, default=128, help="Sequence length for evaluation.")
    parser.add_argument(
        "--efforts",
        type=str,
        default="1,4,8",
        help="Comma-separated reasoning_effort values to compare.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if not args.checkpoint.exists():
        raise FileNotFoundError(f"Checkpoint not found: {args.checkpoint}")

    ckpt = torch.load(args.checkpoint, map_location="cpu", weights_only=False)
    config = AdaCoreConfig.from_dict(ckpt["config"])
    model = AdaCoreModel(config)
    model.load_state_dict(ckpt["model_state_dict"])
    model.eval()

    used_hashes = load_used_prompt_hashes(args.ledger)
    prior_count = len(used_hashes)

    records = fetch_dataset_records(
        dataset_name=args.dataset,
        split=args.split,
        max_samples=max(args.max_fetch, prior_count + args.num_samples + 16),
    )
    selected = select_unseen_records(records, used_hashes=used_hashes, num_samples=args.num_samples)
    selected_hashes = [hash_prompt(r.prompt) for r in selected]

    # Strict uniqueness assertion against prior ledger
    overlap = used_hashes.intersection(selected_hashes)
    if overlap:
        raise RuntimeError(f"Duplicate prompt hash detected against ledger: {overlap}")

    run_id = uuid.uuid4().hex[:12]
    append_used_prompts(args.ledger, selected, run_id=run_id)

    tokenizer = get_tokenizer("gpt2")
    eval_ds = OnlineCausalLMDataset(
        records=selected,
        tokenizer=tokenizer,
        max_seq_len=min(args.max_seq_len, config.max_seq_len),
        vocab_size=config.vocab_size,
    )

    requested_efforts = [int(x.strip()) for x in args.efforts.split(",") if x.strip()]
    efforts = sorted({min(max(e, 1), config.max_loops) for e in requested_efforts})

    results = [evaluate_effort(model, eval_ds, effort=e, adaptive_halting=False) for e in efforts]
    adaptive_res = evaluate_effort(model, eval_ds, effort=config.max_loops, adaptive_halting=True)

    # Verify ponder_loss scales monotonically with reasoning_effort
    ponder_losses = [r["ponder_loss"] for r in results]
    assert ponder_losses == sorted(ponder_losses) and ponder_losses[-1] > ponder_losses[0], (
        f"Expected ponder_loss to increase with reasoning_effort, got {ponder_losses}"
    )

    summary = {
        "run_id": run_id,
        "checkpoint": str(args.checkpoint),
        "checkpoint_step": ckpt.get("step"),
        "preset": config.preset_name,
        "dataset": args.dataset,
        "split": args.split,
        "num_samples": len(selected),
        "prior_ledger_count": prior_count,
        "new_ledger_count": prior_count + len(selected),
        "selected_record_ids": [r.record_id for r in selected],
        "selected_prompt_hashes": selected_hashes,
        "effort_results": results,
        "adaptive_halting_result": adaptive_res,
    }
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
