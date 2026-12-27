import csv
import gzip
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .core import ad_key, applicant_level, norm_company, norm_title, redact, same_job, strip_tracking

log = logging.getLogger("jobhunter")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  url_key TEXT UNIQUE, content_key TEXT,
  source TEXT, sources TEXT, title TEXT, company TEXT, location TEXT,
  url TEXT, apply_url TEXT, description TEXT, posted TEXT,
  remote TEXT, german_required TEXT, english_ok INTEGER, skills TEXT,
  seniority TEXT, visa INTEGER, score REAL,
  status TEXT DEFAULT 'new', closed INTEGER DEFAULT 0,
  first_seen TEXT, last_seen TEXT, notion_page_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_content ON jobs(content_key);
CREATE TABLE IF NOT EXISTS aliases(url_key TEXT PRIMARY KEY, job_id INTEGER);
CREATE TABLE IF NOT EXISTS rejected(url_key TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS relevance_rejects(
  url_key TEXT PRIMARY KEY, source TEXT, title TEXT, company TEXT, location TEXT,
  url TEXT, apply_url TEXT, description TEXT, posted TEXT, score REAL, skills TEXT,
  reason TEXT, rejected_at TEXT
);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
-- AI company size per normalized company name (ranking.rate_companies): large / mid / small / agency / unknown
CREATE TABLE IF NOT EXISTS company_size(company_key TEXT PRIMARY KEY, size TEXT, at TEXT);
-- career boards found by jobhunter/discover.py, per normalized employer name. status: on (polled by the ats_* sources),
-- global (too big / mostly abroad: not polled), none (no board found: looked up again after discovery.recheck_days)
CREATE TABLE IF NOT EXISTS company_feeds(
  company_key TEXT PRIMARY KEY, name TEXT, ats TEXT, slug TEXT, eu INTEGER DEFAULT 0, domain TEXT,
  status TEXT, jobs INTEGER, de_jobs INTEGER, checked_at TEXT
);
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, started TEXT, finished TEXT, sources TEXT,
  dry_run INTEGER, fetched INTEGER, new INTEGER, errors TEXT
);
-- one row per email read from the applicant's Outlook mailbox (jobhunter/mailwatch.py): local only, never in the
-- cloud snapshot (that one is built in GitHub Actions). job_id 0 = not about an application (job alerts, newsletters)
CREATE TABLE IF NOT EXISTS mail_events(
  message_id TEXT PRIMARY KEY, job_id INTEGER, received TEXT, sender TEXT, subject TEXT, kind TEXT,
  company TEXT, title TEXT, summary TEXT, next_step TEXT, event_at TEXT, location TEXT, contact TEXT,
  deadline TEXT, web_link TEXT, checked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_mail_job ON mail_events(job_id);
"""
MAIL_COLUMNS = ("message_id", "job_id", "received", "sender", "subject", "kind", "company", "title", "summary",
                "next_step", "event_at", "location", "contact", "deadline", "web_link", "link", "ends", "checked_at")
# statuses that mean the application was sent (jobs.applied_at is stamped when a job first reaches one).
# applied_at: when it was sent, NULL = not sent, "" = sent, but nobody knows when
SENT = ("applied", "interview", "offer")
FILTER_REVIEW_DAYS = 7  # filtered-out jobs are kept this long, with their full details
# The cloud run saves the database as one file on GitHub, which refuses files over 100 MB. Above this size the snapshot
# leaves out the oldest filtered-out jobs.
SNAPSHOT_MAX_BYTES = 80 * 1024 * 1024
KEYS_VERSION = 1  # PRAGMA user_version once _one_key_per_ad() ran on a database
# Working-student jobs have their own dashboard view; the main list leaves them out.
MAIN_LIST = "COALESCE(seniority,'')<>'working_student'"


def _filter_review_cutoff():
    return (datetime.now(timezone.utc) - timedelta(days=FILTER_REVIEW_DAYS)).isoformat(timespec="seconds")


# Job columns a fetch produces. When a synced (cloud) copy of a job is newer, these are taken from it;
# status and notes are yours and are never overwritten by a sync (notion_page_id: unused, kept in old databases).
FETCH_COLUMNS = ("source", "title", "company", "location", "url", "apply_url", "description", "posted", "remote",
                 "german_required", "english_ok", "skills", "seniority", "visa", "score", "language", "german_reason",
                 "applicants")

MIGRATIONS = [("jobs", "notes", "TEXT DEFAULT ''"), ("jobs", "language", "TEXT"), ("jobs", "german_reason", "TEXT"),
              ("runs", "size", "TEXT DEFAULT 'auto'"),
              # AI ranking (jobhunter/ranking.py): local only, not fetch columns, so a sync never overwrites them
              ("jobs", "ai_qa", "TEXT"), ("jobs", "ai_german", "TEXT"), ("jobs", "ai_fit", "INTEGER"),
              ("jobs", "ai_reason", "TEXT"), ("jobs", "ai_at", "TEXT"),
              ("jobs", "top_company", "INTEGER DEFAULT 0"),   # companies/top.yaml or AI size "large"
              ("jobs", "applicants", "TEXT DEFAULT ''"),      # LinkedIn's applicant note (Job.applicants)
              ("jobs", "title_key", "TEXT"),                  # core.norm_title(title): finds one job on other portals
              ("jobs", "applied_at", "TEXT"),                 # first time the job reached applied (local only)
              ("mail_events", "link", "TEXT DEFAULT ''"),     # to join the call, book a time, take the test
              ("mail_events", "ends", "TEXT DEFAULT ''"),     # what the email ended: date / task / both
              ("mail_events", "task_done", "INTEGER DEFAULT 0")]  # its next_step: ticked off on the card
# who wins when two stored jobs turn out to be one (merge_duplicates): the furthest along
STATUS_RANK = {"new": 0, "interested": 1, "rejected": 2, "applied": 3, "interview": 4, "offer": 5}
AI_COLUMNS = ("ai_qa", "ai_german", "ai_fit", "ai_reason", "ai_at")
CLOUD_SAVED = "cloud_saved"  # meta key: when the cloud run that made the newest merged snapshot finished


class DB:
    def __init__(self, path, dry_run=False):
        self.path = str(path)
        if dry_run:
            # work on an in-memory copy so nothing is persisted
            self.con = sqlite3.connect(":memory:")
            if Path(path).exists():
                src = sqlite3.connect(path)
                src.backup(self.con)
                src.close()
        else:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            self.con = sqlite3.connect(path, timeout=30)
            if path != ":memory:":
                # WAL lets the dashboard read while a run is writing; the default rollback journal made
                # dashboard requests fail with "database is locked" for as long as a source was being saved.
                try:
                    self.con.execute("PRAGMA journal_mode=WAL")
                except sqlite3.OperationalError:
                    pass  # another connection holds a lock right now; a later connection switches the file
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA)
        for table, col, decl in MIGRATIONS:  # add columns introduced after the first release
            cols = {r[1] for r in self.con.execute(f"PRAGMA table_info({table})")}
            if col not in cols:
                self.con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        self.con.execute("CREATE INDEX IF NOT EXISTS idx_jobs_title ON jobs(title_key)")
        self.con.create_function("ad_key", 1, ad_key, deterministic=True)
        if self.con.execute("PRAGMA user_version").fetchone()[0] < KEYS_VERSION:
            self._one_key_per_ad()
        missing = self.con.execute("SELECT id, title FROM jobs WHERE title_key IS NULL").fetchall()
        if missing:  # jobs stored before title_key existed
            self.con.executemany("UPDATE jobs SET title_key=? WHERE id=?",
                                 [(norm_title(r["title"]), r["id"]) for r in missing])
            self.con.commit()
        # jobs marked applied before applied_at existed. Looked up first: an UPDATE opens a write transaction even
        # when it changes nothing, and the dashboard's request connections stay open
        unstamped = f"applied_at IS NULL AND status IN {SENT}"
        if self.con.execute(f"SELECT 1 FROM jobs WHERE {unstamped} LIMIT 1").fetchone():
            self.con.execute(f"UPDATE jobs SET applied_at='' WHERE {unstamped}")
            self.con.commit()

    def _one_key_per_ad(self):
        """Once per database: before core.ad_key, every search stored the same Jooble / Adzuna ad under another key.
        Copies in Filter Review shrink to the newest one."""
        self.con.commit()
        self.con.execute("BEGIN IMMEDIATE")  # the dashboard opens several connections at once: one does it, others wait
        if self.con.execute("PRAGMA user_version").fetchone()[0] < KEYS_VERSION:
            self.con.execute("UPDATE OR IGNORE jobs SET url_key=ad_key(url_key) WHERE ad_key(url_key)<>url_key")
            for table, cols in (("aliases", "job_id"), ("rejected", None)):
                more = f", {cols}" if cols else ""
                self.con.execute(f"INSERT OR IGNORE INTO {table}(url_key{more}) SELECT ad_key(url_key){more} "
                                 f"FROM {table} WHERE ad_key(url_key)<>url_key")
                self.con.execute(f"DELETE FROM {table} WHERE ad_key(url_key)<>url_key")
            self.con.execute("DELETE FROM relevance_rejects WHERE rowid NOT IN (SELECT newest FROM "  # MAX(): SQLite takes
                             "(SELECT rowid newest, MAX(rejected_at) FROM relevance_rejects "         # rowid from that row
                             "GROUP BY ad_key(url_key)))")
            self.con.execute("UPDATE relevance_rejects SET url_key=ad_key(url_key) WHERE ad_key(url_key)<>url_key")
            self.con.execute(f"PRAGMA user_version={KEYS_VERSION}")
        self.con.commit()

    # ---- lookups -------------------------------------------------------
    def known(self, url_key):
        if not url_key:
            return False
        for table in ("jobs", "aliases", "rejected"):
            if self.con.execute(f"SELECT 1 FROM {table} WHERE url_key=?", (url_key,)).fetchone():
                return True
        return False

    def reject(self, url_key):
        if url_key:
            self.con.execute("INSERT OR IGNORE INTO rejected(url_key) VALUES(?)", (url_key,))

    def save_filter_reject(self, job, url_key, ts, reason):
        self.con.execute(
            """INSERT INTO relevance_rejects(url_key, source, title, company, location, url, apply_url,
               description, posted, score, skills, reason, rejected_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(url_key) DO UPDATE SET source=excluded.source, title=excluded.title,
               company=excluded.company, location=excluded.location, url=excluded.url,
               apply_url=excluded.apply_url, description=excluded.description, posted=excluded.posted,
               score=excluded.score, skills=excluded.skills, reason=excluded.reason""",
            (url_key, job.source, job.title, job.company, job.location, job.url, job.apply_url,
             job.description, job.posted, job.score, json.dumps(job.skills), reason, ts))

    def filter_rejects(self, limit=100, offset=0, q=""):
        """Filter Review rows of the last 7 days, newest first. Read-only: the dashboard calls this while a run
        may be writing, so expired rows are skipped here and deleted by purge_filter_rejects() at run start."""
        where = " WHERE rejected_at >= ?"
        args = [_filter_review_cutoff()]
        term = (q or "").strip()
        if term:
            fields = ("title", "company", "location", "source", "reason", "description", "url", "apply_url")
            where += " AND (" + " OR ".join(f"COALESCE({field}, '') LIKE ?" for field in fields) + ")"
            args += [f"%{term}%"] * len(fields)
        total = self.con.execute(
            f"SELECT COUNT(*) c FROM relevance_rejects{where}", args).fetchone()["c"]
        rows = self.con.execute(
            f"SELECT * FROM relevance_rejects{where} ORDER BY rejected_at DESC LIMIT ? OFFSET ?",
            [*args, limit, offset]).fetchall()
        return total, rows

    def purge_filter_rejects(self):
        """Delete Filter Review rows older than 7 days (at run start and after a sync, not once per rejected job)."""
        return self.con.execute("DELETE FROM relevance_rejects WHERE rejected_at < ?",
                                (_filter_review_cutoff(),)).rowcount

    def compact(self, min_free_mb=50):
        """Shrink the file after a big delete (SQLite keeps the freed space inside it). True when it did; skipped while
        little is free or another connection is writing."""
        free, page = (self.con.execute(f"PRAGMA {p}").fetchone()[0] for p in ("freelist_count", "page_size"))
        if free * page < min_free_mb * 1024 * 1024:
            return False
        self.commit()
        try:
            self.con.execute("VACUUM")
        except sqlite3.OperationalError as e:
            log.info("database not compacted this time: %s", e)
            return False
        return True

    # ---- writes --------------------------------------------------------
    def upsert(self, job, url_key, ckey, ts, by_content=True, alt_key=""):
        """Returns 'new', 'seen' or 'dup'. alt_key = the job's other URL (e.g. public page vs employer link);
        it is stored as an alias so known() recognises the job whichever URL a source reports."""
        res, job_id = self._upsert(job, url_key, ckey, ts, by_content)
        if alt_key and alt_key != url_key and job_id:
            self.con.execute("INSERT OR IGNORE INTO aliases(url_key, job_id) VALUES(?,?)", (alt_key, job_id))
        if res != "new" and job_id:
            self._refresh_applicants(job_id, job.applicants)
        return res

    def _refresh_applicants(self, job_id, note):
        """A job seen again: LinkedIn's search card says "Be an early applicant" only while that is true, so a card
        without it drops an earlier "few applicants" note; a count from the job page ("Over 200") stays."""
        if note is None:  # the source never says
            return
        if not note:
            old = self.con.execute("SELECT applicants FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not old or applicant_level(old[0]) != "few":
                return
        self.con.execute("UPDATE jobs SET applicants=? WHERE id=?", (note, job_id))

    def _upsert(self, job, url_key, ckey, ts, by_content):
        row = self.con.execute("SELECT id FROM jobs WHERE url_key=?", (url_key,)).fetchone()
        if row:
            self.con.execute("UPDATE jobs SET last_seen=?, closed=0 WHERE id=?", (ts, row["id"]))
            return "seen", row["id"]
        al = self.con.execute("SELECT job_id FROM aliases WHERE url_key=?", (url_key,)).fetchone()
        if al:
            self.con.execute("UPDATE jobs SET last_seen=?, closed=0 WHERE id=?", (ts, al["job_id"]))
            return "seen", al["job_id"]
        if by_content:
            d = (self.con.execute("SELECT id, sources FROM jobs WHERE content_key=? LIMIT 1", (ckey,)).fetchone()
                 or self._find_same_job(dict(company=job.company, title=job.title, location=job.location,
                                             description=job.description, posted=job.posted, first_seen=ts)))
            if d:
                srcs = set((d["sources"] or "").split(",")) | {job.source.split(":")[0]}
                self.con.execute("UPDATE jobs SET sources=?, last_seen=?, closed=0 WHERE id=?",
                                 (",".join(sorted(s for s in srcs if s)), ts, d["id"]))
                self.con.execute("INSERT OR IGNORE INTO aliases(url_key, job_id) VALUES(?,?)", (url_key, d["id"]))
                return "dup", d["id"]
        cur = self.con.execute(
            """INSERT INTO jobs(url_key, content_key, source, sources, title, company, location, url,
               apply_url, description, posted, remote, german_required, english_ok, skills, seniority,
               visa, score, first_seen, last_seen, language, german_reason, top_company, applicants, title_key)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (url_key, ckey, job.source, job.source.split(":")[0], job.title, job.company, job.location,
             job.url, job.apply_url, job.description, job.posted, job.remote, job.german_required,
             None if job.english_ok is None else int(job.english_ok), json.dumps(job.skills),
             job.seniority, int(job.visa), job.score, ts, ts,
             job.language, job.german_reason, int(job.top_company), job.applicants or "", norm_title(job.title)))
        return "new", cur.lastrowid

    def _find_same_job(self, job):
        """A stored job that is this one under another employer spelling (core.same_job), or None."""
        key = norm_title(job.get("title"))
        if not key:
            return None
        for r in self.con.execute("SELECT id, sources, last_seen, company, title, location, description, posted, "
                                  "first_seen FROM jobs WHERE title_key=? ORDER BY id", (key,)):
            if same_job(job, dict(r)):
                return r
        return None

    def close_missing(self, source, ts):
        """Mark jobs of this exact source (e.g. 'greenhouse:acme') not seen in this run as closed."""
        cur = self.con.execute(
            "UPDATE jobs SET closed=1 WHERE source=? AND closed=0 AND last_seen < ?", (source, ts))
        return cur.rowcount

    def update_enrichment(self, row_id, job):
        self.con.execute(
            """UPDATE jobs SET remote=?, german_required=?, english_ok=?, skills=?, seniority=?,
               visa=?, score=?, language=?, german_reason=?, top_company=? WHERE id=?""",
            (job.remote, job.german_required, None if job.english_ok is None else int(job.english_ok),
             json.dumps(job.skills), job.seniority, int(job.visa), job.score,
             job.language, job.german_reason, int(job.top_company), row_id))

    def save_company_sizes(self, items, ts):
        """items: [(normalized company name, size)] from the AI company rating."""
        self.con.executemany("INSERT OR REPLACE INTO company_size(company_key, size, at) VALUES(?,?,?)",
                             [(k, size, ts) for k, size in items])

    def company_sizes(self):
        """AI company sizes: {normalized company name: size}."""
        return dict(self.con.execute("SELECT company_key, size FROM company_size").fetchall())

    # ---- company feeds (discover.py) ------------------------------------
    def save_feed(self, key, name, entry, status, jobs, de_jobs, ts):
        """entry: {ats, slug, eu?, domain?} of the board found, or None (no board)."""
        e = entry or {}
        self.con.execute("INSERT OR REPLACE INTO company_feeds(company_key, name, ats, slug, eu, domain, status, jobs, "
                         "de_jobs, checked_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                         (key, name, e.get("ats"), e.get("slug"), int(bool(e.get("eu"))), e.get("domain"), status,
                          jobs, de_jobs, ts))

    def feed_entries(self):
        """Boards the ats_* sources poll, as company-list entries: [{name, ats, slug, eu?, domain?}]."""
        out = []
        for r in self.con.execute("SELECT name, ats, slug, eu, domain FROM company_feeds WHERE status='on' "
                                  "ORDER BY name"):
            e = {"name": r["name"], "ats": r["ats"], "slug": r["slug"]}
            if r["eu"]:
                e["eu"] = True
            if r["domain"]:
                e["domain"] = r["domain"]
            out.append(e)
        return out

    def employer_titles(self, company):
        """Job titles stored for one employer name (discover.py checks a board against them)."""
        return [r[0] for r in self.con.execute("SELECT DISTINCT title FROM jobs WHERE company=?", (company,))]

    def discovery_candidates(self, recheck_before):
        """Employer names of stored jobs whose board was not looked up yet (or not found before recheck_before),
        the most promising first: AI-rated software QA without German, then English OK by the rules, then most jobs.
        Jobs from company feeds are left out (their board is known)."""
        done = {r[0]: (r[1], r[2] or "") for r in self.con.execute(
            "SELECT company_key, status, checked_at FROM company_feeds")}
        rows = self.con.execute(
            "SELECT company, SUM(ai_qa='yes' AND COALESCE(ai_german,'')<>'required') good, "
            "SUM(english_ok=1) en, COUNT(*) n FROM jobs WHERE COALESCE(company,'')<>'' AND source NOT LIKE '%:%' "
            "GROUP BY company ORDER BY good DESC, en DESC, n DESC, company")
        out, seen = [], set()
        for r in rows:
            key = norm_company(r["company"])
            if not key or key in seen:
                continue
            seen.add(key)
            status, at = done.get(key, (None, ""))
            if status and not (status == "none" and at < recheck_before):
                continue
            out.append(r["company"])
        return out

    def clear_ai(self, row_id):
        """Forget the AI rank of one job so the next ranking pass rates it again."""
        self.con.execute("UPDATE jobs SET ai_qa=NULL, ai_german=NULL, ai_fit=NULL, ai_reason=NULL, ai_at=NULL "
                         "WHERE id=?", (row_id,))

    def update_details(self, row_id, description, apply_url, company):
        self.con.execute("UPDATE jobs SET description=?, apply_url=COALESCE(NULLIF(apply_url,''), ?), "
                         "company=COALESCE(NULLIF(company,''), ?) WHERE id=?",
                         (description, apply_url, company, row_id))

    def close_job(self, row_id):
        self.con.execute("UPDATE jobs SET closed=1 WHERE id=?", (row_id,))

    def set_notes(self, job_id, notes):
        return self.con.execute("UPDATE jobs SET notes=? WHERE id=?", (notes, job_id)).rowcount

    def add_run(self, started, finished, sources, dry_run, fetched, new, errors, size="auto"):
        self.con.execute("INSERT INTO runs(started, finished, sources, dry_run, fetched, new, errors, size) "
                         "VALUES(?,?,?,?,?,?,?,?)", (started, finished, sources, int(dry_run), fetched, new,
                                                     redact(errors), size))

    def last_search(self):
        """When the newest search finished, in the cloud or on this PC (None = never; a dry run saves nothing)."""
        return self.con.execute("SELECT MAX(COALESCE(finished, started)) FROM runs WHERE COALESCE(dry_run, 0)=0").fetchone()[0]

    def runs(self, n=20):
        return self.con.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (n,)).fetchall()

    def set_status(self, job_id, status):
        """Set a job's status; the first time it reaches applied / interview / offer, applied_at is stamped. Back to
        new / interested = not applied after all: applied_at is cleared."""
        cur = self.con.execute(
            "UPDATE jobs SET status=?, applied_at=CASE WHEN ? THEN COALESCE(applied_at, ?) WHEN ? THEN NULL "
            "ELSE applied_at END WHERE id=?",
            (status, status in SENT, datetime.now(timezone.utc).isoformat(timespec="seconds"),
             status in ("new", "interested"), job_id))
        return cur.rowcount

    def mark_applied(self, job_id, when, note=""):
        """The application was sent at `when`: status applied (an interview or offer stays), a day known before stays,
        the note is added once."""
        row = self.con.execute("SELECT notes FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return 0
        notes = (row["notes"] or "").strip()
        if note and note not in notes:
            notes = f"{notes}\n{note}".strip()
        return self.con.execute(
            f"UPDATE jobs SET status=CASE WHEN status IN {SENT} THEN status ELSE 'applied' END, "
            "applied_at=COALESCE(NULLIF(applied_at, ''), ?), notes=? WHERE id=?", (when, notes, job_id)).rowcount

    def set_applied_at(self, job_id, day):
        """The day the user says they applied (YYYY-MM-DD or a time; "" = they do not know)."""
        return self.con.execute("UPDATE jobs SET applied_at=? WHERE id=?", (day, job_id)).rowcount

    def statuses(self, ids):
        """[{id, status, applied_at}] of these jobs: what restore_status needs to undo a change."""
        return [dict(r) for r in self.con.execute(
            f"SELECT id, status, applied_at FROM jobs WHERE id IN ({', '.join('?' * len(ids))})", ids)]

    def restore_status(self, before):
        """Undo a change of a job: `before` = an entry of statuses() from before it, plus what else the change did:
        `note` (the line mark_applied added to the notes), `task` (set_task_done), `manual` (set_date)."""
        self.con.execute("UPDATE mail_events SET task_done=0 WHERE message_id=?", (before.get("task"),))
        self.con.execute("DELETE FROM mail_events WHERE message_id=? AND kind='manual'", (before.get("manual"),))
        if before.get("note"):
            self.con.execute("UPDATE jobs SET notes=TRIM(REPLACE(notes, ?, ''), char(10)) WHERE id=?",
                             (before["note"], int(before["id"])))
        return self.con.execute("UPDATE jobs SET status=?, applied_at=? WHERE id=?",
                                (before["status"], before.get("applied_at"), int(before["id"]))).rowcount

    # ---- application emails (jobhunter/mailwatch.py) ------------------------
    def save_mail_event(self, row):
        """Store one email (dict with MAIL_COLUMNS). False when this message id is stored already."""
        return self.con.execute(
            f"INSERT OR IGNORE INTO mail_events({', '.join(MAIL_COLUMNS)}) VALUES({', '.join('?' * len(MAIL_COLUMNS))})",
            [row.get(c, "") for c in MAIL_COLUMNS]).rowcount == 1

    def set_task_done(self, message_id):
        """The user did what this email asks for."""
        return self.con.execute("UPDATE mail_events SET task_done=1 WHERE message_id=?", (message_id,)).rowcount

    def set_date(self, job_id, at, link, ts):
        """The interview date the user set for a job ("" = there is none): a row of kind "manual" next to the emails,
        newer than all of them, so it takes the place of the date they gave. Returns its message id."""
        message_id = f"manual:{uuid.uuid4().hex}"
        self.save_mail_event({"message_id": message_id, "job_id": job_id, "received": ts, "kind": "manual",
                              "subject": "You set the date" if at else "You removed the date", "event_at": at,
                              "link": link, "ends": "date", "checked_at": ts})
        return message_id

    def add_email_job(self, company, title, url, message_id, ts):
        """The job an email is about when HIRETRON does not know it from the email alone: the stored job with this
        company and title (content key, then core.same_job), else a new job from the email (source "email",
        link = the email in Outlook). Returns its id."""
        from .core import Job, content_key
        job = Job(source="email", title=title, company=company, url=url)
        return self._upsert(job, f"mail:{message_id}", content_key(company, title), ts, True)[1]

    def pipeline_rows(self):
        """Jobs on the Pipeline page: sent applications, and archived ones that were sent (applied_at) or have
        application emails. Jobs archived as "Not a fit" stay out. Newest application first, unknown days last."""
        return self.con.execute(
            f"SELECT * FROM jobs WHERE status IN {SENT} OR (status='rejected' AND (applied_at IS NOT NULL OR id IN "
            "(SELECT job_id FROM mail_events WHERE kind<>'not_application'))) "
            "ORDER BY COALESCE(applied_at, '') DESC, id DESC").fetchall()

    def unmatched_mail(self):
        """Replies to applications that no job could be found for (job_id 0), newest first."""
        return [dict(r) for r in self.con.execute(
            "SELECT * FROM mail_events WHERE job_id=0 AND kind NOT IN ('not_application', 'my_reply') "
            "ORDER BY received DESC")]

    def mail_events_by_job(self):
        """{job id: [email dicts, newest first]} for the emails about an application."""
        out = {}
        for r in self.con.execute("SELECT * FROM mail_events WHERE job_id>0 AND kind<>'not_application' "
                                  "ORDER BY received DESC"):
            out.setdefault(r["job_id"], []).append(dict(r))
        return out

    def commit(self):
        self.con.commit()

    # ---- cloud sync ----------------------------------------------------
    def snapshot(self, path, max_bytes=SNAPSHOT_MAX_BYTES):
        """Write a gzip copy of this database (consistent even in WAL mode): the cloud run's data-branch file. Returns
        its size in bytes. Filtered-out jobs older than 7 days stay out; when the file is still over max_bytes, the
        oldest ones go until it fits (GitHub refuses files over 100 MB, and then the whole run is lost)."""
        self.commit()
        fd, tmp = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            out = sqlite3.connect(tmp)
            self.con.backup(out)
            for run_id, errors in out.execute("SELECT id, errors FROM runs WHERE COALESCE(errors, '') <> ''").fetchall():
                if redact(errors) != errors:  # the snapshot is public: no API key, not even part of one
                    out.execute("UPDATE runs SET errors=? WHERE id=?", (redact(errors), run_id))
            for table in ("jobs", "relevance_rejects"):  # job links carrying tracking (Adzuna: your app ID)
                for rowid, url, apply_url in out.execute(
                        f"SELECT rowid, url, apply_url FROM {table} WHERE url LIKE '%utm%' OR apply_url LIKE '%utm%'"
                        ).fetchall():
                    out.execute(f"UPDATE {table} SET url=?, apply_url=? WHERE rowid=?",
                                (strip_tracking(url), strip_tracking(apply_url), rowid))
            out.execute("DELETE FROM relevance_rejects WHERE rejected_at < ?", (_filter_review_cutoff(),))
            out.commit()
            out.execute("PRAGMA journal_mode=DELETE")  # one self-contained file, no -wal next to it
            while True:
                out.execute("VACUUM")  # deleted rows would stay in unused pages and still be packed
                with open(tmp, "rb") as src, gzip.open(path, "wb", compresslevel=9) as dst:
                    shutil.copyfileobj(src, dst)
                size = os.path.getsize(path)
                left = out.execute("SELECT COUNT(*) FROM relevance_rejects").fetchone()[0]
                if size <= max_bytes or not left:
                    break
                drop = (left + 1) // 2
                log.warning("snapshot is %.1f MB, limit %.0f MB: leaving out the %d oldest filtered-out jobs",
                            size / 1048576, max_bytes / 1048576, drop)
                out.execute("DELETE FROM relevance_rejects WHERE rowid IN "
                            "(SELECT rowid FROM relevance_rejects ORDER BY rejected_at LIMIT ?)", (drop,))
                out.commit()
            out.close()
            return size
        finally:
            os.remove(tmp)

    def merge_from(self, path, by_content=True):
        """Merge a database fetched elsewhere (the cloud run) into this one. New jobs are added; a job already here
        takes the newer fetch data, but its status and notes stay as they are. Filter Review rows,
        rejected URLs, run history and fetch times are merged too. Safe to repeat. Returns counts."""
        other = sqlite3.connect(path)
        other.row_factory = sqlite3.Row
        try:
            return self._merge(other, by_content)
        finally:
            other.close()

    def _merge(self, other, by_content):
        cols = lambda con, table: [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
        out = dict(new=0, updated=0, runs=0)
        id_map = {}  # their job id -> our job id
        local_cols = set(cols(self.con, "jobs"))
        for r in map(dict, other.execute("SELECT * FROM jobs ORDER BY id")):
            r["url_key"] = ad_key(r["url_key"])  # a file saved before keys were one per ad
            find = "SELECT id, last_seen, sources, description FROM jobs WHERE "
            mine = self.con.execute(find + "url_key=?", (r["url_key"],)).fetchone()
            if not mine:
                al = self.con.execute("SELECT job_id FROM aliases WHERE url_key=?", (r["url_key"],)).fetchone()
                mine = al and self.con.execute(find + "id=?", (al["job_id"],)).fetchone()
            fuzzy = False  # the same job under another portal's employer spelling (core.same_job)
            if not mine and by_content:
                mine = r.get("content_key") and self.con.execute(find + "content_key=? LIMIT 1",
                                                                 (r["content_key"],)).fetchone()
                if not mine:
                    mine = self._find_same_job(r)
                    fuzzy = bool(mine)
                if mine:  # the same job from another URL: remember that URL for this job
                    self.con.execute("INSERT OR IGNORE INTO aliases(url_key, job_id) VALUES(?,?)",
                                     (r["url_key"], mine["id"]))
            if not mine:
                keep = [c for c in r if c != "id" and c in local_cols]
                cur = self.con.execute(f"INSERT INTO jobs({', '.join(keep)}) VALUES({', '.join('?' * len(keep))})",
                                       [r[c] for c in keep])
                self.con.execute("UPDATE jobs SET title_key=? WHERE id=?", (norm_title(r.get("title")), cur.lastrowid))
                id_map[r["id"]] = cur.lastrowid
                out["new"] += 1
                continue
            id_map[r["id"]] = mine["id"]
            sets = {"sources": ",".join(sorted({s for s in f"{mine['sources'] or ''},{r.get('sources') or ''}"
                                                .split(",") if s}))}
            if fuzzy:  # this job keeps its own text; the other portal's copy only adds its source
                if (r.get("last_seen") or "") > (mine["last_seen"] or ""):
                    sets["last_seen"] = r["last_seen"]
            elif (r.get("last_seen") or "") > (mine["last_seen"] or ""):
                sets.update({c: r[c] for c in FETCH_COLUMNS if c in r and c in local_cols})
                if "title" in sets:
                    sets["title_key"] = norm_title(sets["title"])
                sets.update(last_seen=r["last_seen"], closed=r.get("closed", 0))
                if not sets.get("description"):
                    sets["description"] = mine["description"]  # never trade a description for an empty one
                out["updated"] += 1
            self.con.execute(f"UPDATE jobs SET {', '.join(f'{c}=?' for c in sets)} WHERE id=?",
                             [*sets.values(), mine["id"]])
        for a in other.execute("SELECT url_key, job_id FROM aliases"):
            if a["job_id"] in id_map:
                self.con.execute("INSERT OR IGNORE INTO aliases(url_key, job_id) VALUES(?,?)",
                                 (ad_key(a["url_key"]), id_map[a["job_id"]]))
        self.con.executemany("INSERT OR IGNORE INTO rejected(url_key) VALUES(?)",
                             ((ad_key(r[0]),) for r in other.execute("SELECT url_key FROM rejected")))
        rr = [c for c in cols(other, "relevance_rejects") if c in set(cols(self.con, "relevance_rejects"))]
        self.con.executemany(  # oldest first: of several copies of one ad the newest stays
            f"INSERT OR REPLACE INTO relevance_rejects({', '.join(rr)}) VALUES({', '.join('?' * len(rr))})",
            (tuple(ad_key(r[c]) if c == "url_key" else r[c] for c in rr) for r in other.execute(
                f"SELECT {', '.join(rr)} FROM relevance_rejects WHERE rejected_at >= ? ORDER BY rejected_at",
                (_filter_review_cutoff(),))))
        self.purge_filter_rejects()
        run_cols = [c for c in cols(other, "runs") if c != "id" and c in set(cols(self.con, "runs"))]
        for r in other.execute(f"SELECT {', '.join(run_cols)} FROM runs ORDER BY id"):
            if not self.con.execute("SELECT 1 FROM runs WHERE started=?", (r["started"],)).fetchone():
                self.con.execute(f"INSERT INTO runs({', '.join(run_cols)}) VALUES({', '.join('?' * len(run_cols))})",
                                 tuple(r))
                out["runs"] += 1
        has_feeds = other.execute("SELECT 1 FROM sqlite_master WHERE name='company_feeds'").fetchone()
        for r in (other.execute("SELECT * FROM company_feeds") if has_feeds else []):  # the cloud looks boards up
            mine = self.con.execute("SELECT checked_at FROM company_feeds WHERE company_key=?",
                                    (r["company_key"],)).fetchone()
            if not mine or (r["checked_at"] or "") > (mine["checked_at"] or ""):
                self.con.execute(f"INSERT OR REPLACE INTO company_feeds({', '.join(r.keys())}) "
                                 f"VALUES({', '.join('?' * len(r.keys()))})", tuple(r))
        saved = other.execute("SELECT MAX(COALESCE(finished, started)) FROM runs").fetchone()[0]
        if saved and saved > (self.meta_get(CLOUD_SAVED) or ""):
            self.meta_set(CLOUD_SAVED, saved)
        theirs = {r["key"]: r["value"] for r in other.execute("SELECT key, value FROM meta")}
        for key, value in theirs.items():
            if key == "last_run_ts" or key.startswith("last_fetch:"):
                if (value or "") > (self.meta_get(key) or ""):
                    self.meta_set(key, value)
                    count_key = key.replace("last_fetch:", "last_count:")
                    if count_key in theirs:
                        self.meta_set(count_key, theirs[count_key])
        if by_content:
            out["merged"] = self.merge_duplicates()
        self.commit()
        return out

    # ---- one job on several portals ------------------------------------------
    def _applications(self):
        """Ids of the jobs with an application folder (data/applications/index.json next to this database);
        None when the index cannot be read right now."""
        if self.path == ":memory:":
            return set()
        path = Path(self.path).resolve().parent / "applications" / "index.json"
        try:
            return {int(k) for k in json.loads(path.read_text(encoding="utf-8"))} if path.is_file() else set()
        except (OSError, ValueError):
            return None

    def merge_duplicates(self):
        """Merge stored jobs that are one job reaching us from several portals under different employer spellings
        (core.same_job). The job kept is the one with an application, else the furthest along (status), else the
        one with notes, else the older one; it takes the others' sources, notes, URLs (aliases, so they are not
        fetched again) and the longest description. Two jobs that both have an application are left alone.
        Returns how many jobs were merged away."""
        apps = self._applications()
        if apps is None:  # index.json being replaced: do it next time rather than risk an application's job
            return 0
        merged = 0
        keys = [r[0] for r in self.con.execute(
            "SELECT title_key FROM jobs WHERE COALESCE(title_key, '') <> '' GROUP BY title_key HAVING COUNT(*) > 1")]
        for key in keys:
            rows = [dict(r) for r in self.con.execute("SELECT * FROM jobs WHERE title_key=? ORDER BY id", (key,))]
            group = list(range(len(rows)))  # union-find: group[i] -> a job in the same group

            def root(i):
                while group[i] != i:
                    i = group[i]
                return i
            for i in range(len(rows)):
                for j in range(i + 1, len(rows)):
                    if root(i) != root(j) and same_job(rows[i], rows[j]):
                        group[root(j)] = root(i)
            clusters = {}
            for i, row in enumerate(rows):
                clusters.setdefault(root(i), []).append(row)
            for members in clusters.values():
                if len(members) < 2:
                    continue
                keep = min(members, key=lambda r: (r["id"] not in apps, -STATUS_RANK.get(r["status"], 0),
                                                   not r["notes"], not r["ai_at"], r["id"]))
                for dup in members:
                    if dup is not keep and not (dup["id"] in apps and keep["id"] in apps):
                        self._absorb(keep, dup)
                        merged += 1
        if merged:
            self.commit()
        return merged

    def _absorb(self, keep, dup):
        """Fold the duplicate job `dup` into `keep` (both full rows as dicts) and delete it."""
        status = max(keep["status"], dup["status"], key=lambda s: STATUS_RANK.get(s, 0))
        sets = {
            "sources": ",".join(sorted({s for s in f"{keep['sources'] or ''},{dup['sources'] or ''}".split(",") if s})),
            "status": status,
            "notes": "\n".join(dict.fromkeys(n for n in (keep["notes"], dup["notes"]) if n)),
            "first_seen": min(t for t in (keep["first_seen"], dup["first_seen"], "9") if t),
            "last_seen": max(keep["last_seen"] or "", dup["last_seen"] or ""),
            "closed": min(keep["closed"] or 0, dup["closed"] or 0),
            "description": max(keep["description"] or "", dup["description"] or "", key=len),
            "apply_url": keep["apply_url"] or dup["apply_url"],
            "applicants": keep["applicants"] or dup["applicants"],
            "posted": keep["posted"] or dup["posted"],
            "top_company": max(keep["top_company"] or 0, dup["top_company"] or 0),
            "applied_at": min((t for t in (keep.get("applied_at"), dup.get("applied_at")) if t),
                              default="" if "" in (keep.get("applied_at"), dup.get("applied_at")) else None),
        }
        if not keep["ai_at"] and dup["ai_at"]:
            sets.update({c: dup[c] for c in AI_COLUMNS})
        self.con.execute(f"UPDATE jobs SET {', '.join(f'{c}=?' for c in sets)} WHERE id=?",
                         [*sets.values(), keep["id"]])
        self.con.execute("UPDATE aliases SET job_id=? WHERE job_id=?", (keep["id"], dup["id"]))
        self.con.execute("UPDATE mail_events SET job_id=? WHERE job_id=?", (keep["id"], dup["id"]))
        self.con.execute("INSERT OR IGNORE INTO aliases(url_key, job_id) VALUES(?,?)", (dup["url_key"], keep["id"]))
        self.con.execute("DELETE FROM jobs WHERE id=?", (dup["id"],))
        keep.update(sets)

    def clear(self):
        """Remove all stored jobs, aliases, rejects, run history, application emails and fetch metadata."""
        tables = ("jobs", "aliases", "rejected", "relevance_rejects", "runs", "meta", "mail_events")
        counts = {
            table: self.con.execute(f"SELECT COUNT(*) c FROM {table}").fetchone()["c"]
            for table in tables
        }
        for table in tables:
            self.con.execute(f"DELETE FROM {table}")
        if self.con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sqlite_sequence'"
        ).fetchone():
            self.con.execute("DELETE FROM sqlite_sequence WHERE name IN ('jobs', 'runs')")
        return counts

    # ---- reads ---------------------------------------------------------
    def meta_get(self, key, default=None):
        r = self.con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default

    def meta_set(self, key, value):
        self.con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?,?)", (key, str(value)))

    def new_since(self, ts, min_score=0, limit=50):
        return self.con.execute(
            "SELECT * FROM jobs WHERE first_seen>=? AND score>=? AND closed=0 AND " + MAIN_LIST + " "
            "ORDER BY COALESCE(NULLIF(posted,''), first_seen) DESC, score DESC LIMIT ?",
            (ts, min_score, limit)).fetchall()

    def top(self, n=30, status="new", min_score=0):
        q = "SELECT * FROM jobs WHERE closed=0 AND score>=?"
        args = [min_score]
        if status and status != "any":
            q += " AND status=?"
            args.append(status)
        q += " ORDER BY COALESCE(NULLIF(posted,''), first_seen) DESC, score DESC LIMIT ?"
        args.append(n)
        return self.con.execute(q, args).fetchall()

    def all_rows(self):
        return self.con.execute("SELECT * FROM jobs").fetchall()

    def count(self):
        return self.con.execute("SELECT COUNT(*) c FROM jobs").fetchone()["c"]

    def export_csv(self, path):
        rows = self.con.execute(
            "SELECT * FROM jobs "
            "ORDER BY COALESCE(NULLIF(posted,''), first_seen) DESC, score DESC"
        ).fetchall()
        if not rows:
            return 0
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            cols = [c for c in rows[0].keys() if c != "description"]
            w.writerow(cols)
            for r in rows:
                w.writerow([r[c] for c in cols])
        return len(rows)
