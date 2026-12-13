"""SQLite storage.

add_reviews() accepts unredacted reviews and always cleans them itself, so no
caller can write raw text to disk by mistake.
"""

from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

from pulse.clean import clean_text
from pulse.models import Classification, RawReview, Review, Run

log = logging.getLogger(__name__)

RETENTION_BUFFER_WEEKS = 4

_VERSION = re.compile(r"\d{1,4}(?:\.\d{1,6}){1,3}")  # anything else in that column is dropped

_SCHEMA = """
CREATE TABLE IF NOT EXISTS reviews (
    review_key    TEXT PRIMARY KEY,   -- hash of store + store review ID
    store         TEXT NOT NULL,      -- 'play_store'; kept so stores can be added
    rating        INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
    title         TEXT,
    text          TEXT NOT NULL,      -- after PII redaction
    review_date   TEXT NOT NULL,      -- ISO 8601, UTC
    app_version   TEXT,
    has_redaction INTEGER NOT NULL DEFAULT 0,
    first_seen    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS reviews_by_date ON reviews (review_date);

CREATE TABLE IF NOT EXISTS classifications (
    review_key     TEXT NOT NULL REFERENCES reviews(review_key) ON DELETE CASCADE,
    themes_version TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    theme_id       TEXT NOT NULL,
    confidence     TEXT NOT NULL,
    contains_pii   INTEGER NOT NULL,
    language       TEXT NOT NULL,
    PRIMARY KEY (review_key, themes_version, prompt_version)
);

CREATE TABLE IF NOT EXISTS runs (
    iso_week      TEXT PRIMARY KEY,   -- e.g. 2026-W51
    status        TEXT NOT NULL,
    window_start  TEXT NOT NULL,
    window_end    TEXT NOT NULL,
    note_json     TEXT,
    stats_json    TEXT,
    coverage_json TEXT,
    updated_at    TEXT NOT NULL
);
"""

_REVIEW_COLUMNS = "review_key, store, rating, title, text, review_date, app_version, has_redaction"


class AddResult(NamedTuple):
    added: int
    updated: int
    unchanged: int


def make_review_key(raw: RawReview) -> str:
    """Stable key that does not expose the store's own review ID."""
    if raw.store_review_id:
        parts = [raw.store, "id", raw.store_review_id]
    else:
        text = " ".join(raw.text.split())
        parts = [raw.store, "content", raw.review_date.date().isoformat(), str(raw.rating), text]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:32]


def to_review(raw: RawReview) -> Review:
    text = clean_text(raw.text)
    title = clean_text(raw.title or "")
    version = (raw.app_version or "").strip()
    return Review(
        review_key=make_review_key(raw),
        store=raw.store,
        rating=raw.rating,
        title=title.text or None,
        text=text.text,
        review_date=raw.review_date,
        app_version=version if _VERSION.fullmatch(version) else None,
        has_redaction=text.has_redaction or title.has_redaction,
    )


