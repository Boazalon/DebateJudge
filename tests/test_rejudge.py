"""Judging reviewed debates again with a repaired judge prompt (offline)."""

import pytest
from pilot_fakes import FakeTeacher, judge_reply
from test_batch import generated, judge_all, planned
from test_batch2 import prompts, second  # noqa: F401  (prompts is a fixture)

from debatejudge import batch, rejudge
from debatejudge.dataset import blind_id
from debatejudge.motions import BANK_PATH, read_bank
from debatejudge.review import ReviewDecision


@pytest.fixture(scope="module")
def rows():
    return read_bank(BANK_PATH)


def reviewed(tmp_path, rows):
    """The first batch with all verdicts on B and one debate rejected."""
    paths = generated(tmp_path, rows)
    files = judge_all(paths, lambda _: "B")
    dropped = files.examples()[0]
    files.decide(dropped, ReviewDecision("rejected", "scope"), ai="none")
    return paths, dropped.example_id


def test_nothing_is_sent_without_the_repaired_prompt(tmp_path, rows, prompts):
    paths, _ = reviewed(tmp_path, rows)
    prompts[1].unlink()
    client = FakeTeacher()
    with pytest.raises(ValueError, match="judge_v2"):
        rejudge.run(client, paths)
    assert client.calls == []


def test_nothing_is_sent_while_a_verdict_is_missing(tmp_path, rows, prompts):
    client = FakeTeacher()
    with pytest.raises(ValueError, match="20"):
        rejudge.run(client, generated(tmp_path, rows))
    assert client.calls == []


def test_only_kept_debates_are_judged_and_no_batch_file_changes(tmp_path, rows, prompts):
    paths, dropped = reviewed(tmp_path, rows)
    before = {p: p.read_bytes() for p in tmp_path.iterdir()}
    client = FakeTeacher(*[judge_reply("B") for _ in range(19)])
    assert rejudge.run(client, paths) == []
    assert len(client.calls) == 19
    assert client.calls[0][0][0]["content"] == "repaired judge prompt"
    assert all(path.read_bytes() == content for path, content in before.items())
    assert rejudge.log_path(paths).is_file()
    again = FakeTeacher()
    assert rejudge.run(again, paths) == [] and again.calls == []


def test_the_two_judges_are_compared_on_the_same_debates(tmp_path, rows, prompts):
    paths, dropped = reviewed(tmp_path, rows)
    kept = [t for t in rejudge.targets(paths)]
    old_right = [e for e in kept if e.judge_output["winner"] == "B"]
    # The new judge is right everywhere except on one debate the old one had right.
    script = [judge_reply("A" if e.example_id == old_right[0].example_id else "B")
              for e in kept]
    rejudge.run(FakeTeacher(*script), paths)
    result = rejudge.compare(paths)
    assert (result["judged"], result["missing"]) == (19, 0)
    assert result["old"] == len(old_right) and result["new"] == 18
    assert result["by_verdict"]["B"] == (len(old_right), 18, 19)
    assert result["broken"] == [blind_id(old_right[0].example_id)]
    assert len(result["fixed"]) == 19 - len(old_right)
    assert result["always_b"] == 19
    assert dropped not in [e.example_id for e in kept]


def test_the_first_batch_is_only_a_development_test(tmp_path, rows, prompts):
    paths, _ = reviewed(tmp_path, rows)
    rejudge.run(FakeTeacher(*[judge_reply("B") for _ in range(19)]), paths)
    assert rejudge.compare(paths)["kind"].startswith("development")


def test_the_repair_batch_is_independent_only_with_the_frozen_prompt(tmp_path, rows, prompts):
    paths = second(tmp_path, rows)
    judge_all(paths, planned)
    rejudge.run(FakeTeacher(*[judge_reply("B") for _ in range(20)]), paths)
    assert rejudge.compare(paths)["kind"].startswith("independent")
    prompts[1].write_text("changed after the batch was generated", encoding="utf-8")
    with pytest.raises(ValueError, match="frozen"):
        rejudge.run(FakeTeacher(), paths)


def test_the_estimate_fits_the_proposed_cap(tmp_path, rows, prompts):
    paths, _ = reviewed(tmp_path, rows)
    prompts[1].write_text(batch.gen.JUDGE_PROMPT.read_text() + " more words" * 60,
                          encoding="utf-8")
    assert 0 < rejudge.estimate_cost(paths) <= rejudge.MAX_COST == 0.04
    assert rejudge.MAX_ATTEMPTS == 30


def test_the_report_shows_the_rate_overall_and_for_each_winner(tmp_path, rows, prompts):
    paths, _ = reviewed(tmp_path, rows)  # every verdict is B
    rejudge.run(FakeTeacher(*[judge_reply("B") for _ in range(19)]), paths)
    result = rejudge.compare(paths)
    old = result["old"]
    text = rejudge.format_report(result)
    assert text.startswith("development test")
    lines = {line.split("  ")[0]: line.split() for line in text.splitlines() if "  " in line}
    assert f"{old}/19 ({old / 19:.0%})" in text and "19/19 (100%)" in text
    assert lines["verdict A"][-4:] == ["0/0", "(-)", "0/0", "(-)"]
    assert "always answering B  19/19 (100%)" in text
