# Coverage, working students, top companies Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stricter generic quality titles, a working-student view, top-company badge / filter / bonus (list + AI
rating), 2-hourly cloud run with hourly dashboard fetch that pulls the cloud first, more LinkedIn descriptions, and
the five dead sources removed.

**Architecture:** Pure rules stay in `scoring.py` (verdict, seniority, score parts); a new `top_companies.py` holds
the list matching; company sizes live in a `company_size` table and reach scoring through
`enrich(job, cfg, sizes)`. The AI company pass sits next to the job ranking in `ranking.py`. The dashboard reuses
the Jobs view for working students with a `students=1` API flag.

**Tech Stack:** Python 3.13 stdlib + sqlite3, PyYAML, requests; plain JS dashboard; `claude -p` via
`jobhunter/applier/claude.py`.

**Spec:** `docs/superpowers/specs/2026-12-05-coverage-students-top-companies-design.md`

## Global Constraints

- Tests offline: `.venv\Scripts\python -m unittest discover -s tests -t .` must stay green after every task.
- Only company names go to Claude for the size rating; no job text, no personal data.
- One source failing never stops a run; a failed cloud download never stops a dashboard run.
- `rescore_all` never closes jobs the user acted on (status other than "new" or notes) — unchanged.
- Hardware testers and factory / lab quality jobs must not come back in.
- Line length ≤ 120 in files touched; README / CLAUDE.md updated in the task that changes the behaviour.
- Commit per task, message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; never push.

## Review Focus

1. A company name with legal suffixes and punctuation ("SAP Deutschland SE & Co. KG", "Zalando SE") must match its
   list entry; a longer word that only starts the same ("Sapient") must not — test in Task 3.
2. A cloud sync after a company rating must not wipe the bonus: merged jobs are rescored — test in Task 5.
3. A Werkstudent job ranked "no" by the old prompt must get ranked again once, not on every rescore — test in
   Task 2.
4. Claude answering with unknown sizes, extra names or missing names: only valid answers for asked names are
   stored; unanswered names are retried next pass, not looped forever in one pass — test in Task 4.
5. LinkedIn 429 on descriptions must not also stop the search loop or drop the job — test in Task 6.

---

### Task 1: Generic quality titles need software evidence

**Files:**
- Modify: `jobhunter/scoring.py` (`software_qa_verdict`, new `GENERIC_QUALITY_TITLE`)
- Test: `tests/test_core.py`

**Interfaces:** Produces `software_qa_verdict(title, description="") -> (bool, str)` (unchanged signature).

- [ ] **Step 1: Write the failing test** `test_generic_quality_titles_need_software_evidence`:

```python
v = lambda t, d="": scoring.software_qa_verdict(t, d)[0]
web = "You test our web app with Cypress and Playwright in a Scrum team, CI/CD with GitLab."
factory = "IATF 16949, FMEA und 8D-Reports in der Fertigung, Lieferantenaudits"
for t in ["Quality Engineer (m/w/d)", "Quality Manager", "Quality Specialist", "Project Quality Engineer (m/w/d)",
          "Team Lead – Quality Engineering", "Qualitätsingenieur (m/w/d)"]:
    self.assertFalse(v(t), t)                 # no description: dropped
    self.assertFalse(v(t, factory), t)
    self.assertTrue(v(t, web), t)
for t in ["Quality Assurance Engineer (m/w/d)", "QA Engineer", "Software Quality Engineer", "QE Engineer",
          "Quality Engineer – Test Automation", "Quality & Evaluation Engineer AI & Agent (m/w/d)",
          "Test Engineer (m/w/d)"]:
    self.assertTrue(v(t), t)                  # not generic: kept without description
```

- [ ] **Step 2: Run** `.venv\Scripts\python -m unittest tests.test_core -k generic_quality` — Expected: FAIL on
  "Quality Engineer (m/w/d)".
