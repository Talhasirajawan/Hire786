#!/usr/bin/env python3
"""job-hunter CLI.  python main.py run --dry-run   |   python main.py -h"""
import argparse
import contextlib
import json
import logging
import logging.handlers
import os
import socket
import sys
import traceback
from datetime import datetime
from pathlib import Path

import yaml
from dotenv import load_dotenv

from jobhunter.core import Http
from jobhunter.db import DB
from jobhunter.pipeline import SIZES, Run, rescore_all, sync_from
from jobhunter.sources import SOURCES, ats


def print_rows(rows):
    for r in rows:
        eng = {1: "EN", 0: "DE", None: "?"}[r["english_ok"]]
        print(f"#{r['id']:<5} [{r['score']:>5.1f}] {r['title'][:55]:<55} {r['company'][:22]:<22} "
              f"{r['remote']:<7} {eng:<2} {r['status']}\n        {r['apply_url'] or r['url']}")


def cmd_run(a, cfg):
    db = DB(cfg["db_path"], dry_run=a.dry_run)
    run = Run(cfg, db, Http(cfg), force=a.force, size=a.size)
    stats = run.run(set(a.only.split(",")) if a.only else None)
    print(f"\n{'source':<16}{'fetched':>8}{'new':>6}{'seen':>6}{'dup':>6}{'filtered':>9}{'capped':>8}  error")
    for name, s in stats.items():
        print(f"{name:<16}{s['fetched']:>8}{s['new']:>6}{s['seen']:>6}{s['dup']:>6}{s['filtered']:>9}{s.get('capped', 0):>8}  {s['error']}")
    if a.dry_run:
        print("\nDRY RUN - nothing was saved. Top results:\n")
        return print_rows(db.new_since(run.ts, 0, 20))
    run.record(set(a.only.split(",")) if a.only else None)  # run history + "new in last run", also for cloud runs


def cmd_inspect(a, cfg):
    if a.source not in SOURCES:
        sys.exit(f"unknown source; choose from {', '.join(SOURCES)}")
    print(json.dumps(SOURCES[a.source].raw_sample(cfg, Http(cfg), a.query), indent=2, ensure_ascii=False)[:6000])


def cmd_check_slugs(a, cfg):
    for r in ats.check_slugs(cfg, Http(cfg)):
        tag = f"{r['ats']}:{r['slug']:<24}"
        print(f"OK    {tag} {r['jobs']:>4} jobs" if r["ok"] else f"FAIL  {tag} {r['error'][:90]}")


def cmd_top(a, cfg):
    print_rows(DB(cfg["db_path"]).top(a.n, a.status, a.min_score))


def cmd_export(a, cfg):
    print(f"exported {DB(cfg['db_path']).export_csv(a.csv)} jobs")


def cmd_status(a, cfg):
    db = DB(cfg["db_path"])
    print("updated" if db.set_status(a.id, a.value) else "no such id")
    db.commit()


def cmd_rescore(a, cfg):
    print(f"rescored {rescore_all(DB(cfg['db_path']), cfg)} jobs")


def cmd_backfill(a, cfg):
    print(Run(cfg, DB(cfg["db_path"]), Http(cfg)).backfill_details(a.limit))


def cmd_clear(a, cfg):
    if not a.yes:
        reply = input(f"Clear all entries from '{cfg['db_path']}'? [y/N] ").strip().lower()
        if reply not in ("y", "yes"):
            print("cancelled")
            return
    db = DB(cfg["db_path"])
    counts = db.clear()
    db.commit()
    print(
        f"cleared {counts['jobs']} jobs, {counts['relevance_rejects']} filter rejects, "
        f"{counts['runs']} runs (database is now clean)"
    )


def cmd_sync(a, cfg):
    """Merge the jobs the cloud run fetched (GitHub Actions, data branch) into the local database.
    Never fails hard: Play.bat runs it before `serve`, and the dashboard must open when offline too."""
    source = a.source or (cfg.get("sync") or {}).get("url")
    if not source:
        return print("sync: off (set sync.url in config.yaml)")
    try:
        n = sync_from(source, DB(cfg["db_path"]), Http(cfg), by_content=cfg.get("dedupe_by_content", True))
    except Exception as e:
        return print(f"sync: skipped, could not load {source} ({type(e).__name__}: {e})")
    if n.get("unchanged"):
        return print("sync: no new cloud run since the last sync")
    print(f"sync: {n['new']} new jobs, {n['updated']} updated, {n['runs']} cloud runs")
    if n["new"] or n["updated"]:  # the cloud has no AI company sizes: score merged jobs with the local ones
        print(f"rescored {rescore_all(DB(cfg['db_path']), cfg)} jobs")


