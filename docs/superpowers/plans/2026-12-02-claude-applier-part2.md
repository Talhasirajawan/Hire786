# Claude Applier Part 2 (full ad from the page, form filling) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** HIRETRON opens postings in its own Edge window, generates from the full ad on the open page, fills the open
application form (profile fields, PDFs, saved and Claude answers) and never submits.

**Architecture:** `browser.py` starts Edge with its own profile and a local debugging port and connects with
Playwright per action. `forms.py` holds pure logic (classify fields, match saved answers, plan what to fill) plus
the page side (scan, fill, remember). The dashboard calls a small actions object so tests can replace the browser.

**Tech Stack:** Python 3.13, `playwright` (sync API, `connect_over_cdp` to installed Edge), stdlib dashboard, plain JS.

**Spec:** `docs/superpowers/specs/2026-12-02-claude-applier-part2-design.md`

## Global Constraints

- Never click buttons or submit; never tick consent boxes; only fill empty fields.
- Refused domains (also for frames): `linkedin.com`, `xing.com`, `stepstone.de`, `indeed.`, `glassdoor.` → message
  "HIRETRON does not fill forms on <domain>: their terms forbid automation. Fill this one by hand."
- Sensitive keys (filled only from a saved answer for the same normalized question): salary, visa / work permit /
  sponsorship, gender, race / ethnicity, disability, veteran, date of birth. Consent: never.
- Browser: Edge path `applier.browser_path` or standard paths; port `applier.browser_port` default 9333; profile
  `data/applier/browser/`. Answers: `data/applier/answers.json`.
- Use-page: text < 300 characters → "This page has little text: open the full job ad first"; saved max 12,000.
- Question call: configured model, effort `low`, timeout 120 s, answer in the label's language, max 120 words,
  "" when the facts do not answer it.
- Highlight: blue `#1e78b4` (profile, saved answers, files), amber `#b7791f` (Claude answers).
- Answer match: normalized label equal, or ≥ 80 % of the words shared.
- Tests offline; browser tests `skipUnless` Edge and Playwright are installed (headless, temp profile, port 9339).

## Review Focus

1. Page without a form (a job ad) → report "No form fields found on this page", nothing filled
   (Task 3 `test_fill_page_without_form`).
2. HIRETRON browser not open when Fill / Use page is clicked → "Open the HIRETRON browser first"
   (Task 1 `test_not_running_message`).
3. Form inside an iframe (embedded ATS) → scanned and filled (Task 3 `test_fill_local_form`, iframe in the fixture).
4. Field the user already typed → untouched (Task 2 `test_plan_skips_filled_fields`, Task 3 fixture).
5. File input but no application yet → left with "no CV yet: Generate first" (Task 2 `test_plan_files`).

---

### Task 1: Browser window and page text

**Files:** Create `jobhunter/applier/browser.py`; Modify `requirements.txt` (+ `playwright>=1.48`), `config.yaml`
(`applier.browser_path: ""`, `applier.browser_port: 9333`); Test `tests/test_applier_browser.py`

**Interfaces:**
- Produces: `browser.BrowserError(Exception)`; `browser.best_text(blocks: list[str]) -> str` (longest block,
  whitespace collapsed, ≤ 20,000 chars); `browser.HiretronBrowser(cfg: dict, data_dir: Path, headless=False,
  port=None)` with `is_running() -> bool`, `open_url(url: str) -> None`, `page()` (context manager yielding the
  active Playwright `Page`; raises `BrowserError("Open the HIRETRON browser first")` when not running),
  `page_info() -> {"url", "title"}`, `read_page() -> {"url", "title", "text"}`, `stop() -> None` (tests: ends the
  Edge it started).
- Active page: first page whose `document.visibilityState == "visible"`, else the last page.
- Text: per frame, `innerText` of `main`, `article`, `[role=main]` or `body` after removing `script, style, nav,
  header, footer, noscript`; `best_text` over all frames.

- [ ] **Step 1:** `pip install playwright` into `.venv` (no `playwright install`: Edge is used via CDP).
- [ ] **Step 2: Failing tests:** `test_best_text_picks_longest_and_collapses`,
  `test_not_running_message` (port with nothing listening → `BrowserError` with "Open the HIRETRON browser first"),
  `test_open_and_read_local_page` (guarded: headless, temp profile, port 9339; local HTML whose iframe holds the ad
  text; `read_page()["text"]` contains the iframe text; `stop()` in `finally`).
- [ ] **Step 3–4:** FAIL → implement → PASS. **Step 5: Commit** `Applier: HIRETRON browser window and page text`.

### Task 2: Form logic (pure)

**Files:** Create `jobhunter/applier/forms.py` (logic part), `jobhunter/applier/answers.py`; Test
`tests/test_applier_browser.py`

**Interfaces:**
- Field dict (from scan, Task 3): `{"id": str, "kind": "text|email|tel|url|number|date|textarea|select|radio|checkbox|file", "label": str, "name": str, "required": bool, "value": str, "options": [str]}`.
- `forms.classify(field) -> str`: `first_name|last_name|full_name|email|phone|city|country|address|linkedin|github|website|cv_file|letter_file|letter_text|sensitive|consent|question` (spec §3 table, EN and DE).
- `forms.refused_domain(url: str) -> str | None`.
- `forms.profile_values(profile: dict, folder: Path | None) -> dict` (keys as classify, from the raw profile files:
  first/last name from `personal_information.json`, `cv_file`/`letter_file` paths when the PDFs exist, `letter_text`
  from `content.json` paragraphs joined by blank lines).
