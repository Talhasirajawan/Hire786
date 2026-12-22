"""One application from start to finish, plus the review steps that follow it.

generate(): profile facts + job ad -> Claude -> truth check -> PDFs, in data/applications/<date>_<company>_<title>/
(built in a temporary folder and moved into place only when everything succeeded). decide(): the user's verdict on
one line (approve / edit / remove; approved and edited lines go into the bank). rebuild(): PDFs again from the
stored content and decisions, without calling Claude."""
import copy
import json
import os
import re
import shutil
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

from . import bank, build, claude, profile, validate

DEFAULTS = {
    "model": "claude-opus-5-6", "effort": "high", "timeout_seconds": 1200,
    "latex_cmd": ["%LOCALAPPDATA%/Programs/tectonic/tectonic.exe", "-X", "compile", "--keep-logs"],
    "output_dir": "Applications", "fill_job_boards": False, "agent": True,
    "new_lines": False, "browser_windows": 3,
}
_UNSAFE = re.compile(r'[/\\:*?"<>|]+')


def settings(cfg):
    return {**DEFAULTS, **((cfg or {}).get("applier") or {})}


def _apps(data_dir):
    return Path(data_dir) / "applications"


def _bank_path(data_dir):
    return Path(data_dir) / "applier" / "approved_lines.json"


def _signature(data_dir):
    path = Path(data_dir) / "applier" / "signature.png"
    return path if path.is_file() else None


def _safe(text, limit):
    text = re.sub(r"\s+", " ", _UNSAFE.sub(" ", text or "")).strip(" .")
    return text[:limit].rstrip(" .")


def folder_name(job, today):
    """(company folder, job folder): "<Company>" and "<Job title> <YYYY-MM-DD>", safe Windows folder names."""
    return _safe(job.get("company") or "Company", 60) or "Company", \
        f"{_safe(job.get('title') or 'Job', 69) or 'Job'} {today.isoformat()}"


def output_root(cfg, data_dir):
    """Where application folders go: applier.output_dir; a relative path is next to the data folder."""
    root = Path(settings(cfg)["output_dir"])
    return root if root.is_absolute() else Path(data_dir).resolve().parent / root


def pdf_names(facts):
    stem = re.sub(r"[^\w]+", "_", facts.get("name") or "").strip("_")
    return (f"{stem}_CV.pdf", f"{stem}_Cover_Letter.pdf") if stem else ("CV.pdf", "Cover_Letter.pdf")


def pdf_paths(folder):
    """{"cv": path, "letter": path} for the PDFs in an application folder (None when missing)."""
    folder = Path(folder)
    out = {"cv": None, "letter": None}
    for key, pattern, old in (("cv", "*_CV.pdf", "cv.pdf"), ("letter", "*_Cover_Letter.pdf", "cover_letter.pdf")):
        found = sorted(folder.glob(pattern)) or [folder / n for n in (old, pattern[2:]) if (folder / n).is_file()]
        out[key] = found[0] if found else None
    return out


def _retry(action, seconds=5):
    """Windows refuses to replace or read a file in the moment another process replaces it: try again briefly."""
    end = time.monotonic() + seconds
    while True:
        try:
            return action()
        except PermissionError:
            if time.monotonic() > end:
                raise
            time.sleep(0.02)


def index(data_dir):
    path = _apps(data_dir) / "index.json"
    return json.loads(_retry(lambda: path.read_text(encoding="utf-8"))) if path.is_file() else {}


@contextmanager
def _index_lock(data_dir, seconds=30):
    """One writer of index.json at a time: up to applier.browser_windows applications run side by side, each its
    own process. A lock left behind by a crashed run is taken over after `seconds`."""
    _apps(data_dir).mkdir(parents=True, exist_ok=True)
    lock = _apps(data_dir) / "index.lock"
    end = time.monotonic() + seconds
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except (FileExistsError, PermissionError):
            if time.monotonic() > end:
                lock.unlink(missing_ok=True)
                end = time.monotonic() + seconds
            time.sleep(0.02)
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


