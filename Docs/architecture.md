# Architecture: Weekly Review Pulse for Groww

> Milestone 3 (AI Agent + MCP). Requirements: [problemStatement.md](problemStatement.md)
> Status: built and tested with fakes; not yet run against Groq or Google. See [implementation-plan.md](implementation-plan.md). External services were checked on 2026-12-13.
> Scope: Google Play reviews only. App Store reviews are deferred (section 3.3).

## Contents

1. [Summary](#1-summary)
2. [System overview](#2-system-overview)
3. [Review sources](#3-review-sources)
4. [Pipeline stages](#4-pipeline-stages)
5. [LLM design](#5-llm-design)
6. [Validation gate](#6-validation-gate)
7. [Delivery through MCP](#7-delivery-through-mcp)
8. [Data model](#8-data-model)
9. [Privacy and security](#9-privacy-and-security)
10. [Failure handling](#10-failure-handling)
11. [Project structure and configuration](#11-project-structure-and-configuration)
12. [Running and scheduling](#12-running-and-scheduling)
13. [Testing](#13-testing)
14. [Reuse from earlier work](#14-reuse-from-earlier-work)
15. [Build order](#15-build-order)
16. [Requirement traceability](#16-requirement-traceability)
17. [Open decisions](#17-open-decisions)

---

## 1. Summary

A Python batch job runs once a week. It imports public Google Play reviews of Groww, sorts them into at most 5 themes, writes a note of 250 words or fewer, appends it to a Google Doc, and leaves a Gmail draft for a person to review and send.

Four choices shape the design:

| Choice | Reason |
| --- | --- |
| **Code controls the workflow; the LLM does only the language work.** | The steps never change order, so there is nothing for an agent to plan. Fixed code is easier to test and cannot skip a step. |
| **The LLM never gets tools.** | Reviews are untrusted text. A review containing instructions cannot trigger an email or a document edit. |
| **Nothing is delivered until code has validated it.** | Word count, verbatim quotes, and PII are checked by code, not by asking the model to behave. |
| **Docs and Gmail are reached only through MCP.** | Required by the brief. This project contains no Google client library, OAuth flow, or Google credentials. |

The agent behaviour is a bounded loop: generate, validate, repair using the specific errors, and stop after two repairs.

## 2. System overview

```mermaid
flowchart TD
    subgraph Sources["Public review source"]
        PS["Play Store review export (file)"]
    end

    subgraph Pipeline["Pulse pipeline (this project)"]
        IMP["1. Import"]
        CLN["2. Filter, clean, redact PII"]
        CLS["3. Classify into themes"]
        AGG["4. Rank themes and pick evidence"]
        GEN["5. Write note"]
        VAL{"6. Validate"}
        DEL["7. Deliver (MCP client)"]
        DB[("SQLite: pulse.db")]
    end

    LLM["LLM API (Groq)"]

    subgraph MCP["mcp-server-4 (separate process)"]
        T1["google_docs_append_content"]
        T2["gmail_create_draft"]
    end

    PS --> IMP
    IMP --> CLN --> CLS --> AGG --> GEN --> VAL
    VAL -->|"errors, max 2 repairs"| GEN
    VAL -->|pass| DEL
    CLN <--> DB
    CLS <--> DB
    DEL <--> DB
    CLS <--> LLM
    GEN <--> LLM
    DEL -->|"stdio JSON-RPC"| T1
    DEL -->|"stdio JSON-RPC"| T2
    T1 --> GD["Google Doc"]
    T2 --> GM["Gmail Drafts"]
    GM --> H["Person reviews and sends"]
```

### Technology

| Concern | Choice | Why |
| --- | --- | --- |
| Language | Python 3.15 in a project `.venv` | Matches the workspace setup |
| LLM | Groq, `openai/gpt-oss-120b` | Already used in Milestone 2; supports strict JSON-schema output |
| MCP client | `mcp` SDK 2.x | Official Python SDK |
| MCP server | `mcp-server-4`, Node.js | Offers append and draft tools, and owns the Google login |
| Storage | SQLite (standard library) | One local file covers deduplication, caching, and the run ledger |
| Validation | `pydantic` 2 | Typed contracts between stages |
| Retries | `tenacity` | Backoff for LLM calls |
| Scheduling | Railway cron job, or Windows Task Scheduler | Railway matches Milestone 2; use only one of them |

No embedding model, vector database, or web UI is needed.

## 3. Review sources

Google Play is the only source for now. It sits behind an interface, so another store can be added later with little change to the rest of the pipeline:

```python
class ReviewSource(Protocol):
    store: str                                          # "play_store"
    def fetch(self, since: date) -> SourceResult: ...   # reviews + coverage info
```

### 3.1 Play Store: file import by default

The default source reads a CSV or JSONL export from `data/imports/play_store/`. Column names are mapped in configuration, and only rating, text, and date are required. Play reviews usually have no title, so `title` may be empty.

**Why not scrape by default?** The common `google-play-scraper` package calls `play.google.com/_/PlayStoreUi/data/batchexecute`. Google Play's `robots.txt` disallows `/_`, and Google's Terms of Service prohibit automated access that violates `robots.txt`. The brief rules out "ToS-violating automation", so using it would conflict with a stated constraint even though the reviews are public.

The export in use is a public one from GitHub. Its origin, checks and limits are described in Phase 2 of [implementation-plan.md](implementation-plan.md).

### 3.2 Window

The pulse is published weekly but covers a rolling window of 12 weeks, configurable from 8 to 12. Each theme also shows its change from the previous run, so the note reflects what is new.

### 3.3 Deferred: App Store

App Store reviews are out of scope for now. The original brief asks for both stores, so this is a deliberate reduction in scope (decision **D4**).

Adding them later means one new `ReviewSource` class, its settings, and per-store counts in the note. These findings from 2026-12-13 will help:

- **Listing:** Groww, App Store ID `1404871703` (India).
- **Feed:** `https://itunes.apple.com/in/rss/customerreviews/page={1..10}/id=1404871703/sortBy=mostRecent/json`. It is public, needs no login, and returns at most 500 reviews.
- **Reliability:** the feed often returns HTTP 200 with no reviews for pages that do contain them. An importer must treat an empty page as unknown, make several passes spaced minutes apart, and merge the results. Several passes recovered 400 reviews, the newest dated 2026-11-16.

## 4. Pipeline stages

| # | Stage | Input | Output | Uses LLM |
| --- | --- | --- | --- | --- |
| 1 | Import | Sources | Parsed reviews without author data | No |
| 2 | Filter and clean | Parsed reviews | Redacted reviews in `reviews` | No |
| 3 | Classify | Unclassified reviews | Rows in `classifications` | Yes |
| 4 | Rank | Classified reviews in the window | Top 3 themes, statistics, quote candidates | No |
| 5 | Write | Ranked evidence | `PulseNote` JSON | Yes |
| 6 | Validate | `PulseNote` | Pass, or a list of errors | No |
| 7 | Deliver | Validated note | Doc entry and Gmail draft | No |

**Filter.** Keeps only English reviews of more than 8 words, without emoji. Hinglish counts as non-English. Dropped reviews are counted by reason and never stored. This favours detailed reviews, which are more critical than the full set, so the note describes them as "detailed English reviews".

**Clean.** Strips HTML, normalises Unicode, redacts PII, and removes duplicates. The wording is otherwise unchanged, because quotes must be verbatim.

**Rank.** Themes are ordered by review count, since the brief asks what people talk about most. Average rating and change since the last run are shown as context. All numbers are computed in code, never by the LLM.

**Quote candidates.** For each top theme, code shortlists up to 15 reviews. They are the only evidence the LLM sees, and each is:

- classified in that theme with high confidence
- free of redactions and not flagged for PII
- in English, for readability (quotes are never translated, as that would not be verbatim)
- preferably 40 words or fewer, newest first

## 5. LLM design

### 5.1 Theme set

Themes are discovered once, then frozen, so that week-to-week comparisons stay meaningful.

1. **Discover:** themes are proposed from the reviews. The current proposal comes from an analysis of all 1,129 stored reviews; `discover-themes` can produce a new one from a sample spread across ratings and dates.
2. **Approve:** the proposal is written to `config/themes.yaml` for a person to edit and approve.
3. **Reuse:** later runs classify against that file. The schema rejects more than 5 themes.

Reviews that fit nowhere ("good app") are marked `unclassified`. This is not a sixth theme and never appears as one, but its share is logged. Above 25%, the run recommends rediscovering themes.

### 5.2 Why classification instead of clustering

The earlier prototype in `AI Agent/` used TF-IDF with K-Means. On 499 reviews, the best silhouette score was 0.07, meaning the clusters barely separated. The effect was visible in its output: a complaint about stop-loss orders not triggering was published under "Payments, Fund Deposits & Withdrawals". Classifying each review against named themes avoids this and can be measured against hand labels.

### 5.3 Calls and contracts

Both calls use strict JSON-schema output, so responses always parse.

**Classify** (batches of about 20 reviews):

```json
{
  "results": [
    { "ref": "r07", "theme_id": "payments", "confidence": "high", "contains_pii": false, "language": "en" }
  ]
}
```

`theme_id` is an enum built from `themes.yaml` plus `unclassified`. Code checks that every `ref` sent comes back exactly once.

**Write note** (one call):

```json
{
  "themes": [
    { "theme_id": "payments", "summary": "..." }
  ],
  "quotes": [
    { "theme_id": "payments", "ref": "r07", "text": "..." }
  ],
  "actions": [
    { "theme_id": "payments", "action": "...", "evidence_refs": ["r07", "r12"] }
  ]
}
```

Each array must hold exactly 3 items, one for each top theme. The model sees only code-computed statistics and the shortlisted reviews. Titles, counts, ratings, and dates are added by the renderer, so the model cannot misstate them.

### 5.4 Cost and rate limits

Groq's published base limits for this model are 8K tokens per minute and 200K per day. These are estimates to confirm with the first real run:

| Run | Reviews classified | Approximate tokens | Approximate time |
| --- | --- | --- | --- |
| First | ~1,000 | 150K | 20 minutes |
| Weekly | New reviews only | Much smaller | A few minutes |

Classifications are cached by review, theme-set version, and prompt version, so an interrupted run resumes where it stopped. A token-aware limiter keeps batches under the per-minute cap.

## 6. Validation gate

All checks are code. Any failure blocks delivery.

| Check | Rule | On failure |
| --- | --- | --- |
| Structure | Exactly one summary, quote and action for each of the top 3 themes | Repair |
| Numbers | Summaries contain no digits, as statistics come only from code | Repair |
| Verbatim quotes | Quote is a continuous piece of the stored review named by `ref`, cut between words, 5 to 35 words long | Repair |
| Quote belongs to theme | The stored classification matches the quote's `theme_id` | Repair |
| Grounded actions | Each action names a top-3 theme and cites real reviews from it | Repair |
| Length | Full rendered note, including headings and footer, is 250 words or fewer | Repair |
| PII | No email, phone, PAN, Aadhaar, account, UPI, or URL pattern in the note | Repair |
| Data volume | At least 100 reviews in the window (configurable) | Stop |
| Coverage | Newest review no more than 14 days old, and reviews span at least 8 weeks | Continue with a warning |

Only whitespace and quotation-mark style are normalised for the verbatim check.

Repair sends the exact errors back to the model, at most twice. After that the run fails, nothing is delivered, and the rejected note is saved for inspection.

**Coverage warnings appear in the note itself.** If the data is stale or covers too short a period, the footer says so. Readers should never mistake partial data for the full picture.

### Note layout

Plain text, because the Docs tool inserts plain text and the Gmail draft is plain text too.

```text
GROWW REVIEW PULSE | Week of <date>
<N> detailed English Google Play reviews, <start> to <end>

TOP THEMES
1. <Theme> (<n> reviews, <avg> stars, <change>): <summary>
2. ...
3. ...

WHAT USERS SAID
"<verbatim quote>" (<stars> stars)
... x3

ACTION IDEAS
1. <action> [<Theme>]
... x3

<coverage note, only when needed>
```

Approximate word budget: header 20, themes 70, quotes 80, actions 65, footer 15.

## 7. Delivery through MCP

### 7.1 Server

The pipeline is an MCP **client**. It starts [mcp-server-4](https://github.com/saksham20189575/mcp-server-4), a Node.js server, as a separate process over stdio. That server owns the Google login and API calls, and this project only calls its tools.

| Tool | Use |
| --- | --- |
| `google_docs_append_content(documentId, content)` | Add this week's note to the pulse document |
| `gmail_create_draft(to, subject, body)` | Create the draft |
| `gmail_send_email(to, subject, body)` | Only when a person runs `run --send` |

### 7.2 Using the server safely

- **Fixed version.** It is someone else's code with access to Gmail and Docs, so the project uses commit `203fa75`, which was read before use. Read the changes before moving to a newer one.
- **stdio only.** Its HTTP mode does not check who is calling. On Railway the server therefore runs inside the agent's container and has no public address.
- **Sending.** The `gmail.compose` permission also allows sending, as Gmail has no draft-only write scope. The safeguard is in the client: an allowlist with only the append and draft tools. Any other tool raises an error before reaching the server. `run --send` swaps the draft tool for the send tool for that run only; scheduled runs never use it.
- **Login.** On this computer the server reads its own `.env` and `tokens.json`. On Railway the login comes from sealed variables, which `pulse/publish.py` hands to the server without using them.

### 7.3 Document strategy

One running document holds every weekly note, with each run appended at the end. A person creates the document once, shares it with stakeholders, and puts its ID in the configuration. This suits the existing tool, which appends to a document but cannot create one, and it gives readers one stable link with full history.

### 7.4 Sequence

```mermaid
sequenceDiagram
    participant P as Pipeline
    participant L as Run ledger
    participant M as MCP server
    participant G as Google

    P->>L: Look up this ISO week
    alt Already drafted
        L-->>P: Stop, nothing to do
    else Not delivered
        P->>M: Start process, list tools
        P->>P: Check both required tools exist
        P->>L: Mark doc_pending
        P->>M: google_docs_append_content
        M->>G: Docs API
        M-->>P: Result text
        P->>L: Mark doc_done
        P->>L: Mark draft_pending
        P->>M: gmail_create_draft (note and doc link)
        M->>G: Gmail API
        M-->>P: Result text
        P->>L: Mark draft_done
    end
```

### 7.5 Client wrapper

Every tool replies with JSON: `ok`, `action`, and either `status` or `error.code`. `call_tool` in `pulse/publish.py` sorts replies into three groups:

| Reply | Meaning | Response |
| --- | --- | --- |
| `ok: true` with the expected `status` | Written | Continue |
| An error that proves nothing was written, such as `DOC_NOT_FOUND` or `GOOGLE_AUTH_REQUIRED` | Not written | Stop; running again is safe |
| Anything else: `DOC_APPEND_FAILED`, `GOOGLE_API_UNAVAILABLE`, an unknown code, a lost reply | Uncertain | Stop; a person checks and runs `resolve` |

The server's `retryable` flag is ignored. It is also set after Google server errors, when the write may already have happened.

### 7.6 Alternative: Google's hosted MCP servers

Google also publishes official remote servers. They are a good second option because the project would then rely on no self-written Google code at all.

| Need | Official tool | Server |
| --- | --- | --- |
| Create a Google Doc from text | `create_file` | `drivemcp.googleapis.com` |
| Update a document | `update_doc` | `docsmcp.googleapis.com` |
| Create a draft | `create_draft` | `gmailmcp.googleapis.com` |

Their `/mcp/v1self` endpoints leave out `send_message`, which is a stronger safeguard than a client allowlist. The cost is extra setup: a Google Cloud OAuth client, the MCP services enabled, and OAuth handling in the Python client for unattended runs.

**Recommendation:** stay with `mcp-server-4`, which already offers both tools. All delivery code is in `pulse/publish.py`, so switching later does not affect the rest of the pipeline.

## 8. Data model

SQLite at `data/pulse.db`:

```sql
CREATE TABLE reviews (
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

CREATE TABLE classifications (
    review_key     TEXT NOT NULL REFERENCES reviews(review_key) ON DELETE CASCADE,
    themes_version TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    theme_id       TEXT NOT NULL,
    confidence     TEXT NOT NULL,
    contains_pii   INTEGER NOT NULL,
    language       TEXT NOT NULL,
    PRIMARY KEY (review_key, themes_version, prompt_version)
);

CREATE TABLE runs (
    iso_week      TEXT PRIMARY KEY,   -- e.g. 2026-W51
    status        TEXT NOT NULL,      -- generated, doc_pending, doc_done,
                                      -- draft_pending, draft_done, failed
    window_start  TEXT NOT NULL,
    window_end    TEXT NOT NULL,
    note_json     TEXT,
    stats_json    TEXT,               -- theme counts, used for weekly change
    coverage_json TEXT,
    updated_at    TEXT NOT NULL
);
```

If an export has no review ID, the key is a hash of store, date, rating, and text.

Each run also writes `data/runs/<iso_week>/` with the rendered note, the validation report, and the evidence list linking each quote and action to its `review_key`.

## 9. Privacy and security

| Risk | Control |
| --- | --- |
| Reviewer identity | Usernames and avatars are dropped while parsing and never written to disk. Store review IDs are stored only as hashes. |
| PII inside review text | Pattern redaction (email, phone, PAN, Aadhaar, account and ticket numbers, UPI IDs, usernames, URLs, and "my name is ...") runs before storage and before any LLM call. |
| PII that patterns miss, such as names | The classifier flags it and flagged reviews cannot be quoted. A person also reads the draft before sending. |
| Instructions hidden in reviews | The LLM has no tools, its output is schema-bound, and reviews are passed as delimited data. |
| Accidental sending | `gmail_send_email` is not on the allowlist unless a person runs `run --send`, and the recipient comes only from configuration. |
| Secrets | The LLM key is in a git-ignored `.env`. Google credentials stay in the MCP server's folder, or in sealed Railway variables. |
| Imported files | Raw exports may contain usernames, so `data/` is git-ignored and an import file is deleted after it loads successfully. |
| Retention | Reviews older than the window plus 4 weeks are deleted. |

Logs contain counts, review keys, and statuses. They never contain review text or email addresses.

## 10. Failure handling

| Failure | Response |
| --- | --- |
| No new import file | Continue with stored reviews, and add a coverage note once they are stale |
| Too few reviews in the window | Stop before any LLM call |
| LLM rate limit or timeout | Backoff that respects `retry-after`; finished batches are already saved |
| Classification batch missing items | Retry only the missing reviews, then mark them `unclassified` |
| Note fails validation after 2 repairs | Stop, deliver nothing, save the rejected note |
| MCP server fails to start, or a tool is missing | Stop before any write |
| Document append reports an error | Stop. No draft is created, because it would link to a missing entry |
| Draft fails after the document succeeded | The next run resumes at the draft step |
| Connection lost during a write | Leave the status as `doc_pending` or `draft_pending` and ask for a manual check |

The last case matters because a write may have succeeded even though no reply arrived. The server has no read tool to confirm, so an automatic retry could publish the note twice. After checking, the operator runs `resolve` to mark the step as done or not done.

## 11. Project structure and configuration

```text
Miletsone 3(AI Agent + MCP)/
├── Docs/
│   ├── problemStatement.md
│   └── architecture.md
├── config/
│   ├── settings.yaml
│   └── themes.yaml             # approved themes, 5 at most
├── prompts/
│   ├── discover_themes.txt
│   ├── classify.txt
│   └── write_note.txt
├── pulse/
│   ├── __main__.py             # command line
│   ├── pipeline.py             # stage order, repair loop
│   ├── models.py               # pydantic contracts
│   ├── store.py                # SQLite access
│   ├── sources/
│   │   ├── base.py
│   │   └── file_import.py
│   ├── settings.py             # load and check settings.yaml
│   ├── filters.py              # which reviews to keep
│   ├── clean.py                # normalise, redact
│   ├── llm.py                  # Groq client, rate limiter
│   ├── themes.py               # discover, classify
│   ├── rank.py                 # statistics, quote candidates
│   ├── note.py                 # write, render
│   ├── validate.py             # the gate
│   └── publish.py              # MCP client, allowlist, ledger
├── scripts/
│   └── register_task.ps1       # weekly schedule
├── tests/
├── data/                       # git-ignored
├── .env                        # git-ignored
├── .env.example
├── .gitignore
└── requirements.txt
```

`config/settings.yaml`:

```yaml
window_weeks: 12              # 8 to 12
min_reviews: 100
max_words: 250
stale_after_days: 14
min_span_weeks: 8

play_store:
  import_dir: data/imports/play_store
  columns: { id: reviewId, rating: score, text: content, date: at, version: reviewCreatedVersion }
  date_format: null           # null means ISO 8601
  utc_offset: "+05:30"        # for dates without a timezone

llm:
  model: openai/gpt-oss-120b
  batch_size: 20
  tokens_per_minute: 8000
  max_repairs: 2

mcp:
  command: node
  args: ["dist/index.js"]
  cwd: "../mcp-server-4"      # the server reads its own .env and tokens.json here
```

`.env` holds `GROQ_API_KEY`, `PULSE_DOC_ID`, and `PULSE_EMAIL_TO`.

## 12. Running and scheduling

| Command | Effect |
| --- | --- |
| `python -m pulse check` | Test everything a run needs, without writing anything |
| `python -m pulse import` | Load exports and update `data/reviews.jsonl` |
| `python -m pulse discover-themes` | Propose themes for approval |
| `python -m pulse classify` | Sort reviews into themes and print the ranking |
| `python -m pulse run --dry-run` | Everything except delivery; prints the note and saves it for the next `run` |
| `python -m pulse run` | Full run for the current week |
| `python -m pulse run --send` | The same, but sends the email instead of saving a draft |
| `python -m pulse status` | Show recent runs and coverage |
| `python -m pulse resolve <week> <doc\|draft> <done\|not-done>` | Settle an interrupted delivery after a manual check |

**Schedule on Railway:** a cron service with no public address, Mondays at 03:30 UTC (09:00 in India), built from the `Dockerfile`. The database is on a volume at `/srv/pulse/data`. Failed runs are not restarted, because an uncertain delivery must be checked by a person. The setup is in `.railway/railway.ts`.

**Schedule on this computer instead:** Windows Task Scheduler, Mondays at 09:00, using the project's `.venv\Scripts\python.exe`, with "run as soon as possible after a missed start" enabled. The process exits non-zero on failure so the task history shows it.

A week that has already been drafted is skipped, so running the command twice is safe. This holds per database: never schedule both, as each has its own run ledger.

## 13. Testing

| Level | Coverage |
| --- | --- |
| Unit | CSV and JSONL parsing, column mapping, missing or malformed fields, redaction patterns, ranking, word count, every validation rule |
| Contract | LLM responses that are incomplete, misquoted, or over length trigger repair and then stop |
| MCP | An in-memory fake server: success, every error group, replies without structure, missing tool, connection lost mid-write, blocked `gmail_send_email` |
| Idempotency | Running the same week twice makes exactly one append and one draft |
| Privacy | Reviews seeded with fake PII; none may appear in the database, LLM requests, logs, or note |
| Quality | 100 hand-labelled reviews. Target: 85% agreement on theme |
| End to end | One live run against a test document and your own mailbox |

Automated tests use no network and no real Google account.

## 14. Reuse from earlier work

| Existing code | Decision |
| --- | --- |
| `MCP Server/` | **Not used.** Replaced by `mcp-server-4`, which has a draft tool and structured errors |
| `AI Agent/src/cleaner.py`: PII patterns | **Adapted**, adding Aadhaar, account, card, and UPI numbers, names, and IP addresses |
| `AI Agent/src/cleaner.py`: removal of repeated reviews | **Adopted** in `pulse/pipeline.py` |
| `AI Agent/src/cleaner.py`: language and length filters | **Rewritten.** The rules are similar, but the old Hinglish word list contains the English word "the", so it also drops ordinary English reviews |
| `AI Agent/src/review_exporter.py` | **Do not reuse by default.** It uses the scraper described in section 3.1 and saves usernames to disk |
| `AI Agent/src/clustering.py`, `embedder.py` | **Replace** with classification (section 5.2) |
| `AI Agent/src/pulse_generator.py` | **Replace.** Its action ideas are fixed sentences chosen by theme name, so they are not grounded in that week's reviews |

The earlier prototype has no delivery step.

## 15. Build order

| Phase | Deliverable | Done when |
| --- | --- | --- |
| 1. Foundation | Models, storage, cleaning | Seeded PII never reaches the database |
| 2. Source | Play Store file import | An export loads, and re-running adds no duplicates |
| 3. Themes | Discovery, classification, ranking | 85% agreement on the hand-labelled set |
| 4. Note | Writing, rendering, validation, repair | A dry run produces a compliant note |
| 5. Delivery | MCP server set up, publisher, ledger | Every delivery case passes against a fake server |
| 6. Automation | Readiness check, logs, scheduled task | An unattended weekly run succeeds |
| 7. Live check | README, first real delivery | One doc entry and one draft, checked by a person |

Phases 1 to 4 need no Google access.

## 16. Requirement traceability

| Requirement | Where it is met |
| --- | --- |
| Play Store reviews | 3.1 |
| App Store reviews | **Deferred:** 3.3, D4 |
| Last 8–12 weeks | 3.2 |
| Public exports only, no ToS violations | 3.1, D1 |
| At most 5 themes | 5.1 |
| Top 3 themes, 3 quotes, 3 actions | 5.3, 6 |
| Verbatim quotes | 6 |
| Actions grounded in themes | 6 |
| 250 words or fewer | 6 |
| No PII in any artifact | 6, 9 |
| Google Docs through MCP | 7 |
| Gmail draft through MCP | 7.2, 7.4 |
| No direct Google API integration | 1, 7.1 |

## 17. Open decisions

| # | Decision | Recommendation | Needed by |
| --- | --- | --- | --- |
| D1 | Is the GitHub export an acceptable source? | It is public and was checked against two others, but it has no licence and was most likely collected with a scraper. Confirm with the course; any other CSV or JSONL export can replace it. | Submission |
| D2 | Which MCP server is used? | **Settled:** `mcp-server-4`, a third-party server. The pulse project itself calls only MCP tools. | Phase 5 |
| D3 | Who receives the draft? | Your own address first, then a team alias once the notes are trusted. | Phase 5 |
| D4 | Is a Play Store-only submission acceptable? | App Store is deferred for now. Confirm with the course, or add it before final submission, because the original brief names both stores. | Final submission |

## References

- [Google Workspace MCP server tools](https://developers.google.com/workspace/guides/mcp-server-tools)
- [Gmail MCP `create_draft`](https://developers.google.com/workspace/gmail/api/reference/mcp/tools_list/create_draft)
- [Drive MCP `create_file`](https://developers.google.com/workspace/drive/api/reference/mcp/tools_list/create_file)
- [Google Play `robots.txt`](https://play.google.com/robots.txt) and [Google Terms of Service](https://policies.google.com/terms)
- [Groq structured outputs](https://console.groq.com/docs/structured-outputs) and [rate limits](https://console.groq.com/docs/rate-limits)
- [Groww on Google Play](https://play.google.com/store/apps/details?id=com.nextbillion.groww&hl=en_IN)
- [Groww on the App Store](https://apps.apple.com/in/app/groww-stocks-mutual-fund-ipo/id1404871703) (deferred)
