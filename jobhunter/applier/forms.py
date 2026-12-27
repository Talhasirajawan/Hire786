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

# "Are you legally allowed / eligible / authorised to work in Germany?", "Dürfen Sie in Deutschland arbeiten?"
_MAY_WORK = (r"legally (?:allowed|permitted|authori[sz]ed|entitled|eligible)"
             r"|(?:allowed|permitted|authori[sz]ed|entitled|eligible|right|permission) to work|work authori[sz]ation"
             r"|dürfen .{0,60}arbeiten|berechtig\w* .{0,60}arbeiten|arbeitsberechtig")
_SENSITIVE = re.compile(
    rf"{_MAY_WORK}|"
    r"salary|gehalt|vergütung|verguetung|compensation|\bwage|visa|visum|(?:work|residen\w*) permit|arbeitserlaubnis"
    r"|aufenthalt"
    r"|sponsor|gender|geschlecht|pronoun|\banrede|\brace\b|ethnic|herkunft|nationalit|\bcitizen|staatsangeh"
    r"|staatsbürger|eu-?bürger|disab|behinder|veteran|date of birth|birth ?date|geburt|\bage\b|\balter\b", re.I)
_CONSENT = re.compile(r"privacy|datenschutz|consent|einwillig|\bterms\b|\bagb\b|gdpr|dsgvo|i agree|ich stimme"
                      r"|zustimm|akzeptier|\baccept|confirm|bestätig|talent ?pool", re.I)
# "Stay in the know!": yes = keep my data to contact me later, a consent too (in the label or in its options)
_OPT_IN = re.compile(r"stay in (touch|the know)|keep (me|you) (informed|updated|posted|in touch)"
                     r"|future (job )?(opportunit|vacanc|opening)|in kontakt bleiben|auf dem laufenden", re.I)
_LETTER = re.compile(r"cover ?letter|anschreiben|motivationsschreiben|motivation letter|letter of motivation", re.I)
_START = re.compile(r"available from|availability|verfügbar|eintrittstermin|eintrittsdatum|start ?date|earliest start"
                    r"|frühest|starting date|beginn|ab wann", re.I)
_GERMAN_START = re.compile(r"verfügbar|eintritt|frühest|beginn|ab wann", re.I)
# "Are you willing to relocate to our location?": the word "location" does not make it the city field
_MOVE = re.compile(r"\brelocat|relocalis|\bumzug|\bumzuziehen|\bumziehen", re.I)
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
# combo = a dropdown built from an input (React-Select); boxes = checkboxes of which one can be true (fold_boxes)
CHOICE = {"select", "radio", "checkbox", "combo", "boxes"}


def _listed(field):
    """A choice field whose options are known (a combo's list may fill only while typing: then none yet)."""
    return field["kind"] in ("select", "radio", "boxes") or (field["kind"] == "combo" and bool(field.get("options")))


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
    if kind in CHOICE and (
            _CONSENT.search(text) or _OPT_IN.search(text)
            or (not _FOUND_VIA.search(text) and _OPT_IN.search(" ".join(field.get("options") or [])))):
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
    if _MOVE.search(text) and not _listed(field):  # a list with the city or country in it: the rules below
        return "question"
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
_WORK = re.compile(rf"visa|visum|sponsor|permit|arbeitserlaubnis|aufenthalt|{_MAY_WORK}", re.I)
# What a "yes" means: "I may work" (_PERMISSION) or "I need a visa" (_NEEDS, unless it says "without")
_PERMISSION = re.compile(rf"{_MAY_WORK}|authori[sz]ed|eligible|berechtigt|\bha(?:ve|s)\b.{{0,40}}\b(?:permit|visa)\b"
                         r"|besitzen sie|haben sie eine", re.I)
_NEEDS = re.compile(r"(?:requir|need|benötig|brauch)\w*\b.{0,80}?(?:sponsor|visa|visum|permit|arbeitserlaubnis)"
                    r"|(?:sponsor\w*|visa|visum)\b.{0,30}(?:requir|need|erforderlich|nötig|notwendig)", re.I)
