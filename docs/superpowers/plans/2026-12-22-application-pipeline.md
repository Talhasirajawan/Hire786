# Application pipeline from Outlook mail — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Pipeline page whose cards move by themselves from the user's Outlook mail, read by a locked-down `claude -p` call.

**Architecture:** `jobhunter/mailwatch.py` (request, schema, parse, apply to the DB, `check`, `MailWatcher` thread) on top of `applier/claude.run` with a new connectors mode; `db.py` gets `mail_events` + `jobs.applied_at`; `web.py` serves `/api/pipeline` and `/api/mail[/check]`; `main.py mail` and the refresh task run checks; the dashboard gets a Pipeline view.

**Tech Stack:** Python 3.13 stdlib + sqlite3, Claude Code CLI (`claude -p`), plain JS/CSS dashboard.

**Spec:** docs/superpowers/specs/2026-12-22-application-pipeline-design.md

## Global Constraints

- Read only: the mail call's allowed tools are exactly `outlook_email_search`, `read_resource`, `outlook_calendar_search` (prefix `mcp__claude_ai_Microsoft_365__`); every write tool is denied by name.
- Flags for the mail call: `--tools ""`, `--permission-mode dontAsk`, `--settings {"disableAllHooks": true}`, no `--strict-mcp-config`, no `--setting-sources`.
- Mail data only in the local DB; nothing in config.yaml or the repo carries mail content.
- Tests offline: Claude is always a fake.

## Review Focus

- An email whose job id Claude invents (not in the request) must not touch any job.
- A failed check (Claude error or `error` in the answer) must not advance `mail:since`.
- The same email read twice (24 h overlap) must not be stored or applied twice.
- An Offer must never move back to Interview; "Not a fit" jobs must not show in the Rejected column.
- Merging two stored jobs must keep the merged job's emails.

---

### Task 1: database

**Files:** Modify `jobhunter/db.py`; Test `tests/test_mailwatch.py`

**Produces:** table `mail_events`; column `jobs.applied_at`; `DB.set_status` stamps `applied_at`; `DB.add_email_job(company, title, url, message_id, ts) -> int`; `DB.save_mail_event(row: dict) -> bool` (False when the message id is known); `DB.pipeline_rows() -> list[Row]`; `DB.mail_events_by_job() -> dict[int, list[dict]]`; `_absorb` / `clear` cover `mail_events`.

- [ ] Tests: `set_status` to applied stamps `applied_at` once; backfill for existing applied jobs; `save_mail_event` twice → second False; `pipeline_rows` includes applied/interview/offer, rejected-with-`applied_at`, excludes rejected-without; `merge_duplicates` moves events to the kept job; `add_email_job` finds an existing job by content key, else creates source `email`.
- [ ] Implement, run `tests/test_mailwatch.py`, commit.

### Task 2: connectors mode for the Claude call

**Files:** Modify `jobhunter/applier/claude.py`; Test `tests/test_mailwatch.py`

**Produces:** `command(..., connectors=False, disallowed_tools=None)` and `run(..., connectors=False, disallowed_tools=None)`.

- [ ] Test: connectors mode has `--permission-mode dontAsk`, `--settings` with disableAllHooks, `--disallowedTools`, no `--strict-mcp-config`, no `--setting-sources`; the default command is unchanged.
- [ ] Implement, run, commit.

### Task 3: mailwatch

**Files:** Create `jobhunter/mailwatch.py`; Test `tests/test_mailwatch.py`

**Consumes:** Task 1 + 2. **Produces:** `settings(cfg)`, `READ_TOOLS`, `DENIED_TOOLS`, `MAIL_SCHEMA`, `request_text(db, since, now) -> str`, `parse(content, job_ids) -> list[dict]`, `apply(db, emails, ts) -> dict`, `check(db, cfg, *, claude_run=None, now=None, log=...) -> dict(emails, moved, created, error)`, `MailWatcher(load_cfg, claude_run=None, db_factory=None)` with `start()`, `status()`, `run()` loop.

- [ ] Tests: request lists pipeline jobs without ads; parse drops unknown kinds / invented job ids (→ 0) and trims; apply: confirmation moves new → applied, interview → interview, offer stays offer on a later interview mail, rejection → rejected, unknown company creates an `email` job, emails applied oldest first; check: passes READ/DENIED tools + connectors, advances `mail:since` only on success, stores `mail:error` on failure, 24 h overlap re-read stores nothing new.
- [ ] Implement, run, commit.

### Task 4: dashboard API + thread, CLI

**Files:** Modify `jobhunter/web.py`, `main.py`, `config.yaml`; Test `tests/test_web.py`, `tests/test_main.py`

- [ ] Tests: `GET /api/pipeline` groups cards in four columns with their emails and next event; `POST /api/mail/check` runs the fake and returns started; `GET /api/mail` status; `main.py mail` prints the result; refresh runs the mail check.
- [ ] Implement (`make_server(..., mail_claude_run=None)`, `srv.mail`, thread started with `auto_run`), run, commit.

### Task 5: Pipeline view + docs

**Files:** Modify `jobhunter/static/index.html`, `app.js`, `style.css`, `README.md`, `CLAUDE.md`

- [ ] Nav item + `v-pipeline`: header with Check mail now and mail status; four columns; cards with next event, deadline, next step, latest email + Open email, all emails, status buttons.
- [ ] Check in Edge (screenshot), full suite, commit.
