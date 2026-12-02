# Claude applier, part 2: full job ad from the page, form filling

Branch: `Adistra`. Builds on part 1 (`2026-12-02-claude-applier-design.md`). Approved by the user on 2026-12-02.

## Intent

Part 1 makes a reviewed CV and cover letter. Two gaps remain before an application is sent:

1. **The job ad is usually incomplete.** Of the 538 jobs scoring 40 or more, 474 have a stored description under
   1,500 characters (job boards give snippets), so the CV is tailored to a fragment.
2. **Applying is manual.** The user opens the posting, finds the employer's form, types the same data again and
   uploads the PDFs.

Part 2 gives HIRETRON its own browser window. The user browses in it; HIRETRON reads the open page (to get the full
ad) and fills the open application form. The user always reviews and submits.

## Goals

- **Open in HIRETRON browser**: opens the job's link in a separate Edge window with its own profile (logins stay).
- **Use this page for CV**: reads the full ad text from the open page, saves it as the job's description, then
  generates the application as in part 1. Confirms the page first ("Use '<page title>' for '<job>'?").
- **Fill form**: fills the form on the open page: profile fields, uploads `cv.pdf` and `cover_letter.pdf`, saved
  answers, Claude answers for new free-text questions. Highlights what it filled and lists what it left for the user.
- **Remember answers**: stores the user's final answers to questions for the next form.
- **Open folder**: opens the application folder in Explorer. The folder path is shown in the review (part 1).

## Non-goals

- Clicking Submit, Apply, Next or any button; ticking consent boxes; solving captchas; logging in.
- Navigating for the user (finding the "Apply" button on a job board).
- Multi-page form wizards beyond filling the page that is open (the user moves to the next page and clicks
  Fill form again).
- Email applications (Arbeitsagentur postings often say "send by email").

## Anti-goals

- Filling forms on LinkedIn, XING, StepStone, Indeed or Glassdoor: their terms forbid automation. HIRETRON refuses
  there with a message.
- Overwriting anything the user typed (only empty fields are filled).
- Sensitive answers filled by a guess: salary, visa / work permit / sponsorship, gender, race / ethnicity,
  disability, veteran status, date of birth, consent and privacy checkboxes stay empty unless the user saved an
  answer for exactly that question themselves (consent boxes: never).
- Sending Claude anything beyond part 1's allow-list (plus the question texts).

## Constraints

- Windows 11; Microsoft Edge is installed (Chrome is not). Python 3.13 venv; one new dependency: `playwright`
  (Python package; it drives the installed Edge over the Chrome DevTools Protocol, so no browser download).
- The dashboard is a stdlib threaded HTTP server: Playwright's sync API cannot be shared between threads, so each
  action connects, works and disconnects inside its own request.
- Offline unit tests; browser tests only when Edge and Playwright are present (like the Tectonic smoke test).

## Approaches

| | how | trade-off |
|---|---|---|
| **A. HIRETRON browser window + Playwright over CDP (chosen)** | HIRETRON starts Edge with its own profile and a local debugging port; each action connects with Playwright, acts on the page the user has open, disconnects. | The user sees and controls everything; logins persist; no Claude usage for navigation or standard fields. Needs the user to click through to the form. |
| B. Claude drives the browser (Playwright MCP) | Claude navigates and fills autonomously. | Uses a large share of the Pro limit per form; slower; less predictable. Rejected earlier by the user. |
| C. Bookmarklet in the user's normal browser | A bookmarklet fetches data from the dashboard and fills the page. | Cannot upload files reliably; cross-origin requests to localhost are fragile. |

## Design

### 1. Browser (`jobhunter/applier/browser.py`)

- Edge path: `applier.browser_path` in config, else the standard install paths. Profile folder
  `data/applier/browser/` (git-ignored with `data/applier/`). Debugging port `applier.browser_port` (default 9333),
  bound to 127.0.0.1 by Edge.
- `open_url(url)`: if nothing answers on the port, start Edge with `--remote-debugging-port`, `--user-data-dir`,
  `--no-first-run` and the URL; otherwise open the URL in a new tab of that window.
- `active_page(browser)`: the tab the user is looking at (`document.visibilityState == "visible"`, then most recent);
  error "Open the HIRETRON browser first" when the window is not running.
- `read_page()` → `{url, title, text}`: visible text of the page and all its frames (embedded ATS forms and ads live
  in iframes), scripts, styles, navigation, header and footer removed; the longest block wins; collapsed whitespace.
- Security note (README): while the HIRETRON browser is open, programs on this computer can control it through the
  local debugging port. It is a separate profile, so the user's normal browser is not affected.

### 2. Use this page for CV

`GET /api/browser/page` returns the open page's title and URL for the confirmation. `POST /api/job/use-page {id}`
reads the page; text under 300 characters → error "This page has little text: open the full job ad first";
otherwise the text (max 12,000 characters) is saved as the job's description and generation starts exactly as the
Generate button does (same model / language choice, same one-at-a-time rule).

