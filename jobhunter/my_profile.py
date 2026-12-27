"""Settings › My profile: the three profile files as one (`Store`: read, save with the version before kept, go back)
and the comparison of an uploaded CV with them (`compare` -> changes the user ticks -> `apply`). Design:
docs/superpowers/specs/2026-12-27-my-profile-design.md"""
import copy
import hashlib
import json
import os
import re
import threading
import unicodedata
import uuid
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

from .applier import bank, profile as applier_profile

FILES = {"personal_information": "personal_information.json", "profile_data": "profile_data.json",
         "experience_data": "experience_data.json"}
KEEP = 10  # earlier versions
OLD_FIELDS = ("portal_login_password", "username", "driving_licence")  # of an older tool: nothing reads them

JOBS = ("experience_data", "professional_experience")
PROJECTS = ("experience_data", "projects")
SKILLS = ("experience_data", "skills")
EDUCATION = ("profile_data", "education")
LANGUAGES = ("profile_data", "languages")
CERTIFICATES = ("profile_data", "certifications")
ACHIEVEMENTS = ("profile_data", "achievements")
LISTS = (JOBS, PROJECTS, SKILLS, EDUCATION, LANGUAGES, CERTIFICATES, ACHIEVEMENTS)


class Changed(Exception):
    """The files changed after the page read them."""


# ============================================================================ the files
def _text(value):
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


def _is_empty(entry):
    """An entry the user added and never filled in."""
    return not any(str(v).strip() for k, x in entry.items() if k not in ("_id", "is_tailored")
                   for v in (x if isinstance(x, list) else [x]) if v not in (None, False))


def cleaned(profiles):
    """The profile as it is saved: checked, without empty entries and the old tool's fields. ValueError = not saved."""
    if not isinstance(profiles, dict) or set(profiles) != set(FILES) \
            or not all(isinstance(p, dict) for p in profiles.values()):
        raise ValueError("the profile is incomplete")
    out = copy.deepcopy(profiles)
    for key in OLD_FIELDS:
        out["personal_information"].pop(key, None)
    for file, key in LISTS:
        if key not in out[file]:
            continue
        entries = out[file][key]
        if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
            raise ValueError(f"{key} must be a list of entries")
        out[file][key] = [e for e in entries if not _is_empty(e)]
    applier_profile.facts({"personal": out["personal_information"], "profile": out["profile_data"],
                           "experience": out["experience_data"]})  # what the applier could not read fails here
    return out


class Store:
    def __init__(self, folder, bank_path=None):
        self.folder, self.bank_path = Path(folder), bank_path
        self.earlier = self.folder / "earlier"
        self.lock = threading.RLock()

    def read(self):
        out = {}
        for name, file in FILES.items():
            path = self.folder / file
            out[name] = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
            if not isinstance(out[name], dict):
                raise ValueError(f"{file} must contain a JSON object")
        return out

    @staticmethod
    def version(profiles):
        return hashlib.sha1(json.dumps(profiles, sort_keys=True).encode("utf-8")).hexdigest()

    def _earlier(self):
        """The kept versions, newest first."""
        return sorted((d for d in self.earlier.iterdir() if d.is_dir()), key=lambda d: d.name, reverse=True) \
            if self.earlier.is_dir() else []

    def state(self):
        with self.lock:
            profiles = self.read()
            return {"profiles": profiles, "version": self.version(profiles),
                    "earlier": [{"id": d.name, "saved": datetime.strptime(d.name[:15], "%Y%m%d-%H%M%S").astimezone()
                                 .isoformat(timespec="seconds")} for d in self._earlier()]}

    def _keep(self, profiles):
        """The present version goes to earlier/; the oldest ones beyond KEEP are deleted."""
        name = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        folder = self.earlier / name
        folder.mkdir(parents=True)
        for key, file in FILES.items():
            (folder / file).write_text(_text(profiles[key]), encoding="utf-8")
        for old in self._earlier()[KEEP:]:
            for file in FILES.values():
                (old / file).unlink(missing_ok=True)
            old.rmdir()

    def save(self, profiles, version):
        """Save the whole profile that was read as `version`; the version before is kept. Returns the new state."""
        new = cleaned(profiles)
        with self.lock:
            before = self.read()
            if version != self.version(before):
                raise Changed("The profile was changed somewhere else in the meantime. Reload the page, then try again.")
            if new == before:
                return self.state()
            kept = {**before, "personal_information": {k: v for k, v in before["personal_information"].items()
                                                       if k not in OLD_FIELDS}}
            if any(before.values()) and kept != new:
                self._keep(kept)
            self.folder.mkdir(parents=True, exist_ok=True)
            for name, file in FILES.items():
                if new[name] != before[name] or not (self.folder / file).is_file():
                    temporary = self.folder / (file + ".tmp")
                    temporary.write_text(_text(new[name]), encoding="utf-8")
                    os.replace(temporary, self.folder / file)
            if self.bank_path and Path(self.bank_path).is_file():
                lines = bank.load(self.bank_path)
                moved = bank.follow(lines, {**_places(before, new, JOBS, "w"), **_places(before, new, PROJECTS, "p")})
                if moved != lines:
                    bank.save(self.bank_path, moved)
            return self.state()

    def go_back(self, version_id):
        with self.lock:
            folder = next((d for d in self._earlier() if d.name == version_id), None)
            if not folder:
                raise ValueError("this version is not there any more")
            old = {name: json.loads((folder / file).read_text(encoding="utf-8")) for name, file in FILES.items()}
            return self.save(old, self.version(self.read()))


