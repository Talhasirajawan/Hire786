"""The one-button flow: from a job link to a filled application waiting for the user's Submit.

This first part is pure and unit tested: which link or button leads to the application (Apply / Bewerben), which
moves a multi-page form on (Next / Weiter) and which names the final step (never clicked), how a thank-you page
looks, and the progress lines `main.py apply --auto` prints for the dashboard.

HIRETRON never sends an application. It clicks Next / Continue to move a form on, but only with everything the page
tries to send held back: a click that only shows the next step works, a click that would send the answers (on some
sites the last page's button says Continue) reaches nothing, and HIRETRON stops there for the user."""
import json
import os
import re
import time
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import quote

# Links from a job ad to its form. Never "Interessiert" (XING / StepStone send the profile to the recruiter with it).
_APPLY = re.compile(r"\bapply\b|bewerben|bewerbung starten|zur bewerbung|easy apply", re.I)
_SEND = re.compile(r"submit|\bsend\b|senden|absenden|abschicken", re.I)
_NEXT = re.compile(r"^(next|continue|weiter|fortfahren|review|überprüfen|ueberpruefen|nächste|naechste"
                   r"|save and continue|speichern und weiter|go to next)", re.I)
# The final step's words: a button that names one is never clicked, whatever else it says
_FINAL = re.compile(r"submit|\bsend\b|senden|absenden|abschicken|\bapply\b|bewerb|finish|abschlie|fertigstellen"
                    r"|confirm|bestätigen|bestaetigen|complete", re.I)
# What a page shows once an application is in, from certain to vague. "received": it says so. "thanks": it thanks for
# applying. "hint": it thanks for the interest, or has an address like /success. Job ads and form pages use such words
# too, so FormMemory counts only what was not there before the user sent the form.
_RECEIVED = re.compile(
    r"application (?:(?:has been|was|is|got) )?(?:now |already )?(?:successfully )?"
    r"(?:received|submitted|sent|delivered)\b"
    r"|we(?:['’]ve| have)? (?:successfully )?(?:got|received) your (?:\w+ )?"
    r"(?:application|submission|documents|details|cv|resume)\b"
    r"|you(?:['’]ve| have)? (?:now |already |just )?"
    r"(?:successfully applied|applied (?:for|to) (?:this|the) (?:job|role|position))\b"
    r"|bewerbung (?:(?:ist|wurde|haben wir) )?(?:bei uns )?(?:erfolgreich )?(?:bei uns )?"
    r"(?:eingegangen|eingereicht|übermittelt|übertragen|versendet|versandt|verschickt|gesendet|abgeschickt|abgesendet"
    r"|erhalten)\b"
    r"|wir haben (?:deine|ihre|eure) (?:bewerbung|bewerbungsunterlagen|unterlagen) (?:erfolgreich |gut )?"
    r"(?:erhalten|bekommen)\b"
    r"|erfolgreich beworben\b", re.I)
_THANKS = re.compile(
    r"thank(?:s|\s+you)(?:\s+so\s+much|\s+very\s+much)?\s+for\s+"
    r"(?:applying|(?:submitting\s+|sending\s+)?(?:us\s+)?your\s+(?:\w+\s+)?(?:application|submission))\b"
    r"|(?:dank|danke)(?:\s+\w+)?\s+für\s+(?:deine|ihre|eure|die)\s+(?:\w+\s+)?(?:bewerbung|bewerbungsunterlagen|unterlagen)\b"
    r"|bewerbung\s+(?:war\s+)?erfolgreich\b", re.I)
_INTEREST = re.compile(r"thank(?:s|\s+you)(?:\s+\w+){0,2}\s+for\s+your\s+interest"
                       r"|(?:dank|danke)\s+für\s+(?:dein|ihr|euer|das)\s+interesse", re.I)
_THANKS_URL = re.compile(r"thank|danke|success|confirmation|bestaetigung|bestätigung|submitted|/applied\b", re.I)
_MAIL_SENT = re.compile(r"message sent|nachricht (?:wurde )?gesendet|e-?mail (?:wurde )?(?:sent|gesendet)", re.I)
# "Once your application has been submitted ...", "every application received ...": not about this one, now
_NOT_THIS = re.compile(r"\b(?:once|after|when|if|until|before|as soon as|sobald|nachdem|wenn|falls|bis|bevor)\b"
                       r"|\b(?:each|every|any|all|no|an|per)\s*$", re.I)
# The site still wants something before the application is in
_UNFINISHED = re.compile(
    r"(?:confirm|verify|validate|bestätig\w*|verifizier\w*) (?:your |deine |ihre |die )?"
    r"(?:e-?mail|identity|account|identität|konto)"
    r"|(?:verification|confirmation|security|bestätigungs|sicherheits)[ -]?code|captcha"
    r"|something went wrong|try again|schiefgelaufen|erneut versuchen|versuche es erneut|fehler ist aufgetreten"
    r"|ist ein fehler aufgetreten", re.I)
_GONE = re.compile(
    r"nicht mehr verf(ü|ue)gbar|stelle nicht verf(ü|ue)gbar|nicht mehr aktiv|bereits besetzt|nicht mehr ausgeschrieben"
    r"|no longer (available|accepting applications|open)|(job|posting|position|vacancy) (has )?(expired|closed)"
    r"|this job has expired|position has been filled|job (is )?no longer", re.I)
GONE_CHARS = 1500  # where a "job is gone" notice sits: at the top, not in the "other jobs" list further down


def job_gone(text):
    """True when the page says the job ad is expired, filled or no longer available."""
    return bool(_GONE.search((text or "")[:GONE_CHARS]))


def _clean(text):
    return re.sub(r"\s+", " ", text or "").strip()