### 3. Form filling (`jobhunter/applier/forms.py`)

**Scan** every visible, enabled input, textarea and select in the page and its frames: kind (text, email, tel, url,
number, date, textarea, select, radio group, checkbox, file), label (from `<label for>`, wrapping label,
`aria-label`, `aria-labelledby`, `placeholder`, `name`, legend for groups), required flag, current value, options.

**Classify** each field by its label and name, English and German (pure function, unit tested):

| key | examples |
|---|---|
| first_name / last_name / full_name | First name, Vorname, Nachname, Full name, Name |
| email, phone | E-Mail, Email address, Telefon, Phone, Mobile |
| city / country / address | City, Ort, Wohnort, Location |
| linkedin, github, website | LinkedIn profile, GitHub, Website, Portfolio |
| cv_file, letter_file | file inputs: Resume, CV, Lebenslauf / Cover letter, Anschreiben, Motivationsschreiben |
| letter_text | textarea: Cover letter, Anschreiben, Motivation |
| sensitive | Salary, Gehalt, Gehaltsvorstellung, visa, work permit, Arbeitserlaubnis, sponsorship, gender, Geschlecht, race, ethnicity, disability, Behinderung, veteran, date of birth, Geburtsdatum |
| consent | checkbox: privacy, Datenschutz, consent, Einwilligung, terms, AGB |
| question | everything else |

**Values**: profile fields from the user's local profile files (filled locally, never sent anywhere): name, email,
phone, city, LinkedIn, GitHub, portfolio. Files: the job's `cv.pdf` and `cover_letter.pdf` (part 1 folder). Letter
text: the cover letter paragraphs joined. Questions: (1) saved answer for the same question (normalized label:
lower case, no punctuation, no gender tags; equal, or ≥ 80 % shared words); (2) free-text questions (text input or
textarea) without a saved answer → one isolated `claude -p` call (part 1's runner, a small schema
`{answers: [{id, answer}]}`) with the job, allow-listed facts and the question labels; Claude returns "" when the
facts do not answer a question truthfully; (3) select, radio and checkbox questions without a saved answer → left
for the user. Sensitive fields: only a saved answer for that exact question; consent: never.

**Fill**: only empty fields; text via Playwright `fill` (fires input events), selects via `select_option` by visible
text, radios and checkboxes via `check`, files via `set_input_files`. Filled fields get an outline (blue: profile and
saved answers; amber: Claude's answers) so the user can check them in the page.

**Report** (shown in the job card): filled fields with their source; fields left for the user with the reason
(sensitive, consent, choice, no answer, required file missing); a warning when the page shows no form fields.

**Refused domains**: linkedin.com, xing.com, stepstone.de, indeed.*, glassdoor.* → "HIRETRON does not fill forms on
<domain>: their terms forbid automation. Fill this one by hand." (also when the form is in a frame from those
domains).

### 4. Remember answers

`POST /api/application/remember {id}` scans the open page again and saves every non-empty `question` field (and
any sensitive field the user filled, only if they confirm in the dialog) to `data/applier/answers.json`
(`{question, norm, answer, kind, date}`, one entry per normalized question, newest wins). Files and consent boxes are
never saved.

### 5. Dashboard

Job card buttons (beside Generate): **Open in HIRETRON browser**, **Use this page for CV** (confirm dialog with the
page title and URL), **Fill form**, **Remember answers**, **Open folder** (only when an application exists). The fill
report appears under the card. Endpoints: `POST /api/browser/open {id}`, `GET /api/browser/page`,
`POST /api/job/use-page {id, model?, lang?}`, `POST /api/application/fill {id}`,
`POST /api/application/remember {id}`, `POST /api/application/open-folder {id}`. One browser action at a time (a
lock); errors come back as messages.

CLI for the `/apply-job` skill: `main.py apply-fill JOB_ID` (fills the open page of the HIRETRON browser and prints
the report).

### 6. Tests

Offline: label classification (EN and DE samples, sensitive and consent), answer matching, refused domains, the
value plan for a scanned field list (which value goes where, what is left and why), page-text selection. With Edge
and Playwright present: a local HTML form (labels, aria-labels, an iframe, a file input, a select, a consent box)
opened in the HIRETRON browser; fill; assert values, the uploaded file name, untouched consent box, nothing
overwritten. Dashboard endpoints with fakes for the browser layer.

## Builder's calls (settled while writing)

- Fill uses the job's part 1 application folder (`run.folder(id)`); without one, profile fields are still filled
  and file inputs are reported "no CV yet: Generate first".
- First and last name come from `personal_information.json`; "full name" fields get the profile name.
- The question call uses the configured model at effort `low`, timeout 120 s, and answers each question in the
  language of its label, at most 120 words.

## Left to the builder

Exact JS for scanning and text extraction; timeouts; how highlight styles are injected; the dialog wording.
