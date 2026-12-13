from types import SimpleNamespace

import groq
import httpx
import pytest

from pulse.llm import LLMClient, LLMError, LLMLimitReached, TokenLimiter


def reply(content='{"ok": true}', finish_reason="stop", tokens=100):
    return SimpleNamespace(
        choices=[SimpleNamespace(finish_reason=finish_reason, message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(total_tokens=tokens),
    )


def http_error(kind, status, **headers):
    request = httpx.Request("POST", "https://example.invalid")
    response = httpx.Response(status, request=request, headers=headers)
    return kind("secret review text", response=response, body=None)


class FakeGroq:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.requests = []
        self.chat = SimpleNamespace(completions=self)

    def create(self, **kwargs):
        self.requests.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def run(*outcomes):
    fake, waits = FakeGroq(*outcomes), []
    client = LLMClient("m", 100_000, client=fake, sleep=waits.append)
    return (lambda: client.complete_json("s", "u", "n", {"type": "object"}, 500)), fake, waits, client


def test_request_is_strict_and_has_no_tools():
    call, fake, _, client = run(reply())
    assert call() == {"ok": True}
    request = fake.requests[0]
    assert request["response_format"]["json_schema"]["strict"] is True
    assert "tools" not in request
    assert (client.calls, client.tokens_used) == (1, 100)


def test_waits_as_long_as_the_server_asks():
    call, _, waits, _ = run(http_error(groq.RateLimitError, 429, **{"retry-after": "7"}), reply())
    assert call() == {"ok": True}
    assert waits == [7.0]


def test_daily_limit_stops_at_once():
    call, fake, waits, _ = run(http_error(groq.RateLimitError, 429, **{"retry-after": "1800"}))
    with pytest.raises(LLMLimitReached, match="30 minutes"):
        call()
    assert (len(fake.requests), waits) == (1, [])


def test_gives_up_after_five_attempts():
    call, fake, _, _ = run(*[http_error(groq.InternalServerError, 500)] * 5)
    with pytest.raises(LLMError, match="500"):
        call()
    assert len(fake.requests) == 5


def test_errors_do_not_repeat_the_prompt():
    call, fake, _, _ = run(http_error(groq.BadRequestError, 400))
    with pytest.raises(LLMError) as error:
        call()
    assert "secret" not in str(error.value)
    assert len(fake.requests) == 1


@pytest.mark.parametrize("bad", [reply(finish_reason="length"), reply(content="not json"), reply(content=None)])
def test_unusable_replies(bad):
    call, *_ = run(bad)
    with pytest.raises(LLMError):
        call()


def test_missing_key(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with pytest.raises(LLMError, match="GROQ_API_KEY"):
        LLMClient("m", 1000)


def test_limiter_waits_for_room():
    now = [0.0]
    limiter = TokenLimiter(1000, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
    first = limiter.reserve(900)
    limiter.settle(first, 400)  # used less than expected, so the next one fits
    limiter.reserve(600)
    assert now[0] == 0
    limiter.reserve(300)
    assert now[0] == 60
    with pytest.raises(LLMError, match="batch_size"):
        limiter.reserve(1001)
