"""The run command, with the LLM and the MCP server replaced by fakes."""

from datetime import datetime, timedelta, timezone

import pytest

import pulse.__main__ as cli
from conftest import raw
from pulse.pipeline import iso_week
from pulse.store import Store
from test_note import TEXTS, NoteLLM
from test_publish import FakeServer, error


@pytest.fixture
def app(tmp_path, monkeypatch, themes):
    now = datetime.now(timezone.utc)
    server, llm = FakeServer(), NoteLLM()
    database = tmp_path / "pulse.db"
    monkeypatch.setattr(cli, "DATABASE_PATH", database)
    monkeypatch.setattr(cli, "REVIEWS_PATH", tmp_path / "reviews.jsonl")
    monkeypatch.setattr(cli, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(cli, "LOGS_DIR", tmp_path / "logs")
    monkeypatch.setattr(cli, "load_dotenv", lambda *_: None)
    monkeypatch.setattr(cli, "load_themes", lambda: themes)
    monkeypatch.setattr(cli, "_llm", lambda _: llm)
    monkeypatch.setattr(cli, "cmd_import", lambda *_: None)
    monkeypatch.setattr(cli, "Client", lambda _: server.connect())
    monkeypatch.setenv("PULSE_DOC_ID", "doc123")
    monkeypatch.setenv("PULSE_EMAIL_TO", "me@example.com")
    llm.tokens_used = 0
    with Store(database) as store:
        for t, (theme, (rating, text)) in enumerate(TEXTS.items()):
            store.add_reviews(raw(text.format(n=i), store_review_id=f"{theme}-{i}", rating=rating,
                                  review_date=now - timedelta(days=1 + 2 * i)) for i in range(38 - t))
    return server, llm, database, iso_week(now)


def test_dry_run_delivers_nothing_then_run_delivers_the_same_note(app, capsys):
    server, llm, _, week = app
    assert cli.main(["run", "--dry-run"]) == 0
    note = capsys.readouterr().out.strip().split("\n\n[")[0]
    assert server.appended == server.drafts == []
    calls = llm.calls
    assert cli.main(["run"]) == 0
    assert llm.calls == calls  # the checked note is used, not a new one
    assert server.appended == [("doc123", f"{note}\n")]
    assert cli.main(["run"]) == 0
    assert (len(server.appended), len(server.drafts)) == (1, 1)
    assert cli.main(["run", "--dry-run"]) == 1  # a delivered note is final
    assert cli.main(["status"]) == 0
    assert f"{week}  draft_done" in capsys.readouterr().out


def test_missing_configuration_stops_before_any_llm_call(app, monkeypatch, capsys):
    _, llm, _, _ = app
    monkeypatch.delenv("PULSE_DOC_ID")
    assert cli.main(["run"]) == 1
    assert llm.calls == 0
    assert "PULSE_DOC_ID" in capsys.readouterr().err


def test_interrupted_delivery_can_be_resolved(app, capsys):
    server, _, database, week = app
    server.replies["append"] = RuntimeError("lost")
    assert cli.main(["run"]) == 1
    assert "resolve" in capsys.readouterr().err
    server.replies["append"] = "Content successfully appended"
    assert cli.main(["run"]) == 1  # still waiting for a person
    assert cli.main(["resolve", week, "doc", "done"]) == 0
    assert cli.main(["run"]) == 0
    assert (len(server.appended), len(server.drafts)) == (1, 1)


def logs(database):
    return [p.read_text(encoding="utf-8") for p in sorted((database.parent / "logs").glob("*.log"))]


def test_failure_is_logged_without_review_text_or_addresses(app):
    server, _, database, _ = app
    server.replies["append"] = error("INVALID_INPUT", "Invalid recipient email address 'me@example.com'.")
    assert cli.main(["run"]) == 1
    text = logs(database)[-1]
    assert "ERROR INVALID_INPUT: Invalid recipient" in text
    assert "me@example.com" not in text
    assert "Stop loss" not in text and "withdrawal" not in text


def test_send_replaces_the_draft_only_when_asked(app, capsys):
    server, _, _, _ = app
    assert cli.main(["run", "--send"]) == 0
    assert (len(server.appended), len(server.sent), len(server.drafts)) == (1, 1, 0)
    assert "sent by email" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["run", "--send", "--dry-run"])


def test_old_logs_are_removed(app, monkeypatch):
    _, _, database, _ = app
    folder = database.parent / "logs"
    folder.mkdir()
    for i in range(30):
        (folder / f"2020-01-{i:02d}_run.log").write_text("old", encoding="utf-8")
    assert cli.main(["status"]) == 0
    assert len(logs(database)) == cli.LOGS_KEPT


def test_check_reports_each_problem_and_writes_nothing(app, monkeypatch, capsys):
    server, _, _, _ = app
    monkeypatch.setenv("GROQ_API_KEY", "invented")
    assert cli.main(["check"]) == 0
    assert capsys.readouterr().out.count("OK ") == 5
    monkeypatch.delenv("GROQ_API_KEY")
    monkeypatch.delenv("PULSE_EMAIL_TO")
    assert cli.main(["check"]) == 1
    out = capsys.readouterr().out
    assert "PROBLEM  Groq key" in out and "PROBLEM  Delivery settings" in out
    assert server.appended == server.drafts == server.sent == []
