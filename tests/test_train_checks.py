import json
import math

import pytest
from training_fakes import FakeTokenizer

from debatejudge.train_checks import (
    StepRecord,
    check_adapter_files,
    check_labels,
    check_lora,
    check_probe,
    check_steps,
    hash_files,
    largest_diff,
)

ANSWER = '{"winner": "A"}'
TOKENIZER = FakeTokenizer()
PROMPT = TOKENIZER("the prompt", add_special_tokens=False)["input_ids"]
TARGET = TOKENIZER(ANSWER, add_special_tokens=False)["input_ids"] + [TOKENIZER.eos_token_id]


def row(prompt=PROMPT, target=TARGET, masked=None):
    return {"input_ids": prompt + target,
            "labels": [-100] * (len(prompt) if masked is None else masked)
            + (prompt + target)[len(prompt) if masked is None else masked:]}


def label_errors(batch):
    return check_labels(batch, TOKENIZER, PROMPT, ANSWER)


# Labels

def test_only_the_answer_and_the_end_token_are_labelled():
    assert label_errors(row()) == []


def test_a_labelled_prompt_token_is_reported():
    assert any("prompt" in e for e in label_errors(row(masked=len(PROMPT) - 1)))


def test_a_masked_answer_token_is_reported():
    assert any("answer" in e for e in label_errors(row(masked=len(PROMPT) + 1)))


def test_a_missing_end_token_is_reported():
    assert any("answer" in e for e in label_errors(row(target=TARGET[:-1])))


def test_a_truncated_answer_is_reported():
    assert any("answer" in e for e in label_errors(row(target=TARGET[:5])))


def test_a_prefix_that_differs_from_the_inference_prompt_is_reported():
    assert any("inference prompt" in e for e in label_errors(row(prompt=[9] + PROMPT[1:])))


def test_a_label_that_differs_from_its_input_token_is_reported():
    batch = row()
    batch["input_ids"][-2] += 1
    assert any("input token" in e for e in label_errors(batch))


# Optimizer steps

def steps(count=24, skipped=(), **changes):
    return [StepRecord(step=n, loss=changes.get(f"loss{n}", 1.0),
                       grad_norm=math.nan if n in skipped else 0.5,
                       skipped=n in skipped, scale=256.0) for n in range(1, count + 1)]


def test_finite_steps_pass():
    assert check_steps(steps(), planned=24) == []


@pytest.mark.parametrize("value", [math.nan, math.inf, None])
def test_a_loss_that_is_not_finite_names_the_step(value):
    assert check_steps(steps(loss7=value), planned=24) == ["loss is not finite at steps [7]"]


def test_skipped_steps_are_allowed_only_among_the_first_five():
    assert check_steps(steps(skipped=(1, 2, 5)), planned=24) == []
    assert check_steps(steps(skipped=(1, 6)), planned=24) == [
        "optimizer steps skipped after step 5: [6]"]


def test_an_applied_step_needs_a_finite_gradient():
    records = steps()
    records[8] = StepRecord(9, 1.0, math.nan, False, 256.0)
    assert check_steps(records, planned=24) == ["gradient is not finite at applied steps [9]"]


def test_missing_steps_are_reported():
    assert check_steps(steps(count=20), planned=24) == ["20 steps logged, 24 planned"]


# LoRA parameters

TARGETS = ("q_proj", "up_proj")


def lora(layers=2, prefix="base.model.language_model.layers"):
    return {f"{prefix}.{n}.mlp.{t}": 0.1 for n in range(layers) for t in TARGETS}


def trainable(modules):
    return [f"{m}.lora_{x}.default.weight" for m in modules for x in "AB"]


def lora_errors(norms, names=None):
    return check_lora(norms, trainable(norms) if names is None else names, TARGETS, layers=2)


def test_updated_lora_matrices_in_every_layer_pass():
    assert lora_errors(lora()) == []


