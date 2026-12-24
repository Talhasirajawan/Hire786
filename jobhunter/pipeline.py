"""A fetch run: every enabled source -> filters -> enrich/score -> dedupe -> SQLite.
Also: backfill of missing Bundesagentur descriptions and re-scoring of stored jobs after a config change."""
import gzip
import hashlib
import json
import logging
import math
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from .core import Job, content_key, effective_posted, norm_url, now_iso, parse_posted, redact
from .scoring import all_keywords, enrich, geo_ok, relevance_keywords, software_qa_title, software_qa_verdict
from .sources import SOURCES

log = logging.getLogger("jobhunter")


class Cancelled(Exception):
    pass


def _blank():
    return dict(fetched=0, new=0, seen=0, dup=0, filtered=0, capped=0, error="")


# --------------------------------------------------------------------------- run size (time window)
SIZES = {"6h": timedelta(hours=6), "1d": timedelta(days=1), "3d": timedelta(days=3), "7d": timedelta(days=7),
         "15d": timedelta(days=15)}
MAX_WINDOW = timedelta(days=15)   # no run ever looks further back
OVERLAP = timedelta(days=1)       # Auto re-reads one day: sites list some jobs late, duplicates are caught anyway
COMMIT_EVERY = 25                 # jobs saved per transaction while a source is running


def window_since(size, last_fetch, now):
    """Start of the window one source covers. size 'auto' = since that source's last fetch (minus the overlap);
    any other size = that long before now. Never more than 15 days."""
    if size in SIZES:
        return now - SIZES[size]
    if size != "auto":
        raise ValueError(f"unknown run size {size!r} (use auto, {', '.join(SIZES)})")
    since = parse_posted(last_fetch)
    if since is None:
        return now - MAX_WINDOW
    return max(since - OVERLAP, now - MAX_WINDOW)


def _posted_before(posted, since, first_seen=""):
    """True if the effective posted/first_seen date is before since."""
    p = effective_posted(posted, first_seen)
    if p is None:
        return False
    if posted and len(posted.strip()) == 10:
        return p.date() < since.date()
    return p < since


def exclusion(cfg):
    """-> f(title, company): True if a filters.exclude_title_regex / exclude_company_regex rule matches."""
    f = cfg.get("filters", {})
    rx = [re.compile("|".join(p), re.I) if p else None
          for p in (f.get("exclude_title_regex"), f.get("exclude_company_regex"))]
    return lambda title, company: bool((rx[0] and rx[0].search(title or "")) or (rx[1] and rx[1].search(company or "")))


DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
REST_LEEWAY = timedelta(minutes=10)  # cloud runs every 2 h start seconds-minutes apart: "2 h" must not mean 4 h


def rest_hours(c, now):
    """A source's rest period on `now`'s weekday (UTC): <day>_interval_hours (e.g. sun_interval_hours) when set,
    else min_interval_hours. Lets a source run less often on quiet days (weekends) and spend its quota on busy ones."""
    return c.get(f"{DAYS[now.weekday()]}_interval_hours") or c.get("min_interval_hours")


