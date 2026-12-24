import json

import httpx
import pytest

from debatejudge.teacher import (
    BudgetExhausted,
    PaidModelError,
    Provider,
    RequestBudget,
    TeacherClient,
    TeacherError,
    Unavailable,
)

MODEL = "google/gemma-4-31b-it"
PIN = Provider("primeintellect/fp8", "PrimeIntellect", 0.097, 0.163)
MESSAGES = [{"role": "user", "content": "hi"}]


def ok(cost=0.0002, provider="PrimeIntellect"):
    usage = {"prompt_tokens": 7, "completion_tokens": 3}
    if cost is not None:
        usage["cost"] = cost
    return httpx.Response(200, json={
        "id": "gen-1", "model": MODEL, "provider": provider,
        "choices": [{"message": {"content": "answer"}}], "usage": usage})


def error(status):
    return httpx.Response(status, json={"error": {"code": status, "message": "no"}})


@pytest.fixture
def make(tmp_path):
    ledger = tmp_path / "usage.jsonl"

    def build(*script, max_cost=0.10, max_attempts=16):
        script, sent = list(script), []

        def handler(request):
            lines = ledger.read_text().splitlines()
            sent.append((json.loads(request.content), json.loads(lines[-1])))
            item = script.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        budget = RequestBudget(ledger, max_attempts, max_cost=max_cost)
        client = TeacherClient("test-key-not-real", budget, model=MODEL, allow_paid=True,
                               provider=PIN, transport=httpx.MockTransport(handler),
                               sleep=lambda _: None)
        return client, sent, budget

    return build


def test_the_provider_is_pinned_with_no_fallback_and_a_price_ceiling(make):
    client, sent, _ = make(ok())
    client.complete(MESSAGES, reasoning=False)
    assert sent[0][0]["model"] == MODEL
    assert sent[0][0]["provider"] == {
        "only": ["primeintellect/fp8"], "order": ["primeintellect/fp8"],
        "allow_fallbacks": False, "require_parameters": True,
        "max_price": {"prompt": 0.097, "completion": 0.163},
    }


def test_the_worst_case_cost_is_reserved_before_sending(make):
    client, sent, _ = make(ok())
    client.complete(MESSAGES, reasoning=False, max_tokens=2000)
    entry = sent[0][1]
    assert entry["event"] == "attempt"
    lower_bound = (len(json.dumps(MESSAGES)) * 0.097 + 2000 * 0.163) / 1e6
    assert entry["reserved_cost"] >= lower_bound


def test_the_actual_cost_replaces_the_reservation(make):
    client, _, budget = make(ok(cost=0.0002))
    client.complete(MESSAGES, reasoning=False)
    assert budget.spent == pytest.approx(0.0002)


def test_a_request_that_could_pass_the_cap_is_not_sent(make):
    client, sent, budget = make(ok(), max_cost=0.0001)
    with pytest.raises(BudgetExhausted, match="spending cap"):
        client.complete(MESSAGES, reasoning=False)
    assert (sent, budget.used, budget.spent) == ([], 0, 0)


def test_the_cap_counts_earlier_spending_after_a_restart(make):
    client, *_ = make(ok(cost=0.0002), max_cost=0.0005)
    client.complete(MESSAGES, reasoning=False, max_tokens=2000)
    again, sent, _ = make(ok(), max_cost=0.0005)
    with pytest.raises(BudgetExhausted):
        again.complete(MESSAGES, reasoning=False, max_tokens=2000)
    assert sent == []


def test_a_rejected_request_costs_nothing(make):
    client, _, budget = make(error(429), error(429), error(429))
    with pytest.raises(Unavailable):
        client.complete(MESSAGES, reasoning=False)
    assert (budget.used, budget.spent) == (3, 0)


@pytest.mark.parametrize("failure", [
    httpx.ReadTimeout("slow"), error(502), ok(cost=None),
    httpx.Response(200, text="garbled"),
])
def test_an_unknown_cost_keeps_the_reservation(make, failure):
    client, sent, budget = make(failure, ok(cost=0))
    client.complete(MESSAGES, reasoning=False)
    assert budget.spent >= sent[0][1]["reserved_cost"] > 0


def test_a_charge_above_the_reservation_stops_the_run(make):
    client, _, budget = make(ok(cost=0.05))
    with pytest.raises(PaidModelError, match="reserved"):
        client.complete(MESSAGES, reasoning=False)
    assert budget.spent == pytest.approx(0.05)


def test_an_answer_from_another_provider_stops_the_run(make):
    client, *_ = make(ok(provider="DeepInfra"))
    with pytest.raises(TeacherError, match="DeepInfra"):
        client.complete(MESSAGES, reasoning=False)


def test_a_paid_client_needs_a_pin_and_a_cap(tmp_path):
    capped = RequestBudget(tmp_path / "a", 1, max_cost=0.1)
    uncapped = RequestBudget(tmp_path / "b", 1)
    for budget, provider in ((capped, None), (uncapped, PIN)):
        with pytest.raises(PaidModelError):
            TeacherClient("k", budget, model=MODEL, allow_paid=True, provider=provider)


def test_old_ledger_entries_keep_counting_and_cost_nothing(tmp_path, make):
    old = [{"event": "attempt", "time": "2026-12-24T17:50:23+00:00", "number": 1},
           {"event": "result", "time": "2026-12-24T17:50:23+00:00", "number": 1, "ok": False}]
    text = "".join(json.dumps(e) + "\n" for e in old)
    (tmp_path / "usage.jsonl").write_text(text)
    client, _, budget = make(ok())
    client.complete(MESSAGES, reasoning=False)
    assert budget.used == 2
    assert (tmp_path / "usage.jsonl").read_text().startswith(text)
