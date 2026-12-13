"""The gate: a note that fails any check here is never delivered.

Errors are written for the LLM, which gets them back to repair its answer. They
can quote review text, so they must not be logged.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from pulse.clean import find_pii
from pulse.models import PulseNote, Review
from pulse.note import Evidence
from pulse.rank import Ranking

MIN_QUOTE_WORDS = 5
MAX_QUOTE_WORDS = 35

_QUOTE_MARKS = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})


def count_note_words(text: str) -> int:
    """Every space-separated piece counts, so this is never lower than a word processor's count."""
    return len(text.split())


def _comparable(text: str) -> str:
    """The only differences allowed in a quote: spacing and the style of quotation marks."""
    return " ".join(text.translate(_QUOTE_MARKS).split())


def is_verbatim(quote: str, source: str) -> bool:
    """True if the quote is one unbroken piece of the source, cut between words."""
    pattern = r"(?<!\w)" + re.escape(_comparable(quote)) + r"(?!\w)"
    return re.search(pattern, _comparable(source)) is not None


def parse_note(payload: dict[str, Any]) -> tuple[PulseNote | None, list[str]]:
    try:
        return PulseNote.model_validate(payload), []
    except ValidationError as exc:
        return None, [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()]


def check_content(note: PulseNote, ranking: Ranking, evidence: Evidence) -> list[str]:
    errors: list[str] = []
    expected = [t.theme_id for t in ranking.top]
    for part, items in (("themes", note.themes), ("quotes", note.quotes), ("actions", note.actions)):
        if sorted(i.theme_id for i in items) != sorted(expected):
            errors.append(f"{part}: give exactly one for each of these themes: {', '.join(expected)}.")

    for theme in note.themes:
        if re.search(r"\d|%", theme.summary):
            errors.append(f"Summary for {theme.theme_id}: remove all digits and percentages.")

    for quote in note.quotes:
        found = evidence.find(quote.ref)
        if found is None:
            errors.append(f"Quote for {quote.theme_id}: ref {quote.ref} does not exist.")
            continue
        theme_id, review = found
        if theme_id != quote.theme_id:
            errors.append(f"Quote for {quote.theme_id}: {quote.ref} belongs to {theme_id}. Use a review of this theme.")
        if not is_verbatim(quote.text, review.text):
            errors.append(
                f"Quote for {quote.theme_id}: the text is not in {quote.ref} word for word. "
                "Copy one unbroken piece exactly."
            )
        words = len(quote.text.split())
        if not MIN_QUOTE_WORDS <= words <= MAX_QUOTE_WORDS:
            errors.append(f"Quote for {quote.theme_id}: it has {words} words; use 6 to 25.")

    for action in note.actions:
        for ref in action.evidence_refs:
            found = evidence.find(ref)
            if found is None or found[0] != action.theme_id:
                errors.append(f"Action for {action.theme_id}: {ref} is not a review of this theme.")
    return errors


def check_text(text: str, max_words: int) -> list[str]:
    errors = []
    words = count_note_words(text)
    if words > max_words:
        errors.append(
            f"The finished note has {words} words; the limit is {max_words}. "
            f"Cut at least {words - max_words} words from the summaries, quotes and actions."
        )
    if labels := find_pii(text):
        errors.append(f"The note contains personal data ({', '.join(sorted(set(labels)))}). Remove it.")
    return errors


def coverage_warnings(
    reviews: Sequence[Review], now: datetime, stale_after_days: int, min_span_weeks: int
) -> list[str]:
    """Sentences printed in the note when the data does not give a current, full picture."""
    newest = max(r.review_date for r in reviews)
    oldest = min(r.review_date for r in reviews)
    warnings = []
    age = (now - newest).days
    if age > stale_after_days:
        warnings.append(f"The newest review is {age} days old.")
    weeks = (newest - oldest).days // 7
    if weeks < min_span_weeks:
        warnings.append(f"The reviews cover only {weeks} weeks.")
    return warnings
