"""Approved lines: every CV line the user approved or edited, saved per job entry and language so later runs can
reuse the user's own wording (data/applier/approved_lines.json, git-ignored)."""
import json
import re
from datetime import date
from pathlib import Path

# Words too common in job ads and CVs to say anything about a match.
STOP = {
    "with", "that", "this", "from", "have", "your", "will", "they", "their", "about", "into", "over", "more", "were",
    "test", "tests", "team", "work", "experience", "years", "using", "used",
    "und", "oder", "eine", "einen", "einem", "einer", "mit", "für", "sowie", "durch", "über", "deine", "ihre",
    "wir", "sie", "werden", "auch", "sind",
}


def load(path):
    path = Path(path)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


def save(path, entries):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(entries, ensure_ascii=False, indent=1), encoding="utf-8")


def keywords(text):
    """Lower-case words of 4+ letters, minus very common ones."""
    return {w for w in re.findall(r"[^\W\d_]{4,}", (text or "").lower()) if w not in STOP}


def add(entries, *, entry_id, base, lang, text, keywords):
    """A new list with this line added (the same entry, language and text is stored once)."""
    text = (text or "").strip()
    if not text or any(e["entry_id"] == entry_id and e["lang"] == lang and e["text"] == text for e in entries):
        return list(entries)
    return list(entries) + [{"entry_id": entry_id, "base": base, "lang": lang, "text": text,
                             "keywords": sorted(keywords or []), "date": date.today().isoformat()}]


def follow(entries, places):
    """The lines after the profile's jobs moved: `places` = {"w0": "w1", "w2": None}; None = the job is gone."""
    return [{**e, "entry_id": places.get(e["entry_id"], e["entry_id"])} for e in entries
            if places.get(e["entry_id"], e["entry_id"])]


def select(entries, ad_text, limit=30):
    """The lines that best match a job ad: most shared keywords first, newest first on a tie."""
    ad = keywords(ad_text)
    ranked = sorted(enumerate(entries), key=lambda ie: (len(ad & set(ie[1].get("keywords") or [])),
                                                        ie[1].get("date", ""), ie[0]), reverse=True)
    return [e for _, e in ranked[:limit]]