def is_apply_control(text, tag, in_form, type_):
    """A link or button that leads to the application (never one inside a form, never a submit button)."""
    t = _clean(text)
    if not t or len(t) > 40 or in_form or (type_ or "").lower() == "submit" or _SEND.search(t):
        return False
    return bool(_APPLY.search(t))


def is_next(text):
    """A button that may move a form on (Next / Continue / Weiter / Review), never one naming the final step."""
    t = _clean(text)
    return bool(_NEXT.search(t)) and not _FINAL.search(t)


def signs(text, addresses=()):
    """What says that an application went out: {(how sure, words)}, sure = "received" / "thanks" / "hint"."""
    text, found = re.sub(r"[^\S\n]+", " ", text or ""), set()
    for sure, words in (("received", _RECEIVED), ("thanks", _THANKS), ("hint", _INTEREST)):
        for m in words.finditer(text):
            sentence = re.split(r"[.!?\n]", text[max(0, m.start() - 200):m.start()])[-1]
            if not _NOT_THIS.search(sentence):
                found.add((sure, _clean(m.group(0)).lower()))
    for address in addresses:
        found |= {("hint", word.lower()) for word in _THANKS_URL.findall(address or "")}
    return found


def thank_you(url, text):
    return bool(signs(text, [url]))


def _questions(fields, files=True):
    return frozenset((f.get("kind") or "", f.get("label") or "") for f in fields or []
                     if files or f.get("kind") != "file")


class FormMemory:
    """What HIRETRON has seen of one application's form: its questions page by page, and which of the words that later
    say "sent" were there all along (in the job ad, on the form, in the address). verdict() tells from that what the
    page open now means."""

    def __init__(self, job=None, mail=False):
        job = job or {}
        self.mail = mail          # an email in the browser instead of a form
        self.pages = []           # the questions of every form page seen, the last one at the end
        self.asked = frozenset()  # all of them
        self.hosts = set()        # the sites of those pages
        self.frames = set()       # the sites of the frames the form sat in
        self.tab = None           # the tab with the form
        self.known = signs(job.get("description"), [job.get("url"), job.get("apply_url")])
        self.last = set()

    def _signs(self, now):
        if self.mail:
            return {("received", m.lower()) for m in _MAIL_SENT.findall(now.get("text") or "")}
        return signs(now.get("text"), [now["url"]] + [a for a in now.get("frames") or [] if _host(a) in self.frames])

    def _same_page(self, page, shown):
        return 2 * len(page & shown) > len(page)

    def see(self, now, sure=False, form=False):
        """A page of the form before anything is sent (`form`: also without fields HIRETRON can read). What it says is
        no news later. Words that turn up on it while the user works count as its own only when they were there the
        last time too: a page can say thanks while its form fades out."""
        found = self._signs(now)
        self.known |= found if sure else found & self.last
        self.last = found
        shown = _questions(now["fields"])
        if shown or form:
            self.pages = [p for p in self.pages if p and not self._same_page(p, shown)] + [shown]
            self.asked |= shown
            self.hosts.add(_host(now["url"]))
            self.frames |= {_host(f["frame_url"]) for f in now["fields"] if f.get("frame_url")}
            self.tab = now.get("tab")

    def verdict(self, now):
        """What the open page means:
        "form"     the form still shows (also its last page without questions, with the button that sends it)
        "next"     a page to fill: the form's next one, or its first one when none was open yet
        "sent"     the page says the application went out
        "asked"    it says so, but shows a form too or still wants something: only the user knows
        "gone"     the form is gone and nothing says why
        "waiting"  no form was open yet (HIRETRON waits for the user), or the email is not sent yet"""
        new = {sure for sure, _ in self._signs(now) - self.known}
        if self.mail:
            return "sent" if new else "waiting"
        fields, shown = now["fields"], _questions(now["fields"], files=False)
        if not self.pages:
            if looks_like_application(fields) and not login_page(now["url"]):
                return "next"
            return "asked" if new & {"received", "thanks"} else "waiting"
        there = any(self._same_page(p, _questions(fields)) for p in self.pages if p is self.pages[-1] or len(p) >= 3)
        fresh = shown - self.asked
        further = bool(fresh) and 2 * len(fresh) >= len(shown) and _host(now["url"]) in self.hosts
        sends = any(_SEND.search(b) for b in now.get("buttons") or [])
        unfinished = bool(_UNFINISHED.search(now.get("text") or ""))
        if "received" in new:
            return "asked" if there or further else "sent"
        if there:
            return "form"
        if "thanks" in new:
            return "asked" if further or sends or unfinished else "sent"
        if further:
            empty = any(not str(f.get("value") or "").strip() for f in fields if f.get("kind") not in ("checkbox", "radio"))
            return "next" if empty else "form"
        if sends:
            return "form"
        return "sent" if "hint" in new and not unfinished else "gone"


def last_stage(log):
    """An apply run as its log tells it: `window`, `pid`, `started`, `queued` (waits in line since), the last `stage`,
    `filling` (that stage came after the last READY report), `ready`, `ask` (since when the form is gone without a
    word, until it is BACK or HIRETRON filled another page), `applied`, how it `ended`, `seen` (the user closed the
    card's note about it)."""
    out = {}
    for line in (log or "").splitlines():
        line = line.strip()
        key, _, value = line.partition(": ")
        if key == "STAGE":
            out["stage"] = value
            if "ready" in out:
                out["filling"] = True
        elif key in ("READY", "ENDED"):
            try:
                out[key.lower()] = json.loads(value)
            except ValueError:
                continue
            if key == "READY":
                out.pop("ask", None)
                out.pop("filling", None)
        elif key in ("WINDOW", "PID") and value.isdigit():
            out[key.lower()] = int(value)
        elif key in ("ASK", "STARTED", "QUEUED"):
            out[key.lower()] = value
        elif line == "BACK":
            out.pop("ask", None)
        elif line in ("APPLIED", "SEEN", "RESUME"):
            out[line.lower()] = True
    return out