def _identity(entry):
    return entry.get("_id") or tuple(_key(entry.get(k)) for k in ("company_name", "job_title", "name", "start_date"))


def _places(before, after, where, letter):
    """{"w0": "w1", "w2": None}: where each job (project) of `before` stands in `after`; None = it is gone."""
    old, new = ((p[where[0]].get(where[1]) or []) for p in (before, after))
    ids = [_identity(e) for e in new]
    left = [i for i in range(len(new))]
    out = {}
    for i, entry in enumerate(old):
        hit = next((j for j in left if ids[j] == _identity(entry)), None)
        if hit is None and i in left and not any(_identity(o) == ids[i] for o in old):
            hit = i  # renamed in place
        if hit is not None:
            left.remove(hit)
        out[f"{letter}{i}"] = None if hit is None else f"{letter}{hit}"
    return out


# ============================================================================ comparing a CV
def _key(text):
    """Letters and digits only: line breaks, hyphenation, dashes and quotes of a PDF make no difference."""
    text = unicodedata.normalize("NFKC", str(text or "")).casefold()
    return "".join(c for c in text if c.isalnum())


def _alike(a, b):
    a, b = _key(a), _key(b)
    if not a or not b:
        return 0.0
    return 1.0 if a == b else SequenceMatcher(None, a, b, autojunk=False).ratio()


_MONTHS = {m: n for n, names in enumerate((
    "jan januar january", "feb februar february", "mar mär mrz märz march", "apr april", "may mai", "jun juni june",
    "jul juli july", "aug august", "sep sept september", "oct okt october oktober", "nov november",
    "dec dez december dezember"), 1) for m in names.split()}


def _month(text):
    """(year, month) of "07.2021", "7/2021", "July 2021", "2021"; "" and "Present" count as still running."""
    text = str(text or "").strip().casefold()
    if not text or re.search(r"present|heute|today|now|current|aktuell|ongoing|laufend", text):
        return (9999, 12)
    year = re.search(r"(?:19|20)\d\d", text)
    if not year:
        return None
    month = re.search(r"\b(\d{1,2})\s*[./-]\s*(?:19|20)\d\d", text)
    if month and 1 <= int(month.group(1)) <= 12:
        return (int(year.group()), int(month.group(1)))
    word = re.search(r"[a-zäöü]+", text)
    return (int(year.group()), _MONTHS.get(word.group(), 0) if word else 0)


def _same(kind, a, b):
    if kind == "date":
        return _month(a) == _month(b) if _month(a) and _month(b) else _key(a) == _key(b)
    if kind == "phone":
        return re.sub(r"\D", "", str(a)) == re.sub(r"\D", "", str(b))
    if kind == "link":
        return re.sub(r"^https?://(www\.)?|/+$", "", str(a).casefold()) == re.sub(r"^https?://(www\.)?|/+$", "",
                                                                               str(b).casefold())
    return _key(a) == _key(b)


def _pairs(ours, theirs, alike, enough):
    """[(index in ours, index in theirs)]: the best matches first, each entry once."""
    scored = sorted(((alike(a, b), -abs(i - j), i, j) for i, a in enumerate(ours) for j, b in enumerate(theirs)),
                    reverse=True)
    left, right, out = set(range(len(ours))), set(range(len(theirs))), []
    for score, _, i, j in scored:
        if score >= enough and i in left and j in right:
            left.discard(i)
            right.discard(j)
            out.append((i, j))
    return sorted(out)


