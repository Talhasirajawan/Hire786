"""The truth check: compare Claude's output with the applicant's facts before anything is built.

Every bullet gets a status (unchanged / translated / edited / new), the original it came from, and flags: numbers
that are not in the profile, and words from the human-voice ban list. Skills the profile does not list are removed,
unless the applicant allows new lines (`applier.new_lines`): then they stay and are listed in `added_skills`.
Nothing here calls Claude; the user decides about every flagged line in the review."""
import copy
import json
import re

from . import style


class ValidationError(Exception):
    pass


_NUMBER = re.compile(r"\d+(?:[.,]\d+)?\+?%?")


def numbers(text):
    """Numbers as written: "100+", "95%", "3,5"."""
    return set(_NUMBER.findall(text or ""))


def _core(token):
    return re.sub(r"[+%]", "", token).replace(",", ".")


def _cores(text):
    return {_core(t) for t in numbers(text)}


def _norm(text):
    return re.sub(r"\s+", " ", text or "").strip()


def _number_flags(text, allowed):
    seen, flags = set(), []
    for token in _NUMBER.findall(text or ""):
        if _core(token) not in allowed and token not in seen:
            seen.add(token)
            flags.append(f'number "{token}" not in your profile')
    return flags


def _style_flags(text, lang):
    return [f"sounds generated: '{w}'" for w in style.lint(text, lang)]


def _check_bullet(eid, pos, raw, profile_bullets, bank_texts, all_numbers, lang):
    text = _norm(raw.get("text"))
    base = raw.get("base")
    if not isinstance(base, int) or isinstance(base, bool) or not 0 <= base < len(profile_bullets):
        base = None
    if base is None:  # Claude may have copied a profile line without saying so
        base = next((i for i, pb in enumerate(profile_bullets) if _norm(pb) == text), None)
    original = profile_bullets[base] if base is not None else ""
    if (base is not None and _norm(original) == text) or text in bank_texts:
        status = "unchanged"
    elif base is not None:
        status = "translated" if lang == "de" else "edited"
    else:
        status = "new"
    flags = []
    if status != "unchanged":
        flags += _number_flags(text, _cores(original) if base is not None else all_numbers)
    flags += _style_flags(text, lang)
    return {"key": f"{eid}.{pos}", "text": text, "base": base, "rank": raw.get("rank"), "status": status,
            "original": original, "flags": flags, "decision": None}


def _check_entries(raw_entries, facts_entries, kind, bank_entries, all_numbers, lang, fill_missing):
    by_id = {e["id"]: e for e in facts_entries}
    out, seen = [], set()
    for raw in raw_entries or []:
        eid = raw.get("id")
        if eid not in by_id:
            raise ValidationError(f"Claude returned an unknown {kind} entry: {eid!r}")
        if eid in seen:
            continue
        seen.add(eid)
        profile_bullets = by_id[eid]["bullets"]
        bank_texts = {_norm(b["text"]) for b in bank_entries if b.get("entry_id") == eid and b.get("lang") == lang}
        raw_bullets = [b for b in raw.get("bullets") or [] if _norm(b.get("text"))]
        if not raw_bullets:  # never print a job without bullets: fall back to the profile's first two
            raw_bullets = [{"text": t, "base": i, "rank": i + 1} for i, t in enumerate(profile_bullets[:2])]
        bullets = [_check_bullet(eid, pos, b, profile_bullets, bank_texts, all_numbers, lang)
                   for pos, b in enumerate(raw_bullets)]
        out.append({"id": eid, "bullets": bullets, "flags": style.lint_entry([b["text"] for b in bullets])})
    if fill_missing:
        for entry in facts_entries:
            if entry["id"] not in seen:
                bullets = [_check_bullet(entry["id"], i, {"text": t, "base": i, "rank": i + 1}, entry["bullets"],
                                         set(), all_numbers, lang) for i, t in enumerate(entry["bullets"][:2])]
                out.append({"id": entry["id"], "bullets": bullets, "flags": []})
        order = [e["id"] for e in facts_entries]
        out.sort(key=lambda e: order.index(e["id"]))
    return out


