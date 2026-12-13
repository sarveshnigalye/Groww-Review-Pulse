"""Deliver the note through the google-workspace MCP server.

This module is an MCP client. It holds no Google credentials and calls no Google API.

The run ledger is saved before and after every write. If a reply is lost, the
write may still have happened, so nothing is retried automatically: the step stays
"pending" until a person checks and runs `resolve`.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Callable
from typing import Any, NamedTuple

from mcp import Client, StdioServerParameters

from pulse.models import Run
from pulse.pipeline import week_start
from pulse.settings import PROJECT_ROOT, MCPSettings
from pulse.store import Store

log = logging.getLogger(__name__)

APPEND = "google_docs_append_content"
DRAFT = "gmail_create_draft"
SEND = "gmail_send_email"

# The only tools this project may call, and the status each one reports on success.
# Sending is possible only when a person asks for it with `run --send`.
ALLOWED = {APPEND: "appended", DRAFT: "draft_created"}
ALLOWED_WITH_SEND = {APPEND: "appended", SEND: "sent"}

# On a server without its own .env file, such as Railway, the Google login comes from
# these variables. They are handed to the MCP server and not used here.
_SERVER_VARIABLES = ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REDIRECT_URI", "GOOGLE_TOKENS_JSON")

# Error codes that prove nothing was written. Any other failure is treated as unknown.
# The server's own "retryable" flag is ignored: it is also set after Google server
# errors, when the write may already have happened.
_NOT_WRITTEN = {
    "INVALID_INPUT", "PAYLOAD_TOO_LARGE", "AUTH_NOT_CONFIGURED", "GOOGLE_AUTH_REQUIRED",
    "GOOGLE_TOKEN_REFRESH_FAILED", "INSUFFICIENT_SCOPE", "DOC_NOT_FOUND",
    "DOC_PERMISSION_DENIED", "GOOGLE_RATE_LIMITED",
}
_TIMEOUT_SECONDS = 60.0
_SERVER_HELP = "Check that mcp-server-4 is built and that its .env file holds the Google client ID and secret."


class DeliveryError(Exception):
    """Nothing was written by the step that failed. Running again is safe."""


class DeliveryUnknown(DeliveryError):
    """The write may or may not have happened. A person must check."""


class DeliveryTarget(NamedTuple):
    document_id: str
    email_to: str

    @property
    def document_url(self) -> str:
        return f"https://docs.google.com/document/d/{self.document_id}/edit"


def load_target(env: dict[str, str] | None = None) -> DeliveryTarget:
    """Read the document and recipient from the environment, never from review data."""
    values = os.environ if env is None else env
    document = values.get("PULSE_DOC_ID", "").strip()
    email = values.get("PULSE_EMAIL_TO", "").strip()
    if not document or not email:
        raise DeliveryError("Set PULSE_DOC_ID and PULSE_EMAIL_TO in the .env file first.")
    if match := re.search(r"/document/d/([\w-]+)", document):
        document = match.group(1)
    if not re.fullmatch(r"[\w-]+", document):
        raise DeliveryError("PULSE_DOC_ID is not a Google Docs ID or link.")
    if not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", email):
        raise DeliveryError("PULSE_EMAIL_TO must be a single email address.")
    return DeliveryTarget(document, email)


def stdio_server(settings: MCPSettings) -> StdioServerParameters:
    folder = (PROJECT_ROOT / settings.cwd).resolve()
    login = {name: os.environ[name] for name in _SERVER_VARIABLES if os.environ.get(name)}
    return StdioServerParameters(command=settings.command, args=settings.args, cwd=folder, env=login)


async def call_tool(
    client: Client, tool: str, arguments: dict[str, Any], allowed: dict[str, str] = ALLOWED
) -> None:
    """Call one allowed tool, or raise."""
    if tool not in allowed:
        raise DeliveryError(f"The tool '{tool}' is not allowed.")
    try:
        result = await client.call_tool(tool, arguments, read_timeout_seconds=_TIMEOUT_SECONDS)
    except Exception as exc:
        raise DeliveryUnknown(f"No reply from {tool} ({type(exc).__name__}).") from exc
    text = "".join(c.text for c in result.content if c.type == "text")
    reply = _parse(text)
    if not result.is_error and reply.get("ok") is True and reply.get("status") == allowed[tool]:
        return
    error = reply.get("error")
    if isinstance(error, dict) and error.get("code"):
        message = f"{error['code']}: {error.get('message', '')}"
        if error["code"] in _NOT_WRITTEN:
            raise DeliveryError(message)
        raise DeliveryUnknown(f"{tool} reported a problem: {message[:300]}")
    raise DeliveryUnknown(f"{tool} gave an unexpected reply: {text[:300]}")


def _parse(text: str) -> dict[str, Any]:
    try:
        reply = json.loads(text)
    except ValueError:
        return {}
    return reply if isinstance(reply, dict) else {}


async def check_server(connect: Callable[[], Client]) -> None:
    """Start the server and confirm it offers both tools. Writes nothing."""
    try:
        async with connect() as client:
            names = {tool.name for tool in (await client.list_tools()).tools}
    except Exception as exc:
        raise DeliveryError(f"The MCP server could not be used ({type(exc).__name__}). {_SERVER_HELP}") from exc
    _require_tools(names)


def _require_tools(names: set[str], allowed: dict[str, str] = ALLOWED) -> None:
    if missing := allowed.keys() - names:
        raise DeliveryError(f"The MCP server does not offer: {', '.join(sorted(missing))}.")


async def deliver(
    store: Store, run: Run, target: DeliveryTarget, connect: Callable[[], Client], send: bool = False
) -> Run:
    """Append the note to the document, then create the draft, or send the email if `send` is set.

    Resumes where a run stopped. Both kinds of email use the "draft" steps of the ledger.
    """
    allowed = ALLOWED_WITH_SEND if send else ALLOWED
    if run.status == "draft_done":
        return run
    if run.status in ("doc_pending", "draft_pending"):
        raise DeliveryUnknown(_resolve_help(run))
    if run.status not in ("generated", "doc_done") or not run.note_json:
        raise DeliveryError(f"There is no validated note to deliver for {run.iso_week}.")
    text = json.loads(run.note_json)["text"]

    def mark(status: str) -> None:
        nonlocal run
        run = run.model_copy(update={"status": status})
        store.save_run(run)
        log.info("%s: %s", run.iso_week, status)

    async def step(client: Client, tool: str, arguments: dict[str, Any], pending: str, done: str) -> None:
        before = run.status
        mark(pending)
        try:
            await call_tool(client, tool, arguments, allowed)
        except DeliveryUnknown as exc:
            raise DeliveryUnknown(f"{exc}\n{_resolve_help(run)}") from exc
        except DeliveryError:
            mark(before)
            raise
        mark(done)

    failure: DeliveryError | None = None
    try:
        async with connect() as client:
            # An error must leave this block normally: the MCP client would
            # otherwise wrap it in an exception group while closing.
            try:
                _require_tools({tool.name for tool in (await client.list_tools()).tools}, allowed)
                if run.status == "generated":
                    await step(client, APPEND, {"documentId": target.document_id, "content": f"{text}\n"},
                               "doc_pending", "doc_done")
                day = week_start(run.iso_week)
                await step(client, SEND if send else DRAFT, {
                    "to": [target.email_to],
                    "subject": f"Groww review pulse: week of {day.day} {day:%b %Y}",
                    "body": f"{text}\n\nAll weekly notes: {target.document_url}\n",
                }, "draft_pending", "draft_done")
            except DeliveryError as exc:
                failure = exc
    except Exception as exc:
        # Starting or closing the server failed. The ledger already says how far we got.
        if failure is None and run.status != "draft_done":
            if run.status in ("doc_pending", "draft_pending"):
                failure = DeliveryUnknown(_resolve_help(run))
            else:
                failure = DeliveryError(f"The MCP server could not be used ({type(exc).__name__}). {_SERVER_HELP}")
    if failure:
        raise failure
    return run


def _resolve_help(run: Run) -> str:
    step, place = ("doc", "the pulse document") if run.status == "doc_pending" else ("draft", "Gmail (Drafts and Sent)")
    return (
        f"It is not certain whether the {step} step for {run.iso_week} worked. Look in {place}, then run:\n"
        f"  python -m pulse resolve {run.iso_week} {step} done       (the note is there)\n"
        f"  python -m pulse resolve {run.iso_week} {step} not-done   (it is not)"
    )


def resolve(store: Store, week: str, step: str, outcome: str) -> Run:
    """Record what a person found after an interrupted delivery."""
    run = store.get_run(week)
    if run is None or run.status != f"{step}_pending":
        raise DeliveryError(f"The {step} step for {week} is not waiting for a check.")
    status = {
        ("doc", "done"): "doc_done", ("doc", "not-done"): "generated",
        ("draft", "done"): "draft_done", ("draft", "not-done"): "doc_done",
    }[step, outcome]
    run = run.model_copy(update={"status": status})
    store.save_run(run)
    return run