- [ ] **Step 3: Implement.** `GENERIC_QUALITY_TITLE = re.compile(r'quality[- ]?(?:engineer|manager|specialist|lead|engineering|expert|consultant)|qualitätsingenieur|qualitätsmanag', I)`.
  In `software_qa_verdict`, after the STRONG_QA_TITLE / "qa…test" keep and before the description counts: if the
  title matches GENERIC_QUALITY_TITLE or FACTORY_QUALITY_TITLE, keep only when `software >= 2 and software >
  hardware`, else `False, "Generic quality title without software evidence"`. "Quality Assurance" titles do not
  match (they stay on the old path). Existing test `Quality Engineer (m/w/d)` with web text still passes.
- [ ] **Step 4: Run** the new test and `tests.test_core` — Expected: PASS.
- [ ] **Step 5: Commit** `scoring.py`, `tests/test_core.py`: "Filter: generic quality titles (Quality Engineer /
  Manager ...) need software evidence in the ad".

### Task 2: Working students (backend + dashboard view)

**Files:**
- Modify: `jobhunter/scoring.py` (`detect_seniority`, `explain`), `jobhunter/pipeline.py` (`rescore_all`),
  `jobhunter/ranking.py` (prompt), `jobhunter/db.py` (`new_since`, `unpushed`, new `clear_ai`),
  `jobhunter/web.py` (`query_jobs`, counts if they share the WHERE), `jobhunter/static/index.html`,
  `jobhunter/static/app.js`, `README.md`, `CLAUDE.md`
- Test: `tests/test_core.py`, `tests/test_web.py`

**Interfaces:** Produces seniority value `"working_student"`; `DB.clear_ai(row_id)`; meta key
`working_students_reranked`; API param `students` ("1" = only working students, else excluded).

- [ ] **Step 1: Write failing tests.**
  - `test_working_student_seniority`: `detect_seniority("Werkstudent QA Automation (m/w/d)") == "working_student"`,
    same for "Working Student Software Testing", "Studentische Hilfskraft Softwaretest"; "Praktikum QA" and
    "Masterarbeit Testautomatisierung" stay `"student"`; `explain` of an enriched Werkstudent job has no
    "student / intern role" part.
  - `test_rescore_reranks_old_working_student_verdicts_once` (test_core, temp DB): a stored job "Werkstudent
    Softwaretest" with `seniority='student'`, `ai_qa='no'`, `ai_at` set → `rescore_all` → seniority
    `working_student`, `ai_qa` and `ai_at` NULL; set `ai_qa='no'` again, `rescore_all` again → stays `'no'`.
  - `test_jobs_api_working_students_view` (test_web): one working-student job and one normal job;
    `/api/jobs` returns only the normal one, `/api/jobs?students=1` only the working-student one.
  - `test_digest_leaves_out_working_students` (test_core): `db.new_since` and `db.unpushed` skip the
    working-student job.
- [ ] **Step 2: Run** the four tests — Expected: FAIL.
- [ ] **Step 3: Implement.**
  - `WORKING_STUDENT = re.compile(r"werkstudent|working[- ]student|studentische\s+(?:hilfskraft|mitarbeit)", I)`
    checked first in `detect_seniority`. `explain` keeps the penalty only for `"student"`.
  - `rescore_all`: when meta `working_students_reranked` is unset, clear AI fields (`DB.clear_ai`) of jobs whose new
    seniority is `working_student` and `ai_qa='no'`, then set the meta key.
  - Ranking prompt "no" list: replace "working student (Werkstudent), intern / internship (Praktikum), thesis, PhD
    or trainee jobs" with "intern / internship (Praktikum), thesis, PhD or trainee jobs. A working-student
    (Werkstudent) job is judged like any other job."
  - `query_jobs`: `students == "1"` → `seniority='working_student'`, else `COALESCE(seniority,'')<>'working_student'`.
    `new_since` and `unpushed` add the same exclusion.
  - Dashboard: nav button `data-view="students"` labelled "Working student" after Jobs (graduation-cap icon). In
    `switchView`, "students" shows `v-jobs`, the filter panel and FAB like "jobs"; a `jobsLike(view)` helper replaces
    the `currentView === "jobs"` reload checks; `params()` adds `students: currentView === "students" ? "1" : "0"`;
    the jobs header says "Working student jobs" in that view.
  - README (dashboard section) and CLAUDE.md (scoring / web rows): one line each.
