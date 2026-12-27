"""Local dashboard (stdlib server). `python main.py serve` -> http://127.0.0.1:8001
The page lives in static/ (index.html, style.css, app.js); this file is its JSON API (/api/...):
job list + filters, background runs with live log, settings / companies / .env editors, language lab, stats.
Listens on 127.0.0.1 only. Write requests must be same-origin JSON, so other websites can't drive it."""
import base64
import copy
import csv
import io
import json
import logging
import os
import re
import signal
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import yaml

from . import cv_import, mailwatch, my_profile, ranking, scoring
from .core import (Http, Job, applicant_level, content_key, norm_title, norm_url, now_iso, redact, same_employer,
                   strip_tracking, text_overlap)
from .db import CLOUD_SAVED, DB, MAIN_LIST, SENT
from .pipeline import SIZES
from .sources import SOURCES, ats
from .applier import build as applier_build
from .applier import flow as applier_flow
from .applier import forms as applier_forms
from .applier import manual as applier_manual
from .applier import run as applier
from .applier.browser import BrowserError
from .applier.claude import ClaudeError

log = logging.getLogger("jobhunter")
STATUSES = ["new", "interested", "applied", "interview", "rejected", "offer"]
STATIC = Path(__file__).with_name("static")
STATIC_TYPES = {".html": "text/html", ".css": "text/css", ".js": "text/javascript"}


def page_version():
    """Changes with every update of the page's files: a page opened before it offers to reload (app.js `api`)."""
    return str(max(f.stat().st_mtime_ns for f in STATIC.iterdir()))
EDITABLE = ["roles", "relevance", "skills", "filters", "scoring", "language", "geo",
            "sources", "dashboard", "dedupe_by_content"]
ENV_KEYS = ["ADZUNA_APP_ID", "ADZUNA_APP_KEY", "JOOBLE_API_KEY"]
GOOD_SCORE = 40  # Language lab: a job at or above this score counts as a good match
# AI rank: QA + English OK first, newest day first. A job the AI has not ranked yet sorts by its rules verdict
# (English OK -> with the best), so fresh jobs never sink below old ones while they wait for the ranking.
SORTS = {"ai": ("CASE WHEN ai_qa='yes' AND ai_german='none' THEN 0 WHEN ai_qa IS NULL AND english_ok=1 THEN 0 "
               "WHEN ai_qa='yes' AND ai_german='nice' THEN 1 WHEN ai_qa='yes' THEN 2 WHEN ai_qa='no' THEN 4 ELSE 3 END, "
               "substr(COALESCE(NULLIF(posted,''), first_seen), 1, 10) DESC, COALESCE(ai_fit, -1) DESC, score DESC"),
         "score": "score DESC, COALESCE(NULLIF(posted,''), first_seen) DESC",
         "newest": "COALESCE(NULLIF(posted,''), first_seen) DESC, COALESCE(ai_fit, -1) DESC, score DESC",
         "fit": "COALESCE(ai_fit, -1) DESC, score DESC, COALESCE(NULLIF(posted,''), first_seen) DESC",
         "posted": "COALESCE(NULLIF(posted,''), first_seen) DESC, score DESC",
         "company": "company COLLATE NOCASE, score DESC",
         "applied": "COALESCE(applied_at,'') DESC, id DESC"}  # "newest" in the Applied list; unknown days last


# --------------------------------------------------------------------------- config store
class ConfigStore:
    """Reads/writes config.yaml. Uses ruamel.yaml when installed so your comments survive a save;
    otherwise falls back to PyYAML (comments are lost, a .bak copy is kept)."""

    def __init__(self, cfg, path=None):
        self.path = path
        self.mem = cfg
        self.lock = threading.Lock()

    def load(self):
        if not self.path:
            return copy.deepcopy(self.mem)
        with open(self.path, encoding="utf-8") as f:
            return yaml.safe_load(f) or {}

    def save(self, updates):
        updates = {k: v for k, v in updates.items() if k in EDITABLE}
        with self.lock:
            if not self.path:
                _merge(self.mem, updates)
                return self.mem
            try:
                from ruamel.yaml import YAML
                y = YAML()
                y.preserve_quotes = True
                y.width = 120
                y.indent(mapping=2, sequence=4, offset=2)
                with open(self.path, encoding="utf-8") as f:
                    doc = y.load(f)
                _merge(doc, updates)
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    y.dump(doc, f)
            except ImportError:
                doc = self.load()
                _merge(doc, updates)
                Path(self.path + ".bak").write_text(Path(self.path).read_text(encoding="utf-8"), encoding="utf-8")
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    yaml.safe_dump(doc, f, sort_keys=False, allow_unicode=True, width=120)
            os.replace(tmp, self.path)
        return self.load()


def _merge(dst, src):
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _merge(dst[k], v)
        elif k not in dst or dst[k] != v:  # only touch what changed, so the YAML keeps its layout
            dst[k] = v


def validate_cfg(cfg):
    """Return a list of problems (bad regexes, wrong types) so the UI can show them before saving."""
    import re
    errs = []
    f = cfg.get("filters", {})
    lc = cfg.get("language", {})
    for name, pats in [("exclude_title_regex", f.get("exclude_title_regex", [])),
                       ("exclude_company_regex", f.get("exclude_company_regex", [])),
                       ("extra_ok_patterns", lc.get("extra_ok_patterns", [])),
                       ("extra_required_patterns", lc.get("extra_required_patterns", [])),
                       ("extra_likely_patterns", lc.get("extra_likely_patterns", []))]:
        for p in pats or []:
            try:
                re.compile(p)
            except re.error as e:
                errs.append(f"{name}: '{p}' is not a valid regex ({e})")
    for k, v in (cfg.get("scoring") or {}).items():
        if not isinstance(v, (int, float)):
            errs.append(f"scoring.{k} must be a number")
    if not (cfg.get("roles") or {}).get("active"):
        errs.append("roles.active is empty: no keywords will be searched")
    return errs


# --------------------------------------------------------------------------- env file
def read_env(path):
    vals = {}
    if path and Path(path).exists():
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                vals[k.strip()] = v.strip()
    return vals


def write_env(path, updates):
    """Update KEY=value lines in .env in place (keeps comments/order), add missing keys at the end."""
    p = Path(path)
    lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    done = set()
    for i, line in enumerate(lines):
        if "=" in line and not line.lstrip().startswith("#"):
            k = line.split("=", 1)[0].strip()
            if k in updates:
                lines[i] = f"{k}={updates[k]}"
                done.add(k)
    lines += [f"{k}={v}" for k, v in updates.items() if k not in done]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    for k, v in updates.items():
        if v:
            os.environ[k] = v
        else:
            os.environ.pop(k, None)


# --------------------------------------------------------------------------- background runs
class _ListHandler(logging.Handler):
    def __init__(self, sink):
        super().__init__(logging.INFO)
        self.sink = sink
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S"))

    def emit(self, record):
        try:
            self.sink.append(self.format(record))
        except Exception:
            pass


