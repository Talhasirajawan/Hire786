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
                "github", "website", "letter_text"}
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
    if answers.normalize(field.get("label")) == "name":
        return "full_name"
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
    }
    if folder:
        folder = Path(folder)
        for key, name in (("cv_file", "cv.pdf"), ("letter_file", "cover_letter.pdf")):
            if (folder / name).is_file():
                values[key] = str(folder / name)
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
                act(f, values[key], "profile")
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
