# Claude applier, part 1: tailored CV and cover letter

Branch: `Adistra`. Part 2 (filling application forms) gets its own design later.

## Intent

The dashboard's **Generate application** button today runs a closed-source WorkyAI exe that calls Gemini with a paid
API key. The user finds the CVs weak, pays per call, cannot see or change what it does, and the exe receives every
profile field, including a job-portal password.

Replace it with Claude Code in headless mode (`claude -p`) on the user's Claude Pro subscription: better writing, no
per-call bill, and every step visible and changeable. The user reviews each document and always submits applications
personally.

## Goals

- One click in a job's panel produces a tailored **CV PDF** and **cover letter PDF** in the job ad's language
  (English or German), in the user's existing LaTeX layout.
- Facts come only from the user's profile. Every line Claude changes or adds is shown next to the original for the
  user to approve, edit or remove.
- Approved wording is saved and offered to later runs, so a bank of approved lines grows without the user writing one.
- Sonnet by default, Opus selectable per run.
- CV at most 2 pages, cover letter 1 page.

## Non-goals

- Filling application forms (part 2).
- A different layout per job.
- Running in GitHub Actions or anywhere but the user's PC (the subscription login stays local).
- A photo on the CV (decided: none).

## Anti-goals (a failure even if it technically works)

- Invented employers, job titles, dates, degrees, certificates, or numbers presented as real results.
- Personal data committed to git: the repo is **public**.
- The portal password or sensitive fields (date of birth, age, gender, race, veteran or disability status, street
  address, salary) sent to Claude.
- A broken or truncated document produced silently. A failed build or a missing line must show as an error.

## Constraints

- Windows 11, Python 3.13 in `.venv`, stdlib HTTP dashboard (`jobhunter/web.py`), plain JS UI without a build step
  (`jobhunter/static/app.js`). `requirements.txt` has requests, PyYAML, python-dotenv, ruamel.yaml.
- `claude` 2.1.332 is on PATH and logged in with the Pro plan. Its usage counts against the plan's 5-hour and weekly
  limits, shared with the user's coding work.
- `--bare` cannot be used: it reads only `ANTHROPIC_API_KEY`, never the subscription login.
- No LaTeX compiler is installed. The user's template is written for pdfLaTeX (`helvet`, `fontenc` T1, `inputenc`,
  `titlesec`, `enumitem`, `datetime`, `hyperref`, `xcolor`, `array`, `graphicx`, `calc`).
- Tests run offline (`python -m unittest discover -s tests -t .`); the Claude call and the compiler must be replaceable
  by fakes.

## Approaches

| | how | trade-off |
|---|---|---|
| **A. Claude writes content, Python builds the PDF (chosen)** | Claude gets the job ad and the profile and returns JSON: headline, profile text, chosen and edited bullets, skill order, cover letter text, list of lines it changed. Python validates it, escapes it, fills a fixed template and compiles. | Layout cannot break; small output, so it uses little of the plan's limits; every edit can be shown next to its original. Layout cannot change per job. |
| B. Claude edits the `.tex` directly | Claude rewrites the user's LaTeX per job. | Unescaped `%` silently deletes the rest of a line, `&` shifts table columns, `#`/`_` stop the build; the hand-tuned page break (`\vspace{70pt}`) overflows when a bullet is added; Claude could change dates, titles or employers anywhere; reads and writes ~3k tokens per run; the German version means translating LaTeX. |
| C. Interactive Claude Code chat | The user pastes the job ad and iterates. | Best per-CV quality, but manual; not a dashboard button. Still available ad hoc. |

The user picked **A**.

## Design

### 1. Where things live

Committed (no personal data):
- `jobhunter/applier/` – the package: prompt and schema, Claude runner, validation, LaTeX rendering, build.
- `jobhunter/applier/templates/cv.tex` and `cover_letter.tex` – the user's layout with placeholders only.

