"""Command line: python -m pulse <command>"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from datetime import datetime, timezone

from dotenv import load_dotenv
from mcp import Client

from pulse.clean import redact
from pulse.llm import LLMClient, LLMError
from pulse.pipeline import PipelineError, build_note, import_reviews, iso_week, window_start
from pulse.publish import DeliveryError, check_server, deliver, load_target, resolve, stdio_server
from pulse.rank import rank_themes
from pulse.settings import (
    DATABASE_PATH, LOGS_DIR, PROJECT_ROOT, REVIEWS_PATH, RUNS_DIR, Settings, SettingsError, load_settings,
)
from pulse.sources.base import SourceError
from pulse.sources.file_import import FileImportSource
from pulse.store import Store
from pulse.themes import (
    MAX_UNCLASSIFIED_SHARE, THEMES_PATH, ThemesError, classify_reviews, discover_themes, load_themes,
    prompt_version, save_proposal,
)
from pulse.validate import coverage_warnings

log = logging.getLogger(__name__)

EXPECTED_ERRORS = (SettingsError, SourceError, ThemesError, LLMError, PipelineError, DeliveryError)
LOGS_KEPT = 20


def configure_logging() -> None:
    """Log counts and statuses only. Never pass review text to a logger."""
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for noisy in ("httpx", "mcp"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def add_log_file(command: str) -> logging.Handler:
    """One file per run, so a scheduled run that nobody watched can be checked later."""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    for old in sorted(LOGS_DIR.glob("*.log"))[:-(LOGS_KEPT - 1)]:
        old.unlink(missing_ok=True)
    handler = logging.FileHandler(LOGS_DIR / f"{datetime.now():%Y-%m-%d_%H%M%S}_{command}.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logging.getLogger().addHandler(handler)
    return handler


def _llm(settings: Settings) -> LLMClient:
    return LLMClient(settings.llm.model, settings.llm.tokens_per_minute)


def cmd_import(args: argparse.Namespace, settings: Settings, store: Store) -> None:
    source = FileImportSource(settings.import_dir, settings.play_store)
    result = import_reviews(source, store, settings.window_weeks)
    c = result.coverage
    if not c.files:
        print(f"No new CSV or JSONL file in {settings.import_dir}; using the {store.count_reviews()} stored reviews.")
        return
    print(f"Read:     {c.in_window} reviews in the {settings.window_weeks}-week window"
          f" ({c.out_of_window} older, {c.rejected} unreadable)")
    if c.oldest and c.newest:
        print(f"Dates:    {c.oldest:%Y-%m-%d} to {c.newest:%Y-%m-%d} (UTC)")
    print("Dropped:  " + (", ".join(f"{n} {reason}" for reason, n in result.filtered.items()) or "none"))
    print(f"Saved:    {result.saved.added} new, {result.saved.updated} updated, {result.saved.unchanged} unchanged")
    print(f"In store: {store.export_jsonl(REVIEWS_PATH)} (readable copy: {REVIEWS_PATH})")


def cmd_discover_themes(args: argparse.Namespace, settings: Settings, store: Store) -> None:
    now = datetime.now(timezone.utc)
    themes = discover_themes(_llm(settings), store.get_reviews(window_start(settings.window_weeks, now), now))
    save_proposal(themes)
    for theme in themes.themes:
        print(f"- {theme.name} ({theme.id}): {theme.definition}")
    print(f"\nSaved to {THEMES_PATH}. Edit it if needed, then set 'approved: true'.")


def cmd_classify(args: argparse.Namespace, settings: Settings, store: Store) -> None:
    themes = load_themes()
    llm = _llm(settings)
    now = datetime.now(timezone.utc)
    since = window_start(settings.window_weeks, now)
    done = classify_reviews(llm, store, themes, since, now, settings.llm.batch_size)
    print(f"Classified {done} reviews ({llm.calls} LLM calls, {llm.tokens_used} tokens)\n")

    results = store.get_classifications(themes.version, prompt_version(llm.model))
    ranking = rank_themes(store.get_reviews(since, now), results, themes)
    for place, t in enumerate(ranking.themes, 1):
        print(f"{place}. {t.name}: {t.count} reviews ({t.share:.0%}), {t.average_rating} stars")
    print(f"   Unclassified: {ranking.unclassified} ({ranking.unclassified_share:.0%})")
    if ranking.unclassified_share > MAX_UNCLASSIFIED_SHARE:
        print("   Many reviews fit no theme. Consider revising themes.yaml.")


def cmd_run(args: argparse.Namespace, settings: Settings, store: Store) -> None:
    now = datetime.now(timezone.utc)
    week = iso_week(now)
    run = store.get_run(week)
    delivered = run is not None and run.status not in ("generated", "failed")

    if args.dry_run:
        if delivered:
            raise PipelineError(f"Delivery for {week} has already started, so its note can no longer change.")
    else:
        if run and run.status == "draft_done":
            print(f"{week} has already been delivered. Nothing to do.")
            return
        target = load_target()  # fail on missing configuration before doing any work

    # A note made by a dry run is delivered as it is, so what was checked is what is sent.
    if args.dry_run or run is None or run.status == "failed":
        themes = load_themes()
        llm = _llm(settings)
        cmd_import(args, settings, store)
        built = build_note(llm, store, themes, settings, RUNS_DIR, now)
        run = built.run
        print(f"\n{built.text}\n\n[{built.words} words, attempt {built.attempts}, {llm.tokens_used} tokens]")
    if args.dry_run:
        print(f"Not delivered. Saved in {RUNS_DIR / week}. To deliver this exact note: python -m pulse run")
        return

    asyncio.run(deliver(store, run, target, lambda: Client(stdio_server(settings.mcp)), args.send))
    email = "sent by email" if args.send else "saved as a Gmail draft for you to send"
    print(f"Delivered {week}: added to {target.document_url} and {email}.")


def cmd_status(args: argparse.Namespace, settings: Settings, store: Store) -> None:
    now = datetime.now(timezone.utc)
    reviews = store.get_reviews(window_start(settings.window_weeks, now), now)
    print(f"This week: {iso_week(now)}")
    if reviews:
        print(f"Reviews in the window: {len(reviews)}, "
              f"{reviews[-1].review_date:%Y-%m-%d} to {reviews[0].review_date:%Y-%m-%d}")
    else:
        print("Reviews in the window: none")
    runs = store.list_runs()
    print("Runs:" if runs else "Runs: none")
    for run in runs:
        print(f"  {run.iso_week}  {run.status}")


def cmd_check(args: argparse.Namespace, settings: Settings, store: Store) -> None:
    """Everything an unattended run needs, apart from the Google login. Writes nothing."""
    now = datetime.now(timezone.utc)
    reviews = store.get_reviews(window_start(settings.window_weeks, now), now)

    def check_reviews() -> None:
        if len(reviews) < settings.min_reviews:
            raise PipelineError(f"{len(reviews)} reviews in the window; {settings.min_reviews} are needed")
        if warnings := coverage_warnings(reviews, now, settings.stale_after_days, settings.min_span_weeks):
            raise PipelineError(" ".join(warnings) + " The note will say so.")

    def check_key() -> None:
        if not os.environ.get("GROQ_API_KEY"):
            raise LLMError("GROQ_API_KEY is not set in .env")

    problems = 0
    for name, test in (
        ("Reviews", check_reviews),
        ("Theme list", load_themes),
        ("Groq key", check_key),
        ("Delivery settings", load_target),
        ("MCP server", lambda: asyncio.run(check_server(lambda: Client(stdio_server(settings.mcp))))),
    ):
        try:
            test()
            print(f"OK       {name}")
        except EXPECTED_ERRORS as exc:
            problems += 1
            print(f"PROBLEM  {name}: {exc}")
    print("The Google login is only tested by a real delivery.")
    if problems:
        raise PipelineError(f"{problems} of 5 checks need attention.")


def cmd_resolve(args: argparse.Namespace, settings: Settings, store: Store) -> None:
    run = resolve(store, args.week, args.step, args.outcome)
    print(f"{run.iso_week} is now '{run.status}'." + ("" if run.status == "draft_done" else " Run again to continue."))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pulse", description="Weekly review pulse for Groww")
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    def add(name: str, handler, text: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=text)
        command.set_defaults(handler=handler)
        return command

    add("import", cmd_import, "load review exports from the import folder")
    add("discover-themes", cmd_discover_themes, "propose themes for approval")
    add("classify", cmd_classify, "sort reviews into the approved themes and rank them")
    run = add("run", cmd_run, "do the whole week: import, classify, write, validate, deliver")
    mode = run.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="stop before delivery and print the note")
    mode.add_argument("--send", action="store_true", help="send the email at once instead of saving a draft")
    add("check", cmd_check, "test everything a run needs, without writing anything")
    add("status", cmd_status, "show stored reviews and past runs")
    fix = add("resolve", cmd_resolve, "record the result of an interrupted delivery after checking it")
    fix.add_argument("week", help="for example 2026-W50")
    fix.add_argument("step", choices=["doc", "draft"])
    fix.add_argument("outcome", choices=["done", "not-done"])
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    configure_logging()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # reviews can hold any character
    load_dotenv(PROJECT_ROOT / ".env")
    log_file = add_log_file(args.command)
    try:
        settings = load_settings()
        with Store(DATABASE_PATH) as store:
            args.handler(args, settings, store)
        log.info("Finished: %s", args.command)
        return 0
    except EXPECTED_ERRORS as exc:
        print(f"Error: {exc}", file=sys.stderr)
        # Messages from the MCP server can contain an email address.
        log_file.emit(log.makeRecord(log.name, logging.ERROR, "", 0, redact(str(exc)).text, None, None))
        return 1
    except Exception as exc:
        log.error("Stopped by an unexpected %s", type(exc).__name__)
        raise
    finally:
        logging.getLogger().removeHandler(log_file)
        log_file.close()


if __name__ == "__main__":
    sys.exit(main())