_WITHOUT = re.compile(r"\bwithout\b|\bohne\b", re.I)
# The profile's answer is about employment in Germany: other countries and freelance work are the user's to answer
_ELSEWHERE = re.compile(
    r"\b(?:united states|america|united kingdom|great britain|england|scotland|ireland|irland|switzerland|schweiz|austria"
    r"|österreich|netherlands|niederlande|belgi|luxemb|france|frankreich|spain|spanien|portugal|ital|poland|polen"
    r"|czech|tschechi|slovak|slowak|hungary|ungarn|romania|rumänien|bulgaria|croatia|serbia|greece|sweden|schweden"
    r"|denmark|dänemark|norway|norwegen|finland|finnland|estonia|latvia|lithuania|ukrain|turkey|türkei|israel|canada"
    r"|kanada|australia|new zealand|singapore|india|japan|china|brazil|mexico|dubai|emirates)"
    r"|(?-i:\b(?:US|USA|U\.S\.|UK|UAE)(?!\w))", re.I)
_FREELANCE = re.compile(r"freelanc|self.?employ|freiberuf|selbst(?:st)?ändig|contractor", re.I)
_OPEN_QUESTION = re.compile(r"^\W*(?:what|which|welche|describe|please (?:state|describe|specify)|current|aktuell)", re.I)
_GERMAN = re.compile(r"[äöüß]|benötig|visum|anrede|geschlecht|arbeitserlaubnis|aufenthalt|gehalt|sind sie|haben sie",
                     re.I)
_HAS_PERMIT = re.compile(r"permit|arbeitserlaubnis|aufenthalt", re.I)
# Until when, which number, permanent or not: the profile does not say, so these are the user's to answer
_HOW_LONG = re.compile(
    r"until|expir|gültig\w* (?:bis|seit)|bis wann|ablauf|läuft|\bvalid(?:ity)? (?:to|through|from|for (?:at|more|the next|\d))"
    r"|(?:at least|mindestens) \d|\bnumber\b|nummer|\bissued?\b|ausgestellt|niederlassungserlaubnis"
    r"|(?:permanent|unlimited|indefinite|unbefristet\w*|dauerhaft\w*) (?:\w+ )?(?:work|resid|right|permission"
    r"|arbeitserl|aufenthalt)", re.I)
_CITIZEN = re.compile(r"\bcitizen|\bnationals? of\b|nationalit|staatsangeh|staatsbürger|eu-?bürger", re.I)
_ARE_YOU = re.compile(r"\bare you\b|\bdo you (?:hold|have|possess)\b|\b(?:sind|haben|besitzen) sie\b", re.I)
# Citizen questions that ask for more than the profile says (residence, the past, groups of countries)
_MORE_THAN_CITIZEN = re.compile(
    r"\bnon\b|\bnot\b|nicht|other\b|weitere|andere|more than|outside|außerhalb|\bthird|\bdritt|\bever\b|jemals|former"
    r"|previous|früher|\bborn\b|geboren|resid|wohn|\bliv(?:e|ing)\b|travel|family|parent|spouse|sanction|embargo|export"
    r"|\bgroup\b|listed|restricted|subject to|commonwealth|\bnato\b|schengen|oecd|country (?:where|in which)", re.I)
_EU_ASKED = re.compile(r"\beu\b|\beu-?bürger|european union|europäische\w* union|\beea\b|\bewr\b", re.I)
_COUNTRY_ASKED = re.compile(
    r"\b(?:citizens?|nationals?) of (?:any of (?:these|the following)(?: countries)?:? ?)?(?:the )?(?-i:[A-Z])"
    r"|\b(?:german|deutsche\w*|us|u\.s\.|american|british|uk|swiss|schweizer|austrian|österreichische\w*)\b"
    r".{0,20}(?:citizen|national|staats)", re.I)
_EU = set("""austria belgium bulgaria croatia cyprus czechia denmark estonia finland france germany greece hungary ireland
italy latvia lithuania luxembourg malta netherlands poland portugal romania slovakia slovenia spain sweden österreich
belgien bulgarien kroatien zypern tschechien dänemark estland finnland frankreich deutschland griechenland ungarn irland
italien lettland litauen luxemburg niederlande polen rumänien slowakei slowenien spanien schweden""".split()) | {
    "czech republic", "the netherlands"}
_NEXT_TO_EU = {"norway", "iceland", "liechtenstein", "switzerland", "norwegen", "island", "schweiz"}


def _has_words(text, words):
    """`words` stand in `text` as whole words ("no" is not in "i do not know", "male" not in "female")."""
    return bool(re.search(rf"(?<!\w){re.escape(words)}(?!\w)", text))


