# job-hunter

Germany-wide job aggregator: pulls from public APIs and company career feeds, dedupes, scores
(German/English requirement, remote, seniority, skills) and gives you a ranked list in a local dashboard.
Runs locally; the cloud run (GitHub Actions) fetches while your computer is off.

LinkedIn, StepStone and XING are read from their public search pages (no API, no login). That can break whenever
they change their HTML, and it may be against their terms, so keep the polite delays in `config.yaml` and turn
a source off (`enabled: false`) if it starts failing or you'd rather not use it. Indeed is not included.

## Setup (Windows / macOS / Linux)
```
python -m venv .venv
.venv\Scripts\activate          # Windows      |  source .venv/bin/activate   (macOS/Linux)
pip install -r requirements.txt
copy .env.example .env          # Windows      |  cp .env.example .env
```
Fill `.env` (only Adzuna is needed to start: free keys at developer.adzuna.com).

If `Play.bat` (or `python main.py serve`) reports that it cannot find the Python executable recorded in `.venv`, that environment
was created using a Python installation that has since moved or been removed. Recreate it from the project folder:
`python -m venv --clear .venv`, then `.venv\Scripts\python.exe -m pip install -r requirements.txt`.

## First steps -- do these in order
1. `python -m unittest discover -s tests -t .`  -> logic tests (they pass offline).
2. `python main.py inspect bundesagentur --query "QA Automation"` -> prints the **raw** API response.
   The code was written without live access to the APIs, so compare the real field names with
   `jobhunter/sources/apis.py` (`Bundesagentur.parse_item`). Do the same for `arbeitnow`, `adzuna`, `jooble`.
3. `python main.py run --dry-run --only bundesagentur` -> fetches and scores, saves nothing.
4. Tune `config.yaml` until `top` looks right, then `python main.py run`.
5. Add employers to `companies/`, split by ATS type, then `python main.py check-slugs`. `python main.py discover`
   finds more by itself (see Company feeds below).

## Dashboard
`python main.py serve` opens http://127.0.0.1:8001 (localhost only). Pages:

- **Jobs**: newest first under day headings (Today, Yesterday, Last 7 days ...), two tiles side by side. Click a job
  and it opens on the right with the list in one column beside it; ✕ closes it and brings the two columns back.
  - *Lists*: **To review** (new, English OK, not ruled out by the AI), **Saved**, **Applied**, **Not a fit**, **All
    jobs**. A job goes to *Applied* the moment it is sent or you click Mark applied; the list shows every application,
    also the ones turned down, newest first with the days since you applied. The Pipeline page shows them by stage.
  - *You applied here 4 days ago: ...* (amber, on the tile and in the side panel): you already applied at this
    employer. *You applied to this job at Acme 4 days ago*: the same ad under another employer name (portals leave the
    employer out, name a job board or a wrong company, and recruiters post the job too). When it is the same job,
    Generate application and Add job link ask before they start.
  - *Tile*: the posting age on the left is the strongest color: solid green under 24 hours, soft green up to 3 days,
    grey up to 7, only an outline when older ("found" = the ad names no date). Then title, company (★ = top company),
    place, work mode, level, how many applied (LinkedIn jobs only: green *Few applicants*, amber from 100 on), *Listed
    on* (every portal that has the job, first the one Open posting opens; also on the Pipeline cards), the AI's reason,
    and one number: the AI's fit, or the rules' score until the AI has read the job. Tags appear for
    exceptions only (German required, language unclear, closed, maybe not QA).
  - *Buttons*: **Generate application** (orange; outlined once you have applied), **Open posting**, and beside it Save,
    Mark applied and Not a fit. The job leaves the list, the next one opens, and the message offers **Undo**.
    The side panel has these three only where no tile is beside it (Pipeline, narrow window).
  - *Side panel*: click a job for the full ad, notes, emails, language reason, score breakdown, the day you applied
    (Change), Resume.
  - *Language*: the filter, the tags, To review and the statistics use the AI's answer, and the rules only until the
    AI has read the job. **English OK** includes jobs where German is only a plus (tag *German a plus*).
  - *Filters*: search (`playwright berlin -senior`), work mode, level, date, fit (the AI's; jobs it has not rated yet
    stay in the list), language; **More filters** has source, skills, working student jobs, top companies, new in last
    run, found on 2+ sources, visa, notes, not QA, closed. Active filters show as chips: click one to remove it.
    **To review starts with Fit 50+ and Last 14 days**: "9 of 194 jobs" says how many there are without these two.
  - *⋯ menu*: select several jobs and change them together, export the list as CSV, rank with AI.
  - **Add job link**: apply to a job you found somewhere else; see the applier section below.