def cmd_snapshot(a, cfg):
    """Write a gzip copy of the database: the cloud run stores it on the repo's data branch."""
    size = DB(cfg["db_path"]).snapshot(a.out)
    print(f"snapshot written to {a.out} ({size / 1048576:.1f} MB; GitHub's limit is 100 MB)")


PROJECT = Path(__file__).resolve().parent
PROFILE_DIR = PROJECT / "profile"  # the three application profile JSONs (git-ignored)


def _applier_paths(a, cfg):
    return Path(getattr(a, "profile_dir", None) or PROFILE_DIR), Path(cfg["db_path"]).resolve().parent


def _apply_fail(message):
    print(f"application failed: {message}")
    sys.exit(1)


def cmd_apply(a, cfg):
    """Tailored CV + cover letter for one job via Claude Code (`claude -p`) on this computer's Claude login."""
    from jobhunter.applier import run
    profile_dir, data_dir = _applier_paths(a, cfg)
    row = DB(cfg["db_path"]).con.execute(
        "SELECT id, title, company, location, description, language, url, apply_url, source FROM jobs WHERE id=?",
        (a.job_id,)).fetchone()
    if not row:
        _apply_fail(f"job {a.job_id} not found")
    job = dict(row)
    job["url"] = job.pop("apply_url") or job["url"]
    if getattr(a, "effort", None):  # for this job: every Claude call of the application
        cfg = {**cfg, "applier": {**(cfg.get("applier") or {}), "effort": a.effort}}
    if a.description_file:
        job["description"] = Path(a.description_file).read_text(encoding="utf-8")
    if getattr(a, "auto", False) or getattr(a, "resume", False):
        return _apply_auto(a, cfg, job, profile_dir, data_dir)
    try:
        folder = run.generate(job, cfg=cfg, profile_dir=profile_dir, data_dir=data_dir, model=a.model, lang=a.lang)
    except Exception as e:  # every failure becomes one line the dashboard can show
        _apply_fail(str(e) or type(e).__name__)
    print(f"application: {folder}")


def _apply_auto(a, cfg, job, profile_dir, data_dir):
    """The one-button flow: full ad, CV and cover letter, form or email filled, then wait for the user's Submit. The
    PID and ENDED lines are for the dashboard: it takes over a running application and shows how each one ended."""
    from jobhunter.applier import flow
    from jobhunter.applier.browser import HiretronBrowser
    from jobhunter.core import now_iso
    print(f"PID: {os.getpid()}", flush=True)

    def ended(how, message=""):
        print("ENDED: " + json.dumps({"how": how, "message": message, "at": now_iso()}, ensure_ascii=False), flush=True)
    db = DB(cfg["db_path"])
    browser = HiretronBrowser(cfg, data_dir, window=getattr(a, "window", 1))

    def save_description(text):
        db.con.execute("UPDATE jobs SET description=? WHERE id=?", (text, job["id"]))
        db.commit()

    try:
        if getattr(a, "resume", False):  # Resume: the page open in the HIRETRON window, with the CV already made
            report = flow.resume_flow(job, cfg=cfg, profile_dir=profile_dir, data_dir=data_dir, model=a.model,
                                      browser=browser, out=lambda line: print(line, flush=True))
        else:
            report = flow.run_flow(job, cfg=cfg, profile_dir=profile_dir, data_dir=data_dir, model=a.model,
                                   lang=a.lang, browser=browser, out=lambda line: print(line, flush=True),
                                   on_description=save_description)
    except Exception as e:  # every failure becomes one line the dashboard can show
        message = str(e) or type(e).__name__
        print(f"application failed: {message}")
        ended("error", message)
        sys.exit(1)
    if report.get("applied"):
        when = now_iso()
        db.mark_applied(job["id"], when, flow.applied_note(when, report["folder"]))
        db.commit()
    ended(report.get("ended") or ("sent" if report.get("applied") else "done"))