- [ ] **Step 4: Run** the four tests, then the full suite — Expected: PASS.
- [ ] **Step 5: Manual check:** `main.py rescore`, then `/api/jobs?students=1` count > 0 via the running dashboard
  or `query_jobs`.
- [ ] **Step 6: Commit:** "Working students: own seniority, no penalty, AI judges them like other jobs, own
  dashboard view; left out of the main list, digest and Notion".

### Task 3: Top-company list, column and score bonus

**Files:**
- Create: `jobhunter/top_companies.py`, `companies/top.yaml`
- Modify: `jobhunter/core.py` (`Job.top_company`), `jobhunter/db.py` (SCHEMA `company_size`, MIGRATIONS
  `top_company INTEGER DEFAULT 0`, `update_enrichment`, upsert insert, `company_sizes()`), `jobhunter/scoring.py`
  (`enrich(job, cfg, sizes=None)`, `explain`), `jobhunter/pipeline.py` (`Run` loads sizes once; `rescore_all`),
  `config.yaml` (`scoring.top_company: 10`), `README.md`, `CLAUDE.md`
- Test: `tests/test_core.py`

**Interfaces:**
- `top_companies.TOP_FILE = Path("companies/top.yaml")`; `load(path=TOP_FILE) -> {"top": [str], "not_top": [str]}`
  (cached by path + mtime; missing file = empty lists).
- `top_companies.key(company) -> str` = `core.norm_company(company)`.
- `top_companies.is_top(company, lists, size=None) -> bool`: not_top match → False; top match → True;
  `size == "large"` → True; else False. Match = list entry's `key()` found in the company's `key()` as whole words
  (`(?<!\w)entry(?!\w)`).
- `DB.company_sizes() -> dict[str, str]` (key → size); table `company_size(company_key TEXT PRIMARY KEY, size TEXT,
  at TEXT)`.
- `scoring.enrich(job, cfg, sizes=None)` sets `job.top_company`; `explain` adds `("top company",
  w.get("top_company", 10))`.

- [ ] **Step 1: Write failing tests** `test_top_company_matching_and_bonus`:
  `is_top("SAP Deutschland SE & Co. KG", {"top": ["SAP"], "not_top": []})` True; `is_top("Sapient GmbH", same)`
  False; `is_top("Acme GmbH", {"top": [], "not_top": []}, "large")` True; `is_top("Acme GmbH", {"top": [],
  "not_top": ["Acme"]}, "large")` False; `is_top("Hays AG", {"top": [], "not_top": []}, "agency")` False;
  enriched job at "Zalando SE" (with `top_companies.load` patched to `{"top": ["Zalando"], "not_top": []}`) has
  `top_company` True and score 10 higher than the same job at "Acme GmbH"; `explain` lists "top company";
  `load_companies(CFG)` with the real `companies/` dir contains no entry from top.yaml.
  `test_rescore_uses_company_sizes`: temp DB, job at "Acme GmbH", `company_size` row (`acme`, `large`) →
  `rescore_all` → `top_company` 1.
- [ ] **Step 2: Run** — Expected: FAIL (module missing).
- [ ] **Step 3: Implement** the interfaces above. `companies/top.yaml` gets about 150 names under `top:`
  (DAX 40; MDAX / TecDAX tech and IT; big tech with German offices; large German banks, insurers and their IT
  arms such as Finanz Informatik; Deutsche Bahn, Telekom, Lufthansa; German tech scale-ups such as Zalando,
  Delivery Hero, HelloFresh, N26, Trade Republic, Celonis, Personio, DeepL, GetYourGuide, Flix, Auto1, Scout24,
  CHECK24, idealo, Otto, Raisin, SumUp, Staffbase, Contentful, Commercetools; large IT service firms Accenture,
  Capgemini, Deloitte, IBM, CGI, msg systems, Materna) and `not_top: []`, with a header comment on matching.
- [ ] **Step 4: Run** the tests, then the full suite — Expected: PASS.
- [ ] **Step 5: Commit:** "Top companies: editable list (companies/top.yaml), top_company column, +10 score".

### Task 4: AI company size rating