def check(content, facts, bank_entries, lang, new_lines=False):
    """Claude's raw output -> the reviewed content the templates print (see module doc). Raises ValidationError."""
    if not isinstance(content, dict):
        raise ValidationError("Claude's output is not a JSON object")
    lang = "de" if lang == "de" else "en"
    out = copy.deepcopy(content)
    all_numbers = _cores(json.dumps(facts, ensure_ascii=False))
    notes = [n for n in out.get("notes") or [] if isinstance(n, str)]

    out["work"] = _check_entries(content.get("work"), facts.get("work") or [], "work", bank_entries,
                                 all_numbers, lang, fill_missing=True)
    out["projects"] = _check_entries(content.get("projects"), facts.get("projects") or [], "project",
                                     bank_entries, all_numbers, lang, fill_missing=False)

    known = {i.lower(): i for g in facts.get("skills") or [] for i in g.get("items") or []}
    skills, added = [], []
    for group in content.get("skills") or []:
        items = []
        for item in group.get("items") or []:
            if str(item).lower() in known:
                items.append(known[str(item).lower()])
            elif new_lines and str(item).strip():
                items.append(str(item).strip())
                added.append(str(item).strip())
            else:
                notes.append(f'Claude suggested the skill "{item}"; add it to your profile if it is true')
        if items:
            skills.append({"domain": group.get("domain") or "", "items": items})
    out["skills"] = skills
    out["added_skills"] = added

    out["profile"] = _norm(content.get("profile"))
    profile_numbers = set(all_numbers)
    if new_lines:  # the profile may sum up a new bullet; other numbers (years of experience) still need the facts
        profile_numbers |= {n for e in out["work"] + out["projects"] for b in e["bullets"] if b["status"] == "new"
                            for n in _cores(b["text"])}
    out["profile_flags"] = _number_flags(out["profile"], profile_numbers) + _style_flags(out["profile"], lang)
    letter = dict(content.get("cover_letter") or {})
    letter["paragraphs"] = [_norm(p) for p in letter.get("paragraphs") or [] if _norm(p)]
    letter["paragraph_flags"] = [_number_flags(p, all_numbers) + _style_flags(p, lang) for p in letter["paragraphs"]]
    out["cover_letter"] = letter
    out["notes"] = notes
    out["language"] = lang
    return out


def _number_flagged(flags):
    return any(f.startswith('number "') for f in flags or [])


def auto_resolve(content, facts, new_lines=False):
    """Fix what a reviewer would have caught, for the one-button flow (no review step): a changed line whose
    numbers are not in the profile goes back to the user's original line, a new line like that is left out (kept when
    the applicant allows new lines), and a profile paragraph like that is replaced by the profile's own summary.
    Each fix is noted."""
    out = copy.deepcopy(content)
    notes = list(out.get("notes") or [])
    by_id = {e["id"]: e for key in ("work", "projects") for e in facts.get(key) or []}
    for key in ("work", "projects"):
        for entry in out.get(key) or []:
            kept = []
            for b in entry.get("bullets") or []:
                if _number_flagged(b.get("flags")):
                    if b.get("original"):
                        notes.append(f'Kept your original line (a number had changed): "{b["original"][:70]}"')
                        b.update(text=b["original"], status="unchanged",
                                 flags=[f for f in b["flags"] if not f.startswith('number "')])
                    elif not new_lines:
                        notes.append(f'Left out a new line with a number that is not in your profile: "{b["text"][:70]}"')
                        continue
                kept.append(b)
            if not kept and entry["id"] in by_id:  # never an empty job
                kept = [{"key": f'{entry["id"]}.{i}', "text": t, "base": i, "rank": i + 1, "status": "unchanged",
                         "original": t, "flags": [], "decision": None}
                        for i, t in enumerate(by_id[entry["id"]]["bullets"][:2])]
            entry["bullets"] = kept
    if _number_flagged(out.get("profile_flags")) and facts.get("summary"):
        notes.append("Used your own profile summary: Claude's profile paragraph had a number that is not in your profile")
        out["profile"], out["profile_flags"] = facts["summary"], []
    out["notes"] = notes
    return out