def cmd_apply_review(a, cfg):
    """Approve, edit or remove one line of a generated application (then run apply-rebuild)."""
    from jobhunter.applier import run
    try:
        run.decide(a.job_id, a.key, a.action, a.text, data_dir=_applier_paths(a, cfg)[1])
    except ValueError as e:
        _apply_fail(str(e))
    print(f"{a.key}: {a.action}")


def cmd_apply_rebuild(a, cfg):
    """Build the PDFs again from the reviewed lines, without calling Claude."""
    from jobhunter.applier import run
    profile_dir, data_dir = _applier_paths(a, cfg)
    try:
        r = run.rebuild(a.job_id, cfg=cfg, profile_dir=profile_dir, data_dir=data_dir)
    except Exception as e:
        _apply_fail(str(e) or type(e).__name__)
    print(f"rebuilt: CV {r['cv_pages']} page(s), cover letter {r['letter_pages']} page(s)"
          + (f", dropped {len(r['dropped'])} line(s) to fit" if r["dropped"] else ""))


def cmd_apply_fill(a, cfg):
    """Fill the application form open in the HIRETRON browser for one job (never submits)."""
    from jobhunter.applier import forms
    from jobhunter.applier.browser import BrowserError, HiretronBrowser
    profile_dir, data_dir = _applier_paths(a, cfg)
    row = DB(cfg["db_path"]).con.execute("SELECT id, title, company, description FROM jobs WHERE id=?",
                                         (a.job_id,)).fetchone()
    if not row:
        _apply_fail(f"job {a.job_id} not found")
    try:
        r = forms.fill_open_page(HiretronBrowser(cfg, data_dir), job=dict(row), cfg=cfg, profile_dir=profile_dir,
                                 data_dir=data_dir)
    except BrowserError as e:
        _apply_fail(str(e))
    print(r["message"])
    for f in r["filled"]:
        print(f"  filled: {f['label']} ({f['source']})")
    for f in r["left"]:
        print(f"  left for you: {f['label']} ({f['reason']})")


def cmd_rank(a, cfg):
    """AI ranking of open new jobs with Claude (your own login); see jobhunter/ranking.py."""
    from jobhunter import ranking
    if not ranking.settings(cfg)["enabled"]:
        return print("rank: off (set ranking.enabled in config.yaml)")
    if a.model:
        cfg = {**cfg, "ranking": {**(cfg.get("ranking") or {}), "model": a.model}}
    db = DB(cfg["db_path"])
    r = ranking.rank_pending(db, cfg, ranking.load_applicant(a.profile_dir or PROFILE_DIR), log=print, limit=a.limit,
                             everything=a.all)
    print(f"rank: {r['ranked']} ranked, {ranking.pending_count(db)} still unranked"
          + (f"; stopped: {r['error']}" if r["error"] else ""))
    if not r["error"]:
        c = ranking.rate_and_rescore(db, cfg, log=print)
        print(f"companies: {c['rated']} rated" + (f"; stopped: {c['error']}" if c["error"] else ""))


def cmd_mail(a, cfg):
    """Read the replies in your Outlook mailbox (claude.ai Microsoft 365 connector, read only) and move the Pipeline
    cards; see jobhunter/mailwatch.py."""
    from jobhunter import mailwatch
    if not mailwatch.settings(cfg)["enabled"]:
        return print("mail: off (set mail.enabled in config.yaml)")
    db = DB(cfg["db_path"])
    try:
        r = mailwatch.check(db, cfg, log=print)
    finally:
        db.con.close()
    print(f"mail: {r['emails']} new emails, {r['moved']} cards moved, {r['created']} new applications"
          + (f"; stopped: {r['error']}" if r["error"] else ""))


def cmd_discover(a, cfg):
    """Look up the career boards of employers in the database (jobhunter/discover.py); the ats_* sources poll the
    boards found once a day. The cloud run calls this after each fetch."""
    from jobhunter import discover
    r = discover.discover(DB(cfg["db_path"]), cfg, limit=a.limit, log=print)
    print(f"discover: {r['checked']} employers looked up, {r['found']} board{'s' * (r['found'] != 1)} found, "
          f"{r['global']} global (not polled), {r['left']} left")


