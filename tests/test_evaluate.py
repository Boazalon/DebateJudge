"""Prompt choice, checkpoint choice and the one test comparison, with fake models."""

import hashlib
import json

import pytest
from pilot_fakes import judge_reply
from test_final_review import example

from debatejudge import evaluate, infer
from debatejudge.dataset import save_split


def judge_of(*replies):
    queue = list(replies)

    def generate(messages):
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return infer.Judge(generate, infer.DEFAULT_PROMPT, {"gpu": "Tesla T4"})


def loader(monkeypatch, choose):
    """load_judge replaced by `choose(mode, adapter, prompt)`, which returns the replies."""
    monkeypatch.setattr(infer, "load_judge",
                        lambda mode, adapter=None, prompt=None: judge_of(
                            *choose(mode, adapter, prompt)))


@pytest.fixture
def splits(tmp_path):
    for split in ("validation", "test"):
        save_split(tmp_path / f"{split}.jsonl",
                   [example(split, n, review_status="accepted") for n in (1, 2)])
    digest = hashlib.sha256((tmp_path / "test.jsonl").read_bytes()).hexdigest()
    (tmp_path / "SHA256SUMS").write_text(f"{digest}  test.jsonl\n")
    return tmp_path


def test_an_unusable_answer_and_an_error_stay_in_the_denominator():
    rows = evaluate.predict(judge_of(judge_reply("A"), "nonsense", RuntimeError("boom")),
                            [example("validation", n) for n in (1, 2, 3)])
    summary = evaluate.score(rows)

    assert (summary["examples"], summary["correct"], summary["unusable"]) == (3, 1, 2)
    assert summary["accuracy"] == pytest.approx(1 / 3)


def test_the_prompt_is_chosen_on_validation(monkeypatch, splits, tmp_path):
    out = tmp_path / "out"
    loader(monkeypatch, lambda mode, adapter, prompt: [judge_reply(
        "A" if prompt.name == "student_v2.txt" else "B")] * 3)

    evaluate.baseline(splits, out)

    assert json.loads((out / "prompt_choice.json").read_text())["prompt"] == "student_v2.txt"


def test_the_checkpoint_is_chosen_on_validation_and_copied(monkeypatch, splits, tmp_path):
    run = tmp_path / "run"
    for name in ("trainer/checkpoint-50", "trainer/checkpoint-75", "adapter"):
        (run / name).mkdir(parents=True)
        (run / name / "adapter_config.json").write_text(name)
        (run / name / "adapter_model.safetensors").write_text(name)
    (run / "adapter" / "prompt.txt").write_text("trained prompt")
    loader(monkeypatch, lambda mode, adapter, prompt: [judge_reply(
        "A" if adapter.name == "checkpoint-50" else "B")] * 3)
    # the last checkpoint is the final adapter and is not evaluated twice

    evaluate.select(splits, run, tmp_path / "out")

    assert (run / "selected" / "adapter_config.json").read_text() == "trainer/checkpoint-50"
    assert (run / "selected" / "prompt.txt").read_text() == "trained prompt"
    assert not (tmp_path / "out" / "validation_checkpoint-75.json").exists()


def compare(monkeypatch, splits, tmp_path):
    loader(monkeypatch, lambda mode, adapter, prompt: [judge_reply(
        "B" if mode == "base" else "A")] * 3)
    (tmp_path / "selected").mkdir(exist_ok=True)
    evaluate.test(splits, tmp_path / "selected", infer.DEFAULT_PROMPT, tmp_path / "out")


def test_both_models_answer_the_same_test_inputs_and_the_summary_compares_them(
        monkeypatch, splits, tmp_path, capsys):
    compare(monkeypatch, splits, tmp_path)

    saved = json.loads((tmp_path / "out" / "test_comparison.json").read_text())
    assert saved["summary"]["base"]["correct"] == 0
    assert saved["summary"]["adapter"]["correct"] == 2
    assert saved["summary"]["changes"] == {"improved": 2, "regressed": 0, "same": 0}
    assert len(saved["examples"]) == 2 and saved["examples"][0]["expected"]["winner"] == "A"
    printed = capsys.readouterr().out
    assert "improved 2" in printed and "Schools should abolish" in printed


def test_the_test_split_is_run_only_once(monkeypatch, splits, tmp_path):
    compare(monkeypatch, splits, tmp_path)

    with pytest.raises(ValueError, match="already"):
        compare(monkeypatch, splits, tmp_path)


def test_a_changed_test_file_is_refused(monkeypatch, splits, tmp_path):
    (splits / "test.jsonl").write_text((splits / "test.jsonl").read_text() + "\n")

    with pytest.raises(ValueError, match="frozen"):
        compare(monkeypatch, splits, tmp_path)