@pytest.mark.parametrize("value", [0.0, math.nan])
def test_a_b_matrix_that_is_zero_or_not_finite_is_reported(value):
    norms = lora()
    name = next(iter(norms))
    norms[name] = value
    assert len(lora_errors(norms)) == 1 and name in lora_errors(norms)[0]


def test_a_layer_without_lora_is_reported():
    assert lora_errors(lora(layers=1)) == ["layers without LoRA: [1]"]


def test_a_target_that_matched_nothing_is_reported():
    norms = {k: v for k, v in lora().items() if "q_proj" not in k}
    assert lora_errors(norms) == ["targets that matched no module: ['q_proj']"]


def test_a_trainable_base_parameter_is_reported():
    names = trainable(lora()) + ["base.model.lm_head.weight"]
    assert any("lm_head" in e for e in lora_errors(lora(), names))


def test_a_trained_vision_parameter_is_reported():
    names = trainable(lora()) + ["base.model.visual.blocks.0.up_proj.lora_A.default.weight"]
    assert any("vision" in e for e in lora_errors(lora(), names))


def test_no_lora_at_all_is_reported():
    assert lora_errors({})


# Saved adapter

@pytest.fixture
def adapter(tmp_path):
    (tmp_path / "adapter_model.safetensors").write_bytes(b"weights")
    (tmp_path / "adapter_config.json").write_text(
        json.dumps({"base_model_name_or_path": "org/base", "revision": "abc"}))
    return tmp_path


def adapter_errors(path, recorded):
    return check_adapter_files(path, recorded, "org/base", "abc")


def test_an_unchanged_adapter_passes(adapter):
    assert adapter_errors(adapter, hash_files(adapter)) == []


def test_a_missing_and_a_changed_file_are_reported(adapter):
    recorded = hash_files(adapter)
    (adapter / "adapter_model.safetensors").write_bytes(b"other")
    assert adapter_errors(adapter, recorded) == ["adapter_model.safetensors changed after training"]
    (adapter / "adapter_model.safetensors").unlink()
    assert adapter_errors(adapter, recorded) == ["adapter_model.safetensors is missing"]


def test_a_required_file_that_was_never_saved_is_reported(adapter):
    (adapter / "adapter_model.safetensors").unlink()
    assert adapter_errors(adapter, hash_files(adapter)) == ["adapter_model.safetensors is missing"]


def test_a_wrong_base_or_revision_is_reported(adapter):
    recorded = hash_files(adapter)
    assert len(check_adapter_files(adapter, recorded, "org/other", "xyz")) == 2


# Reload probe

def test_reloaded_logits_must_match_and_differ_from_the_base():
    assert check_probe(reload_diff=0.02, base_diff=5.0) == []
    assert any("reloaded" in e for e in check_probe(reload_diff=0.5, base_diff=5.0))
    assert any("disabled" in e for e in check_probe(reload_diff=0.02, base_diff=0.05))
    assert len(check_probe(reload_diff=math.nan, base_diff=math.nan)) == 2


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_a_probe_difference_that_is_not_finite_always_fails(value):
    assert check_probe(reload_diff=value, base_diff=5.0)
    assert check_probe(reload_diff=0.02, base_diff=value)


@pytest.mark.parametrize("value", [math.nan, math.inf])
@pytest.mark.parametrize("position", [0, 1, 2])
def test_one_bad_probe_row_is_never_hidden_by_the_others(value, position):
    diffs = [0.01, 0.02]
    diffs.insert(position, value)
    assert not math.isfinite(largest_diff(diffs))


def test_the_largest_finite_difference_is_returned():
    assert largest_diff([0.01, 0.03, 0.02]) == 0.03
    assert math.isnan(largest_diff([]))  # nothing was compared, so nothing was proven


def test_a_few_late_skips_are_allowed_in_a_long_run():
    steps = [StepRecord(n, 1.0, None if n == 40 else 0.5, n == 40, 256.0) for n in range(1, 76)]

    assert check_steps(steps, 75, allowed_skips=3) == []
    assert check_steps(steps, 75) != []