class _Changes(list):
    def note(self, kind, group, entry, what, before, after, *ops):
        self.append({"id": len(self), "kind": kind, "group": group, "entry": entry, "what": what,
                     "before": str(before or ""), "after": str(after or ""), "ticked": kind != "missing", "note": "",
                     "ops": [list(op) for op in ops]})


# (file, key of the entry's list, label in the page, text lines of an entry, fields: key, label, kind)
_ENTRIES = (
    (JOBS, "work_history", "Jobs", "Job", "responsibilities", (
        ("job_title", "Job title", ""), ("company_name", "Company", ""), ("company_location", "Place", ""),
        ("start_date", "From", "date"), ("end_date", "Until", "date"))),
    (EDUCATION, "education", "Education", "Education", "details", (
        ("type_of_degree", "Degree", ""), ("degree", "Subject", ""), ("institution_name", "School", ""),
        ("education_location", "Place", ""), ("start_year", "From", "date"), ("end_year", "Until", "date"))),
    (PROJECTS, "projects", "Projects", "Project", "descriptions", (
        ("name", "Name", ""), ("location", "Place", ""), ("start_date", "From", "date"), ("end_date", "Until", "date"))),
)


def _title(entry):
    names = [entry.get(k) for k in ("job_title", "company_name", "name", "type_of_degree", "degree", "institution_name")]
    return ", ".join(str(n).strip() for n in names if n and str(n).strip())


def _entry_alike(a, b):
    """How sure it is that two jobs (projects, degrees) are the same one."""
    if "company_name" in a or "company_name" in b:
        x, y = _key(a.get("company_name")), _key(b.get("company_name"))
        if not x or not y or not (x in y or y in x or SequenceMatcher(None, x, y).ratio() >= 0.8):
            return 0.0
        return 0.5 + 0.25 * _alike(a.get("job_title"), b.get("job_title")) \
            + 0.25 * (_month(a.get("start_date")) == _month(b.get("start_date")))
    if "name" in a or "name" in b:
        return _alike(a.get("name"), b.get("name"))
    subject = _alike(" ".join(str(a.get(k) or "") for k in ("type_of_degree", "degree")),
                     " ".join(str(b.get(k) or "") for k in ("type_of_degree", "degree")))
    return max(subject, _alike(a.get("institution_name"), b.get("institution_name")) * 0.9)


def _compare_entries(out, cv, profiles):
    for (file, key), cv_key, group, one, lines_key, fields in _ENTRIES:
        ours, theirs = profiles[file].get(key) or [], cv.get(cv_key) or []
        pairs = _pairs(ours, theirs, _entry_alike, 0.5 if key == JOBS[1] else 0.6)
        for i, j in pairs:
            mine, new, name = ours[i], theirs[j], _title(ours[i])
            degree = ("type_of_degree", "degree")
            same_degree = _same("", *(" ".join(str(e.get(k) or "") for k in degree) for e in (mine, new)))
            for field, label, kind in fields:
                value = str(new.get(field) or "").strip()
                if not value and not (field in ("end_date", "end_year") and new.get(field) == ""):
                    continue  # the CV does not say
                if (field in degree and same_degree) or _same(kind, mine.get(field), value):
                    continue
                out.note("changed", group, name, label, mine.get(field), value or "today",
                         ("set", [file, key, i, field], value))
            if new.get(lines_key):
                _compare_lines(out, group, name, [file, key, i, lines_key], mine.get(lines_key) or [], new[lines_key])
        for j in sorted(set(range(len(theirs))) - {j for _, j in pairs}):
            new = theirs[j]
            entry = {**{f: str(new.get(f) or "").strip() for f, _, _ in fields},
                     lines_key: [str(t).strip() for t in new.get(lines_key) or [] if str(t).strip()]}
            if key == JOBS[1]:
                entry = {"_id": str(uuid.uuid4()), "is_tailored": True, **entry}
            dates = " – ".join(x for x in (entry[fields[-2][0]], entry[fields[-1][0]] or "today") if entry[fields[-2][0]])
            out.note("new", group, _title(entry), one, "",
                     "\n".join([x for x in (_title(entry), dates) if x] + ["• " + t for t in entry[lines_key]]),
                     ("add", [file, key], entry))
        if theirs:
            for i in sorted(set(range(len(ours))) - {i for i, _ in pairs}):
                out.note("missing", group, _title(ours[i]), one, _title(ours[i]), "", ("remove", [file, key, i], None))


