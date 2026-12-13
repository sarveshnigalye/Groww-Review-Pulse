"""Ask the LLM for the note, and render it as plain text.

The LLM supplies only sentences, quotes and references. Names, counts, ratings
and dates are filled in here, so it cannot get them wrong.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from pulse.models import Classification, PulseNote, Review
from pulse.rank import Ranking, ThemeStats, quote_candidates
from pulse.themes import PROMPTS_DIR, JSONClient, ThemeSet


class Evidence(BaseModel):
    """The reviews shown to the LLM. Quotes and actions may only refer to these."""

    model_config = ConfigDict(frozen=True)

    by_theme: dict[str, dict[str, Review]]  # theme id -> ref -> review

    def find(self, ref: str) -> tuple[str, Review] | None:
        for theme_id, reviews in self.by_theme.items():
            if ref in reviews:
                return theme_id, reviews[ref]
        return None


def collect_evidence(
    ranking: Ranking, reviews: Sequence[Review], classifications: Mapping[str, Classification]
) -> Evidence:
    by_theme = {}
    number = 0
    for theme in ranking.top:
        by_theme[theme.theme_id] = {}
        for review in quote_candidates(reviews, classifications, theme.theme_id):
            number += 1
            by_theme[theme.theme_id][f"r{number:02d}"] = review
    return Evidence(by_theme=by_theme)


def _schema(theme_ids: list[str], refs: list[str]) -> dict[str, Any]:
    text = {"type": "string"}
    theme = {"type": "string", "enum": theme_ids}
    ref = {"type": "string", "enum": refs}

    def items(**properties: Any) -> dict[str, Any]:
        return {"type": "array", "items": {
            "type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False,
        }}

    properties = {
        "themes": items(theme_id=theme, summary=text),
        "quotes": items(theme_id=theme, ref=ref, text=text),
        "actions": items(theme_id=theme, action=text, evidence_refs={"type": "array", "items": ref}),
    }
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


def request_note(
    llm: JSONClient,
    ranking: Ranking,
    themes: ThemeSet,
    evidence: Evidence,
    previous: dict[str, Any] | None = None,
    errors: Sequence[str] = (),
) -> dict[str, Any]:
    """One attempt. After a failed one, `previous` and `errors` say what to correct."""
    definitions = {t.id: t.definition for t in themes.themes}
    data: dict[str, Any] = {"themes": [
        {
            "theme_id": t.theme_id,
            "name": t.name,
            "definition": definitions[t.theme_id],
            "review_count": t.count,
            "average_rating": t.average_rating,
            "reviews": [{"ref": ref, "rating": r.rating, "text": r.text}
                        for ref, r in evidence.by_theme[t.theme_id].items()],
        }
        for t in ranking.top
    ]}
    if errors:
        data["your_previous_answer"] = previous
        data["correct_these_errors"] = list(errors)
    refs = [ref for reviews in evidence.by_theme.values() for ref in reviews]
    return llm.complete_json(
        system=(PROMPTS_DIR / "write_note.txt").read_text(encoding="utf-8"),
        user=json.dumps(data, ensure_ascii=False),
        schema_name="pulse_note",
        schema=_schema([t.theme_id for t in ranking.top], refs),
        max_output_tokens=2000,
    )


def _date(moment: datetime) -> str:
    return f"{moment.day} {moment:%b %Y}"


def _change(change: int | None) -> str:
    if change is None:
        return ""
    return f", {change:+d} since last note" if change else ", no change"


def _theme_line(place: int, t: ThemeStats, summary: str) -> str:
    noun = "review" if t.count == 1 else "reviews"
    return f"{place}. {t.name} ({t.count} {noun}, {t.average_rating} stars{_change(t.change)}): {summary}"


def render_note(
    note: PulseNote,
    ranking: Ranking,
    evidence: Evidence,
    reviews: Sequence[Review],
    week_start: datetime,
    warnings: Sequence[str],
) -> str:
    """Plain text, because both the Docs and the Gmail tool take plain text."""
    summaries = {t.theme_id: t.summary for t in note.themes}
    quotes = {q.theme_id: q for q in note.quotes}
    actions = {a.theme_id: a.action for a in note.actions}
    dates = [r.review_date for r in reviews]

    lines = [
        f"GROWW REVIEW PULSE | Week of {_date(week_start)}",
        f"{ranking.total} detailed English Google Play reviews, {_date(min(dates))} to {_date(max(dates))}",
        "",
        "TOP THEMES",
    ]
    for place, t in enumerate(ranking.top, 1):
        lines.append(_theme_line(place, t, summaries.get(t.theme_id, "")))
    lines += ["", "WHAT USERS SAID"]
    for t in ranking.top:
        quote = quotes.get(t.theme_id)
        found = evidence.find(quote.ref) if quote else None
        if quote and found:
            stars = found[1].rating
            lines.append(f'"{quote.text}" ({stars} {"star" if stars == 1 else "stars"})')
    lines += ["", "ACTION IDEAS"]
    for place, t in enumerate(ranking.top, 1):
        lines.append(f"{place}. {actions.get(t.theme_id, '')} [{t.name}]")
    if warnings:
        lines += ["", "Note: " + " ".join(warnings)]
    return "\n".join(lines)
