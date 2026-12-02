# Claude Applier (part 1: CV and cover letter) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The dashboard's Generate button produces a tailored CV PDF and cover letter PDF via `claude -p` on the
user's Pro plan, with every changed line reviewable before the user applies.

**Architecture:** New package `jobhunter/applier/`: Claude returns structured JSON (no LaTeX), Python validates it
against the profile, renders fixed LaTeX templates and compiles them with Tectonic. A new CLI command
`main.py apply` runs one application; the dashboard starts it with the existing process/status/cancel machinery and
adds review endpoints.

**Tech Stack:** Python 3.13 stdlib + existing deps (no new runtime dependency), Tectonic 0.17.0 (XeTeX, `fontspec`,
TeX Gyre Heros), Claude Code CLI 2.1.332, plain JS dashboard.

**Spec:** `docs/superpowers/specs/2026-12-02-claude-applier-design.md`

## Global Constraints

- Branch `Adistra`. Public repo: personal data only under `data/applier/`, `data/applications/`,
  `AI Agent Frontend/*.json` (all git-ignored). Tests use made-up profiles only.
- Spike results (fixed): compile with `tectonic.exe -X compile --keep-logs <file>.tex`; page count from the log line
  `Output written on <name>.xdv (N pages`; fonts via `fontspec`:
  `\setmainfont{texgyreheros}[Extension=.otf, UprightFont=*-regular, BoldFont=*-bold, ItalicFont=*-italic, BoldItalicFont=*-bolditalic, Ligatures={NoCommon}]`
  (same for `\setsansfont`). No `fontenc`/`inputenc`/`helvet` (they drop ’ – — under XeTeX).
- Claude call (verified): `claude -p --model <m> --effort <e> --output-format json --json-schema <json>
  --tools "" --strict-mcp-config --setting-sources "" --disable-slash-commands --no-session-persistence
  --system-prompt-file <path>`, cwd = an empty directory, request on stdin. Child env without `CLAUDECODE`,
  `CLAUDE_CODE_ENTRYPOINT`, `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` (forces the subscription login). Result JSON
  fields: `is_error`, `subtype`, `result`, `structured_output`, `usage`, `total_cost_usd`.
- Never sent to Claude: `portal_login_password`, `date_of_birth`, `age`, `gender`, `race`, `Veteran_status`,
  `disability_status`, `street`, `house_number`, `postal_code`, `expected_salary`, `username`.
- CV ≤ 2 pages, letter ≤ 1 page. Default model `sonnet`, effort `medium`, timeout 300 s.
- Humanizer: `SKILL.md` + `LICENSE` from `https://github.com/blader/humanizer` at commit
  `a32f24407364c74c812b43c15926d638bee1e072`, verbatim.
- Availability text: EN "Available immediately for full-time work (40h/week)." DE "Ab sofort in Vollzeit verfügbar
  (40 Std./Woche)." Work permit fields exist, empty by default, printed only when set.
- Tests: `.venv/Scripts/python -m unittest discover -s tests -t .` stays green and offline after every task.

## Review Focus

1. Job ads containing `% & # _ $ { } ~ ^ \`, curly quotes or emoji → documents still build; emoji dropped, specials
   escaped (Task 3 test `test_escape_specials_and_emoji`).
2. Claude returns an entry with no bullets → that entry falls back to its first 2 profile bullets, never prints empty
   (Task 6 test `test_empty_entry_falls_back_to_profile`).
3. Usage limit reached / not logged in / CLI missing → the panel shows Claude's own message, no folder is left half
   built (Task 7 `test_usage_limit_message_surfaces`, Task 8 `test_failed_claude_leaves_no_folder`).
4. Company or title with `/ \ : * ? " < > |` → folder name sanitized, files still served (Task 8
   `test_folder_name_sanitized`).
5. Profile without projects, achievements, certifications or signature → those sections and the signature are
   omitted, no empty headings (Task 3 `test_optional_sections_omitted`).

---

### Task 1: Humanizer vendor files and style lint

**Files:**
- Create: `jobhunter/applier/__init__.py` (empty), `jobhunter/applier/style.py`,
  `jobhunter/applier/vendor/humanizer/SKILL.md`, `.../LICENSE`, `.../SOURCE.txt` (URL + commit)
