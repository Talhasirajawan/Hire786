# Claude applier, part 3: one button

Branch `Adistra`. Replaces the part 1 review step and the part 2 button row. Approved by the user on 2026-12-02,
including the account risk on LinkedIn, XING and StepStone (their terms forbid automated tools).

## The flow (Generate application = the only button)

1. Open the job link in the HIRETRON window and read the full ad (saved as the job description when longer than the
   stored one).
2. Claude writes the CV and cover letter (part 1 prompt and checks). No review step: lines whose numbers are not in
   the profile are fixed automatically (edited line → the user's original line; new line → left out; profile
   paragraph → the profile's summary).
3. Reach the application: click links or buttons named like "Apply", "Apply now", "Apply for this job", "Easy Apply",
   "Jetzt bewerben", "Bewerben", "Zur Bewerbung" (never inside a form, never a submit button), follow new tabs, at
   most 3 hops, until a form appears. If the ad asks for an email application (Claude reads the address from the
   ad), go to step 5 instead.
4. Fill every field: profile, saved answers, sensitive questions from `personal_information.json` (expected_salary,
   sponsorship_needed, gender, race, disability_status, Veteran_status, date_of_birth, age; never sent to Claude),
   Claude for the remaining free-text and choice questions (choice answers must be one of the options). Attach the
   CV and cover letter. Multi-page forms: click Next / Continue / Weiter / Review / Überprüfen between pages; stop
   at a Submit / Send / Absenden / Bewerbung senden / Apply button on a filled form. Consent boxes stay for the user.
   Fields that could not be answered truthfully get a red outline and are listed in HIRETRON. On LinkedIn, XING and
   StepStone this runs only with `applier.fill_job_boards: true` (on for this user, off by default), at a human
   pace (short pauses between fields).
5. Email applications: Gmail compose in the HIRETRON window with to, subject, a short email body (Claude) and both
   PDFs attached; stop before Send. If Gmail is not signed in or the compose window fails: an `application.eml`
   draft with both attachments is written to the application folder and opened in the default mail program.
6. HIRETRON shows "Application filled – ready to submit" with what was filled and what needs the user. It keeps
   watching the window (30 minutes): a thank-you / "Bewerbung eingegangen" page marks the job Applied with a note.
   Otherwise the user clicks Mark applied.

## Files: one folder per company

`Applications/<Company>/<Job title> <YYYY-MM-DD>/` at the project root (configurable `applier.output_dir`,
git-ignored): `<First>_<Last>_CV.pdf`, `<First>_<Last>_Cover_Letter.pdf`, `job_ad.txt`, `form_answers.txt` (what was
filled, by source), `content.json` (what Claude wrote and what the checks changed).

## Never

Submit, send or apply on the user's behalf; tick consent boxes; invent facts; send sensitive answers or contact
details to Claude; add techniques to evade a site's bot detection.

## Dashboard

The job card keeps Generate application (with the model choice, Sonnet default) and the existing status buttons.
While it runs, the card shows the current step ("Reading the job ad…", "Writing CV and cover letter…", "Opening
the application form…", "Filling the form…"). The part 1 review panel and the part 2 button row are removed from
the card; their endpoints and CLI commands stay for the `/apply-job` skill.
