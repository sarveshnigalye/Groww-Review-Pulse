import json

import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent

from conftest import NOW, utc
from pulse.models import Run
from pulse.publish import (
    DeliveryError, DeliveryTarget, DeliveryUnknown, call_tool, deliver, load_target, resolve, stdio_server,
)
from pulse.settings import load_settings

TARGET = DeliveryTarget("doc123", "me@example.com")
WEEK = "2026-W50"
APPENDED = {"ok": True, "action": "google_docs_append_content", "status": "appended", "documentId": "doc123"}
DRAFTED = {"ok": True, "action": "gmail_create_draft", "status": "draft_created", "draftId": "1"}

SENT = {"ok": True, "action": "gmail_send_email", "status": "sent", "messageId": "1"}


def error(code, message="details", retryable=False):
    return {"ok": False, "action": "any", "error": {"code": code, "message": message, "retryable": retryable}}


class FakeServer:
    """An in-memory MCP server with the same tools as the real one. Replies can be changed."""

    def __init__(self, append=APPENDED, draft=DRAFTED, offer_draft=True):
        self.replies = {"append": append, "draft": draft, "send": SENT}
        self.appended, self.drafts, self.sent = [], [], []
        self.server = MCPServer(name="fake")

        @self.server.tool()
        def google_docs_append_content(documentId: str, content: str) -> CallToolResult:
            self.appended.append((documentId, content))
            return self._reply("append")

        @self.server.tool()
        def gmail_send_email(to: list[str], subject: str, body: str) -> CallToolResult:
            self.sent.append(to)
            return self._reply("send")

        if offer_draft:
            @self.server.tool()
            def gmail_create_draft(to: list[str], subject: str, body: str) -> CallToolResult:
                self.drafts.append({"to": to, "subject": subject, "body": body})
                return self._reply("draft")

    def _reply(self, name):
        reply = self.replies[name]
        if isinstance(reply, Exception):
            raise reply
        text = reply if isinstance(reply, str) else json.dumps(reply)
        failed = isinstance(reply, dict) and not reply["ok"]
        return CallToolResult(content=[TextContent(type="text", text=text)], is_error=failed)

    def connect(self):
        return Client(self.server)


@pytest.fixture
def saved(store):
    run = Run(iso_week=WEEK, status="generated", window_start=utc(2026, 9, 20), window_end=NOW,
              note_json=json.dumps({"text": "THE NOTE"}))
    store.save_run(run)
    return run


def status(store):
    return store.get_run(WEEK).status


async def test_one_entry_and_one_draft_even_when_run_twice(store, saved):
    server = FakeServer()
    run = await deliver(store, saved, TARGET, server.connect)
    assert run.status == status(store) == "draft_done"
    await deliver(store, store.get_run(WEEK), TARGET, server.connect)
    assert server.appended == [("doc123", "THE NOTE\n")]
    assert len(server.drafts) == 1
    draft = server.drafts[0]
    assert draft["to"] == ["me@example.com"]
    assert draft["subject"] == "Groww review pulse: week of 7 Dec 2026"
    assert "THE NOTE" in draft["body"] and "https://docs.google.com/document/d/doc123/edit" in draft["body"]
    assert server.sent == []


@pytest.mark.parametrize("code", [
    "INVALID_INPUT", "PAYLOAD_TOO_LARGE", "AUTH_NOT_CONFIGURED", "GOOGLE_AUTH_REQUIRED",
    "GOOGLE_TOKEN_REFRESH_FAILED", "INSUFFICIENT_SCOPE", "DOC_NOT_FOUND", "DOC_PERMISSION_DENIED",
    "GOOGLE_RATE_LIMITED",
])
async def test_failed_append_creates_no_draft_and_can_be_retried(store, saved, code):
    server = FakeServer(append=error(code))
    with pytest.raises(DeliveryError, match=code) as caught:
        await deliver(store, saved, TARGET, server.connect)
    assert not isinstance(caught.value, DeliveryUnknown)
    assert server.drafts == []
    assert status(store) == "generated"


async def test_failed_draft_resumes_without_a_second_append(store, saved):
    server = FakeServer(draft=error("GOOGLE_AUTH_REQUIRED", "log in"))
    with pytest.raises(DeliveryError, match="log in"):
        await deliver(store, saved, TARGET, server.connect)
    assert status(store) == "doc_done"
    server.replies["draft"] = DRAFTED
    await deliver(store, store.get_run(WEEK), TARGET, server.connect)
    assert status(store) == "draft_done"
    assert len(server.appended) == 1


