"""Train a LoRA adapter on reviewed debates and prove that it was trained, saved and reloads.

  python -m debatejudge.train run --out DIR      train, save the adapter and a report (GPU)
                                  [--data FILE]  default: the frozen train split
                                  [--prompt F]   the prompt chosen on validation
  python -m debatejudge.train verify --out DIR   reload the adapter in a new process (GPU)

Both commands exit with 1 and list the problems when a check fails. Torch and Unsloth are
imported only by the functions that need the GPU, so everything else is tested offline.
"""

import argparse
import hashlib
import json
import logging
import math
import os
import platform
import shutil
import subprocess
import time
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from debatejudge.dataset import Example, load_split
from debatejudge.logging_setup import setup_logging
from debatejudge.prompt import SYSTEM_PROMPT_PATH, build_messages
from debatejudge.schema import OUTPUT_KEYS, validate_debate
from debatejudge.train_checks import (
    IGNORED_LABEL,
    REQUIRED_FILES,
    StepRecord,
    check_adapter_files,
    check_labels,
    check_lora,
    check_probe,
    check_steps,
    hash_files,
    largest_diff,
)

ROOT = Path(__file__).resolve().parents[2]
PILOT_PATH = ROOT / "data" / "pilot_reviewed.jsonl"
TRAIN_PATH = ROOT / "data" / "splits" / "train.jsonl"
MAX_SKIPPED_SHARE = 0.05  # optimizer steps that the loss scaler may drop (docs/plan.md, stage 7)
PACKAGES = ("torch", "transformers", "unsloth", "unsloth_zoo", "trl", "peft", "accelerate",
            "datasets", "tokenizers", "triton", "xformers")
PROBE_EXAMPLES = 2
PROBE_POSITIONS = 8  # the last tokens of a full example; whole logits would be huge

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TrainConfig:
    model: str = "Qwen/Qwen3.5-2B"
    revision: str = "15852e8c16360a2fea060d615a32b45270f8a8fc"
    rank: int = 16
    alpha: int = 16
    dropout: float = 0.0
    # 18 of the 24 layers use linear attention without q/k/v/o_proj; the MLP targets reach them.
    targets: tuple[str, ...] = ("q_proj", "k_proj", "v_proj", "o_proj",
                                "gate_proj", "up_proj", "down_proj")
    batch_size: int = 1
    accumulation: int = 4
    max_steps: int = 75  # 3 epochs of 100 debates
    save_steps: int = 25  # one checkpoint per epoch, the last two are kept
    warmup_steps: int = 5
    learning_rate: float = 2e-4
    weight_decay: float = 0.001
    max_length: int = 2048
    seed: int = 3407


# Data

def load_examples(path: Path) -> list[Example]:
    """Reviewed training examples only; anything else in the file is an error."""
    examples = load_split(path)
    if not examples:
        raise ValueError(f"no examples in {path}")
    if bad := [e.example_id for e in examples
               if e.split != "train" or e.review_status not in ("accepted", "corrected")]:
        raise ValueError(f"not reviewed training examples: {', '.join(bad)}")
    return examples


def answer_text(example: Example) -> str:
    return json.dumps({key: example.expected[key] for key in OUTPUT_KEYS}, ensure_ascii=False)


def prompt_ids(tokenizer, example: Example, prompt: Path | None = None) -> list[int]:
    """The exact tokens that inference feeds the model before it answers."""
    text = tokenizer.apply_chat_template(
        build_messages(validate_debate(example.debate), prompt),
        tokenize=False, add_generation_prompt=True, enable_thinking=False)
    return list(tokenizer(text, add_special_tokens=False)["input_ids"])


def encode_example(tokenizer, example: Example, max_length: int,
                   system_prompt: Path | None = None) -> dict[str, list[int]]:
    prompt = prompt_ids(tokenizer, example, system_prompt)
    answer = [*tokenizer(answer_text(example), add_special_tokens=False)["input_ids"],
              tokenizer.eos_token_id]
    size = len(prompt) + len(answer)
    if size > max_length:
        raise ValueError(f"{example.example_id} has {size} tokens, more than {max_length}")
    return {"input_ids": prompt + answer, "attention_mask": [1] * size,
            "labels": [IGNORED_LABEL] * len(prompt) + answer}


def batch_problems(batches: Iterable[dict], tokenizer, examples: list[Example],
                   max_length: int, prompt: Path | None = None) -> list[str]:
    """Check the rows that the trainer really yields, not the ones that were prepared."""
    waiting = {tuple(encode_example(tokenizer, e, max_length, prompt)["input_ids"]): e
               for e in examples}
    problems = []
    for batch in batches:
        for inputs, labels in zip(batch["input_ids"], batch["labels"]):
            example = waiting.pop(tuple(inputs), None)
            if example is None:
                problems.append("a batch matches no example")
                continue
            problems += [f"{example.example_id}: {p}" for p in check_labels(
                {"input_ids": inputs, "labels": labels}, tokenizer,
                prompt_ids(tokenizer, example, prompt), answer_text(example))]
    return problems + [f"{e.example_id} never reached the trainer" for e in waiting.values()]