def pick_option(options, value):
    """The option that means `value`, or None: the same text; yes/ja, male/Herr and the like, also as an option's
    first word ("No, I hold a work permit"), but never a guess between two such options ("No, I am an EU citizen" /
    "No, I have a permit" is the user's call); an option that starts with it ("Berlin, Germany" for Berlin); then
    one that holds it, or is held by it, as whole words."""
    v = answers.normalize(str(value))
    if not v:
        return None
    norms = [(o, answers.normalize(o)) for o in options or []]
    for o, n in norms:
        if n == v:
            return o
    group = next((g for k, g in _SYNONYMS.items() if v == k or v in g), None)
    if group:
        for o, n in norms:
            if n in group:
                return o
        starts = [o for o, n in norms if n.split(" ", 1)[0] in group]
        if len(starts) == 1:
            return starts[0]
        if starts:
            return None
    for o, n in norms:
        if n.startswith(v + " "):
            return o
    for o, n in norms:
        if len(n) > 1 and (_has_words(n, v) or _has_words(v, n)):
            return o
    return None


def pick_many(options, value):
    """The options `value` names, for dropdowns that take several ("select all that apply"): one option, or several
    separated by ";" or ","; [] when it names none."""
    v = answers.normalize(str(value or ""))
    if not v:
        return []
    exact = next((o for o in options or [] if answers.normalize(o) == v), None)
    if exact:
        return [exact]
    parts = [p for p in re.split(r"\s*[;,]\s*", str(value)) if p.strip()]
    if len(parts) > 1:
        hits = [pick_option(options, p) for p in parts]
        if all(hits):
            return list(dict.fromkeys(hits))
    hit = pick_option(options, value)
    return [hit] if hit else []


def _answer_word(text):
    """yes / no / male / female when an option starts with it (in English or German), else None."""
    first = answers.normalize(text).split(" ", 1)[0]
    return next((word for word, group in _SYNONYMS.items() if first in group), None)


def fold_boxes(fields):
    """Checkboxes that are the answers to one question of which only one can be true (Yes / No, Male / Female /
    Diverse) as one choice field: kind "boxes", label = the question, `options` = the answers, `value` = the ticked
    one, `boxes` = {answer: checkbox id}. Every other field stays as it is, a list of things to tick too."""
    out, group = [], []

    def close():
        words = {_answer_word(f["option"]) for f in group}
        if {"yes", "no"} <= words or {"male", "female"} <= words:
            out.append({**group[0], "kind": "boxes", "label": group[0]["question"],
                        "options": [f["option"] for f in group],
                        "value": next((f["option"] for f in group if f.get("value")), ""),
                        "boxes": {f["option"]: f["id"] for f in group}})
        else:
            out.extend(group)
        group.clear()

    for f in fields or []:
        question = f.get("question") if f["kind"] == "checkbox" else ""
        # an answer that comes twice: the next question, under the same heading
        if group and (question != group[0]["question"] or f["option"] in [g["option"] for g in group]):
            close()
        (group if question else out).append(f)
    close()
    return out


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


def _own_words(personal, key, text):
    """The profile's texts for `key` (English, and `<key>_de`), the one in the label's language first."""
    texts = [str(personal.get(k) or "").strip() for k in (key, key + "_de")]
    return [t for t in (reversed(texts) if _GERMAN.search(text) else texts) if t]


def _permit_answer(field, text, personal):
    """Work permit and visa questions about employment in Germany: True / False for "do you have" / "do you need"
    (from sponsorship_needed), the words of residence_permit for "which one". None = the user answers."""
    if _ELSEWHERE.search(text) or _FREELANCE.search(text) or _HOW_LONG.search(text) or field.get("kind") == "date":
        return None
    permit = _own_words(personal, "residence_permit", text)
    without = _NEEDS.search(text) and _WITHOUT.search(text)  # "able to work without needing a visa?"
    asks_need = _NEEDS.search(text) and not without
    asks_have = without or _PERMISSION.search(text)
    sponsor = re.search("sponsor", text, re.I)
    if field.get("kind") not in CHOICE and (_OPEN_QUESTION.search(text) or not (asks_need or asks_have or sponsor)):
        return permit[0] if permit else None
    needs = personal.get("sponsorship_needed")
    if needs is None or needs == "":
        value = None
    else:
        needs = needs if isinstance(needs, bool) else str(needs).strip().lower() in ("yes", "true", "ja", "1")
        if asks_need or (sponsor and not asks_have):
            value = needs
        else:  # "Visa: Yes / No" alone can mean both, "Work permit: Yes / No" asks whether you have one
            value = not needs if asks_have or _HAS_PERMIT.search(text) else None
    options = field.get("options") or []
    if options and (value is None or not pick_option(options, "yes" if value else "no")):
        return next((o for o in (pick_option(options, x) for x in permit) if o), None)
    return value


