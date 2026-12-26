import json
import math
from dataclasses import replace

import pytest
from training_fakes import FakeTokenizer

from debatejudge.dataset import load_split, save_split
from debatejudge.prompt import build_messages
from debatejudge.schema import validate_debate
from debatejudge.train import (
    PILOT_PATH,
    TrainConfig,
    answer_text,
    batch_problems,
    encode_example,
    load_examples,
    load_report,
    main,
    run_problems,
    save_report,
)
from debatejudge.train_checks import StepRecord, check_labels

TOKENIZER = FakeTokenizer()
EXAMPLES = load_split(PILOT_PATH)


def encode(example=EXAMPLES[0], max_length=100_000):
    return encode_example(TOKENIZER, example, max_length)


# Data

def test_the_reviewed_pilot_is_the_training_data():
    examples = load_examples(PILOT_PATH)
    assert len(examples) == 12
    assert {e.review_status for e in examples} <= {"accepted", "corrected"}


@pytest.mark.parametrize("change", [{"review_status": "pending"}, {"split": "test"}])
def test_unreviewed_and_held_out_examples_are_refused(tmp_path, change):
    path = tmp_path / "data.jsonl"
    save_split(path, [EXAMPLES[0], replace(EXAMPLES[1], **change)])
    with pytest.raises(ValueError, match=EXAMPLES[1].example_id):
        load_examples(path)


def test_an_empty_or_missing_file_is_refused(tmp_path):
    with pytest.raises(ValueError, match="no examples"):
        load_examples(tmp_path / "absent.jsonl")


# Encoding

def test_every_pilot_example_is_labelled_on_its_answer_only():
    for example in EXAMPLES:
        row = encode(example)
        prompt = TOKENIZER.apply_chat_template(
            build_messages(validate_debate(example.debate)),
            tokenize=False, add_generation_prompt=True, enable_thinking=False)
        prompt_ids = TOKENIZER(prompt, add_special_tokens=False)["input_ids"]
        assert check_labels(row, TOKENIZER, prompt_ids, answer_text(example)) == []


def test_the_answer_is_bare_json_in_the_output_key_order():
    shuffled = dict(reversed(EXAMPLES[0].expected.items()))
    text = answer_text(replace(EXAMPLES[0], expected=shuffled))
    assert list(json.loads(text)) == ["decisive_clash", "reasoning", "winner"]


def test_the_review_data_never_reaches_the_prompt():
    row = encode(replace(EXAMPLES[0], note="SECRET NOTE", blueprint={"flaw": "SECRET FLAW"}))
    assert "SECRET" not in TOKENIZER.decode(row["input_ids"], skip_special_tokens=False)


def test_an_example_that_does_not_fit_is_refused_and_not_truncated():
    size = len(encode()["input_ids"])
    assert len(encode(max_length=size)["input_ids"]) == size
    with pytest.raises(ValueError, match=EXAMPLES[0].example_id):
        encode(max_length=size - 1)


def test_training_uses_the_chosen_prompt(tmp_path):
    path = tmp_path / "other.txt"
    path.write_text("ANOTHER PROMPT", encoding="utf-8")
    row = encode_example(TOKENIZER, EXAMPLES[0], 100_000, path)

    assert "ANOTHER PROMPT" in TOKENIZER.decode(row["input_ids"], skip_special_tokens=False)
    assert batch_problems(as_batches([row]), TOKENIZER, EXAMPLES[:1], 100_000, path) == []


def test_the_default_data_is_the_frozen_train_split(tmp_path, monkeypatch):
    seen = {}

    def fake(config, data, out, prompt):
        seen.update(data=data, prompt=prompt)
        return {"problems": []}

    monkeypatch.setattr("debatejudge.train.train_adapter", fake)
    assert main(["run", "--out", str(tmp_path)]) == 0
    assert seen["data"].parts[-3:] == ("data", "splits", "train.jsonl")
    assert len(load_examples(seen["data"])) == 100


# The batches that the trainer yields

def as_batches(rows):
    return [{key: [row[key]] for key in ("input_ids", "labels")} for row in rows]


def test_batches_that_cover_every_example_once_pass():
    rows = [encode(e) for e in EXAMPLES]
    assert batch_problems(as_batches(reversed(rows)), TOKENIZER, EXAMPLES, 100_000) == []


