import copy
import json
from datetime import timedelta

import pytest

from conftest import NOW, FakeLLM, answer, raw
from pulse.pipeline import NoteRejected, PipelineError, build_note, iso_week, week_start
from pulse.settings import load_settings
from pulse.validate import check_text, count_note_words, coverage_warnings, is_verbatim

TEXTS = {
    "orders": (1, "Stop loss did not trigger even after the price crossed my limit, case {n}"),
    "payments": (2, "My withdrawal is still pending after many days and nobody replies, case {n}"),
    "charts": (4, "Please add more indicators to the chart screen for daily traders, case {n}"),
}


def fill(store, per_theme=40, newest_days_ago=1):
    for t, (theme, (rating, text)) in enumerate(TEXTS.items()):
        store.add_reviews(
            raw(text.format(n=i), store_review_id=f"{theme}-{i}", rating=rating,
                review_date=NOW - timedelta(days=newest_days_ago + (i * 2) % 70))
            for i in range(per_theme - t)  # different counts give a fixed order
        )


def theme_of(text):
    return next(t for t, (_, template) in TEXTS.items() if text.startswith(template[:12]))


def good_note(data):
    themes = data["themes"]
    return {
        "themes": [{"theme_id": t["theme_id"], "summary": f"Users describe {t['name'].lower()} problems."} for t in themes],
        "quotes": [{"theme_id": t["theme_id"], "ref": t["reviews"][0]["ref"],
                    "text": " ".join(t["reviews"][0]["text"].split()[:8])} for t in themes],
        "actions": [{"theme_id": t["theme_id"], "action": f"Review the {t['name'].lower()} screen with the team.",
                     "evidence_refs": [t["reviews"][0]["ref"]]} for t in themes],
    }


class NoteLLM(FakeLLM):
    """Classifies by text. Each note request is answered by the next function given, then good ones."""

    def __init__(self, *spoilers):
        self.spoilers = list(spoilers)
        self.note_requests = []
        super().__init__(self._answer)

    def _answer(self, data, schema):
        if isinstance(data, list):
            return {"results": [answer(r, theme_id=theme_of(r["text"])) for r in data]}
        self.note_requests.append(data)
        note = good_note(data)
        if self.spoilers:
            note = copy.deepcopy(note)
            self.spoilers.pop(0)(note)
        return note


@pytest.fixture
def build(store, themes, tmp_path):
    def run(llm=None, now=NOW, **fields):
        llm = llm or NoteLLM()
        return build_note(llm, store, themes, load_settings(), tmp_path, now)
    return run


def test_good_note(store, build, tmp_path):
    fill(store)
    built = build()
    assert built.attempts == 1 and built.warnings == []
    assert built.words == count_note_words(built.text) <= 250
    lines = built.text.splitlines()
    assert lines[0] == "GROWW REVIEW PULSE | Week of 7 Dec 2026"
    assert lines[1].startswith("117 detailed English Google Play reviews, ")
    assert "1. Order execution (40 reviews, 1.0 stars): Users describe" in built.text
    assert [h for h in lines if h.isupper()] == ["TOP THEMES", "WHAT USERS SAID", "ACTION IDEAS"]
    assert built.text.count("stars)\n") + built.text.count("star)\n") == 3
    assert "last note" not in built.text  # nothing to compare with yet

    assert store.get_run("2026-W50").status == "generated"
    folder = tmp_path / "2026-W50"
    assert (folder / "note.txt").read_text(encoding="utf-8") == built.text
    stored = {r.review_key: r.text for r in store.get_reviews(NOW - timedelta(weeks=12), NOW)}
    evidence = json.loads((folder / "evidence.json").read_text(encoding="utf-8"))
    assert all(q["text"] in stored[q["review_key"]] for q in evidence["quotes"])
    assert all(key in stored for a in evidence["actions"] for key in a["review_keys"])


