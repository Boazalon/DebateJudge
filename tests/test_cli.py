"""Inference and the CLI, with a fake model in place of the GPU."""

import json

import pytest
from pilot_fakes import judge_reply, turn

from debatejudge import cli, infer

MOTION = "Schools should abolish all forms of homework."
TURNS = [turn(f"t{n}") for n in range(4)]


def fake_judge(reply=None):
    seen = []

    def generate(messages):
        seen.append(messages)
        if isinstance(reply, Exception):
            raise reply
        return reply or judge_reply("B")

    judge = infer.Judge(generate, infer.DEFAULT_PROMPT, {"gpu": "none"})
    judge.seen = seen
    return judge


def run(monkeypatch, capsys, inputs, arguments, judge=None):
    queue = iter(inputs)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(queue))
    monkeypatch.setattr(infer, "load_judge", lambda *a, **k: judge or fake_judge())
    code = cli.main(arguments)
    return code, capsys.readouterr().out


def test_a_result_holds_the_parsed_answer_and_the_time():
    result = fake_judge().judge(cli.debate_from(MOTION, TURNS))

    assert result.parsed.value.winner == "B" and result.seconds >= 0


def test_the_model_sees_only_the_prompt_and_the_debate():
    judge = fake_judge()
    judge.judge(cli.debate_from(MOTION, TURNS))

    [system, user] = judge.seen[0]
    assert system["content"] == infer.DEFAULT_PROMPT.read_text().strip()
    assert set(json.loads(user["content"])) == {"motion", "turns"}


def test_startup_names_the_model_and_mode_and_several_inputs_run_until_exit(
        monkeypatch, capsys, tmp_path):
    path = tmp_path / "debate.json"
    path.write_text(json.dumps(cli.as_dict(cli.debate_from(MOTION, TURNS))))

    code, out = run(monkeypatch, capsys, [MOTION, *TURNS, str(path), "exit"], ["--mode", "base"])

    assert code == 0
    assert "Qwen/Qwen3.5-2B" in out and "mode: base" in out
    assert out.count("winner: B") == 2 and out.count("elapsed:") == 2


def test_bad_input_and_a_failing_model_are_explained_and_the_loop_goes_on(monkeypatch, capsys):
    code, out = run(monkeypatch, capsys,
                    ["too short", "a", "b", "c", "d", "no_such.json", MOTION, *TURNS, "exit"],
                    ["--mode", "base"], fake_judge(RuntimeError("out of memory")))

    assert code == 0
    assert "invalid input" in out and "no_such.json" in out
    assert "inference failed: out of memory" in out


def test_output_that_cannot_be_parsed_is_shown_with_the_reason(monkeypatch, capsys):
    _, out = run(monkeypatch, capsys, [MOTION, *TURNS, "exit"], ["--mode", "base"],
                 fake_judge("I think A wins"))

    assert "I think A wins" in out and "no usable answer" in out


def test_adapter_mode_without_an_adapter_is_a_clear_error(capsys):
    assert cli.main(["--mode", "adapter"]) == 1
    assert "--adapter" in capsys.readouterr().out


def test_a_missing_adapter_is_reported_before_the_model_is_loaded(capsys, tmp_path):
    assert cli.main(["--mode", "adapter", "--adapter", str(tmp_path)]) == 1
    assert "adapter_config.json" in capsys.readouterr().out


def test_an_adapter_brings_the_prompt_it_was_trained_with(tmp_path):
    (tmp_path / "prompt.txt").write_text("trained prompt")

    assert infer.resolve_prompt(tmp_path, None) == tmp_path / "prompt.txt"
    assert infer.resolve_prompt(None, None) == infer.DEFAULT_PROMPT


def test_a_machine_without_the_gpu_packages_is_told_what_is_needed(monkeypatch, capsys):
    def missing(*a, **k):
        raise ModuleNotFoundError("No module named 'torch'")

    monkeypatch.setattr(infer, "load_judge", missing)

    assert cli.main(["--mode", "base"]) == 1
    assert "requirements-colab.txt" in capsys.readouterr().out
