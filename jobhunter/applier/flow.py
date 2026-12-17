"""The one-button flow: from a job link to a filled application waiting for the user's Submit.

This first part is pure and unit tested: which link or button leads to the application (Apply / Bewerben), which
moves a multi-page form on (Next / Weiter) and which would submit it (never clicked), how a thank-you page looks,
and the progress lines `main.py apply --auto` prints for the dashboard."""
import json
import os
import re
import time
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import quote

_APPLY = re.compile(r"\bapply\b|bewerben|bewerbung starten|zur bewerbung|easy apply|interessiert", re.I)
_SEND = re.compile(r"submit|\bsend\b|senden|absenden|abschicken", re.I)
_NEXT = re.compile(r"^(next|continue|weiter|fortfahren|review|überprüfen|ueberpruefen|nächste|naechste"
                   r"|save and continue|speichern und weiter|go to next)", re.I)
_SUBMIT = re.compile(r"submit|\bsend\b|senden|absenden|abschicken|^apply( now)?$|^(jetzt )?bewerben$"
                     r"|bewerbung (ab)?senden|^apply for this (job|position|role)$", re.I)
_THANKS_URL = re.compile(r"thank|danke|success|confirmation|bestaetigung|bestätigung|submitted|/applied\b", re.I)
_THANKS_TEXT = re.compile(
    r"thank you for (your )?(applying|application|interest)|thanks for applying"
    r"|application (has been |was )?(received|submitted|sent)|we have received your application"
    r"|vielen dank für (deine|ihre|dein|ihr) (bewerbung|interesse)|bewerbung (ist |wurde )?(erfolgreich|eingegangen)"
    r"|wir haben (deine|ihre) bewerbung erhalten", re.I)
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


def is_submit(text):
    return bool(_SUBMIT.search(_clean(text)))


def is_next(text):
    t = _clean(text)
    return bool(_NEXT.search(t)) and not is_submit(t)


def thank_you(url, text):
    return bool(_THANKS_URL.search(url or "")) or bool(_THANKS_TEXT.search(text or ""))


def last_stage(log):
    """The dashboard's view of an apply run: the last STAGE line, the READY report, whether APPLIED was seen."""
    out = {}
    for line in (log or "").splitlines():
        line = line.strip()
        if line.startswith("STAGE: "):
            out["stage"] = line[7:]
        elif line.startswith("READY: "):
            try:
                out["ready"] = json.loads(line[7:])
            except ValueError:
                pass
        elif line == "APPLIED":
            out["applied"] = True
    return out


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
MAX_PAGES = 8
READY_MESSAGE = "Application filled – ready to submit. Check it in the HIRETRON window, then submit it yourself."


def _controls(page, attr):
    try:
        return page.evaluate(_CONTROLS_JS, attr)
    except Exception:
        return []


def _click(page, attr, i):
    page.locator(f'[{attr}="{i}"]').first.click(timeout=10000)
    page.wait_for_timeout(2500)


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
    return (f"{host} wants you to log in first: log in once in the HIRETRON window (it remembers it), then click "
            f"Resume.")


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
    loc.click(timeout=10000)
    page.wait_for_timeout(2500)
    if len(page.context.pages) > before:
        page.context.pages[-1].bring_to_front()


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
            try:
                _follow(page, target)
            except Exception:
                return False, ""
    with browser.page() as page:
        if login_page(page.url):
            return False, _login_note(page.url)
        return _has_form(page), ""


def _signature(page):
    from . import forms
    return [(f["kind"], f["label"]) for f in forms.scan(page) if f["kind"] != "file"]


