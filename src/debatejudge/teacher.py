"""OpenRouter client for the teacher model, with a hard cap on request attempts."""

import json
import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx

FREE_MODEL = "google/gemma-4-31b-it:free"
BASE_URL = "https://openrouter.ai/api/v1"
MAX_RETRIES = 2
BACKOFF_SECONDS = (10, 30)
# Bytes bound the token count from above; this covers chat template tokens too.
TEMPLATE_TOKEN_MARGIN = 500
MAX_WAIT_SECONDS = 60
RETRYABLE = {408, 429, 500, 502, 503, 504}
KEY_FIELDS = ("limit", "limit_remaining", "usage", "usage_daily", "is_free_tier",
              "free_model_daily_requests")
CREDIT_FIELDS = ("total_credits", "total_usage")

log = logging.getLogger(__name__)


class TeacherError(RuntimeError):
    """A request failed and retrying will not help."""


class PaidModelError(TeacherError):
    """A paid model or a charged request, without separate approval."""


class BudgetExhausted(TeacherError):
    """No request attempts are left."""


class Unavailable(TeacherError):
    """The endpoint kept failing, or asks for a long wait."""


@dataclass(frozen=True)
class Reply:
    text: str
    request_id: str
    model: str
    provider: str
    prompt_tokens: int
    completion_tokens: int
    cost: float | None  # None when the response does not report it


@dataclass(frozen=True)
class Provider:
    """One pinned endpoint and its list price in dollars per million tokens."""

    tag: str
    name: str
    input_price: float
    output_price: float


def worst_case_cost(provider: Provider, messages: list[dict], max_tokens: int) -> float:
    """Upper bound of one attempt's price in dollars."""
    input_tokens = len(json.dumps(messages, ensure_ascii=False).encode()) + TEMPLATE_TOKEN_MARGIN
    return (input_tokens * provider.input_price + max_tokens * provider.output_price) / 1e6


def load_api_key(env_path: Path) -> str:
    """Read OPENROUTER_API_KEY from the environment or the .env file."""
    key = os.environ.get("OPENROUTER_API_KEY", "")
    if not key and env_path.is_file():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "OPENROUTER_API_KEY":
                key = value.strip().strip("\"'")
    if not key:
        raise TeacherError(f"OPENROUTER_API_KEY is not set in the environment or {env_path.name}")
    return key


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class RequestBudget:
    """Counts request attempts in an append-only file, so that restarts do not reset it."""

    def __init__(self, ledger: Path, max_attempts: int, daily_limit: int | None = None,
                 max_cost: float | None = None):
        self.ledger, self.max_attempts, self.daily_limit = ledger, max_attempts, daily_limit
        self.max_cost = max_cost

    def _events(self) -> list[dict]:
        if not self.ledger.is_file():
            return []
        return [json.loads(line) for line in self.ledger.read_text(encoding="utf-8").splitlines()]

    def _attempts(self) -> list[dict]:
        return [e for e in self._events() if e["event"] == "attempt"]

    @property
    def used(self) -> int:
        return len(self._attempts())

    @property
    def spent(self) -> float:
        """Billed cost per attempt, or its reservation while the cost is unknown."""
        costs: dict[int, float] = {}
        for event in self._events():
            if event["event"] == "attempt":
                costs[event["number"]] = event.get("reserved_cost", 0.0)
            elif event.get("billed") is not None:
                costs[event["number"]] = event["billed"]
        return sum(costs.values())

    def record(self, event: str, **fields) -> None:
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        with self.ledger.open("a", encoding="utf-8") as file:
            file.write(json.dumps({"event": event, "time": _now(), **fields}) + "\n")

    def reserve(self, cost: float = 0.0) -> int:
        """Count one attempt and set its worst-case cost aside before it is sent."""
        attempts = self._attempts()
        if len(attempts) >= self.max_attempts:
            raise BudgetExhausted(f"all {self.max_attempts} request attempts are used")
        today = _now()[:10]
        if self.daily_limit is not None:
            if sum(e["time"].startswith(today) for e in attempts) >= self.daily_limit:
                raise BudgetExhausted(f"daily limit of {self.daily_limit} requests reached")
        if self.max_cost is not None and self.spent + cost > self.max_cost:
            raise BudgetExhausted(
                f"spending cap ${self.max_cost}: ${self.spent:.6f} used, ${cost:.6f} needed")
        number = len(attempts) + 1
        self.record("attempt", number=number, reserved_cost=cost)
        return number


class _Transient(Exception):
    def __init__(self, reason: str, wait: float | None = None, billed: float | None = None):
        super().__init__(reason)
        self.wait, self.billed = wait, billed


def _requested_wait(headers: httpx.Headers) -> float | None:
    try:
        if "retry-after" in headers:
            return float(headers["retry-after"])
        if headers.get("x-ratelimit-remaining") == "0":
            return float(headers["x-ratelimit-reset"]) / 1000 - time.time()
    except (KeyError, ValueError):
        pass
    return None