READING, WRITING = "Reading the job ad", "Writing CV and cover letter"  # the stages before there is a CV
# why a run ended before there was anything to send
_STOPPED_EARLY = {"closed": "The HIRETRON window was closed before the form was filled",
                  "timeout": "HIRETRON stopped waiting for you to open the form",
                  "queued": "HIRETRON was closed while this application waited in line",
                  None: "The run stopped before it was done"}


def run_state(log, alive):
    """last_stage plus `state`, what the job's card shows for its last run: "working", "waiting" (for the user to open
    the form), "ready" (filled: the user sends it), "ask" (did you send it?), "sent", "failed" (`message` says why),
    "stopped" (by the user) or "done" (nothing to send: the job is gone). It comes from the log alone, so it survives
    a reload of the page and a restart of the dashboard. `sent_at` (with "ask"): when it was sent, if it was.
    `resume`: trying again goes on with the CV already made."""
    run = last_stage(log)
    run["resume"] = bool(run.get("resume") or run.get("stage", READING) not in (READING, WRITING))
    ended, ready, ask = run.get("ended") or {}, run.get("ready"), run.get("ask")
    how, form = ended.get("how"), bool(ready and ready.get("form", True))
    if run.get("applied") or how == "sent":
        state = "sent"
    elif alive:
        state = "working" if not ready or run.get("filling") else "ask" if ask else "ready" if form else "waiting"
    elif how == "stopped":
        state = "stopped"
    elif how == "done":
        state = "ready" if form else "done"  # filled: an email the user sends from their mail program
    elif form and how != "error":
        state = "ask"
    else:
        state = "failed"
        run["message"] = ended.get("message") or _STOPPED_EARLY["queued" if run.get("queued") else how]
    if state == "ask":  # the form was gone since, else still there when HIRETRON stopped looking
        run["sent_at"] = ask or ended.get("at") or ready.get("at") or ""
    return {**run, "state": state}


def applied_note(when, folder=""):
    """The line in the job's notes once its application is sent."""
    day = datetime.fromisoformat(when).astimezone().date().isoformat()
    return f"Applied {day} via HIRETRON." + (f" Files: {folder}" if folder else "")


# ============================================================================ the live flow (HIRETRON browser)
# Clickable things on the page: links, buttons, role=button. Marks them so Python can click the one it picked.
_CONTROLS_JS = r"""(attr) => {
  document.querySelectorAll('[' + attr + ']').forEach(e => e.removeAttribute(attr));
  const out = [];
  const els = document.querySelectorAll('a, button, input[type=button], input[type=submit], [role=button]');
  let i = 0;
  for (const el of els) {
    if (!el.getClientRects().length || getComputedStyle(el).visibility === 'hidden') continue;
    const text = (el.innerText || el.value || el.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
    if (!text) continue;
    el.setAttribute(attr, String(i));
    out.push({i: i++, text, tag: el.tagName.toLowerCase(), in_form: !!el.closest('form'),
              type: (el.getAttribute('type') || '').toLowerCase()});
  }
  return out;
}"""
_COOKIE_REJECT = re.compile(r"^(reject all|alle ablehnen|ablehnen|decline( all)?|only necessary|nur notwendige"
                            r"|nur erforderliche|necessary only|nur essenzielle)", re.I)
MAX_HOPS = 4
READY_MESSAGE = "Application filled – ready to submit. Check it in the HIRETRON window, then submit it yourself."
MAX_PAGES = 8
SEND_HELD = ("The button on this page tries to send your answers to the site, so HIRETRON stopped here: check the "
             "page, then click it yourself (HIRETRON fills the next page).")
SENT_HELD = ("The page says the application went out, but HIRETRON held back everything the click tried to send: "
             "check the page in the HIRETRON window.")
APPLY_HELD = ("The Apply button tries to send your profile to the site, so HIRETRON did not click it. Click it "
              "yourself if you want to apply: HIRETRON fills the form that opens.")
OPEN_IT = " If you open the form in the HIRETRON window, HIRETRON fills it."
ASK_AFTER = 12       # seconds the form is gone without a word before the card asks "Did you send it?"
WAIT_FOR_FORM = 600  # seconds a run keeps its window while it waits for the user to log in or open the form
_SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


# What a page or a frame shows: its text and the buttons that can be clicked
_LOOK_JS = r"""() => {
  const buttons = [...document.querySelectorAll('button, input[type=submit], input[type=button], [role=button]')]
    .filter(e => !e.disabled && e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden')
    .map(e => (e.innerText || e.value || e.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim());
  return {text: document.body ? document.body.innerText.slice(0, 60000) : '', buttons: buttons.filter(Boolean)};
}"""


def look(page):
    """What the open page shows now, its frames included (a form can sit in one), for FormMemory."""
    from .browser import tab_id
    fields, texts, buttons = forms_module().scan(page), [], []
    for frame in page.frames:
        try:
            got = frame.evaluate(_LOOK_JS)
        except Exception:  # a frame that is gone; the page itself between two pages: the caller looks again
            if frame == page.main_frame:
                raise
            continue
        texts.append(got["text"])
        buttons += got["buttons"]
    return {"tab": tab_id(page), "url": page.url, "frames": [f.url for f in page.frames if f != page.main_frame],
            "text": "\n".join(texts), "fields": fields, "buttons": buttons}


def _work_in(browser, page):
    """HIRETRON goes on in this tab, even when the user looks at another one meanwhile."""
    from .browser import tab_id
    browser.tab = tab_id(page)


