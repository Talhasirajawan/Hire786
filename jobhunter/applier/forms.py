"""Filling application forms in the HIRETRON browser.

The logic half (this part of the file) is pure and unit tested: which field is which (English and German labels),
which value goes where, and what is left for the user. It never fills a field that already has a value, never
ticks consent boxes, and fills sensitive questions (salary, visa, gender, ...) only from an answer the user saved
for exactly that question. Nothing here clicks a button or submits a form."""
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from . import answers

REFUSED = ("linkedin.com", "xing.com", "stepstone.", "indeed.", "glassdoor.")

_SENSITIVE = re.compile(
    r"salary|gehalt|vergütung|verguetung|compensation|\bwage|visa|visum|work permit|arbeitserlaubnis|aufenthalt"
    r"|sponsor|gender|geschlecht|pronoun|\banrede|\brace\b|ethnic|herkunft|nationalit|disab|behinder|veteran"
    r"|date of birth|birth ?date|geburt|\bage\b|\balter\b", re.I)
_CONSENT = re.compile(r"privacy|datenschutz|consent|einwillig|\bterms\b|\bagb\b|gdpr|dsgvo|i agree|ich stimme"
                      r"|zustimm|akzeptier|\baccept", re.I)
_LETTER = re.compile(r"cover ?letter|anschreiben|motivationsschreiben|motivation letter|letter of motivation", re.I)
_START = re.compile(r"available from|availability|verfügbar|eintrittstermin|eintrittsdatum|start ?date|earliest start"
                    r"|frühest|starting date|beginn|ab wann", re.I)
_GERMAN_START = re.compile(r"verfügbar|eintritt|frühest|beginn|ab wann", re.I)
_RESUME = re.compile(r"resume|résumé|\bcv\b|lebenslauf|curriculum", re.I)
_RULES = [
    ("full_name", re.compile(r"full name|vor- und nachname|vollständiger name|your name|ihr name", re.I)),
    ("first_name", re.compile(r"first ?name|given name|vorname|forename", re.I)),
    ("last_name", re.compile(r"last ?name|surname|family name|nachname|familienname", re.I)),
    ("email", re.compile(r"e-?mail", re.I)),
    ("phone", re.compile(r"phone|telefon|mobil|handy|\btel\b", re.I)),
    ("linkedin", re.compile(r"linkedin", re.I)),
    ("github", re.compile(r"github", re.I)),
    ("website", re.compile(r"website|portfolio|homepage|webseite|personal site", re.I)),
    ("city", re.compile(r"\bcity\b|\bstadt\b|\bort\b|wohnort|\blocation\b|standort", re.I)),
    ("country", re.compile(r"country|\bland\b|\bstaat\b", re.I)),
    ("address", re.compile(r"address|adresse|straße|strasse|street|postal|\bplz\b|postleitzahl|\bzip\b", re.I)),
]
PROFILE_KEYS = {"first_name", "last_name", "full_name", "email", "phone", "city", "country", "address", "linkedin",
                "github", "website", "letter_text", "availability"}
FREE_TEXT = {"text", "textarea"}
CHOICE = {"select", "radio", "checkbox"}


def refused_domain(url):
    """The site name when HIRETRON must not fill forms there (their terms forbid automation), else None."""
    host = (urlsplit(url or "").hostname or "").lower()
    for d in REFUSED:
        if host == d or host.endswith("." + d) or (d.endswith(".") and (host.startswith(d) or "." + d in host)):
            return d.rstrip(".")
    return None


def classify(field):
    """What a form field asks for: a profile key, cv_file / letter_file / other_file, sensitive, consent, question."""
    kind = field.get("kind")
    text = f"{field.get('label') or ''} {field.get('name') or ''}"
    if kind == "file":
        return "letter_file" if _LETTER.search(text) else "cv_file" if _RESUME.search(text) else "other_file"
    if kind in ("checkbox", "radio") and _CONSENT.search(text):
        return "consent"
    if _SENSITIVE.search(text):
        return "sensitive"
    if kind == "textarea" and _LETTER.search(text):
        return "letter_text"
    if kind == "email":
        return "email"
    if kind == "tel":
        return "phone"
    norm = answers.normalize(field.get("label"))
    if norm == "name":
        return "full_name"
    if norm in ("first", "given"):  # Personio: a "Name" group with "First" and "Last"
        return "first_name"
    if norm in ("last", "family"):
        return "last_name"
    if _START.search(text):
        return "availability"
    for key, rx in _RULES:
        if rx.search(text):
            return key
    return "question"