# Report

def run_problems(*, config: TrainConfig, layers: int, steps: list[StepRecord],
                 b_norms: dict[str, float], trainable: list[str], batch_problems: list[str],
                 adapter_files: dict[str, str]) -> list[str]:
    return [
        *batch_problems,
        *check_steps(steps, config.max_steps, int(config.max_steps * MAX_SKIPPED_SHARE)),
        *check_lora(b_norms, trainable, config.targets, layers),
        *(f"{name} was not saved" for name in REQUIRED_FILES if name not in adapter_files),
    ]


def _json_safe(value):
    """NaN and infinity are not JSON; they are written as text."""
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def save_report(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_json_safe(report), indent=2, ensure_ascii=False, allow_nan=False)
                    + "\n", encoding="utf-8")


def load_report(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _version_of(package: str) -> str | None:
    try:
        return version(package)
    except PackageNotFoundError:
        return None


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _environment() -> dict:
    import torch

    commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"],
                            capture_output=True, text=True, check=False).stdout.strip()
    return {
        "gpu": torch.cuda.get_device_name(0),
        "gpu_memory_gb": round(torch.cuda.get_device_properties(0).total_memory / 2**30, 2),
        "python": platform.python_version(),
        "packages": {name: _version_of(name) for name in PACKAGES},
        "commit": commit,
        "unsloth_variables": {k: v for k, v in os.environ.items() if k.startswith("UNSLOTH_")},
    }


# GPU

def _require_gpu() -> None:
    import torch

    if not torch.cuda.is_available():
        raise RuntimeError("no CUDA GPU: in Colab choose Runtime > Change runtime type > T4 GPU")


def _load_base(config: TrainConfig):
    from unsloth import FastLanguageModel

    model, processor = FastLanguageModel.from_pretrained(
        model_name=config.model,
        revision=config.revision,
        use_exact_model_name=True,  # else Unsloth may load its own mirror and drop the revision
        max_seq_length=config.max_length,
        load_in_4bit=False,
        load_in_16bit=True,
    )
    loaded = getattr(model.config, "_commit_hash", None)
    if loaded not in (None, config.revision):
        raise RuntimeError(f"loaded revision {loaded}, expected {config.revision}")
    # The checkpoint is multimodal, so this is a processor; training needs its text tokenizer.
    return model, getattr(processor, "tokenizer", processor)


def _probe(model, rows: list[list[int]]) -> list:
    """Logits at the last positions of each row, in evaluation mode."""
    import torch

    previous = os.environ.get("UNSLOTH_RETURN_LOGITS")
    os.environ["UNSLOTH_RETURN_LOGITS"] = "1"  # Unsloth may otherwise drop them to save memory
    model.eval()
    try:
        with torch.no_grad():
            return [model(input_ids=torch.tensor([row], device=model.device))
                    .logits[0, -PROBE_POSITIONS:].float().cpu() for row in rows]
    finally:
        if previous is None:
            del os.environ["UNSLOTH_RETURN_LOGITS"]
        else:
            os.environ["UNSLOTH_RETURN_LOGITS"] = previous


def _logit_diff(first: list, second: list) -> float:
    return largest_diff([(a - b).abs().max().item() for a, b in zip(first, second, strict=True)])


def _collate(rows: list[dict]) -> dict:
    import torch

    if len(rows) != 1:
        raise ValueError("batches are not padded, so the batch size must be 1")
    return {key: torch.tensor([rows[0][key]])
            for key in ("input_ids", "attention_mask", "labels")}


def _step_recorder(steps: list[StepRecord]):
    from transformers import TrainerCallback

    class StepRecorder(TrainerCallback):
        accelerator = None  # set once the trainer exists
        skipped = False

        def on_optimizer_step(self, args, state, control, **kwargs):
            self.skipped = self.accelerator.optimizer_step_was_skipped

        def on_log(self, args, state, control, logs=None, **kwargs):
            if not logs or "loss" not in logs:  # the summary at the end has no "loss"
                return
            scaler = self.accelerator.scaler
            steps.append(StepRecord(state.global_step, logs["loss"], logs.get("grad_norm"),
                                    self.skipped, scaler.get_scale() if scaler else None))
            logger.info("step %d: %s", state.global_step, steps[-1])

    return StepRecorder()