Git-ignored (add to `.gitignore`):
- `data/applier/` – `signature.png`, `approved_lines.json` (the bank).
- `data/applications/<YYYY-MM-DD>_<company>_<position>/` – per run: `cv.pdf`, `cover_letter.pdf`,
  `job_description.txt`, `content.json` (Claude's validated output plus the user's review decisions), `build.log`.

The three profile files stay where the dashboard edits them today (`AI Agent Frontend/*.json`, already ignored).

### 2. Profile data

The profiles are the single source of facts. `cv_import.py` already parses this exact template. Extend it and the
profile editor:

- `experience_data.projects[]`: add optional `start_date`, `end_date`, `location` (the importer drops them today).
- `profile_data.achievements[]` (`date`, `text`), separate from `certifications[]`. The importer currently files
  everything under "Certifications & Achievements" as a certificate.
- `personal_information.work_permit` and `work_permit_de`: one line each, written by the user, printed in the CV
  header and the cover letter's closing paragraph (non-EU applicants should state it). Format:
  "Work permit: <title> – no sponsorship required" / "Arbeitserlaubnis: <Titel> – kein Sponsoring erforderlich".
  Empty means not printed (the user's choice for now: left empty). Never written or reworded by Claude.
- `personal_information.availability` and `availability_de`: fixed text printed in bold at the end of the profile
  paragraph, never reworded by Claude. Set to "Available immediately for full-time work (40h/week)." /
  "Ab sofort in Vollzeit verfügbar (40 Std./Woche)."

Job titles, employers, dates, education and certificates are printed **from the profile only**, never from Claude's
output. In the German version, job titles stay as written in the profile (they must match contracts and
Arbeitszeugnisse).

### 3. Templates

- `cv.tex`: the user's layout. Changes from the original: placeholders for all content; the `\vspace{70pt}` page-break
  hack replaced by `needspace` before each section (no heading alone at a page bottom); the signature included only
  when `data/applier/signature.png` exists; place and date line filled from the profile city and the run date.
- `cover_letter.tex`: same header, font and colours. Sender block, date, company, subject line, salutation,
  paragraphs, closing, signature.
- Section headings come from a fixed table per language. EN: Profile, Work History, Education, Skills, Projects,
  Certifications & Achievements. DE: Profil, Berufserfahrung, Ausbildung, Kenntnisse, Projekte, Zertifikate &
  Auszeichnungen. Subject line: "Application for …" / "Bewerbung als …".
- All text from the profile or from Claude goes through one escape function (`\ & % $ # _ { } ~ ^`, plus straight
  quotes). Nothing is inserted unescaped.

### 4. Compiler

Try **Tectonic** first (one program, per-user, fetches LaTeX packages on first use). Acceptance check on the user's
template: it builds, and the PDF's text layer contains real umlauts ("Prüfung", not "Pr¨ufung"), checked by extracting
the text. If either fails, use **MiKTeX** (per-user install, pdfLaTeX). The command is configured in `config.yaml`
(`applier.latex_cmd`). If no compiler is found, the button reports how to install one.

Page check: after compiling, read the page count. If the CV exceeds 2 pages, drop the lowest-ranked optional bullet
(Claude ranks them) and rebuild, at most 5 times; then report the overflow instead of shipping it. Cover letter
over 1 page: report, don't trim.

### 5. Calling Claude

One `claude -p` call per application, isolated and lean (flags to be confirmed in a spike, see 9):

```
claude -p --model sonnet|opus --effort medium --output-format json --json-schema <schema>
       --tools "" --strict-mcp-config --setting-sources "" --disable-slash-commands
       --no-session-persistence --system-prompt <applier prompt>
```

run in an empty temporary working directory, with the request on stdin. Purpose: no tools, no file access, no project
or user settings, plugins, hooks or MCP servers loaded (they add context to every call and use up the limit; a
memory plugin would also copy CV data into its own store).

Input sent to Claude, from an allow-list of fields only: name, city, email, phone, LinkedIn, GitHub, headline,
summary, work history (with stable ids), education, skills, languages, projects, certifications, achievements,
work permit line, immediate-start flag; the job's title, company, location, description (max 12,000 characters) and
detected language; up to 30 approved lines from the bank that share keywords with the ad. Never: password, date of
birth, age, gender, race, veteran or disability status, street, house number, salary.

Writing rules in the prompt: CV written without "I", German CV conventions when the ad is German, no invented
facts, numbers only as they appear in the profile, keywords from the ad used only where the profile supports them.

**Human voice ("humanizer")**, part of the same call, not a second one (a second rewrite pass would use more of the
limit and could change facts after validation). The MIT-licensed
[humanizer](https://github.com/blader/humanizer) skill (26 patterns based on Wikipedia's "Signs of AI writing") is
included **verbatim** in every run's prompt: its `SKILL.md` is stored at a pinned commit in
`jobhunter/applier/vendor/humanizer/` with its license file. A skill is a file of instructions, so this gives Claude
exactly what `/humanizer` would, applied every time (the isolated `claude -p` call loads no installed skills). Its
banned vocabulary also feeds the style lint in `style.py`. The skill is written for English; for German documents
its language-neutral patterns still apply (triads, dashes, inflated significance, sales language), and the German
word list below is ours. CV-specific additions:
- Concrete over grand: say what was tested, with which tool, and what came of it.
- Plain verbs (built, wrote, tested, found, cut, set up); vary how bullets start; mix bullet lengths.
- Banned words and patterns, kept as one list in `jobhunter/applier/style.py` (shared with the lint in 6). English:
  spearheaded, leveraged, delve, seamless(ly), robust, cutting-edge, passionate, dynamic, synergy, fast-paced,
  "proven track record", "results-driven", "not only … but also", rule-of-three adjective lists, more than one dash
  aside per paragraph. German: nahtlos, versiert, fundiert, ausgeprägt, lösungsorientiert, zielorientiert,
  "hohe Systemqualitätsstandards", stacked noun chains (three or more nouns joined), more than one of these per
  paragraph: strukturiert, nachhaltig, umfassend.
- Cover letter: short paragraphs, one specific reason for this company taken from the ad, no clichés in the opening
  ("I am writing to apply", "Hiermit bewerbe ich mich"), no summary of the whole CV.

Output schema (JSON):

```
language: "en" | "de"
headline: string                        # e.g. "QA & API Automation Engineer"
profile: string                         # 3–4 lines
work: [{ id, bullets: [{ text, base: <profile bullet index> | null, rank }] }]
skills: [{ domain, items: [string] }]   # selection and order of profile skills
projects: [{ id, bullets: [...] }]      # optional selection
cover_letter: { subject, salutation, paragraphs: [string], closing }
notes: [string]                         # anything Claude wants the user to know
```

`--output-format json` also returns usage; store it in `content.json` so the user can see what a run used.

Timeout 5 minutes; cancel kills the process tree (reuse the existing `ai_requests` handling and log file
`data/ai_application_<id>.log`). Only one Claude run at a time (a second request is refused with a message), so a
burst of clicks cannot drain the plan's limit. If `claude` is missing, not logged in, or reports a usage limit, its
message is shown in the panel as the failure reason.

Language: the job's stored `language` field decides. `de` → German documents; `en`, `mixed` or `unknown` → English.
The user can override it per run next to the model choice.

### 6. Validation (the truth check)

Python classifies every line in Claude's output before anything is built:

- **unchanged**: text equals a profile bullet, or an approved bank line for the same work entry and the same
  language → no review needed.
- **translated**: German run, `base` set, no approved German line yet → shown collapsed under one "translations"
  heading with the English original; approving them saves the German wording to the bank, so the next German run
  reuses it as unchanged.
- **edited**: `base` points to a profile bullet and the text differs → shown next to the original.
- **new**: no `base` → always flagged.
- **number check**: any number in a line that does not appear in its base bullet (or anywhere in the profile for new
  lines) is flagged by itself, even if the rest is unchanged.
- **skills**: an item not present in the profile's skills is removed and listed as a note ("Claude suggested X; add it
  to your profile if true").
- **profile paragraph and cover letter**: written fresh for each job, so always shown for review as whole
  paragraphs (editable), with the number check applied.
- **style lint** (no Claude call): every line and paragraph is checked against the banned list in `style.py`, plus
  repeated bullet openings and identical bullet shapes. Hits are marked in the review list ("sounds generated:
  'seamless'") for the user to edit; they do not block the build.
- Unknown work or project ids, or a schema violation, fail the run with the reason shown.

Bank entries store: work or project id, base bullet index, language, text, keywords of the job it was approved for,
and the date. Up to 30 entries are offered to a run, ranked by keyword overlap with the job ad.

### 7. Review in the dashboard

The job panel's Generate button gets a model choice (Sonnet default, Opus). When a run finishes, the panel shows:

```
Application · Sonnet · EN · CV 2 pages · cover letter 1 page        [Open CV] [Open cover letter] [Folder]
Review 4 lines
  Acme GmbH · edited
    was: Wrote 200 Playwright tests for the checkout flow…
    now: Built 200 Playwright UI and API tests for checkout…                          [Approve] [Edit] [Remove]
  Beta Inc. · new  ⚠ number "30%" not in your profile
    now: …                                                                              [Approve] [Edit] [Remove]
  [Rebuild PDFs]   (applies your decisions; no Claude call)
```

- Approve adds the line to `approved_lines.json` (with the job's keywords), Edit changes the text (the new text is
  approved), Remove drops it. Unreviewed lines stay in the PDF and stay listed.
- Rebuild runs only the template and compiler.
- PDFs are served by a new localhost-only endpoint restricted to `data/applications/`.

### 8. The WorkyAI exe

Keep it selectable during the switch (`applier.engine: claude | workyai`, default `claude` on this branch) so nothing
the user relies on disappears before the Claude path is proven on real applications. Removing it, and the agent start
in `serve`, is a separate later step.

### 8b. Use by other people (each with their own subscription)

The applier calls the `claude` CLI on the machine it runs on, so it always uses that person's own Claude Code login
(Pro or Max). Nothing personal is committed, so a fresh clone carries no one's data. For a permanent, reusable entry
point beside the dashboard:

- CLI: `main.py apply JOB_ID`, `main.py apply-review JOB_ID KEY approve|remove|edit [TEXT]`,
  `main.py apply-rebuild JOB_ID`.
- A project Claude Code skill `.claude/skills/apply-job/SKILL.md` (`/apply-job <job id>`): runs `main.py apply`,
  shows the flagged lines from `content.json` in the chat, applies the user's decisions with `apply-review`, then
  `apply-rebuild`. It never submits anything.
- README section "Use it with your own Claude subscription": install Claude Code and log in with your own account,
  install Tectonic, import your own CV, then the dashboard button or `/apply-job`. One account per person; never
  share a login or run applications for other people on your subscription.

### 9. Spike before building

A short throwaway check:
1. Tectonic builds the user's template; umlauts extract correctly.
2. The isolated `claude -p` call works on the Pro login with those flags (no `--bare`), returns schema-valid JSON,
   and its reported input size shows plugins and hooks were not loaded.

Adjust sections 4 and 5 to what the spike shows.

### 10. Tests

Offline: escaping; template rendering for both languages (snapshot of the generated `.tex`); validation rules
(unchanged / edited / new, number check, unknown skills, bad ids); page-overflow trimming with a fake compiler; the
runner with a fake `claude` process (success, timeout, bad JSON, cancel); dashboard endpoints for generate, review
decisions, rebuild and PDF serving (path traversal refused); importer for project dates and achievements.

Manual: one English and one German job end to end; `/usage` before and after to measure real cost per application.

## Left to the builder

- Template mechanism (prefer no new dependency; LaTeX braces clash with `str.format`).
- Exact CLI flags, after the spike.
- How the importer tells achievements from certificates.
- File and folder naming details.

## Open for the user

Nothing. (Work permit line: left empty by the user's choice; can be added later in the profile editor.)