def add_to_index(data_dir, job_id, path):
    """Record a job's application folder in index.json (written whole to a new file, then swapped in, so readers
    never see half a file)."""
    with _index_lock(data_dir):
        idx = index(data_dir)
        idx[str(job_id)] = str(path)
        target = _apps(data_dir) / "index.json"
        tmp = target.with_name(f"index.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(idx, indent=1), encoding="utf-8")
        _retry(lambda: os.replace(tmp, target))


def folder(job_id, data_dir):
    name = index(data_dir).get(str(job_id))
    path = (Path(name) if Path(name).is_absolute() else _apps(data_dir) / name) if name else None
    return path if path and (path / "content.json").is_file() else None


def load(job_id, data_dir):
    """The stored application (content.json) for a job, or None."""
    path = folder(job_id, data_dir)
    return json.loads((path / "content.json").read_text(encoding="utf-8")) if path else None


def _store(path, record):
    (Path(path) / "content.json").write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")


def _printable(content):
    """The content as it should be printed: removed and auto-dropped bullets left out."""
    out = copy.deepcopy(content)
    for key in ("work", "projects"):
        for entry in out.get(key) or []:
            entry["bullets"] = [b for b in entry.get("bullets") or [] if b.get("decision") not in ("remove", "dropped")]
    return out


def _build(record, facts, out_dir, cfg, compile, signature):
    """Build both PDFs from the record's content; mark bullets the page limit dropped. Updates record in place."""
    content = record["content"]
    for key in ("work", "projects"):  # a rebuild may have room again for bullets dropped last time
        for entry in content.get(key) or []:
            for b in entry.get("bullets") or []:
                if b.get("decision") == "dropped":
                    b["decision"] = None
    result = build.build_documents(facts, _printable(content), record["job"], record["lang"], out_dir,
                                   build.latex_cmd({"applier": settings(cfg)}), date.today(), signature,
                                   compile=compile)
    dropped = list(result["dropped"])
    for key in ("work", "projects"):
        for entry in content.get(key) or []:
            for b in entry.get("bullets") or []:
                if b.get("decision") is None and b.get("text") in dropped:
                    b["decision"] = "dropped"
                    dropped.remove(b["text"])
    (Path(out_dir) / "signature.png").unlink(missing_ok=True)
    for built, final in zip(("cv.pdf", "cover_letter.pdf"), pdf_names(facts)):  # named for uploads and records
        if (Path(out_dir) / built).is_file():
            (Path(out_dir) / built).replace(Path(out_dir) / final)
    record.update(cv_pages=result["cv_pages"], letter_pages=result["letter_pages"], dropped=result["dropped"])
    listing = new_lines_text(record)  # after the decisions above: only lines the CV prints
    if listing:
        (Path(out_dir) / "new_lines.txt").write_text(listing, encoding="utf-8")
    else:
        (Path(out_dir) / "new_lines.txt").unlink(missing_ok=True)
    return {"cv_pages": result["cv_pages"], "letter_pages": result["letter_pages"], "dropped": result["dropped"]}


def generate(job, *, cfg, profile_dir, data_dir, model=None, lang=None, claude_run=claude.run,
             compile=build.compile_tex, today=None):
    """Make the CV and cover letter for one job. Returns the application folder. Raises ClaudeError, BuildError,
    ValidationError or ValueError with a message for the user; nothing is left behind on failure."""
    today = today or date.today()
    s = settings(cfg)
    model = model or s["model"]
    lang = lang or ("de" if (job.get("language") or "") == "de" else "en")
    facts = profile.facts(profile.load(profile_dir))
    if not facts["work"]:
        raise ValueError("Your profile has no work history: import your CV under Settings › Application profile")
    if not (job.get("description") or "").strip():
        raise ValueError("The job has no description: paste it first")
    build.latex_cmd({"applier": s})  # fail before using any of the Claude limit
    entries = bank.load(_bank_path(data_dir))
    root = output_root(cfg, data_dir)
    root.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".building_", dir=root))
    try:
        answer = claude_run(claude.request_text(facts, job, lang, bank.select(entries, job.get("description")),
                                                new_lines=s["new_lines"]),
                            model=model, effort=s["effort"], timeout=int(s["timeout_seconds"]),
                            workdir=tmp / "claude")
        shutil.rmtree(tmp / "claude", ignore_errors=True)
        record = {
            "job": {k: job.get(k) for k in ("id", "title", "company", "location", "url", "language")},
            "model": model, "lang": lang, "created": datetime.now().isoformat(timespec="seconds"),
            "usage": answer.get("usage") or {}, "cost_usd": answer.get("cost_usd") or 0.0,
            "content": validate.auto_resolve(validate.check(answer["content"], facts, entries, lang,
                                                            new_lines=s["new_lines"]), facts, new_lines=s["new_lines"]),
            "labels": {**{w["id"]: f'{w["company_name"]} · {w["job_title"]}' for w in facts["work"]},
                       **{p["id"]: p["name"] for p in facts["projects"]}},
        }
        _build(record, facts, tmp, cfg, compile, _signature(data_dir))
        (tmp / "job_ad.txt").write_text(job.get("description") or "", encoding="utf-8")
        _store(tmp, record)
        company, job_dir = folder_name(job, today)
        (root / company).mkdir(parents=True, exist_ok=True)
        final, n = root / company / job_dir, 2
        while final.exists():
            final = root / company / f"{job_dir} ({n})"
            n += 1
        tmp.rename(final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    add_to_index(data_dir, job.get("id"), final)
    return final


def new_lines_text(record):
    """What the printed CV says that is not in the applicant's profile (new bullets, added skills), to read before an
    interview. "" when there is nothing."""
    content, labels = _printable(record["content"]), record.get("labels") or {}
    parts = []
    for key in ("work", "projects"):
        for entry in content.get(key) or []:
            new = [b["text"] for b in entry.get("bullets") or [] if b.get("status") == "new"]
            if new:
                parts.append(labels.get(entry["id"], entry["id"]) + "\n" + "\n".join(f"- {t}" for t in new))
    if content.get("added_skills"):
        parts.append("Skills added for this job: " + ", ".join(content["added_skills"]))
    if not parts:
        return ""
    return ("Lines in this CV that are not from your profile. Be ready to talk about each one in an interview.\n\n"
            + "\n\n".join(parts) + "\n")


def rebuild(job_id, *, cfg, profile_dir, data_dir, compile=build.compile_tex):
    """Build the PDFs again from the stored content and the user's decisions (no Claude call)."""
    path = folder(job_id, data_dir)
    if not path:
        raise ValueError(f"No application for job {job_id}")
    record = json.loads((path / "content.json").read_text(encoding="utf-8"))
    result = _build(record, profile.facts(profile.load(profile_dir)), path, cfg, compile, _signature(data_dir))
    _store(path, record)
    return result


def _find_bullet(content, key):
    for k in ("work", "projects"):
        for entry in content.get(k) or []:
            for b in entry.get("bullets") or []:
                if b.get("key") == key:
                    return entry, b
    return None, None


def decide(job_id, key, action, text=None, *, data_dir):
    """Record the user's decision on one line: a bullet key ("w0.2"), "profile" or "letter.<n>"."""
    if action not in ("approve", "edit", "remove"):
        raise ValueError(f"Unknown action: {action}")
    if action == "edit" and not (text or "").strip():
        raise ValueError("Edit needs the new text")
    path = folder(job_id, data_dir)
    if not path:
        raise ValueError(f"No application for job {job_id}")
    record = json.loads((path / "content.json").read_text(encoding="utf-8"))
    content, text = record["content"], (text or "").strip()
    if key == "profile":
        if action == "remove":
            raise ValueError("The profile paragraph cannot be removed; edit it instead")
        if action == "edit":
            content["profile"], content["profile_flags"] = text, []
        content["profile_decision"] = action
    elif key.startswith("letter."):
        letter = content.get("cover_letter") or {}
        paragraphs, flags = letter.get("paragraphs") or [], letter.get("paragraph_flags") or []
        try:
            i = int(key.split(".", 1)[1])
            paragraphs[i]
        except (ValueError, IndexError):
            raise ValueError(f"Unknown line: {key}")
        if action == "remove":
            del paragraphs[i]
            if i < len(flags):
                del flags[i]
        elif action == "edit":
            paragraphs[i] = text
            if i < len(flags):
                flags[i] = []
    else:
        entry, bullet = _find_bullet(content, key)
        if bullet is None:
            raise ValueError(f"Unknown line: {key}")
        if action == "edit":
            bullet["text"], bullet["flags"] = text, []
        bullet["decision"] = action
        if action in ("approve", "edit"):
            path_bank = _bank_path(data_dir)
            ad = next((path / n for n in ("job_ad.txt", "job_description.txt") if (path / n).is_file()), None)
            description = ad.read_text(encoding="utf-8") if ad else ""
            bank.save(path_bank, bank.add(bank.load(path_bank), entry_id=entry["id"], base=bullet.get("base"),
                                          lang=record.get("lang", "en"), text=bullet["text"],
                                          keywords=bank.keywords(description)))
    _store(path, record)
    return {"key": key, "decision": action}
