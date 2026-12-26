"""Checks that a training run did what it claims (docs/design.md, section 10).

Pure functions on plain values: no torch and no GPU, so every failure mode is unit tested.
Each check returns the problems it found; an empty list means it passed.
"""

import hashlib
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

IGNORED_LABEL = -100
SKIP_WINDOW = 5  # the loss scale may still be settling during these first steps
MAX_RELOAD_DIFF = 0.1  # float16 noise between two processes, in logits
MIN_BASE_DIFF = 1.0  # what the adapter must change at least, in logits
REQUIRED_FILES = ("adapter_config.json", "adapter_model.safetensors")

_LAYER = re.compile(r"\.layers\.(\d+)\.")


@dataclass(frozen=True)
class StepRecord:
    step: int
    loss: float | None
    grad_norm: float | None
    skipped: bool  # the loss scaler found inf or NaN and changed no weights
    scale: float | None


def _finite(value: float | None) -> bool:
    return value is not None and math.isfinite(value)


def check_labels(batch: dict, tokenizer, prompt_ids: list[int], expected_json: str) -> list[str]:
    """One unpadded row as the trainer receives it: loss on the answer and end token only."""
    inputs, labels = list(batch["input_ids"]), list(batch["labels"])
    size, problems = len(prompt_ids), []
    if inputs[:size] != prompt_ids:
        problems.append("the prefix differs from the inference prompt")
    if any(label != IGNORED_LABEL for label in labels[:size]):
        problems.append("a prompt token has a label")
    answer = labels[size:]
    if any(label not in (IGNORED_LABEL, token) for label, token in zip(answer, inputs[size:])):
        problems.append("a label differs from its input token")
    kept = [label for label in answer if label != IGNORED_LABEL]
    decoded = tokenizer.decode(kept, skip_special_tokens=False)
    if len(kept) != len(answer) or decoded != expected_json + tokenizer.eos_token:
        problems.append("the labelled tokens are not exactly the answer and the end token")
    return problems


def check_steps(steps: list[StepRecord], planned: int, allowed_skips: int = 0) -> list[str]:
    problems = []
    if len(steps) != planned:
        problems.append(f"{len(steps)} steps logged, {planned} planned")
    if bad := [s.step for s in steps if not _finite(s.loss)]:
        problems.append(f"loss is not finite at steps {bad}")
    late = [s.step for s in steps if s.skipped and s.step > SKIP_WINDOW]
    if len(late) > allowed_skips:
        problems.append(f"optimizer steps skipped after step {SKIP_WINDOW}: {late}")
    if bad := [s.step for s in steps if not s.skipped and not _finite(s.grad_norm)]:
        problems.append(f"gradient is not finite at applied steps {bad}")
    return problems


def check_lora(b_norms: dict[str, float], trainable: list[str], targets: tuple[str, ...],
               layers: int) -> list[str]:
    """`b_norms` maps each LoRA module to the norm of its B matrix, which starts at zero."""
    problems = []
    if other := [n for n in trainable if "lora_" not in n]:
        problems.append(f"trainable parameters outside LoRA: {other}")
    if vision := [n for n in trainable if "visual" in n]:
        problems.append(f"trainable vision parameters: {vision}")
    if unused := [t for t in targets if not any(n.endswith(f".{t}") for n in b_norms)]:
        problems.append(f"targets that matched no module: {unused}")
    covered = {int(found[1]) for n in b_norms if (found := _LAYER.search(n))}
    if absent := sorted(set(range(layers)) - covered):
        problems.append(f"layers without LoRA: {absent}")
    if stuck := [n for n, norm in b_norms.items() if not _finite(norm) or norm == 0]:
        problems.append(f"LoRA B matrices that are zero or not finite: {stuck}")
    return problems


def hash_files(path: Path) -> dict[str, str]:
    """SHA-256 of every file in the adapter directory."""
    return {f.name: hashlib.sha256(f.read_bytes()).hexdigest()
            for f in sorted(path.iterdir()) if f.is_file()}


def check_adapter_files(path: Path, recorded: dict[str, str], base: str,
                        revision: str) -> list[str]:
    current, problems = hash_files(path), []
    for name in sorted({*recorded, *REQUIRED_FILES}):
        if name not in current:
            problems.append(f"{name} is missing")
        elif current[name] != recorded.get(name):
            problems.append(f"{name} changed after training")
    if "adapter_config.json" in current:
        config = json.loads((path / "adapter_config.json").read_text(encoding="utf-8"))
        for key, wanted in (("base_model_name_or_path", base), ("revision", revision)):
            if config.get(key) != wanted:
                problems.append(f"adapter_config.json: {key} is {config.get(key)}, not {wanted}")
    return problems


def largest_diff(diffs: list[float]) -> float:
    """The largest difference, or NaN if any is not finite: `max` alone can hide a NaN."""
    return max(diffs) if diffs and all(map(math.isfinite, diffs)) else math.nan


def check_probe(reload_diff: float, base_diff: float) -> list[str]:
    """Largest logit differences of the reloaded adapter to the trained model and to the base."""
    problems = []
    if not (_finite(reload_diff) and reload_diff <= MAX_RELOAD_DIFF):
        problems.append(f"reloaded logits differ from the trained model by {reload_diff:.4g}")
    if not (_finite(base_diff) and base_diff >= MIN_BASE_DIFF):
        problems.append("logits with the adapter disabled must differ by a finite "
                        f"{MIN_BASE_DIFF:g} or more, got {base_diff:.4g}")
    return problems
