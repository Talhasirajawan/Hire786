# job-hunter: code map

Germany job aggregator: fetch -> filter -> score -> dedupe -> SQLite -> digest / Notion, plus a local dashboard.
User docs and commands: README.md. Settings: config.yaml (sources, keywords, scoring weights, filters).
Employers polled directly: companies/*.yaml (split by ATS type). API keys: .env (never commit, never print).

| file | what is in it |
|---|---|
| `main.py` | CLI: one `cmd_*` function per command, `COMMANDS` table at the bottom; `serve` also starts/stops the WorkyAI agent, only when `applier.engine` is `workyai`; `apply` / `apply-review` / `apply-rebuild` = Claude applier |
| `.github/workflows/fetch-jobs.yml` | cloud fetch every 2 hours (cron-job.org can trigger it, README): restores `data/jobs.db` from the `data` branch, `main.py run`, saves it back (`main.py snapshot`) |
| `jobhunter/agent.py` | WorkyAI agent process: `start` (port 8000, waits for `/apply`), `stop` (whole process tree on Windows), `restart` |
| `jobhunter/core.py` | `Job` dataclass (+ `Job.from_row`), `Source` base class, `Http` client, URL/title/date/HTML helpers |
| `jobhunter/pipeline.py` | `Run`: runs every enabled source, `_judge()` = all filter rules for one job; backfill; `rescore_all` |
| `jobhunter/scoring.py` | pure functions: language / German requirement / remote / seniority (incl. `working_student`) / skills detection, `explain()` = score parts, `software_qa_verdict()` = software QA job or hardware / factory / lab role |
| `jobhunter/top_companies.py` | top companies: `companies/top.yaml` list (`top:` / `not_top:`) + AI size (`company_size` table) -> `is_top()`; sets `Job.top_company` in `enrich`, worth `scoring.top_company` points |
| `jobhunter/db.py` | SQLite schema + migrations, upsert/dedupe, queries; `snapshot` / `merge_from` for the cloud sync |
| `jobhunter/ranking.py` | AI ranking: Claude (`ranking.model`, Haiku) rates open new jobs in batches (software QA yes/no/unclear, German none/nice/required, fit, reason) into `ai_*` columns; `rank_pending` loop, `Ranker` thread for the dashboard (`/api/rank`, runs after each dashboard run); `main.py rank`. Design: `docs/superpowers/specs/2026-12-02-ai-ranking-design.md` |
| `jobhunter/outputs.py` | digest (file / Telegram / email) and Notion push |
| `jobhunter/sources/__init__.py` | `SOURCES` registry: config key -> source object |
| `jobhunter/sources/apis.py` | JSON APIs: Bundesagentur, Arbeitnow, Adzuna, Jooble, Remotive, Jobicy, Himalayas |
| `jobhunter/sources/scrapers.py` | HTML search pages: LinkedIn, StepStone, XING (shared loop in `_Scraper.fetch`) |
| `jobhunter/sources/englishjobs.py` | EnglishJobs.de search pages (a `_Scraper`); its jobs count as English OK unless the text asks for German |
| `jobhunter/sources/ats.py` | company career feeds (Greenhouse, Lever, Ashby, Personio, SmartRecruiters, Recruitee, Workable, Breezy), `load_companies`, `check_slugs` |
| `jobhunter/web.py` | dashboard HTTP server: serves `static/`, JSON API under `/api/...` (`/api/jobs?students=1` = Working student view, otherwise working students are left out), background `Runner` (merges the cloud snapshot first, `Runner._sync_cloud`), AI application start/status/cancel |
| `jobhunter/cv_import.py` | LaTeX CV -> the three application profile JSONs (dashboard import preview) |
| `jobhunter/applier/` | Claude applier (Generate application): `run.py` generate / decide / rebuild, `claude.py` the isolated `claude -p` call + output schema, `prompt.md` writing rules (+ vendored humanizer skill), `validate.py` truth check (statuses, number and style flags; `applier.new_lines` lets new bullets / added skills through, listed in `new_lines.txt`), `latex.py` + `templates/` the CV / letter layout, `build.py` Tectonic + 2-page trimming, `bank.py` approved lines, `profile.py` allow-listed facts, `style.py` banned words. Design: `docs/superpowers/specs/2026-12-02-claude-applier-design.md` |
| `jobhunter/applier/flow.py` | the one-button flow (`run_flow`): full ad → CV + letter → click through to the form → fill every page (stops before Submit) or prepare the email → Claude browser agent for what is left (`agent_finish`: `claude -p` + Playwright MCP over the HIRETRON window's debugging port, working in the application folder) → wait for the thank-you page; prints STAGE / READY / APPLIED for the dashboard. Design: `docs/superpowers/specs/2026-12-02-claude-applier-part3-one-button-design.md` |
| `jobhunter/applier/browser.py`, `forms.py`, `answers.py` | part 2: the HIRETRON browser (Edge, own profile, Playwright over the local debugging port), reading the open page, form filling (`classify` / `plan` pure; `scan` / `apply` / `fill_open_page` on the page), saved answers. Design: `docs/superpowers/specs/2026-12-02-claude-applier-part2-design.md` |
| `.claude/skills/apply-job/` | `/apply-job <job id>` in Claude Code: `main.py apply`, review in chat via `apply-review`, `apply-rebuild` |
| `AI Agent Frontend/test.py` | sends one job + the profile JSONs to the WorkyAI agent (`127.0.0.1:8000/apply`), unpacks the CV / cover letter zip. Profile JSONs are personal data: git-ignored |
| `AI Agent Backend/` | `script_agent.exe` (WorkyAI agent, compiled, no source) and generated applications; git-ignored |
| `jobhunter/static/` | dashboard page: `index.html` (markup), `style.css`, `app.js` (all UI logic, plain JS, no build step) |
| `tests/` | `test_core.py` (helpers, scoring, parsers, DB), `test_pipeline.py`, `test_web.py` (dashboard API), `test_cv_import.py`, `test_main.py` (agent start/stop, clear), `test_sync.py` (cloud merge keeps statuses/notes), `test_ranking.py` (AI ranking, fake Claude), `test_applier.py` (Claude applier; no Claude call, Tectonic smoke test only when installed), `test_applier_browser.py` (part 2; live Edge tests only when Edge + Playwright are installed) |

## Conventions
- A source = a `Source` subclass with `name` (its key under `sources:` in config.yaml), `fetch(cfg, http, ctx)`
  yielding `Job`s and `raw_sample()` for `main.py inspect`. Register it in `sources/__init__.py` and config.yaml.
- Parsers take raw data and return Jobs without network calls, so tests can feed them sample data.
- One source failing must never stop a run (`Run._run_source` catches and records the error).
- Dashboard UI changes: usually only `static/app.js` + `static/style.css`; API changes: `web.py`.
- Run tests before finishing: `.venv\Scripts\python -m unittest discover -s tests -t .` (offline, ~16 s).
