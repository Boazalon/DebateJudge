"""Winner accuracy of the base model and of the adapter, on identical inputs and settings.

  baseline --out DIR            base model on validation with each prompt; records the choice
  select   --run DIR --out DIR  checkpoints of a training run on validation; keeps the best
  test     --run DIR --out DIR  the chosen adapter and the base model on the frozen test, once
"""

import argparse
import gc
import hashlib
import json
import logging
import shutil
import sys
import time
from collections import Counter
from pathlib import Path

from debatejudge import infer, train
from debatejudge.dataset import Example, blind_id, load_split
from debatejudge.logging_setup import setup_logging
from debatejudge.schema import validate_debate
from debatejudge.train_checks import REQUIRED_FILES

SPLITS = train.ROOT / "data" / "splits"
PROMPTS = ("student.txt", "student_v2.txt")  # the candidates, compared on validation only

logger = logging.getLogger(__name__)


def _write(path: Path, content: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _free() -> None:
    """Release the previous model's GPU memory before the next one is loaded."""
    gc.collect()
    if torch := sys.modules.get("torch"):
        torch.cuda.empty_cache()


def predict(judge: infer.Judge, examples: list[Example]) -> list[dict]:
    """One row per example. A failure or an unusable answer is a wrong answer, never left out."""
    rows = []
    for number, example in enumerate(examples, 1):
        started = time.perf_counter()
        try:
            result = judge.judge(validate_debate(example.debate))
            raw, seconds, errors = result.raw, result.seconds, result.parsed.errors
            winner = result.parsed.value.winner if result.parsed.value else None
            strict = result.parsed.strict_valid
        except Exception as failure:
            logger.exception("inference failed")
            raw, winner, strict, errors = "", None, False, [f"{type(failure).__name__}: {failure}"]
            seconds = time.perf_counter() - started
        rows.append({"id": blind_id(example.example_id), "debate": example.debate,
                     "expected": example.expected, "output": raw, "winner": winner,
                     "correct": winner == example.expected["winner"], "strict_valid": strict,
                     "errors": errors, "seconds": round(seconds, 3)})
        logger.info("%d/%d %s: %s", number, len(examples), rows[-1]["id"],
                    "correct" if rows[-1]["correct"] else "wrong")
    return rows


def score(rows: list[dict]) -> dict:
    by_gold = {}
    for side in "AB":
        gold = [r for r in rows if r["expected"]["winner"] == side]
        by_gold[side] = f"{sum(r['correct'] for r in gold)}/{len(gold)}"
    return {
        "examples": len(rows),
        "correct": sum(r["correct"] for r in rows),
        "accuracy": sum(r["correct"] for r in rows) / len(rows),
        "correct_by_gold_winner": by_gold,
        "predicted": dict(Counter(r["winner"] or "none" for r in rows)),
        "strict_format": sum(r["strict_valid"] for r in rows),
        "unusable": sum(r["winner"] is None for r in rows),
        "failed": [r["id"] for r in rows if not r["correct"]],
        "seconds_per_example": round(sum(r["seconds"] for r in rows) / len(rows), 2),
    }


def _rank(summary: dict) -> tuple[int, int]:
    return summary["correct"], summary["strict_format"]


def _run(mode: str, adapter: Path | None, prompt: Path, data: Path) -> dict:
    judge = infer.load_judge(mode, adapter, prompt)
    rows = predict(judge, load_split(data))
    result = {"info": judge.info, "prompt": prompt.name, "prompt_sha256": _sha(prompt),
              "data": data.name, "data_sha256": _sha(data), "summary": score(rows),
              "examples": rows}
    del judge
    _free()
    return result


def baseline(splits: Path, out: Path) -> str:
    """The baseline prompt: the candidate with the best validation result of the base model."""
    summaries = {}
    for name in PROMPTS:
        prompt = infer.DEFAULT_PROMPT.with_name(name)
        result = _run("base", None, prompt, splits / "validation.jsonl")
        _write(out / f"validation_base_{prompt.stem}.json", result)
        summaries[name] = result["summary"]
    chosen = max(PROMPTS, key=lambda name: _rank(summaries[name]))  # a tie keeps the first
    _write(out / "prompt_choice.json", {
        "prompt": chosen, "sha256": _sha(infer.DEFAULT_PROMPT.with_name(chosen)),
        "chosen_on": "validation", "generation": infer.GENERATION,
        "model": train.TrainConfig().model, "revision": train.TrainConfig().revision,
        "validation": summaries})
    print(f"chosen prompt: {chosen}")
    return chosen


def select(splits: Path, run: Path, out: Path) -> Path:
    """Keep the checkpoint with the best validation result as <run>/selected."""
    checkpoints = sorted((run / "trainer").glob("checkpoint-*"),
                         key=lambda p: int(p.name.split("-")[1]))
    # The last checkpoint holds the weights of the final adapter; a tie keeps the later one.
    candidates = [run / "adapter", *reversed(checkpoints[:-1])]
    summaries = {}
    for adapter in candidates:
        result = _run("adapter", adapter, infer.resolve_prompt(adapter, None),
                      splits / "validation.jsonl")
        _write(out / f"validation_{adapter.name}.json", result)
        summaries[adapter.name] = result["summary"]
    best = max(candidates, key=lambda p: _rank(summaries[p.name]))
    shutil.copytree(run / "adapter", run / "selected", dirs_exist_ok=True)
    for name in REQUIRED_FILES:  # a checkpoint adds only its own weights and configuration
        shutil.copyfile(best / name, run / "selected" / name)
    _write(out / "selection.json", {"selected": best.name, "chosen_on": "validation",
                                    "validation": summaries})
    print(f"selected adapter: {best.name}")
    return run / "selected"


def _check_frozen(splits: Path) -> None:
    sums = dict(reversed(line.split()) for line in
                (splits / "SHA256SUMS").read_text(encoding="utf-8").splitlines())
    if sums.get("test.jsonl") != _sha(splits / "test.jsonl"):
        raise ValueError("test.jsonl differs from the frozen hash in SHA256SUMS")


def test(splits: Path, adapter: Path, prompt: Path, out: Path) -> dict:
    target = out / "test_comparison.json"
    if target.exists():
        raise ValueError(f"the test was already run: {target}")
    _check_frozen(splits)
    runs = {"base": _run("base", None, prompt, splits / "test.jsonl"),
            "adapter": _run("adapter", adapter, prompt, splits / "test.jsonl")}
    pairs = list(zip(runs["base"]["examples"], runs["adapter"]["examples"], strict=True))
    changes = {"improved": sum(a["correct"] and not b["correct"] for b, a in pairs),
               "regressed": sum(b["correct"] and not a["correct"] for b, a in pairs),
               "same": sum(a["correct"] == b["correct"] for b, a in pairs)}
    report = adapter.parent / "report.json"
    training = train.load_report(report) if report.is_file() else {}
    comparison = {
        "summary": {"base": runs["base"]["summary"], "adapter": runs["adapter"]["summary"],
                    "changes": changes,
                    "training_seconds": training.get("seconds", {}).get("training")},
        "settings": {name: {k: v for k, v in r.items() if k not in ("examples", "summary")}
                     for name, r in runs.items()},
        "adapter_files": train.hash_files(adapter),
        "labels": "AI-reviewed, not human ground truth (docs/dataset_status.md)",
        "examples": [{"id": b["id"], "debate": b["debate"], "expected": b["expected"],
                      "base": b, "adapter": a} for b, a in pairs]}
    for item in comparison["examples"]:
        for name in runs:
            item[name] = {k: v for k, v in item[name].items()
                          if k not in ("id", "debate", "expected")}
    _write(target, comparison)
    text = render(comparison)
    (out / "test_report.md").write_text(text, encoding="utf-8")
    print(text)
    return comparison


def render(comparison: dict) -> str:
    """Every test input with its expected output and both predictions, then the summary."""
    lines = ["# Test comparison", "", f"Labels: {comparison['labels']}."]
    for item in comparison["examples"]:
        lines += ["", f"## {item['id']}", "", f"**Motion:** {item['debate']['motion']}", ""]
        lines += [f"- T{n} {t['speaker']}: {t['text']}"
                  for n, t in enumerate(item["debate"]["turns"], 1)]
        lines += ["", f"**Expected:** `{json.dumps(item['expected'], ensure_ascii=False)}`"]
        for name in ("base", "adapter"):
            answer = item[name]
            lines += ["", f"**{name}** ({'correct' if answer['correct'] else 'wrong'}, "
                          f"{answer['seconds']} s): `{answer['output']}`"]
    summary = comparison["summary"]
    lines += ["", "## Summary", ""]
    for name in ("base", "adapter"):
        s = summary[name]
        lines.append(
            f"- **{name}:** {s['correct']}/{s['examples']} correct ({s['accuracy']:.0%}); gold A "
            f"{s['correct_by_gold_winner']['A']}, gold B {s['correct_by_gold_winner']['B']}; "
            f"strict format {s['strict_format']}; unusable {s['unusable']}; "
            f"{s['seconds_per_example']} s per example; failed: {', '.join(s['failed']) or '-'}")
    changes = summary["changes"]
    info = comparison["settings"]["base"]["info"]
    hardware = info.get("environment", {}).get("gpu", info.get("gpu"))
    lines += [f"- improved {changes['improved']}, regressed {changes['regressed']}, "
              f"same {changes['same']}",
              f"- hardware: {hardware}",
              f"- training time: {summary['training_seconds']} s"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m debatejudge.evaluate", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["baseline", "select", "test"])
    parser.add_argument("--run", type=Path, help="training run directory (select, test)")
    parser.add_argument("--out", type=Path, required=True, help="where results are written")
    arguments = parser.parse_args(argv)
    if arguments.command != "baseline" and not arguments.run:
        parser.error(f"{arguments.command} needs --run")
    setup_logging()
    try:
        if arguments.command == "baseline":
            baseline(SPLITS, arguments.out)
        elif arguments.command == "select":
            select(SPLITS, arguments.run, arguments.out)
        else:
            selected = arguments.run / "selected"
            test(SPLITS, selected, infer.resolve_prompt(selected, None), arguments.out)
    except Exception as failure:
        logger.exception("%s failed: %s", arguments.command, failure)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
