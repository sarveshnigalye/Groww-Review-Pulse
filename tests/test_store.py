import logging

import pytest
from pydantic import ValidationError

from conftest import NOW, raw, utc
from test_clean import PII
from pulse.models import Classification, RawReview, Run
from pulse.store import Store, make_review_key


def test_no_pii_reaches_the_database_file(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    path = tmp_path / "pulse.db"
    with Store(path) as store:
        store.add_reviews(
            raw(text, store_review_id=f"store-id-{i}", title=text, app_version=secret)
            for i, (secret, text, _) in enumerate(PII)
        )
        assert store.count_reviews() == len(PII)
        store.export_jsonl(tmp_path / "reviews.jsonl")
    for file in tmp_path.iterdir():
        content = file.read_bytes()
        for i, (secret, _, _) in enumerate(PII):
            assert secret.encode() not in content, (file.name, secret)
            assert f"store-id-{i}".encode() not in content
    assert not any(secret in caplog.text for secret, _, _ in PII)


def test_text_is_hidden_from_repr_and_errors():
    assert "freezes" not in repr(raw())
    with pytest.raises(ValidationError) as error:
        RawReview(store="play_store", rating=9, text="secret words", review_date=NOW)
    assert "secret words" not in str(error.value)
    with pytest.raises(ValidationError):  # an author field cannot slip in
        raw(user_name="Invented Person")


def test_saving_twice_adds_nothing(store):
    assert store.add_reviews([raw()]) == (1, 0, 0)
    assert store.add_reviews([raw()]) == (0, 0, 1)


def test_edited_review_replaces_old_one_and_clears_its_theme(store):
    store.add_reviews([raw()])
    key = make_review_key(raw())
    store.save_classifications([Classification(
        review_key=key, theme_id="charts", confidence="high", contains_pii=False, language="en")], "t1", "p1")
    edited = raw("The chart works properly again after the new update", rating=5, review_date=utc(2026, 12, 5))
    assert store.add_reviews([edited]) == (0, 1, 0)
    assert store.get_reviews(utc(2026, 1, 1), NOW)[0].rating == 5
    assert store.get_classifications("t1", "p1") == {}
    assert store.add_reviews([raw()]) == (0, 0, 1)  # an older export does not undo the edit
    assert store.get_reviews(utc(2026, 1, 1), NOW)[0].rating == 5


def test_key_without_store_id_depends_on_content():
    a, b = raw(store_review_id=None), raw("Some other review text", store_review_id=None)
    assert make_review_key(a) == make_review_key(raw(store_review_id=None))
    assert make_review_key(a) != make_review_key(b)


def test_purge_keeps_window_plus_four_weeks(store):
    store.add_reviews([
        raw(store_review_id="old", review_date=utc(2026, 8, 1)),
        raw(store_review_id="buffer", review_date=utc(2026, 9, 1)),
        raw(store_review_id="new"),
    ])
    assert store.purge_old_reviews(12, NOW) == 1
    assert store.count_reviews() == 2


def test_run_round_trip(store):
    run = Run(iso_week="2026-W50", status="generated", window_start=utc(2026, 9, 20), window_end=NOW)
    store.save_run(run)
    store.save_run(run.model_copy(update={"status": "doc_done"}))
    assert store.get_run("2026-W50").status == "doc_done"
    assert store.get_run("2026-W49") is None