def test_change_since_previous_note(store, build):
    fill(store, per_theme=45)
    build(now=NOW - timedelta(weeks=1))
    text = build().text
    assert "since last note" in text or "no change" in text


def swap_themes(note):
    note["quotes"][0]["ref"], note["quotes"][1]["ref"] = note["quotes"][1]["ref"], note["quotes"][0]["ref"]


SPOILERS = {
    "altered quote": (lambda n: n["quotes"][0].update(text="Stop loss never triggers when the price moves"), "word for word"),
    "quote cut inside a word": (lambda n: n["quotes"][0].update(text="top loss did not trigger even after"), "word for word"),
    "quote too short": (lambda n: n["quotes"][0].update(text="Stop loss"), "2 words"),
    "quotes from the wrong theme": (swap_themes, "belongs to"),
    "missing quote": (lambda n: n["quotes"].pop(), "quotes"),
    "same theme twice": (lambda n: n["actions"][1].update(theme_id="orders"), "exactly one"),
    "action without evidence": (lambda n: n["actions"][0].update(evidence_refs=[]), "evidence_refs"),
    "action citing another theme": (lambda n: n["actions"][0].update(evidence_refs=["r40"]), "not a review of this theme"),
    "invented number": (lambda n: n["themes"][0].update(summary="About 80% of users lose money."), "digits"),
    "too long": (lambda n: n["actions"][0].update(action="Check this screen " * 80), "limit is 250"),
    "personal data": (lambda n: n["actions"][0].update(action="Call the user on 9876543210 today."), "PHONE"),
}


@pytest.mark.parametrize("spoil, message", SPOILERS.values(), ids=SPOILERS.keys())
def test_each_rule_is_sent_back_and_repaired(store, build, spoil, message):
    fill(store)
    llm = NoteLLM(spoil)
    built = build(llm)
    assert built.attempts == 2
    assert message in " ".join(llm.note_requests[1]["correct_these_errors"])
    assert "your_previous_answer" in llm.note_requests[1]


def test_gives_up_after_two_repairs(store, build, tmp_path):
    fill(store)
    llm = NoteLLM(*[SPOILERS["altered quote"][0]] * 3)
    with pytest.raises(NoteRejected):
        build(llm)
    assert len(llm.note_requests) == 3
    assert store.get_run("2026-W50").status == "failed"
    assert (tmp_path / "2026-W50" / "note.rejected.txt").exists()
    assert not (tmp_path / "2026-W50" / "note.txt").exists()


def test_too_few_reviews_stops_before_any_llm_call(store, build):
    fill(store, per_theme=10)
    llm = NoteLLM()
    with pytest.raises(PipelineError, match="Only 27 reviews"):
        build(llm)
    assert llm.calls == 0


def test_old_data_is_stated_in_the_note(store, build):
    fill(store, newest_days_ago=20)
    built = build()
    assert built.text.endswith("Note: The newest review is 20 days old.")


def test_short_period_warning():
    from pulse.store import to_review
    reviews = [to_review(raw(review_date=NOW - timedelta(days=d))) for d in (1, 20)]
    assert coverage_warnings(reviews, NOW, 14, 8) == ["The reviews cover only 2 weeks."]


def test_word_limit_is_exact():
    assert check_text("word " * 250, 250) == []
    assert "Cut at least 1 words" in check_text("word " * 251, 250)[0]


@pytest.mark.parametrize("quote, ok", [
    ("app doesn't work", True),
    ("app  doesn’t\nwork", True),
    ("App doesn't work", False),
    ("app does not work", False),
    ("doesn't work (at all)", True),
    ("pp doesn't work", False),
])
def test_verbatim(quote, ok):
    assert is_verbatim(quote, "My app doesn’t  work (at all) today") is ok


def test_weeks():
    assert iso_week(NOW) == "2026-W50"
    assert week_start("2026-W50").date().isoformat() == "2026-12-07"