class Run:
    def __init__(self, cfg, db, http, force=False, size="auto"):
        if size != "auto" and size not in SIZES:
            raise ValueError(f"unknown run size {size!r} (use auto, {', '.join(SIZES)})")
        self.cfg, self.db, self.http, self.force, self.size = cfg, db, http, force, size
        self.ts = now_iso()
        self.now = datetime.fromisoformat(self.ts)
        self.excluded = exclusion(cfg)
        self.rel_kw = relevance_keywords(cfg)
        self.sizes = db.company_sizes()   # AI company sizes for the top-company check
        self.stats = {}
        self.cancelled = False   # set by the dashboard's Stop button
        self.current = ""        # source being fetched right now (dashboard progress)

    def ctx(self, name=None):
        """Helpers handed to a source. With a source name it also carries that source's window:
        ctx.since (datetime), ctx.window_days (whole days, >= 1) and ctx.cap_hit(search) for page-ceiling stops.
        ctx.overlap = how much of the window is the Auto re-read (OVERLAP) rather than time since the last fetch:
        sites with a precise time filter can search only the fresh part and so stay under their page ceiling."""
        c = SimpleNamespace(
            known=lambda url: self.db.known(norm_url(url)), keywords=all_keywords(self.cfg),
            relevant_title=software_qa_title,  # worth a description request (generic titles: yes, to decide)
            since=None, window_days=None, overlap=timedelta(0), cap_hit=lambda search: None,
            meta_get=self.db.meta_get, meta_set=self.db.meta_set,  # small state kept between runs (Adzuna key)
            company_feeds=self.db.feed_entries)  # boards discover.py found, polled next to companies/*.yaml
        if name and name != "ats" and not name.startswith("ats_"):  # company feeds always need their full list
            last = parse_posted(self.db.meta_get(f"last_fetch:{name}"))
            c.since = window_since(self.size, self.db.meta_get(f"last_fetch:{name}"), self.now)
            if self.size == "auto" and last and c.since == last - OVERLAP:
                c.overlap = OVERLAP
            c.window_days = max(1, math.ceil((self.now - c.since).total_seconds() / 86400))
            st, pages = self.stats.setdefault(name, _blank()), (self.cfg.get("sources", {}).get(name) or {}).get("pages", 20)

            def cap_hit(search):
                st["capped"] += 1
                log.warning("%s: stopped at %d pages for %s - some jobs may be missed", name, pages, search)
            c.cap_hit = cap_hit
        return c

    def _skip_recent(self, name, hours):
        """Auto runs leave a source alone during its rest period; a chosen size or --force fetches anyway."""
        if self.force or self.size != "auto" or not hours:
            return False
        # a failed attempt counts too: a source that is down or rate-limited is not retried every run
        last = max(self.db.meta_get(f"last_fetch:{name}") or "", self.db.meta_get(f"last_attempt:{name}") or "")
        last_dt = parse_posted(last)
        return bool(last_dt) and datetime.now(timezone.utc) - last_dt < timedelta(hours=hours) - REST_LEEWAY

    # ---- one job -------------------------------------------------------
    def process(self, job, st, geo=False, since=None):
        if self.cancelled:
            raise Cancelled()
        st["fetched"] += 1
        st[self._judge(job, geo, since)] += 1

    def _judge(self, job, geo, since=None):
        """-> 'filtered' or the DB result ('new' | 'seen' | 'dup')."""
        f = self.cfg.get("filters", {})
        job.first_seen = job.first_seen or self.ts
        ukey = norm_url(job.apply_url or job.url) or norm_url(job.url)
        audit_key = ukey or "no-url:" + hashlib.sha1(
            f"{job.source}|{job.title}|{job.company}|{job.posted}".encode()).hexdigest()
        enrich(job, self.cfg, self.sizes)

        def filter_out(reason):
            self.db.save_filter_reject(job, audit_key, self.ts, reason)
            return "filtered"

        def reject(reason):
            """filter_out + remember the URL so later runs skip its detail calls (unless the job is stored)."""
            if not self.db.known(ukey):
                self.db.reject(ukey)
                self.db.reject(norm_url(job.url))
            return filter_out(reason)

        if self._too_old(job, ukey, since):
            if self.db.known(ukey) or self.db.known(norm_url(job.url)):
                return "filtered"  # judged by an earlier run: it is a stored job, or Filter Review has the real reason
            return filter_out("Outside the selected run date window")
        if geo and not geo_ok(job.location, self.cfg):
            return filter_out("Location is outside the configured Germany/Europe coverage")
        if self.excluded(job.title, job.company):
            return filter_out("Title or company matches an exclusion rule")
        if job.agency and f.get("exclude_agencies", True):
            self.db.reject(norm_url(job.apply_url or job.url))
            self.db.reject(norm_url(job.url))
            return filter_out("Source marked this as an agency posting")
        if not ukey or not job.title:
            return filter_out("Missing job URL or title")
        is_qa, why = software_qa_verdict(job.title, job.description)  # software QA, not hardware / factory
        if not is_qa:
            return reject(why)
        if f.get("require_english") and job.english_ok is False:
            return reject("Filtered because English is required")
        if not f.get("allow_onsite", True) and job.remote == "onsite":
            return reject("On-site jobs are disabled")
        return self.db.upsert(job, ukey, content_key(job.company, job.title), self.ts,
                              by_content=self.cfg.get("dedupe_by_content", True), alt_key=norm_url(job.url))

    def _too_old(self, job, ukey, since):
        """Posted before this run's window. A job no run has seen yet (its URL is not in the database) still counts
        while it is younger than filters.max_age_days (0 = off): sites list some jobs late, and ads posted before the
        first fetch stay open for weeks."""
        first_seen = job.first_seen or self.ts
        if not since or not _posted_before(job.posted, since, first_seen):
            return False
        days = (self.cfg.get("filters") or {}).get("max_age_days") or 0
        if not days or self.db.known(ukey) or self.db.known(norm_url(job.url)):
            return True
        return _posted_before(job.posted, self.now - timedelta(days=days), first_seen)

    def _run_source(self, name, jobs, geo=False, since=None):
        st = self.stats.setdefault(name, _blank())
        try:
            for n, job in enumerate(jobs, 1):
                self.process(job, st, geo, since)
                if n % COMMIT_EVERY == 0:
                    self.db.commit()  # short write transactions: dashboard status/notes saves don't wait minutes
        except Cancelled:
            st["error"] = "stopped"
            raise
        except Exception as e:
            log.exception("source %s failed", name)
            st["error"] = redact(f"{type(e).__name__}: {e}")[:120]  # keys out first: a cut key escapes masking
        return st

    # ---- full run --------------------------------------------------------
    def run(self, only=None):
        scfg = self.cfg.get("sources", {})
        self.db.purge_filter_rejects()  # Filter Review keeps 7 days; committed with the first source
        try:
            for name, src in SOURCES.items():
                c = scfg.get(name, {})
                if not c.get("enabled") or (only and name not in only):
                    continue
                if self._skip_recent(name, rest_hours(c, self.now)):
                    log.info("%s: fetched recently, skipping (use --force)", name)
                    self.stats[name] = {**_blank(), "error": "skipped (recent)"}
                    continue
                self.current = name
                ctx = self.ctx(name)
                if ctx.since:
                    log.info("%s: fetching since %s (%s)", name, ctx.since.isoformat(timespec="minutes"), self.size)
                else:
                    log.info("%s: fetching full ATS company feed (%s)", name, self.size)
                st = self._run_source(name, src.fetch(self.cfg, self.http, ctx), geo=getattr(src, "geo_filter", False),
                                      since=ctx.since)
                if name.startswith("ats_") and st["fetched"] > 0 and not st["error"]:
                    # close vanished jobs only for companies whose feed loaded: a company that failed this time
                    # (timeout, 5xx) would otherwise lose all its open jobs until the next good fetch
                    for tag in getattr(src, "fetched_ok", ()):
                        self.db.close_missing(tag, self.ts)
                log.info("%s: %d fetched, %d new", name, st["fetched"], st["new"])
                self._health(name, st)
                if st["error"]:
                    self.db.meta_set(f"last_attempt:{name}", self.ts)  # its rest period applies to retries
                self.db.commit()
        except Cancelled:
            log.warning("run stopped by user")
        self.current = ""
        if self.cfg.get("dedupe_by_content", True):
            merged = self.db.merge_duplicates()  # one job stored from two portals (before the check knew it)
            if merged:
                log.info("%d duplicate jobs merged", merged)
        self.db.commit()
        return self.stats

    def _health(self, name, st):
        """Remember when/how much a source returned; warn when it suddenly returns nothing."""
        if st["error"]:
            return
        prev = int(self.db.meta_get(f"last_count:{name}", 0) or 0)
        self.db.meta_set(f"last_fetch:{name}", self.ts)
        self.db.meta_set(f"last_count:{name}", st["fetched"])
        if st["fetched"] == 0 and prev > 0:
            log.warning("HEALTH: %s returned 0 jobs but returned %d last time - API may have changed", name, prev)
            st["error"] = "returned 0 (was %d) - check API" % prev

    # ---- Bundesagentur descriptions ------------------------------------
    def backfill_details(self, limit=200):
        """Fetch descriptions for Bundesagentur jobs stored without one (detail cap hit or call failed),
        re-score them, and close the ones that turn out to be staffing-agency postings."""
        ba = SOURCES["bundesagentur"]
        rows = self.db.con.execute(
            "SELECT * FROM jobs WHERE source='bundesagentur' AND closed=0 AND COALESCE(description,'')='' "
            "ORDER BY score DESC LIMIT ?", (limit,)).fetchall()
        out, fails = dict(checked=0, filled=0, agency_closed=0), 0
        self.current = "backfill"
        log.info("backfill: %d jobs without description", len(rows))
        for r in rows:
            if self.cancelled:
                break
            job = Job.from_row(r)
            out["checked"] += 1
            if not ba.details(job, (r["url"] or "").rstrip("/").split("/")[-1], self.http):
                fails += 1
                if fails >= 5:
                    log.warning("backfill: 5 failures in a row, Bundesagentur looks unreachable - stopping")
                    break
                continue
            fails = 0
            if job.agency and self.cfg.get("filters", {}).get("exclude_agencies", True):
                self.db.close_job(r["id"])
                self.db.reject(r["url_key"])
                out["agency_closed"] += 1
                continue
            if job.description:
                enrich(job, self.cfg, self.sizes)
                self.db.update_details(r["id"], job.description, job.apply_url, job.company)
                self.db.update_enrichment(r["id"], job)
                out["filled"] += 1
            if out["checked"] % 20 == 0:
                self.db.commit()
                log.info("backfill: %d/%d", out["checked"], len(rows))
        self.db.commit()
        self.current = ""
        log.info("backfill done: %s", out)
        return out

    # ---- after the run ---------------------------------------------------
    def record(self, only=None):
        """Remember this run: run history (dashboard Runs page) and the "new in last run" filter.
        Used by the dashboard and by `main.py run`, so cloud runs show up locally after a sync."""
        errors = "; ".join(f"{k}: {v['error']}" for k, v in self.stats.items()
                           if v.get("error") and not v["error"].startswith("skipped"))
        self.db.meta_set("last_run_ts", self.ts)
        self.db.add_run(self.ts, now_iso(), ",".join(sorted(only)) if only else "all", False,
                        sum(s.get("fetched", 0) for s in self.stats.values()),
                        sum(s.get("new", 0) for s in self.stats.values()), errors[:500], self.size)
        self.db.commit()