- **Header**: how many new jobs came in since the last launch and how many of them are in To review, and when the newest
  search was, in the cloud or on this PC. A break of 30 minutes or more counts as a new launch; reloading does not.
- **New version: reload** (orange, top right): HIRETRON was updated after you opened the page. Click it to get the new
  version.
- **Pipeline**: your applications by stage (Applied, Interview, Offer, Rejected), moved by the replies in your
  Outlook mailbox; see "Pipeline" below.
- **Activity**:
  - *Runs*: start a run in the background. Pick sources and time window, ignore rest periods, dry run (its top
    results are listed), fill missing Bundesagentur descriptions. Live log, per-source counts, Stop (takes effect
    after the current request returns), and run history.
  - *Filter Review*: jobs a filter removed during a run, with the reason and the source's details. Kept for 7 days, each ad once.
    Each reason has its color: too old grey, location blue, not a QA title teal, hardware / lab amber, your exclusion
    rules red, agency violet, German required pink.
  - *Statistics*: totals, language / work mode / source / score / skill breakdowns, jobs per day.
- **Settings**:
  - *Search*: keyword groups (add / remove / switch off), extra title words, skills, allowed locations, and what to
    leave out: agency postings, on-site jobs, duplicates, titles / companies (regex), penalty words.
  - *Sources*: every source option and its API keys (written to `.env`); the auto-run interval; the
    `companies/*.yaml` lists: edit them, add a company with a form, check all feeds. A company with
    `enabled: false` is parked (kept in the list, not fetched); `country: DE` marks a German company whose
    office names are small towns the location filter does not know.
  - *Scoring*: every score weight, German-requirement rules (ratio, minimum words, your own regex patterns for
    English OK / German required / German likely), a scoring lab for a pasted posting with the unsaved settings,
    "Preview impact" on stored jobs before you save, and "Rescore all jobs now".
  - *My profile*: the facts the applier writes and fills from. **My details** = contact, permit, citizenship, moving,
    start, salary; **My CV** = profile text, jobs, education, projects, skills, languages, certificates. **Read CV**
    takes a CV as PDF or LaTeX (HIRETRON's own layout) and shows every change with a tick box; what is only in your
    profile stays unless you tick it. LaTeX is read on this computer, the text of a PDF goes to Claude on your plan.
    Use the CV in the language your profile is in. Every save keeps the version before it (the last 10):
    **Earlier versions** goes back. The CV prints "More about it" of an education entry under the university. Mark a
    training that was not certified as "(trained)": the applier never calls it certified.

**Top companies**: jobs at big employers get a ★, a filter and `scoring.top_company` points
(10). A company counts when it is on `companies/top.yaml` (`top:`; edit freely, then `main.py rescore`) or the
AI ranking rated it large (about 1,000+ employees); `not_top:` overrules both. Recruiters and job boards never count.

**Working student jobs** (Werkstudent) have their own filter and are left out of the lists otherwise. They get no
student penalty, and the AI ranking judges them like any other job (internships and thesis jobs stay in the lists
with the student penalty).

Saving settings writes `config.yaml` (comments are kept when `ruamel.yaml` is installed) and can rescore stored
jobs; exclusion rules then also hide stored jobs that match. With `dashboard.auto_run_hours > 0` the dashboard runs
a fetch on that interval while it is open.

## Commands
| command | what it does |
|---|---|
| `run [--dry-run] [--only a,b] [--force] [--size auto\|6h\|1d\|3d\|7d\|15d]` | fetch, dedupe, score, save. `--size`: how far back (default auto = new since each source's last fetch, max 15 days; a job no run has seen yet still counts while younger than `filters.max_age_days`, 30). Company feeds are `ats_<platform>` (e.g. `--only ats_personio`) |
| `top [--n 30] [--status new] [--min-score 40]` | best jobs in the database |
| `status 12 applied` | track a job (new, interested, applied, interview, rejected, offer) |
| `rescore` | re-evaluate stored jobs after editing config.yaml (also hides jobs matching new exclusions) |
| `backfill [--limit 200]` | fetch missing Bundesagentur descriptions, re-score, close agency postings |
| `inspect SOURCE` / `check-slugs` | verify API shapes / company slugs |
| `serve [--port 8001]` | open the local dashboard (jobs, applications, runs, settings) |
| `export jobs.csv` | CSV export |
| `rank [--limit N] [--all] [--model haiku]` | AI ranking of open new jobs with your Claude login (see below); `--all` ranks again |
| `sync` / `snapshot FILE` | merge the cloud run's jobs into `data/jobs.db` / write the gzip copy the cloud run publishes |
| `discover [--limit N]` | look up the career boards of employers in the database (the cloud run does this) |
| `mail` | read the replies to your applications in Outlook (read only) and move the Pipeline cards (see below) |
| `refresh [--port 8001]` | `sync` + `rank` + `mail` without the dashboard (the Windows task below runs it); skipped while the dashboard is open |
| `clear` | delete every job, filter reject and run from the database (fresh start) |
| `apply-fill <job id>` | fill the form open in the HIRETRON browser for that job (never submits) |

## How it works
fetch (each source isolated, failures logged and skipped) -> relevance + agency filters -> enrich -> dedupe
(apply URL first, then company+title with m/w/d stripped, then the same job from another portal under another
spelling of the employer: "Trimble Services GmbH" / "Trimble Inc.", same title, and mostly the same ad text or the
same town within 14 days) -> SQLite -> dashboard. A merged job lists every portal it came from; the copy kept is
the one with your application, status or notes.
Which file does what: see `CLAUDE.md`.
Details are fetched only for jobs not already known. Company feeds mark vanished jobs as closed.

### Company feeds
The `ats_<platform>` sources (Personio, Greenhouse, Lever, Ashby, Recruitee, SmartRecruiters) read employers' own
career boards once a day: the lists in `companies/*.yaml` plus the boards `main.py discover` found. Each cloud run
looks up `discovery.per_run` (40) employers from the database that were not looked up yet, the most promising
first (AI-rated software QA without German, then English OK, then most jobs): it tries board names made from the
employer name on each platform's public API (the first word only where the board shows its company name).
A board with more than `max_jobs` (1,500) jobs, or 50+ jobs with less than `min_germany_share` (20%) in Germany,
is a global firm and is not polled; the job sites cover those. Employers without a board are looked up again
after `recheck_days` (90). The results live in the database (`company_feeds`) and come to this computer with
`sync`; a company parked in `companies/*.yaml` with `enabled: false` stays off.
`run` prints a health line per source and warns when a source suddenly returns 0 results.

## Known limits
- Unofficial APIs (Bundesagentur) can change without notice.
- Language/seniority/remote detection is heuristic: check `top` and adjust `config.yaml`.
- Same company + same title in several cities counts as one job (`dedupe_by_content: false` to change).
- An English and a German ad for the same job have different titles, so both are kept.
- Two employers whose names start alike (e.g. two companies of one group) posting the same title in the same town
  within 14 days count as one job.
- Teamtailor, Join.com, softgarden, d.vinci, rexx, Workday, SAP SuccessFactors, Recruitee, Workable and Breezy
  are not supported (Remotive, Himalayas, Recruitee, Workable and Breezy were removed in Dec 2026: they never
  added a job).

## Cloud fetch every 2 hours (GitHub Actions, free on public repos)
`.github/workflows/fetch-jobs.yml` fetches jobs on GitHub's servers every 2 hours and stores the database as
`jobs.db.gz` on the repo's `data` branch (one file, replaced each run). `Play.bat` runs `main.py sync` before the
dashboard, the open dashboard checks for a new cloud run every `sync.check_minutes` (15; the file, 20-40 MB, is downloaded
only when it changed), and every dashboard run (the Run button; `dashboard.auto_run_hours: 0` = no timed runs)
merges it first: new jobs are added to your local `data/jobs.db`, merged jobs are rescored with your local company
sizes, your statuses and notes stay local, and sources the cloud fetched recently are skipped. When new jobs arrive
the page says so, reloads the list and the AI ranks them.

GitHub refuses files over 100 MB, and then a whole run is lost (Dec 2026: two days without new jobs). So the file is
kept small: a job a filter left out stays 7 days with its full details, each ad is stored once (Jooble and Adzuna
write the search into every link, so the ad's number is what counts), and a file that would still pass 80 MB leaves
out the oldest filtered-out jobs. When the cloud saved nothing for 6 hours, the Jobs page says so and links to the runs.

1. Settings › Secrets and variables › Actions: add `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `JOOBLE_API_KEY`.
   More Adzuna keys go in `ADZUNA_APP_ID_2` / `ADZUNA_APP_KEY_2` ... `_9` (same names in `.env` for local runs; the
   workflow already passes every slot): one key is used at a time, and when it hits its usage limit the same run
   carries on with the next key (the log says "Adzuna: key 1 hit its usage limit, carrying on with key 2"). Later
   runs keep using that key. Only when every key is used up does the run show "all 5 Adzuna keys hit their usage
   limit; wait for the reset or add another key". How often Adzuna runs: `sources.adzuna.min_interval_hours`, with
   `sat_interval_hours` / `sun_interval_hours` (any `<day>_interval_hours`) for quieter days; the comment there has
   the request math (`skip_narrow_keywords` saves ~10 requests a run). More Jooble keys work the same way:
   `JOOBLE_API_KEY_2` ... `_9`.
2. Actions › Fetch jobs › Run workflow, once, to test it and create the `data` branch.
3. config.yaml: `sync.url: https://raw.githubusercontent.com/<owner>/<repo>/data/jobs.db.gz`.

### Reliable cloud runs (cron-job.org)
GitHub treats schedules as best effort and skips runs when it is busy (an hourly schedule ran 6 times in 3 days).
A free timer on cron-job.org can press "Run workflow" through GitHub's API instead; those runs start reliably.
1. GitHub › Settings › Developer settings › Personal access tokens › Fine-grained tokens › Generate new token:
   only this repository, Repository permissions › Actions: **Read and write** (nothing else). Copy the token.
   It goes only into cron-job.org: never into this repo, config.yaml, .env or a chat.
2. cron-job.org › Create cronjob: URL
   `https://api.github.com/repos/<owner>/<repo>/actions/workflows/fetch-jobs.yml/dispatches`, schedule every 2
   hours at minute 17. Advanced: method **POST**, headers `Accept: application/vnd.github+json`,
   `Authorization: Bearer <token>`, `X-GitHub-Api-Version: 2022-11-28`, `Content-Type: application/json`, body
   `{"ref":"main"}`.
3. "Test run" must answer HTTP 204, and a new run appears under Actions. The GitHub schedule stays as a backup; when
   both start close together, the second run skips the sources the first just fetched.

Only the fetching runs in the cloud. Never put the dashboard online: it has no login. LinkedIn, StepStone and XING
may refuse GitHub's servers; a source that fails never stops a run, and they still work from the dashboard.

## AI ranking: the best software QA jobs first
Claude (Haiku by default, your own Claude Code login, as for the applier) reads the open new jobs in batches of 25 and
says per job: software QA or not (factory, lab and hardware quality roles are not), how much German it needs, fit
0-100 against your profile, and a one-line reason. Each job is ranked once and the answer is kept; the cloud sync
never overwrites it. The dashboard shows the fit and the reason on every tile, sorts by date (**Newest first**; within
one time the better fit first) or by **Best fit first**, and leaves jobs that are not QA out of To review (More
filters, "Hide jobs that are not QA"). A job not ranked yet stays in the list with the rules' score.

Ranking starts by itself (`ranking.auto_after_run`) when the dashboard opens, after a cloud sync brings new jobs and
after every dashboard run; also from the **Rank with AI (N)** in the ⋯ menu, or with `python main.py rank`; never in the
GitHub cloud run. It saves after every batch; a Claude usage limit stops it with a message, and the next run goes
on. With the dashboard closed, the Windows task **HIRETRON refresh** runs `main.py refresh` (sync, then rank)
every 2 hours at :50, 30 minutes after the cloud run, while you are logged in; no window (`pythonw`), output in
`data/refresh.log`, skipped while the dashboard is open. Create it once (PowerShell):

```powershell
$repo = 'D:\HIRETRON AI'
Register-ScheduledTask -TaskName 'HIRETRON refresh' `
  -Action (New-ScheduledTaskAction -Execute "$repo\.venv\Scripts\pythonw.exe" -Argument 'main.py refresh' -WorkingDirectory $repo) `
  -Trigger (New-ScheduledTaskTrigger -Once -At (Get-Date -Hour 22 -Minute 50 -Second 0) -RepetitionInterval (New-TimeSpan -Hours 2)) `
  -Settings (New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1) -MultipleInstances IgnoreNew)
```

Remove it with `Unregister-ScheduledTask -TaskName 'HIRETRON refresh'`. Claude gets job titles, companies, locations, the start of each ad and your profile summary (job titles, skills,
languages, no contact details). Settings: `ranking:` in config.yaml (`enabled: false` turns it off).

After the jobs, Claude rates each new employer name once (large, mid, small, agency or unknown; only the names are
sent, 50 per call) for the top-company check, and the jobs are rescored when new sizes came in
(`ranking.rate_companies: false` turns this off).

## Pipeline: where each application stands, from your Outlook mail
The **Pipeline** page shows your applications in four columns: Applied, Interview, Offer, Rejected. Claude (Haiku,
your own Claude Code login) reads the replies in your Outlook.com mailbox (the address on your CV) and moves the cards:
a confirmation marks a job applied (also one you never marked), an interview or test invitation moves it to
Interview, an offer to Offer, a rejection to Rejected. Each card shows when you applied, the latest email and what is
open:
- *The next interview or test*: day and time, who you meet, and **Join call** (or **Open test**). It goes when the call
  is over, cancelled or moved. In the side panel you can change or remove the date, or add one arranged by phone.
- *Things to do*: what an email asks of you, when it is due and the link for it. A task goes when you click **Done**,
  when you have answered the email, when a later email settles it, or a week after the day it was due.

Click a card for every email (with a link that opens it in Outlook), your notes and the status buttons. A reply about
an application you made outside HIRETRON gets its own card (*from email*). Jobs you marked "Not a fit" never show here.
HIRETRON knows the day you applied from the thank-you page, from your click on Mark applied or from the confirmation
email; otherwise the card says "date unknown", and you can set it in the side panel.

**Link Outlook once**: open https://claude.ai/customize/connectors, click **Connect** on Microsoft 365, choose
**Personal account** and sign in with your Outlook.com address. Then restart Claude Code. HIRETRON needs no Outlook
app, no Edge window and no Microsoft app registration.

The mail is checked every 2 hours while the dashboard is open (`mail.check_minutes`), with **Check mail now**, by
the Windows task **HIRETRON refresh** while the dashboard is closed, and with `python main.py mail`. The first check
reads mail from `mail.since` (1 Dec 2026) on; each later one starts a day before the last (`mail.overlap_hours`),
and an email already stored is skipped. After a failed check (no network, usage limit) the dashboard tries again after
10 minutes, then after 20, 40 ... It reads the Inbox, Junk Email and the emails you sent (to know what you have
answered; `mail.read_sent: false` leaves those out).

Read only and locked down: the call gets the Outlook search and read tools only. Every Microsoft 365 tool that
sends, replies, forwards, moves, labels, deletes or changes the calendar is denied by name, as are all plugin tools
and the other claude.ai connectors; anything else is refused (`--permission-mode dontAsk`), hooks are off, and
Claude is told to treat email text as data. What it finds (sender, subject, a one-line summary, times, links,
names) is stored in `data/jobs.db` only; the cloud database never contains it. Claude sees the company, title and
status of your applications to match the replies. Settings: `mail:` in config.yaml (`enabled: false` turns it off).

## Claude applier: one button from job to filled application
**Generate application** on a job does the whole application, on this computer's own Claude login (Pro or
Max: no API key, nothing billed per call; it uses the plan's 5-hour and weekly limits):

1. opens the job link in the HIRETRON browser (a separate Edge window with its own profile; your logins stay
   there) and reads the full ad;
2. Claude writes the CV and cover letter from your profile; a program checks every line against your profile
   (job titles, employers, dates, education and certificates always come from your profile; a line whose numbers
   are not in your profile goes back to your own wording) and builds the PDFs with Tectonic in your LaTeX layout
   (no hyphenation, so applicant tracking systems read whole words; at most 2 pages, the least relevant lines go
   first). With `applier.new_lines: true` Claude may also write new bullets that fit each job and the ad, and add
   ad keywords close to your stack to the skills; it never invents employers, titles, dates, degrees or
   certificates, and every such line is listed in `new_lines.txt` so you can prepare for the interview;
3. clicks through to the application form (Apply / Jetzt bewerben on the ad, new tabs) and fills every field it
   can on the page that is open from your profile, your saved answers and Claude, and attaches the CV and cover
   letter. On a form with several pages it clicks Next / Continue / Weiter / Review, but with everything the
   page tries to send held back (no POST or other sending request reaches the site while it clicks): a click that
   only shows the next step works, a click that would send your answers reaches nothing, and HIRETRON stops there
   with "click it yourself". This matters because on some sites the last page's button says Continue and sends
   the application. Buttons naming the final step (Submit, Send, Apply, Bewerben, Absenden, Finish, Confirm) are
   never clicked. When you click on yourself, HIRETRON fills the next page by itself (while it waits for your
   Submit) and the card says so.
   Personal questions (salary, visa, citizenship, gender, ...) come from your own `personal_information.json` and
   are filled in without Claude. "Do you have / need a work permit?" follows `sponsorship_needed`, "Which one?"
   `residence_permit` / `residence_permit_de`, "Are you a citizen of ...?" `citizenship`, `citizenship_de` and
   `citizenship_country`; until when a permit is valid, other countries and freelance work are left for you.
   Questions about moving are answered by Claude from `relocation`. Claude gets `residence_permit` and `relocation`
   for form questions only (not for the CV and the letter), and never the other personal answers. Salary: the range the ad gives, else your `expected_salary` range ("40000 to 50000"); a field that
   takes one number gets the middle (45000); a monthly field gets it divided by 12. Hourly or daily rates come only
   from `expected_hourly_rate` (else left for you). Street, postal code and city fill separate fields. Dropdowns are
   chosen like a person does, also the searchable ones Greenhouse and many other sites build from a text box: open
   the list, click the option (several for "select all that apply"), type to search when the list fills only while
   typing (a city). Where two options could mean your answer ("No, I am an EU citizen" / "No, I hold a permit"),
   nothing is guessed. A dropdown that asks to keep your data for later ("Stay in the know", talent pool) counts as
   consent: never answered for you. What the rules
   cannot do (custom dropdowns, leftover questions, an Apply flow it does not recognise) is finished by Claude as
   a browser agent in the same window (Claude Code with the Playwright browser tool, on your plan; it reads the
   page, so it sees what is already filled in, personal answers included; it may upload files only from the
   job's application folder). `applier.agent: false` switches the agent off.
   Fields left over get a red outline; consent boxes stay for you. Email applications: the
   email is prepared in Gmail (or as a draft in your mail program) with both PDFs attached;
4. stops. The card says **Application filled – ready to submit** and lists what needs you. Change anything in the
   window yourself, then submit. When the site shows its thank-you page (watched for 30 minutes after the card says
   ready), HIRETRON marks the job Applied and saves the answers you typed, picked or changed (dropdowns included) in
   `data/applier/answers.json` (local, never sent to Claude), so the same
   question is filled for you next time (personal questions only on the exact same wording; never files, consent
   boxes, profile fields or a yearly salary, which is worked out per job).

**Several at once:** up to `applier.browser_windows` applications (default 3) run side by side, each in its own
HIRETRON window: a separate Edge with its own profile, logins and debugging port (window 1 = `browser_port` and
`data/applier/browser`, the original profile; window n = the port n - 1 after it and `data/applier/browser-n`), so
two runs never touch the same page. **Log in once, in window 1:** each time a run opens a page in window 2 or 3
while window 1 is open, that window first takes window 1's cookies, so it opens logged in wherever window 1 is
(`applier.share_logins: false` turns this off). Sites that keep the login somewhere other than cookies still ask
once per window; a login made only in window 2 or 3 stays there. With every window busy, more clicks wait in
line ("Waiting for a free HIRETRON window") and start as soon as one frees up; Leave the line takes one out. A run
that waits for your Submit keeps its window until the thank-you page shows, you click **I sent it** or Stop waiting for
Submit.

When the site says the application arrived, the job is marked as applied by itself. When the form is gone but no page
says so, the card asks **Did you send this application?** The same question comes when you closed the window or HIRETRON
stopped waiting (30 minutes), and it stays until you answer it. A run that stopped earlier says why, with **Try again**. All
of this is still there after you reload the page or restart the dashboard; a restarted dashboard takes over the
applications that are still running. Only runs that waited in line have to be started again.

The card says which window a run is in. Each window runs its own Claude, so your plan's limits go about that many
times faster while they all work.

**Resume** (in the side panel once the job has an application): when the form shows a page HIRETRON missed, or you
logged in or solved a captcha, open that page in the HIRETRON window and click Resume. Claude fills what is
missing there (never what is already filled), finishes the rest as the form agent, then fills each later page
you move on to and waits for your Submit again. It uses the CV and cover letter already made: no new CV, and nothing is submitted.
Resume works in the window the job ran in (waiting in line while another run uses it).

If the job page says the job is gone (expired, filled, "nicht mehr verfügbar"), its text is not used as the ad: the
stored ad is kept and the card says so.

It never submits or sends anything. LinkedIn, XING and StepStone forbid automated tools in their terms: filling
their forms risks your account and runs only with `applier.fill_job_boards: true`. The writing rules include the
[humanizer](https://github.com/blader/humanizer) skill (MIT).

Files, one folder per company: `Applications/<Company>/<Job title> <date>/` with `<First>_<Last>_CV.pdf`,
`<First>_<Last>_Cover_Letter.pdf`, `job_ad.txt`, `form_answers.txt`, `new_lines.txt` (lines not from your
profile, when there are any) and `content.json` (git-ignored; set
`applier.output_dir` to keep them elsewhere).

**Add job link** (on the Jobs page) does the same for a job found anywhere else: paste its link and press Generate
application. HIRETRON reads the page in the HIRETRON browser: title, company and location from the job data most job
sites embed (schema.org JobPosting), the ad from that data or the page text. It asks only for what the page does
not show: the ad text (login wall, blocked, nearly empty or expired page) and / or the title and company. The job
is added to **Saved** (a link already in the list reuses that job) and opens beside the list with its progress. More
filters, Source, "Added by link" lists every job you added this way.

Setup:
1. Install [Claude Code](https://code.claude.com) and log in once in a terminal (`claude`).
2. Install Tectonic (one program, no admin rights): unzip the Windows release from
   https://github.com/tectonic-typesetting/tectonic/releases into `%LOCALAPPDATA%\Programs\tectonic\`, or set
   `applier.latex_cmd` in `config.yaml` to where it is. The first build downloads LaTeX packages once.
3. Settings › My profile: read your CV (PDF or LaTeX), then fill in **My details**. The two "line on your CV" fields
   are printed when set: availability in bold after the profile text, the permit in the header and the letter.
   Residence permit, moving and citizenship are for application forms only. The page saves to three files in
   `profile/`: `personal_information.json`, `profile_data.json`, `experience_data.json`.
4. Optional: your signature as `data/applier/signature.png`.

Without the dashboard: `python main.py apply <job id> --auto [--window n]` runs the same flow; without `--auto` it only makes
the documents, which `apply-review` / `apply-rebuild` (or `/apply-job <job id>` inside Claude Code,
`.claude/skills/apply-job`) let you review line by line.

Files stay on your computer, all git-ignored: profiles in `profile/`, applications in `Applications/`,
approved lines, saved form answers, the HIRETRON browser profile and your signature in `data/applier/`. Claude never receives
your portal password, date of birth, gender, address, salary or contact details.

Security: while the HIRETRON browser is open, programs on this computer can control it through its local debugging
port (127.0.0.1, `applier.browser_port`, default 9333; windows 2 and 3 use 9334 and 9335). It is a separate profile, so your normal browser is not
affected; close the window when you are done applying.

### Use it with your own Claude subscription
Anyone can run this with their own account: clone the repo, do the setup above with **your own** Claude Code login
and **your own** CV. Nothing personal is in the repo. One Claude account per person: never share a login, and do
not run applications for other people on your subscription.
