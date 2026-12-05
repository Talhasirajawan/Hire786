# Manual apply: generate an application from a pasted job link

Status: approved in chat (2026-12-06), short design.

## Why

The user finds jobs outside HIRETRON's sources (a company site, a friend's link, LinkedIn while browsing) and wants
the same one-button application for them: paste the link, get a tailored CV + cover letter and the form filled up to
Submit, without first waiting for a fetch to pick the job up.

## Goals

- A "Manual apply" page of its own (sidebar item after Working student; the user preferred a dashboard feature to a
  box on the Jobs page): the job link, the Sonnet / Opus choice, an Apply button, and below it every job added or
  applied to by link.
- The link is enough in most cases: title, company, location and the ad are read from the page in the HIRETRON
  browser. The dashboard asks only for what the page does not give: the ad text (login wall, blocked or nearly empty
  page, expired page) and / or the title and company (no job data on the page).
- The job lands in the job list (source "Manual", status Shortlisted) so statuses, notes and the application folder
  work like for any other job; a link already in the list reuses that job.
- Then the normal Generate application flow runs (`main.py apply --auto` in the background) and its progress shows on
  the job's card in the page's list.

## Non-goals

- No new CLI command (the flow is `main.py apply <id> --auto` once the job exists).
- No change to the flow itself, the CV rules or the form filling.

## Anti-goals

- Never submits anything (unchanged flow: stops before Submit).
- A manual job must not be closed by `rescore_all` because its title is not software QA: it is created Shortlisted
  ("interested"), which rescoring never closes.

## Approaches considered

- Ask for the ad text up front (always show the text box) vs. read the page first and ask only when needed. The user
  chose: ask only when needed.
- Title / company from the page's schema.org `JobPosting` JSON-LD (most job boards and ATS career pages embed it)
  vs. asking Claude to extract them. JSON-LD is free and exact; when a page has none, the user types the two fields
  (prefilled with the page title).

## Design

- `jobhunter/applier/manual.py` (pure): `job_from_page(page, given)` -> title, company, location, posted,
  description, `need` (list of "description" / "title" / "company") and `reason`. Ad text: what the user pasted,
  else the JobPosting description, else the page text; it needs at least 300 characters and must not be an expired
  page (`flow.job_gone`).
- `HiretronBrowser.read_page()` also returns `ld`: the page's `application/ld+json` script texts.
- `POST /api/job/manual {url, model, lang?, title?, company?, description?}`: http(s) links only. A known link
  (url key or alias) is reopened, shortlisted, gets "manual" added to its sources and is started. Otherwise the page is read in the HIRETRON browser (skipped
  when the user gave all three fields); missing parts -> `{"need": [...], "reason", "title", "company"}` (nothing is
  saved); complete -> the job is saved (source "manual", status "interested", scored like any job) and
  `_start_application` runs.
- `GET /api/manual-jobs`: every job with "manual" in its sources (added by link, or a known job applied to by link),
  newest first, at most 200.
- Dashboard: the `v-manual` view (nav `data-view="manual"`) with the box, the extra fields shown only after a `need`
  answer, and the list from `/api/manual-jobs` as normal job cards (same progress, Ready and Stop handling).
  `syncAiAppCardUI` / `renderReadySlot` update every card of a job, so a job shown both here and in the Jobs list
  stays in step.