- `answers.normalize(label) -> str`; `answers.load(path) -> list`; `answers.save(path, entries)`;
  `answers.match(entries, label) -> dict | None`; `answers.remember(entries, label, answer, kind) -> list`.
- `forms.plan(fields, values, saved, claude_answers=None) -> {"actions": [{"id", "kind", "value", "source": "profile|saved|claude|file"}], "left": [{"label", "reason"}], "ask_claude": [{"id", "label"}]}`.
  Reasons: `sensitive`, `consent`, `choice`, `no answer`, `no CV yet: Generate first`.

- [ ] **Step 1: Failing tests:** `test_classify_en_de` (≥ 20 labels incl. "Vorname", "Nachname", "E-Mail-Adresse",
  "Telefonnummer", "Lebenslauf" file, "Anschreiben" file and textarea, "Gehaltsvorstellung", "Do you require visa
  sponsorship?", "Geschlecht", "Ich habe die Datenschutzerklärung gelesen" checkbox, "Why do you want to join us?"),
  `test_refused_domains`, `test_answer_match_and_normalize` ("Notice period (in weeks)*" matches
  "notice period in weeks"; 80 % rule), `test_plan_skips_filled_fields`, `test_plan_sensitive_only_from_saved`,
  `test_plan_consent_never`, `test_plan_files` (no folder → left "no CV yet: Generate first"),
  `test_plan_free_text_goes_to_claude_choice_does_not`.
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** `Applier: form field logic and saved answers`.

### Task 3: Scan, fill, remember on a real page; Claude answers

**Files:** Modify `jobhunter/applier/forms.py` (page part), `jobhunter/applier/claude.py`; Test
`tests/test_applier_browser.py`, `tests/test_applier.py`

**Interfaces:**
- Consumes: Task 1 `HiretronBrowser`, Task 2 logic, part 1 `claude.run`, `run.folder`, `profile.load/facts`.
- `claude.run(..., system: str | None = None, schema: dict | None = None)` (defaults: part 1 prompt and schema);
  `claude.ANSWERS_SCHEMA` (`{answers: [{id, answer}]}`); `claude.answers_system_prompt() -> str` (short rules from
  Global Constraints + humanizer); `claude.answers_request(facts, job, questions) -> str`.
- `forms.scan(page) -> list[dict]` (all frames; ids `"<frame index>:<n>"`; marks elements with
  `data-hiretron-id`); `forms.apply(page, actions) -> None` (fill, select_option by label, check, set_input_files;
  outline colours from Global Constraints); `forms.fill_open_page(browser, *, job: dict, cfg, profile_dir,
  data_dir, claude_run=claude.run) -> {"url", "filled": [{"label", "source"}], "left": [...], "message": str}`;
  `forms.remember_open_page(browser, *, data_dir, include_sensitive=False) -> int` (question fields; sensitive fields only with `include_sensitive`, which the UI asks about in a confirm dialog; never files or consent).
- [ ] **Step 1: Failing tests:** `test_answers_call_uses_own_schema` (FakeRunner: `--json-schema` equals
  `ANSWERS_SCHEMA`, system prompt file contains "120 words"); guarded browser tests on a local fixture form
  (labels, aria-label, placeholder-only field, an iframe with email and a textarea question, a pre-typed phone, a
  select "Country", a file input "Resume", a consent checkbox): `test_fill_local_form` (values set, phone unchanged,
  consent unchecked, resume input has `cv.pdf`, fake Claude answer in the textarea, report lists "Country" as
  `choice`), `test_fill_page_without_form`, `test_refused_domain_page` (fixture served under a URL whose host
  matches; use the pure check with the page URL), `test_remember_saves_question_answers`.
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** `Applier: fill and remember on the open page`.

### Task 4: Dashboard, CLI, UI, docs, real check, push

**Files:** Modify `jobhunter/web.py`, `jobhunter/static/app.js`, `jobhunter/static/style.css`, `main.py`
(`apply-fill`), `README.md`, `CLAUDE.md`, `.claude/skills/apply-job/SKILL.md`; Test `tests/test_web.py`

**Interfaces:**
- `make_server(..., browser_actions=None)`; default object exposing `open(url)`, `page()`, `read()`,
  `fill(job, cfg, profile_dir, data_dir)`, `remember(data_dir)` (wrapping Tasks 1–3); one browser action at a time.
- Endpoints (spec §5): `POST /api/browser/open {id}` (job's apply_url or url), `GET /api/browser/page`,
  `POST /api/job/use-page {id, model?, lang?}` (saves text to `jobs.description`, then the part 1 generate path),
  `POST /api/application/fill {id}`, `POST /api/application/remember {id}`,
  `POST /api/application/open-folder {id}` (`os.startfile` on Windows). `BrowserError` → 400 with its message.
- UI: buttons "Open in HIRETRON browser", "Use this page for CV" (confirm with page title + URL), "Fill form",
  "Remember answers", "Open folder"; fill report under the card (filled by source, left with reason).
- [ ] **Step 1: Failing tests** (fake actions): `test_browser_open_uses_apply_url`, `test_use_page_saves_and_starts`
  (short text → 400 with the Global Constraints message), `test_fill_and_remember_endpoints`,
  `test_browser_error_is_400`, `test_app_js_has_part2_buttons`.
- [ ] **Step 2–4:** FAIL → implement → PASS (full suite).
- [ ] **Step 5:** README (part 2 usage, refused sites, security note about the debugging port), CLAUDE.md rows,
  skill step "fill: `main.py apply-fill <id>`".
- [ ] **Step 6: Real check:** open a real Personio posting from the database in the HIRETRON browser, Use this page
  for CV, Fill form; check the filled fields; submit nothing.
- [ ] **Step 7: Commit** and `git push origin Adistra`.