def _build_trainer(model, tokenizer, rows: list[dict], config: TrainConfig, out: Path,
                   steps: list[StepRecord]):
    from datasets import Dataset
    from trl import SFTConfig, SFTTrainer

    recorder = _step_recorder(steps)
    trainer = SFTTrainer(
        model=model,
        processing_class=tokenizer,
        train_dataset=Dataset.from_list(rows),
        data_collator=_collate,
        callbacks=[recorder],
        args=SFTConfig(
            output_dir=str(out / "trainer"),
            per_device_train_batch_size=config.batch_size,
            gradient_accumulation_steps=config.accumulation,
            max_steps=config.max_steps,
            warmup_steps=config.warmup_steps,
            learning_rate=config.learning_rate,
            weight_decay=config.weight_decay,
            lr_scheduler_type="linear",
            optim="adamw_torch",
            # Unsloth picks the precision: on a T4 it computes Qwen3.5 in float32 by itself.
            fp16=False,
            bf16=False,
            logging_steps=1,
            logging_nan_inf_filter=False,  # the default replaces a NaN loss by an average
            save_strategy="steps",
            save_steps=config.save_steps,
            save_total_limit=2,
            report_to="none",
            seed=config.seed,
            max_length=config.max_length,
            remove_unused_columns=False,
            dataset_kwargs={"skip_prepare_dataset": True},  # already tokenized and labelled
        ),
    )
    recorder.accelerator = trainer.accelerator
    return trainer


def _pin_base(adapter: Path, config: TrainConfig) -> None:
    """Record the exact base in the adapter itself; PEFT leaves the revision empty."""
    path = adapter / "adapter_config.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved |= {"base_model_name_or_path": config.model, "revision": config.revision}
    path.write_text(json.dumps(saved, indent=2) + "\n", encoding="utf-8")


def _save_adapter(model, tokenizer, adapter: Path, config: TrainConfig,
                  prompt: Path) -> dict[str, str]:
    model.save_pretrained(adapter)
    tokenizer.save_pretrained(adapter)
    _pin_base(adapter, config)
    shutil.copyfile(prompt, adapter / "prompt.txt")  # inference must use the same prompt
    return hash_files(adapter)


def _lora_state(model) -> tuple[dict[str, float], list[str]]:
    """The norm of every LoRA B matrix, and the names of all trainable parameters."""
    b_norms = {name.split(".lora_B.")[0]: parameter.detach().float().norm().item()
               for name, parameter in model.named_parameters() if ".lora_B." in name}
    return b_norms, [name for name, p in model.named_parameters() if p.requires_grad]


def _text_layers(model) -> int:
    return model.config.get_text_config().num_hidden_layers


def train_adapter(config: TrainConfig, data: Path, out: Path, prompt: Path) -> dict:
    """Train, save and describe one adapter. The report lists every failed check."""
    _require_gpu()
    from unsloth import FastLanguageModel  # must be imported before trl and transformers

    import torch

    started = time.perf_counter()
    environment = _environment()
    logger.info("environment: %s", environment)
    examples = load_examples(data)
    model, tokenizer = _load_base(config)
    rows = [encode_example(tokenizer, e, config.max_length, prompt) for e in examples]
    lengths = [len(row["input_ids"]) for row in rows]
    logger.info("%d examples, %d to %d tokens", len(rows), min(lengths), max(lengths))

    model = FastLanguageModel.get_peft_model(
        model, r=config.rank, lora_alpha=config.alpha, lora_dropout=config.dropout,
        target_modules=list(config.targets), bias="none",
        use_gradient_checkpointing="unsloth", random_state=config.seed)
    steps: list[StepRecord] = []
    trainer = _build_trainer(model, tokenizer, rows, config, out, steps)
    found = batch_problems(({k: v.tolist() for k, v in batch.items()}
                            for batch in trainer.get_train_dataloader()),
                           tokenizer, examples, config.max_length, prompt)
    if found:
        raise RuntimeError(f"wrong labels, nothing was trained: {found}")

    setup_seconds = time.perf_counter() - started
    logger.info("training %d steps; the first one also compiles kernels", config.max_steps)
    training_started = time.perf_counter()
    trainer.train()
    training_seconds = time.perf_counter() - training_started

    b_norms, trainable = _lora_state(model)
    adapter_files = _save_adapter(model, tokenizer, out / "adapter", config, prompt)
    for checkpoint in sorted((out / "trainer").glob("checkpoint-*")):
        _pin_base(checkpoint, config)
    probe_rows = [row["input_ids"] for row in rows[:PROBE_EXAMPLES]]
    torch.save({"rows": probe_rows, "logits": _probe(model, probe_rows)}, out / "probe.pt")

    problems = run_problems(
        config=config, layers=_text_layers(model), steps=steps, b_norms=b_norms,
        trainable=trainable, batch_problems=found, adapter_files=adapter_files)
    return {
        "problems": problems,
        "config": asdict(config),
        "environment": environment,
        "data": {"path": data.name, "sha256": _sha(data), "examples": len(examples),
                 "tokens": lengths},
        "prompt": prompt.name,
        "prompt_sha256": _sha(prompt),
        "parameter_dtypes": dict(Counter(
            f"{p.dtype}{' trainable' if p.requires_grad else ''}" for p in model.parameters())),
        "lora_modules": len(b_norms),
        "b_norm_range": [min(b_norms.values()), max(b_norms.values())] if b_norms else [],
        "steps": [asdict(step) for step in steps],
        "skipped_steps": [step.step for step in steps if step.skipped],
        "seconds": {"setup": round(setup_seconds, 1), "training": round(training_seconds, 1)},
        "peak_vram_gb": round(torch.cuda.max_memory_reserved() / 2**30, 2),
        "adapter_files": adapter_files,
        "process": os.getpid(),
    }