def _compare_lines(out, group, name, path, ours, theirs):
    ours = [str(t) for t in ours]
    theirs = [re.sub(r"^\s*[-–—•]\s*", "", str(t)).strip() for t in theirs if str(t).strip()]
    pairs = _pairs(ours, theirs, _alike, 0.6)
    for i, j in pairs:
        if not _same("", ours[i], theirs[j]):
            out.note("changed", group, name, "Bullet", ours[i], theirs[j], ("set", path + [i], theirs[j]))
    for j in sorted(set(range(len(theirs))) - {j for _, j in pairs}):
        out.note("new", group, name, "Bullet", "", theirs[j], ("add", path, theirs[j]))
    for i in sorted(set(range(len(ours))) - {i for i, _ in pairs}):
        out.note("missing", group, name, "Bullet", ours[i], "", ("remove", path + [i], None))


def _skill(text):
    return re.sub(r"[\s\-–./]+", "", str(text).casefold())  # keeps C, C# and C++ apart


def _compare_skills(out, cv, profiles):
    file, key = SKILLS
    ours, theirs = profiles[file].get(key) or [], cv.get("skills") or []
    items = applier_profile._items
    known = {_skill(x) for s in ours for x in items(s.get("technologies"))}
    in_cv = {_skill(x) for s in theirs for x in items(s.get("technologies"))}
    pairs = {j: i for i, j in _pairs(ours, theirs, lambda a, b: _alike(a.get("domain"), b.get("domain")), 0.75)}
    for j, new in enumerate(theirs):
        fresh = []
        for x in items(new.get("technologies")):
            if _skill(x) not in known:
                known.add(_skill(x))
                fresh.append(x)
        if not fresh:
            continue
        if j in pairs:
            out.note("new", "Skills", ours[pairs[j]].get("domain") or "", "Skills", "", ", ".join(fresh),
                     ("add_items", [file, key, pairs[j], "technologies"], fresh))
        else:
            domain = str(new.get("domain") or "").strip()
            out.note("new", "Skills", domain, "Skill group", "", f"{domain}: {', '.join(fresh)}" if domain else ", ".join(fresh),
                     ("add", [file, key], {"domain": domain, "technologies": (
                         " | " if "|" in str(new.get("technologies")) else ", ").join(fresh)}))
    for i, mine in enumerate(ours if in_cv else []):
        have = items(mine.get("technologies"))
        gone = [x for x in have if _skill(x) not in in_cv]
        if gone:
            op = ("remove", [file, key, i], None) if len(gone) == len(have) else (
                "remove_items", [file, key, i, "technologies"], gone)
            out.note("missing", "Skills", mine.get("domain") or "", "Skills", ", ".join(gone), "", op)


def _compare_small(out, cv, profiles):
    """Languages, certificates and achievements: one line of text and one more field each."""
    other = {CERTIFICATES: ACHIEVEMENTS, ACHIEVEMENTS: CERTIFICATES}
    texts = {LANGUAGES: "language", CERTIFICATES: "certificate", ACHIEVEMENTS: "text"}
    for where, cv_key, one, more, more_label, kind, enough in (
            (LANGUAGES, "languages", "Language", "proficiency", "Level", "", 0.9),
            (CERTIFICATES, "certifications", "Certificate", "issue_year", "Date", "date", 0.75),
            (ACHIEVEMENTS, "achievements", "Achievement", "date", "Date", "date", 0.75)):
        (file, key), field, group = where, texts[where], one + "s"
        ours, theirs = profiles[file].get(key) or [], cv.get(cv_key) or []
        pairs = _pairs(ours, theirs, lambda a, b: _alike(a.get(field), b.get(field)), enough)
        for i, j in pairs:
            mine, new = ours[i], theirs[j]
            for f, label, k in ((field, one, ""), (more, more_label, kind)):
                if str(new.get(f) or "").strip() and not _same(k, mine.get(f), new[f]):
                    out.note("changed", group, mine.get(field), label, mine.get(f), new[f], ("set", [file, key, i, f], new[f]))
        elsewhere, cv_elsewhere = [], []
        if where in other:  # a certificate the CV reader took for an achievement, or the other way round
            f2, k2 = other[where]
            elsewhere = [e.get(texts[other[where]]) for e in profiles[f2].get(k2) or []]
            cv_elsewhere = [e.get(texts[other[where]]) for e in cv.get(k2) or []]
        for j in sorted(set(range(len(theirs))) - {j for _, j in pairs}):
            new = theirs[j]
            if any(_alike(x, new.get(field)) >= enough for x in elsewhere):
                continue
            after = ", ".join(str(x) for x in (new.get(field), new.get("certification_provider"), new.get(more)) if x)
            out.note("new", group, "", one, "", after, ("add", [file, key], dict(new)))
        for i in sorted(set(range(len(ours))) - {i for i, _ in pairs}) if theirs else ():
            if not any(_alike(x, ours[i].get(field)) >= enough for x in cv_elsewhere):
                out.note("missing", group, "", one, ours[i].get(field), "", ("remove", [file, key, i], None))


