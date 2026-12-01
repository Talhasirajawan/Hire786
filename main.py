#!/usr/bin/env python3
"""job-hunter CLI.  python main.py run --dry-run   |   python main.py -h"""
import argparse
import json
import logging
import logging.handlers
import sys
from pathlib import Path

import yaml
from dotenv import load_dotenv

from jobhunter import agent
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
    print("\n", run.finish(notion=not a.no_notion, digest=not a.no_digest))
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
    print(f"sync: {n['new']} new jobs, {n['updated']} updated, {n['runs']} cloud runs")


def cmd_snapshot(a, cfg):
    """Write a gzip copy of the database: the cloud run stores it on the repo's data branch."""
    DB(cfg["db_path"]).snapshot(a.out)
    print(f"snapshot written to {a.out}")


def cmd_serve(a, cfg):
    from jobhunter.web import serve
    proc = agent.start()

    def restart_agent():  # after the dashboard cancels an AI application request
        nonlocal proc
        old, proc = proc, None
        proc = agent.restart(old)

    try:
        serve(cfg, a.port, open_browser=not a.no_browser, cfg_path=a.config,
              agent_restart=restart_agent)
    finally:
        agent.stop(proc)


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
    r.add_argument("--no-notion", action="store_true")
    r.add_argument("--no-digest", action="store_true")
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
            "serve": cmd_serve, "clear": cmd_clear, "sync": cmd_sync, "snapshot": cmd_snapshot}


if __name__ == "__main__":
    main()
