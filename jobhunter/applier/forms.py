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
                      r"|zustimm|akzeptier|\baccept|confirm|bestätig", re.I)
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
    ("postal_code", re.compile(r"postal ?code|post ?code|\bplz\b|postleitzahl|\bzip\b", re.I)),
    ("street", re.compile(r"straße|strasse|street|hausnummer", re.I)),
    ("address", re.compile(r"address|adresse", re.I)),
]
PROFILE_KEYS = {"first_name", "last_name", "full_name", "email", "phone", "city", "country", "address", "street",
                "postal_code", "linkedin", "github", "website", "letter_text", "availability", "found_via"}
_FOUND_VIA = re.compile(r"how did you (hear|find|learn|come across)|where did you (hear|find|see)|wie sind sie auf uns"
                        r"|aufmerksam geworden|woher kennen|wo haben sie (von|die stelle|uns)|referral source"
                        r"|source of (your )?application|\bquelle\b", re.I)
_SOURCE_NAMES = {"linkedin": "LinkedIn", "xing": "XING", "stepstone": "StepStone", "indeed": "Indeed",
                 "glassdoor": "Glassdoor"}
_JOB_BOARD_OPTIONS = ("job board", "jobbörse", "jobboerse", "jobportal", "online", "internet", "website", "web",
                      "other", "sonstige", "andere")


def found_via(source):
    """How the applicant found the job, from the source HIRETRON fetched it from."""
    source = (source or "").lower()
    return next((name for key, name in _SOURCE_NAMES.items() if key in source), "Job board" if source else "")


def _pick_found_via(options, value):
    hit = pick_option(options, value)
    if hit:
        return hit
    for want in _JOB_BOARD_OPTIONS:
        for o in options or []:
            if want in answers.normalize(o):
                return o
    return None