class Runner:
    """One fetch at a time, in a background thread. The page polls /api/run for progress."""

    def __init__(self, store, http_factory=None):
        self.store = store
        self.http_factory = http_factory
        self.after_run = None  # called with (result, options) after a run that did not fail (AI ranking)
        self.lock = threading.Lock()
        self.sync_lock = threading.Lock()  # one cloud merge at a time (a run's and CloudSync's)
        self.thread = None
        self.run = None
        self.log = deque(maxlen=800)
        self.seq = 0  # total lines ever logged, so the page can ask for "lines after n"
        self.state = {"running": False, "started": None, "finished": None, "options": {}, "result": None,
                      "error": "", "run_ts": None}

    def _sink(self):
        runner = self

        class Sink:
            def append(self, line):
                runner.log.append(line)
                runner.seq += 1
        return Sink()

    def start(self, opts):
        with self.lock:
            if self.state["running"]:
                return False
            self.log.clear()
            self.state.update(running=True, started=_now(), finished=None, options=opts, result=None, error="")
            self.thread = threading.Thread(target=self._work, args=(opts,), daemon=True)
            self.thread.start()
            return True

    def stop(self):
        if self.run:
            self.run.cancelled = True
            return True
        return False

    @staticmethod
    def _sync_cloud(cfg, db, http):
        """Merge the GitHub cloud run's jobs first (sync.url): its fetch times make this run skip sources the cloud
        fetched recently, and merged jobs are rescored here (the cloud has no AI company sizes). A failed download
        never stops the run."""
        from .pipeline import rescore_all, sync_from
        url = (cfg.get("sync") or {}).get("url")
        if not url:
            return
        try:
            n = sync_from(url, db, http, by_content=cfg.get("dedupe_by_content", True))
        except Exception as e:
            log.info("cloud sync skipped: %s", redact(f"{type(e).__name__}: {e}")[:200])
            return
        if n.get("unchanged"):
            log.info("cloud sync: no new cloud run since the last sync")
            return n
        log.info("cloud sync: %d new, %d updated", n["new"], n["updated"])
        if n["new"] or n["updated"]:
            rescore_all(db, cfg)
        return n

    def _work(self, opts):
        from .pipeline import Run, rescore_all
        handler = _ListHandler(self._sink())
        log.addHandler(handler)
        if log.level == logging.NOTSET or log.level > logging.INFO:
            log.setLevel(logging.INFO)
        try:
            cfg = self.store.load()
            dry = bool(opts.get("dry_run"))
            db = DB(cfg["db_path"], dry_run=dry)
            http = (self.http_factory or Http)(cfg)
            size = opts.get("size") or "auto"
            if not dry and not opts.get("backfill_only"):
                with self.sync_lock:
                    self._sync_cloud(cfg, db, http)
            run = Run(cfg, db, http, force=bool(opts.get("force")), size=size)
            self.run = run
            self.state["run_ts"] = run.ts
            only = set(opts.get("sources") or []) or None
            log.info("run started (%s, size %s)%s", ", ".join(sorted(only)) if only else "all enabled sources",
                     size, " [dry run]" if dry else "")
            stats = {} if opts.get("backfill_only") else run.run(only)
            result = {"stats": stats}
            if (opts.get("backfill") or opts.get("backfill_only")) and not run.cancelled:
                result["backfill"] = run.backfill_details(int(opts.get("backfill_limit") or 150))
            if opts.get("rescore") and not dry:
                result["rescored"] = rescore_all(db, cfg)
            new = sum(s.get("new", 0) for s in stats.values())
            if not dry:
                run.record(only)
            else:
                # a dry run works on an in-memory copy: keep its top results so the page can show them
                rows = db.new_since(run.ts, 0, 40)
                result["preview"] = [_job_dict(r) for r in rows]
            result["new"] = new
            result["cancelled"] = run.cancelled
            self.state["result"] = result
            if self.after_run:
                try:
                    self.after_run(result, opts)
                except Exception:
                    log.exception("after-run step failed")
            log.info("run finished: %d new jobs", new)
        except Exception as e:
            log.exception("run failed")
            self.state["error"] = f"{type(e).__name__}: {e}"
        finally:
            log.removeHandler(handler)
            self.state.update(running=False, finished=_now())
            self.run = None

    def status(self, after=0):
        lines = list(self.log)
        first_seq = self.seq - len(lines)
        start = max(0, int(after) - first_seq)
        st = dict(self.state)
        if self.run:
            st["live_stats"] = copy.deepcopy(self.run.stats)
            st["current"] = self.run.current
        return {**st, "log": lines[start:], "seq": self.seq}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_log(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


# lines of an application run's log that are for the dashboard, not for people (flow.last_stage)
RUN_LINE = re.compile(r"(WINDOW|PID|STARTED|QUEUED|STAGE|READY|ASK|ENDED): |(BACK|APPLIED|SEEN|RESUME)\s*$")


def _output_tail(text, lines=6, chars=600):
    """Last printed lines of an application run's log, to show why it failed."""
    return "\n".join([l for l in text.splitlines() if l.strip() and not RUN_LINE.match(l)][-lines:])[-chars:]


# --------------------------------------------------------------------------- queries
def _job_dict(r):
    applicants = (r["applicants"] if "applicants" in r.keys() else "") or ""
    return {
        "id": r["id"], "title": r["title"], "company": r["company"], "location": r["location"],
        "link": r["apply_url"] or r["url"], "url": r["url"], "posted": r["posted"], "remote": r["remote"],
        "english_ok": r["english_ok"], "german_required": r["german_required"], "language": r["language"],
        "skills": json.loads(r["skills"] or "[]"), "seniority": r["seniority"], "visa": bool(r["visa"]),
        "top_company": bool(r["top_company"]) if "top_company" in r.keys() else False,
        "score": r["score"], "status": r["status"], "sources": r["sources"],
        "first_seen": r["first_seen"] or "", "first_seen_ts": r["first_seen"] or "",
        "applied_at": r["applied_at"] if "applied_at" in r.keys() else None,
        "closed": bool(r["closed"]), "has_notes": bool(r["notes"]), "has_description": bool(r["description"]),
        **{k: (r[k] if k in r.keys() else None) for k in ("ai_qa", "ai_german", "ai_fit", "ai_reason")},
        "applicants": applicants, "applicants_level": applicant_level(applicants),  # LinkedIn's note, else ""
    }


PIPELINE_COLUMNS = ("applied", "interview", "offer", "rejected")


def _open_items(row, emails, now=None):
    """The next date and the tasks of an application; none once it was turned down."""
    return mailwatch.open_items([] if row["status"] == "rejected" else emails, now)


def pipeline(db, now=None):
    """The Pipeline page: the applications per stage, each with its emails (newest first), what is open
    (mailwatch.open_items: `next_event`, `tasks`), whether the employer confirmed it (any reply counts) and when it was
    sent."""
    events = db.mail_events_by_job()
    cols = {k: [] for k in PIPELINE_COLUMNS}
    for r in db.pipeline_rows():
        emails = events.get(r["id"], [])
        cols[r["status"]].append({
            **_job_dict(r), "applied_at": r["applied_at"], "emails": emails,
            "confirmed": any(e["kind"] not in mailwatch.OWN_KINDS for e in emails), **_open_items(r, emails, now),
        })
    return {"columns": cols, "unmatched": db.unmatched_mail()}


# Can you apply without German? 1 / 0 / NULL = unclear. The AI's answer counts ("nice" = German is only a plus), the rules
# only until the AI has read the job; the same order as the tag on the tile (jobChips in app.js)
ENGLISH = "(CASE ai_german WHEN 'none' THEN 1 WHEN 'nice' THEN 1 WHEN 'required' THEN 0 ELSE english_ok END)"
# Dashboard lists that are more than one status: "To review" = new jobs worth a look (English OK, not ruled out by the
# AI); "Not a fit" = jobs you passed on, without the ones an employer rejected (those are in the Pipeline)
TO_REVIEW = f"status='new' AND {ENGLISH}=1 AND COALESCE(ai_qa,'')<>'no'"
# ... and how the list starts: a fit of 50 or more (or not rated yet), at most 14 days old. The page's LISTS say the same.
REVIEW_START = (f"{TO_REVIEW} AND (ai_fit IS NULL OR ai_fit>=50) AND "
                "COALESCE(NULLIF(posted,''), substr(first_seen,1,10)) >= date('now', '-14 days')")
PASSED = "status='rejected' AND applied_at IS NULL"
# "Applied": every application, whatever became of it
APPLIED = f"(status IN {SENT} OR (status='rejected' AND applied_at IS NOT NULL))"


def query_jobs(db, p):
    # Working-student jobs live in their own view (students=1); every other list leaves them out
    view = "seniority='working_student'" if p.get("students") == "1" else MAIN_LIST
    sent = p.get("status") == "sent"  # an application counts, also when its ad is closed or for working students
    where, args = [APPLIED if sent else view], []
    if p.get("closed") != "1" and not sent:
        where.append("closed=0")
    if p.get("status") == "passed":
        where.append(PASSED)
    elif p.get("status") and p["status"] not in ("all", "sent"):
        where.append("status=?")
        args.append(p["status"])
    r = p.get("remote", "any")
    if r == "remote_hybrid":
        where.append("remote IN ('remote','hybrid')")
    elif r in ("remote", "hybrid", "onsite", "unknown"):
        where.append("remote=?")
        args.append(r)
    e = p.get("english", "any")
    if e == "ok":
        where.append(f"{ENGLISH}=1")
    elif e == "ok_or_unknown":
        where.append(f"COALESCE({ENGLISH},1)=1")
    elif e == "unknown":
        where.append(f"{ENGLISH} IS NULL")
    elif e == "german":
        where.append(f"{ENGLISH}=0")
    if p.get("seniority") and p["seniority"] != "any":
        where.append("seniority=?")
        args.append(p["seniority"])
    if p.get("source") and p["source"] != "any":
        # company feeds: the filter offers the source key (ats_greenhouse), jobs store the platform (greenhouse)
        where.append("(',' || sources || ',') LIKE ?")
        args.append(f"%,{p['source'].removeprefix('ats_')},%")
    if p.get("multi_source") == "1":
        where.append("INSTR(sources, ',') > 0")
    if p.get("visa") == "1":
        where.append("visa=1")
    if p.get("top") == "1":  # big employers (jobhunter/top_companies.py)
        where.append("top_company=1")
    if p.get("ai_hide_nonqa") == "1":  # jobs AI ranking says are not software QA
        where.append("COALESCE(ai_qa,'')<>'no'")
    if p.get("has_desc") == "1":
        where.append("COALESCE(description,'')<>''")
    if p.get("notes") == "1":
        where.append("COALESCE(notes,'')<>''")
    for sk in [s for s in (p.get("skills") or "").split(",") if s.strip()]:
        where.append("skills LIKE ?")
        args.append(f'%"{sk.strip()}"%')
    try:
        where.append("score>=?")
        args.append(float(p.get("min_score", 0) or 0))
    except ValueError:
        pass
    try:
        fit = float(p.get("fit") or 0)
        if fit > 0:  # the AI's fit; a job it has not rated yet stays in sight
            where.append("(ai_fit IS NULL OR ai_fit>=?)")
            args.append(fit)
    except ValueError:
        pass
    try:
        days = float(p.get("days") or 0)
        if days > 0:
            since_dt = datetime.now(timezone.utc) - timedelta(days=days)
            since_iso = since_dt.isoformat()
            since_date = since_dt.date().isoformat()
            if days <= 1:
                where.append("(first_seen >= ? OR (posted IS NOT NULL AND posted >= ?))")
                args.extend([since_iso, since_date])
            else:
                where.append("(COALESCE(NULLIF(posted,''), substr(first_seen,1,10)) >= ?)")
                args.append(since_date)
    except ValueError:
        pass
    if p.get("last_run") == "1":
        last = db.meta_get("last_run_ts")
        if last:
            where.append("first_seen>=?")
            args.append(last)
    q = (p.get("q") or "").strip()
    if q:
        terms = [t for t in q.split() if t]
        for t in terms:
            neg = t.startswith("-") and len(t) > 1
            t = t[1:] if neg else t
            cond = "(title LIKE ? OR company LIKE ? OR location LIKE ? OR skills LIKE ?" + \
                   (" OR description LIKE ?)" if p.get("in_desc") == "1" else ")")
            n = 5 if p.get("in_desc") == "1" else 4
            where.append(("NOT " if neg else "") + cond)
            args += [f"%{t}%"] * n
    order = SORTS["applied" if sent and p.get("sort") == "newest" else p.get("sort") if p.get("sort") in SORTS else "score"]
    try:
        limit = max(1, min(int(p.get("limit", 100)), 1000))
        offset = max(0, int(p.get("offset", 0)))
    except ValueError:
        limit, offset = 100, 0
    w = " AND ".join(where)
    total = db.con.execute(f"SELECT COUNT(*) c FROM jobs WHERE {w}", args).fetchone()["c"]
    rows = db.con.execute(f"SELECT * FROM jobs WHERE {w} ORDER BY {order} LIMIT ? OFFSET ?",
                          args + [limit, offset]).fetchall()
    counts = {s: 0 for s in STATUSES}
    for row in db.con.execute(f"SELECT status, COUNT(*) c FROM jobs WHERE closed=0 AND {view} GROUP BY status"):
        counts[row["status"]] = row["c"]
    counts["all"] = sum(counts.values())
    for name, cond in (("review", REVIEW_START), ("review_all", TO_REVIEW), ("passed", PASSED)):
        counts[name] = db.con.execute(f"SELECT COUNT(*) c FROM jobs WHERE closed=0 AND {view} AND {cond}").fetchone()["c"]
    counts["sent"] = db.con.execute(f"SELECT COUNT(*) c FROM jobs WHERE {APPLIED}").fetchone()["c"]
    return {"jobs": [_job_dict(x) for x in rows], "counts": counts, "total": total}


# Two ads are one job when they share this much of the shorter text: under the same title, under a similar one
SAME_AD, SIMILAR_AD = 0.7, 0.85


def mark_applied_before(db, jobs):
    """Give each job where you applied before `applied_before` = that application (the most similar title, then the
    newest): one at the same employer (`same`: its title says it is this very job), or one for a `copy` of the job under
    another employer name (portals leave the employer out, name a job board or a wrong company, and recruiters post the
    job too: title and ad text tell)."""
    sent = [(set(norm_title(r["title"]).split()), r) for r in db.con.execute(
        f"SELECT id, company, title, status, applied_at, description FROM jobs WHERE {APPLIED}")]
    for j in jobs:
        if j["status"] in SENT or j["applied_at"] is not None:
            continue
        words, ad, here = set(norm_title(j["title"]).split()), j.get("description"), []
        for theirs, s in sent:
            same = bool(words and theirs) and (words <= theirs or theirs <= words)
            other_name = not same_employer(j["company"] or "", s["company"] or "")
            if other_name:
                if not same:
                    continue
                if ad is None:
                    ad = db.con.execute("SELECT description FROM jobs WHERE id=?", (j["id"],)).fetchone()[0] or ""
                if text_overlap(ad, s["description"]) < (SAME_AD if words == theirs else SIMILAR_AD):
                    continue
            here.append((same, len(words & theirs), s["applied_at"] or "", s["id"], other_name, s))
        if here:
            same, *_, other_name, s = max(here, key=lambda h: h[:4])
            j["applied_before"] = {**{k: s[k] for k in ("id", "company", "title", "status", "applied_at")},
                                   "same": same, "copy": other_name}


def sent_already(db, job):
    """The application for this very job: the job itself, one with its title at this employer, or a copy of it under
    another employer name. None = go ahead."""
    if job["status"] in SENT or job["applied_at"] is not None:
        return {k: job[k] for k in ("id", "company", "title", "status", "applied_at")}
    job = {**{k: job[k] for k in ("company", "title", "status", "applied_at")}, "description": job["description"] or ""}
    mark_applied_before(db, [job])
    before = job.get("applied_before")
    return before if before and before["same"] else None


def job_detail(db, cfg, job_id):
    r = db.con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not r:
        return None
    j = scoring.enrich(Job.from_row(r), cfg, db.company_sizes())
    emails, job = db.mail_events_by_job().get(job_id, []), _job_dict(r)
    mark_applied_before(db, [job])
    return {**job, "description": (r["description"] or "")[:12000], "notes": r["notes"] or "",
            "breakdown": scoring.explain(j, cfg), "german_reason": j.german_reason, "detected_language": j.language,
            "rescored": j.score, "emails": emails, **_open_items(r, emails)}


def lab(cfg, body):
    """Score a pasted posting with (optionally unsaved) settings."""
    if body.get("config"):
        cfg = copy.deepcopy(cfg)
        _merge(cfg, {k: v for k, v in body["config"].items() if k in EDITABLE})
    j = Job(source="lab", title=body.get("title") or "", company=body.get("company") or "",
            location=body.get("location") or "", description=body.get("description") or "",
            remote_hint=body.get("remote_hint") or "")
    scoring.enrich(j, cfg)
    kw = scoring.relevance_keywords(cfg)
    return {"language": j.language, "german_required": j.german_required, "german_reason": j.german_reason,
            "english_ok": j.english_ok, "remote": j.remote, "seniority": j.seniority, "skills": j.skills,
            "visa": j.visa, "score": j.score, "breakdown": scoring.explain(j, cfg),
            "title_match": scoring.title_matches(j.title, kw)}


def preview_rescore(db, cfg, override):
    """How would the stored jobs rank with these unsaved settings? Returns the score distribution shift."""
    cfg = copy.deepcopy(cfg)
    _merge(cfg, {k: v for k, v in override.items() if k in EDITABLE})
    rows = db.con.execute("SELECT * FROM jobs WHERE closed=0").fetchall()
    sizes = db.company_sizes()
    out = []
    for r in rows:
        j = scoring.enrich(Job.from_row(r), cfg, sizes)
        out.append((j.score, r["score"] or 0, r["id"], r["title"], r["company"], j.english_ok))
    out.sort(reverse=True)
    thr = GOOD_SCORE
    return {"n": len(out), "above_now": sum(1 for o in out if o[1] >= thr),
            "above_new": sum(1 for o in out if o[0] >= thr), "threshold": thr,
            "english_ok_new": sum(1 for o in out if o[5] is True),
            "unknown_new": sum(1 for o in out if o[5] is None),
            "top": [{"id": o[2], "title": o[3], "company": o[4], "new": o[0], "old": o[1]} for o in out[:15]]}


def stats(db):
    q = lambda sql: [dict(r) for r in db.con.execute(sql)]
    return {
        "total": db.count(),
        "open": db.con.execute("SELECT COUNT(*) c FROM jobs WHERE closed=0").fetchone()["c"],
        # company feeds store '<platform>:<company>': count them per platform, not one bar per company
        "by_source": q("SELECT CASE WHEN INSTR(source, ':') > 0 THEN SUBSTR(source, 1, INSTR(source, ':') - 1) "
                       "ELSE source END k, COUNT(*) c, ROUND(AVG(score),1) avg FROM jobs WHERE closed=0 "
                       "GROUP BY 1 ORDER BY 2 DESC"),
        "by_language": q(f"SELECT CASE {ENGLISH} WHEN 1 THEN 'English OK' WHEN 0 THEN 'German required' "
                         "ELSE 'Language unclear' END k, COUNT(*) c FROM jobs WHERE closed=0 GROUP BY 1 ORDER BY 2 DESC"),
        "by_remote": q("SELECT remote k, COUNT(*) c FROM jobs WHERE closed=0 GROUP BY 1 ORDER BY 2 DESC"),
        "by_status": q("SELECT status k, COUNT(*) c FROM jobs GROUP BY 1 ORDER BY 2 DESC"),
        "by_seniority": q("SELECT seniority k, COUNT(*) c FROM jobs WHERE closed=0 GROUP BY 1 ORDER BY 2 DESC"),
        "score_buckets": q("SELECT CAST(score/10 AS INT)*10 k, COUNT(*) c FROM jobs WHERE closed=0 GROUP BY 1 ORDER BY 1"),
        "per_day": q("SELECT substr(first_seen,1,10) k, COUNT(*) c FROM jobs GROUP BY 1 ORDER BY 1 DESC LIMIT 30"),
        "no_description": db.con.execute("SELECT COUNT(*) c FROM jobs WHERE closed=0 AND source='bundesagentur' "
                                         "AND COALESCE(description,'')=''").fetchone()["c"],
        "top_skills": _top_skills(db),
        "runs": [dict(r) for r in db.runs(25)],
        "last_run_ts": db.meta_get("last_run_ts"),
    }


def _top_skills(db):
    c = {}
    for r in db.con.execute("SELECT skills FROM jobs WHERE closed=0"):
        for s in json.loads(r["skills"] or "[]"):
            c[s] = c.get(s, 0) + 1
    return [{"k": k, "c": v} for k, v in sorted(c.items(), key=lambda x: -x[1])[:20]]


def export_csv(db, p):
    p = dict(p, limit="1000", offset="0")
    p.setdefault("sort", "newest")
    data = query_jobs(db, p)["jobs"]
    buf = io.StringIO(newline="")
    w = csv.writer(buf)
    cols = ["id", "score", "title", "company", "location", "remote", "english_ok", "german_required",
            "seniority", "skills", "status", "posted", "first_seen", "sources", "link"]
    w.writerow(cols)
    for j in data:
        w.writerow([", ".join(j[c]) if c == "skills" else j[c] for c in cols])
    return "\ufeff" + buf.getvalue()


def export_filter_review_csv(db, q=""):
    _, rows = db.filter_rejects(limit=10000, q=q)  # same search as the Filter Review page
    buf = io.StringIO(newline="")
    w = csv.writer(buf)
    cols = ["title", "company", "location", "source", "reason", "score", "posted", "rejected_at",
            "url", "apply_url", "description", "skills"]
    w.writerow(cols)
    for r in rows:
        skills = json.loads(r["skills"] or "[]")
        w.writerow([", ".join(skills) if c == "skills" else r[c] for c in cols])
    return "\ufeff" + buf.getvalue()


# --------------------------------------------------------------------------- scheduler
class AutoRun(threading.Thread):
    """While the dashboard is open, start a normal run every dashboard.auto_run_hours (0 = off)."""

    def __init__(self, store, runner):
        super().__init__(daemon=True)
        self.store, self.runner = store, runner
        self.next_at = None

    def run(self):
        while True:
            try:
                h = float((self.store.load().get("dashboard") or {}).get("auto_run_hours") or 0)
            except Exception:
                h = 0
            if h <= 0:
                self.next_at = None
            else:
                if self.next_at is None:
                    self.next_at = time.time() + h * 3600
                if time.time() >= self.next_at:
                    self.runner.start({"auto": True})
                    self.next_at = time.time() + h * 3600
            time.sleep(30)


CLOUD_LATE_HOURS = 6  # the cloud run saves every 2 hours: this long without a new save = its runs fail


def cloud_page(url):
    """GitHub's page of the cloud runs, from sync.url (raw.githubusercontent.com/<owner>/<repo>/...); "" for others."""
    m = re.match(r"https://raw\.githubusercontent\.com/([\w.-]+)/([\w.-]+)/", url or "")
    return f"https://github.com/{m[1]}/{m[2]}/actions" if m else ""


def _hours_since(ts):
    """Hours since an ISO time; None when there is none."""
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(ts)).total_seconds() / 3600
    except (TypeError, ValueError):
        return None