def profile_values(profile, folder):
    """Values from the user's local profile files (never sent anywhere) and the job's application folder."""
    personal, prof = profile.get("personal") or {}, profile.get("profile") or {}
    full = prof.get("name") or " ".join(x for x in (personal.get("first_name"), personal.get("last_name")) if x)
    values = {
        "first_name": personal.get("first_name"), "last_name": personal.get("last_name"), "full_name": full,
        "email": prof.get("email") or personal.get("email"), "phone": prof.get("phone") or personal.get("phone"),
        "city": personal.get("city") or (prof.get("address") or "").split(",")[0].strip(),
        "linkedin": prof.get("linkedin"), "github": prof.get("github"), "website": prof.get("portfolio"),
        "availability": "Immediately" if personal.get("immediate_start") else "",
    }
    if folder:
        folder = Path(folder)
        from .run import pdf_paths
        pdfs = pdf_paths(folder)
        for key, pdf in (("cv_file", pdfs["cv"]), ("letter_file", pdfs["letter"])):
            if pdf:
                values[key] = str(pdf)
        if (folder / "content.json").is_file():
            letter = (json.loads((folder / "content.json").read_text(encoding="utf-8")).get("content") or {}) \
                .get("cover_letter") or {}
            parts = [letter.get("salutation")] + list(letter.get("paragraphs") or []) + [letter.get("closing")]
            body = "\n\n".join(p for p in parts[:-1] if p)
            if body:
                values["letter_text"] = body + ("\n\n" + parts[-1] if parts[-1] else "") + ("\n" + full if full else "")
    return {k: v for k, v in values.items() if v}


def plan(fields, values, saved, claude_answers=None):
    """What to fill and what to leave. claude_answers=None means Claude was not asked yet: free-text questions
    without a saved answer are listed in ask_claude."""
    actions, left, ask = [], [], []

    def act(f, value, source):
        actions.append({"id": f["id"], "kind": f["kind"], "value": value, "source": source})

    for f in fields:
        if str(f.get("value") or "").strip():
            continue  # never overwrite what the user (or the site) already filled
        key = classify(f)
        if key == "consent":
            left.append({"label": f["label"], "reason": "consent"})
        elif key in ("cv_file", "letter_file"):
            if values.get(key):
                act(f, values[key], "file")
            else:
                left.append({"label": f["label"], "reason": "no CV yet: Generate first"})
        elif key == "other_file":
            left.append({"label": f["label"], "reason": "file"})
        elif key == "sensitive":
            hit = answers.match(saved, f["label"], exact=True)
            if hit:
                act(f, hit["answer"], "saved")
            else:
                left.append({"label": f["label"], "reason": "sensitive"})
        elif key == "letter_text" and not values.get(key):
            left.append({"label": f["label"], "reason": "no CV yet: Generate first"})
        elif key in PROFILE_KEYS:
            if values.get(key):
                value = values[key]
                if key == "availability" and _GERMAN_START.search(f["label"]):
                    value = "Ab sofort"
                act(f, value, "profile")
            else:
                left.append({"label": f["label"], "reason": "no answer"})
        else:
            hit = answers.match(saved, f["label"])
            if hit:
                act(f, hit["answer"], "saved")
            elif f["kind"] in FREE_TEXT:
                if claude_answers is None:
                    ask.append({"id": f["id"], "label": f["label"]})
                elif (claude_answers.get(f["id"]) or "").strip():
                    act(f, claude_answers[f["id"]].strip(), "claude")
                else:
                    left.append({"label": f["label"], "reason": "no answer"})
            else:
                left.append({"label": f["label"], "reason": "choice" if f["kind"] in CHOICE else "no answer"})
    return {"actions": actions, "left": left, "ask_claude": ask}