def _citizen_answer(field, text, personal):
    """The citizenship from the profile (citizenship, citizenship_de, citizenship_country), or True / False for "are
    you a citizen of ...?". None = the user answers."""
    own, country = _own_words(personal, "citizenship", text), str(personal.get("citizenship_country") or "").strip()
    names = own + ([country] if country else [])
    if not names:
        return None
    if _ARE_YOU.search(text) and not _OPEN_QUESTION.search(text):
        if _MORE_THAN_CITIZEN.search(text):
            return None
        german = str(personal.get("citizenship_de") or "").strip()
        if any(re.search(rf"(?<!\w){re.escape(n)}(?:e|en|er|es)?(?!\w)" if n == german
                         else rf"(?<!\w){re.escape(n)}(?!\w)", text, re.I) for n in names):
            return True
        if _EU_ASKED.search(text):
            land = country.lower()
            return None if not land or land in _NEXT_TO_EU else land in _EU
        return False if _COUNTRY_ASKED.search(text) else None
    if field.get("kind") == "checkbox":
        return None
    if field.get("kind") in CHOICE and not field.get("options"):  # a list that fills while typing: countries
        return country or names[0]
    if field.get("options"):
        return next((o for o in (pick_option(field["options"], n) for n in names) if o), None)
    return names[0]


def sensitive_value(field, personal, job_text=""):
    """The answer to a personal question from the user's own personal_information.json (filled locally, never
    sent to Claude), or None when the file does not answer it. Salary also looks at the job ad (`job_text`)."""
    text = f"{field.get('label') or ''} {field.get('name') or ''}"
    p = personal or {}
    if re.search(r"salary|gehalt|vergütung|compensation", text, re.I):
        return _salary_answer(field, p, job_text)
    elif _WORK.search(text):
        value = _permit_answer(field, text, p)
    elif _CITIZEN.search(text):
        value = _citizen_answer(field, text, p)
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
    fields = fold_boxes(fields)

    def act(f, value, source):
        if f["kind"] == "boxes":  # tick the one box that says it
            option = pick_option(f["options"], value)
            if not option:
                return leave(f, "sensitive" if classify(f) == "sensitive" else "no answer")
            return actions.append({"id": f["boxes"][option], "kind": "checkbox", "value": "yes", "source": source})
        actions.append({"id": f["id"], "kind": f["kind"], "value": value, "source": source})

    def leave(f, reason):
        left.append({"id": f["id"], "label": f["label"], "reason": reason})

    def question(f):
        hit = answers.match(saved, f["label"])
        if hit:
            act(f, hit["answer"], "saved")
        elif f["kind"] in FREE_TEXT | CHOICE | {"number"}:
            if claude_answers is None:
                ask.append({"id": f["id"], "label": f["label"], "options": f.get("options") or [],
                            "kind": "radio" if f["kind"] == "boxes" else f["kind"]})
                return
            answer = str(claude_answers.get(f["id"]) or "").strip()
            if f["kind"] == "combo" and f.get("options"):
                answer = "; ".join(pick_many(f["options"], answer))
            elif f["kind"] in ("select", "radio", "boxes"):
                answer = pick_option(f.get("options"), answer) or ""
            elif f["kind"] == "checkbox":
                answer = "yes" if answer.lower() in YES else ""
            if answer:
                act(f, answer, "claude")
            else:
                leave(f, "no answer")
        else:
            leave(f, "no answer")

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
                if f["kind"] == "checkbox":  # a box on its own: ticked only when it says the answer
                    option = f.get("option") or f["label"]
                    says_it = pick_option([option], mine) if _answer_word(option) else mine.lower() in YES
                    mine = "yes" if says_it else "no"
                act(f, mine, "profile")
            else:
                leave(f, "sensitive")
        elif key == "letter_text" and not values.get(key):
            leave(f, "no CV yet: Generate first")
        elif key in PROFILE_KEYS:
            value = values.get(key)
            if value and key == "availability" and _GERMAN_START.search(f["label"]):
                value = "Ab sofort"
            if _listed(f):
                value = value and (_pick_found_via if key == "found_via" else pick_option)(f.get("options"), value)
                if not value and key != "found_via":
                    question(f)  # no option is the profile's value ("willing to relocate to the job's location?")
                    continue
            if value:
                act(f, value, "profile")
            else:
                leave(f, "no answer")
        else:
            question(f)
    return {"actions": actions, "left": left, "ask_claude": ask}


