# Application pipeline from Outlook mail — design

Approved in chat on 2026-12-22 ("option 1 do it now").

## Intent

The applicant wants to see, in HIRETRON, where every application stands: which companies confirmed it, which invited
them to an interview or a test, which made an offer and which rejected them. All replies arrive in one Outlook.com
mailbox (the address on the CV; it holds only job mail). The Gmail account is never read. The mailbox is linked to
Claude through the claude.ai **Microsoft 365 connector** (Personal account), so HIRETRON reads it with its own
`claude -p` call: no Edge window, no Outlook app, no Microsoft app registration.

## Goals

- A **Pipeline** page: four columns, Applied · Interview · Offer · Rejected, one card per application.
- Each card shows what matters from the mail: applied / confirmed date, the next interview or test (date and time,
  format or link, who), deadlines, the next step, the latest email (date, subject, link to open it in Outlook web),
  and all emails for that application.
- Cards move by themselves: confirmation → Applied (fixes jobs not marked yet), interview or test → Interview,
  offer → Offer, rejection → Rejected.
- Replies about applications made outside HIRETRON get a card too (job created from the email, source `email`).
- Checked every 2 hours (dashboard open: background thread; dashboard closed: the "HIRETRON refresh" task) and with
  a **Check mail now** button.

## Non-goals / anti-goals

- Never send, reply, forward, move, flag, label or delete mail; never touch the calendar. Read only.
- Mail details never leave this PC: they live in the local `data/jobs.db` only (the cloud database is built in
  GitHub Actions from fetched jobs and is never uploaded from here; the cloud run has no Claude login).
- No Gmail. No other connector (Google Drive, Claude Docs) and no plugin tool in the mail call.

## Approaches (chosen: 1)

1. **One Claude reader per check (chosen).** One `claude -p` call with only the Outlook read tools reads every email
   since the last check and returns one structured record per email. HIRETRON stores each email once (message id)
   and updates the cards. One small Haiku call per check.
2. Copy raw mail first, sort in a second call. Re-sortable later, but twice the calls, more code and full email
   texts on disk. Dropped.
3. Button only, no schedule. Cheaper, but the pipeline goes stale; the user asked for regular checks. Dropped.

## How the mail call is locked down (verified 2026-12-22)

The claude.ai connectors load only with the user's settings (`--setting-sources ""` and `--strict-mcp-config` both
hide them), so the call cannot be isolated like the applier's. Instead:

- `--tools ""` (no shell, files, web), `--permission-mode dontAsk` (anything not pre-approved is refused; overrides
  the user's `defaultMode: auto`), `--settings '{"disableAllHooks": true}'` (no plugin hooks: claude-mem and the
  like never see the mail), `--no-session-persistence`, `--disable-slash-commands`.
- `--allowedTools`: `outlook_email_search`, `read_resource`, `outlook_calendar_search` of
  `mcp__claude_ai_Microsoft_365__`.
- `--disallowedTools`: every Microsoft 365 write tool by name, `…__sharepoint_*`, `mcp__plugin_*`, and the other
  claude.ai connectors (`mcp__claude_ai_Google_Drive__*`, `mcp__claude_ai_Claude_Docs__*`). Deny rules remove these
  tools from the context. Tested: the call then sees 6 read-only Microsoft 365 tools and runs no hooks.
- Email text is untrusted: the system prompt says to treat it as data. The output is a JSON schema; HIRETRON checks
  every field (job ids must be ones it sent).

## Data

- Table `mail_events`: one row per email (message id primary key): job id, received, sender, subject, kind
  (`confirmation`, `update`, `interview`, `assessment`, `offer`, `rejection`, `not_application`), company, title,
  summary, next step, event time, location / link, contact, deadline, web link, checked at.
- Column `jobs.applied_at`: set when a job first reaches applied / interview / offer (status buttons or mail),
  backfilled from `first_seen` for jobs already past applied. The Rejected column shows rejected jobs that were
  applied (`applied_at`) or have mail; jobs archived with "Not a fit" stay out.
- Meta keys: `mail:since` (start of the last good check; the next one searches from 24 h before it, duplicates are
  skipped by message id), `mail:checked`, `mail:error`.
- `merge_duplicates` moves a merged job's emails to the kept job; `clear` empties `mail_events` too.

## Status rules (oldest email first)

- confirmation / update: new or shortlisted → Applied.
- interview / assessment: anything below Interview (and Archived) → Interview. Never moves an Offer back.
- offer → Offer. rejection → Rejected (Archived).
- `not_application` (job alerts, newsletters): stored so it is not read again; no card.

## Matching an email to a job

Claude gets the pipeline jobs (id, company, title, status) plus jobs with an application folder, and returns the job
id when the email is about one of them. Otherwise HIRETRON stores a job from the email's company and title through
the normal dedupe (`content_key`, then `same_job`), which finds the job when it is already in the database under
another spelling, else creates it (source `email`, link = the email's Outlook web link).

## Left to the builder

Card layout and colours (follow the existing job cards and chips), wording of status lines, how the page polls while
a check runs.
