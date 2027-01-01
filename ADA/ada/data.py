"""Online dataset fetching and tokenization utilities for ADA.

All datasets are fetched from the internet (HuggingFace Hub) into
`ADA/data_cache/` using `datasets` and `transformers`. No synthetic-only
offline fallback is used.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import torch
from datasets import load_dataset
from torch.utils.data import DataLoader, Dataset
from transformers import AutoTokenizer, PreTrainedTokenizerBase

logger = logging.getLogger(__name__)

DEFAULT_CACHE_DIR = Path(__file__).resolve().parent.parent / "data_cache"

# Supported online HuggingFace datasets: (hf_path, hf_config_name)
DATASET_SPECS: Dict[str, Tuple[str, Optional[str]]] = {
    "gsm8k": ("openai/gsm8k", "main"),
    "arc_easy": ("allenai/ai2_arc", "ARC-Easy"),
    "arc_challenge": ("allenai/ai2_arc", "ARC-Challenge"),
    "wikitext": ("Salesforce/wikitext", "wikitext-2-raw-v1"),
    "tinystories": ("roneneldan/TinyStories", None),
}


@dataclass(frozen=True)
class DatasetRecord:
    """A single formatted example from an online dataset."""

    record_id: str
    dataset: str
    split: str
    prompt: str
    target: str
    text: str


def _format_row(dataset_name: str, split: str, idx: int, row: Dict[str, Any]) -> Optional[DatasetRecord]:
    """Convert a raw HuggingFace dataset row into a DatasetRecord."""
    if dataset_name == "gsm8k":
        question = str(row.get("question", "")).strip()
        answer = str(row.get("answer", "")).strip()
        if not question or not answer:
            return None
        prompt = f"Question: {question}\nAnswer:"
        target = f" {answer}"
        return DatasetRecord(
            record_id=f"{dataset_name}:{split}:{idx}",
            dataset=dataset_name,
            split=split,
            prompt=prompt,
            target=target,
            text=prompt + target,
        )

    if dataset_name in ("arc_easy", "arc_challenge"):
        question = str(row.get("question", "")).strip()
        choices = row.get("choices", {})
        labels = choices.get("label", [])
        texts = choices.get("text", [])
        answer_key = str(row.get("answerKey", "")).strip()
        if not question or not labels or not texts or not answer_key:
            return None
        choice_lines = "\n".join(f"({lbl}) {txt}" for lbl, txt in zip(labels, texts))
        prompt = f"Question: {question}\n{choice_lines}\nAnswer:"
        target = f" {answer_key}"
        return DatasetRecord(
            record_id=f"{dataset_name}:{split}:{idx}",
            dataset=dataset_name,
            split=split,
            prompt=prompt,
            target=target,
            text=prompt + target,
        )

    if dataset_name == "wikitext":
        text = str(row.get("text", "")).strip()
        if len(text) < 40 or text.startswith("="):
            return None
        midpoint = max(16, len(text) // 2)
        prompt = text[:midpoint].rstrip()
        target = text[midpoint:]
        return DatasetRecord(
            record_id=f"{dataset_name}:{split}:{idx}",
            dataset=dataset_name,
            split=split,
            prompt=prompt,
            target=target,
            text=text,
        )

    if dataset_name == "tinystories":
        text = str(row.get("text", "")).strip()
        if len(text) < 40:
            return None
        midpoint = max(16, len(text) // 2)
        prompt = text[:midpoint].rstrip()
        target = text[midpoint:]
        return DatasetRecord(
            record_id=f"{dataset_name}:{split}:{idx}",
            dataset=dataset_name,
            split=split,
            prompt=prompt,
            target=target,
            text=text,
        )

    raise ValueError(f"Unsupported dataset: {dataset_name}. Choose from {sorted(DATASET_SPECS)}")


def fetch_dataset_records(
    dataset_name: str = "gsm8k",
    split: str = "train",
    max_samples: Optional[int] = None,
    cache_dir: Optional[Path | str] = None,
) -> List[DatasetRecord]:
    """Fetch records from a HuggingFace dataset into `cache_dir`.

    Args:
        dataset_name: Key in `DATASET_SPECS` (e.g. 'gsm8k', 'arc_easy', 'wikitext', 'tinystories').
        split: Dataset split (e.g. 'train', 'test', 'validation').
        max_samples: Optional cap on number of formatted records to return.
        cache_dir: Local cache directory (defaults to `ADA/data_cache`).

    Returns:
        List of `DatasetRecord` objects fetched from the online dataset.
    """
    if dataset_name not in DATASET_SPECS:
        raise ValueError(f"Unknown dataset '{dataset_name}'. Supported: {sorted(DATASET_SPECS)}")

    cache_path = Path(cache_dir) if cache_dir is not None else DEFAULT_CACHE_DIR
    cache_path.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("HF_DATASETS_CACHE", str(cache_path / "hf_datasets"))

    hf_path, hf_config = DATASET_SPECS[dataset_name]
    use_streaming = dataset_name == "tinystories" and max_samples is not None

    logger.info(
        "Fetching online dataset %s (config=%s, split=%s, streaming=%s) -> %s",
        hf_path,
        hf_config,
        split,
        use_streaming,
        cache_path,
    )

    ds = load_dataset(
        hf_path,
        hf_config,
        split=split,
        cache_dir=str(cache_path / "hf_datasets"),
        streaming=use_streaming,
    )

    records: List[DatasetRecord] = []
    for idx, row in enumerate(ds):
        rec = _format_row(dataset_name, split, idx, row)
        if rec is None:
            continue
        records.append(rec)
        if max_samples is not None and len(records) >= max_samples:
            break

    if not records:
        raise RuntimeError(
            f"Fetched 0 valid records from online dataset {hf_path} (split={split})."
        )
    return records


def get_tokenizer(
    tokenizer_name: str = "gpt2",
    cache_dir: Optional[Path | str] = None,
) -> PreTrainedTokenizerBase:
    """Load a HuggingFace tokenizer and ensure a pad token is configured."""
    cache_path = Path(cache_dir) if cache_dir is not None else DEFAULT_CACHE_DIR
    cache_path.mkdir(parents=True, exist_ok=True)

    tokenizer = AutoTokenizer.from_pretrained(
        tokenizer_name,
        cache_dir=str(cache_path / "hf_tokenizer"),
    )
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    return tokenizer


class OnlineCausalLMDataset(Dataset[Dict[str, torch.Tensor]]):
    """PyTorch Dataset of tokenized online text sequences for causal LM training."""

    def __init__(
        self,
        records: List[DatasetRecord],
        tokenizer: PreTrainedTokenizerBase,
        max_seq_len: int = 128,
        vocab_size: Optional[int] = None,
    ) -> None:
        if max_seq_len < 8:
            raise ValueError("max_seq_len must be >= 8")
        self.records = records
        self.tokenizer = tokenizer
        self.max_seq_len = max_seq_len
        self.vocab_size = vocab_size
        self.pad_id = int(tokenizer.pad_token_id if tokenizer.pad_token_id is not None else 0)
        self.eos_id = int(tokenizer.eos_token_id if tokenizer.eos_token_id is not None else self.pad_id)

        if self.vocab_size is not None and len(tokenizer) > self.vocab_size:
            logger.warning(
                "Tokenizer vocab (%d) > model vocab_size (%d); token IDs will be mapped modulo vocab_size.",
                len(tokenizer),
                self.vocab_size,
            )

        self._encoded: List[Tuple[torch.Tensor, torch.Tensor, torch.Tensor]] = []
        for rec in records:
            text_with_eos = rec.text + (tokenizer.eos_token or "")
            enc = tokenizer(
                text_with_eos,
                truncation=True,
                max_length=max_seq_len,
                padding="max_length",
                return_tensors="pt",
            )
            input_ids = enc["input_ids"].squeeze(0).to(torch.long)
            attention_mask = enc["attention_mask"].squeeze(0).to(torch.long)

            if self.vocab_size is not None:
                input_ids = input_ids % self.vocab_size

            labels = input_ids.clone()
            labels[attention_mask == 0] = -100
            self._encoded.append((input_ids, attention_mask, labels))

    def __len__(self) -> int:
        return len(self._encoded)

    def __getitem__(self, idx: int) -> Dict[str, torch.Tensor]:
        input_ids, attention_mask, labels = self._encoded[idx]
        return {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
            "labels": labels,
        }


def create_dataloader(
    dataset_name: str = "gsm8k",
    split: str = "train",
    max_samples: Optional[int] = None,
    max_seq_len: int = 128,
    batch_size: int = 4,
    shuffle: bool = True,
    tokenizer_name: str = "gpt2",
    vocab_size: Optional[int] = None,
    cache_dir: Optional[Path | str] = None,
    num_workers: int = 0,
) -> Tuple[DataLoader[Dict[str, torch.Tensor]], PreTrainedTokenizerBase, List[DatasetRecord]]:
    """Fetch an online dataset, tokenize it, and return (dataloader, tokenizer, records)."""
    records = fetch_dataset_records(
        dataset_name=dataset_name,
        split=split,
        max_samples=max_samples,
        cache_dir=cache_dir,
    )
    tokenizer = get_tokenizer(tokenizer_name=tokenizer_name, cache_dir=cache_dir)
    dataset = OnlineCausalLMDataset(
        records=records,
        tokenizer=tokenizer,
        max_seq_len=max_seq_len,
        vocab_size=vocab_size,
    )
    loader = DataLoader(
        dataset,
        batch_size=batch_size,
        shuffle=shuffle,
        num_workers=num_workers,
        pin_memory=torch.cuda.is_available(),
    )
    return loader, tokenizer, records
