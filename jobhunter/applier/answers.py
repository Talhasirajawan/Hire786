"""Saved answers to application-form questions (data/applier/answers.json, git-ignored): the user's own answers,
saved after a submit (the one-button flow keeps what the user typed, forms.AnswerTracker) or by "Remember
answers", and reused when the same question comes up again."""
import json
import re
from datetime import date
from pathlib import Path

_GENDER_TAG = re.compile(r"\((?:\s*[mwfdxgn]\s*[/|,]?)+\)|\(all genders\)|\(alle geschlechter\)", re.I)
MATCH_SHARE = 0.8


def normalize(label):
    """Lower case, no gender tags, no punctuation: "Notice period (in weeks)*" -> "notice period in weeks"."""
    text = _GENDER_TAG.sub(" ", (label or "").lower())
    return re.sub(r"\s+", " ", re.sub(r"[^\w]+", " ", text)).strip()


def load(path):
    path = Path(path)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


def save(path, entries):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(entries, ensure_ascii=False, indent=1), encoding="utf-8")


def match(entries, label, exact=False):
    """The saved answer for this question: same normalized text, or (unless exact) at least 80 % shared words."""
    norm = normalize(label)
    for e in entries:
        if e.get("norm") == norm:
            return e
    if exact or not norm:
        return None
    words = set(norm.split())
    best, best_share = None, 0.0
    for e in entries:
        other = set((e.get("norm") or "").split())
        if not other:
            continue
        share = len(words & other) / max(len(words), len(other))
        if share > best_share:
            best, best_share = e, share
    return best if best_share >= MATCH_SHARE else None


def remember(entries, label, answer, kind):
    """A new list with this answer stored; the newest answer for a question replaces an older one."""
    norm = normalize(label)
    kept = [e for e in entries if e.get("norm") != norm]
    if not norm or not str(answer or "").strip():
        return kept if norm else list(entries)
    return kept + [{"question": label, "norm": norm, "answer": str(answer).strip(), "kind": kind,
                    "date": date.today().isoformat()}]