# --------------------------------------------------------------------------- cloud sync
SYNC_ETAG = "sync_etag"  # meta key: the version (HTTP ETag) of the cloud snapshot merged last


def sync_from(source, db, http, by_content=True):
    """Merge the cloud run's database snapshot (jobs.db.gz on the repo's data branch: a URL or a local path)
    into db. Your statuses and notes are kept (see DB.merge_from). Returns the merge counts; a URL whose snapshot
    has not changed since the last merge is not downloaded again (ETag): {"unchanged": True, "new": 0, ...}."""
    etag = None
    if source.startswith(("http://", "https://")):
        known = db.meta_get(SYNC_ETAG)
        r = http.get(source, **({"headers": {"If-None-Match": known}} if known else {}))
        if r.status_code == 304:
            return {"new": 0, "updated": 0, "runs": 0, "unchanged": True}
        r.raise_for_status()
        data, etag = r.content, r.headers.get("ETag")
    else:
        data = Path(source).read_bytes()
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        Path(tmp).write_bytes(gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data)
        counts = db.merge_from(tmp, by_content)
    finally:
        os.remove(tmp)
    db.compact()
    if etag:  # only after a merge that worked
        db.meta_set(SYNC_ETAG, etag)
        db.commit()
    return counts


# --------------------------------------------------------------------------- re-scoring
WORKING_STUDENTS_RERANKED = "working_students_reranked"  # meta key: old Werkstudent AI verdicts cleared once


