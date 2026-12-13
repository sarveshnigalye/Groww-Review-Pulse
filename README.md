# Groww Review Pulse

Turns public Google Play reviews of Groww into a weekly one-page note: the top 3 themes, 3 user quotes and 3 action ideas. The note is added to a Google Doc and saved as a Gmail draft, both through an MCP server. A person reads the draft and sends it.

Design: [Docs/architecture.md](Docs/architecture.md). Plan and status: [Docs/implementation-plan.md](Docs/implementation-plan.md).

## Set up once

You need Python 3.15, a [Groq API key](https://console.groq.com/keys), and the `MCP Server` project in the folder next to this one.

Run these from this folder in PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env     # skip if .env already exists
```

1. **Fill in `.env`:**
   - `GROQ_API_KEY`: your Groq key
   - `PULSE_DOC_ID`: the link or ID of a Google Doc you can edit. Use a test document first.
   - `PULSE_EMAIL_TO`: one address, for the Gmail draft
2. **Log in to Google.** In the `MCP Server` folder, run `python -m src.auth` and approve the permissions.
3. **Approve the themes.** Read `config/themes.yaml`, edit it if needed, and set `approved: true`.
4. **Check everything:**

   ```powershell
   .venv\Scripts\python.exe -m pulse check
   ```

## Every week

1. Put a new review export (CSV or JSONL) in `data\imports\play_store`. It is deleted after it loads. Without a new file, the stored reviews are used, and the note says so once they are more than 14 days old.
2. Make the note and read it:

   ```powershell
   .venv\Scripts\python.exe -m pulse run --dry-run
   ```

3. Deliver that exact note:

   ```powershell
   .venv\Scripts\python.exe -m pulse run
   ```

4. Open Gmail Drafts, read the draft, and send it.

Running `run` again in the same week does nothing, so a note is never published twice. The first run takes about 20 minutes because of Groq's rate limit. If it stops at a limit, run it again later and it continues where it stopped.

### Run it automatically

```powershell
powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1           # Mondays at 09:00
powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Remove
```

Each run writes a log to `data\logs`.

## Commands

All start with `.venv\Scripts\python.exe -m pulse`.

| Command | What it does |
| --- | --- |
| `check` | Tests everything a run needs, without writing anything |
| `import` | Loads exports and updates `data\reviews.jsonl`, a readable copy |
| `discover-themes` | Proposes a new theme list. An approved list is never overwritten. |
| `classify` | Sorts reviews into themes and prints the ranking |
| `run --dry-run` | Makes the note without delivering it |
| `run` | Does the whole week, including delivery |
| `status` | Shows stored reviews and past runs |
| `resolve` | Records the result of an interrupted delivery |

## If something goes wrong

| Message | What to do |
| --- | --- |
| `Authentication Error` | Log in again: `python -m src.auth` in the `MCP Server` folder. If this happens every week, your Google Cloud app is in "Testing" status, where logins expire after 7 days. Change it to "In production" on the Google Auth Platform "Audience" page. |
| `It is not certain whether the ... step worked` | The reply was lost, so the note may or may not be there. Look in the document or in Gmail Drafts, then run the `resolve` command shown in the message. |
| `The note failed validation` | Nothing was delivered. The reasons are in `data\runs\<week>\validation.json`. Run it again. |
| `has no column named ...` | The export uses other column names. Change `play_store.columns` in `config/settings.yaml`. |
| `Groq usage limit reached` | Run it again later. Finished work is saved. |

## Which reviews are used

Only English reviews of more than 8 words, without emoji, from the last 12 weeks. Hinglish is treated as non-English.

**The note does not show Groww's overall rating.** Most Play Store reviews are a few words with 5 stars, and those are left out. The remaining detailed reviews are much more critical: in December 2026 they averaged 2.9 stars, compared with 4.4 for all reviews in the export.

## Privacy

- Usernames are dropped while a file is read. Emails, phone numbers, IDs and similar details are removed before anything is saved or sent to Groq.
- `data/` and `.env` are git-ignored. Do not commit them.
- Automatic checks can miss a name written inside a review, so read each note before sending it.

## Tests

```powershell
.venv\Scripts\python.exe -m pytest
```

The tests use invented data, no network and no Google account.
