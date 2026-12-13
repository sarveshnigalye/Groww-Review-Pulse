"""What every review source provides."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from pulse.models import SourceResult


class SourceError(Exception):
    """The source cannot be read. Messages never contain review text."""


class ReviewSource(Protocol):
    store: str

    def fetch(self, since: datetime) -> SourceResult:
        """Read reviews dated on or after `since`."""

    def discard(self) -> None:
        """Remove raw input. Call only after the reviews have been saved."""
