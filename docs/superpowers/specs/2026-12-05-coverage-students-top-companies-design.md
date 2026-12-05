# Fetching, LinkedIn descriptions, top companies, working students, generic quality titles

Status: approved approaches (2026-12-05), design for review.

## Why

The applicant wants every software QA job in Germany that fits their CV, and wants to see the ones at big
employers first. Today:
- the GitHub "hourly" fetch ran 6 times in 3 days (GitHub drops scheduled runs under load; every run that started
  succeeded), and its results reach the dashboard only when `Play.bat` starts;
- 161 of 261 LinkedIn jobs have no description (20 description fetches per run), so generic titles are judged blind;
- recruiters (Jobgether, Instaffo, Hays ...) fill the top of the list; big direct employers do not stand out;
- the 77 Werkstudent jobs are hidden: the AI ranks them "no" and the score takes -30;
- a generic "Quality Engineer (m/w/d)" with no description is kept, although factory / hardware quality jobs are
  not wanted.

## Goals

1. Fetching: GitHub run every 2 hours; the open dashboard fetches every hour and pulls the cloud results first.
2. LinkedIn: more descriptions per run without hammering LinkedIn when it says 429.
3. Top companies: a badge, a "Top companies" filter and a score bonus, from an editable list plus a one-time AI
   size rating per company name.
4. Working students: Werkstudent jobs in their own dashboard view, counted as QA, no student penalty.
5. Generic quality titles: kept only with clear software evidence.
6. Slimmer project: remove the five sources that never added a job.

## Non-goals

- Polling big employers' own career sites (Workday, SuccessFactors): a later project.
- Setting up cron-job.org: the user does it (it needs their GitHub token; the token never goes into chat, the repo
  or config). README gets the steps.
- Deleting the `data` branch, the cloud sync or WorkyAI.
- Internships (Praktikum), thesis, PhD and trainee jobs: they stay as today (student penalty, AI "no").

## Anti-goals

- Hardware testers and factory / lab quality jobs must not come back in through any of these changes.
- No new Claude cost per job: the company rating is per company name and cached forever.

## Approaches considered

- Top companies: (a) curated list only, (b) AI rating only, (c) both. The user chose both. For the AI part,
  re-ranking every job with a size field (1,781 jobs) was dropped for a per-company-name pass (about 1,000 names,
  50 per Haiku call, cached).
- Automatic fetching: delete the cloud run / Windows scheduled task / keep the cloud run. The user chose to keep
  the cloud run (2-hourly) and let the open dashboard fetch hourly.
- Working students: a separate seniority value plus a dashboard view (chosen) instead of a filter preset, so the
  main list stays clean without the user remembering a filter.

## Design

### 1. Fetching

- `.github/workflows/fetch-jobs.yml`: cron `17 */2 * * *`; header comment says every 2 hours, that GitHub may skip
  scheduled runs, and that an outside timer can press "Run workflow" instead (README section).
- `config.yaml`: `dashboard.auto_run_hours: 1`.
- Every dashboard run (auto or the Run button) first merges the cloud snapshot (`pipeline.sync_from` with
  `sync.url`), then runs. A failed download is logged in the run log and never stops the run. Merged fetch times
  make the local run skip sources the cloud fetched recently (existing rest periods).
- The new schedule reaches GitHub only when the branch is merged into `main` and pushed: ask the user first.

### 2. LinkedIn descriptions

- `sources.linkedin.max_details_per_run: 60` (was 20).
- A 429 on a description request stops description fetching for the rest of that run (`details_left = 0`), logs
  once, and keeps the job. Search-page 429 handling stays as is.

### 3. Top companies

- `companies/top.yaml`: `top:` names (DAX 40, MDAX / TecDAX tech and IT, big tech with German offices, large
  German banks and insurers, well-known German tech scale-ups) and `not_top:` names (overrides for AI mistakes).
  Names match the normalized company name (`core.norm_company`) as whole words: "SAP" matches "SAP SE" and
  "SAP Deutschland SE & Co. KG", not "Sapient".
