"""Run the judge: the base model, or the same model with a trained LoRA adapter.

Both modes are loaded by one function with the same precision, prompt and decoding settings, so
the only difference between them is the adapter. Torch and Unsloth are imported only to load.
"""

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from debatejudge import train
from debatejudge.prompt import SYSTEM_PROMPT_PATH, build_messages
from debatejudge.schema import Debate, ParsedJudgement, parse_judgement
from debatejudge.train_checks import REQUIRED_FILES

DEFAULT_PROMPT = SYSTEM_PROMPT_PATH
CHOICE_PATH = train.ROOT / "results" / "final" / "prompt_choice.json"
# Greedy decoding, the same for every run (docs/design.md, section 10).
GENERATION = {"max_new_tokens": 320, "do_sample": False}
MODES = ("base", "adapter")

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Result:
    raw: str
    parsed: ParsedJudgement
    seconds: float


@dataclass
class Judge:
    generate: Callable[[list[dict]], str]  # chat messages to the model's reply
    prompt: Path
    info: dict  # base, mode, adapter and hardware, saved with every result

    def judge(self, debate: Debate) -> Result:
        started = time.perf_counter()
        raw = self.generate(build_messages(debate, self.prompt))
        return Result(raw, parse_judgement(raw), time.perf_counter() - started)


def resolve_prompt(adapter: Path | None, explicit: Path | None) -> Path:
    """An adapter keeps the prompt it was trained with; else the one chosen on validation."""
    if explicit:
        return explicit
    if adapter and (adapter / "prompt.txt").is_file():
        return adapter / "prompt.txt"
    if CHOICE_PATH.is_file():
        name = json.loads(CHOICE_PATH.read_text(encoding="utf-8"))["prompt"]
        return DEFAULT_PROMPT.with_name(name)
    return DEFAULT_PROMPT


def check_adapter(adapter: Path, config: train.TrainConfig) -> None:
    for name in REQUIRED_FILES:
        if not (adapter / name).is_file():
            raise ValueError(f"no adapter in {adapter}: {name} is missing")
    saved = json.loads((adapter / "adapter_config.json").read_text(encoding="utf-8"))
    if (saved.get("base_model_name_or_path"), saved.get("revision")) != (config.model,
                                                                         config.revision):
        raise ValueError(f"the adapter in {adapter} was trained on another base model")


def load_judge(mode: str, adapter: Path | None = None, prompt: Path | None = None) -> Judge:
    config = train.TrainConfig()
    if mode not in MODES:
        raise ValueError(f"the mode is one of {', '.join(MODES)}")
    if (mode == "adapter") != (adapter is not None):
        raise ValueError("adapter mode, and only it, takes an --adapter directory")
    if adapter:
        check_adapter(adapter, config)
    prompt = resolve_prompt(adapter, prompt)

    train._require_gpu()
    from unsloth import FastLanguageModel  # must be imported before transformers

    import torch

    started = time.perf_counter()
    model, tokenizer = train._load_base(config)
    if adapter:
        from peft import PeftModel

        model = PeftModel.from_pretrained(model, adapter)
    FastLanguageModel.for_inference(model)
    model.eval()

    def generate(messages: list[dict]) -> str:
        text = tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True, enable_thinking=False)
        inputs = tokenizer(text, add_special_tokens=False, return_tensors="pt").to(model.device)
        with torch.no_grad():
            output = model.generate(**inputs, **GENERATION, use_cache=True,
                                    eos_token_id=tokenizer.eos_token_id,
                                    pad_token_id=tokenizer.eos_token_id)
        return tokenizer.decode(output[0, inputs["input_ids"].shape[1]:],
                                skip_special_tokens=True).strip()

    generate([{"role": "user", "content": "Ready?"}])  # compiles kernels before anything is timed
    logger.info("loaded %s (%s) in %.0f seconds", config.model, mode,
                time.perf_counter() - started)
    info = {"model": config.model, "revision": config.revision, "mode": mode,
            "adapter": str(adapter) if adapter else None, "generation": GENERATION,
            "environment": train._environment()}
    return Judge(generate, prompt, info)
