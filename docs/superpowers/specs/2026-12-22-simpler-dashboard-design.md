# Simpler dashboard

**Why.** The page had eight menu items, about 370 buttons on the Jobs page, 14 filters in the sidebar, two scores and
the language twice on every card. The one thing that decides whether an application has a chance, how fresh the job is,
was grey 12 px text. The user asked for fewer fields and buttons, merged pages, better filters and one look everywhere;
then: time stands out first, newest on top, Generate application is the main button, Open posting the second.

**Goals.** See the newest jobs at a glance, apply in one click, one look on every page.
**Not goals.** New features, a build step, a new brand (dark / light theme and the orange stay). No feature or data is lost.

## Approaches
1. **List with the job on the right (chosen).** Triage without losing the place in the list. Biggest change.
2. Same layout, tidied: cards stay tall, details still open inside the list.
3. One job at a time: fastest triage, poor for searching and comparing.

## Pages (8 -> 4)
| page | holds |
|---|---|
| Jobs | lists To review / Saved / Applied / Not a fit / All jobs; Working student = a filter; Manual apply = "Add job link" dialog |
| Pipeline | applied, interview, offer, rejected; a card opens the same side panel (status buttons, emails, notes, Resume) |
| Activity | tabs Runs, Filter Review, Statistics |
| Settings | tabs Search (with exclusions), Sources (with company pages and auto-run), Scoring, My profile |

Stored page names of the old version open the page that holds their content now (`MOVED` in app.js).

## Job tile
Left: the age block, the only strong color on a tile. `3 h` / `Today` / `4 days` plus the time or date.
Under 24 hours solid green, up to 3 days soft green, up to 7 days grey, older only an outline.
Middle: title, company, place, work mode, level, "Listed on" (all portals, first the one Open posting opens; since
2026-12-24, also on the Pipeline cards), the AI's reason in one line; chips only for exceptions (German
required, closed, maybe not QA, status in All jobs). Right: one number, the AI fit (the rules score until it is ranked).
Buttons: **Generate application** (orange), **Open posting** (outline), then Save, Mark applied, Not a fit as plain
buttons (since 2026-12-24; two icons before, and Mark applied only in the side panel). The side panel shows these three
only where the tile is not beside it: on the Pipeline page and in a narrow window. A job that was sent has no Generate
application on its tile. A job at an employer you applied to says so in amber; the same title asks before it starts
(`applied_before`, `sent_already` in web.py). So does a copy of the job under another employer name: the same title and
70 % of the ad text in common, or a similar title and 85 % (measured on 57 applications: real copies had 0.71 to 1.0,
other jobs with the same title at most 0.69, with a similar title at most 0.77).
Everything else is in the side panel. The list has day headings and is sorted newest first.

## Two columns (added 2026-12-23)
While no job is open the tiles stand in two columns, never three: the right half of a full-width tile was empty and only
three jobs fitted on the screen. Order is left to right, then down; day headings go across; tiles in a row have the same
height, so their buttons line up. One column beside an open job and when a tile would be narrower than 560 px. Opening
or closing a job keeps its tile where it was on the screen (`togglePanel`).

## Filters
Language (changed 2026-12-23): the AI's answer first, the rules only for jobs it has not read (`ENGLISH` in web.py), as
the tags do. "English OK" includes "German is a plus", also in To review.
One row: search, work mode, level, posted, fit, language, "More filters" (source, skills, switches). Active filters show
as chips with a remove button. To review starts with English OK and without jobs the AI says are not QA; the other
lists start unfiltered (`LISTS`).
Added 2026-12-27: To review also starts with fit 50+ and the last 14 days (9 of 194 jobs that day; about 80 % of the
rated jobs applied to had a fit of 50 or more). Both show as chips, one click opens each; the tab counts what the list
starts with, the line above the list says "9 of 194 jobs". The fit filter replaced "Minimum score" (the rules' points).

## Status changes
A tile leaves the list in place, the next job opens, the message has Undo. Moving a job back to New or Saved clears
`applied_at`, so a mistaken "Mark applied" does not leave it in the Pipeline.

## Look
One button shape, one tile, one tab bar, one chip on every page; radius 8 px for controls, 12 px for tiles; sentence case.