def fill_all_pages(browser, *, job, cfg, profile_dir, data_dir, claude_run):
    """Fill the open form; on a multi-page form click Next / Weiter and fill again. Stops before any Submit."""
    from . import forms
    filled, left, message, custom = [], [], "", 0
    for _ in range(MAX_PAGES):
        report = forms.fill_open_page(browser, job=job, cfg=cfg, profile_dir=profile_dir, data_dir=data_dir,
                                      claude_run=claude_run)
        filled += report["filled"]
        custom = report.get("custom", 0)  # on the page where the script stops
        message = report["message"]
        if report["message"].startswith(("HIRETRON does not", forms.NO_FORM)):
            left += report["left"]
            break
        with browser.page() as page:
            before = _signature(page)
            in_form = any(f.get("in_form") for f in forms.scan(page))  # then Next must belong to that form
            nxt = next((c for c in _controls(page, "data-hiretron-next")
                        if is_next(c["text"]) and (c["in_form"] or not in_form)), None)
            if nxt is None:
                left += report["left"]
                break
            try:
                _click(page, "data-hiretron-next", nxt["i"])
            except Exception:
                left += report["left"]
                break
            if _signature(page) == before:  # the site did not move on: something on this page needs the user
                left += report["left"]
                break
    return {"filled": filled, "left": left, "message": message, "custom": custom}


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
    draft = Path(folder) / "application.eml"
    draft.write_bytes(build_eml(to, subject, body, pdfs))
    if os.name == "nt":
        os.startfile(str(draft))  # noqa: S606 (the user's own draft)
    return {"filled": [{"label": "Email draft to " + to, "source": "claude", "value": subject}], "left": [],
            "message": "Email draft opened in your mail program with your CV and cover letter attached (Gmail was not "
                       "signed in). Check it, then click Send yourself."}


def watch_for_thank_you(browser, seconds=1800, every=3, on_fields=None):
    """True as soon as the open page is a thank-you page; False when the window closes or time runs out.
    on_fields(fields) gets the form's fields on every look (to keep what the user types)."""
    from .browser import BrowserError
    deadline = time.time() + seconds
    while True:
        try:
            with browser.page() as page:
                if on_fields:
                    try:
                        on_fields(forms_module().scan(page))
                    except BrowserError:
                        raise
                    except Exception:  # a page between navigations: look again next time
                        pass
                text = page.evaluate("document.body ? document.body.innerText.slice(0, 5000) : ''")
                if thank_you(page.url, text):
                    return True
        except BrowserError:
            return False
        except Exception:
            pass
        if time.time() >= deadline:
            return False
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
                                          "portfolio", "availability", "work_permit") if facts.get(k)}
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


def _write_answers(folder, report, resumed=False):
    lines = [f"{f['label']}: {f.get('value', '')} ({f['source']})" for f in report["filled"]]
    lines += [f"{f['label']}: [left for you: {f['reason']}]" for f in report["left"]]
    path = Path(folder) / "form_answers.txt"
    if resumed and path.is_file():  # Resume adds to what the first run filled
        with path.open("a", encoding="utf-8") as f:
            f.write("\nResumed " + time.strftime("%Y-%m-%d %H:%M") + ":\n" + "\n".join(lines) + "\n")
    else:
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _with_model(cfg, model):
    """The model picked for this job also answers the form questions and finishes the form."""
    return {**(cfg or {}), "applier": {**((cfg or {}).get("applier") or {}), "model": model}} if model else cfg


def _fill_form(browser, folder, *, job, cfg, profile_dir, data_dir, claude_run, out):
    """Click through to the application form, fill every page, let the Claude agent finish what is left."""
    from . import run
    found, note = go_to_form(browser)
    out("STAGE: Filling the form")
    if found:
        report = fill_all_pages(browser, job=job, cfg=cfg, profile_dir=profile_dir, data_dir=data_dir,
                                claude_run=claude_run)
    else:
        report = {"filled": [], "left": [],
                  "message": note or "No application form found: the ad may ask you to apply another way. The "
                                     "CV and cover letter are ready in the folder."}
    if run.settings(cfg).get("agent", True) and needs_agent(report, found, note):
        out("STAGE: Claude is finishing the form")
        from . import profile as profiles
        report = agent_finish(report, job=job, facts=profiles.facts(profiles.load(profile_dir)),
                              files=run.pdf_paths(folder), cfg=cfg, port=browser.port, claude_run=claude_run)
        status = report.get("agent_status")
        if status in ("login", "captcha", "no_form", "stuck"):
            report["message"] = {"login": "The site wants you to log in first: log in once in the HIRETRON "
                                          "window, then click Resume.",
                                 "captcha": "A captcha needs you in the HIRETRON window.",
                                 }.get(status, report.get("agent_note") or report.get("message", ""))
    return report


