"""The one-button flow: from a job link to a filled application waiting for the user's Submit.

This first part is pure and unit tested: which link or button leads to the application (Apply / Bewerben), which
moves a multi-page form on (Next / Weiter) and which would submit it (never clicked), how a thank-you page looks,
and the progress lines `main.py apply --auto` prints for the dashboard."""
import json
import re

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
