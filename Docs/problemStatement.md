# Problem Statement: Weekly Review Pulse for Groww

> Milestone 3 (AI Agent + MCP). Source: [Problem Statement.txt](<Problem Statement.txt>)
> Current scope: Google Play reviews only. App Store reviews are deferred (section 9).

## 1. Overview

**Product:** Groww (Groww Stocks, Mutual Fund, IPO)

**Goal:** Turn raw mobile-store feedback into a weekly pulse the team can scan in minutes, covering:

- what users care about
- what they actually said
- what to do next

Reviews are already public. The job is to aggregate, theme, summarize, and deliver that insight through familiar surfaces: **Google Docs** for the written pulse and **Gmail** for a draft you can send yourself, without handling credentials or REST wiring yourself.

## 2. Who This Helps

| Audience | Why |
| --- | --- |
| Product / Growth | Prioritize fixes and improvements from real signals |
| Support | Align messaging with what users are actually saying |
| Leadership | One-page health check without drowning in raw reviews |

## 3. End-to-End Flow

This is what "done" looks like:

1. **Pull** recent Play Store reviews for Groww, within the constraints in section 7.
2. **Cluster** them into a small set of themes and distill a one-page weekly note.
3. **Publish** the note where stakeholders can read it (Google Docs).
4. **Draft** an email to yourself, or an alias, that contains or links to the pulse (Gmail).

```text
Play Store reviews
  -> import (last 8-12 weeks)
  -> group into at most 5 themes
  -> one-page weekly note
  -> Google Docs (via MCP)
  -> Gmail draft (via MCP)
```

### Review sources

| Store | Status | Link |
| --- | --- | --- |
| Google Play | In scope | <https://play.google.com/store/apps/details?id=com.nextbillion.groww&hl=en_IN> (app ID: `com.nextbillion.groww`) |
| Apple App Store | Deferred | <https://apps.apple.com/in/app/groww-stocks-mutual-fund-ipo/id1404871703> |

## 4. What Must Be Built

1. **Review import:** Play Store reviews from roughly the last 8–12 weeks, with fields such as rating, title, text, and date (whatever the export provides).
2. **Theme grouping:** at most 5 themes. Examples: onboarding, KYC, payments, statements, withdrawals. Pick what fits the product.
3. **Weekly one-page note:** top 3 themes, 3 user quotes, and 3 action ideas.
4. **Email draft:** a draft containing the note, addressed to yourself or an alias.

## 5. Deliverables

### Weekly one-page pulse

| Section | Count | Requirement |
| --- | --- | --- |
| Top themes | 3 | What people are talking about most, drawn from the full set of up to 5 themes |
| Real user quotes | 3 | Verbatim snippets from reviews, with no invented wording |
| Action ideas | 3 | Concrete next steps grounded in the themes |

### Draft email

A Gmail draft to yourself, or an alias, containing the weekly note or a clear pointer to it.

## 6. Integrations: Google Docs and Gmail via MCP

Use **MCP (Model Context Protocol) servers** for both Google Docs and Gmail, for example to create or update the pulse document and to create the draft message.

- **MCP-first is the requirement.** Choose MCP servers or connectors that the environment provides for Docs and Gmail.
- **Do not integrate Google APIs directly.** A bespoke OAuth client plus REST client code must not be the primary integration path.
- **Why:** MCP servers expose tools the agent or app can call. This keeps Docs and Gmail consistent with the course tooling and avoids duplicating auth and HTTP plumbing.

## 7. Key Constraints

| Area | Constraint |
| --- | --- |
| Reviews | Use public review exports only. No scraping behind store logins and no automation that violates store terms of service. |
| Themes | Maximum 5 themes for clustering. The written pulse highlights the top 3. |
| Length | Keep the note scannable and ≤250 words where applicable. |
| Privacy | No PII in any artifact: no usernames, emails, device IDs, or other identifiable reviewer data. Quotes must be anonymous, stripped as needed. |

## 8. Acceptance Checklist

Derived from the requirements above.

- [x] Reviews imported from the Play Store
- [x] Reviews cover roughly the last 8–12 weeks (20 Sep to 11 Dec 2026)
- [ ] Only public review exports used
- [x] Reviews grouped into at most 5 themes
- [x] Note contains the top 3 themes, 3 quotes, and 3 action ideas
- [x] Every quote is verbatim and traceable to an imported review
- [x] Each action idea is grounded in a theme
- [x] Note fits on one page and is ≤250 words
- [x] No PII in the note, the email, or any other artifact
- [x] Note published to Google Docs through MCP
- [ ] Gmail draft created through MCP, containing or linking to the note

## 9. Notes on the Source Brief

- **Word limit:** the source text reads `=250 words`. This is interpreted as `≤250`, with the symbol most likely lost when the file was saved.
- **App Store deferred:** the source brief asks for both App Store and Play Store reviews, but links only to Google Play. This project covers Google Play only for now, and App Store reviews may be added later. Confirm that a Play Store-only submission is acceptable.
