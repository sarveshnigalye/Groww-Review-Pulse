"""Data contracts passed between pipeline stages.

Two habits keep review text out of logs: text fields are hidden from repr(), and
validation errors do not echo their input.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

PLAY_STORE = "play_store"

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
UtcDatetime = Annotated[AwareDatetime, AfterValidator(lambda d: d.astimezone(timezone.utc))]


class _Model(BaseModel):
    # extra="forbid" means an author name cannot travel along unnoticed.
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class RawReview(_Model):
    """A parsed review that has NOT been redacted. Kept in memory only."""

    store: str
    store_review_id: str | None = Field(default=None, repr=False)
    rating: int = Field(ge=1, le=5)
    title: str | None = Field(default=None, repr=False)
    text: Text = Field(repr=False)
    review_date: UtcDatetime
    app_version: str | None = Field(default=None, repr=False)


class Review(_Model):
    """A cleaned and redacted review, as stored."""

    review_key: str
    store: str
    rating: int = Field(ge=1, le=5)
    title: str | None = Field(default=None, repr=False)
    text: Text = Field(repr=False)
    review_date: UtcDatetime
    app_version: str | None = None
    has_redaction: bool = False


class Coverage(_Model):
    """What an import contained, before short and non-English reviews are dropped."""

    files: int = Field(ge=0)
    in_window: int = Field(ge=0)
    out_of_window: int = Field(ge=0)
    rejected: int = Field(ge=0)
    oldest: UtcDatetime | None = None
    newest: UtcDatetime | None = None


class SourceResult(_Model):
    reviews: list[RawReview] = Field(repr=False)
    coverage: Coverage


class Classification(_Model):
    review_key: str
    theme_id: str
    confidence: Literal["high", "medium", "low"]
    contains_pii: bool
    language: str


class ThemeSummary(_Model):
    theme_id: str
    summary: Text


class Quote(_Model):
    theme_id: str
    ref: str
    text: Text = Field(repr=False)


class Action(_Model):
    theme_id: str
    action: Text
    evidence_refs: list[str] = Field(min_length=1)


class PulseNote(_Model):
    """What the LLM returns: exactly three of each."""

    themes: list[ThemeSummary] = Field(min_length=3, max_length=3)
    quotes: list[Quote] = Field(min_length=3, max_length=3)
    actions: list[Action] = Field(min_length=3, max_length=3)


RunStatus = Literal[
    "generated", "doc_pending", "doc_done", "draft_pending", "draft_done", "failed"
]


class Run(_Model):
    """One row of the run ledger."""

    iso_week: str = Field(pattern=r"^\d{4}-W\d{2}$")
    status: RunStatus
    window_start: UtcDatetime
    window_end: UtcDatetime
    note_json: str | None = Field(default=None, repr=False)
    stats_json: str | None = None
    coverage_json: str | None = None