- Test: `tests/test_applier.py`

**Interfaces:**
- Produces: `style.BANNED_EN: tuple[str, ...]`, `style.BANNED_DE: tuple[str, ...]`,
  `style.lint(text: str, lang: str) -> list[str]`, `style.lint_entry(bullets: list[str]) -> list[str]`,
  `style.humanizer_text() -> str` (SKILL.md content).

- [ ] **Step 1: Download vendor files** with `curl` from
  `https://raw.githubusercontent.com/blader/humanizer/a32f24407364c74c812b43c15926d638bee1e072/{SKILL.md,LICENSE}`.
- [ ] **Step 2: Write failing tests**

```python
class Style(unittest.TestCase):
    def test_banned_words_found_case_insensitive(self):
        self.assertEqual(style.lint("Spearheaded a seamless rollout.", "en"), ["spearheaded", "seamless"])
        self.assertEqual(style.lint("Nahtlose Einbindung, fundiert.", "de"), ["nahtlos", "fundiert"])
    def test_whole_words_only(self):
        self.assertEqual(style.lint("robustness tests", "en"), [])
    def test_more_than_one_dash_aside(self):
        self.assertIn("dash", " ".join(style.lint("A — b — c — d.", "en")))
    def test_repeated_openings(self):
        self.assertTrue(style.lint_entry(["Built a", "Built b", "Built c"]))
        self.assertEqual(style.lint_entry(["Built a", "Wrote b", "Built c"]), [])
    def test_humanizer_vendored_verbatim(self):
        self.assertIn("humanizer", style.humanizer_text().lower())
```

- [ ] **Step 3: Run** `.venv/Scripts/python -m unittest tests.test_applier -v` → FAIL (module missing).
- [ ] **Step 4: Implement `style.py`.** Banned lists exactly as spec §5 (EN: spearheaded, leveraged, delve,
  seamless, seamlessly, robust, cutting-edge, passionate, dynamic, synergy, fast-paced, "proven track record",
  "results-driven", "not only"; DE: nahtlos/nahtlose/nahtlosen, versiert, fundiert/fundierter/fundierten,
  ausgeprägt, lösungsorientiert, zielorientiert, "hohe systemqualitätsstandards"). Matching: whole words,
  case-insensitive, inflected German forms reported by their stem as listed first. Dash rule: more than 2 of `—`/` – `
  in one paragraph → "more than one dash aside". Repeated openings: 3+ bullets starting with the same first word.
- [ ] **Step 5: Run tests** → PASS. **Step 6: Commit** `Applier: vendored humanizer skill and style lint`.

### Task 2: Profile facts and importer additions

**Files:**
- Create: `jobhunter/applier/profile.py`
- Modify: `jobhunter/cv_import.py` (`parse_latex_cv`, `merge_application_profiles`)
- Test: `tests/test_applier.py`, `tests/test_cv_import.py`

**Interfaces:**
- Produces: `profile.load(profile_dir: Path) -> dict` with keys `personal`, `profile`, `experience` (the three JSONs);
  `profile.facts(p: dict) -> dict` — allow-listed facts with stable ids: `work[i]["id"] = f"w{i}"`,
  `projects[i]["id"] = f"p{i}"`, each with `bullets: list[str]`; `profile.SENSITIVE: frozenset[str]` (Global
  Constraints list).
- Importer: `projects[]` gain `start_date`, `end_date`, `location`; `profile_data.achievements: [{date, text}]`
  (lines without "certif"/"zertifi" in them), `certifications` keep the rest; `personal_information.availability`
  set from the bold sentence at the end of the Profile section, which is removed from `summary`.

- [ ] **Step 1: Failing tests:** `test_facts_never_contain_sensitive_fields` (profile with every sensitive key set →
  none of their values appear in `json.dumps(facts)`); `test_facts_ids_stable` (`["w0","w1"]`, `["p0"]`);
  `test_import_project_dates_and_achievements` (feed the importer a minimal `.tex` with one `\cventryshort` dated
  `03.2024 – 09.2024 \newline New York, US` and a cert table with "Google ... Certificate" and "Speaker at ..." →
  project `start_date "03.2024"`, `end_date "09.2024"`, `location "New York, US"`; one certification, one
  achievement); `test_import_availability_split_from_summary`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** all tests → PASS.