@pytest.mark.parametrize("reply", [
    RuntimeError("connection lost"),
    error("DOC_APPEND_FAILED"),
    error("GOOGLE_API_UNAVAILABLE", retryable=True),
    error("INTERNAL_ERROR"),
    error("A_NEW_CODE"),
    "plain text",
    "[1, 2]",
    {"ok": True, "status": "something_else"},
])
async def test_uncertain_write_is_never_retried(store, saved, reply):
    server = FakeServer(append=reply)
    with pytest.raises(DeliveryUnknown, match="resolve 2026-W50 doc"):
        await deliver(store, saved, TARGET, server.connect)
    assert status(store) == "doc_pending"
    with pytest.raises(DeliveryUnknown):
        await deliver(store, store.get_run(WEEK), TARGET, server.connect)
    assert len(server.appended) == 1
    assert server.drafts == []


async def test_missing_tool_stops_before_any_write(store, saved):
    server = FakeServer(offer_draft=False)
    with pytest.raises(DeliveryError, match="gmail_create_draft"):
        await deliver(store, saved, TARGET, server.connect)
    assert server.appended == []
    assert status(store) == "generated"


async def test_server_that_does_not_start(store, saved):
    def connect():
        raise OSError("no such program")
    with pytest.raises(DeliveryError, match="could not be used"):
        await deliver(store, saved, TARGET, connect)
    assert status(store) == "generated"


async def test_sending_is_blocked():
    server = FakeServer()
    async with server.connect() as client:
        with pytest.raises(DeliveryError, match="not allowed"):
            await call_tool(client, "gmail_send_email", {"to": ["a@example.com"], "subject": "s", "body": "b"})
    assert server.sent == []


async def test_send_on_request_sends_once_and_makes_no_draft(store, saved):
    server = FakeServer()
    await deliver(store, saved, TARGET, server.connect, send=True)
    await deliver(store, store.get_run(WEEK), TARGET, server.connect, send=True)
    assert status(store) == "draft_done"
    assert server.sent == [["me@example.com"]]
    assert server.drafts == [] and len(server.appended) == 1


async def test_uncertain_send_is_never_repeated(store, saved):
    server = FakeServer()
    server.replies["send"] = error("GMAIL_SEND_FAILED")
    for _ in range(2):
        with pytest.raises(DeliveryUnknown, match="Drafts and Sent"):
            await deliver(store, store.get_run(WEEK), TARGET, server.connect, send=True)
    assert len(server.sent) == 1


def test_only_login_variables_reach_the_server(monkeypatch):
    for name in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REDIRECT_URI", "GOOGLE_TOKENS_JSON"):
        monkeypatch.delenv(name, raising=False)
    assert stdio_server(load_settings().mcp).env == {}
    monkeypatch.setenv("GOOGLE_TOKENS_JSON", "invented")
    monkeypatch.setenv("GROQ_API_KEY", "invented")
    monkeypatch.setenv("PORT", "8000")  # would switch the server to its unprotected HTTP mode
    server = stdio_server(load_settings().mcp)
    assert server.env == {"GOOGLE_TOKENS_JSON": "invented"}
    assert server.cwd.name == "mcp-server-4"


async def test_nothing_to_deliver(store, saved):
    failed = saved.model_copy(update={"status": "failed"})
    with pytest.raises(DeliveryError, match="no validated note"):
        await deliver(store, failed, TARGET, FakeServer().connect)


@pytest.mark.parametrize("pending, step, outcome, expected", [
    ("doc_pending", "doc", "done", "doc_done"),
    ("doc_pending", "doc", "not-done", "generated"),
    ("draft_pending", "draft", "done", "draft_done"),
    ("draft_pending", "draft", "not-done", "doc_done"),
])
def test_resolve(store, saved, pending, step, outcome, expected):
    store.save_run(saved.model_copy(update={"status": pending}))
    assert resolve(store, WEEK, step, outcome).status == status(store) == expected


def test_resolve_needs_a_pending_step(store, saved):
    for week, step in ((WEEK, "doc"), ("2026-W01", "doc")):
        with pytest.raises(DeliveryError):
            resolve(store, week, step, "done")


def test_target():
    env = {"PULSE_DOC_ID": "https://docs.google.com/document/d/abc-1_2/edit?tab=t.0", "PULSE_EMAIL_TO": "me@example.com"}
    assert load_target(env).document_id == "abc-1_2"
    for bad in ({}, env | {"PULSE_EMAIL_TO": "a@example.com, b@example.com"}, env | {"PULSE_DOC_ID": "not an id"}):
        with pytest.raises(DeliveryError):
            load_target(bad)