**Files:**
- Modify: `jobhunter/ranking.py` (`COMPANY_SCHEMA`, `COMPANY_PROMPT`, `unrated_companies`, `rate_companies`,
  `Ranker._work`), `jobhunter/db.py` (`save_company_sizes`), `main.py` (`cmd_rank`), `README.md`
- Test: `tests/test_ranking.py`

**Interfaces:**
- `SIZES = ("large", "mid", "small", "agency", "unknown")`.
- `unrated_companies(db, n) -> list[str]`: distinct non-empty `company` of open jobs whose `top_companies.key` is
  not in `company_size`, one name per key, at most n.
- `rate_companies(db, cfg, *, claude_run=None, log=log.info, stop=lambda: False, batch=50) -> {"rated": int,
  "error": str}`: request JSON `{"companies": [names]}`, answer `{"companies": [{"name", "size"}]}`; stores only
  valid sizes for asked names (`DB.save_company_sizes([(key, size)], ts)`); names Claude skipped are left out of
  the next batch in this pass (like `failed` in `rank_pending`); a `ClaudeError` ends the pass.
- After `rate_companies` rated > 0: `rescore_all(db, cfg)` (Ranker and `cmd_rank`).

- [ ] **Step 1: Write failing tests** (fake `claude_run`):
  `test_rate_companies_sends_only_names_and_caches`: two jobs at "Zalando SE" and "Acme GmbH" (one with a long
  description) → fake returns large / small → request text contains no description text and no applicant data;
  `company_sizes()` has both keys; a second `rate_companies` makes no Claude call.
  `test_rate_companies_ignores_bad_answers`: fake returns `{"name": "Other", "size": "large"}` and
  `{"name": "Acme GmbH", "size": "huge"}` → nothing stored, pass ends (no endless loop), `rated == 0`.
- [ ] **Step 2: Run** `.venv\Scripts\python -m unittest tests.test_ranking -k companies` — Expected: FAIL.
- [ ] **Step 3: Implement.** `COMPANY_PROMPT`: rate each employer name as it is known in Germany: "large" about 1,000
  or more employees or a well-known large brand; "mid" 200–999; "small" under 200; "agency" recruiter, staffing
  firm, IT freelancer broker or job board (Jobgether, Instaffo, Hays, SThree, Michael Page); "unknown" when the name
  says too little. Same model / effort / timeout settings as the job ranking. `Ranker._work` runs it after
  `rank_pending` when that had no error, and the message reports both counts.
- [ ] **Step 4: Run** the tests and the full suite — Expected: PASS.
- [ ] **Step 5: Commit:** "Top companies: Claude rates each company name once (large / mid / small / agency)".

### Task 5: Fetching — 2-hourly cloud, hourly dashboard, sync first

**Files:**
- Modify: `.github/workflows/fetch-jobs.yml`, `config.yaml` (`dashboard.auto_run_hours: 1` + comment),
  `jobhunter/web.py` (`Runner._work`), `main.py` (`cmd_sync`), `README.md` (cloud section + cron-job.org steps),
  `CLAUDE.md`
- Test: `tests/test_web.py`, `tests/test_main.py`

**Interfaces:** Consumes `pipeline.sync_from(source, db, http, by_content) -> {"new", "updated", "runs"}` and
`rescore_all`.