def _iso(moment: datetime) -> str:
    # Fixed width, so comparing strings in SQL compares dates.
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Store:
    """Use as a context manager: with Store(path) as store: ..."""

    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(_SCHEMA)

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._db.close()

    # Reviews

    def add_reviews(self, raw_reviews: Iterable[RawReview]) -> AddResult:
        """Clean and save reviews, all or nothing.

        A review edited by its author replaces the stored version, and its themes are
        cleared. An older export never overwrites a newer version.
        """
        added = updated = unchanged = 0
        now = _iso(datetime.now(timezone.utc))
        with self._db:
            for raw in raw_reviews:
                review = to_review(raw)
                row = (
                    review.review_key, review.store, review.rating, review.title, review.text,
                    _iso(review.review_date), review.app_version, int(review.has_redaction),
                )
                old = self._db.execute(
                    f"SELECT {_REVIEW_COLUMNS} FROM reviews WHERE review_key = ?", (review.review_key,)
                ).fetchone()
                if old is None:
                    self._db.execute(
                        f"INSERT INTO reviews ({_REVIEW_COLUMNS}, first_seen) VALUES (?,?,?,?,?,?,?,?,?)",
                        (*row, now),
                    )
                    added += 1
                elif tuple(old) == row or row[5] < old["review_date"]:
                    unchanged += 1
                else:
                    self._db.execute(
                        "UPDATE reviews SET rating=?, title=?, text=?, review_date=?, app_version=?, "
                        "has_redaction=? WHERE review_key=?",
                        (*row[2:], review.review_key),
                    )
                    self._db.execute("DELETE FROM classifications WHERE review_key=?", (review.review_key,))
                    updated += 1
        log.info("Reviews saved: %d added, %d updated, %d unchanged", added, updated, unchanged)
        return AddResult(added, updated, unchanged)

    def export_jsonl(self, path: Path) -> int:
        """Write the stored (cleaned, redacted) reviews to a file people can open."""
        reviews = self._reviews("", ())
        with path.open("w", encoding="utf-8", newline="\n") as out:
            for r in reviews:
                out.write(r.model_dump_json(exclude_none=True) + "\n")
        return len(reviews)

    def count_reviews(self) -> int:
        return self._db.execute("SELECT COUNT(*) FROM reviews").fetchone()[0]

    def get_reviews(self, since: datetime, until: datetime) -> list[Review]:
        """Reviews in the period, both ends included, newest first."""
        return self._reviews("WHERE review_date BETWEEN ? AND ?", (_iso(since), _iso(until)))

    def get_unclassified(
        self, since: datetime, until: datetime, themes_version: str, prompt_version: str
    ) -> list[Review]:
        return self._reviews(
            "WHERE review_date BETWEEN ? AND ? AND NOT EXISTS ("
            "SELECT 1 FROM classifications c WHERE c.review_key = reviews.review_key "
            "AND c.themes_version = ? AND c.prompt_version = ?)",
            (_iso(since), _iso(until), themes_version, prompt_version),
        )

    def _reviews(self, where: str, params: tuple) -> list[Review]:
        rows = self._db.execute(
            f"SELECT {_REVIEW_COLUMNS} FROM reviews {where} ORDER BY review_date DESC, review_key", params
        )
        return [Review.model_validate(dict(row)) for row in rows]

    def purge_old_reviews(self, window_weeks: int, now: datetime | None = None) -> int:
        """Delete reviews older than the window plus the retention buffer."""
        now = now or datetime.now(timezone.utc)
        cutoff = now - timedelta(weeks=window_weeks + RETENTION_BUFFER_WEEKS)
        with self._db:
            deleted = self._db.execute("DELETE FROM reviews WHERE review_date < ?", (_iso(cutoff),)).rowcount
        if deleted:
            log.info("Old reviews deleted: %d", deleted)
        return deleted

    # Classifications

    def save_classifications(
        self, items: Iterable[Classification], themes_version: str, prompt_version: str
    ) -> None:
        with self._db:
            self._db.executemany(
                "INSERT OR REPLACE INTO classifications (review_key, themes_version, prompt_version, "
                "theme_id, confidence, contains_pii, language) VALUES (?,?,?,?,?,?,?)",
                [
                    (c.review_key, themes_version, prompt_version, c.theme_id, c.confidence,
                     int(c.contains_pii), c.language)
                    for c in items
                ],
            )

    def get_classifications(self, themes_version: str, prompt_version: str) -> dict[str, Classification]:
        rows = self._db.execute(
            "SELECT review_key, theme_id, confidence, contains_pii, language FROM classifications "
            "WHERE themes_version = ? AND prompt_version = ?",
            (themes_version, prompt_version),
        )
        return {row["review_key"]: Classification.model_validate(dict(row)) for row in rows}

    # Run ledger

    def save_run(self, run: Run) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO runs (iso_week, status, window_start, window_end, note_json, "
                "stats_json, coverage_json, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (run.iso_week, run.status, _iso(run.window_start), _iso(run.window_end), run.note_json,
                 run.stats_json, run.coverage_json, _iso(datetime.now(timezone.utc))),
            )

    def get_run(self, iso_week: str) -> Run | None:
        return next(iter(self._runs("WHERE iso_week = ?", (iso_week,))), None)

    def get_previous_run(self, iso_week: str) -> Run | None:
        """The latest earlier week that has statistics to compare with."""
        return next(iter(self._runs("WHERE iso_week < ? AND stats_json IS NOT NULL", (iso_week,))), None)

    def list_runs(self) -> list[Run]:
        return self._runs("", ())

    def _runs(self, where: str, params: tuple) -> list[Run]:
        rows = self._db.execute(
            "SELECT iso_week, status, window_start, window_end, note_json, stats_json, coverage_json "
            f"FROM runs {where} ORDER BY iso_week DESC", params
        )
        return [Run.model_validate(dict(row)) for row in rows]