def _ready_and_wait(report, browser, folder, *, url, data_dir, out, watch_seconds, gone=False, resumed=False):
    """Print the READY report, keep the answers in the folder, then wait for the user's Submit (the thank-you
    page) and save the answers the user typed."""
    if report["filled"] and not report["message"].startswith("HIRETRON does not") and "Email" not in report["message"]:
        needs = len(report["left"])
        report["message"] = READY_MESSAGE + (f" {needs} field(s) need you." if needs else "")
    if gone:
        report["message"] = "The job page says this job is no longer available. " + report["message"]
    _write_answers(folder, report, resumed)
    report.update(folder=str(folder), url=url)
    out("READY: " + json.dumps({k: report[k] for k in ("message", "filled", "left", "folder")}, ensure_ascii=False))

    report["applied"] = False
    if watch_seconds and (report["filled"] or resumed):  # Resume took over the first run's wait for Submit
        tracker = forms_module().AnswerTracker()
        report["applied"] = watch_for_thank_you(browser, seconds=watch_seconds, on_fields=tracker.see)
        if report["applied"]:
            saved = forms_module().save_user_answers(data_dir, tracker.answers())
            if saved:
                out(f"Saved {saved} answer(s) you typed, for the next form.")
            out("APPLIED")
    return report


def resume_flow(job, *, cfg, profile_dir, data_dir, browser=None, model=None, claude_run=None, out=print,
                watch_seconds=1800):
    """Resume: fill what is missing on the page open in the HIRETRON window (one the first run missed, or a later
    one) and on every page after it, let the Claude agent finish, then wait for Submit. Uses the job's application
    folder: no new CV or cover letter."""
    from . import claude, run
    from .browser import HiretronBrowser
    folder = run.folder(job.get("id"), data_dir)
    if not folder:
        raise ValueError("This job has no application yet: click Generate application first")
    cfg = _with_model(cfg, model)
    browser = browser or HiretronBrowser(cfg, data_dir)
    report = _fill_form(browser, folder, job=job, cfg=cfg, profile_dir=profile_dir, data_dir=data_dir,
                        claude_run=claude_run or claude.run, out=out)
    return _ready_and_wait(report, browser, folder, url=job.get("apply_url") or job.get("url") or "",
                           data_dir=data_dir, out=out, watch_seconds=watch_seconds, resumed=True)


def run_flow(job, *, cfg, profile_dir, data_dir, browser=None, model=None, lang=None, claude_run=None,
             compile=None, out=print, watch_seconds=1800, on_description=None):
    """Generate application, all of it: full ad -> CV + letter -> form or email filled -> wait for Submit.
    Prints STAGE / READY / APPLIED lines through `out`. Returns the READY report (plus "applied")."""
    from . import build, claude, run
    from .browser import HiretronBrowser
    cfg = _with_model(cfg, model)
    browser = browser or HiretronBrowser(cfg, data_dir)
    url = job.get("apply_url") or job.get("url") or ""

    out("STAGE: Reading the job ad")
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

    out("STAGE: Writing CV and cover letter")
    folder = run.generate(job, cfg=cfg, profile_dir=profile_dir, data_dir=data_dir, model=model, lang=lang,
                          claude_run=claude_run or claude.run, compile=compile or build.compile_tex)
    record = run.load(job.get("id"), data_dir) or {}
    application = (record.get("content") or {}).get("application") or {}

    if application.get("method") == "email" and application.get("email"):
        out("STAGE: Preparing the email")
        report = email_application(browser, folder, application)
    else:
        out("STAGE: Opening the application form")  # from the ad page already open (no second tab)
        if url.lower().startswith(("http://", "https://", "file:")) and not browser.is_running():
            out("The HIRETRON window was closed while Claude wrote: opening the job ad again.")
            browser.open_url(url)
        report = _fill_form(browser, folder, job=job, cfg=cfg, profile_dir=profile_dir, data_dir=data_dir,
                            claude_run=claude_run or claude.run, out=out)
    return _ready_and_wait(report, browser, folder, url=url, data_dir=data_dir, out=out,
                           watch_seconds=watch_seconds, gone=gone)