def _load_problems(model, path: Path) -> list[str]:
    """Compare the adapter inside the model with the file, tensor by tensor."""
    import torch
    from peft import get_peft_model_state_dict
    from safetensors.torch import load_file

    saved = load_file(path / "adapter_model.safetensors")
    loaded = get_peft_model_state_dict(model)
    problems = []
    if missing := sorted(saved.keys() - loaded.keys()):
        problems.append(f"saved tensors that were not loaded: {missing}")
    if unexpected := sorted(loaded.keys() - saved.keys()):
        problems.append(f"adapter tensors that are not in the file: {unexpected}")
    if bad := [k for k, t in saved.items() if not torch.isfinite(t).all()]:
        problems.append(f"saved tensors that are not finite: {bad}")
    if changed := [k for k in saved.keys() & loaded.keys()
                   if not torch.equal(saved[k].float(), loaded[k].float().cpu())]:
        problems.append(f"tensors that changed while loading: {sorted(changed)}")
    return problems


def verify_adapter(out: Path) -> dict:
    """Reload a saved adapter in this new process and compare it with the trained model."""
    report = load_report(out / "report.json")
    if "adapter_files" not in report:
        raise ValueError("the training did not finish, so there is no adapter to verify")
    config = TrainConfig(**{**report["config"], "targets": tuple(report["config"]["targets"])})
    adapter = out / "adapter"
    problems = [f"training: {p}" for p in report["problems"]]
    if report["process"] == os.getpid():
        problems.append("this is the training process, not a new one")
    broken = check_adapter_files(adapter, report["adapter_files"], config.model, config.revision)
    if broken:
        return {"problems": problems + broken}

    _require_gpu()
    model, _ = _load_base(config)
    import torch
    from peft import PeftModel

    model = PeftModel.from_pretrained(model, adapter)
    problems += _load_problems(model, adapter)
    trained = torch.load(out / "probe.pt", weights_only=True)
    reload_diff = _logit_diff(trained["logits"], _probe(model, trained["rows"]))
    with model.disable_adapter():
        base_diff = _logit_diff(trained["logits"], _probe(model, trained["rows"]))
    problems += check_probe(reload_diff, base_diff)
    return {"problems": problems, "reload_diff": reload_diff, "base_diff": base_diff,
            "environment": _environment(), "process": os.getpid()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m debatejudge.train", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["run", "verify"])
    parser.add_argument("--out", type=Path, required=True, help="directory of this run")
    parser.add_argument("--data", type=Path, default=TRAIN_PATH, help="reviewed examples (run)")
    parser.add_argument("--prompt", type=Path, default=SYSTEM_PROMPT_PATH,
                        help="system prompt chosen on validation (run)")
    arguments = parser.parse_args(argv)
    setup_logging()

    training_report = arguments.out / "report.json"
    if arguments.command == "run":
        if training_report.exists():
            logger.error("%s already holds a run; choose another --out", arguments.out)
            return 1
        path, work = training_report, lambda: train_adapter(
            TrainConfig(), arguments.data, arguments.out, arguments.prompt)
    else:
        if not training_report.exists():
            logger.error("%s has no report.json; run the training first", arguments.out)
            return 1
        path, work = arguments.out / "verify.json", lambda: verify_adapter(arguments.out)

    try:
        report = work()
    except Exception as failure:  # any failure is a result of the run and belongs in the report
        logger.exception("%s failed", arguments.command)
        report = {"problems": [f"{type(failure).__name__}: {failure}"]}
    save_report(path, report)
    for problem in report["problems"]:
        logger.error("PROBLEM: %s", problem)
    print(f"{arguments.command}: {'FAILED' if report['problems'] else 'PASSED'} ({path})")
    return 1 if report["problems"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
