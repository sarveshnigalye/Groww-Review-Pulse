# Groww Review Pulse

Turns public Google Play reviews of Groww into a weekly one-page note: the top 3 themes, 3 user quotes and 3 action ideas. The note is added to a Google Doc and saved as a Gmail draft, both through an MCP server. A person reads the draft and sends it.

Design: [Docs/architecture.md](Docs/architecture.md). Plan and status: [Docs/implementation-plan.md](Docs/implementation-plan.md).

## Set up once

You need Python 3.15, Node.js 20 or later, Git, and a [Groq API key](https://console.groq.com/keys).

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
2. **Set up the MCP server and log in to Google.** See [below](#the-mcp-server).
3. **Approve the themes.** Read `config/themes.yaml`, edit it if needed, and set `approved: true`.
4. **Check everything:**

   ```powershell
   .venv\Scripts\python.exe -m pulse check
   ```

### The MCP server

[mcp-server-4](https://github.com/saksham20189575/mcp-server-4) holds the Google login and writes to Google Docs and Gmail. It must be in the folder next to this one:

```powershell
cd ..
git clone https://github.com/saksham20189575/mcp-server-4
cd mcp-server-4
git checkout 203fa75354fe7bd253534ca4703d8c0998414a7b
npm ci
npm run build
Copy-Item .env.example .env
```

1. In [Google Cloud](https://console.cloud.google.com/), enable the Gmail API and the Google Docs API, and create an OAuth client of type "Desktop app".
2. Put its ID and secret in `mcp-server-4\.env` as `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`. Keep the other values.
3. Run `npm run auth -- --callback-server`, open the link it prints, and approve both permissions.

Never run this server in HTTP mode with your login. That mode does not check who is calling, so anyone who can reach it could send email from your account.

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

To send the email at once instead of saving a draft, use `run --send` in step 3. Nobody can check the email after that, so read the note first.

Running `run` again in the same week does nothing, so a note is never published twice. The first run takes about 20 minutes because of Groq's rate limit. If it stops at a limit, run it again later and it continues where it stopped.

### Run it automatically on this computer

```powershell
powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1           # Mondays at 09:00
powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Remove
```

Each run writes a log to `data\logs`.

## Deploy to Railway

On Railway the agent is a weekly job (Mondays at 09:00 India time), not a website, so it has no web address. The `Dockerfile` puts the agent and the MCP server in one container. Railway builds it from GitHub, like the Milestone 2 project.

**Schedule it in one place only.** This computer and Railway each keep their own record of what was delivered, so using both would publish the note twice.

1. Create an empty GitHub repository named `Groww-Review-Pulse` and push this project to it. If you use another name, change `REPO` in `.railway/railway.ts`.
2. Create the Railway project and its resources. The plan must have room for one more project.

   ```powershell
   npm ci
   railway init --name groww-review-pulse
   railway config plan      # read the changes first
   railway config apply
   ```

3. In the Railway dashboard, set these variables on the `pulse` service:

   | Variable | Value |
   | --- | --- |
   | `GROQ_API_KEY`, `PULSE_DOC_ID`, `PULSE_EMAIL_TO` | Same as in this project's `.env` |
   | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Same as in `mcp-server-4\.env` |
   | `GOOGLE_TOKENS_JSON` | The content of `mcp-server-4\tokens.json` |

4. Upload the stored reviews. They are not in the repository, because the export has no licence.

   ```powershell
   railway volume files upload data\pulse.db /pulse.db
   ```

5. Run it once and read the log:

   ```powershell
   railway cron run --service pulse --yes
   railway logs --service pulse
   ```

To add a new export later, upload it to `/imports/play_store/` on the volume.

## Commands

All start with `.venv\Scripts\python.exe -m pulse`.

| Command | What it does |
| --- | --- |
| `check` | Tests everything a run needs, without writing anything |
| `import` | Loads exports and updates `data\reviews.jsonl`, a readable copy |
| `discover-themes` | Proposes a new theme list. An approved list is never overwritten. |
| `classify` | Sorts reviews into themes and prints the ranking |
| `run --dry-run` | Makes the note without delivering it |
| `run` | Does the whole week, including delivery as a Gmail draft |
| `run --send` | The same, but sends the email at once |
| `status` | Shows stored reviews and past runs |
| `resolve` | Records the result of an interrupted delivery |

## If something goes wrong

| Message | What to do |
| --- | --- |
| `GOOGLE_AUTH_REQUIRED` or `GOOGLE_TOKEN_REFRESH_FAILED` | Log in again: `npm run auth -- --callback-server` in the `mcp-server-4` folder. On Railway, also update `GOOGLE_TOKENS_JSON`. If this happens every week, your Google Cloud app is in "Testing" status, where logins expire after 7 days. Change it to "In production" on the Google Auth Platform "Audience" page. |
| `Failed to parse JSONRPC message` | Ignore it. The MCP server prints start-up messages where only MCP messages belong. |
| `It is not certain whether the ... step worked` | The result is unclear, so the note may or may not be there. Look in the document, or in Gmail Drafts and Sent, then run the `resolve` command shown in the message. |
| `The note failed validation` | Nothing was delivered. The reasons are in `data\runs\<week>\validation.json`. Run it again. |
| `has no column named ...` | The export uses other column names. Change `play_store.columns` in `config/settings.yaml`. |
| `Groq usage limit reached` | Run it again later. Finished work is saved. |

## Which reviews are used

Only English reviews of more than 8 words, without emoji, from the last 12 weeks. Hinglish is treated as non-English. The same text posted several times counts once.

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