# ============================================================================ the page side (Playwright)
# Dropdowns built from an input (kind "combo": React-Select on Greenhouse job boards and many other sites): the
# input's value stays empty, the choice shows next to it (a "single-value", or one "multi-value" chip per choice; a
# placeholder while nothing is chosen) and the options exist only while the list is open. Widgets without that box
# keep the choice in the input itself.
_COMBO_VALUE_JS = r"""(el) => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  let box = el.closest('[class*="value-container"], [class*="valueContainer"], [class*="ValueContainer"]');
  if (!box && el.parentElement && el.parentElement.hasAttribute('data-value')) box = el.parentElement.parentElement;
  if (!box || box.querySelectorAll('input:not([type=hidden]):not([aria-hidden=true])').length > 1) return clean(el.value);
  if (box.querySelector('[class*="placeholder"], [id$="-placeholder"]')) return '';
  return box.innerText.split('\n').map(clean).filter(Boolean).join(', ');
}"""
# The options of an open dropdown: in the list its input controls, else any list on the page while the input says
# it is expanded. Tagged with data-hiretron-option so the fill step can click one.
_COMBO_OPTIONS_JS = r"""(el) => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const owners = [el, el.closest('[role=combobox]')].filter(Boolean);
  const ids = owners.flatMap(o => ((o.getAttribute('aria-controls') || '') + ' ' + (o.getAttribute('aria-owns') || ''))
    .split(/\s+/)).filter(Boolean);
  const list = ids.map(i => document.getElementById(i)).find(l => l && l.querySelector('[role=option]'));
  if (!list && !owners.some(o => o.getAttribute('aria-expanded') === 'true')) return [];
  const opts = [...(list || document).querySelectorAll('[role=option]')]
    .filter(o => o.getClientRects().length && o.getAttribute('aria-disabled') !== 'true');
  document.querySelectorAll('[data-hiretron-option]').forEach(o => o.removeAttribute('data-hiretron-option'));
  opts.forEach((o, i) => o.setAttribute('data-hiretron-option', String(i)));
  return opts.map(o => clean(o.innerText));
}"""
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
  const comboValue = COMBO_VALUE_JS;
  const seenRadio = new Set();
  for (const el of document.querySelectorAll('input, textarea, select')) {
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || (tag === 'textarea' ? 'textarea' : tag === 'select' ? 'select' : 'text')).toLowerCase();
    // a dropdown built from an input: role=combobox on the input (React-Select) or on an element around it
    const combo = tag === 'input' && ['text', 'search'].includes(type) && (el.getAttribute('role') === 'combobox'
      || !!(el.parentElement && el.parentElement.closest('[role=combobox]')));
    if (['hidden', 'submit', 'button', 'reset', 'image', 'password'].includes(type) || (type === 'search' && !combo)) continue;
    if (el.disabled || (el.readOnly && !combo)) continue;
    if (el.getAttribute('aria-hidden') === 'true' && type !== 'file') continue;  // a hidden stand-in next to a dropdown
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
    const kind = combo ? 'combo' : tag === 'select' ? 'select' : tag === 'textarea' ? 'textarea'
      : type === 'checkbox' ? 'checkbox' : type === 'file' ? 'file'
      : (['email', 'tel', 'url', 'number', 'date'].includes(type) ? type : 'text');
    const value = kind === 'checkbox' ? (el.checked ? 'on' : '')
      : kind === 'file' ? (el.files && el.files.length ? el.files[0].name : '')
      : kind === 'select' ? (el.selectedIndex > 0 ? clean(el.options[el.selectedIndex].text) : '')
      : kind === 'combo' ? comboValue(el)
      : el.value;
    let label = labelOf(el), answer = {};
    if (kind === 'checkbox') {
      const q = groupQuestion(el);
      if (q && q !== label) { answer = {question: q, option: label}; label = q + ': ' + label; }
    }
    out.push({hid: id, kind, label, ...answer, name: el.name || el.id || '',
              required: el.required || el.getAttribute('aria-required') === 'true', value,
              options: kind === 'select' ? [...el.options].map(o => clean(o.text)).filter(Boolean) : [],
              ctx: ctxOf(el), in_form: !!el.closest('form')});
  }
  return out;
}""".replace("COMBO_VALUE_JS", _COMBO_VALUE_JS)
_OPTION_LABEL_JS = r"""(el) => {
  const byFor = el.id ? document.querySelector('label[for="' + CSS.escape(el.id) + '"]') : null;
  const wrap = el.closest('label');
  return ((byFor && byFor.innerText) || (wrap && wrap.innerText) || el.getAttribute('aria-label') || el.value || '')
    .replace(/\s+/g, ' ').trim();
}"""
_MARK_JS = """(el, colour) => {
  if (el.getAttribute('role') === 'combobox') el = el.closest('[class*="control"], [class*="Control"]') || el;
  el.style.outline = '2px solid ' + colour; el.style.outlineOffset = '1px'; }"""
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


def _combo_options(el, wait, want=None):
    """The options of the open dropdown, waiting up to `wait` seconds for some (for `want` among them, if given)."""
    import time
    end = time.time() + wait
    while True:
        texts = el.evaluate(_COMBO_OPTIONS_JS)
        if (texts and (want is None or pick_many(texts, want))) or time.time() >= end:
            return texts
        time.sleep(0.15)


def _combo_open(el):
    """Open a dropdown built from an input with a click, as a person does, and return its options."""
    texts = el.evaluate(_COMBO_OPTIONS_JS)
    if texts:
        return texts
    el.click()
    texts = _combo_options(el, 0.8)
    if not texts and el.get_attribute("aria-expanded") != "true":
        el.press("ArrowDown")  # lists that open from the keyboard only
        texts = _combo_options(el, 0.5)
    return texts


def combo_options(page, fields, limit=300):
    """Fill in the options of the empty input dropdowns: they exist only while the list is open, so each one is
    opened, read and closed again (Escape)."""
    for f in fields:
        if f["kind"] != "combo" or str(f.get("value") or "").strip():
            continue
        fi, hid = f["id"].split(":", 1)
        el = page.frames[int(fi)].locator(f'[data-hiretron-id="{hid}"]').first
        try:
            f["options"] = _combo_open(el)[:limit]
            el.press("Escape")
        except Exception:  # a field that went away
            f["options"] = []
    return fields


def _choose_combo(frame, el, wanted):
    """Choose `wanted` in a dropdown built from an input: open it and click the option (or each of several, separated
    by ; or ,), typing to search when the list does not show it (a city search fills only while typing). Returns
    what the dropdown shows then. Raises when it has no such option or does not take the choice; nothing is left
    half typed."""
    before = el.evaluate(_COMBO_VALUE_JS)
    texts = _combo_open(el)
    picks = pick_many(texts, wanted)
    if not picks:
        el.press_sequentially(str(wanted)[:30], delay=40)
        texts = _combo_options(el, 1.5 if texts else 5, want=wanted)
        picks = pick_many(texts, wanted)[:1]
    if not picks:
        typed = " ".join(el.input_value().split())
        if typed and not texts and el.evaluate(_COMBO_VALUE_JS) == typed:
            el.fill(str(wanted))  # no list at all: a text field with suggestions, which keeps what is typed
            return str(wanted)
        el.press("Escape")
        raise ValueError(f"no option {wanted!r}")
    for n, pick in enumerate(picks):
        if n:
            texts = _combo_open(el)
            if pick not in texts:
                raise ValueError(f"no option {pick!r}")
        frame.locator(f'[data-hiretron-option="{texts.index(pick)}"]').first.click()
    shown = el.evaluate(_COMBO_VALUE_JS)
    if not shown or shown == before:
        raise ValueError("the dropdown did not take the choice")
    return shown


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
            elif a["kind"] == "combo":
                a["value"] = _choose_combo(frame, loc.first, a["value"])  # the report shows what was chosen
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
        combo_options(page, fields)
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
                s = applications.settings(cfg)
                answer = claude_run(claude.answers_request(profiles.facts(prof), job, result["ask_claude"]),
                                    model=s["model"], effort=s["effort"], timeout=int(s["timeout_seconds"]),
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
    for f in fold_boxes(fields):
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
        for f in fold_boxes(fields):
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

    def restart(self, fields):
        """HIRETRON just filled these fields (a page the user moved on to): only later changes are the user's."""
        before = dict(self.first)
        self.first = {}
        self.see(fields)
        self.first = {**before, **self.first}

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