VISIT_GAP_HOURS = 0.5  # nobody looked at the dashboard for this long: the next look is a new launch


def visit(db, now=None):
    """Someone looks at the dashboard now. Returns what came in since the last launch, for the line in the header:
    `since` = when HIRETRON was last looked at before this launch ("" = never), `new` = jobs the searches added since
    then (as in All jobs), `review` = those in To review. A reload soon after is the same launch, so the line stays.
    Kept in meta `visit`: since, base (newest job id then), seen, top (the last look and the newest job id then)."""
    now = now or _now()
    top = db.con.execute("SELECT COALESCE(MAX(id), 0) FROM jobs").fetchone()[0]
    old = json.loads(db.meta_get("visit") or "{}")
    v = {"since": "", "base": top, "seen": now, "top": top, **old}
    away = (datetime.fromisoformat(now) - datetime.fromisoformat(v["seen"])).total_seconds()
    if away >= VISIT_GAP_HOURS * 3600:
        v.update(since=v["seen"], base=v["top"])
    if not old or away >= 60 or top != v["top"]:  # the page asks every 20 seconds: not a write each time
        db.meta_set("visit", json.dumps({**v, "seen": now, "top": top}))
        db.commit()
    came = f"SELECT COUNT(*) FROM jobs WHERE id>? AND closed=0 AND source NOT IN ('email', 'manual') AND {MAIN_LIST}"
    new, review = (db.con.execute(came + more, (v["base"],)).fetchone()[0] for more in ("", f" AND {REVIEW_START}"))
    return {"since": v["since"], "new": new, "review": review}


