# My profile: a form and a CV upload instead of three JSON files

Approved by the user on 2026-12-27 (proposal in chat). Goal: the applicant's facts can be kept up to date without
knowing JSON or which of the three files holds what.

## What it does
- Settings › My profile shows **My details** (a form: contact, links, permit, citizenship, moving, salary, start date)
  and **My CV** (job title, profile text, jobs, education, projects, skills, languages, certificates, achievements).
  Both are saved with the same "Save changes" bar as every other setting.
- **Update from a CV file** (PDF or LaTeX) shows what is new or different, one tick box per change. "Use this CV" saves
  the ticked ones. What stands only in the profile is listed apart and never ticked: the profile holds several CVs in
  one, an upload must not wipe the others.
- LaTeX is read on this computer (`cv_import.parse_latex_cv`). A PDF's text is read here (pypdf) and sorted into
  fields by Claude on the user's plan (`cv_import.parse_pdf_cv`); text that is not in the PDF word for word is marked.
- A CV in another language than the profile is refused: every line would count as new, and HIRETRON translates itself.
- Every save keeps the version before it (`profile/earlier/`, the last 10). "Earlier versions" goes back to one; the
  present version is kept first, so that can be undone too. This replaces "Restore defaults".
- The entries `portal_login_password`, `username` and `driving_licence` of an older tool are dropped at every save.

## Approaches
1. *Form over the three files* (chosen): the applier keeps reading the same files, unknown keys stay as they are.
2. One new profile file: cleaner, but every reader and the user's data would have to move for no visible gain.
3. Only a better JSON editor: small, but it keeps the problem.

## Rules
- The page posts the whole profile with the version it was loaded with; if the files changed since, nothing is saved
  (409) and the page says so.
- The comparison stays on the server; the page sends only the numbers of the ticked changes.
- Bullets that say the same in other words count as "changed", not as new plus missing (`difflib`, 0.6).
- Approved CV lines belong to a job by its place in the list (`w0`, `w1`, ...). When jobs move, the lines move along; lines
  of a removed job go (`bank.follow`).
