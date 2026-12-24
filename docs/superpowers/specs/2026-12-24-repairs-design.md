# Repairs: sent or not, runs that end silently, dates, interview cards, Yes / No questions

Approved 2026-12-24 (step 2 of the improvement list of 2026-12-22). What was wrong, and the rule that replaced it.

## Was the application sent?
Before: HIRETRON waited for a known "thank you" text in the main page. Applicant systems word it differently, show it
in a frame, or lock the form while they send; and a run whose Apply button was held back stopped watching.

Now one look at the page (`flow.look`: all frames) is compared with what the form looked like (`FormMemory`):
- the page says it arrived ("received", "successfully submitted" ...), in words that were not there before: sent.
- the form is gone without a word for 12 seconds: `ASK`, the card asks "Did you send this application?". Back: `BACK`.
- a page with new questions: the next page, HIRETRON fills it.

Only the tabs of this job count (`HiretronBrowser.begin` / `tabs()`; noted per window in `data/applier/tabs-<n>.json`):
a thank-you page of another application or of a mail in front never marks a job. A wrong "sent" is worse than a
question, so every unsure case asks.

## Runs that end silently
Before: progress lived in the open page. A reload lost it, a second tab took the answer away, a restart of the
dashboard forgot the run, and a run that stopped waiting left nothing on the card.

Now everything a card shows comes from the run's log (`flow.run_state`). Lines for the dashboard: `WINDOW`, `STARTED`,
`PID`, `STAGE`, `READY {json}`, `ASK`, `BACK`, `APPLIED`, `ENDED {how, message, at}`, `QUEUED`, `RESUME`, `SEEN`.

| state | when | card |
|---|---|---|
| working | runs | stage, time, Stop generating |
| waiting | runs, the form is not open yet (login, captcha) | "Your turn", I sent it |
| ready | runs, page filled (or an email waits in the mail program) | what is left for you, I sent it |
| ask | the form is gone, or the run ended after filling it | Yes, I sent it / Not yet (runs) or No, resume it |
| failed | it ended before the form was filled | why, Try again |
| sent, stopped | thank-you page, or you stopped it | nothing after a reload |

`ApplicationWindows` reads the logs when the dashboard starts: a run that still works is taken over (Windows does not
rename a file that is open, so a log that cannot be renamed belongs to a running program), a run that waited in line
says so and is not started by itself. Logs from before the `PID` line are left alone.

## The day you applied
Before: jobs marked before `applied_at` existed got the day HIRETRON first saw them, which says nothing.
Now `applied_at` is NULL (not sent), a day or time, or `''` = sent, day unknown. It comes from the thank-you page, the
click on Mark applied / I sent it (the time the form disappeared), or a confirmation email. Other replies only prove
that it was sent. The side panel changes it (`/api/applied-date`).

## Interview cards
Before: the newest email with a next step or deadline won, so tasks that were long done stayed, a cancelled date
stayed, and join links were cut.

Now `mailwatch.open_items` walks through an application's emails from old to new. Each email says what it `ends`
(date, task, both); Claude gets the open date and tasks of every application with the request, so it can tell. Own replies
(Sent Items, read only, `mail.read_sent`) answer every request except a test. An offer or a rejection ends
everything. A call is over an hour after it began, a task a week after it was due. `link` keeps the whole join link or
nothing. A date set by hand is a row of its own (`kind` "manual"), so Undo only deletes that row.

New kinds: `my_reply` (never moves or makes a card) and `my_application` (an application sent by email: applied that day).

## Yes / No questions
Two checkboxes "Yes" and "No" are one question (`forms.fold_boxes`). Questions about the right to work are answered from
the profile only when the wording is clear (may work / needs a visa / without sponsorship); everything else stays with the
user.