- [ ] **Step 5: Commit** `Applier: profile facts allow-list; importer keeps project dates, achievements, availability`.

### Task 3: LaTeX templates and rendering

**Files:**
- Create: `jobhunter/applier/latex.py`, `jobhunter/applier/templates/preamble.tex`, `cv.tex`, `cover_letter.tex`
- Test: `tests/test_applier.py`

**Interfaces:**
- Consumes: `profile.facts()` shape (Task 2).
- Produces: `latex.escape(text: str) -> str`; `latex.HEADINGS: dict[str, dict[str, str]]` (`"en"`/`"de"`);
  `latex.render_cv(facts: dict, content: dict, lang: str, today: date, signature: Path | None) -> str`;
  `latex.render_letter(facts: dict, content: dict, job: dict, lang: str, today: date, signature: Path | None) -> str`.
  `content` here is the validated content (Task 6): `headline`, `profile`, `work: [{id, bullets: [{text}]}]`,
  `skills: [{domain, items}]`, `projects: [{id, bullets}]`, `cover_letter: {subject, salutation, paragraphs,
  closing}`.

Templates: preamble = user's layout (geometry, colours, `titlesec`, `enumitem`, `array`, `hyperref`, the three entry
macros) with the font lines from Global Constraints, `\usepackage{needspace}` and `\needspace{6\baselineskip}` in
`\titleformat`'s before-code; German adds `\usepackage[ngerman]{babel}`. No `\vspace{70pt}`. Signature block
(place/date, image, name) inside one `minipage` so it never splits. Placeholders `%%NAME%%` replaced by plain
`str.replace`; repeated blocks are built in Python. Dates, titles, employers, education, certificates come from
`facts`, never from `content`. Availability printed bold after the profile text; work permit line in the CV header and as the
letter's last sentence before the closing, only when set. Headings exactly as spec §3.

- [ ] **Step 1: Failing tests:** `test_escape_specials_and_emoji` (`escape("100% C# a_b & {x} ~ ^ \\ $ 😀")` →
  `r"100\% C\# a\_b \& \{x\} \textasciitilde{} \textasciicircum{} \textbackslash{} \$ "`);
  `test_render_cv_en_and_de_headings` ("Work History" / "Berufserfahrung" present; facts' job title present
  verbatim in both); `test_titles_dates_from_profile_not_content` (content carrying a fake title is ignored);
  `test_optional_sections_omitted` (no projects/achievements/certs/signature → no "Projects" heading, no
  `\includegraphics`); `test_availability_and_permit_lines`; `test_letter_render` (subject, salutation, each
  paragraph escaped); `test_real_compile_smoke` — `skipUnless` Tectonic exists at the configured path: compiles a
  made-up profile in EN and DE, both ≤ 2 pages.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS (smoke test runs locally).
- [ ] **Step 5: Commit** `Applier: LaTeX templates from the user's layout, EN and DE`.

### Task 4: Compile and page-limit trimming

**Files:**
- Create: `jobhunter/applier/build.py`
- Test: `tests/test_applier.py`

