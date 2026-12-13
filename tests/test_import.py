import json
import logging
import shutil

import pytest

from conftest import FIXTURES, NOW, utc
from pulse.pipeline import import_reviews
from pulse.settings import load_settings
from pulse.sources.base import SourceError
from pulse.sources.file_import import FileImportSource

SINCE = utc(2026, 9, 1)
GOOD = {"reviewId": "a", "score": 4, "content": "Nice app", "at": "2026-10-01 10:00:00"}


@pytest.fixture
def source(tmp_path):
    return make_source(tmp_path)


def make_source(folder, **changes):
    settings = load_settings().play_store
    return FileImportSource(folder, settings.model_copy(update=changes))


def write_jsonl(folder, *rows, name="r.jsonl"):
    lines = [row if isinstance(row, str) else json.dumps(row) for row in rows]
    (folder / name).write_text("\n".join(lines), encoding="utf-8")


def test_sample_export_end_to_end(tmp_path, source, store, caplog):
    caplog.set_level(logging.DEBUG)
    shutil.copy(FIXTURES / "play_store_sample.csv", tmp_path)
    first = import_reviews(source, store, 12, NOW)
    assert (first.coverage.in_window, first.coverage.rejected) == (150, 3)
    assert first.coverage.oldest == utc(2026, 9, 21, 3, 30)  # 09:00 in India
    assert first.filtered == {"too_short": 55, "emoji": 10, "not_english": 10, "repeated_text": 63}
    assert first.saved == (12, 0, 0)
    assert list(tmp_path.iterdir()) == []  # the raw file is gone

    shutil.copy(FIXTURES / "play_store_sample.csv", tmp_path)
    assert import_reviews(source, store, 12, NOW).saved == (0, 0, 12)
    stored = "".join(r.model_dump_json() for r in store.get_reviews(SINCE, NOW))
    for text in (stored, caplog.text):
        assert "Invented Person" not in text
        assert "9876543210" not in text


def test_copied_text_counts_once_but_an_edited_rating_is_kept(tmp_path, source, store):
    text = "Stop loss did not trigger even after the price crossed my limit today"
    write_jsonl(tmp_path, GOOD | {"content": text}, GOOD | {"reviewId": "b", "content": text.upper()})
    assert import_reviews(source, store, 12, NOW).saved == (1, 0, 0)
    write_jsonl(tmp_path, GOOD | {"content": text, "score": 1}, GOOD | {"reviewId": "c", "content": text})
    second = import_reviews(source, store, 12, NOW)
    assert second.saved == (0, 1, 0)
    assert second.filtered == {"repeated_text": 1}


def test_jsonl_with_bad_lines_and_old_reviews(tmp_path, source):
    write_jsonl(tmp_path, GOOD, "{not json", "[1, 2]", GOOD | {"reviewId": "b", "at": "2026-08-01"},
                GOOD | {"reviewId": "c", "at": "2026-10-01T10:00:00Z"})
    result = source.fetch(SINCE)
    assert (result.coverage.in_window, result.coverage.out_of_window, result.coverage.rejected) == (2, 1, 2)
    assert [r.review_date.hour for r in result.reviews] == [4, 10]  # India time, then explicit UTC


def test_excel_byte_order_mark(tmp_path, source):
    (tmp_path / "r.csv").write_text(
        "reviewId,score,content,at\na,4,Nice app,2026-10-01 10:00:00\n", encoding="utf-8-sig")
    assert source.fetch(SINCE).reviews[0].store_review_id == "a"


def test_missing_required_column_stops_and_keeps_the_file(tmp_path, source, store):
    write_jsonl(tmp_path, {"reviewId": "a", "stars": 4, "content": "Nice app", "at": "2026-10-01"})
    with pytest.raises(SourceError, match="score"):
        import_reviews(source, store, 12, NOW)
    assert (tmp_path / "r.jsonl").exists()


def test_missing_optional_columns_are_fine(tmp_path, source):
    write_jsonl(tmp_path, {"score": 4, "content": "Nice app", "at": "2026-10-01"})
    review = source.fetch(SINCE).reviews[0]
    assert review.store_review_id is None and review.app_version is None


def test_ambiguous_dates_need_a_format(tmp_path):
    write_jsonl(tmp_path, GOOD | {"at": "03/10/2026"})
    with pytest.raises(SourceError, match="date_format"):
        make_source(tmp_path).fetch(SINCE)
    review = make_source(tmp_path, date_format="%d/%m/%Y").fetch(SINCE).reviews[0]
    assert review.review_date == utc(2026, 10, 2, 18, 30)


def test_file_survives_when_saving_fails(tmp_path, source, store):
    shutil.copy(FIXTURES / "play_store_sample.csv", tmp_path)
    store.close()
    with pytest.raises(Exception):
        import_reviews(source, store, 12, NOW)
    assert (tmp_path / "play_store_sample.csv").exists()


def test_empty_folder(source, store):
    assert import_reviews(source, store, 12, NOW).coverage.files == 0