class CloudSync(threading.Thread):
    """While the dashboard is open: every sync.check_minutes (15) merge the cloud run's new jobs (sync.url; an
    unchanged snapshot is not downloaded, see pipeline.sync_from), then `after_sync` (the AI ranks what waits).
    The first check runs when the dashboard opens. The page polls `state` via /api/run and reloads on a merge."""

    def __init__(self, store, runner, http_factory=None, after_sync=None):
        super().__init__(daemon=True)
        self.store, self.runner, self.http_factory, self.after_sync = store, runner, http_factory, after_sync
        # merged: last sync that brought new / updated jobs; saved: when the newest cloud run finished;
        # reached: the last check got an answer from GitHub
        self.state = {"checked": None, "merged": None, "new": 0, "saved": None, "reached": False, "page": ""}

    def status(self):
        """state + late: GitHub answered just now, and the newest run it saved is hours old, so the cloud runs fail.
        A check from before the PC slept says nothing about now."""
        checked, saved = _hours_since(self.state["checked"]), _hours_since(self.state["saved"])
        late = self.state["reached"] and checked is not None and checked < 1 and (saved or 0) > CLOUD_LATE_HOURS
        return {**self.state, "late": bool(late)}

    def check(self):
        cfg = self.store.load()
        url = (cfg.get("sync") or {}).get("url")
        if url and not self.runner.state["running"]:  # a run merges first itself
            with self.runner.sync_lock:
                db = DB(cfg["db_path"])
                try:
                    n = Runner._sync_cloud(cfg, db, (self.http_factory or Http)(cfg))
                    saved = db.meta_get(CLOUD_SAVED)
                finally:
                    db.con.close()
            self.state.update(checked=_now(), saved=saved, reached=n is not None, page=cloud_page(url))
            if n and (n["new"] or n["updated"]):
                self.state.update(merged=_now(), new=n["new"])
        if self.after_sync:
            self.after_sync()

    def run(self):
        while True:
            try:
                self.check()
            except Exception:
                log.exception("cloud sync check failed")
            try:
                minutes = float((self.store.load().get("sync") or {}).get("check_minutes") or 15)
            except Exception:
                minutes = 15
            time.sleep(max(0.05, minutes) * 60)


# --------------------------------------------------------------------------- HTTP
def app_python(root):
    """The Python for `main.py apply`: the project's .venv (only it has Playwright for the form filling), even when
    the dashboard itself was started with another Python; without a .venv, the Python running the dashboard."""
    for parts in (("Scripts", "python.exe"), ("bin", "python")):  # Windows, Linux / macOS
        exe = Path(root, ".venv", *parts)
        if exe.is_file():
            return str(exe)
    return sys.executable


def stop_process_tree(root_pid):
    """End a process and all its children on Windows (taskkill /T), within 10 seconds."""
    try:
        result = subprocess.run(["taskkill.exe", "/PID", str(root_pid), "/T", "/F"],
                                capture_output=True, text=True, timeout=10)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Timed out stopping process tree for PID {root_pid}.") from exc
    except OSError as exc:
        raise RuntimeError(f"Could not stop process tree: {exc}") from exc
    if result.returncode:
        raise RuntimeError(f"Could not stop process tree: {result.stderr.strip()}")


def _stop_tree(process):
    """End main.py apply and its children (Claude, the watcher); the HIRETRON window stays open."""
    try:
        if os.name == "nt":
            stop_process_tree(process.pid)
        else:
            process.terminate()
        process.wait(timeout=5)
    except (RuntimeError, subprocess.TimeoutExpired):
        process.kill()
        process.wait(timeout=5)


def _last_window(log_path):
    """The HIRETRON window the job's last run worked in, or None."""
    return applier_flow.last_stage(_read_log(log_path)).get("window")


def _add_line(log_path, line):
    """Add a line to the log of a run that has ended (a running one writes at its own place in the file)."""
    with open(log_path, "a", encoding="utf-8") as out:
        out.write(f"\n{line}\n")


class _NotStarted:
    """A queued run that could not be started (no Python, no main.py): reads like a run that failed at once."""
    returncode = 1

    def __init__(self, window, log_path):
        self.window, self.log_path, self.pid = window, log_path, None

    def poll(self):
        return 1