- AI rating: table `company_size(company_key TEXT PRIMARY KEY, size TEXT, at TEXT)`, size one of `large`
  (about 1,000+ employees or a well-known large brand), `mid`, `small`, `agency` (recruiter, staffing firm, job
  board, e.g. Jobgether, Instaffo, Hays), `unknown`. Claude (`ranking.model`, the same `claude -p` call as the job
  ranking) rates names not yet in the table, 50 per call, after the job ranking in `rank_pending` / the `Ranker`
  thread and in `main.py rank`. Only the company name goes to Claude.
- A job is a top company when its company is on `top:`, or rated `large` and not on `not_top:`. `agency` is never
  top.
- Jobs get a `top_company` column (0/1). Scoring adds `scoring.top_company: 10` (shown in the score breakdown as
  "top company"). Enrichment sets it from the list; after an AI rating pass, jobs of newly rated companies are
  rescored; `rescore_all` uses both.
- The cloud run has no Claude login, so it never rates companies and its scores lack the AI part. After a sync
  that added or updated jobs (dashboard run, `main.py sync`), the merged jobs are rescored locally so
  `top_company` and the score use the local list and ratings.
- Dashboard: a "Top company" badge on the card and a "Top companies only" filter (saved with the other filters,
  counted in the filter badge).

### 4. Working students

- `scoring.detect_seniority`: `werkstudent`, `working student`, `studentische Hilfskraft` / `Mitarbeit` give
  `working_student` (checked before the generic student rule). No student penalty for it.
- AI ranking prompt: a Werkstudent QA job is judged like any other QA job; internships, thesis, PhD and trainee
  jobs stay "no".
- Jobs already rated: when a rescore turns a job into `working_student`, its AI fields are cleared once so the next
  ranking pass rates it again.
- Dashboard: sidebar item "Working student" (after "Jobs"). `/api/jobs` takes `students=1` (only
  `working_student`); without it, `working_student` jobs are left out. Same cards, filters and AI hide as the Jobs
  view. The seniority filter gets no new option.
- Digest and Notion follow the main list: no working-student jobs (builder's call, easy to change).

### 5. Generic quality titles

- `software_qa_verdict`: a title whose only QA word is "quality" in a generic form (Quality Engineer / Manager /
  Specialist / Lead / Engineering, Qualitätsingenieur ...), with no test, QA, SDET, QE, software or AI-evaluation
  word, needs software evidence in the description: at least 2 software words and more software than hardware
  words. No description: dropped ("Generic quality title without software evidence"). "Quality Assurance
  Engineer", "QA Engineer", "Software Quality Engineer", "Quality Engineer – Test Automation" are not generic.
- Existing jobs: `rescore_all` already closes jobs no longer judged QA (never ones the user acted on).

### 6. Dead sources

Remove Remotive, Himalayas (`sources/apis.py`), Recruitee, Workable, Breezy (`sources/ats.py`,
`companies/recruitee.yaml`, `workable.yaml`, `breezy.yaml`), their registry entries, config blocks, dashboard
settings entries, tests and README / CLAUDE.md lines. Stored jobs from them stay.

## Tests (offline)

- Workflow cron string; dashboard run calls the sync first and survives a failing download.
- LinkedIn: a 429 on a description stops further description requests in that run; the job is kept.
- Top companies: list matching (SAP SE yes, Sapient no), `not_top` beats AI `large`, `agency` never top, score
  bonus and breakdown line, company pass sends only names and caches them (fake Claude), `/api/jobs` top filter.
- Working students: seniority detection, no penalty, AI fields cleared once on reclassification, `/api/jobs`
  with and without `students=1`.
- Generic quality: Quality Engineer with factory text dropped, with no text dropped, with web text kept; QA /
  Software Quality / Test Automation titles still kept.
- Removed sources no longer registered; config loads.

## Left to the builder

The exact top-company names (about 150, editable later), badge styling, and the wording of log lines.
