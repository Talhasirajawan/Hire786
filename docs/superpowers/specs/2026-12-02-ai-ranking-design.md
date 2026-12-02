# AI job ranking — design

Date: 2026-12-02 · Branch: Adistra · Status: draft for approval

## Why

The rule filters keep 1,500+ jobs a week, and the user reviews them by hand. The rule score guesses wrong exactly
where it matters: whether a "Quality Engineer" is software QA or factory or lab QA, and whether German is really
required. The user wants the best jobs on top, to save time:

1. 100% software QA,
2. newest,
3. English before German.

## Approach (chosen by the user)

Three options were considered:

1. **Claude Haiku in batches** (chosen): ranks with the user's own Claude login (`claude -p`, as the applier does).
   Best judgment of the three. Uses some of the Pro limit; Haiku is the lightest model on it.
2. Local embeddings (a small offline model, similarity between the job and the CV): free, but weak at the two
   judgments that matter (software vs hardware QA, German required).
3. Better regex rules: no cost, but the same blind spots as today.

## What it does

- **Claude reads jobs in batches of 25.** Per job it sees the title, company, location and the first 1,500
  characters of the ad. It also gets an applicant summary: headline, job titles, skills, languages with levels,
  years of experience. No contact details are sent.
- **Per job it returns:**
  - `qa`: yes / no / unclear (software QA or testing role),
  - `german`: none / nice / required,
  - `fit`: 0–100 against the applicant,
  - `reason`: one line, at most 120 characters.
- **Each job is ranked once.** Results are stored in new local columns (`ai_qa`, `ai_german`, `ai_fit`,
  `ai_reason`, `ai_at`). The cloud sync never overwrites them: they are not fetch columns.
- **When it runs:**
  - automatically after each dashboard fetch (`ranking.auto_after_run`),
  - from a "Rank with AI (N)" button in the dashboard,
  - with `main.py rank [--limit N] [--all]`.

  It saves after every batch, so stopping keeps the progress. It stops with a clear message when Claude reports
  a usage limit. Only open jobs with status new are ranked, newest first.
- **Sort "AI rank"** becomes the dashboard default. Buckets, each newest day first and highest fit first within
  a day:
  1. software QA + no German needed,
  2. software QA + German nice to have,
  3. software QA + German required,
  4. unclear or not ranked yet.

  Jobs Claude says are not QA are hidden by a "Hide non-QA (AI)" filter, which is on by default and can be
  switched off.
- **Each job card shows a badge**, for example "AI 87 · English OK", with the reason as a tooltip.
- **Config:**

  ```yaml
  ranking:
    enabled: true
    model: haiku
    effort: low
    batch_size: 25
    auto_after_run: true
  ```

## Non-goals

- No ranking in the GitHub cloud run (it has no Claude login).
- No automatic re-ranking when the profile or a job's description changes. `main.py rank --all` re-ranks
  everything.
- The rule filters and rule score stay as they are. AI ranking orders and hides; it never deletes.

## Calls left to the builder

- **Prompt wording:**
  - Software QA includes software testing, test automation, SDET, and QA engineer for software or IT systems.
  - It excludes hardware, electronics, lab, manufacturing, food and medical-device production quality, and pure
    developer roles.
  - German "required" means fluent / C1 / "sehr gute Deutschkenntnisse", or an ad written in German with no English
    option.
- **Response format:** a JSON schema with ids. Ids missing from the answer stay unranked and are tried again in the
  next run, at most once per run.
- **Reuse:** `jobhunter.applier.claude.run` (isolated call, env scrubbed) with its own schema and system prompt.

## Risks

- **Usage:** the backlog (about 1,600 jobs, about 65 calls) is a one-time cost. After that, only new jobs are
  ranked.
- **Haiku with `--effort`:** whether this works is checked with one real call before the build relies on it.