REFRESH_LOG = "data/refresh.log"   # output of the windowless refresh task (pythonw has no console)
REFRESH_LOG_MAX = 1_000_000        # bigger: moved to refresh.log.1 and started fresh


def dashboard_running(port, host="127.0.0.1"):
    """True when something listens on the dashboard's port (main.py serve)."""
    try:
        with socket.create_connection((host, port), timeout=2):
            return True
    except OSError:
        return False


def cmd_refresh(a, cfg):
    """sync + rank + mail check without the dashboard. The Windows task "HIRETRON refresh" runs this every 2 hours with
    pythonw (no window; output in data/refresh.log). Skipped while the dashboard is open: it syncs and ranks itself."""
    if sys.stdout is not None:
        return _refresh(a, cfg)
    log = Path(REFRESH_LOG)
    log.parent.mkdir(parents=True, exist_ok=True)
    if log.exists() and log.stat().st_size > REFRESH_LOG_MAX:
        os.replace(log, f"{log}.1")
    with open(log, "a", encoding="utf-8", buffering=1) as f, contextlib.redirect_stdout(f), \
            contextlib.redirect_stderr(f):  # line by line: the log shows progress while it runs
        _refresh(a, cfg)


def _refresh(a, cfg):
    print(f"--- refresh {datetime.now():%Y-%m-%d %H:%M}")
    if dashboard_running(a.port):
        return print(f"refresh: skipped, the dashboard is open (port {a.port}) and syncs and ranks by itself")
    try:
        cmd_sync(argparse.Namespace(source=None), cfg)
        cmd_rank(argparse.Namespace(limit=None, all=False, model=None, profile_dir=None), cfg)
    except Exception:
        traceback.print_exc()
    if ((cfg.get("mail") or {}).get("enabled", True)):  # the replies to your applications: the Pipeline cards
        try:
            cmd_mail(argparse.Namespace(), cfg)
        except Exception:
            traceback.print_exc()


def cmd_serve(a, cfg):
    from jobhunter.web import serve
    serve(cfg, a.port, open_browser=not a.no_browser, cfg_path=a.config)