# ============================================================================ the page side (Playwright)
# Every visible field of one document, in page order. Each field (a radio group counts as one) is tagged with
# data-hiretron-id so the fill step can find it again in the same connection.
_SCAN_JS = r"""(start) => {
  const out = [];
  let n = start;
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const labelOf = (el) => {
    const byFor = el.id ? document.querySelector('label[for="' + CSS.escape(el.id) + '"]') : null;
    if (byFor && clean(byFor.innerText)) return clean(byFor.innerText);
    const wrap = el.closest('label');
    if (wrap && clean(wrap.innerText)) return clean(wrap.innerText);
    if (el.getAttribute('aria-label')) return clean(el.getAttribute('aria-label'));
    const by = el.getAttribute('aria-labelledby');
    if (by) {
      const t = by.split(/\s+/).map(i => (document.getElementById(i) || {}).innerText || '').join(' ');
      if (clean(t)) return clean(t);
    }
    if (el.placeholder) return clean(el.placeholder);
    const group = el.parentElement && el.parentElement.closest('div, li, p, td');
    if (group) {
      const l = group.querySelector('label, legend, [class*="label"]');
      if (l && !l.contains(el) && clean(l.innerText)) return clean(l.innerText);
    }
    return clean(el.name || el.id);
  };
  const seenRadio = new Set();
  for (const el of document.querySelectorAll('input, textarea, select')) {
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || (tag === 'textarea' ? 'textarea' : tag === 'select' ? 'select' : 'text')).toLowerCase();
    if (['hidden', 'submit', 'button', 'reset', 'image', 'search', 'password'].includes(type)) continue;
    if (el.disabled || el.readOnly) continue;
    const style = getComputedStyle(el);
    const shown = el.getClientRects().length > 0 && style.visibility !== 'hidden';
    if (!shown && type !== 'file') continue;  // file inputs often hide behind a styled button
    if (type === 'radio') {
      if (!el.name || seenRadio.has(el.name)) continue;
      seenRadio.add(el.name);
      const group = [...document.querySelectorAll('input[type=radio][name="' + CSS.escape(el.name) + '"]')];
      const id = String(n++);
      group.forEach(g => g.setAttribute('data-hiretron-id', id));
      const fieldset = el.closest('fieldset');
      const legend = fieldset && fieldset.querySelector('legend');
      const checked = group.find(g => g.checked);
      out.push({hid: id, kind: 'radio', label: clean(legend ? legend.innerText : labelOf(el)), name: el.name,
                required: el.required, value: checked ? labelOf(checked) : '', options: group.map(labelOf)});
      continue;
    }
    const id = String(n++);
    el.setAttribute('data-hiretron-id', id);
    const kind = tag === 'select' ? 'select' : tag === 'textarea' ? 'textarea' : type === 'checkbox' ? 'checkbox'
      : type === 'file' ? 'file' : (['email', 'tel', 'url', 'number', 'date'].includes(type) ? type : 'text');
    const value = kind === 'checkbox' ? (el.checked ? 'on' : '')
      : kind === 'file' ? (el.files && el.files.length ? el.files[0].name : '')
      : kind === 'select' ? (el.selectedIndex > 0 ? clean(el.options[el.selectedIndex].text) : '')
      : el.value;
    out.push({hid: id, kind, label: labelOf(el), name: el.name || el.id || '',
              required: el.required || el.getAttribute('aria-required') === 'true', value,
              options: kind === 'select' ? [...el.options].map(o => clean(o.text)).filter(Boolean) : []});
  }
  return out;
}"""
_OPTION_LABEL_JS = r"""(el) => {
  const byFor = el.id ? document.querySelector('label[for="' + CSS.escape(el.id) + '"]') : null;
  const wrap = el.closest('label');
  return ((byFor && byFor.innerText) || (wrap && wrap.innerText) || el.getAttribute('aria-label') || el.value || '')
    .replace(/\s+/g, ' ').trim();
}"""
_MARK_JS = "(el, colour) => { el.style.outline = '2px solid ' + colour; el.style.outlineOffset = '1px'; }"
COLOURS = {"profile": "#1e78b4", "saved": "#1e78b4", "file": "#1e78b4", "claude": "#b7791f"}
YES = {"yes", "ja", "true", "on", "1", "x"}
REFUSED_MESSAGE = "HIRETRON does not fill forms on {}: their terms forbid automation. Fill this one by hand."
NO_FORM = "No form fields found on this page"


def answers_path(data_dir):
    return Path(data_dir) / "applier" / "answers.json"


def scan(page):
    """All form fields of the page and its frames. Field ids are "<frame index>:<n>"."""
    fields = []
    for fi, frame in enumerate(page.frames):
        try:
            found = frame.evaluate(_SCAN_JS, 0)
        except Exception:  # a frame that is gone or blocks scripts
            continue
        for f in found:
            hid = f.pop("hid")
            fields.append({"id": f"{fi}:{hid}", "frame_url": frame.url, **f})
    return fields


def _check_radio(frame, loc, wanted):
    for i in range(loc.count()):
        option = loc.nth(i)
        if answers.normalize(option.evaluate(_OPTION_LABEL_JS)) == answers.normalize(wanted):
            option.check()
            return
    raise ValueError(f"no option {wanted!r}")