def compare(cv, profiles, source=None):
    """What an uploaded CV (the dict of cv_import.read_cv) says differently, as a list of changes:
    {"id", "kind": new | changed | missing, "group", "entry", "what", "before", "after", "ticked", "note", "ops"}.
    `source` = the text of the PDF: what Claude did not copy from it word for word is marked and not ticked."""
    out = _Changes()
    p, d, e = (profiles[k] for k in FILES)
    name = str(cv.get("name") or "").strip()
    if name and not _same("", d.get("name") or f"{p.get('first_name') or ''}{p.get('last_name') or ''}", name):
        first, _, last = name.partition(" ")
        out.note("changed" if d.get("name") else "new", "Contact", "", "Name", d.get("name"), name,
                 ("set", ["profile_data", "name"], name), ("set", ["personal_information", "first_name"], first),
                 ("set", ["personal_information", "last_name"], last))
    for cv_key, key, label, kind, both in (
            ("email", "email", "Email", "", True), ("phone", "phone", "Phone", "phone", True),
            ("location", "address", "Place on the CV", "", False), ("linkedin", "linkedin", "LinkedIn", "link", False),
            ("github", "github", "GitHub", "link", False), ("website", "portfolio", "Website", "link", False)):
        value, mine = str(cv.get(cv_key) or "").strip(), d.get(key) or (p.get(key) if both else "")
        if value and not _same(kind, mine or "", value):
            out.note("changed" if mine else "new", "Contact", "", label, mine, value, ("set", ["profile_data", key], value),
                     *([("set", ["personal_information", key], value)] if both else []))
    for cv_key, key, label, target, file in (
            ("headline", "title", "Job title on the CV", e, "experience_data"),
            ("summary", "summary", "Profile text", e, "experience_data"),
            ("availability", "availability", "Availability line", p, "personal_information")):
        value = str(cv.get(cv_key) or "").strip()
        if value and not _same("", target.get(key), value):
            out.note("changed" if target.get(key) else "new", "Top of the CV", "", label, target.get(key), value,
                     ("set", [file, key], value))
    _compare_entries(out, cv, profiles)
    _compare_skills(out, cv, profiles)
    _compare_small(out, cv, profiles)
    if source is not None:
        text = _key(source)
        for c in out:
            if c["kind"] != "missing" and c["what"] in ("Bullet", "Profile text") and _key(c["after"]) not in text:
                c.update(note="These words were not found in the PDF. Check them before you tick this.", ticked=False)
            elif c["kind"] == "new" and any(_key(line) not in text for line in c["after"].split("\n• ")[1:]):
                c.update(note="Some of these lines were not found in the PDF. Check them before you tick this.", ticked=False)
    return list(out)


def _starts(entry):
    return _month(entry.get("start_date") or entry.get("start_year")) if entry.get("start_date") or entry.get("start_year") \
        else None


def _at(profiles, path):
    for step in path:
        profiles = profiles.setdefault(step, []) if isinstance(profiles, dict) else profiles[step]
    return profiles


def apply(profiles, changes):
    """A new profile with these changes. Their paths are places in the profile that was compared, so everything that
    keeps the places comes first: values, then lines added at an end, then removals from the back, then new entries."""
    out = copy.deepcopy(profiles)
    ops = [op for c in changes for op in c["ops"]]
    for op, path, value in ops:
        if op == "set":
            _at(out, path[:-1])[path[-1]] = value
        elif op == "add" and len(path) > 2:
            _at(out, path).append(value)
        elif op in ("add_items", "remove_items"):
            entry, key = _at(out, path[:-1]), path[-1]
            have, sep = applier_profile._items(entry.get(key)), " | " if "|" in str(entry.get(key) or "|") else ", "
            drop = {_skill(x) for x in value} if op == "remove_items" else set()
            entry[key] = sep.join([x for x in have if _skill(x) not in drop] + (value if op == "add_items" else []))
    for op, path, _ in sorted((o for o in ops if o[0] == "remove"), key=lambda o: (len(o[1]), o[1]), reverse=True):
        del _at(out, path[:-1])[path[-1]]
    for op, path, value in ops:
        if op == "add" and len(path) == 2:
            entries, start = _at(out, path), _starts(value)
            place = next((i for i, x in enumerate(entries) if start and _starts(x) and _starts(x) < start), len(entries))
            entries.insert(place, copy.deepcopy(value))
    return out