- [ ] **Step 1: Write failing tests.**
  - `test_workflow_runs_every_two_hours`: the workflow file contains `cron: "17 */2 * * *"`.
  - `test_dashboard_run_merges_cloud_first` (test_web): Runner with `sync.url` set to a local snapshot path (made
    with `DB.snapshot`) holding one job, `sources` all disabled → after the run the local DB has that job, its
    `top_company` / score were rescored (company on a patched top list), the run log has a "cloud sync" line.
  - `test_dashboard_run_survives_failed_sync`: `sync.url` = missing path → run finishes without `error`, log says
    the sync was skipped.
  - `test_sync_command_rescored_merged_jobs` (test_main): `cmd_sync` with a snapshot → merged job has the bonus.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement.** In `Runner._work`, before `Run(...)` and not for `dry_run` / `backfill_only`: if
  `sync.url`, `sync_from(...)` inside try/except (log "cloud sync: N new, M updated" or "cloud sync skipped:
  <error>"); when new + updated > 0, `rescore_all(db, cfg)`. Same rescore in `cmd_sync`. Workflow cron
  `17 */2 * * *`, header comment: every 2 hours, GitHub may skip scheduled runs, an outside timer can call
  "Run workflow" (README). README: the cron-job.org steps given to the user (fine-grained token, Actions read and
  write on this repo only, POST to the dispatches URL, body `{"ref":"main"}`, expect 204; the token stays in
  cron-job.org).
- [ ] **Step 4: Run** the tests and the full suite — Expected: PASS.
- [ ] **Step 5: Commit:** "Fetching: cloud run every 2 hours, dashboard fetches hourly and merges the cloud first".

### Task 6: LinkedIn — 60 descriptions, stop on 429

**Files:** Modify `jobhunter/sources/scrapers.py` (`LinkedIn.details` / `keep`), `config.yaml`
(`max_details_per_run: 60`). Test: `tests/test_core.py`.

**Interfaces:** `details(job, job_id, http)` returns `"limited"` on HTTP 429; `keep` then sets
`state["details_left"] = 0` and logs once.

- [ ] **Step 1: Write failing test** `test_linkedin_stops_descriptions_after_429`: fake http whose detail GET returns
  429 → `keep` called for two relevant jobs makes exactly one detail request, both return True, `details_left == 0`.
- [ ] **Step 2: Run** — Expected: FAIL (two requests).
- [ ] **Step 3: Implement** as in Interfaces; config value 60 with comment "stops at the first 429".
- [ ] **Step 4: Run** the test and the full suite — Expected: PASS.
- [ ] **Step 5: Commit:** "LinkedIn: 60 descriptions per run, stop fetching them at the first 429".

### Task 7: Top-company badge and filter in the dashboard

**Files:** Modify `jobhunter/web.py` (`query_jobs` `top`, `_job_dict` `top_company`), `jobhunter/static/index.html`
(checkbox `f-top` "Top companies only" next to the visa filter), `jobhunter/static/app.js` (`FIDS` + `FDEF` +
`params` `top`, card badge "Top company"), `jobhunter/static/style.css` (badge). Test: `tests/test_web.py`.

- [ ] **Step 1: Write failing test** `test_jobs_api_top_filter`: two jobs, one `top_company=1` → `/api/jobs?top=1`
  returns only it and its dict has `top_company: true`.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement**; the filter counts in the filter badge like the others.
- [ ] **Step 4: Run** the test and the full suite — Expected: PASS. Open the dashboard (`main.py serve
  --no-browser`, then `/api/jobs?top=1`) to confirm it serves.
- [ ] **Step 5: Commit:** "Dashboard: Top company badge and filter".

### Task 8: Remove dead sources

**Files:** Modify `jobhunter/sources/apis.py` (Remotive, Himalayas), `jobhunter/sources/ats.py` (Recruitee,
Workable, Breezy parsers / platform entries / `check_slugs`), `jobhunter/sources/__init__.py`, `config.yaml`,
`jobhunter/static/app.js` (source labels), `jobhunter/static/index.html` (platform options, Himalayas mention),
`README.md`, `CLAUDE.md`, `tests/test_core.py`; delete `companies/recruitee.yaml`, `companies/workable.yaml`
(and `breezy.yaml` if present).

- [ ] **Step 1: Write failing test** `test_dead_sources_are_gone`: none of `remotive`, `himalayas`, `ats_recruitee`,
  `ats_workable`, `ats_breezy` in `SOURCES`; config has no block for them.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Remove** the code, config, UI entries, docs lines and their tests (parser tests for those sources).
- [ ] **Step 4: Run** the full suite — Expected: PASS; `grep -ri "remotive\|himalayas\|recruitee\|workable\|breezy"`
  finds only `docs/` and old digests.
- [ ] **Step 5: Commit:** "Remove Remotive, Himalayas, Recruitee, Workable and Breezy (never added a job)".

### After the tasks

- `main.py rescore`, then `main.py rank` (rates companies, re-ranks the Werkstudent jobs) — tell the user the
  counts. Ask before merging Adistra into `main` / pushing.