def _controls(page, attr):
    try:
        return page.evaluate(_CONTROLS_JS, attr)
    except Exception:
        return []


def _click(page, attr, i):
    page.locator(f'[{attr}="{i}"]').first.click(timeout=10000)
    page.wait_for_timeout(2500)


def _held_click(page, attr, i, seen, settle=15.0, quiet=2.0):
    """Click a control with everything the window tries to send held back: requests other than GET / HEAD /
    OPTIONS never reach a site. Waits until the page shows a step whose form is not in `seen` (signatures), or
    until nothing happened for `quiet` seconds (at most `settle`). Returns (moved, held): the page moved on; the
    addresses the click tried to send to."""
    held, last = [], [time.time()]

    def guard(route):
        last[0] = time.time()
        if route.request.method.upper() in _SAFE_METHODS:
            route.continue_()
        else:
            held.append(route.request.url)
            route.abort()
    context = page.context
    context.route("**/*", guard)
    cdp = None
    try:
        try:  # a service worker would send past the guard: requests go to the network directly meanwhile
            cdp = context.new_cdp_session(page)
            cdp.send("Network.enable")
            cdp.send("Network.setBypassServiceWorker", {"bypass": True})
        except Exception:
            cdp = None
        page.locator(f'[{attr}="{i}"]').first.click(timeout=10000)
        start, moved = time.time(), False
        while time.time() - start < settle:
            page.wait_for_timeout(250)
            try:
                sig = page_signature(forms_module().scan(page))
            except Exception:  # between two pages
                continue
            if sig not in seen:
                moved = True
                page.wait_for_timeout(1000)  # what the new step sends at once is held back too
                break
            if time.time() - last[0] >= quiet:
                break
        return moved, held
    finally:
        context.unroute("**/*", guard)
        if cdp:
            try:
                cdp.send("Network.setBypassServiceWorker", {"bypass": False})
                cdp.detach()
            except Exception:
                pass


def move_on(browser, seen, memory):
    """Click the open form's Next / Continue with everything it tries to send held back. Returns "moved" (the next
    step shows), "held" (the click tried to send the answers: the user clicks), "stuck" (nothing changed: something
    on the page needs the user), "none" (no such button), "sent_held" (the page says sent; nothing reached the
    site) or "sent" (the page says sent although nothing could be sent)."""
    forms = forms_module()
    with browser.page() as page:
        fields = forms.scan(page)
        seen.add(page_signature(fields))
        in_form = any(f.get("in_form") for f in fields)  # then the button must belong to that form
        nxt = next((c for c in _controls(page, "data-hiretron-next")
                    if is_next(c["text"]) and (c["in_form"] or not in_form)), None)
        if nxt is None:
            return "none"
        try:
            moved, held = _held_click(page, "data-hiretron-next", nxt["i"], seen)
        except Exception:
            return "none"
        try:
            now = look(page)
            means = memory.verdict(now)
        except Exception:
            means = ""
        if held and means in ("sent", "asked"):  # not true: nothing reached the site
            memory.see(now, sure=True)
            return "sent_held"
        if means == "sent":
            return "sent"
        if moved:
            return "moved"
        return "held" if held else "stuck"


def _dismiss_cookies(page):
    """Decline a cookie banner if there is one (it would block clicks); declining shares the least data."""
    for c in _controls(page, "data-hiretron-cookie"):
        if _COOKIE_REJECT.search(c["text"]):
            try:
                _click(page, "data-hiretron-cookie", c["i"])
            except Exception:
                pass
            return


IDENTITY = {"first_name", "last_name", "full_name", "email", "phone"}


def looks_like_application(fields):
    """An application form: a file upload, or at least two of name / email / phone."""
    from . import forms
    return any(f["kind"] == "file" for f in fields) or sum(forms.classify(f) in IDENTITY for f in fields) >= 2


_LOGIN = re.compile(r"accounts\.google\.|/(login|signin|sign-in|log-in|anmelden|registrieren|register|authenticate)\b",
                    re.I)


def login_page(url):
    """A sign-in or registration page (the site wants an account before it shows the application)."""
    return bool(_LOGIN.search(url or ""))


def _login_note(url):
    from urllib.parse import urlsplit
    host = (urlsplit(url).hostname or "this site").replace("www.", "")
    return (f"{host} wants you to log in first. Log in in the HIRETRON window (it remembers it), then open the "
            f"application form: HIRETRON fills it.")