def apply(page, actions):
    """Fill the planned values, mark each filled field with an outline. Returns the ids that could not be filled."""
    failed = []
    for a in actions:
        fi, hid = a["id"].split(":", 1)
        frame = page.frames[int(fi)]
        loc = frame.locator(f'[data-hiretron-id="{hid}"]')
        try:
            if a["kind"] == "file":
                loc.first.set_input_files(a["value"])
            elif a["kind"] == "select":
                loc.first.select_option(label=a["value"])
            elif a["kind"] == "radio":
                _check_radio(frame, loc, a["value"])
            elif a["kind"] == "checkbox":
                if str(a["value"]).strip().lower() in YES:
                    loc.first.check()
            else:
                loc.first.fill(str(a["value"]))
        except Exception:
            failed.append(a["id"])
            continue
        try:
            loc.first.evaluate(_MARK_JS, COLOURS.get(a["source"], "#1e78b4"))
        except Exception:  # hidden file inputs cannot show an outline
            pass
    return failed


def fill_open_page(browser, *, job, cfg, profile_dir, data_dir, claude_run=None):
    """Fill the form on the page open in the HIRETRON browser. Returns a report for the dashboard:
    {"url", "filled": [{"label", "source"}], "left": [{"label", "reason"}], "message"}."""
    import shutil
    import tempfile

    from . import claude
    from . import profile as profiles
    from . import run as applications

    claude_run = claude_run or claude.run
    with browser.page() as page:
        url = page.url
        for u in [url] + [f.url for f in getattr(page, "frames", [])]:
            refused = refused_domain(u)
            if refused:
                return {"url": url, "filled": [], "left": [], "message": REFUSED_MESSAGE.format(refused)}
        fields = scan(page)
        if not fields:
            return {"url": url, "filled": [], "left": [], "message": NO_FORM}
        prof = profiles.load(profile_dir)
        values = profile_values(prof, applications.folder(job.get("id"), data_dir))
        saved = answers.load(answers_path(data_dir))
        result = plan(fields, values, saved)
        note = ""
        if result["ask_claude"]:
            workdir = Path(tempfile.mkdtemp(prefix="hiretron_answers_"))
            try:
                answer = claude_run(claude.answers_request(profiles.facts(prof), job, result["ask_claude"]),
                                    model=applications.settings(cfg)["model"], effort="low", timeout=120,
                                    workdir=workdir, system=claude.answers_system_prompt(),
                                    schema=claude.ANSWERS_SCHEMA)
                given = {a["id"]: a["answer"] for a in (answer.get("content") or {}).get("answers") or []}
            except claude.ClaudeError as e:
                given, note = {}, f" Claude could not answer the questions: {e}"
            finally:
                shutil.rmtree(workdir, ignore_errors=True)
            result = plan(fields, values, saved, claude_answers=given)
        failed = set(apply(page, result["actions"]))
        labels = {f["id"]: f["label"] for f in fields}
        filled = [{"label": labels[a["id"]], "source": a["source"]} for a in result["actions"]
                  if a["id"] not in failed]
        left = result["left"] + [{"label": labels[i], "reason": "could not fill"} for i in sorted(failed)]
        return {"url": url, "filled": filled, "left": left,
                "message": f"Filled {len(filled)} field(s); {len(left)} left for you. Check everything, then "
                           f"submit it yourself.{note}"}


def remember_open_page(browser, *, data_dir, include_sensitive=False):
    """Save the user's answers to the questions on the open page (never files, consent boxes or profile fields;
    sensitive questions only with include_sensitive). Returns how many answers were saved."""
    with browser.page() as page:
        fields = scan(page)
    entries = answers.load(answers_path(data_dir))
    count = 0
    for f in fields:
        key = classify(f)
        if not (key == "question" or (key == "sensitive" and include_sensitive)):
            continue
        value = "yes" if f["kind"] == "checkbox" and f["value"] else str(f.get("value") or "").strip()
        if value:
            entries = answers.remember(entries, f["label"], value, f["kind"])
            count += 1
    answers.save(answers_path(data_dir), entries)
    return count


class BrowserActions:
    """What the dashboard does with the HIRETRON browser (dashboard tests replace this object)."""

    def __init__(self, cfg, data_dir):
        from .browser import HiretronBrowser
        self.browser = HiretronBrowser(cfg, data_dir)

    def open(self, url):
        self.browser.open_url(url)

    def page(self):
        return self.browser.page_info()

    def read(self):
        return self.browser.read_page()

    def fill(self, job, cfg, profile_dir, data_dir):
        return fill_open_page(self.browser, job=job, cfg=cfg, profile_dir=profile_dir, data_dir=data_dir)

    def remember(self, data_dir, include_sensitive=False):
        return remember_open_page(self.browser, data_dir=data_dir, include_sensitive=include_sensitive)

    def open_folder(self, path):
        import os
        import subprocess
        import sys
        if os.name == "nt":
            os.startfile(str(path))  # noqa: S606 (a local folder the user asked to open)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
