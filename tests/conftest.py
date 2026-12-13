import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from pulse.models import RawReview
from pulse.store import Store
from pulse.themes import Theme, ThemeSet

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 13, 6, 0, tzinfo=timezone.utc)


def utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=timezone.utc)


def raw(text="The chart freezes every morning when the market opens", **changes) -> RawReview:
    fields = {"store": "play_store", "store_review_id": "id-1", "rating": 1, "text": text,
              "review_date": utc(2026, 12, 1)}
    return RawReview(**(fields | changes))


@pytest.fixture
def store():
    with Store(":memory:") as s:
        yield s


@pytest.fixture
def themes():
    return ThemeSet(approved=True, themes=[
        Theme(id="orders", name="Order execution", definition="Orders, stop-loss and exits not working as expected."),
        Theme(id="payments", name="Payments", definition="Deposits and withdrawals of money."),
        Theme(id="charts", name="Charts", definition="Charts, indicators and price data."),
        Theme(id="support", name="Support", definition="Contact with customer support."),
    ])


class FakeLLM:
    """Answers with `reply(reviews, schema)`, where reviews is the decoded user message."""

    model = "fake-model"

    def __init__(self, reply):
        self._reply = reply
        self.requests: list[dict] = []

    @property
    def calls(self) -> int:
        return len(self.requests)

    def complete_json(self, system, user, schema_name, schema, max_output_tokens):
        self.requests.append({"system": system, "user": user, "schema": schema})
        return self._reply(json.loads(user), schema)


def answer(review: dict, **changes) -> dict:
    return {"ref": review["ref"], "theme_id": "orders", "confidence": "high",
            "contains_pii": False, "language": "en"} | changes
