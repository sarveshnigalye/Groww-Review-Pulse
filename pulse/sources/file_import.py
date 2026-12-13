"""Import Play Store reviews from CSV or JSONL exports.

Only mapped columns are read, so usernames and developer replies are dropped here
and never stored or logged.
"""

from __future__ import annotations

import csv
import io
import json
import logging
from collections.abc import Iterator
from datetime import datetime, timezone, tzinfo
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from pulse.models import PLAY_STORE, Coverage, RawReview, SourceResult
from pulse.settings import ColumnMap, PlayStoreSettings
from pulse.sources.base import SourceError

log = logging.getLogger(__name__)

csv.field_size_limit(10_000_000)


class FileImportSource:
    store = PLAY_STORE

    def __init__(self, import_dir: Path, settings: PlayStoreSettings):
        self._dir = import_dir
        self._columns: ColumnMap = settings.columns
        self._date_format = settings.date_format
        self._zone: tzinfo = settings.zone
        self._read: list[Path] = []

    def fetch(self, since: datetime) -> SourceResult:
        self._read = []
        reviews: list[RawReview] = []
        rejected = out_of_window = 0
        files = sorted(p for p in self._dir.glob("*") if p.suffix.lower() in (".csv", ".jsonl"))
        for path in files:
            before = len(reviews)
            file_rejected = file_old = 0
            for row in self._rows(path):
                review = self._parse(row)
                if review is None:
                    file_rejected += 1
                elif review.review_date < since:
                    file_old += 1
                else:
                    reviews.append(review)
            usable = len(reviews) - before + file_old
            if file_rejected and not usable:
                raise SourceError(
                    f"{path.name}: none of the {file_rejected} rows could be read. "
                    "Check play_store.columns and play_store.date_format in settings.yaml."
                )
            log.info("%s: %d in window, %d older, %d rejected", path.name, len(reviews) - before,
                     file_old, file_rejected)
            rejected += file_rejected
            out_of_window += file_old
            self._read.append(path)

        dates = [r.review_date for r in reviews]
        return SourceResult(
            reviews=reviews,
            coverage=Coverage(
                files=len(files),
                in_window=len(reviews),
                out_of_window=out_of_window,
                rejected=rejected,
                oldest=min(dates, default=None),
                newest=max(dates, default=None),
            ),
        )

    def discard(self) -> None:
        for path in self._read:
            path.unlink(missing_ok=True)
        log.info("Import files deleted: %d", len(self._read))
        self._read = []

    def _rows(self, path: Path) -> Iterator[dict[str, Any]]:
        try:
            # utf-8-sig also accepts files without the byte-order mark Excel adds.
            content = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            raise SourceError(f"{path.name} is not UTF-8. Save it again as UTF-8.") from None

        if path.suffix.lower() == ".csv":
            reader = csv.DictReader(io.StringIO(content, newline=""))
            self._check_columns(path, set(reader.fieldnames or []))
            yield from reader
            return

        rows = []
        for line in content.splitlines():
            if line.strip():
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    row = None
                rows.append(row if isinstance(row, dict) else {})
        self._check_columns(path, {key for row in rows for key in row})
        yield from rows

    def _check_columns(self, path: Path, found: set[str]) -> None:
        c = self._columns
        missing = [name for name in (c.rating, c.text, c.date) if name not in found]
        if missing:
            raise SourceError(
                f"{path.name} has no column named {', '.join(missing)}. "
                "Update play_store.columns in settings.yaml."
            )
        for name in (c.id, c.title, c.version):
            if name and name not in found:
                log.warning("%s has no optional column %s", path.name, name)

    def _parse(self, row: dict[str, Any]) -> RawReview | None:
        def value(column: str | None) -> str | None:
            raw = row.get(column) if column else None
            return str(raw).strip() or None if raw is not None else None

        c = self._columns
        try:
            return RawReview(
                store=self.store,
                store_review_id=value(c.id),
                rating=value(c.rating),
                title=value(c.title),
                text=value(c.text),
                review_date=self._parse_date(value(c.date) or ""),
                app_version=value(c.version),
            )
        except (ValidationError, ValueError):
            return None

    def _parse_date(self, text: str) -> datetime:
        """ISO 8601 unless date_format is set. Ambiguous dates are never guessed."""
        if self._date_format:
            moment = datetime.strptime(text, self._date_format)
        else:
            moment = datetime.fromisoformat(text)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=self._zone)
        return moment.astimezone(timezone.utc)