class _EarlierRun:
    """A run that an earlier dashboard started, known by its log alone; it may still work."""

    def __init__(self, log_path):
        run = applier_flow.last_stage(_read_log(log_path))
        self.log_path, self.pid, self.window, self.returncode = log_path, run.get("pid"), run.get("window"), None
        self.known = bool(self.pid or run.get("queued"))  # logs from before the PID line say too little

    def poll(self):
        """None while it works, else 0: how it ended is in the log."""
        if self.returncode is None and not self._alive():
            self.returncode = 0
        return self.returncode

    def _alive(self):
        if not self.pid:
            return False
        try:
            if os.name == "nt":  # a run keeps its log open until it ends, and Windows does not rename open files
                os.rename(self.log_path, self.log_path)
                return False
            os.kill(self.pid, 0)
        except PermissionError:
            return True
        except OSError:
            return False
        return True

    def wait(self, timeout):
        end = time.monotonic() + timeout
        while self.poll() is None:
            if time.monotonic() > end:
                raise subprocess.TimeoutExpired("main.py apply", timeout)
            time.sleep(0.1)

    def terminate(self):
        os.kill(self.pid, signal.SIGTERM)
    kill = terminate


class ApplicationWindows:
    """Generate application runs (`main.py apply --window n`), one per HIRETRON window (applier.browser_windows).
    A run takes the lowest free window, so window 1 (the one with the most logins) does most of the work; with every
    window busy it waits in line and starts as soon as one frees up. A run that waits for the user's Submit keeps its
    window: it watches that window for the thank-you page. Resume waits for the window the job ran in, where its
    page is open.

    What a card shows about a run comes from its log (flow.run_state), so it stays after a reload of the page. A new
    dashboard takes over the runs of the one before it from their logs in `log_dir`; a run that waited in line then
    is not started again, its card says so."""

    def __init__(self, count, log_dir, every=0.5):
        self.count = count      # () -> number of windows, read from the settings each time
        self.log_dir = Path(log_dir)
        self.every = every
        self.lock = threading.Lock()
        self.running = {}       # job id -> its last run, also after it ended: a process with .window and .log_path
        self.waiting = []       # in line: {"job_id", "args", "log_path", "window": the one it needs or None, "cwd"}
        self._thread = None
        for path in self.log_dir.glob("ai_application_*.log"):
            job_id, run = path.stem.rsplit("_", 1)[1], _EarlierRun(path)
            if job_id.isdigit() and run.known:
                self.running[int(job_id)] = run

    def log_path(self, job_id):
        return self.log_dir / f"ai_application_{job_id}.log"

    def _free(self, needed):
        busy = {p.window for p in self.running.values() if p.poll() is None}
        if needed:
            return None if needed in busy else needed
        return next((w for w in range(1, max(1, int(self.count() or 1)) + 1) if w not in busy), None)

    def _launch(self, request, window):
        log_path = request["log_path"]
        kwargs = {"stderr": subprocess.STDOUT}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            with open(log_path, "w", encoding="utf-8") as out:
                # the window: Resume finds the job's page open there
                out.write(f"WINDOW: {window}\nSTARTED: {_now()}\n" + ("RESUME\n" if "--resume" in request["args"] else ""))
                out.flush()
                process = subprocess.Popen(request["args"] + ["--window", str(window)], cwd=request["cwd"],
                                           stdout=out, **kwargs)
        except OSError as e:
            with open(log_path, "a", encoding="utf-8") as out:
                out.write(f"Could not start the application: {e}\n")
            process = _NotStarted(window, log_path)
        process.window, process.log_path = window, log_path
        return process

    def _dispatch(self):
        """Start every waiting run whose window is free, first come first served (lock held)."""
        for request in list(self.waiting):
            window = self._free(request["window"])
            if window is not None:
                self.waiting.remove(request)
                self.running[request["job_id"]] = self._launch(request, window)

    def _watch(self):
        while True:
            time.sleep(self.every)
            with self.lock:
                self._dispatch()
                if not self.waiting:
                    self._thread = None
                    return

    def start(self, job_id, args, window=None, cwd=None):
        """{"window": n} when the run started, {"queued": place in line} when it waits, None when the job already
        has a run (working or in line). `window`: the one it must use (Resume)."""
        with self.lock:
            p, log_path = self.running.get(job_id), self.log_path(job_id)
            if (p is not None and p.poll() is None) or any(r["job_id"] == job_id for r in self.waiting):
                return None
            self.running.pop(job_id, None)
            last = _last_window(log_path)
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text((f"WINDOW: {last}\n" if last else "") + ("RESUME\n" if "--resume" in args else "")
                                + f"QUEUED: {_now()}\n", encoding="utf-8")
            request = {"job_id": job_id, "args": list(args), "log_path": log_path, "window": window, "cwd": cwd}
            self.waiting.append(request)
            self._dispatch()
            if job_id in self.running:
                return {"window": self.running[job_id].window}
            if self._thread is None:
                self._thread = threading.Thread(target=self._watch, daemon=True)
                self._thread.start()
            return {"queued": self.waiting.index(request) + 1}

    def status(self, job_id):
        """The job's last run: running, found, window, place in line (queued) and flow.run_state of its log."""
        with self.lock:
            for place, request in enumerate(self.waiting, 1):
                if request["job_id"] == job_id:
                    return {"running": True, "found": True, "state": "queued", "queued": place}
            process = self.running.get(job_id)
        if process is None:
            return {"running": False, "found": False}
        code = process.poll()  # before the log is read: its last lines are there once it ended
        text = _read_log(process.log_path)
        run = {**applier_flow.run_state(text, code is None), "running": code is None, "found": True,
               "window": process.window}
        run.pop("queued", None)  # that is the place in line, and it has left the line
        if code is not None:
            run["exit_code"] = code
        if code:
            run["output"] = _output_tail(text)
            if run["state"] == "failed" and not run.get("ended"):  # it crashed: its last words say more
                run["message"] = run["output"].split("\n")[-1] or run["message"]
        elif code == 0 and run["state"] == "failed" and not isinstance(process, _EarlierRun) and not run.get("ended"):
            run["state"] = "done"
        return run

    def card(self, job_id):
        """status() while there is something to show: a run that works or waits in line, a question the user has not
        answered, a failure they have not closed. Else None."""
        run = self.status(job_id)
        open_end = run["found"] and not run.get("seen") and (
            run["state"] in ("ask", "ready", "failed") or run["state"] == "done" and run.get("ready"))
        return run if run["running"] or open_end else None

    def cancel(self, job_id, how="stopped"):
        """Take a run out of the line, or end it (main.py apply and its children; the window stays open)."""
        with self.lock:
            request = next((r for r in self.waiting if r["job_id"] == job_id), None)
            if request:
                self.waiting.remove(request)
            process = self.running.get(job_id)
        if not request:
            if process is None or process.poll() is not None:
                return False
            _stop_tree(process)
        _add_line(self.log_path(job_id), "ENDED: " + json.dumps({"how": how, "at": _now()}))
        with self.lock:
            self._dispatch()
        return True

    def make_room(self, job_id):
        """Before Resume: the job's own run ends when all it does is wait for the user."""
        if self.status(job_id).get("state") in ("ready", "waiting", "ask"):
            self.cancel(job_id)

    def sent(self, job_id):
        """The user sent the application: when, as far as the run knows, else now. A run that still waits ends."""
        when = self.status(job_id).get("sent_at") or _now()
        self.cancel(job_id, how="sent")
        return when

    def dismiss(self, job_id):
        """The user closed the card's note about a run that ended: it stays away. False while the run works."""
        run = self.status(job_id)
        if run["running"] or not run["found"]:
            return False
        _add_line(self.log_path(job_id), "SEEN")
        return True