def test_a_lost_or_altered_example_is_reported():
    rows = [encode(e) for e in EXAMPLES]
    assert batch_problems(as_batches(rows[1:]), TOKENIZER, EXAMPLES, 100_000) == [
        f"{EXAMPLES[0].example_id} never reached the trainer"]
    rows[0]["labels"] = list(rows[0]["input_ids"])  # loss on the prompt too
    found = batch_problems(as_batches(rows), TOKENIZER, EXAMPLES, 100_000)
    assert found == [f"{EXAMPLES[0].example_id}: a prompt token has a label"]


def test_a_batch_that_matches_no_example_is_reported():
    rows = [encode(e) for e in EXAMPLES]
    rows[0]["input_ids"] = rows[0]["input_ids"][:-3]
    rows[0]["labels"] = rows[0]["labels"][:-3]
    found = batch_problems(as_batches(rows), TOKENIZER, EXAMPLES, 100_000)
    assert "a batch matches no example" in found
    assert f"{EXAMPLES[0].example_id} never reached the trainer" in found


# Configuration and report

def test_the_default_configuration_is_the_approved_one():
    config = TrainConfig()
    assert (config.model, config.revision) == (
        "Qwen/Qwen3.5-2B", "15852e8c16360a2fea060d615a32b45270f8a8fc")
    assert (config.rank, config.alpha, config.dropout) == (16, 16, 0.0)
    assert config.targets == ("q_proj", "k_proj", "v_proj", "o_proj",
                              "gate_proj", "up_proj", "down_proj")
    assert (config.batch_size, config.accumulation, config.max_steps) == (1, 4, 75)
    assert (config.learning_rate, config.warmup_steps, config.max_length) == (2e-4, 5, 2048)


def report(**changes):
    config = TrainConfig(max_steps=2, targets=("up_proj",))
    module = "model.language_model.layers.{}.mlp.up_proj"
    values = {
        "config": config,
        "layers": 2,
        "steps": [StepRecord(n, 1.0, 0.5, False, 256.0) for n in (1, 2)],
        "b_norms": {module.format(n): 0.1 for n in (0, 1)},
        "trainable": [module.format(n) + ".lora_B.default.weight" for n in (0, 1)],
        "batch_problems": [],
        "adapter_files": {"adapter_config.json": "x", "adapter_model.safetensors": "y"},
    }
    return {**values, **changes}


def test_a_clean_run_has_no_problems():
    assert run_problems(**report()) == []


def test_every_kind_of_failure_reaches_the_verdict():
    assert run_problems(**report(batch_problems=["label problem"])) == ["label problem"]
    assert run_problems(**report(steps=[]))
    assert run_problems(**report(b_norms={}))
    assert run_problems(**report(adapter_files={})) == [
        "adapter_config.json was not saved", "adapter_model.safetensors was not saved"]


def test_a_report_with_nan_survives_saving_as_valid_json(tmp_path):
    path = tmp_path / "report.json"
    save_report(path, {"steps": [{"loss": math.nan, "scale": math.inf, "step": 1}]})
    text = path.read_text(encoding="utf-8")
    json.loads(text, parse_constant=lambda name: pytest.fail(f"{name} is not JSON"))
    assert load_report(path) == {"steps": [{"loss": "nan", "scale": "inf", "step": 1}]}


# Command line

def test_verify_without_a_run_explains_what_is_missing(tmp_path, capsys):
    assert main(["verify", "--out", str(tmp_path)]) == 1
    assert "run the training first" in capsys.readouterr().err


def test_run_refuses_a_directory_that_already_holds_a_run(tmp_path, capsys):
    (tmp_path / "report.json").write_text("{}", encoding="utf-8")
    assert main(["run", "--out", str(tmp_path)]) == 1
    assert "already holds a run" in capsys.readouterr().err


def test_a_run_that_fails_leaves_a_report_with_the_reason(tmp_path, monkeypatch):
    def fail(*_):
        raise RuntimeError("out of memory")
    monkeypatch.setattr("debatejudge.train.train_adapter", fail)
    assert main(["run", "--out", str(tmp_path)]) == 1
    assert load_report(tmp_path / "report.json") == {"problems": ["RuntimeError: out of memory"]}
    assert main(["verify", "--out", str(tmp_path)]) == 1
    assert "did not finish" in load_report(tmp_path / "verify.json")["problems"][0]
