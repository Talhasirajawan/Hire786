# AI Job Ranking Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (native execution, chosen by the user for the applier parts). Steps use checkbox (`- [ ]`) syntax.

**Goal:** Claude Haiku ranks every open new job once (software QA yes/no/unclear, German none/nice/required, fit 0–100, one-line reason). The dashboard sorts by it by default and hides jobs that are not QA.

**Architecture:**
- New module `jobhunter/ranking.py` holds:
  - the prompt, schema, request and parsing,
  - the batch loop over the DB,
  - a background `Ranker` thread.
- It reuses `jobhunter.applier.claude.run` for the isolated `claude -p` call.
- `web.py` wires the `Ranker` to `/api/rank` and starts it after each fetch run.
- `main.py rank` is the CLI.

**Tech Stack:** Python stdlib + sqlite3, existing Claude CLI wrapper, plain JS dashboard.

**Spec:** `docs/superpowers/specs/2026-12-02-ai-ranking-design.md`

## Global Constraints
- Model `haiku`, effort `low`, batch size 25, first 1,500 characters of each description. All are config keys under `ranking:`.
- No contact details go to Claude: the applicant summary is built from `profile.facts` without `claude.NOT_SENT` keys.
- The new DB columns are `ai_qa`, `ai_german`, `ai_fit`, `ai_reason` and `ai_at`. They are not in `FETCH_COLUMNS`, so the cloud sync never overwrites them.
- Ranking never runs in the GitHub workflow. Only the dashboard (after a run, or the button) and `main.py rank` start it.
- Offline tests only (a fake `claude_run`). Run `.venv\Scripts\python -m unittest discover -s tests -t .`

## Review Focus
1. **Claude omits or invents ids.** Omitted ids stay unranked and are tried at most once per run; unknown ids are ignored.
2. **Usage limit hit mid-backlog.** Batches already saved are kept, the run stops and the message is shown.
3. **A fetch finishes while ranking runs.** No second ranker starts; the next run picks up what is left.
4. **Old saved dashboard filters (`sort: newest`).** Switch to AI rank once.
5. **Dry runs and cancelled runs.** No auto ranking.

---

### Task 1: ranking core (prompt, request, parse)
**Files:** Create `jobhunter/ranking.py`, `tests/test_ranking.py`

**Produces:**
- `RANK_SCHEMA`
- `system_prompt() -> str`
- `applicant(facts) -> dict`
- `request_text(rows, applicant, desc_chars) -> str`
- `parse(content, ids) -> list[dict]`, where each dict is `{id, qa, german, fit, reason}`
- `settings(cfg) -> dict`

- [ ] **Test** `test_request_has_jobs_and_no_contact_details`: request JSON has job ids, titles and a description cut to `desc_chars`; the applicant has no email, phone or LinkedIn.
- [ ] **Test** `test_parse_keeps_valid_known_ids`: unknown id dropped, bad enum dropped, fit clamped to 0..100, reason cut to 160 characters.
- [ ] Run to see them fail, implement, run to see them pass.

### Task 2: DB columns and batch loop
**Files:** Modify `jobhunter/db.py` (MIGRATIONS); `jobhunter/ranking.py`; `tests/test_ranking.py`

**Produces:**
- `pending(db, n, everything_before=None, skip=()) -> rows`
- `save(db, results, ts)`
- `rank_pending(db, cfg, applicant, *, claude_run, log, stop, limit=None, everything=False) -> {"ranked", "tried", "error"}`

- [ ] **Test** `test_rank_pending_ranks_newest_first_in_batches`: 3 jobs, batch size 2 → 2 calls, all saved, newest job in the first batch. Closed and applied jobs are not sent.
- [ ] **Test** `test_missing_ids_tried_once_per_run`: the fake answers without one id → the loop ends, and that job is still unranked.
- [ ] **Test** `test_claude_error_stops_and_keeps_saved_batches`: second call raises `ClaudeError("usage limit")` → first batch saved, error returned.
- [ ] **Test** `test_everything_reranks`.

### Task 3: dashboard query and API
**Files:** Modify `jobhunter/web.py`; `tests/test_web.py`

**Produces:**
- `SORTS["ai"]`
- `query_jobs` parameter `ai_hide_nonqa=1`
- `_job_dict` gains the `ai_*` fields
- `Ranker` wired to `GET /api/rank`, `POST /api/rank` and `POST /api/rank/stop`
- `Runner.after_run` starts ranking after a finished, non-dry, not-cancelled run when `ranking.enabled` and `auto_after_run` are set

- [ ] **Test** `test_ai_sort_and_hide`: rows with ai values → order is QA+none, QA+nice, QA+required, unranked; `qa=no` is hidden with `ai_hide_nonqa=1`.
- [ ] **Test** `test_rank_api_start_status`: POST starts with a fake claude, GET shows `ranked` and `pending` 0 when done.
- [ ] **Test** `test_ranking_starts_after_run`: a fake-source run → ranking ran.

### Task 4: dashboard UI, CLI, config, docs
**Files:** `jobhunter/static/index.html`, `app.js`, `style.css`; `main.py` (`rank`); `config.yaml`; `README.md`; `CLAUDE.md`; `tests/test_main.py`

- [ ] **Test** `test_rank_command` (fake claude via monkeypatch): ranks pending jobs and prints a summary.
- [ ] **UI:**
  - "AI rank" sort option, made the default once for old saved filters,
  - "Hide non-QA (AI)" checkbox, on by default,
  - AI badge with the reason as a tooltip,
  - "Rank with AI (N)" button with progress; the list reloads when done.
- [ ] Full suite green, restart the dashboard, commit, push.