def _follow(page, target):
    """Go where an Apply control leads. A link is followed by its address, so a site script that catches the click
    (Adzuna's email box, for example) cannot stop it; a button is clicked, and a new tab it opens is used."""
    loc = page.locator(f'[data-hiretron-apply="{target["i"]}"]').first
    href = loc.evaluate("el => (el.tagName === 'A' && /^(https?|file):/.test(el.href)) ? el.href : ''")
    if href:
        page.goto(href, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(2500)
        return
    before = len(page.context.pages)
    seen = {page_signature(forms_module().scan(page))}
    moved, held = _held_click(page, "data-hiretron-apply", target["i"], seen, settle=6.0)
    if len(page.context.pages) > before:
        page.context.pages[-1].bring_to_front()
    elif held and not moved:
        return APPLY_HELD
    return ""


def _has_form(page):
    from . import forms
    return looks_like_application(forms.scan(page))


def go_to_form(browser):
    """Click through to the application form (Apply / Bewerben, new tabs included).
    Returns (True, "") when a form is open, else (False, why) - why is "" when no form was found."""
    for _ in range(MAX_HOPS):
        with browser.page() as page:
            if login_page(page.url):
                return False, _login_note(page.url)
            _dismiss_cookies(page)
            if _has_form(page):
                return True, ""
            target = next((c for c in _controls(page, "data-hiretron-apply")
                           if is_apply_control(c["text"], c["tag"], c["in_form"], c["type"])), None)
            if target is None:
                return False, ""
            before = len(page.context.pages)
            try:
                why = _follow(page, target)
            except Exception:
                return False, ""
            if len(page.context.pages) > before:  # the form opened in a new tab
                _work_in(browser, page.context.pages[-1])
            if why:
                return False, why
    with browser.page() as page:
        if login_page(page.url):
            return False, _login_note(page.url)
        return _has_form(page), ""


def page_signature(fields):
    """What tells one form page from another: its questions (files left out: the same upload can sit on every
    page)."""
    return tuple(sorted((f.get("kind") or "", f.get("label") or "") for f in fields or [] if f.get("kind") != "file"))


def _host(url):
    from urllib.parse import urlsplit
    return (urlsplit(url or "").hostname or "").lower()


def build_eml(to, subject, body, attachments):
    """An unsent email (opens as a draft in Outlook / Windows Mail) with the PDFs attached."""
    msg = EmailMessage()
    msg["To"], msg["Subject"], msg["X-Unsent"] = to, subject, "1"
    msg.set_content(body)
    for path in attachments:
        path = Path(path)
        msg.add_attachment(path.read_bytes(), maintype="application", subtype="pdf", filename=path.name)
    return msg.as_bytes()


def email_application(browser, folder, application):
    """Gmail compose in the HIRETRON window with both PDFs attached; else a draft in the default mail program."""
    from .run import pdf_paths
    pdfs = [p for p in pdf_paths(folder).values() if p]
    to, subject, body = application.get("email", ""), application.get("subject", ""), application.get("body", "")
    url = (f"https://mail.google.com/mail/?view=cm&fs=1&to={quote(to)}&su={quote(subject)}&body={quote(body)}")
    try:
        browser.open_url(url)
        with browser.page() as page:
            page.wait_for_timeout(4000)
            if "accounts.google.com" not in page.url:
                page.locator("input[type=file]").first.set_input_files([str(p) for p in pdfs], timeout=15000)
                return {"filled": [{"label": "Email to " + to, "source": "claude", "value": subject}], "left": [],
                        "message": "Email ready in Gmail with your CV and cover letter attached. Check it, then "
                                   "click Send yourself."}
    except Exception:
        pass
    draft = Path(folder) / "application.eml"  # opens outside the HIRETRON window: nothing to watch there
    draft.write_bytes(build_eml(to, subject, body, pdfs))
    if os.name == "nt":
        os.startfile(str(draft))  # noqa: S606 (the user's own draft)
    return {"filled": [{"label": "Email draft to " + to, "source": "claude", "value": subject}], "left": [],
            "draft": True,
            "message": "Email draft opened in your mail program with your CV and cover letter attached (Gmail was not "
                       "signed in). Check it, then click Send yourself."}


def _where_it_is(browser, memory):
    """(what it means, what it shows) for the tab with the form; once the form is gone from it, or before there is
    one, also for the tab the user has in front: the site may go on in a new tab. Other pages in front (mail, an
    account page) only count on the form's own site. Raises BrowserError when the form's tab is closed."""
    from .browser import INTERNAL, NOT_RUNNING, BrowserError, tab_id
    with browser.tabs() as tabs:
        own = next((t for t in tabs if tab_id(t) == browser.tab), tabs[0]) if browser.tab else tabs[0]
        now = look(own)
        means = memory.verdict(now)
        if means not in ("gone", "waiting") or memory.mail:
            return means, now
        if own is not tabs[0]:
            front = look(tabs[0])
            there = memory.verdict(front)
            if there in ("form", "next") or (there in ("sent", "asked") and _host(front["url"]) in memory.hosts):
                browser.tab = front["tab"]
                return there, front
    if now["url"].startswith(INTERNAL) or (memory.tab and now["tab"] != memory.tab):
        raise BrowserError(NOT_RUNNING)
    return means, now


def watch_for_thank_you(browser, seconds=1800, every=3, on_fields=None, fill_next_page=None, memory=None, say=None,
                        ask_after=ASK_AFTER):
    """Wait until the user has sent the application. Returns "sent" (the page says so), "closed" (its tab or the
    window) or "timeout". `memory`: the FormMemory of the pages filled so far; without one, the page open now is the
    form. on_fields(fields) gets the form's fields on every look (to keep what the user types). fill_next_page():
    called when the user moved on to a page to fill, or opened the form HIRETRON could not reach (for that it waits at
    most WAIT_FOR_FORM); HIRETRON itself never moves a form on here. say("ASK: <time>") when the form has been gone
    for `ask_after` seconds and nothing says why, say("BACK") when it shows again."""
    from ..core import now_iso
    from .browser import BrowserError
    say = say or (lambda line: None)
    start = memory is None
    memory = memory or FormMemory()

    def limit():
        return time.time() + (seconds if start or memory.pages or memory.mail else min(seconds, WAIT_FOR_FORM))
    deadline, closed, gone_since, asked, next_page = limit(), 0, None, False, None
    while True:
        means = ""
        try:
            means, now = _where_it_is(browser, memory)
            closed = 0
        except BrowserError:
            closed += 1  # Edge can be too busy to answer once
            if closed >= 3:
                return "closed"
        except Exception:  # between two pages: look again
            pass
        if means and start:
            memory.see(now, sure=True, form=True)
            means, start = "form", False
        if means == "sent":
            return "sent"
        if means in ("form", "next") and on_fields:
            on_fields(now["fields"])
        if means == "next" and fill_next_page:
            page = page_signature(now["fields"])
            if page == next_page:  # still there at the second look: not a page that only passes by
                memory.see(now, sure=True)
                fill_next_page()
                deadline, gone_since, asked, next_page = limit(), None, False, None
                continue
            next_page = page
        elif means:
            next_page = None
        if means in ("form", "waiting"):
            if means == "form":
                memory.see(now)
            gone_since = None
            if asked:
                say("BACK")
                asked = False
        elif means in ("gone", "asked"):
            gone_since = gone_since or time.time()
            if not asked and time.time() - gone_since >= ask_after:
                say("ASK: " + now_iso())
                asked = True
        if time.time() >= deadline:
            return "timeout"
        time.sleep(min(every, max(0.2, deadline - time.time())))


AGENT_REASONS = {"no answer", "choice", "could not fill"}  # what a browser agent can still do


def claude_module():
    from . import claude
    return claude


def forms_module():
    from . import forms
    return forms


def needs_agent(report, found, note):
    """Hand over to the Claude agent: no form was found (and no login is needed), or fields the script could not
    answer are left. Consent, personal and file fields are the user's anyway."""
    if note:
        return False
    if not found or report.get("custom"):
        return True
    return any(x.get("reason") in AGENT_REASONS for x in report.get("left") or [])


def _mcp_config(path, port):
    server = ["@playwright/mcp@latest", "--cdp-endpoint", f"http://127.0.0.1:{port}"]
    spec = {"command": "cmd", "args": ["/c", "npx", "-y"] + server} if os.name == "nt" else \
        {"command": "npx", "args": ["-y"] + server}
    Path(path).write_text(json.dumps({"mcpServers": {"playwright": spec}}), encoding="utf-8")


def agent_finish(report, *, job, facts, files, cfg, port, claude_run=None):
    """Let Claude finish the open application as a browser agent (Playwright over the HIRETRON window's debugging
    port). Returns the report with the agent's work merged in."""
    import shutil
    import tempfile

    from . import run
    claude = claude_module()
    contact = {k: facts.get(k) for k in ("name", "email", "phone", "city", "location", "linkedin", "github",
                                          "portfolio", "availability", "residence_permit", "relocation")
               if facts.get(k)}
    request = json.dumps({
        "job": {"title": job.get("title") or "", "company": job.get("company") or ""},
        "applicant": {**contact, **{k: facts.get(k) for k in ("headline", "summary", "work", "education", "skills",
                                                              "languages", "certifications") if facts.get(k)}},
        "files": {k: str(v) for k, v in (files or {}).items() if v},
        "found_via": forms_module().found_via(job.get("source")),
        "fields_left": [{"label": x["label"], "reason": x["reason"]} for x in report.get("left") or []
                        if x.get("reason") in AGENT_REASONS],
    }, ensure_ascii=False, indent=1)
    paths = [Path(v) for v in (files or {}).values() if v]
    folder = paths[0].parent if paths else None
    tmp = Path(tempfile.mkdtemp(prefix="hiretron_agent_"))
    mcp = tmp / "mcp.json"
    _mcp_config(mcp, port)
    s = run.settings(cfg)
    try:
        answer = (claude_run or claude.run)(request, model=s["model"], effort=s["effort"],
                                            timeout=max(600, 2 * int(s["timeout_seconds"])),
                                            workdir=tmp / "claude", system=claude.agent_system_prompt(),
                                            schema=claude.AGENT_SCHEMA, mcp_config=mcp,
                                            allowed_tools=["mcp__playwright"], cwd=folder)
    except claude.ClaudeError as e:
        return {**report, "message": f"{report.get('message', '')} Claude could not finish the form: {e}".strip()}
    finally:
        shutil.rmtree(tmp / "claude", ignore_errors=True)
    result = answer.get("content") or {}
    norm = forms_module().answers.normalize
    done = {norm(f["label"]) for f in report.get("filled") or []}  # the script did these; the agent re-reports them
    merged = {**report,
              "filled": list(report.get("filled") or []) + [{"label": l, "source": "claude agent", "value": ""}
                                                            for l in result.get("filled") or [] if norm(l) not in done],
              "left": [x for x in result.get("left") or [] if norm(x.get("label", "")) not in done],
              "agent_status": result.get("status", ""), "agent_note": result.get("note", "")}
    return merged


def _write_answers(folder, report, resumed=False, heading="Resumed"):
    lines = [f"{f['label']}: {f.get('value', '')} ({f['source']})" for f in report["filled"]]
    lines += [f"{f['label']}: [left for you: {f['reason']}]" for f in report["left"]]
    path = Path(folder) / "form_answers.txt"
    if resumed and path.is_file():  # Resume and later pages add to what the first run filled
        with path.open("a", encoding="utf-8") as f:
            f.write(f"\n{heading} " + time.strftime("%Y-%m-%d %H:%M") + ":\n" + "\n".join(lines) + "\n")
    else:
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _with_model(cfg, model):
    """The model picked for this job also answers the form questions and finishes the form."""
    return {**(cfg or {}), "applier": {**((cfg or {}).get("applier") or {}), "model": model}} if model else cfg


_STOP_NOTES = {"held": SEND_HELD, "sent_held": SENT_HELD,
               "sent": "The page says the application was sent: check it in the HIRETRON window."}


def _agent_page(report, *, job, cfg, profile_dir, folder, browser, claude_run, out):
    """The Claude agent finishes the open page (it never moves a form on or sends it). Returns (report, stop)."""
    from . import profile as profiles
    from . import run
    out("STAGE: Claude is finishing the form")
    report = agent_finish(report, job=job, facts=profiles.facts(profiles.load(profile_dir)),
                          files=run.pdf_paths(folder), cfg=cfg, port=browser.port, claude_run=claude_run)
    status = report.get("agent_status")
    if status in ("login", "captcha", "no_form", "stuck"):
        report["message"] = {"login": "The site wants you to log in first. Log in in the HIRETRON window, then "
                                      "open the application form: HIRETRON fills it.",
                             "captcha": "A captcha needs you in the HIRETRON window.",
                             }.get(status, report.get("agent_note") or report.get("message", ""))
        return report, True
    return report, False


def _remember(browser, memory, **kw):
    """Note the open page in the FormMemory before HIRETRON or the user changes it, and go on working in its tab."""
    from .browser import BrowserError
    try:
        with browser.page() as page:
            memory.see(look(page), sure=True, **kw)
            _work_in(browser, page)
    except BrowserError:
        raise
    except Exception:  # between two pages: the wait for Submit looks again
        pass


def _fill_form(browser, folder, *, job, cfg, profile_dir, data_dir, claude_run, out, navigate=True,
               stage="Filling the form", memory=None):
    """Click through to the application form (navigate: from a job ad), then page by page: fill it, let the Claude
    agent finish what is left on it, click Next / Continue with everything the click tries to send held back.
    Stops where a click would send the answers, where nothing moves on, or at the final step: those are the
    user's."""
    from . import run
    memory = memory or FormMemory(job)
    found, note = go_to_form(browser) if navigate else (True, "")
    out(f"STAGE: {stage}")
    agent = run.settings(cfg).get("agent", True)
    if not found:
        report = {"filled": [], "left": [],
                  "message": note or "No application form found: the ad may ask you to apply another way. The "
                                     "CV and cover letter are ready in the folder." + OPEN_IT}
        if agent and needs_agent(report, found, note):
            report, _ = _agent_page(report, job=job, cfg=cfg, profile_dir=profile_dir, folder=folder,
                                    browser=browser, claude_run=claude_run, out=out)
            if report["filled"]:  # the agent found a form HIRETRON cannot read
                _remember(browser, memory, form=True)
        return report
    forms = forms_module()
    report, seen = {"filled": [], "left": [], "message": "", "custom": 0}, set()
    for n in range(MAX_PAGES):
        if n:
            out(f"STAGE: {stage} (page {n + 1})")
        _remember(browser, memory)
        page = forms.fill_open_page(browser, job=job, cfg=cfg, profile_dir=profile_dir, data_dir=data_dir,
                                    claude_run=claude_run)
        stop = page["message"].startswith(("HIRETRON does not", forms.NO_FORM))
        if agent and not stop and needs_agent(page, True, ""):
            page, stop = _agent_page(page, job=job, cfg=cfg, profile_dir=profile_dir, folder=folder,
                                     browser=browser, claude_run=claude_run, out=out)
        report["filled"] += page["filled"]
        report["left"] += page["left"]
        report["message"], report["custom"] = page["message"], page.get("custom", 0)
        for k in ("agent_status", "agent_note"):
            if k in page:
                report[k] = page[k]
        if stop:
            break
        step = move_on(browser, seen, memory)
        if step != "moved":
            if step in _STOP_NOTES:
                report["note"] = _STOP_NOTES[step]
            break
    return report


def _ready_message(report):
    if report["filled"] and not report["message"].startswith("HIRETRON does not") and "Email" not in report["message"]:
        needs = len(report["left"])
        report["message"] = READY_MESSAGE + (f" {needs} field(s) need you." if needs else "")
    if report.get("note"):
        report["message"] = f"{report['message']} {report['note']}".strip()


def _ready_and_wait(report, browser, folder, *, url, data_dir, out, watch_seconds, memory, gone=False, resumed=False,
                    refill=None):
    """Print the READY report, keep the answers in the folder, then wait until the user has sent the application and
    save the answers they typed. refill(stage): fills a page the user moved on to, or the form they opened, meanwhile
    (READY again); every button that moves the form on or sends it is the user's. report["ended"] says how the wait
    ended: "sent", "closed", "timeout" (watch_for_thank_you), or "done" when there is nothing to wait for."""
    from ..core import now_iso
    _ready_message(report)
    if gone:
        report["message"] = "The job page says this job is no longer available. " + report["message"]
    _write_answers(folder, report, resumed)
    report.update(folder=str(folder), url=url)

    def ready(page):  # form: False while HIRETRON waits for the user to open it
        out("READY: " + json.dumps({**{k: page[k] for k in ("message", "filled", "left")}, "folder": str(folder),
                                    "form": bool(memory.pages or memory.mail or page.get("draft")),
                                    "at": now_iso()}, ensure_ascii=False))
    ready(report)

    report["applied"], report["ended"] = False, "done"
    if not watch_seconds or report.get("draft") or (gone and not report["filled"]):
        return report
    tracker = forms_module().AnswerTracker()
    said = [report["message"]]

    def fill_next_page():
        first = len(memory.pages) == 1 and not report["filled"]  # the form the user opened
        try:
            more = refill("Filling the form" if first else "Filling the next page")
            with browser.page() as page:
                tracker.restart(forms_module().scan(page))  # what HIRETRON filled is not the user's answer
        except Exception as e:  # the window closed, Claude failed: the user finishes the page
            out(f"Could not fill the next page: {e}")
            return
        _ready_message(more)
        if not more["filled"] and more["message"] == said[0]:  # the same note again: a site it does not fill
            return
        said[0] = more["message"]
        _write_answers(folder, more, True, heading="Next page")
        report["filled"] += more["filled"]
        report["left"] = more["left"]
        ready(more)

    def typed():
        """The answers the user typed, kept for the next form."""
        saved = forms_module().save_user_answers(data_dir, tracker.answers())
        if saved:
            out(f"Saved {saved} answer(s) you typed, for the next form.")

    def say(line):
        if line.startswith("ASK"):  # most likely sent: the card's "Yes" ends this run
            typed()
        out(line)
    report["ended"] = watch_for_thank_you(browser, seconds=watch_seconds, on_fields=tracker.see, memory=memory,
                                          fill_next_page=fill_next_page if refill else None, say=say)
    report["applied"] = report["ended"] == "sent"
    if report["applied"]:
        typed()
        out("APPLIED")
    return report


def _resume_here(browser):
    """Where Resume goes on: the tab in front when it shows form fields, else another tab of this job that does, else
    the tab in front. Returns True when HIRETRON has to click through to the form first (a job ad is open)."""
    scan = forms_module().scan
    with browser.tabs() as tabs:
        for page in tabs:
            try:
                fields = scan(page)
            except Exception:  # between two pages
                continue
            if fields:
                page.bring_to_front()
                _work_in(browser, page)
                return False
        now = look(tabs[0])
        if {sure for sure, _ in signs(now["text"])} & {"received", "thanks"}:  # its Apply buttons are other jobs'
            raise ValueError("The page open in the HIRETRON window says an application was sent. If it is this one, "
                             "mark the job as applied; else open the job there and click Resume again")
        _work_in(browser, tabs[0])
        return True


def resume_flow(job, *, cfg, profile_dir, data_dir, browser=None, model=None, claude_run=None, out=print,
                watch_seconds=1800):
    """Resume: fill what is missing on the page open in the HIRETRON window (one the first run missed, or a later
    one) and on every page after it, let the Claude agent finish, then wait for Submit. With the window or the job's
    tab closed, the job page opens again. Uses the job's application folder: no new CV or cover letter."""
    from . import claude, run
    from .browser import BrowserError, HiretronBrowser
    folder = run.folder(job.get("id"), data_dir)
    if not folder:
        raise ValueError("This job has no application yet: click Generate application first")
    cfg = _with_model(cfg, model)
    browser = browser or HiretronBrowser(cfg, data_dir)
    url = job.get("apply_url") or job.get("url") or ""
    if hasattr(browser, "begin"):
        browser.begin(job.get("id"))
    take_logins = getattr(browser, "take_logins", None)
    if take_logins:  # window 2 and up: log in like window 1 before moving on to the next pages
        take_logins()
    try:  # a form page (any later page of it too) is filled where it is; from a job ad, click through to the form
        navigate = _resume_here(browser)
    except BrowserError:
        out("STAGE: Opening the job page")
        browser.open_url(url)
        navigate = True
    memory = FormMemory(job)
    fill = dict(job=job, cfg=cfg, profile_dir=profile_dir, data_dir=data_dir, claude_run=claude_run or claude.run,
                out=out, memory=memory)
    report = _fill_form(browser, folder, navigate=navigate, **fill)
    return _ready_and_wait(report, browser, folder, url=url, data_dir=data_dir, out=out, watch_seconds=watch_seconds,
                           memory=memory, resumed=True,
                           refill=lambda stage: _fill_form(browser, folder, navigate=False, stage=stage, **fill))


def run_flow(job, *, cfg, profile_dir, data_dir, browser=None, model=None, lang=None, claude_run=None,
             compile=None, out=print, watch_seconds=1800, on_description=None):
    """Generate application, all of it: full ad -> CV + letter -> form or email filled -> wait for Submit.
    Prints STAGE / READY / APPLIED lines through `out`. Returns the READY report (plus "applied")."""
    from . import build, claude, run
    from .browser import HiretronBrowser
    cfg = _with_model(cfg, model)
    browser = browser or HiretronBrowser(cfg, data_dir)
    url = job.get("apply_url") or job.get("url") or ""
    if hasattr(browser, "begin"):
        browser.begin(job.get("id"), fresh=True)

    out(f"STAGE: {READING}")
    gone = False
    if url.lower().startswith(("http://", "https://", "file:")):
        browser.open_url(url)
        try:
            page = browser.read_page()
            text = page["text"].strip()
            gone = job_gone(text)
            if gone:  # an expired page with a list of other jobs is not the ad: keep the stored one
                out("The job page says this job is no longer available: using the stored ad.")
            elif len(text) >= 300 and len(text) > len(job.get("description") or ""):
                job = {**job, "description": text[:12000]}
                if on_description:
                    on_description(job["description"])
        except Exception:
            pass

    out(f"STAGE: {WRITING}")
    folder = run.generate(job, cfg=cfg, profile_dir=profile_dir, data_dir=data_dir, model=model, lang=lang,
                          claude_run=claude_run or claude.run, compile=compile or build.compile_tex)
    record = run.load(job.get("id"), data_dir) or {}
    application = (record.get("content") or {}).get("application") or {}

    fill = dict(job=job, cfg=cfg, profile_dir=profile_dir, data_dir=data_dir, claude_run=claude_run or claude.run,
                out=out)
    refill = None  # an email: nothing to fill on later pages
    if application.get("method") == "email" and application.get("email"):
        out("STAGE: Preparing the email")
        memory = FormMemory(mail=True)
        report = email_application(browser, folder, application)
        if not report.get("draft"):
            _remember(browser, memory)
    else:
        out("STAGE: Opening the application form")  # from the ad page already open (no second tab)
        if url.lower().startswith(("http://", "https://", "file:")) and not browser.is_running():
            out("The HIRETRON window was closed while Claude wrote: opening the job ad again.")
            browser.open_url(url)
        memory = fill["memory"] = FormMemory(job)
        report = _fill_form(browser, folder, **fill)
        refill = lambda stage: _fill_form(browser, folder, navigate=False, stage=stage, **fill)  # noqa: E731
    return _ready_and_wait(report, browser, folder, url=url, data_dir=data_dir, out=out, memory=memory,
                           watch_seconds=watch_seconds, gone=gone, refill=refill)