def rescore_all(db, cfg):
    """Re-run enrichment + scoring on every stored job with the current config; jobs matching exclusion rules
    or no longer judged software QA are closed, except jobs you have acted on (a status other than "new" or
    notes): those are never hidden automatically. Returns the number of jobs."""
    excluded = exclusion(cfg)
    rerank_students = not db.meta_get(WORKING_STUDENTS_RERANKED)
    sizes = db.company_sizes()
    n = 0
    for r in db.all_rows():
        yours = r["status"] != "new" or bool(r["notes"])
        not_qa = not software_qa_verdict(r["title"], r["description"])[0]
        if not r["closed"] and not yours and (excluded(r["title"], r["company"]) or not_qa):
            db.close_job(r["id"])
        job = enrich(Job.from_row(r), cfg, sizes)
        db.update_enrichment(r["id"], job)
        if rerank_students and job.seniority == "working_student" and r["ai_qa"] == "no":
            db.clear_ai(r["id"])  # ranked "no" by the old prompt (Werkstudent = no): rank once more
        n += 1
    db.meta_set(WORKING_STUDENTS_RERANKED, "1")
    db.meta_set("scored_with", cfg_fingerprint(cfg))
    db.commit()
    return n


def cfg_fingerprint(cfg):
    """Hash of the settings that affect scoring, to notice when stored scores are stale."""
    keys = ("roles", "relevance", "skills", "filters", "scoring", "language")
    return hashlib.sha1(json.dumps({k: cfg.get(k) for k in keys}, sort_keys=True, default=str).encode()).hexdigest()[:16]