def make_server(cfg, port=8000, cfg_path=None, env_path=".env", http_factory=None, auto_run=False,
                application_profile_dir=None, browser_actions=None, rank_claude_run=None, mail_claude_run=None,
                cv_claude_run=None):
    store = ConfigStore(cfg, cfg_path)
    runner = Runner(store, http_factory)
    sched = AutoRun(store, runner)
    mail = mailwatch.MailWatcher(store.load, claude_run=mail_claude_run)  # the Pipeline page's Outlook checks
    profile_dir = Path(application_profile_dir) if application_profile_dir else (
        Path(__file__).resolve().parent.parent / "profile"
    )
    my = my_profile.Store(profile_dir)  # Settings > My profile
    cv_upload = {}  # the uploaded CV's changes until the user saves the ticked ones: version, changes
    ranker = ranking.Ranker(store.load, profile_dir, claude_run=rank_claude_run)

    def rank_after_run(result, opts):
        s = ranking.settings(store.load())
        if s["enabled"] and s["auto_after_run"] and not opts.get("dry_run") and not result.get("cancelled"):
            ranker.start()
    runner.after_run = rank_after_run

    def rank_waiting():
        """After a cloud sync and when the dashboard opens: the AI ranks every job that waits (ranking.auto_after_run)."""
        s = ranking.settings(store.load())
        if s["enabled"] and s["auto_after_run"] and not runner.state["running"] and ranker.pending():
            ranker.start()
    cloud = CloudSync(store, runner, http_factory, after_sync=rank_waiting)
    project_root = Path(cfg_path).resolve().parent if cfg_path else Path(__file__).resolve().parents[1]
    windows = ApplicationWindows(lambda: applier.settings(store.load()).get("browser_windows"), project_root / "data")
    # the HIRETRON browser (Claude applier part 2): one action at a time; tests pass their own actions
    browser_actions = browser_actions or (lambda c, data_dir: applier_forms.BrowserActions(c, data_dir))
    browser_lock = threading.Lock()
    if auto_run:
        sched.start()
        cloud.start()
        mail.begin()

    class H(BaseHTTPRequestHandler):
        def _send(self, code, body, ctype="application/json", extra=None):
            data = body if isinstance(body, bytes) else body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", f"{ctype}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _json(self, obj, code=200):
            return self._send(code, json.dumps(obj, default=str), extra={"X-Page-Version": page_version()})

        def _host_ok(self):
            host = (self.headers.get("Host") or "").split(":")[0]
            return host in ("127.0.0.1", "localhost", "")

        def _same_origin(self):
            o = self.headers.get("Origin")
            if not o:
                return True
            return urlsplit(o).hostname in ("127.0.0.1", "localhost")

        def _db(self, c=None):
            return DB((c or store.load())["db_path"])

        # ---------------------------------------------------------------- Claude applier
        def _start_application(self, c, job_id, description, body):
            """Run `main.py apply` in the background; its output goes to data/ai_application_<id>.log. A job you applied
            to already (sent_already) starts only with `again`: the answer {"applied": ...} makes the page ask first."""
            db = self._db(c)
            job = db.con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not job:
                return self._json({"error": "job not found"}, 404)
            before = None if body.get("again") is True or body.get("resume") is True else sent_already(db, job)
            if before:
                return self._json({"started": False, "job_id": job_id, "applied": before})
            data_dir = Path(c["db_path"]).resolve().parent
            desc_path = data_dir / "applier" / f"description_{job_id}.txt"
            if description:
                desc_path.parent.mkdir(parents=True, exist_ok=True)
                desc_path.write_text(description, encoding="utf-8")
            args = [app_python(project_root), "-u", str(project_root / "main.py"),
                    "--config", str(Path(cfg_path).resolve()) if cfg_path else "config.yaml",
                    "apply", str(job_id), "--profile-dir", str(profile_dir), "--auto"]
            if body.get("resume") is True:  # Resume: the page open in the HIRETRON window, no new CV
                args.append("--resume")
            if body.get("lang") in ("en", "de"):
                args += ["--lang", body["lang"]]
            if description:
                args += ["--description-file", str(desc_path)]
            needed = None
            if body.get("resume") is True:  # works on the page open in the window the job ran in (1: before there were more)
                needed = _last_window(windows.log_path(job_id)) or 1
                windows.make_room(job_id)
            result = windows.start(job_id, args, window=needed, cwd=str(project_root))
            if result is None:
                return self._json({"error": "This job's application is already running or waiting"}, 409)
            return self._json({"started": "window" in result, "job_id": job_id, **result})

        def _manual_apply(self, c, body):
            """Manual apply: a pasted job link -> the job (source "manual", Shortlisted) -> Generate application.
            The page is read in the HIRETRON browser; what it does not give comes back as {"need": [...]} for the
            user to fill in, and nothing is saved until then. A link already in the list reuses that job. A job you
            applied to already comes back as {"applied": ...}: `again` = apply anyway."""
            url = strip_tracking(str(body.get("url") or "").strip())
            if not url.lower().startswith(("http://", "https://")):
                return self._json({"error": "Paste the job's web link (starting with https://)"}, 400)
            given = {k: str(body.get(k) or "").strip() for k in ("title", "company", "description")}
            if len(given["description"]) > 12000:
                return self._json({"error": "description is too long"}, 400)
            db, key = self._db(c), norm_url(url)
            known = db.con.execute("SELECT id FROM jobs WHERE url_key=? UNION ALL "
                                   "SELECT job_id FROM aliases WHERE url_key=?", (key, key)).fetchone()
            again = body.get("again") is True
            before = known and not again and sent_already(
                db, db.con.execute("SELECT * FROM jobs WHERE id=?", (known[0],)).fetchone())
            if before:
                return self._json({"applied": before})
            if known:
                db.con.execute("UPDATE jobs SET closed=0, status=CASE status WHEN 'new' THEN 'interested' ELSE status "
                               "END, sources=CASE WHEN (',' || COALESCE(sources,'') || ',') LIKE '%,manual,%' "
                               "THEN sources ELSE TRIM(COALESCE(sources,'') || ',manual', ',') END WHERE id=?",
                               (known[0],))  # "manual" in sources: it shows on the Manual apply page
                db.commit()
                return self._start_application(c, known[0], given["description"], body)
            page = {}
            if not all(given.values()):
                if not browser_lock.acquire(blocking=False):
                    return self._json({"error": "Another browser action is running"}, 409)
                try:
                    actions = browser_actions(c, self._application_data_dir(c))
                    actions.open(url)
                    page = actions.read()
                except BrowserError as e:
                    return self._json({"error": str(e)}, 400)
                finally:
                    browser_lock.release()
            info = applier_manual.job_from_page(page, given)
            if info["need"]:
                return self._json({k: info[k] for k in ("need", "reason", "title", "company")})
            before = None if again else sent_already(db, {"status": "new", "applied_at": None, **{
                k: info[k] for k in ("company", "title", "description")}})
            if before:
                return self._json({"applied": before})
            job = Job(source="manual", title=info["title"], company=info["company"], location=info["location"],
                      url=url, description=info["description"], posted=info["posted"])
            scoring.enrich(job, c, db.company_sizes())
            db.upsert(job, key, content_key(job.company, job.title), now_iso(), by_content=False)
            job_id = db.con.execute("SELECT id FROM jobs WHERE url_key=?", (key,)).fetchone()["id"]
            db.set_status(job_id, "interested")  # chosen by hand: rescoring never closes it
            db.commit()
            return self._start_application(c, job_id, info["description"], body)

        def _application_data_dir(self, c):
            return Path(c["db_path"]).resolve().parent

        def _mark_applications(self, c, jobs):
            """has_application on each job: its card offers Resume once Generate application made the CV. `run`: its
            application run while there is something to show (ApplicationWindows.card); how an old run ended says
            nothing about a job that has moved on."""
            try:
                made = applier.index(self._application_data_dir(c))
            except (OSError, ValueError):  # a broken index must not break the job list
                made = {}
            for j in jobs:
                j["has_application"] = str(j["id"]) in made
                run = windows.card(j["id"])
                j["run"] = run if run and (run["running"] or j["status"] in ("new", "interested")) else None
            return jobs

        def _browser(self, c, action):
            """Run one HIRETRON-browser action; its BrowserError becomes a 400 with the message."""
            if not browser_lock.acquire(blocking=False):
                return self._json({"error": "Another browser action is running"}, 409)
            try:
                return self._json(action(browser_actions(c, self._application_data_dir(c))))
            except BrowserError as e:
                return self._json({"error": str(e)}, 400)
            finally:
                browser_lock.release()

        def _job_row(self, c, job_id):
            row = self._db(c).con.execute(
                "SELECT id, title, company, location, description, language, url, apply_url FROM jobs WHERE id=?",
                (job_id,)).fetchone()
            return dict(row) if row else None

        def do_GET(self):
            if not self._host_ok():
                return self._send(403, '{"error":"forbidden host"}')
            u = urlsplit(self.path)
            qs = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path == "/" or u.path.startswith("/static/"):
                    f = STATIC / (Path(u.path).name if u.path != "/" else "index.html")  # .name: no ../ escapes
                    if not f.is_file() or f.suffix not in STATIC_TYPES:
                        return self._send(404, "not found", "text/plain")
                    return self._send(200, f.read_bytes(), STATIC_TYPES[f.suffix])
                c = store.load()
                if u.path == "/api/jobs":
                    d = query_jobs(self._db(c), qs)
                    self._mark_applications(c, d["jobs"])
                    mark_applied_before(self._db(c), d["jobs"])
                    return self._json(d)
                if u.path == "/api/filter-rejected":
                    db = self._db(c)
                    try:
                        offset = max(0, int(qs.get("offset", 0)))
                    except ValueError:
                        return self._send(400, '{"error":"bad offset"}')
                    total, rows = db.filter_rejects(limit=100, offset=offset, q=qs.get("q", "").strip())
                    return self._json({"total": total, "jobs": [
                        {**dict(r), "skills": json.loads(r["skills"] or "[]")} for r in rows
                    ]})
                if u.path == "/api/filter-rejected.csv":
                    db = self._db(c)
                    return self._send(
                        200,
                        export_filter_review_csv(db, qs.get("q", "").strip()),
                        "text/csv",
                        {"Content-Disposition": 'attachment; filename="filter-review.csv"'},
                    )
                if u.path == "/api/manual-jobs":  # the Manual apply page: every job added or applied to by link
                    rows = self._db(c).con.execute(
                        "SELECT * FROM jobs WHERE (',' || COALESCE(sources,'') || ',') LIKE '%,manual,%' "
                        "ORDER BY id DESC LIMIT 200").fetchall()
                    return self._json({"jobs": self._mark_applications(c, [_job_dict(r) for r in rows])})
                if u.path == "/api/job":
                    d = job_detail(self._db(c), c, int(qs.get("id", 0)))
                    if d:
                        self._mark_applications(c, [d])
                    return self._json(d or {"error": "not found"}, 200 if d else 404)
                if u.path == "/api/browser/page":
                    return self._browser(c, lambda a: a.page())
                if u.path == "/api/application":
                    job_id = int(qs.get("id", 0) or 0)
                    record = applier.load(job_id, self._application_data_dir(c))
                    if record is None:
                        return self._json({"error": "no application for this job"}, 404)
                    folder = applier.folder(job_id, self._application_data_dir(c))
                    record["files"] = {key: f"/api/application/file?id={job_id}&name={key}"
                                       for key, pdf in applier.pdf_paths(folder).items() if pdf}
                    record["folder"] = str(folder)
                    return self._json(record)
                if u.path == "/api/application/file":
                    folder = applier.folder(int(qs.get("id", 0) or 0), self._application_data_dir(c))
                    key = qs.get("name", "")
                    path = applier.pdf_paths(folder).get(key) if folder and key in ("cv", "letter") else None
                    if not path or not path.is_file() or folder.resolve() not in path.resolve().parents:
                        return self._json({"error": "not found"}, 404)
                    return self._send(200, path.read_bytes(), "application/pdf",
                                      {"Content-Disposition": f'inline; filename="{path.name}"'})
                if u.path == "/api/job/generate/status":
                    return self._json(windows.status(int(qs.get("id", 0))))
                if u.path == "/api/config":
                    env = read_env(env_path)
                    keys = {k: bool(env.get(k) or os.environ.get(k)) for k in ENV_KEYS}
                    source_names = [name for name in list(SOURCES)
                                    if name in c.get("sources", {})]
                    return self._json({"config": {k: c.get(k) for k in EDITABLE}, "env": keys,
                                       "sources": source_names, "persist": bool(cfg_path),
                                       "warnings": validate_cfg(c), "next_auto_run": sched.next_at})
                if u.path == "/api/profile":
                    return self._json(my.state())
                if u.path == "/api/run":
                    return self._json({**runner.status(qs.get("after", 0)), "sync": cloud.status(),
                                       "last_search": self._db(c).last_search()})
                if u.path == "/api/rank":
                    return self._json({**ranker.status(), "enabled": bool(ranking.settings(c)["enabled"])})
                if u.path == "/api/pipeline":
                    return self._json({**pipeline(self._db(c)), "mail": mail.status()})
                if u.path == "/api/mail":
                    return self._json(mail.status())
                if u.path == "/api/stats":
                    return self._json(stats(self._db(c)))
                if u.path == "/api/companies":
                    p = Path(ats.companies_path(c))
                    if p.is_dir():
                        text = yaml.safe_dump({"companies": ats.load_companies(c)},
                                              sort_keys=False, allow_unicode=True)
                    else:
                        text = p.read_text(encoding="utf-8") if p.exists() else ""
                    return self._json({"path": str(p), "text": text})
                if u.path == "/api/export.csv":
                    return self._send(200, export_csv(self._db(c), qs), "text/csv",
                                      {"Content-Disposition": 'attachment; filename="jobs.csv"'})
                return self._send(404, "{}")
            except Exception as e:
                log.exception("GET %s failed", u.path)
                return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

        def _profile(self, c, path, body):
            """Settings > My profile: save the form, read an uploaded CV, save its ticked changes, go back."""
            my.bank_path = applier.bank_path(self._application_data_dir(c))
            try:
                if path == "/api/profile":
                    return self._json(my.save(body.get("profiles"), body.get("version")))
                if path == "/api/profile/back":
                    return self._json(my.go_back(body.get("id")))
                if path == "/api/profile/cv":
                    state = my.state()
                    read = cv_import.read_cv(str(body.get("name") or ""), base64.b64decode(body.get("data") or "", validate=True),
                                             profiles=state["profiles"], claude_run=cv_claude_run,
                                             model=applier.settings(c)["model"])
                    changes = my_profile.compare(read["cv"], state["profiles"], source=read["text"])
                    cv_upload.update(version=state["version"], changes=changes)
                    return self._json({"changes": [{k: v for k, v in x.items() if k != "ops"} for x in changes]})
                if path == "/api/profile/cv/use":
                    if not cv_upload:
                        raise ValueError("Read the CV file again first")
                    ids = set(body.get("ids") or [])
                    ticked = [x for x in cv_upload["changes"] if x["id"] in ids]
                    state = my.state()
                    if state["version"] != cv_upload["version"]:
                        raise my_profile.Changed("The profile was changed since this CV was compared. Read the CV file again.")
                    state = my.save(my_profile.apply(state["profiles"], ticked), state["version"])
                    cv_upload.clear()
                    return self._json(state)
            except my_profile.Changed as e:
                return self._json({"error": str(e)}, 409)
            except (ValueError, TypeError, AttributeError, ClaudeError) as e:
                return self._json({"error": str(e)}, 400)
            return self._send(404, "{}")

        def do_POST(self):
            if not self._host_ok() or not self._same_origin():
                return self._send(403, '{"error":"forbidden origin"}')
            path = urlsplit(self.path).path
            if "application/json" not in (self.headers.get("Content-Type") or ""):
                return self._send(415, '{"error":"json only"}')
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            except ValueError:
                return self._send(400, '{"error":"bad json"}')
            try:
                c = store.load()
                if path == "/api/status":
                    undo = body.get("restore")  # the "before" of an earlier change: the page's Undo
                    if any(s not in STATUSES for s in ([b["status"] for b in undo] if undo else [body.get("status")])):
                        return self._send(400, '{"error":"bad status"}')
                    db = self._db(c)
                    if undo:
                        n = sum(db.restore_status(b) for b in undo)
                        db.commit()
                        return self._json({"updated": n})
                    ids = [int(i) for i in body.get("ids") or [body["id"]]]
                    before = db.statuses(ids)
                    n = sum(db.set_status(i, body["status"]) for i in ids)
                    db.commit()
                    return self._json({"updated": n, "before": before})
                if path == "/api/notes":
                    db = self._db(c)
                    n = db.set_notes(int(body["id"]), str(body.get("notes", ""))[:5000])
                    db.commit()
                    return self._json({"updated": n})
                if path == "/api/job/description":
                    job_id = int(body.get("id", 0))
                    description = str(body.get("description") or "").strip()
                    if job_id <= 0:
                        return self._json({"error": "job id must be positive"}, 400)
                    if not description:
                        return self._json({"error": "description cannot be empty"}, 400)
                    if len(description) > 12000:
                        return self._json({"error": "description is too long"}, 400)
                    db = self._db(c)
                    result = db.con.execute(
                        "UPDATE jobs SET description=? WHERE id=?",
                        (description, job_id),
                    )
                    db.commit()
                    if result.rowcount == 0:
                        return self._json({"error": "job not found"}, 404)
                    return self._json({"updated": result.rowcount})
                if path == "/api/job/generate":
                    job_id = int(body.get("id", 0))
                    description = str(body.get("description") or "").strip()
                    if job_id <= 0:
                        return self._json({"error": "job id must be positive"}, 400)
                    if len(description) > 12000:
                        return self._json({"error": "description is too long"}, 400)
                    return self._start_application(c, job_id, description, body)
                if path == "/api/job/manual":
                    return self._manual_apply(c, body)
                if path == "/api/browser/open":
                    job = self._job_row(c, int(body.get("id", 0)))
                    if not job:
                        return self._json({"error": "job not found"}, 404)
                    url = str(job.get("apply_url") or job.get("url") or "")
                    if not url.lower().startswith(("http://", "https://")):
                        return self._json({"error": "This job has no link"}, 400)
                    return self._browser(c, lambda a: (a.open(url), {"opened": url})[1])
                if path == "/api/job/use-page":
                    job_id = int(body.get("id", 0))
                    if not self._job_row(c, job_id):
                        return self._json({"error": "job not found"}, 404)
                    if not browser_lock.acquire(blocking=False):
                        return self._json({"error": "Another browser action is running"}, 409)
                    try:
                        page = browser_actions(c, self._application_data_dir(c)).read()
                    except BrowserError as e:
                        return self._json({"error": str(e)}, 400)
                    finally:
                        browser_lock.release()
                    text = str(page.get("text") or "").strip()
                    if len(text) < 300:
                        return self._json({"error": "This page has little text: open the full job ad first"}, 400)
                    text = text[:12000]
                    db = self._db(c)
                    db.con.execute("UPDATE jobs SET description=? WHERE id=?", (text, job_id))
                    db.commit()
                    return self._start_application(c, job_id, text, body)
                if path == "/api/application/fill":
                    job = self._job_row(c, int(body.get("id", 0)))
                    if not job:
                        return self._json({"error": "job not found"}, 404)
                    return self._browser(c, lambda a: a.fill(job, c, profile_dir, self._application_data_dir(c)))
                if path == "/api/application/remember":
                    sensitive = bool(body.get("include_sensitive"))
                    return self._browser(c, lambda a: {"saved": a.remember(self._application_data_dir(c), sensitive)})
                if path == "/api/application/open-folder":
                    folder = applier.folder(int(body.get("id", 0)), self._application_data_dir(c))
                    if not folder:
                        return self._json({"error": "no application for this job"}, 404)
                    browser_actions(c, self._application_data_dir(c)).open_folder(folder)
                    return self._json({"opened": str(folder)})
                if path == "/api/application/decide":
                    try:
                        return self._json(applier.decide(int(body.get("id", 0)), str(body.get("key", "")),
                                                         str(body.get("action", "")), body.get("text"),
                                                         data_dir=self._application_data_dir(c)))
                    except ValueError as e:
                        return self._json({"error": str(e)}, 400)
                if path == "/api/application/rebuild":
                    try:
                        return self._json(applier.rebuild(int(body.get("id", 0)), cfg=c, profile_dir=profile_dir,
                                                          data_dir=self._application_data_dir(c)))
                    except (ValueError, applier_build.BuildError) as e:
                        return self._json({"error": str(e)}, 400)
                if path == "/api/job/sent":  # the card's "I sent it"
                    job_id = int(body.get("id", 0))
                    db = self._db(c)
                    before = db.statuses([job_id])
                    if not before:
                        return self._json({"error": "job not found"}, 404)
                    when = windows.sent(job_id)
                    note = applier_flow.applied_note(when, applier.folder(job_id, self._application_data_dir(c)) or "")
                    db.mark_applied(job_id, when, note)
                    db.commit()
                    return self._json({"before": [{**before[0], "note": note}]})
                if path == "/api/applied-date":  # the day the user says they applied ("" = unknown)
                    db, day = self._db(c), str(body.get("date") or "")
                    before = db.statuses([int(body.get("id", 0))])
                    if not before or before[0]["applied_at"] is None:
                        return self._json({"error": "This job is not marked as applied"}, 400)
                    try:
                        if day and datetime.strptime(day, "%Y-%m-%d").date() > datetime.now().date():
                            return self._json({"error": "That day is still to come"}, 400)
                    except ValueError:
                        return self._json({"error": "Pick a date"}, 400)
                    db.set_applied_at(before[0]["id"], day)
                    db.commit()
                    return self._json({"before": before})
                if path == "/api/job/task":  # Done on something an email asks for
                    db, message_id = self._db(c), str(body.get("message_id") or "")
                    row = db.con.execute("SELECT job_id FROM mail_events WHERE message_id=?", (message_id,)).fetchone()
                    if not row:
                        return self._json({"error": "email not found"}, 404)
                    before = db.statuses([row["job_id"]])
                    db.set_task_done(message_id)
                    db.commit()
                    return self._json({"before": [{**b, "task": message_id} for b in before]})
                if path == "/api/job/date":  # the interview date, set by hand ("" = there is none)
                    db, link = self._db(c), str(body.get("link") or "").strip()
                    before = db.statuses([int(body.get("id", 0))])
                    if not before or before[0]["status"] not in SENT:
                        return self._json({"error": "This job is not a running application"}, 400)
                    if link and not (link.startswith(("https://", "http://")) and len(link) <= mailwatch.MAX_LINK):
                        return self._json({"error": "The link has to start with https://"}, 400)
                    try:  # the page sends the local time
                        at = body.get("at") and datetime.fromisoformat(str(body["at"])).astimezone().isoformat()
                    except ValueError:
                        return self._json({"error": "Pick a day and a time"}, 400)
                    job_id = before[0]["id"]
                    before[0]["manual"] = db.set_date(job_id, at or "", link, _now())
                    if at and before[0]["status"] == "applied":
                        db.set_status(job_id, "interview")
                    db.commit()
                    return self._json({"before": before})
                if path == "/api/job/run/dismiss":  # the x on the card's note about a run that ended
                    return self._json({"dismissed": windows.dismiss(int(body.get("id", 0)))})
                if path == "/api/job/generate/cancel":
                    job_id = int(body.get("id", 0))
                    if job_id <= 0:
                        return self._json({"error": "job id must be positive"}, 400)
                    return self._json({"cancelled": windows.cancel(job_id), "running": False})
                if path == "/api/config":
                    upd = body.get("config") or {}
                    test = copy.deepcopy(c)
                    _merge(test, upd)
                    errs = validate_cfg(test)
                    if any("regex" in e for e in errs):
                        return self._json({"error": "fix these first", "warnings": errs}, 400)
                    newc = store.save(upd)
                    out = {"saved": True, "warnings": validate_cfg(newc)}
                    if body.get("rescore", (newc.get("dashboard") or {}).get("rescore_on_save", True)):
                        from .pipeline import rescore_all
                        out["rescored"] = rescore_all(self._db(newc), newc)
                    return self._json(out)
                if path == "/api/rescore":
                    from .pipeline import rescore_all
                    return self._json({"rescored": rescore_all(self._db(c), c)})
                if path == "/api/preview":
                    return self._json(preview_rescore(self._db(c), c, body.get("config") or {}))
                if path == "/api/lab":
                    return self._json(lab(c, body))
                if path == "/api/run":
                    if (body.get("size") or "auto") not in ("auto", *SIZES):
                        return self._json({"error": "unknown size"}, 400)
                    ok = runner.start(body)
                    return self._json({"started": ok, "reason": "" if ok else "a run is already in progress"},
                                      200 if ok else 409)
                if path == "/api/visit":
                    return self._json(visit(self._db(c)))
                if path == "/api/run/stop":
                    return self._json({"stopping": runner.stop()})
                if path == "/api/rank":
                    if not ranking.settings(c)["enabled"]:
                        return self._json({"error": "AI ranking is off (ranking.enabled in config.yaml)"}, 409)
                    ok = ranker.start(everything=bool(body.get("all")))
                    return self._json({"started": ok, "reason": "" if ok else "AI ranking is already running"},
                                      200 if ok else 409)
                if path == "/api/rank/stop":
                    return self._json({"stopping": ranker.stop()})
                if path == "/api/mail/check":
                    if not mailwatch.settings(c)["enabled"]:
                        return self._json({"error": "Mail checks are off (mail.enabled in config.yaml)"}, 409)
                    ok = mail.start()
                    return self._json({"started": ok, "reason": "" if ok else "A mail check is already running"},
                                      200 if ok else 409)
                if path == "/api/db/clear":
                    if runner.state["running"]:
                        return self._json({"error": "cannot clear database while a pipeline run is in progress"}, 409)
                    db = self._db(c)
                    counts = db.clear()
                    db.commit()
                    log.info("database cleared (%s)", counts)
                    return self._json({"cleared": counts})
                if path == "/api/companies":
                    text = body.get("text", "")
                    parsed = yaml.safe_load(text) or {}
                    if not isinstance(parsed, dict) or not isinstance(parsed.get("companies", []) or [], list):
                        return self._json({"error": "top level must be `companies: [...]`"}, 400)
                    for e in parsed.get("companies") or []:
                        if not isinstance(e, dict) or not e.get("ats") or not e.get("slug"):
                            return self._json({"error": f"each company needs ats and slug: {e}"}, 400)
                    p = Path(ats.companies_path(c))
                    if p.is_dir():
                        groups = {}
                        for e in parsed["companies"]:
                            groups.setdefault(str(e["ats"]).lower(), []).append(e)
                        p.mkdir(parents=True, exist_ok=True)
                        for kind, entries in groups.items():
                            (p / f"{kind}.yaml").write_text(
                                yaml.safe_dump({"companies": entries}, sort_keys=False, allow_unicode=True),
                                encoding="utf-8")
                        for stale in p.glob("*.yaml"):  # only ATS lists: top.yaml lives here too
                            if stale.stem in ats.FETCHERS and stale.stem not in groups:
                                stale.write_text("companies: []\n", encoding="utf-8")
                    else:
                        p.write_text(text, encoding="utf-8")
                    return self._json({"saved": True, "count": len(parsed.get("companies") or [])})
                if path == "/api/check-slugs":
                    return self._json({"results": ats.check_slugs(c, (http_factory or Http)(c))})
                if path == "/api/env":
                    upd = {k: str(v).strip() for k, v in (body.get("env") or {}).items() if k in ENV_KEYS}
                    if any("\n" in v or "\r" in v for v in upd.values()):
                        return self._send(400, '{"error":"bad value"}')
                    write_env(env_path, upd)
                    return self._json({"saved": list(upd)})
                if path.startswith("/api/profile"):
                    return self._profile(c, path, body)
                return self._send(404, "{}")
            except yaml.YAMLError as e:
                return self._json({"error": f"YAML error: {e}"}, 400)
            except (KeyError, TypeError, ValueError) as e:
                return self._json({"error": f"bad request: {e}"}, 400)
            except Exception as e:
                log.exception("POST %s failed", path)
                return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

        def log_message(self, *a):  # keep the console quiet
            pass

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        request_queue_size = 64  # default 5: with several tabs open Windows refuses the connections that do not fit

    srv = Server(("127.0.0.1", port), H)  # localhost only
    srv.runner = runner
    srv.ranker = ranker
    srv.cloud = cloud
    srv.mail = mail
    return srv


def serve(cfg, port=8001, open_browser=True, cfg_path="config.yaml"):
    from .pipeline import rescore_all
    db = DB(cfg["db_path"])
    db.purge_filter_rejects()  # older than 7 days, also when the cloud brings nothing new
    n = rescore_all(db, cfg)
    db.compact()
    db.con.close()
    print(f"startup rescored {n} stored jobs")
    srv = make_server(cfg, port, cfg_path=cfg_path, auto_run=True)
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    print(f"Dashboard running at {url}  (Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
