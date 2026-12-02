# Claude Applier Part 3 (one button) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Native execution (user's choice).

**Goal:** Generate application does everything: full ad → CV + letter → form (or email) filled with attachments →
"ready to submit" → Applied when the thank-you page appears.

**Spec:** `docs/superpowers/specs/2026-12-02-claude-applier-part3-one-button-design.md` (+ parts 1 and 2).

## Global Constraints

- Never submit / send; never tick consent; never send sensitive answers or contact details to Claude; no bot-detection
  evasion. Job-board filling only with `applier.fill_job_boards: true` (default false; this user's config: true).
- Output: `applier.output_dir` (default `Applications`, project root, git-ignored);
  `<Company>/<Job title> <YYYY-MM-DD>/<First>_<Last>_CV.pdf`, `..._Cover_Letter.pdf`, `job_ad.txt`,
  `form_answers.txt`, `content.json`. Index stays `data/applications/index.json` (job id → absolute folder).
- Progress lines printed by `main.py apply --auto`: `STAGE: <text>`; final `READY: <json report>`; `APPLIED` when
  the thank-you page is seen. Watch time 30 minutes.

## Tasks

1. **Folders, file names, auto-fix** (`run.py`, `validate.py`): `run.output_root(cfg, project_root)`,
   `run.folder_name` → `(<company>, "<title> <date>")`; record `files: {"cv", "letter"}` with the named PDFs;
   `validate.auto_resolve(content, facts) -> content` (edited+number flag → original; new+number flag → removed;
   profile number flag → facts summary; notes say what changed). Update part 1 tests to the new layout.
2. **Pure flow logic** (`flow.py` part 1): `is_apply_control(text, tag, in_form, type)`, `is_next(text)`,
   `is_submit(text)`, `thank_you(url, text)`, `sensitive_key(field)`, `pick_option(options, value)`,
   `personal_value(key, personal, field)`; Claude schema gains `application {method, email, subject, body}`;
   answers schema gains options (answer must be an option or ""). Tests for each.
3. **Live flow** (`flow.py` part 2, `forms.py`): `run_flow(job, cfg, ...)` reading the ad, generating, navigating
   (≤ 3 hops, new tabs), filling (≤ 8 pages, red outline for unanswered), email path (Gmail compose; `.eml`
   fallback), watching; `main.py apply --auto`. Live Edge tests on local fixtures: ad page → Apply link → 2-page
   form (Next, then a Submit whose click sets a flag): both pages filled, files attached, flag never set; a
   thank-you page is detected.
4. **Dashboard + docs**: Generate spawns `apply --auto`; status returns the last `STAGE`/`READY`/`APPLIED`; card shows
   steps, the ready summary (filled / needs you), Open folder / CV / letter links; on `APPLIED` the job status becomes
   applied with a note; part 1 review panel and part 2 row removed from the card; README / CLAUDE.md / skill; full
   suite; push; relaunch.
