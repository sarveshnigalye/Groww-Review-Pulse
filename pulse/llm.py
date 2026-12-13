"""Groq client: strict JSON output, a tokens-per-minute limiter, and retries.

The model is never given tools, so text inside a review cannot cause an action.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections import deque
from collections.abc import Callable
from typing import Any

import groq
from tenacity import RetryCallState, Retrying, retry_if_exception, stop_after_attempt

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
LONGEST_WAIT_SECONDS = 120  # a longer retry-after means a daily limit, not a busy minute
_PER_MINUTE = 60.0


class LLMError(Exception):
    """The LLM call failed. Messages never contain review text."""


class LLMLimitReached(LLMError):
    """A usage limit that waiting a minute will not clear."""


class TokenLimiter:
    """Keeps the tokens used in any 60 seconds under the limit."""

    def __init__(
        self,
        tokens_per_minute: int,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._limit = tokens_per_minute
        self._clock = clock
        self._sleep = sleep
        self._used: deque[list[float]] = deque()  # [time, tokens]

    def reserve(self, tokens: int) -> list[float]:
        if tokens > self._limit:
            raise LLMError(
                f"One request needs about {tokens} tokens, above the limit of {self._limit} per minute. "
                "Lower llm.batch_size in settings.yaml."
            )
        while True:
            now = self._clock()
            while self._used and now - self._used[0][0] >= _PER_MINUTE:
                self._used.popleft()
            if sum(t for _, t in self._used) + tokens <= self._limit:
                entry = [now, float(tokens)]
                self._used.append(entry)
                return entry
            self._sleep(max(0.05, self._used[0][0] + _PER_MINUTE - now))

    @staticmethod
    def settle(entry: list[float], actual: int) -> None:
        """Replace the estimate with what was really used."""
        entry[1] = float(actual)


def estimate_tokens(text: str) -> int:
    return len(text) // 4 + 1


def _retry_after(exc: BaseException | None) -> float | None:
    if isinstance(exc, groq.APIStatusError):
        try:
            return float(exc.response.headers.get("retry-after", ""))
        except ValueError:
            return None
    return None


def _should_retry(exc: BaseException) -> bool:
    if isinstance(exc, groq.RateLimitError):
        return (_retry_after(exc) or 0) <= LONGEST_WAIT_SECONDS
    return isinstance(exc, (groq.APIConnectionError, groq.InternalServerError))


def _wait(state: RetryCallState) -> float:
    exc = state.outcome.exception() if state.outcome else None
    return _retry_after(exc) or min(2.0**state.attempt_number, 30.0)


class LLMClient:
    def __init__(
        self,
        model: str,
        tokens_per_minute: int,
        client: Any | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if client is None:
            key = os.environ.get("GROQ_API_KEY")
            if not key:
                raise LLMError("GROQ_API_KEY is not set. Add it to the .env file in the project root.")
            client = groq.Groq(api_key=key, timeout=60.0, max_retries=0)  # retries are handled here
        self.model = model
        self._client = client
        self._limiter = TokenLimiter(tokens_per_minute, sleep=sleep)
        self._sleep = sleep
        self.calls = 0
        self.tokens_used = 0

    def complete_json(
        self, system: str, user: str, schema_name: str, schema: dict[str, Any], max_output_tokens: int
    ) -> dict[str, Any]:
        """One call whose reply always matches `schema`."""
        estimate = estimate_tokens(system + user + json.dumps(schema)) + max_output_tokens

        def attempt() -> Any:
            entry = self._limiter.reserve(estimate)
            response = self._client.chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": schema_name, "strict": True, "schema": schema},
                },
                temperature=0,
                reasoning_effort="low",
                max_completion_tokens=max_output_tokens,
            )
            if response.usage:
                self._limiter.settle(entry, response.usage.total_tokens)
                self.tokens_used += response.usage.total_tokens
            self.calls += 1
            return response

        retrying = Retrying(
            retry=retry_if_exception(_should_retry),
            wait=_wait,
            stop=stop_after_attempt(MAX_ATTEMPTS),
            sleep=self._sleep,
            reraise=True,
        )
        # API error bodies can echo the prompt, so only the error type is passed on.
        try:
            response = retrying(attempt)
        except groq.RateLimitError as exc:
            wait = _retry_after(exc)
            hint = f" Try again in about {round(wait / 60)} minutes." if wait else ""
            raise LLMLimitReached(f"Groq usage limit reached.{hint} Finished work is saved.") from None
        except groq.AuthenticationError:
            raise LLMError("Groq rejected the API key. Check GROQ_API_KEY in .env.") from None
        except groq.APIStatusError as exc:
            raise LLMError(f"Groq returned an error (HTTP {exc.status_code}).") from None
        except groq.APIConnectionError:
            raise LLMError("Could not reach Groq.") from None

        choice = response.choices[0]
        if choice.finish_reason == "length":
            raise LLMError("The LLM reply was cut off. Lower llm.batch_size in settings.yaml.")
        try:
            return json.loads(choice.message.content or "")
        except json.JSONDecodeError:
            raise LLMError("The LLM reply was not valid JSON.") from None