**Interfaces:**
- Consumes: `latex.render_cv`, `latex.render_letter`.
- Produces: `build.BuildResult(pdf: Path, pages: int)`; `build.BuildError(Exception)`;
  `build.latex_cmd(cfg: dict) -> list[str]` (from `cfg["applier"]["latex_cmd"]`, env vars expanded; `BuildError`
  "LaTeX compiler not found: <path> – install Tectonic …" when missing);
  `build.compile_tex(tex: str, out_dir: Path, name: str, cmd: list[str]) -> BuildResult` (writes `<name>.tex`, copies
  `signature.png` if given, runs cmd, parses pages from `<name>.log`, deletes `.tex`/`.log` on success, raises
  `BuildError` with the log's first `!` line on failure);
  `build.build_documents(facts, content, job, lang, out_dir, cmd, today, signature, compile=compile_tex) -> dict`
  → `{"cv_pages": int, "letter_pages": int, "dropped": [str]}`.

Trimming: while CV pages > 2: drop the bullet with the highest `rank` among entries that still have > 2 bullets,
record its text in `dropped`, re-render, recompile; at most 5 rounds, then `BuildError("CV is longer than 2
pages …")`. Letter > 1 page → `BuildError`, no trimming.

- [ ] **Step 1: Failing tests** with a fake `compile` returning scripted page counts:
  `test_trims_lowest_ranked_until_two_pages` (3,3,2 → two drops, highest ranks first);
  `test_never_below_two_bullets_per_entry`; `test_gives_up_after_five_rounds`; `test_letter_over_one_page_fails`;
  `test_missing_compiler_message`.
- [ ] **Step 2–4:** Run → FAIL, implement, run → PASS. **Step 5: Commit** `Applier: compile with page-limit trimming`.

### Task 5: Approved-lines bank

**Files:** Create `jobhunter/applier/bank.py`; Test `tests/test_applier.py`

**Interfaces:**
- Produces: `bank.load(path: Path) -> list[dict]` (missing file → `[]`); `bank.save(path, entries)`;
  `bank.add(entries, *, entry_id: str, base: int | None, lang: str, text: str, keywords: set[str]) -> list[dict]`
  (dedupe on entry_id+lang+text; stores `date`); `bank.keywords(text: str) -> set[str]` (lower-case words of ≥ 4
  letters, minus a short EN/DE stop list); `bank.select(entries, ad_text: str, limit: int = 30) -> list[dict]`
  (ranked by keyword overlap, ties newest first).

- [ ] **Step 1: Failing tests:** `test_add_dedupes`, `test_select_ranks_by_overlap_and_limits`,
  `test_load_missing_file_is_empty`. **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit**
  `Applier: approved-lines bank`.

### Task 6: Validation (truth check)

**Files:** Create `jobhunter/applier/validate.py`; Test `tests/test_applier.py`

**Interfaces:**
- Consumes: `profile.facts`, `bank` entries, `style.lint`, `style.lint_entry`.
- Produces: `validate.ValidationError(Exception)`; `validate.numbers(text: str) -> set[str]` (regex
  `\d+(?:[.,]\d+)?\+?%?`); `validate.check(content: dict, facts: dict, bank_entries: list[dict], lang: str) -> dict`
  — returns a new content dict where every bullet has `key` (`"w0.3"` style, unique), `status`
  (`unchanged|translated|edited|new`), `original` (profile text or `""`), `flags: list[str]`, `decision: None`;
  `profile` and each cover-letter paragraph carry `flags`; `notes` gains one line per removed skill.

Rules exactly as spec §6: unchanged = equal to its profile bullet or a bank line (same entry, same lang); German run
with `base` and no bank line → translated; base + different text → edited; no base → new; number flag when a number
is not in the base bullet (new lines: not anywhere in the facts); skills not in the profile removed; unknown work or
project id → `ValidationError`; entry with zero bullets → first 2 profile bullets, status unchanged.

- [ ] **Step 1: Failing tests:** `test_statuses`, `test_number_not_in_profile_flagged`,
  `test_unknown_skill_removed_with_note`, `test_unknown_id_rejected`, `test_empty_entry_falls_back_to_profile`,
  `test_bank_line_counts_as_unchanged_only_same_lang`, `test_style_hits_become_flags`.
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** `Applier: truth check and style flags`.

### Task 7: Claude runner

**Files:** Create `jobhunter/applier/claude.py`, `jobhunter/applier/prompt.md` (writing rules); Test
`tests/test_applier.py`

**Interfaces:**
- Consumes: `style.humanizer_text()`, `profile.facts`, `bank.select`.
- Produces: `claude.OUTPUT_SCHEMA: dict` (spec §5 schema; `additionalProperties: false` everywhere, `language`
  enum `en|de`); `claude.ClaudeError(Exception)`; `claude.system_prompt() -> str` (`prompt.md` + humanizer text +
  license line); `claude.request_text(facts: dict, job: dict, lang: str, bank_lines: list[dict]) -> str` (JSON with
  `job` {title, company, location, description[:12000]}, `language`, `facts`, `approved_lines`);
  `claude.command(model: str, effort: str, schema_path: Path, system_path: Path) -> list[str]` (flags from Global
  Constraints; schema passed as its JSON text);
  `claude.run(stdin: str, *, model: str, effort: str, timeout: int, workdir: Path, runner=subprocess.run) -> dict`
  → `{"content": dict, "usage": dict, "cost_usd": float}`.

`run` writes the system prompt and schema files into `workdir`, runs with `cwd` = a fresh empty subfolder, scrubbed
env (Global Constraints), `encoding="utf-8"`. Errors → `ClaudeError` with: "Claude Code CLI not found – install it
or check PATH" (FileNotFoundError); "Claude took longer than N s" (timeout); the CLI's `result` text when
`is_error` or exit ≠ 0 (this carries "usage limit" / login messages); "Claude returned no structured output" when
`structured_output` is missing.

- [ ] **Step 1: Failing tests** with a fake `runner`: `test_command_flags` (contains `--tools`, `""`,
  `--strict-mcp-config`, `--setting-sources`, `--system-prompt-file`, model, no `--bare`);
  `test_env_scrubbed` (fake runner records `env`; none of the four variables present);
  `test_sensitive_fields_not_in_request`; `test_usage_limit_message_surfaces` (`is_error: true, result:
  "Claude usage limit reached …"` → `ClaudeError` with that text); `test_timeout_and_missing_cli`;
  `test_structured_output_returned`.
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** `Applier: isolated claude -p runner`.

### Task 8: Orchestrator, `main.py apply`, config

**Files:**
- Create: `jobhunter/applier/run.py`
- Modify: `main.py` (`cmd_apply`, parser, `COMMANDS`), `config.yaml` (`applier:` section)
- Test: `tests/test_applier.py`

**Interfaces:**
- Consumes: Tasks 2–7.
- Produces: `run.folder_name(job: dict, today: date) -> str` (`YYYY-MM-DD_<company>_<title>`, characters
  `/ \ : * ? " < > |` and spaces → `_`, max 80 chars);
  `run.generate(job: dict, *, cfg: dict, profile_dir: Path, data_dir: Path, model: str | None = None,
  lang: str | None = None, claude_run=claude.run, compile=build.compile_tex, today: date | None = None) -> Path`;
  `run.rebuild(job_id: int, *, cfg, profile_dir, data_dir, compile=build.compile_tex) -> dict`;
  `run.decide(job_id: int, key: str, action: str, text: str | None, *, data_dir: Path) -> dict`
  (`approve|edit|remove`; approve/edit also add to the bank); `run.index(data_dir) -> dict[str, str]`
  (`data/applications/index.json`: job id → folder); `run.load(job_id, data_dir) -> dict | None` (content.json).
- `config.yaml`:

```yaml
applier:
  engine: claude          # claude | workyai
  model: sonnet           # sonnet | opus
  effort: medium
  timeout_seconds: 300
  latex_cmd: ["%LOCALAPPDATA%/Programs/tectonic/tectonic.exe", "-X", "compile", "--keep-logs"]
```

- CLI: `python main.py apply JOB_ID [--model sonnet|opus] [--lang en|de] [--description-file PATH]`; prints
  `application: <folder>` and exits 0, or `application failed: <reason>` and exits 1.
  `python main.py apply-review JOB_ID KEY approve|remove|edit [TEXT]` (calls `run.decide`) and
  `python main.py apply-rebuild JOB_ID` (calls `run.rebuild`, prints page counts). Language default: job
  `language == "de"` → `de`, else `en`. Writes `job_description.txt`, `content.json` (validated content, job
  snapshot, model, lang, usage, cost, dropped lines), `cv.pdf`, `cover_letter.pdf`. Builds in a temp folder and
  moves it into place only on success.

- [ ] **Step 1: Failing tests** (fake claude + fake compile): `test_generate_writes_folder_and_index`,
  `test_failed_claude_leaves_no_folder`, `test_folder_name_sanitized`, `test_language_from_job`,
  `test_decide_approve_adds_to_bank_and_rebuild_uses_decisions` (removed line absent from re-rendered tex, edited
  text present), `test_cli_apply_reports_failure` (exit 1, message).
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** `Applier: generate/rebuild/decide and main.py apply`.

### Task 9: Dashboard API

**Files:** Modify `jobhunter/web.py`; Test `tests/test_web.py`

**Interfaces:**
- Consumes: `run.load`, `run.decide`, `run.rebuild`, `agent.stop_process_tree`.
- Produces endpoints:
  - `POST /api/job/generate` `{id, description, model?, lang?}`: engine `workyai` → unchanged behaviour; engine
    `claude` → saves the description to the job if it was missing, spawns
    `[sys.executable, "-u", "main.py", "apply", id, "--model", m, ("--lang", l)]` with the existing log/`ai_requests`
    handling; 409 `"Another application is being generated"` when any Claude run is active.
  - `POST /api/job/generate/cancel`: Claude engine kills the process tree (`stop_process_tree`), no agent restart.
  - `GET /api/application?id=N` → `content.json` plus `files: {"cv": url, "letter": url}` or 404.
  - `GET /api/application/file?id=N&name=cv|letter` → the PDF (`application/pdf`); only these two names, path
    resolved inside `data/applications/`, anything else 404.
  - `POST /api/application/decide` `{id, key, action, text?}` and `POST /api/application/rebuild` `{id}`.
- [ ] **Step 1: Failing tests:** `test_claude_engine_spawns_apply_command` (fake `main.py` in the temp project dir
  printing `application: x`), `test_second_claude_run_refused`, `test_application_review_endpoints` (write a
  `content.json` fixture, decide, rebuild with fake compile via config pointing `latex_cmd` at a fake script),
  `test_application_file_rejects_other_names`, and keep the two existing WorkyAI tests passing with
  `engine: workyai` in their config.
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** `Dashboard: Claude applier endpoints`.

### Task 10: Dashboard UI

**Files:** Modify `jobhunter/static/app.js`, `jobhunter/static/style.css`; Test `tests/test_web.py` (string checks
like the existing `app_js` assertions)

- Job panel: model select (Sonnet default, Opus) and language select (Auto, English, German) beside Generate; on
  finish, load `/api/application` and show: header line (model, language, pages, usage), Open CV / Open cover letter
  links, review list grouped (edited, new, translated collapsed, profile paragraph, cover letter), flags in amber,
  Approve / Edit / Remove per line, Rebuild PDFs button; notes and dropped lines listed below.
- Profile editor: fields for `availability`, `availability_de`, `work_permit`, `work_permit_de`, project dates and
  location, achievements.
- [ ] **Step 1: Failing test** `test_app_js_has_applier_review` (asserts `/api/application/decide`,
  `/api/application/rebuild`, `"Rebuild PDFs"` in app.js). **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5: Manual check** in the dashboard with a fixture `content.json` (no Claude call): review list renders,
  Approve/Remove/Rebuild work, PDFs open. **Step 6: Commit** `Dashboard: application review panel`.

### Task 11: Docs, real run, push

**Files:** Modify `README.md` (Claude applier section: install Tectonic, how to generate and review, privacy, and
"Use it with your own Claude subscription" per spec §8b), `CLAUDE.md` (code map rows for `jobhunter/applier/*`);
Create `.claude/skills/apply-job/SKILL.md` (`/apply-job <job id>`: run `main.py apply`, read
`data/applications/index.json` + `content.json`, list lines with status edited/new/translated and flags, ask the user
per line, call `main.py apply-review` and `main.py apply-rebuild`, report the PDF paths; never submits anything).

- [ ] **Step 0:** Write the skill; check it is committed (`git check-ignore` returns nothing for it).

- [ ] **Step 1:** Import the user's `data/applier/master_cv.tex` into the profile via the importer; set availability
  fields.
- [ ] **Step 2: Real run** (uses the Pro plan): one English and one German job from the database via the dashboard.
  Check: both PDFs ≤ page limits, umlauts selectable, review list sensible, `/usage` difference noted.
- [ ] **Step 3:** Full test suite green.
- [ ] **Step 4: Commit** `Docs: Claude applier` and `git push origin Adistra`.
