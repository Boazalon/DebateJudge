"""Judge short debates with Qwen3.5-2B, with or without the trained LoRA adapter."""

import argparse
import json
import logging
from pathlib import Path

from debatejudge import infer
from debatejudge.logging_setup import setup_logging
from debatejudge.schema import Debate, ValidationError, validate_debate
from debatejudge.train import TrainConfig

EXIT_WORDS = ("exit", "quit", "q")
HELP = """
input: the path of a .json file {"motion": ..., "turns": [{"speaker": "A", "text": ...}, ...]},
or a motion (5 to 25 words) followed by the turns A, B, A, B (50 to 110 words each), one per
line. Type exit to leave.

launch (needs a CUDA GPU, for example a Colab T4):
  python -m debatejudge.cli --mode base
  python -m debatejudge.cli --mode adapter --adapter results/final/adapter

tests (no GPU needed):
  uv run pytest
"""

log = logging.getLogger(__name__)


def debate_from(motion: str, texts: list[str]) -> Debate:
    return validate_debate({"motion": motion,
                            "turns": [{"speaker": s, "text": t} for s, t in zip("ABAB", texts)]})


def as_dict(debate: Debate) -> dict:
    return {"motion": debate.motion,
            "turns": [{"speaker": t.speaker, "text": t.text} for t in debate.turns]}


def _read_debate() -> Debate | None:
    """One debate from the keyboard or a file; None to leave."""
    first = input("\nmotion, or a .json file, or exit: ").strip()
    if first.lower() in EXIT_WORDS:
        return None
    if first.endswith(".json"):
        return validate_debate(json.loads(Path(first).read_text(encoding="utf-8")))
    return debate_from(first, [input(f"T{n} {s}: ").strip() for n, s in enumerate("ABAB", 1)])


def _show(result: infer.Result) -> None:
    print(result.raw)
    if result.parsed.value is None:
        print(f"no usable answer: {'; '.join(result.parsed.errors)}")
    else:
        print(f"winner: {result.parsed.value.winner}")
        if not result.parsed.strict_valid:
            print(f"format problems: {'; '.join(result.parsed.errors)}")
    print(f"elapsed: {result.seconds:.1f} s")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m debatejudge.cli", description=__doc__,
                                     epilog=HELP,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=infer.MODES, required=True)
    parser.add_argument("--adapter", type=Path, help="adapter directory (adapter mode)")
    parser.add_argument("--prompt", type=Path, help="default: the prompt chosen on validation")
    arguments = parser.parse_args(argv)
    setup_logging()

    print(f"base model: {TrainConfig().model} @ {TrainConfig().revision}")
    print(f"mode: {arguments.mode}")
    if arguments.adapter:
        print(f"adapter: {arguments.adapter.resolve()}")
    try:
        judge = infer.load_judge(arguments.mode, arguments.adapter, arguments.prompt)
    except Exception as failure:  # every load failure is explained, not thrown
        print(f"could not load the model: {failure}")
        if isinstance(failure, ImportError):
            print("the model needs a CUDA GPU and the packages of requirements-colab.txt")
        log.debug("load failure", exc_info=True)
        return 1

    while True:
        try:
            debate = _read_debate()
            if debate is None:
                return 0
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        except (ValidationError, ValueError, OSError) as failure:
            print(f"invalid input: {failure}")
            continue
        try:
            result = judge.judge(debate)
        except Exception as failure:
            log.exception("inference failed")
            print(f"inference failed: {failure}")
            continue
        log.info("judged in %.1f seconds", result.seconds)
        _show(result)


if __name__ == "__main__":
    raise SystemExit(main())