class TeacherClient:
    def __init__(self, api_key: str, budget: RequestBudget, *, model: str = FREE_MODEL,
                 allow_paid: bool = False, provider: Provider | None = None,
                 transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        if not model.endswith(":free") and not allow_paid:
            raise PaidModelError(f"{model} is a paid model and paid usage is not approved")
        if not model.endswith(":free") and (provider is None or budget.max_cost is None):
            raise PaidModelError("a paid model needs a pinned provider and a spending cap")
        self.provider = provider
        self.model, self.allow_paid, self.budget = model, allow_paid, budget
        self._key, self._sleep = api_key, sleep
        self._http = httpx.Client(base_url=BASE_URL, transport=transport, timeout=120,
                                  headers={"Authorization": f"Bearer {api_key}"})

    def _redact(self, text: object) -> str:
        return str(text).replace(self._key, "***")[:300]

    def complete(self, messages: list[dict], *, reasoning: bool, max_tokens: int = 2000,
                 temperature: float = 1.0, seed: int | None = None) -> Reply:
        """One answer from the model. Every attempt, retries included, spends the budget."""
        body = {"model": self.model, "messages": messages, "max_tokens": max_tokens,
                "temperature": temperature, "reasoning": {"enabled": reasoning},
                "response_format": {"type": "json_object"}}
        if seed is not None:
            body["seed"] = seed
        if pin := self.provider:
            body["provider"] = {
                "only": [pin.tag], "order": [pin.tag],
                "allow_fallbacks": False, "require_parameters": True,
                "max_price": {"prompt": pin.input_price, "completion": pin.output_price},
            }
        estimate = worst_case_cost(self.provider, messages, max_tokens) if self.provider else 0.0

        for retry in range(MAX_RETRIES + 1):
            number = self.budget.reserve(estimate)
            log.info("request attempt %d/%d to %s", number, self.budget.max_attempts, self.model)
            started = time.monotonic()
            try:
                reply = self._send(body)
            except _Transient as failure:
                reason, wait, billed = self._redact(failure), failure.wait, failure.billed
            except TeacherError as failure:
                self.budget.record("result", number=number, ok=False, error=str(failure),
                                   billed=getattr(failure, "billed", None))
                log.error("attempt %d failed: %s", number, failure)
                raise
            else:
                self.budget.record(
                    "result", number=number, ok=True, request_id=reply.request_id,
                    model=reply.model, provider=reply.provider, cost=reply.cost,
                    billed=reply.cost if reply.cost is not None else None,
                    prompt_tokens=reply.prompt_tokens, completion_tokens=reply.completion_tokens)
                log.info("attempt %d succeeded in %.1fs, %d+%d tokens, cost %s", number,
                         time.monotonic() - started, reply.prompt_tokens,
                         reply.completion_tokens, reply.cost)
                if reply.cost and not self.allow_paid:
                    raise PaidModelError(f"the request was charged ${reply.cost}")
                if reply.cost and self.provider and reply.cost > estimate:
                    raise PaidModelError(f"charged ${reply.cost}, only ${estimate:.6f} was reserved")
                if self.provider and reply.provider not in ("", self.provider.name):
                    raise TeacherError(f"pinned {self.provider.name} but {reply.provider} answered")
                return reply

            self.budget.record("result", number=number, ok=False, error=reason, billed=billed)
            log.warning("attempt %d failed: %s", number, reason)
            if retry == MAX_RETRIES:
                break
            wait = BACKOFF_SECONDS[retry] if wait is None else max(wait, 0)
            if wait > MAX_WAIT_SECONDS:
                raise Unavailable(f"{reason}; the server asks to wait {wait:.0f}s")
            self._sleep(wait)
        raise Unavailable(f"gave up after {MAX_RETRIES + 1} attempts: {reason}")

    def _send(self, body: dict) -> Reply:
        try:
            response = self._http.post("/chat/completions", json=body)
        except httpx.TransportError as failure:
            raise _Transient(type(failure).__name__) from None

        try:
            data = response.json()
            error = data.get("error")
        except (ValueError, AttributeError):
            data, error = None, None
        if error is None and data is not None:
            error = (data.get("choices") or [{}])[0].get("error")

        if response.status_code != 200 or error:
            details = error if isinstance(error, dict) else {}
            status = response.status_code
            if status == 200:
                status = details.get("code", 502)
            reason = self._redact(f"HTTP {status}: {details.get('message', 'no message')}")
            if raw := details.get("metadata", {}).get("raw"):
                reason += f" ({self._redact(raw)})"
            refused = 400 <= response.status_code < 500 and response.status_code != 408
            billed = 0.0 if refused else None
            if status in RETRYABLE:
                raise _Transient(reason, _requested_wait(response.headers), billed)
            failure = TeacherError(reason)
            failure.billed = billed
            raise failure

        try:
            text = data["choices"][0]["message"]["content"]
            usage = data.get("usage") or {}
        except (TypeError, KeyError, IndexError):
            raise _Transient("unreadable response body") from None
        if not text or not text.strip():
            raise _Transient("empty answer")

        model = data.get("model") or self.model
        if not model.startswith(self.model.removesuffix(":free")):
            raise TeacherError(f"asked for {self.model} but {model} answered")
        return Reply(text, data.get("id", ""), model, data.get("provider", ""),
                     usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0),
                     usage.get("cost"))

    def account_status(self) -> dict:
        """Quota and balance. These are not inference requests and spend no budget."""
        status = {}
        for name, path, fields in (("key", "/key", KEY_FIELDS),
                                   ("credits", "/credits", CREDIT_FIELDS)):
            try:
                response = self._http.get(path)
                if response.status_code != 200:
                    status[name] = {"unavailable": f"HTTP {response.status_code}"}
                    continue
                data = response.json()["data"]
                status[name] = {field: data[field] for field in fields if field in data}
            except (httpx.TransportError, ValueError, KeyError, TypeError) as failure:
                status[name] = {"unavailable": type(failure).__name__}
        return status
