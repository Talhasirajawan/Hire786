---
name: apply-job
description: Prepare a tailored CV and cover letter for one job in the HIRETRON database with this computer's own Claude login, review every changed line with the user, and rebuild the PDFs. Use when the user types /apply-job <job id> or asks to prepare an application for a job id. Never submits anything.
---

# Apply to a job (HIRETRON)

The user always reviews and submits the application personally. Do not open job sites, fill in forms or send
anything. Python: `.venv\Scripts\python` on Windows, `.venv/bin/python` elsewhere (below: `python`).

## 1. Generate

```
python main.py apply <job id> [--model <model>] [--lang en|de]
```

Claude Opus 5.6 at high effort is the default (`applier.model` / `applier.effort` in config.yaml); pass `--model` only
when the user asks. Without `--lang` the job ad's language decides. The command runs its own isolated `claude -p` call and takes one to three minutes.

- `application failed: <reason>` → tell the user the reason and stop. Common reasons: usage limit reached, not
  logged in to Claude Code, Tectonic not installed (see README › Claude applier), empty profile (import a CV in the
  dashboard: Settings › Application profile), job without description (`--description-file <path>`).
- `application: <folder>` → continue.

## 2. Show what needs review

Read `<folder>/content.json`. Show the user, in this order:

1. `content.notes` (gaps between the ad and the profile).
2. The profile paragraph `content.profile` with `content.profile_flags`.
3. Every bullet in `content.work[].bullets` and `content.projects[].bullets` whose `status` is `edited`, `new` or
   `translated`, or that has `flags`: its `key`, the entry name from `labels[<entry id>]`, the status, `original`
   (if any) and `text`, and each flag.
4. The cover letter: `cover_letter.subject`, then each paragraph `letter.<n>` with `cover_letter.paragraph_flags[n]`.

Flags mean: a number that is not in the user's profile, or a word that sounds machine-written.

## 3. Apply the user's decisions

Ask the user about each line: approve, edit, or remove. Record each answer:

```
python main.py apply-review <job id> <key> approve
python main.py apply-review <job id> <key> remove
python main.py apply-review <job id> <key> edit "<new text>"
```

Keys: bullet keys such as `w0.2`, `profile`, `letter.1`. The profile paragraph cannot be removed, only edited.
Never decide for the user. If the user asks you to improve a line, keep its facts and numbers exactly; never add
tools, results or numbers the profile does not contain. Approved and edited lines are saved for later
applications.

## 4. Rebuild and hand over

```
python main.py apply-rebuild <job id>
```

Report the page counts and the two files: `<folder>/cv.pdf` and `<folder>/cover_letter.pdf`. Remind the user to
read both PDFs before applying. They submit the application themselves.

## 5. Optional: fill the application form

Only when the user asks. They open the job in the HIRETRON browser (dashboard: Open in HIRETRON browser) and click
through to the employer's application form. Then:

```
python main.py apply-fill <job id>
```

Show the report: what was filled (Claude-written answers must be checked) and what is left for the user. Never
submit, never click buttons. LinkedIn, XING, StepStone, Indeed and Glassdoor are refused: the user fills those by
hand.
