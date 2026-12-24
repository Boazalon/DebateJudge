"""The whole generate command against a simulated server, with the real client."""

import itertools
import json

import httpx
import pytest

from debatejudge import motions
from debatejudge.teacher import FREE_MODEL, RequestBudget, TeacherClient

_word = itertools.count()


def letters(n: int) -> str:
    return "".join(chr(ord("a") + int(d)) for d in str(n))


def reply(request):
    listed = [f"Schools should adopt {letters(next(_word))}x {letters(next(_word))}y soon."
              for _ in range(16)]
    return httpx.Response(200, json={
        "id": "gen", "model": FREE_MODEL, "provider": "Google AI Studio",
        "choices": [{"message": {"content": json.dumps({"motions": listed})}}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "cost": 0},
    })


@pytest.fixture
def run(tmp_path, monkeypatch):
    for name in ("BANK_PATH", "BATCH_LOG_PATH", "LEDGER_PATH"):
        monkeypatch.setattr(motions, name, tmp_path / getattr(motions, name).name)

    def command(*argv, handler=reply):
        monkeypatch.setattr(motions, "_client", lambda: TeacherClient(
            "test-key-not-real", RequestBudget(motions.LEDGER_PATH, 12),
            transport=httpx.MockTransport(handler), sleep=lambda _: None))
        return motions.main(list(argv))

    return command


def test_generate_builds_a_valid_bank_in_ten_requests(run):
    assert run("generate") == 0
    rows = motions.read_bank(motions.BANK_PATH)
    assert len(rows) == 160
    assert motions.check_bank(rows) == []
    assert RequestBudget(motions.LEDGER_PATH, 12).used == 10


def test_a_failed_run_keeps_finished_batches_and_can_resume(run):
    served = itertools.count()

    def fails_after_three(request):
        return reply(request) if next(served) < 3 else httpx.Response(503, json={})

    assert run("generate", handler=fails_after_three) == 1
    assert len(motions.read_bank(motions.BANK_PATH)) == 48
    assert RequestBudget(motions.LEDGER_PATH, 12).used == 6

    assert run("generate") == 1  # six attempts are left for seven categories
    assert len(motions.read_bank(motions.BANK_PATH)) == 144
    assert RequestBudget(motions.LEDGER_PATH, 12).used == 12


def test_reviewed_rows_are_never_overwritten(run):
    run("generate")
    rows = motions.read_bank(motions.BANK_PATH)
    rows[0]["review_status"] = "accepted"
    motions.write_bank(motions.BANK_PATH, rows)
    assert run("generate") == 1
    assert motions.read_bank(motions.BANK_PATH)[0]["review_status"] == "accepted"


def test_a_run_with_no_successful_batch_writes_no_bank(run):
    assert run("generate", handler=lambda request: httpx.Response(429, json={})) == 1
    assert not motions.BANK_PATH.exists()


def test_one_request_saves_a_partial_bank_without_splits(run):
    assert run("generate", "--limit", "1") == 0
    rows = motions.read_bank(motions.BANK_PATH)
    assert len(rows) == 16
    assert {row["split"] for row in rows} == {""}


@pytest.mark.parametrize("field, value", [("family_id", "m001"), ("note", "check m001")])
def test_family_and_note_edits_are_never_overwritten(run, field, value):
    run("generate")
    rows = motions.read_bank(motions.BANK_PATH)
    rows[1][field] = value
    motions.write_bank(motions.BANK_PATH, rows)
    assert run("generate") == 1
    assert motions.read_bank(motions.BANK_PATH)[1][field] == value


def test_a_hold_survives_split_and_protects_the_bank(run):
    run("generate")
    rows = motions.read_bank(motions.BANK_PATH)
    held = next(r for r in rows if r["split"] == "train")
    held["hold"] = "one side is very weak"
    motions.write_bank(motions.BANK_PATH, rows)
    assert run("split") == 0
    after = {r["motion_id"]: r for r in motions.read_bank(motions.BANK_PATH)}
    assert after[held["motion_id"]]["split"] == "reserve"
    assert sum(after[r["motion_id"]]["split"] != r["split"] for r in rows) == 2
    assert run("generate") == 1
