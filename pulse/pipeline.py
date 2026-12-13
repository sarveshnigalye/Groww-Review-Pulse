"""Stage order: import, classify, rank, write, validate. Delivery is in publish.py."""

from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, NamedTuple

from pulse.clean import clean_text
from pulse.filters import REPEATED, rejection_reason
from pulse.models import Coverage, PulseNote, Run
from pulse.note import Evidence, collect_evidence, render_note, request_note
from pulse.rank import TOP_THEMES, Ranking, rank_themes
from pulse.settings import Settings
from pulse.sources.base import ReviewSource
from pulse.store import AddResult, Store, make_review_key
from pulse.themes import JSONClient, ThemeSet, classify_reviews, prompt_version
from pulse.validate import (
    check_content, check_text, count_note_words, coverage_warnings, parse_note,
)

log = logging.getLogger(__name__)


class PipelineError(Exception):
    """The run stopped before anything was delivered."""


class NoteRejected(PipelineError):
    """The note still failed validation after the allowed repairs."""


class ImportSummary(NamedTuple):
    coverage: Coverage
    filtered: dict[str, int]
    saved: AddResult
    purged: int


class BuiltNote(NamedTuple):
    run: Run
    text: str
    words: int
    attempts: int
    warnings: list[str]


def window_start(window_weeks: int, now: datetime | None = None) -> datetime:
    return (now or datetime.now(timezone.utc)) - timedelta(weeks=window_weeks)


def iso_week(now: datetime) -> str:
    year, week, _ = now.isocalendar()
    return f"{year}-W{week:02d}"


def week_start(week: str) -> datetime:
    """Monday of an ISO week such as 2026-W50."""
    monday = datetime.strptime(f"{week}-1", "%G-W%V-%u").date()
    return datetime.combine(monday, time(), timezone.utc)


def import_reviews(
    source: ReviewSource, store: Store, window_weeks: int, now: datetime | None = None
) -> ImportSummary:
    """Read, filter, clean and save. The raw file is removed only once that has worked."""
    since = window_start(window_weeks, now)
    result = source.fetch(since)
    filtered: Counter[str] = Counter()
    kept = []
    # The same text posted as several reviews counts once, so copies cannot inflate a theme.
    seen = {r.text.lower(): r.review_key for r in store.get_reviews(since, now or datetime.now(timezone.utc))}
    for review in result.reviews:
        reason = rejection_reason(review.text)
        if not reason:
            key = make_review_key(review)
            if seen.setdefault(clean_text(review.text).text.lower(), key) != key:
                reason = REPEATED
        if reason:
            filtered[reason] += 1
        else:
            kept.append(review)
    saved = store.add_reviews(kept)
    purged = store.purge_old_reviews(window_weeks, now)
    source.discard()
    log.info("Filtered out: %s", dict(filtered) or "none")
    return ImportSummary(result.coverage, dict(filtered), saved, purged)


def build_note(
    llm: JSONClient, store: Store, themes: ThemeSet, settings: Settings, runs_dir: Path, now: datetime
) -> BuiltNote:
    """Produce a validated note and save it in the ledger as 'generated'."""
    week = iso_week(now)
    since = window_start(settings.window_weeks, now)
    reviews = store.get_reviews(since, now)
    if len(reviews) < settings.min_reviews:
        raise PipelineError(
            f"Only {len(reviews)} reviews in the window; at least {settings.min_reviews} are needed. "
            "Import a newer export."
        )

    classify_reviews(llm, store, themes, since, now, settings.llm.batch_size)
    results = store.get_classifications(themes.version, prompt_version(llm.model))
    last = store.get_previous_run(week)
    previous = Ranking.model_validate_json(last.stats_json) if last and last.stats_json else None
    ranking = rank_themes(reviews, results, themes, previous)
    evidence = collect_evidence(ranking, reviews, results)
    if len(ranking.top) < TOP_THEMES or not all(evidence.by_theme.values()):
        raise PipelineError("Fewer than three themes have reviews that can be quoted. Revise themes.yaml.")

    warnings = coverage_warnings(reviews, now, settings.stale_after_days, settings.min_span_weeks)
    folder = runs_dir / week
    folder.mkdir(parents=True, exist_ok=True)

    def record(status: str, **fields: Any) -> Run:
        run = Run(iso_week=week, status=status, window_start=since, window_end=now,
                  coverage_json=json.dumps({"reviews": len(reviews), "warnings": warnings}), **fields)
        store.save_run(run)
        return run

    payload: dict[str, Any] | None = None
    errors: list[str] = []
    history: list[list[str]] = []
    text = ""
    for attempt in range(1, settings.llm.max_repairs + 2):
        payload = request_note(llm, ranking, themes, evidence, payload, errors)
        note, errors = parse_note(payload)
        if note:
            text = render_note(note, ranking, evidence, reviews, week_start(week), warnings)
            errors = check_content(note, ranking, evidence) + check_text(text, settings.max_words)
        history.append(errors)
        log.info("Note attempt %d: %d problems", attempt, len(errors))
        if note and not errors:
            _save_files(folder, "note.txt", text, history, note, evidence)
            run = record("generated", note_json=json.dumps({"text": text}, ensure_ascii=False),
                         stats_json=ranking.model_dump_json())
            return BuiltNote(run, text, count_note_words(text), attempt, warnings)

    _save_files(folder, "note.rejected.txt", text or json.dumps(payload, ensure_ascii=False), history)
    record("failed")
    raise NoteRejected(f"The note failed validation {len(history)} times. Nothing was delivered. See {folder}")


def _save_files(
    folder: Path, name: str, text: str, history: list[list[str]],
    note: PulseNote | None = None, evidence: Evidence | None = None,
) -> None:
    """Keep the note, the result of each validation, and what each claim is based on."""
    for old in ("note.txt", "note.rejected.txt", "evidence.json"):
        (folder / old).unlink(missing_ok=True)

    def write(filename: str, content: str) -> None:
        (folder / filename).write_text(content, encoding="utf-8", newline="\n")

    write(name, text)
    write("validation.json", json.dumps({"attempts": history}, ensure_ascii=False, indent=2))
    if note and evidence:
        def key(ref: str) -> str:
            found = evidence.find(ref)
            return found[1].review_key if found else ""

        write("evidence.json", json.dumps({
            "quotes": [{"theme_id": q.theme_id, "text": q.text, "review_key": key(q.ref)} for q in note.quotes],
            "actions": [{"theme_id": a.theme_id, "action": a.action,
                         "review_keys": [key(ref) for ref in a.evidence_refs]} for a in note.actions],
        }, ensure_ascii=False, indent=2))