FREE_TEXT = {"text", "textarea"}
YES = {"yes", "ja", "true", "on", "1", "x"}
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
    if _FOUND_VIA.search(text):
        return "found_via"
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
    city = personal.get("city") or (prof.get("address") or "").split(",")[0].strip()
    street = " ".join(str(x).strip() for x in (personal.get("street"), personal.get("house_number")) if x).strip()
    postal = str(personal.get("postal_code") or "").strip()
    values = {
        "first_name": personal.get("first_name"), "last_name": personal.get("last_name"), "full_name": full,
        "email": prof.get("email") or personal.get("email"), "phone": prof.get("phone") or personal.get("phone"),
        "city": city, "street": street, "postal_code": postal,
        "address": f"{street}, {' '.join(x for x in (postal, city) if x)}".strip(", ") if street else "",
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


_SYNONYMS = {
    "yes": {"yes", "ja", "y", "true"}, "no": {"no", "nein", "n", "false"},
    "male": {"male", "männlich", "maennlich", "mann", "man", "herr", "mr", "m"},
    "female": {"female", "weiblich", "frau", "woman", "ms", "mrs", "w", "f"},
}
_PERMISSION = re.compile(r"authori[sz]ed|eligible|right to work|berechtigt|have a (valid )?(work )?permit"
                         r"|besitzen sie|haben sie eine", re.I)
_GERMAN = re.compile(r"[äöüß]|benötig|visum|anrede|geschlecht|arbeitserlaubnis|gehalt|sind sie|haben sie", re.I)


def pick_option(options, value):
    """The option that means `value` (exact, then yes/ja, male/Herr and the like, then containment), or None."""
    v = answers.normalize(str(value))
    if not v:
        return None
    for o in options or []:
        if answers.normalize(o) == v:
            return o
    group = next((g for k, g in _SYNONYMS.items() if v == k or v in g), None)
    if group:
        for o in options or []:
            if answers.normalize(o) in group:
                return o
    for o in options or []:
        n = answers.normalize(o)
        if len(n) > 1 and (v in n or n in v):
            return o
    return None


_SAL_NUM = r"\d{1,3}(?:[.,\u202f\u00a0 ]\d{3})+|\d{1,6}"
_SAL_RANGE = re.compile(
    rf"(?P<a>{_SAL_NUM})(?:[.,]\d{{1,2}}(?!\d))?\s*(?P<ka>k\b|tsd\.?)?\s*(?:€|eur(?:o)?\b)?\s*"
    rf"(?:-|–|—|\bto\b|\bbis\b|\band\b|\bund\b)\s*(?:€|eur(?:o)?\b)?\s*"
    rf"(?P<b>{_SAL_NUM})(?:[.,]\d{{1,2}}(?!\d))?\s*(?P<kb>k\b|tsd\.?)?(?!\d)", re.I)
_SAL_MONEY = re.compile(r"€|\beur\b|euro|salary|gehalt|vergütung|verguetung|compensation|brutto|\bgross\b|"
                        r"\bpay\b|jahresgehalt", re.I)
_SAL_MONTH = re.compile(r"monat|month|\bmtl\b|/\s?m\b|p\.\s?m\.", re.I)


def salary_range(text, bare=False):
    """(low, high) yearly salary in EUR from a range in `text` ("€55,000 – €65,000", "60.000 bis 75.000 €",
    "55k-70k", "4.500 – 5.500 € monatlich" -> x12), or None. Without `bare` the range needs a currency or salary
    word nearby, so years and counts are not taken for a salary."""
    for m in _SAL_RANGE.finditer(text or ""):
        ctx = text[max(0, m.start() - 60):m.end() + 30]
        if not bare and not (_SAL_MONEY.search(ctx) or m.group("ka") or m.group("kb")):
            continue
        low, high = (int(re.sub(r"[.,\u202f\u00a0 ]", "", m.group(g))) for g in ("a", "b"))
        if m.group("ka") or (m.group("kb") and low < 1000):
            low *= 1000
        if m.group("kb"):
            high *= 1000
        if 1000 <= low <= high < 20000 and _SAL_MONTH.search(ctx):
            low, high = low * 12, high * 12
        if 20000 <= low <= high <= 300000 and high <= low * 2.5:
            return low, high
    return None


_RATE_FIELD = re.compile(r"per hour|hourly|/\s?h\b|pro stunde|stundensatz|stundenlohn|per day|daily rate"
                         r"|tagessatz|pro tag", re.I)
_MONTH_FIELD = re.compile(r"per month|monthly|/\s?monat|pro monat|monatlich|\bmonth\b|\bmonat\b", re.I)


def _salary_answer(field, personal, job_text):
    """The ad's salary range if it gives one, else the user's expected_salary range. One number (number fields)
    = the middle of the range; a list of bands = the band holding the middle; free text = "low to high".
    Monthly fields get the yearly figures / 12. Hourly or daily rates (freelance) are never a salary: they come
    only from expected_hourly_rate, else the field is left for the user."""
    text = f"{field.get('label') or ''} {field.get('name') or ''}"
    options = field.get("options") or []
    if _RATE_FIELD.search(text):
        rate = "" if re.search(r"day|tag", text, re.I) else str(personal.get("expected_hourly_rate") or "").strip()
        return (pick_option(options, rate) if field.get("kind") in CHOICE and options else rate) or None
    own = str(personal.get("expected_salary") or "").strip()
    found = salary_range(job_text) or salary_range(own, bare=True)
    if not found:
        if not own:
            return None
        return pick_option(options, own) if field.get("kind") in CHOICE and options else own
    low, high = found
    middle = int(round((low + high) / 2, -3))
    if _MONTH_FIELD.search(text):
        low, high, middle = (int(round(x / 12, -2)) for x in (low, high, middle))
    if field.get("kind") in CHOICE and options:
        bands = [(o, salary_range(o, bare=True)) for o in options]
        return next((o for o, r in bands if r and r[0] <= middle < r[1]), None) \
            or next((o for o, r in bands if r and r[0] <= middle <= r[1]), None) \
            or pick_option(options, str(middle))
    if field.get("kind") == "number":
        return str(middle)
    return f"{low} {'bis' if _GERMAN.search(text) else 'to'} {high}"


def sensitive_value(field, personal, job_text=""):
    """The answer to a personal question from the user's own personal_information.json (filled locally, never
    sent to Claude), or None when the file does not answer it. Salary also looks at the job ad (`job_text`)."""
    text = f"{field.get('label') or ''} {field.get('name') or ''}"
    p = personal or {}
    if re.search(r"salary|gehalt|vergütung|compensation", text, re.I):
        return _salary_answer(field, p, job_text)
    elif re.search(r"visa|visum|sponsor|permit|arbeitserlaubnis|aufenthalt|right to work|authori[sz]ed", text, re.I):
        needs = p.get("sponsorship_needed")
        if needs is None or needs == "":
            return None
        needs = needs if isinstance(needs, bool) else str(needs).strip().lower() in ("yes", "true", "ja", "1")
        value = (not needs) if _PERMISSION.search(text) else needs
    elif re.search(r"gender|geschlecht|anrede|pronoun", text, re.I):
        value = p.get("gender")
    elif re.search(r"race|ethnic|herkunft", text, re.I):
        value = p.get("race")
    elif re.search(r"disab|behinder", text, re.I):
        value = p.get("disability_status")
    elif re.search(r"veteran", text, re.I):
        value = p.get("Veteran_status")
    elif re.search(r"date of birth|birth ?date|geburt", text, re.I):
        value = p.get("date_of_birth")
    elif re.search(r"\bage\b|\balter\b", text, re.I):
        value = p.get("age")
    else:
        return None
    if isinstance(value, bool):
        value = ("Ja" if value else "Nein") if _GERMAN.search(text) else ("Yes" if value else "No")
    value = str(value or "").strip()
    if not value:
        return None
    if field.get("kind") in CHOICE and field.get("options"):
        return pick_option(field["options"], value)
    return value


def plan(fields, values, saved, claude_answers=None, personal=None, job_text=""):
    """What to fill and what to leave. claude_answers=None means Claude was not asked yet: questions without a
    saved answer (free text, numbers, choices) are listed in ask_claude. `personal` = personal_information.json
    for the personal questions; `job_text` = the job ad (its salary range answers salary questions)."""
    actions, left, ask = [], [], []

    def act(f, value, source):
        actions.append({"id": f["id"], "kind": f["kind"], "value": value, "source": source})

    def leave(f, reason):
        left.append({"id": f["id"], "label": f["label"], "reason": reason})

    for f in fields:
        if str(f.get("value") or "").strip():
            continue  # never overwrite what the user (or the site) already filled
        key = classify(f)
        if key == "consent":
            leave(f, "consent")
        elif key in ("cv_file", "letter_file"):
            if values.get(key):
                act(f, values[key], "file")
            else:
                leave(f, "no CV yet: Generate first")
        elif key == "other_file":
            leave(f, "file")
        elif key == "sensitive":
            hit = answers.match(saved, f["label"], exact=True)
            mine = sensitive_value(f, personal, job_text) if personal else None
            if hit:
                act(f, hit["answer"], "saved")
            elif mine:
                act(f, mine, "profile")
            else:
                leave(f, "sensitive")
        elif key == "letter_text" and not values.get(key):
            leave(f, "no CV yet: Generate first")
        elif key in PROFILE_KEYS:
            if values.get(key):
                value = values[key]
                if key == "availability" and _GERMAN_START.search(f["label"]):
                    value = "Ab sofort"
                if key == "found_via" and f["kind"] in ("select", "radio"):
                    value = _pick_found_via(f.get("options"), value)
                    if not value:
                        leave(f, "no answer")
                        continue
                act(f, value, "profile")
            else:
                leave(f, "no answer")
        else:
            hit = answers.match(saved, f["label"])
            if hit:
                act(f, hit["answer"], "saved")
            elif f["kind"] in FREE_TEXT | CHOICE | {"number"}:
                if claude_answers is None:
                    ask.append({"id": f["id"], "label": f["label"], "kind": f["kind"], "options": f.get("options") or []})
                    continue
                answer = str(claude_answers.get(f["id"]) or "").strip()
                if f["kind"] in ("select", "radio"):
                    answer = pick_option(f.get("options"), answer) or ""
                elif f["kind"] == "checkbox":
                    answer = "yes" if answer.lower() in YES else ""
                if answer:
                    act(f, answer, "claude")
                else:
                    leave(f, "no answer")
            else:
                leave(f, "no answer")
    return {"actions": actions, "left": left, "ask_claude": ask}


# ============================================================================ the page side (Playwright)
# Every visible field of one document, in page order. Each field (a radio group counts as one) is tagged with
# data-hiretron-id so the fill step can find it again in the same connection.
_SCAN_JS = r"""(start) => {
  document.querySelectorAll('[data-hiretron-id]').forEach(e => e.removeAttribute('data-hiretron-id'));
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
  const ctxOf = (el) => {
    const parts = [];
    const f = el.closest('form');
    if (f) parts.push('form action=' + (f.getAttribute('action') || '') + ' role=' + (f.getAttribute('role') || ''));
    let a = el.parentElement, d = 0;
    while (a && d < 8) {
      parts.push((a.id || '') + ' ' + (typeof a.className === 'string' ? a.className : ''));
      a = a.parentElement; d++;
    }
    return parts.join(' ').replace(/\s+/g, ' ').slice(0, 400);
  };
  // the question a group of checkboxes or radios answers ("Which type of position?"), for their labels
  const groupQuestion = (el) => {
    let c = el.closest('fieldset, [role=group], [role=radiogroup]');
    if (!c) {
      let a = el.parentElement;
      for (let d = 0; a && d < 4; d++, a = a.parentElement) {
        if (a.querySelectorAll('input[type=checkbox], input[type=radio]').length >= 2) { c = a; break; }
      }
    }
    if (!c) return '';
    const lg = c.querySelector('legend');
    if (lg && clean(lg.innerText)) return clean(lg.innerText);
    for (const ch of c.querySelectorAll('p, span, h1, h2, h3, h4, h5, h6, label, div, strong')) {
      if (ch.querySelector('input, select, textarea')) continue;
      const lab = ch.closest('label');
      if (lab && lab.querySelector('input')) continue;
      const t = clean(ch.innerText);
      if (t && t.length < 200) return t;
    }
    return '';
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
      out.push({hid: id, kind: 'radio', label: clean(legend ? legend.innerText : (groupQuestion(el) || labelOf(el))),
                name: el.name,
                required: el.required, value: checked ? labelOf(checked) : '', options: group.map(labelOf),
                ctx: ctxOf(el), in_form: !!el.closest('form')});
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
    let label = labelOf(el);
    if (kind === 'checkbox') {
      const q = groupQuestion(el);
      if (q && q !== label) label = q + ': ' + label;
    }
    out.push({hid: id, kind, label, name: el.name || el.id || '',
              required: el.required || el.getAttribute('aria-required') === 'true', value,
              options: kind === 'select' ? [...el.options].map(o => clean(o.text)).filter(Boolean) : [],
              ctx: ctxOf(el), in_form: !!el.closest('form')});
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
# dropdowns and choice widgets built from divs: the rule-based filler cannot operate them, the Claude agent can
_CUSTOM_JS = """() => [...document.querySelectorAll(
  '[role=combobox]:not(input):not(select), [role=listbox], [role=radiogroup], [aria-haspopup=listbox]:not(select)')]
  .filter(e => e.getClientRects().length).length"""


def count_custom(page):
    n = 0
    for frame in page.frames:
        try:
            n += frame.evaluate(_CUSTOM_JS)
        except Exception:
            pass
    return n


def answers_path(data_dir):
    return Path(data_dir) / "applier" / "answers.json"


_NOISE_CTX = re.compile(r"cookie|onetrust|usercentrics|borlabs|didomi|\bcmp\b|cmp-|action=\S*(/search|/suche)\b"
                        r"|role=search", re.I)
_NOISE_NAME = re.compile(r"^(q|w|s|query|keywords?|search|what|where|location_search)$|cookie|email_alert|newsletter"
                         r"|subscribe", re.I)
_NOISE_LABEL = re.compile(r"^(was|wo|what|where|suche|search|stichwort|keywords?)\s*\??$|newsletter|job ?alert"
                          r"|ähnliche jobs|similar jobs|jobs per e-?mail|subscribe|abonnieren", re.I)


def is_noise(field):
    """A field that is not part of the application: site search, job alerts, newsletters, cookie banners."""
    return bool(_NOISE_CTX.search(field.get("ctx") or "") or _NOISE_NAME.search(field.get("name") or "")
                or _NOISE_LABEL.search((field.get("label") or "").strip()))


def scan(page):
    """The application's form fields on the page and its frames (site search, job alerts, newsletters and cookie
    banners left out). Field ids are "<frame index>:<n>"."""
    fields = []
    for fi, frame in enumerate(page.frames):
        try:
            found = frame.evaluate(_SCAN_JS, 0)
        except Exception:  # a frame that is gone or blocks scripts
            continue
        for f in found:
            hid = f.pop("hid")
            if not is_noise(f):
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
    import random
    import time
    failed = []
    for a in actions:
        time.sleep(random.uniform(0.15, 0.4))  # a human pace; job boards watch for instant form filling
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


def mark_left(page, ids):
    """Red outline on the fields the user still has to answer."""
    for fid in ids:
        fi, hid = fid.split(":", 1)
        try:
            page.frames[int(fi)].locator(f'[data-hiretron-id="{hid}"]').first.evaluate(_MARK_JS, "#c53030")
        except Exception:
            pass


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
        boards_ok = applications.settings(cfg).get("fill_job_boards")
        for u in [] if boards_ok else [url] + [f.url for f in getattr(page, "frames", [])]:
            refused = refused_domain(u)
            if refused:
                return {"url": url, "filled": [], "left": [], "message": REFUSED_MESSAGE.format(refused)}
        fields = scan(page)
        custom = count_custom(page)
        if not fields:
            return {"url": url, "filled": [], "left": [], "message": NO_FORM, "custom": custom}
        prof = profiles.load(profile_dir)
        folder = applications.folder(job.get("id"), data_dir)
        values = profile_values(prof, folder)
        ad = folder / "job_ad.txt" if folder else None
        job_text = job.get("description") or (ad.read_text(encoding="utf-8") if ad and ad.is_file() else "")
        if found_via(job.get("source")):
            values["found_via"] = found_via(job.get("source"))
        saved = answers.load(answers_path(data_dir))
        personal = prof.get("personal") or {}
        result = plan(fields, values, saved, personal=personal, job_text=job_text)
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
            result = plan(fields, values, saved, claude_answers=given, personal=personal, job_text=job_text)
        failed = set(apply(page, result["actions"]))
        mark_left(page, [x["id"] for x in result["left"]] + sorted(failed))
        labels = {f["id"]: f["label"] for f in fields}
        filled = [{"label": labels[a["id"]], "source": a["source"],
                   "value": Path(a["value"]).name if a["kind"] == "file" else a["value"]}
                  for a in result["actions"] if a["id"] not in failed]
        left = result["left"] + [{"label": labels[i], "reason": "could not fill"} for i in sorted(failed)]
        return {"url": url, "filled": filled, "left": left, "custom": custom,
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


_YEARLY_SALARY = re.compile(r"salary|gehalt|vergütung|compensation", re.I)


class AnswerTracker:
    """Watches the form while the user finishes it and keeps what they typed: questions and personal questions
    whose value they entered or changed since HIRETRON first saw the field. Never files, consent boxes, profile
    fields (name, email ...) or a yearly / monthly salary, which is worked out per job; an hourly or daily rate is
    kept."""

    def __init__(self):
        self.first, self.last = {}, {}

    def see(self, fields):
        for f in fields or []:
            key = classify(f)
            text = f"{f.get('label') or ''} {f.get('name') or ''}"
            if key not in ("question", "sensitive") or not (f.get("label") or "").strip():
                continue
            if key == "sensitive" and _YEARLY_SALARY.search(text) and not _RATE_FIELD.search(text):
                continue
            value = "yes" if f["kind"] == "checkbox" and f.get("value") else str(f.get("value") or "").strip()
            norm = answers.normalize(f["label"])
            self.first.setdefault(norm, value)
            self.last[norm] = (f["label"], value, f["kind"])

    def answers(self):
        """[(label, value, kind)] the user entered, in the order HIRETRON first saw them."""
        return [self.last[n] for n in self.first if self.last[n][1] and self.last[n][1] != self.first[n]]


def save_user_answers(data_dir, items):
    """Store (label, value, kind) answers in data/applier/answers.json; the newest answer to a question wins."""
    if not items:
        return 0
    entries = answers.load(answers_path(data_dir))
    for label, value, kind in items:
        entries = answers.remember(entries, label, value, kind)
    answers.save(answers_path(data_dir), entries)
    return len(items)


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
