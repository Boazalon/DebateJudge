import json
import logging

import httpx
import pytest

from debatejudge.teacher import (
    FREE_MODEL,
    BudgetExhausted,
    PaidModelError,
    Provider,
    RequestBudget,
    TeacherClient,
    TeacherError,
    Unavailable,
    load_api_key,
)

KEY = "test-key-not-real"
MESSAGES = [{"role": "user", "content": "hi"}]


def ok(text="answer", cost=0.0, model=FREE_MODEL):
    return httpx.Response(200, json={
        "id": "gen-1", "model": model, "provider": "Google AI Studio",
        "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 7, "completion_tokens": 3, "cost": cost},
    })


def error(status, headers=None, message="nope"):
    return httpx.Response(status, headers=headers,
                          json={"error": {"code": status, "message": message}})


class Server:
    """Answers each request with the next scripted response."""

    def __init__(self, *script):
        self.script, self.requests = list(script), []

    def __call__(self, request):
        self.requests.append(request)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture
def make(tmp_path):
    def build(*script, max_attempts=12, daily_limit=None, **options):
        server, sleeps = Server(*script), []
        budget = RequestBudget(tmp_path / "usage.jsonl", max_attempts, daily_limit)
        client = TeacherClient(KEY, budget, transport=httpx.MockTransport(server),
                               sleep=sleeps.append, **options)
        return client, server, budget, sleeps
    return build


def test_successful_reply_carries_the_metadata(make):
    client, server, budget, _ = make(ok())
    reply = client.complete(MESSAGES, reasoning=False)
    assert (reply.text, reply.request_id, reply.provider) == ("answer", "gen-1", "Google AI Studio")
    assert (reply.prompt_tokens, reply.completion_tokens, reply.cost) == (7, 3, 0.0)
    body = json.loads(server.requests[0].content)
    assert body["model"] == FREE_MODEL
    assert body["reasoning"] == {"enabled": False}
    assert "models" not in body
    assert server.requests[0].headers["authorization"] == f"Bearer {KEY}"
    assert budget.used == 1


def test_paid_model_is_refused_by_default(make):
    with pytest.raises(PaidModelError):
        make(model="google/gemma-4-31b-it")


def test_paid_model_needs_the_flag_a_provider_and_a_cap(tmp_path):
    TeacherClient(KEY, RequestBudget(tmp_path / "u", 1, max_cost=0.1),
                  model="google/gemma-4-31b-it", allow_paid=True,
                  provider=Provider("x/fp8", "X", 0.1, 0.2))


def test_a_charged_response_stops_the_run(make):
    client, *_ = make(ok(cost=0.01))
    with pytest.raises(PaidModelError):
        client.complete(MESSAGES, reasoning=False)


def test_another_model_in_the_response_stops_the_run(make):
    client, *_ = make(ok(model="other/model"))
    with pytest.raises(TeacherError):
        client.complete(MESSAGES, reasoning=False)


@pytest.mark.parametrize("failure", [
    error(429), error(503), error(500), httpx.ConnectTimeout("slow"), ok(text=""),
    httpx.Response(200, json={"error": {"code": 502, "message": "upstream"}}),
    httpx.Response(200, text="not json"),
])
def test_transient_failure_is_retried_and_counted(make, failure):
    client, server, budget, sleeps = make(failure, ok())
    assert client.complete(MESSAGES, reasoning=False).text == "answer"
    assert (len(server.requests), budget.used, len(sleeps)) == (2, 2, 1)


def test_at_most_two_retries(make):
    client, server, *_ = make(error(503), error(503), error(503), ok())
    with pytest.raises(Unavailable):
        client.complete(MESSAGES, reasoning=False)
    assert len(server.requests) == 3


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404])
def test_permanent_errors_are_not_retried(make, status):
    client, server, *_ = make(error(status), ok())
    with pytest.raises(TeacherError, match=str(status)):
        client.complete(MESSAGES, reasoning=False)
    assert len(server.requests) == 1


def test_retry_after_is_honoured(make):
    client, _, _, sleeps = make(error(429, {"Retry-After": "17"}), ok())
    client.complete(MESSAGES, reasoning=False)
    assert sleeps == [17]


@pytest.mark.parametrize("headers", [
    {"Retry-After": "3600"},
    {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "99999999999999"},
])
def test_a_long_wait_is_reported_instead_of_slept(make, headers):
    client, server, _, sleeps = make(error(429, headers), ok())
    with pytest.raises(Unavailable):
        client.complete(MESSAGES, reasoning=False)
    assert (len(server.requests), sleeps) == (1, [])


def test_budget_includes_retries_and_blocks_before_sending(make):
    client, server, budget, _ = make(error(503), error(503), ok(), max_attempts=2)
    with pytest.raises(BudgetExhausted):
        client.complete(MESSAGES, reasoning=False)
    assert (len(server.requests), budget.used) == (2, 2)


def test_budget_survives_a_restart(make):
    client, *_ = make(ok(), max_attempts=1)
    client.complete(MESSAGES, reasoning=False)
    again, server, *_ = make(ok(), max_attempts=1)
    with pytest.raises(BudgetExhausted):
        again.complete(MESSAGES, reasoning=False)
    assert server.requests == []


def test_daily_limit_stops_cleanly(make):
    client, server, *_ = make(ok(), ok(), daily_limit=1)
    client.complete(MESSAGES, reasoning=False)
    with pytest.raises(BudgetExhausted, match="daily"):
        client.complete(MESSAGES, reasoning=False)
    assert len(server.requests) == 1


def test_key_never_reaches_logs_ledger_or_errors(make, caplog, tmp_path):
    caplog.set_level(logging.DEBUG)
    client, *_ = make(error(401, message=f"bad key {KEY}"))
    with pytest.raises(TeacherError) as failure:
        client.complete(MESSAGES, reasoning=False)
    ledger = (tmp_path / "usage.jsonl").read_text()
    assert KEY not in caplog.text + ledger + str(failure.value) + repr(client)


def test_account_status_is_read_without_spending_the_budget(make):
    key = httpx.Response(200, json={"data": {"usage": 1.5, "label": "secret label"}})
    client, server, budget, _ = make(key, error(403, message="management key only"))
    status = client.account_status()
    assert status["key"]["usage"] == 1.5
    assert "label" not in status["key"]
    assert status["credits"] == {"unavailable": "HTTP 403"}
    assert [r.method for r in server.requests] == ["GET", "GET"]
    assert budget.used == 0


def test_api_key_is_read_from_the_env_file(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    env = tmp_path / ".env"
    env.write_text('# c\nOTHER=1\nOPENROUTER_API_KEY="abc"\n')
    assert load_api_key(env) == "abc"


@pytest.mark.parametrize("content", ["", "OPENROUTER_API_KEY=\n", None])
def test_missing_api_key_is_a_clear_error(tmp_path, monkeypatch, content):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    env = tmp_path / ".env"
    if content is not None:
        env.write_text(content)
    with pytest.raises(TeacherError, match="OPENROUTER_API_KEY"):
        load_api_key(env)
