# Implementation Plan: Weekly Review Pulse for Groww

> Requirements: [problemStatement.md](problemStatement.md). Design: [architecture.md](architecture.md)
> Scope: Google Play reviews only. App Store reviews are deferred.
> Status on 2026-12-13: the code is finished, works with [mcp-server-4](https://github.com/saksham20189575/mcp-server-4), and passes 165 tests. The note for 2026-W50 was added to the Google Doc and sent by email through the MCP server. The code is on GitHub. Deployment waits for room on the Railway plan.

## 1. Plan at a glance

| Phase | Result | Code | Still open |
| --- | --- | --- | --- |
| [1. Foundation](#phase-1-foundation) | Reviews can be cleaned, redacted, and stored | Done | None |
| [2. Review import](#phase-2-review-import) | A Play Store export loads without duplicates | Done | None |
| [3. Themes](#phase-3-themes) | Every review has a theme; the top 3 are ranked | Done | Hand labels |
| [4. Note and validation](#phase-4-note-and-validation) | A dry run prints a compliant note | Done | Your read-through |
| [5. Delivery through MCP](#phase-5-delivery-through-mcp) | The note can reach Google Docs and Gmail | Done | None |
| [6. Weekly automation](#phase-6-weekly-automation) | The job runs weekly, unattended | Done | Login status, scheduling |
| [7. Live check and handover](#phase-7-live-check-and-handover) | One real delivery, checked by a person | Delivered once | Your look at the Doc and email, one draft run |
| [8. Deployment](#phase-8-deployment) | The weekly job runs on Railway | Done, not yet running on Railway | Room on the Railway plan |

```mermaid
flowchart LR
    P1["1. Foundation"] --> P2["2. Import"] --> P3["3. Themes"] --> P4["4. Note"] --> P5["5. Delivery"] --> P6["6. Automation"] --> P7["7. Live check"] --> P8["8. Deployment"]
    K(["Groq key and approved themes"]) -.-> P3
    R(["Railway plan"]) -.-> P8
```

### Rules for every phase

- A phase is finished only when all its exit criteria pass.
- Automated tests use no network, no LLM, and no Google account.
- Test data is invented. Real reviews are never committed.
- Run commands from the project root with `.venv\Scripts\python.exe`, shown below as `python`.

## 2. Decisions and manual steps

These need a person, not code. `python -m pulse check` shows which are missing.

| Item | Needed by | Status |
| --- | --- | --- |
| **D1:** choose the Play Store export | Phase 2 | **Settled:** a public export on GitHub (see Phase 2) |
| `GROQ_API_KEY` in `.env` | Phase 3 | Done |
| Approve `config/themes.yaml` | Phase 3 | Done |
| Hand-label 100 reviews | Phase 3 | Open |
| **D2:** choose the MCP server | Phase 5 | **Settled:** `mcp-server-4`, replacing the local `MCP Server/` |
| Create a Google OAuth client and log in: `npm run auth -- --callback-server` in `mcp-server-4/` | Phase 5 | Done. The login may expire after 7 days (task 6.5). |
| `PULSE_EMAIL_TO` in `.env` (**D3**) | Phase 7 | Done |
| `PULSE_DOC_ID` in `.env` | Phase 7 | Done |
| Make room on Railway: the free plan has reached its limit | Phase 8 | **Open** |
| Create an empty GitHub repository `Groww-Review-Pulse` | Phase 8 | Done |
| **D4:** confirm a Play Store-only submission is acceptable | Submission | Open |

---

## Phase 1: Foundation

**Goal:** a tested base that stores reviews safely, with no personal data.

| # | Task | File |
| --- | --- | --- |
| 1.1 | Create the folder structure, `.venv`, and `requirements.txt` (`groq`, `mcp`, `pydantic`, `PyYAML`, `python-dotenv`, `tenacity`, `pytest`, `pytest-asyncio`) | project root |
| 1.2 | Add `.gitignore` covering `.env`, `data/`, and `.venv/`, plus `.env.example` with names only | project root |
| 1.3 | Load and validate settings; reject a window outside 8 to 12 weeks | `config/settings.yaml`, `pulse/settings.py` |
| 1.4 | Define the data contracts: `Review`, `Classification`, `PulseNote`, `SourceResult` | `pulse/models.py` |
| 1.5 | Create the SQLite tables and access functions | `pulse/store.py` |
| 1.6 | Clean text: strip HTML, normalise Unicode, keep the wording unchanged | `pulse/clean.py` |
| 1.7 | Redact email, phone, PAN, Aadhaar, account number, card number, UPI ID, device ID, IP address, and URL patterns, and set `has_redaction` | `pulse/clean.py` |
| 1.8 | Set up logging that records counts and keys, never review text | `pulse/__main__.py` |

`pulse/settings.py` is a small addition to the structure in the architecture document.

**Watch for**

- The PII patterns in `AI Agent/src/cleaner.py` are a starting point only. Its Hinglish word list contains the English word "the", so it also removes ordinary English reviews.
- Redaction must not damage ordinary numbers. "Lost 50000 on 12/10" should survive unchanged.

**Tests:** each PII type in several formats, numbers that are not PII, invalid settings rejected.

**Exit criteria**

- [x] All tests pass
- [x] Reviews seeded with every PII type leave none in the database file
- [ ] `git status` (once a repository exists) does not list `.env` or `data/`

---

## Phase 2: Review import

**Goal:** load a Play Store export repeatedly and safely, keeping only the reviews worth analysing.

| # | Task | File |
| --- | --- | --- |
| 2.1 | Define the `ReviewSource` interface | `pulse/sources/base.py` |
| 2.2 | Read CSV and JSONL with configurable column names; accept a missing title | `pulse/sources/file_import.py` |
| 2.3 | Drop author fields while parsing, before anything is stored or logged | `pulse/sources/file_import.py` |
| 2.4 | Parse ISO dates, or one configured format, and convert to UTC | `pulse/sources/file_import.py` |
| 2.5 | **Keep only English reviews of more than 8 words, without emoji.** Hinglish counts as non-English. The same text posted as several reviews is kept once. | `pulse/filters.py`, `pulse/pipeline.py` |
| 2.6 | Build the review key from the store review ID, or from a content hash if there is none | `pulse/store.py` |
| 2.7 | Record counts: in the window, older, unreadable, and dropped by each filter | `pulse/pipeline.py` |
| 2.8 | Delete the import file after a successful load; keep it if loading fails | `pulse/sources/file_import.py` |
| 2.9 | Remove reviews older than the window plus 4 weeks | `pulse/store.py` |
| 2.10 | Write `data/reviews.jsonl`, a readable copy of the stored reviews | `pulse/store.py` |
| 2.11 | Create an invented sample export of 150 reviews | `tests/fixtures/` |

### The data in use

Source: the public GitHub repository [Tanvi45/groww-product-intelligence](https://github.com/Tanvi45/groww-product-intelligence), files `groww_reviews_public.csv` and `groww_reviews_new_public.csv`. They contain no usernames.

**Is it genuine?** Reviews were compared with two other public exports collected separately. In the period they share, 1,102 and 1,160 long reviews have identical text, and every one has the same star rating.

**Limits:** the repository has no licence, so the data is for analysis only and must not be republished. Its author most likely collected it with the scraper described in architecture section 3.1. This project runs no scraper, but check that the course accepts such a source.

| Step | Reviews |
| --- | --- |
| In the files | 8,814 |
| In the 12-week window | 8,488 |
| Dropped: 8 words or fewer | 7,152 |
| Dropped: not English | 193 |
| Dropped: contains emoji | 14 |
| **Stored** | **1,129**, dated 2026-09-20 to 2026-12-11 |

**Exit criteria**

- [x] The export loads with the correct count and date range
- [x] Loading it twice adds no duplicates
- [x] A bad row is counted and skipped; a missing required column stops the import with a clear message

---

## Phase 3: Themes

**Goal:** classify every review into at most 5 approved themes and rank them.

### What the reviews show

This analysis covers the 1,129 reviews in `data/reviews.jsonl`. Topics were counted with keywords, so a review can appear in several rows and the counts are approximate. 120 reviews were also read in full or in part.

| Topic | Reviews | Share | Average stars |
| --- | --- | --- | --- |
| Praise and ease of use | 302 | 27% | 4.4 |
| App faults: hanging, lag, login, updates | 270 | 24% | 2.2 |
| Customer support | 266 | 24% | 2.1 |
| Charts, tools and feature requests | 223 | 20% | 2.9 |
| Charges and brokerage | 138 | 12% | 2.6 |
| Orders, stop-loss and exits | 131 | 12% | 2.1 |
| Deposits, withdrawals and refunds | 126 | 11% | 2.1 |
| KYC and account service | 75 | 7% | 1.8 |

What this means for the design:

1. **Detailed reviews are far more negative than the full set.** The stored reviews average 2.9 stars, while all 8,814 in the export average 4.4, because short reviews are mostly 5 stars. The note therefore says "detailed English reviews" and must not be read as Groww's overall rating.
2. **App faults and order problems overlap.** Many reviews describe one event: the app hangs, so the exit fails and money is lost. Separate themes would split these at random, so they form one theme.
3. **Feature requests come from happy users too.** They are requests, not faults, and need their own theme.
4. **"Support" is often an aside.** Many reviews about money or faults end with "and support does not reply". The definition says to use the original problem in those cases.
5. **Star ratings can contradict the text.** Some 5-star reviews report serious faults. Classification relies on the text.
6. **Reviewers sometimes name themselves or others.** One gave a full name, which led to a new redaction pattern. The `contains_pii` flag covers names that patterns miss.

### Proposed themes

These are in `config/themes.yaml`, waiting for approval:

| Theme | Covers |
| --- | --- |
| Trading and app reliability | Orders, stop-loss, exits, hanging, lag, login, faults after updates |
| Features and charts | Requests for new or removed features, chart tools, indicators, layout |
| Ease of use | How simple the app is to learn and use |
| Charges and money transfers | Brokerage, fees, deductions, deposits, withdrawals, refunds |
| Support and account service | Customer support, KYC, activation, closure, privacy |

### Tasks

| # | Task | File | Status |
| --- | --- | --- | --- |
| 3.1 | Groq client: strict JSON-schema output, timeouts, backoff that respects `retry-after` | `pulse/llm.py` | Done |
| 3.2 | Limiter for 8K tokens per minute; token use is reported | `pulse/llm.py` | Done |
| 3.3 | Analyse the real reviews and propose themes | `config/themes.yaml` | Done |
| 3.4 | `discover-themes` command, to propose themes with the LLM later | `pulse/themes.py` | Done |
| 3.5 | **Manual:** edit the proposal if needed, then set `approved: true` | `config/themes.yaml` | Done |
| 3.6 | Classify in batches of 20, saving each batch as it finishes | `pulse/themes.py` | Done |
| 3.7 | Check that every review comes back once; retry only the missing ones | `pulse/themes.py` | Done |
| 3.8 | Rank themes by count, with average rating and weekly change | `pulse/rank.py` | Done |
| 3.9 | Shortlist up to 15 reviews per top theme as quotes and evidence | `pulse/rank.py` | Done |
| 3.10 | **Manual:** label 100 reviews in `data/labels.csv`, then measure agreement | `tests/eval_themes.py` | Open |

Run in this order:

```powershell
python tests/eval_themes.py sample    # then fill in the label column
python -m pulse classify
python tests/eval_themes.py score
```

**Watch for**

- Label **before** running `classify`, or the answers will influence you.
- The first run needs about 57 LLM calls, roughly 145K tokens and 20 minutes. The daily limit is 200K tokens, so there is room for only one full run a day.
- Editing a theme or the prompt changes its version automatically, and every review is then classified again.

**Exit criteria**

- [x] `themes.yaml` is approved and holds 3 to 5 themes
- [ ] At least 85% agreement with the hand labels
- [x] `unclassified` is 25% or less: 18% (205 of 1,129). Praise without a reason belongs there, so check this number first.
- [x] A second run makes no LLM calls for reviews already classified (tested with a fake LLM)

**If agreement is below 85%:** read the disagreements that `score` prints. Change the theme definitions first and the prompt second.

---

## Phase 4: Note and validation

**Goal:** a dry run that produces a compliant note, or refuses to.

| # | Task | File |
| --- | --- | --- |
| 4.1 | Write the validation rules from architecture section 6 **first**, with tests | `pulse/validate.py` |
| 4.2 | Write the note prompt: 3 summaries, 3 quotes, and 3 actions, each citing its evidence | `prompts/write_note.txt`, `pulse/note.py` |
| 4.3 | Render plain text; code fills in names, counts, ratings, and dates | `pulse/note.py` |
| 4.4 | Add the repair loop: send back the exact errors, at most twice | `pulse/pipeline.py` |
| 4.5 | Add the data-volume stop and the coverage footer | `pulse/validate.py`, `pulse/note.py` |
| 4.6 | Save the note, validation report, and evidence list for each run | `pulse/pipeline.py` |
| 4.7 | Add `run --dry-run` and `status`. A dry run saves the note, and the next `run` delivers that exact text. | `pulse/__main__.py` |

**Watch for**

- Count words on the **final rendered text**, including headings and footer.
- Quotes must match the stored text exactly. Normalise only whitespace and quotation-mark style.
- Actions should be specific enough to assign. "Improve the app" passes the code checks but fails the read-through below.

**Tests:** one failing example per rule, an altered quote, a quote from the wrong theme, 251 words, PII in the output, repair that succeeds, repair that gives up.

**Exit criteria**

- [x] A dry run on real data produces a note that passes every check (2026-W50, first attempt)
- [x] All 3 quotes can be traced to stored reviews through the evidence list
- [x] A deliberately broken note is blocked after two repairs
- [ ] **Manual read-through:** the note makes sense in under two minutes, and each action follows from its theme

---

## Phase 5: Delivery through MCP

**Goal:** the validated note reaches Google Docs and Gmail Drafts through `mcp-server-4`.

### The MCP server

[mcp-server-4](https://github.com/saksham20189575/mcp-server-4) is a TypeScript server for Node.js 20 or later. This section comes from its README and from reading its code at commit `203fa75`. The server builds, and the project has connected to it without a Google login.

| Tool | Inputs | On success |
| --- | --- | --- |
| `google_docs_append_content` | `documentId`, `content`, optional `tabId` and `ensureLeadingNewline` | `status: "appended"`, `charactersAppended` |
| `gmail_create_draft` | `to` (a **list**), `subject`, `body`, optional `cc`, `bcc` and `bodyType` (`text` or `html`) | `status: "draft_created"`, `draftId` |
| `gmail_send_email` | Same as the draft tool | `status: "sent"`. **Blocked unless a person runs `run --send`.** |

The tools answer with a fixed structure, so results no longer have to be recognised by their wording:

```json
{ "ok": true, "action": "gmail_create_draft", "status": "draft_created", "draftId": "..." }
{ "ok": false, "action": "google_docs_append_content", "error": { "code": "DOC_NOT_FOUND", "message": "...", "retryable": false } }
```

**What changes from the local server**

| | Local `MCP Server/` | `mcp-server-4` |
| --- | --- | --- |
| Draft tool | Had to be added | Built in |
| Document argument | `document_id`, ID or link | `documentId`, **ID only**. `pulse/publish.py` already extracts the ID from a link. |
| Recipient | One address as text | A list of addresses |
| Errors | Ordinary text | Error codes, with the MCP error flag set |
| Google login | `python -m src.auth`, `token.json` | `npm run auth`, `tokens.json` |
| OAuth client | `credentials.json` | Client ID and secret in the server's own `.env` |

### 5A: Set up the server

Place it next to this project, at `f:\AI projects\mcp-server-4`. Node.js 26 and Git are already installed.

| # | Task | Status |
| --- | --- | --- |
| 5.1 | Clone the repository and check out commit `203fa75`, so later changes cannot arrive unnoticed | Done |
| 5.2 | Run `npm ci`, `npm run build` and `npm test` | Done: 36 tests pass |
| 5.3 | **Manual:** in Google Cloud, enable the Gmail and Google Docs APIs and create an OAuth client of type "Desktop app". The client made for the local server can be reused if it has this type. | Done |
| 5.4 | **Manual:** copy `.env.example` to `.env` in the server folder and fill in `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`. Keep the other values. | Done |
| 5.5 | **Manual:** run `npm run auth -- --callback-server`, open the link it prints, and approve both permissions (`gmail.compose` and `documents`) | Done |

```powershell
cd "f:\AI projects"
git clone https://github.com/saksham20189575/mcp-server-4
cd mcp-server-4
git checkout 203fa75354fe7bd253534ca4703d8c0998414a7b
npm ci
npm run build
npm test
```

**Watch for**

- **Use `stdio` only.** In HTTP mode the server does not check who is calling, so anyone who can reach it could send email from your account. Setting a `PORT` variable switches it to HTTP mode. Do not deploy it to Railway with your login.
- `.env` and `tokens.json` give access to your Gmail and Docs. Both are git-ignored; never copy them into this project.
- The server looks for both files in the folder it is **started from**, so it must be started from its own folder (task 5.6).

**Exit criteria for 5A**

- [x] The server builds and its own tests pass
- [x] `tokens.json` exists in the server folder

### 5B: Adapt the publisher

| # | Task | File | Status |
| --- | --- | --- | --- |
| 5.6 | Start the new server from its own folder: add a `cwd` setting | `config/settings.yaml`, `pulse/settings.py`, `pulse/publish.py` | Done |
| 5.7 | Use the new tool names and arguments. Allow only the append and draft tools. | `pulse/publish.py` | Done |
| 5.8 | Accept a call only if `ok` is true and `status` is the expected one | `pulse/publish.py` | Done |
| 5.9 | Sort error codes into "nothing was written" and "uncertain" (table below) | `pulse/publish.py` | Done |
| 5.10 | Change the fake server and tests to the new tools and replies | `tests/test_publish.py`, `tests/test_cli.py` | Done |
| 5.11 | Describe the new server and its setup | `README.md`, `Docs/architecture.md` | Done |
| 5.12 | Run ledger: save the status before and after each write | `pulse/publish.py`, `pulse/store.py` | Done, no change needed |
| 5.13 | Append the note first, then create the draft with the document link | `pulse/publish.py` | Done |
| 5.14 | `run` and `resolve` commands; `run --send` to send the email at once | `pulse/__main__.py` | Done |
| 5.15 | **Manual:** create the pulse document and set `PULSE_DOC_ID` in this project's `.env` | none | Done |

New settings for task 5.6:

```yaml
mcp:
  command: node
  args: ["dist/index.js"]
  cwd: "../mcp-server-4"      # the server reads its .env and tokens.json here
```

Error codes for task 5.9:

| Meaning | Codes | What the run does |
| --- | --- | --- |
| Nothing was written | `INVALID_INPUT`, `PAYLOAD_TOO_LARGE`, `AUTH_NOT_CONFIGURED`, `GOOGLE_AUTH_REQUIRED`, `GOOGLE_TOKEN_REFRESH_FAILED`, `INSUFFICIENT_SCOPE`, `DOC_NOT_FOUND`, `DOC_PERMISSION_DENIED`, `GOOGLE_RATE_LIMITED` | Stops. Fix the cause and run again. |
| Uncertain | `DOC_APPEND_FAILED`, `GMAIL_DRAFT_CREATE_FAILED`, `GMAIL_SEND_FAILED`, `GOOGLE_API_UNAVAILABLE`, `INTERNAL_ERROR`, any unknown code, or a reply without this structure | Stops. A person checks, then runs `resolve`. |

**Watch for**

- **Do not retry because `retryable` is true.** The server also sets it for Google server errors, after which the write may already have happened.
- A failed draft is usually reported as `GMAIL_SEND_FAILED`. That is only the name of the code; nothing was sent.
- At start-up the server prints log lines where only MCP messages belong. A test with a stand-in server showed that our client logs "Failed to parse JSONRPC message" and carries on, so this can be ignored.
- Use a **separate test document** until Phase 7 is finished.

**Tests (fake MCP server):** success, one error of each kind, a reply without structure, missing tool, lost connection, blocked `gmail_send_email`, resume at the draft step, second run in the same week.

**Exit criteria for 5B**

- [x] All project tests pass with the new tool names and replies (165 tests)
- [x] `python -m pulse check` says OK for the MCP server, using the real `mcp-server-4`
- [x] Running again in the same week changes nothing (tested with a fake server)
- [x] If the document step fails, the run stops and creates no draft (tested with a fake server)
- The live checks are in Phase 7.

---

## Phase 6: Weekly automation

**Goal:** a job that runs weekly without help and reports clearly when it cannot.

### What the MCP tools do, and what follows from it

| Tool | Behaviour | Consequence for this project |
| --- | --- | --- |
| `google_docs_append_content` | Adds plain text at the end of an existing document. Cannot create one. | A person creates the document once. The note uses no Markdown. A wrong entry must be deleted by hand. |
| `gmail_create_draft` | Saves a draft and sends nothing | A person reads and sends it |
| `gmail_send_email` | Sends at once | Blocked unless a person runs `run --send`. The brief asks for a draft, so scheduled runs always save one. |
| All three | Nothing can be read back | After an uncertain result, a person checks and runs `resolve` |
| All three | They share one login | If it expires, both delivery steps fail |

No tool can test the Google login without writing something. `check` therefore covers everything else. An expired login appears at the first delivery step as `GOOGLE_AUTH_REQUIRED` or `GOOGLE_TOKEN_REFRESH_FAILED`, before anything is written. The note is kept, and the next `run` continues from there.

| # | Task | File | Status |
| --- | --- | --- | --- |
| 6.1 | `check` command: reviews, themes, Groq key, delivery settings, MCP server | `pulse/__main__.py` | Done |
| 6.2 | One log file per run, keeping the last 20, without review text or addresses | `pulse/__main__.py` | Done |
| 6.3 | Non-zero exit code on failure, so the task history shows it | `pulse/__main__.py` | Done |
| 6.4 | Script to schedule the job: Mondays at 09:00, run after a missed start | `scripts/register_task.ps1` | Done |
| 6.5 | **Manual:** make sure the Google login lasts longer than a week | Google Cloud console | Open |
| 6.6 | **Manual:** run the script, after Phase 7 has succeeded. **Skip this if you deploy to Railway (Phase 8).** | none | Open |

**Watch for**

- **Google login expiry.** If the Google Cloud app is "External" and in "Testing" status, the login expires after 7 days, so a weekly job would fail every time. Change the status to "In production" on the Google Auth Platform "Audience" page.
- **The export is still a manual step.** Put a new file in the import folder before each run. Without one, the note uses stored reviews and says so once they are more than 14 days old.
- The job runs only while you are logged on to Windows.

**Exit criteria**

- [x] A failure is written to the log and gives a non-zero exit code
- [x] The scheduling script works in preview mode (`-WhatIf`)
- [ ] The scheduled task completes on its own once

---

## Phase 7: Live check and handover

**Goal:** one real delivery, checked by a person, and a project someone else can run.

| # | Task | Status |
| --- | --- | --- |
| 7.1 | Write the README: setup, weekly steps, commands, problems and fixes | Done |
| 7.2 | **Manual:** fill in `.env`, approve the themes, and log in to Google (section 2) | Done |
| 7.3 | Run `python -m pulse check` until every line says OK | Done |
| 7.4 | Run `python -m pulse run --dry-run` and read the note | Done |
| 7.5 | Run `python -m pulse run` with a **test document**, or `run --send` to send the email as well | Done with `run --send` on 2026-12-13 |
| 7.6 | Look at the document and the draft (checks below) | Open |
| 7.7 | Put the real document in `PULSE_DOC_ID` and share it with its readers | Open |
| 7.8 | Tick the acceptance checklist in `problemStatement.md` | Partly done |

**Watch for**

- Each week is delivered once. After a test delivery, the real document gets its first note the following week.
- Automatic checks cannot judge whether a quote is fair or whether an action makes sense. That is the purpose of task 7.4.

**Exit criteria**

- [ ] The document has exactly one new entry, and Gmail Drafts has exactly one new draft
- [ ] The draft holds the full note and a working link, special characters display correctly, and nothing was sent
- [x] Running `run` again changes nothing
- [x] No name or other personal detail appears in the note
- [ ] Someone else can set up the project using only the README
- [ ] Every item in the acceptance checklist is ticked

---

## Phase 8: Deployment

**Goal:** the weekly job runs on Railway, deployed from GitHub like Milestone 2.

| | Milestone 2 | This project |
| --- | --- | --- |
| Source | GitHub repository | GitHub repository |
| Platform | Railway | Railway |
| Type | Website with a public address | Weekly job without an address |
| Build | Railway's Python builder | `Dockerfile`, because it needs Python and Node.js |
| Saved data | | Volume at `/srv/pulse/data` |

| # | Task | File | Status |
| --- | --- | --- | --- |
| 8.1 | One image with the agent and the MCP server, at the fixed commit | `Dockerfile` | Done. GitHub builds it on every push. |
| 8.2 | Schedule, volume and variable names as code | `.railway/railway.ts` | Written. Not applied yet. |
| 8.3 | Run the tests and build the image on every push | `.github/workflows/ci.yml` | Done. The first run passed. |
| 8.4 | Pass the Google login from Railway variables to the server | `pulse/publish.py` | Done |
| 8.5 | Commit the project to a local Git repository, without secrets or review data | none | Done |
| 8.6 | **Manual:** make room on Railway. Creating the project failed with "Free plan resource provision limit exceeded". | none | Open |
| 8.7 | **Manual:** create the GitHub repository, then push | none | Done: [Groww-Review-Pulse](https://github.com/sarveshnigalye/Groww-Review-Pulse), public |
| 8.8 | Create the Railway project, set the variables and upload `pulse.db` (steps in the README) | none | Open |
| 8.9 | Trigger one run and read its log | none | Open |

**Watch for**

- **Schedule it in one place only.** Windows and Railway each have their own run ledger, so using both publishes the note twice.
- Finish Phase 7 first, then upload `pulse.db`. Railway then knows that week is done.
- The reviews are not in the repository, because the export has no licence.
- The login on Railway expires like the local one (task 6.5).

**Exit criteria**

- [x] The image builds
- [ ] One run on Railway finishes and adds one entry and one draft
- [ ] A second run in the same week changes nothing

---

## 3. Milestones

| Milestone | After | What can be shown | Status |
| --- | --- | --- | --- |
| **M1: Data** | Phase 2 | An export loaded and cleaned, with no personal data | Reached |
| **M2: Insight** | Phase 4 | A complete, validated weekly note | Reached: the note for 2026-W50 |
| **M3: Delivery** | Phase 7 | The note in Google Docs and a Gmail draft. **All in-scope requirements are met.** | Doc entry and email delivered. A Gmail **draft** is still to be shown. |
| **M4: Operation** | Phase 8 | An unattended weekly run | After M3 |

## 4. Main risks

| Risk | Effect | Response |
| --- | --- | --- |
| The course does not accept the GitHub export | The data must be replaced | Ask early; any CSV or JSONL export can be loaded instead |
| Readers take the note for Groww's overall rating | Wrong conclusions | The note says "detailed reviews"; the README explains the difference |
| The export is old or covers a short period | The note is not a current picture | Coverage footer states it; look for a newer export |
| Themes overlap | Wrong counts and mismatched quotes | Contrasting definitions, measured against hand labels |
| LLM limits interrupt the first run | The run spreads over two days | Finished batches are saved and the run resumes |
| PII that patterns miss reaches the note | Breaks a key constraint | Classifier flag, plus a person reading the draft |
| A note is published twice | Confuses readers | Run ledger, and no automatic retry after a lost connection |
| The Google login expires | The weekly run fails | Task 6.5 |
| `mcp-server-4` is someone else's code and holds access to your Gmail and Docs | A harmful change could misuse the account | Fixed commit, `npm ci`, `stdio` only; read the changes before updating |

## 5. Requirement coverage

| Requirement | Phase |
| --- | --- |
| Import 8–12 weeks of reviews | 2 |
| Public exports only | 2, D1 |
| At most 5 themes | 3 |
| Top 3 themes, 3 quotes, 3 actions | 4 |
| Verbatim quotes, 250 words or fewer | 4 |
| No PII in any artifact | 1, 3, 4 |
| Google Docs and Gmail draft through MCP | 5, 7 |

## 6. Deferred work

- **App Store reviews:** one new `ReviewSource`, about 1 day. Findings are in architecture section 3.3. Do this before submission if D4 requires both stores.
- **Other MCP servers:** two alternatives if `mcp-server-4` does not work out. The local `MCP Server/` has a draft tool, but would need the delivery code changed back and a new login (`python -m src.auth`). Google's hosted servers are described in architecture section 7.6.