def parse_args():
    p = argparse.ArgumentParser(description="Germany job aggregator")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="fetch, dedupe, score, notify")
    r.add_argument("--dry-run", action="store_true", help="work on a temp copy, save nothing")
    r.add_argument("--only", help="comma list of source keys, e.g. bundesagentur,adzuna")
    r.add_argument("--force", action="store_true", help="ignore min_interval_hours")
    r.add_argument("--size", choices=["auto", *SIZES], default="auto",
                   help="how far back to look: auto = new since each source's last fetch (default), max 15 days")
    i = sub.add_parser("inspect", help="print raw API sample to verify field names")
    i.add_argument("source")
    i.add_argument("--query", default="")
    sub.add_parser("check-slugs", help="test every company in companies/*.yaml")
    t = sub.add_parser("top", help="show best jobs from the database")
    t.add_argument("--n", type=int, default=30)
    t.add_argument("--status", default="new", help="new|applied|...|any")
    t.add_argument("--min-score", type=float, default=0)
    sub.add_parser("export", help="export to CSV").add_argument("csv")
    s = sub.add_parser("status", help="set job status, e.g. status 12 applied")
    s.add_argument("id", type=int)
    s.add_argument("value")
    sub.add_parser("rescore", help="re-evaluate stored jobs after changing config.yaml")
    sub.add_parser("backfill", help="fetch missing Bundesagentur descriptions and re-score").add_argument(
        "--limit", type=int, default=200)
    w = sub.add_parser("serve", help="open the local dashboard in your browser")
    w.add_argument("--port", type=int, default=8001)
    w.add_argument("--no-browser", action="store_true")
    cl = sub.add_parser("clear", help="clear all entries from the database for a fresh start")
    cl.add_argument("-y", "--yes", action="store_true", help="skip confirmation prompt")
    y = sub.add_parser("sync", help="merge the jobs the cloud run fetched into the local database")
    y.add_argument("--source", help="URL or path of jobs.db.gz (default: sync.url in config.yaml)")
    sub.add_parser("snapshot", help="write a gzip copy of the database (used by the cloud run)").add_argument("out")
    dc = sub.add_parser("discover", help="find the career boards (Personio, Greenhouse, ...) of employers in the database")
    dc.add_argument("--limit", type=int, help="employers to look up (default: discovery.per_run in config.yaml)")
    rf = sub.add_parser("refresh", help="sync + rank + mail check without the dashboard (the Windows task runs it "
                                        "every 2 hours)")
    rf.add_argument("--port", type=int, default=8001, help="skipped while the dashboard listens on this port")
    rk = sub.add_parser("rank", help="AI ranking of open new jobs via Claude Code (your own login)")
    rk.add_argument("--limit", type=int, help="rank at most this many jobs")
    rk.add_argument("--all", action="store_true", help="rank again jobs that already have an AI rank")
    rk.add_argument("--model", help="Claude model (default: ranking.model in config.yaml, haiku)")
    rk.add_argument("--profile-dir", help=f"folder with the profile JSONs (default: {PROFILE_DIR.name})")
    sub.add_parser("mail", help="read Outlook replies to your applications (Microsoft 365 connector, read only) "
                                "and move the Pipeline cards")
    ap = sub.add_parser("apply", help="tailored CV + cover letter for one job via Claude Code (your own login)")
    ap.add_argument("job_id", type=int)
    ap.add_argument("--model", help="Claude model (default: applier.model in config.yaml)")
    ap.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"],
                    help="default: applier.effort in config.yaml")
    ap.add_argument("--lang", choices=["en", "de"], help="default: the job ad's language")
    ap.add_argument("--description-file", help="use this job description instead of the stored one")
    ap.add_argument("--profile-dir", help=f"folder with the profile JSONs (default: {PROFILE_DIR.name})")
    ap.add_argument("--auto", action="store_true",
                    help="the whole flow: read the full ad, fill the form in the HIRETRON browser, wait for Submit")
    ap.add_argument("--resume", action="store_true",
                    help="fill what is missing on the page open in the HIRETRON browser and the pages after it, "
                         "with the CV already made (no new CV), then wait for Submit")
    ap.add_argument("--window", type=int, default=1,
                    help="the HIRETRON window to work in (the dashboard runs up to applier.browser_windows "
                         "applications at once, one per window)")
    ar = sub.add_parser("apply-review", help="approve, edit or remove one line of a generated application")
    ar.add_argument("job_id", type=int)
    ar.add_argument("key", help='line key from content.json, e.g. w0.2, profile, letter.1')
    ar.add_argument("action", choices=["approve", "edit", "remove"])
    ar.add_argument("text", nargs="?", help="new text for edit")
    ab = sub.add_parser("apply-rebuild", help="rebuild the PDFs of a generated application after review")
    ab.add_argument("job_id", type=int)
    ab.add_argument("--profile-dir", help=f"folder with the profile JSONs (default: {PROFILE_DIR.name})")
    af = sub.add_parser("apply-fill", help="fill the form open in the HIRETRON browser for a job (never submits)")
    af.add_argument("job_id", type=int)
    af.add_argument("--profile-dir", help=f"folder with the profile JSONs (default: {PROFILE_DIR.name})")
    return p.parse_args()


def main():
    if hasattr(sys.stdout, "reconfigure"):  # avoid garbled umlauts / crashes on Windows consoles
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    a = parse_args()
    load_dotenv()
    with open(a.config, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    handlers = [logging.StreamHandler()]
    if cfg.get("log_file"):
        Path(cfg["log_file"]).parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.handlers.RotatingFileHandler(  # 1 MB per file, 3 old files kept
            cfg["log_file"], maxBytes=1_000_000, backupCount=3, encoding="utf-8"))
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(message)s")
    COMMANDS[a.cmd](a, cfg)


COMMANDS = {"run": cmd_run, "inspect": cmd_inspect, "check-slugs": cmd_check_slugs, "top": cmd_top,
            "export": cmd_export, "status": cmd_status, "rescore": cmd_rescore, "backfill": cmd_backfill,
            "serve": cmd_serve, "clear": cmd_clear, "sync": cmd_sync, "snapshot": cmd_snapshot, "rank": cmd_rank,
            "refresh": cmd_refresh, "mail": cmd_mail, "discover": cmd_discover, "apply": cmd_apply, "apply-review": cmd_apply_review,
            "apply-rebuild": cmd_apply_rebuild, "apply-fill": cmd_apply_fill}


if __name__ == "__main__":
    main()
