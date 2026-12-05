"""AI job ranking: Claude (Haiku by default, the user's own login via `claude -p`) reads open new jobs in batches and
says per job whether it is a software QA role, how much German it needs and how well it fits the applicant.

Each job is ranked once; the answers are stored in the jobs table (ai_qa, ai_german, ai_fit, ai_reason, ai_at), which
the cloud sync never overwrites. The dashboard sorts by them ("AI rank") and can hide jobs that are not QA. Runs
after each dashboard fetch, from the dashboard button, or with `main.py rank`. Never in the GitHub workflow (it has
no Claude login)."""
import json
import logging
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

from . import top_companies
from .applier import claude, profile
from .applier.claude import ClaudeError

log = logging.getLogger("jobhunter")

DEFAULTS = {"enabled": True, "model": "haiku", "effort": "low", "batch_size": 25, "desc_chars": 1500,
            "auto_after_run": True, "timeout_seconds": 180, "rate_companies": True}
QA = ("yes", "no", "unclear")
GERMAN = ("none", "nice", "required")
REASON_CHARS = 160

RANK_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["jobs"],
    "properties": {"jobs": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["id", "qa", "german", "fit", "reason"],
        "properties": {
            "id": {"type": "integer"},
            "qa": {"type": "string", "enum": list(QA)},
            "german": {"type": "string", "enum": list(GERMAN)},
            "fit": {"type": "integer", "minimum": 0, "maximum": 100},
            "reason": {"type": "string"},
        }}}},
}

SYSTEM_PROMPT = """You rank job ads for one applicant who looks for software quality assurance jobs in Germany.
The request is JSON: `applicant` (their profile summary) and `jobs` (id, title, company, location and the start of the
ad). Return JSON that matches the schema: one item per job, with the job's `id`.

qa: is this a full-time software QA / testing job for this applicant?
- "yes": the main work is testing software: test automation, manual testing, QA engineer / tester / SDET, software
  engineer or developer in test, quality engineer (QE) for software, test developer, test consultant, user acceptance
  testing (UAT), or test manager / QA lead for web, mobile, API, desktop, cloud / SaaS or business software (SAP, ERP,
  CRM, banking or insurance IT systems). Also yes: building test automation frameworks or test tooling for such
  software, and testing or evaluating AI / LLM systems (evals, chatbot or agent output quality, AI red teaming).
- "no": anything else, even when the title says test or quality:
  - embedded, firmware, MCU / ECU, HiL / SiL test benches, vehicle, field or road testing, avionics, defence or weapon
    systems, radar, network or radio devices, medical devices, power electronics, other hardware-near system testing;
  - hardware, electronics, lab, manufacturing, production, food or pharma quality, supplier quality, quality
    management (ISO / audits) or business-process QA without software testing;
  - developer, SRE, DevOps, CI / build infrastructure or support roles where testing is not the main work, QA rater /
    data annotation / language rating jobs, sales;
  - intern / internship (Praktikum), thesis, PhD or trainee jobs. A working-student (Werkstudent) job is judged like
    any other job.
- "unclear": only when the title and the text could honestly go either way. When the job is clearly something else,
  answer "no".

german: how much German the job needs.
- "required": fluent / very good German ("sehr gute Deutschkenntnisse", "fließend Deutsch", C1 / C2, "verhandlungssicher"),
  or the ad is written in German and does not say English is enough.
- "nice": German is a plus ("Deutsch von Vorteil", "wünschenswert", basic German).
- "none": the ad text shows English is the working language, or it is an English ad that does not mention German.
- With no ad text (empty or only a line or two), judge from the job title: a German title ("m/w/d", German words such as
  "Softwaretester", "Testingenieur", "Testautomatisierung", "Spezialist:in") is "required", an English title is
  "nice". Never answer "none" without ad text.

fit: 0–100, how well the applicant matches the role: their tools and experience against what the ad asks, seniority,
and location (on-site far from the applicant counts a little against). A software QA role that matches their main
tools is 70 or more; a role that is not QA is at most 20.

reason: one short line (at most 120 characters) with the deciding facts, e.g. "Playwright + API testing, English team,
mid-level" or "Hardware test lab, German C1".

Judge only from the given text. Do not skip any job."""


def settings(cfg):
    return {**DEFAULTS, **((cfg or {}).get("ranking") or {})}


def system_prompt():
    return SYSTEM_PROMPT


def _now():
    return datetime.now(timezone.utc).isoformat()  # with microseconds: a re-rank started right after one still sorts


def applicant(facts):
    """The part of the profile ranking needs (no name or contact details)."""
    facts = {k: v for k, v in (facts or {}).items() if k not in claude.NOT_SENT}
    return {
        "headline": facts.get("headline") or "",
        "summary": facts.get("summary") or "",
        "location": facts.get("location") or "",
        "work": [{"title": w.get("job_title"), "from": w.get("start_date"), "to": w.get("end_date")}
                 for w in facts.get("work") or []],
        "skills": [i for g in facts.get("skills") or [] for i in g.get("items") or []],
        "languages": [f'{x.get("language")} {x.get("proficiency") or ""}'.strip() for x in facts.get("languages") or []
                      if x.get("language")],
    }


def request_text(rows, applicant_info, desc_chars):
    return json.dumps({
        "applicant": applicant_info,
        "jobs": [{"id": r["id"], "title": r["title"] or "", "company": r["company"] or "",
                  "location": r["location"] or "", "description": (r["description"] or "")[:desc_chars]}
                 for r in rows],
    }, ensure_ascii=False)


def parse(content, ids):
    """Claude's answer -> valid results for the asked ids (anything else is dropped)."""
    out, seen = [], set()
    for item in (content or {}).get("jobs") or []:
        if not isinstance(item, dict):
            continue
        jid, fit = item.get("id"), item.get("fit")
        if not isinstance(jid, int) or isinstance(jid, bool) or jid not in ids or jid in seen:
            continue
        if item.get("qa") not in QA or item.get("german") not in GERMAN:
            continue
        if not isinstance(fit, (int, float)) or isinstance(fit, bool):
            continue
        seen.add(jid)
        out.append({"id": jid, "qa": item["qa"], "german": item["german"], "fit": max(0, min(100, int(fit))),
                    "reason": str(item.get("reason") or "").strip()[:REASON_CHARS]})
    return out


def _pending_where(everything_before):
    if everything_before:
        return "closed=0 AND status='new' AND (ai_at IS NULL OR ai_at < ?)", [everything_before]
    return "closed=0 AND status='new' AND ai_at IS NULL", []


def pending_count(db, everything_before=None):
    where, args = _pending_where(everything_before)
    return db.con.execute(f"SELECT COUNT(*) FROM jobs WHERE {where}", args).fetchone()[0]


def pending(db, n, everything_before=None, skip=()):
    """The next `n` jobs to rank, newest first, leaving out `skip` (ids Claude did not answer in this run)."""
    where, args = _pending_where(everything_before)
    rows = db.con.execute(
        f"SELECT id, title, company, location, description FROM jobs WHERE {where} "
        "ORDER BY COALESCE(NULLIF(posted,''), first_seen) DESC, id DESC LIMIT ?", args + [n + len(skip)]).fetchall()
    return [r for r in rows if r["id"] not in skip][:n]


def save(db, results, ts):
    db.con.executemany("UPDATE jobs SET ai_qa=?, ai_german=?, ai_fit=?, ai_reason=?, ai_at=? WHERE id=?",
                       [(r["qa"], r["german"], r["fit"], r["reason"], ts, r["id"]) for r in results])


def rank_pending(db, cfg, applicant_info, *, claude_run=None, log=log.info, stop=lambda: False, limit=None,
                 everything=False):
    """Rank open new jobs in batches, newest first, saving after every batch. `everything` ranks again jobs that
    already have a rank. A Claude error (usage limit, login) ends the run; what was saved stays.
    Returns {"ranked", "tried", "total", "error"}."""
    s = settings(cfg)
    claude_run = claude_run or claude.run
    before = _now() if everything else None
    total = pending_count(db, before)
    if limit is not None:
        total = min(total, limit)
    failed, ranked, error = set(), 0, ""
    while not stop():
        n = int(s["batch_size"])
        if limit is not None:
            n = min(n, limit - ranked - len(failed))
            if n <= 0:
                break
        rows = pending(db, n, before, failed)
        if not rows:
            break
        ids = {r["id"] for r in rows}
        try:
            answer = claude_run(request_text(rows, applicant_info, int(s["desc_chars"])), model=s["model"],
                                effort=s["effort"], timeout=int(s["timeout_seconds"]),
                                workdir=Path(tempfile.mkdtemp(prefix="hiretron_rank_")), system=system_prompt(),
                                schema=RANK_SCHEMA)
        except ClaudeError as e:
            error = str(e)
            log(f"AI ranking stopped: {error}")
            break
        results = parse(answer.get("content"), ids)
        save(db, results, _now())
        db.commit()
        ranked += len(results)
        failed |= ids - {r["id"] for r in results}
        log(f"AI ranking: {ranked} of {total} jobs ranked")
    return {"ranked": ranked, "tried": ranked + len(failed), "total": total, "error": error}


# --------------------------------------------------------------------------- company sizes (top companies)
SIZES = ("large", "mid", "small", "agency", "unknown")
COMPANY_BATCH = 50
COMPANY_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["companies"],
    "properties": {"companies": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["name", "size"],
        "properties": {"name": {"type": "string"}, "size": {"type": "string", "enum": list(SIZES)}}}}},
}
COMPANY_PROMPT = """You rate employers in Germany by size. The request is JSON: `companies`, a list of employer names as job
ads show them. Return JSON that matches the schema: one item per name, with the name exactly as given.

size:
- "large": about 1,000 or more employees, or a well-known large brand or group.
- "mid": about 200 to 999 employees.
- "small": under 200 employees.
- "agency": a recruiter, staffing or temp-work firm, IT freelancer broker or job board (for example Jobgether,
  Instaffo, Hays, SThree, Michael Page, Westhouse, Randstad). An anonymous posting that states a size ("IT company,
  1001 to 5000 employees") is not an agency: rate it by the size it states.
- "unknown": the name says too little and you do not know the company.

Judge from the name and what you know about the company. Do not skip any name."""


def unrated_companies(db, n, skip=()):
    """Up to `n` company names of open jobs that have no AI size yet (one name per normalized name), leaving out
    the normalized names in `skip` (Claude did not answer them in this pass)."""
    rated, seen, out = set(db.company_sizes()), set(), []
    for (name,) in db.con.execute("SELECT DISTINCT company FROM jobs WHERE closed=0 AND COALESCE(company,'')<>'' "
                                  "ORDER BY company"):
        k = top_companies.key(name)
        if not k or k in rated or k in seen or k in skip:
            continue
        seen.add(k)
        out.append(name)
        if len(out) >= n:
            break
    return out


def rate_companies(db, cfg, *, claude_run=None, log=log.info, stop=lambda: False, batch=COMPANY_BATCH):
    """Claude rates the size of each employer once (only the names are sent); stored in the company_size table and
    used for the top-company check. A Claude error ends the pass. Returns {"rated", "error"}."""
    s = settings(cfg)
    claude_run = claude_run or claude.run
    failed, rated, error = set(), 0, ""
    while not stop():
        names = unrated_companies(db, batch, failed)
        if not names:
            break
        asked = {top_companies.key(n): n for n in names}
        try:
            answer = claude_run(json.dumps({"companies": names}, ensure_ascii=False), model=s["model"],
                                effort=s["effort"], timeout=int(s["timeout_seconds"]),
                                workdir=Path(tempfile.mkdtemp(prefix="hiretron_companies_")), system=COMPANY_PROMPT,
                                schema=COMPANY_SCHEMA)
        except ClaudeError as e:
            error = str(e)
            log(f"Company rating stopped: {error}")
            break
        got = {}
        for item in (answer.get("content") or {}).get("companies") or []:
            k = top_companies.key(item.get("name") or "") if isinstance(item, dict) else ""
            if k in asked and k not in got and item.get("size") in SIZES:
                got[k] = item["size"]
        db.save_company_sizes(list(got.items()), _now())
        db.commit()
        rated += len(got)
        failed |= set(asked) - set(got)
        log(f"Company rating: {rated} companies rated")
    return {"rated": rated, "error": error}


def rate_and_rescore(db, cfg, *, claude_run=None, log=log.info, stop=lambda: False):
    """Company rating after the job ranking; rescores the jobs when new sizes came in (top-company points)."""
    if not settings(cfg).get("rate_companies", True):
        return {"rated": 0, "error": ""}
    from .pipeline import rescore_all
    out = rate_companies(db, cfg, claude_run=claude_run, log=log, stop=stop)
    if out["rated"]:
        rescore_all(db, cfg)
    return out


def load_applicant(profile_dir):
    """The applicant summary from the application profile; empty when there is none yet (fit is then generic)."""
    try:
        return applicant(profile.facts(profile.load(profile_dir)))
    except Exception:
        return {}


class Ranker:
    """One ranking at a time, in a background thread (dashboard). `load_cfg` returns the current config."""

    def __init__(self, load_cfg, profile_dir, claude_run=None, db_factory=None):
        from .db import DB
        self.load_cfg, self.profile_dir = load_cfg, profile_dir
        self.claude_run = claude_run
        self.db_factory = db_factory or (lambda cfg: DB(cfg["db_path"]))
        self.lock = threading.Lock()
        self.cancelled = False
        self.thread = None
        self.state = {"running": False, "started": None, "finished": None, "ranked": 0, "total": 0, "error": "",
                      "message": ""}

    def pending(self):
        cfg = self.load_cfg()
        db = self.db_factory(cfg)
        try:
            return pending_count(db)
        finally:
            db.con.close()

    def start(self, everything=False):
        with self.lock:
            if self.state["running"]:
                return False
            self.cancelled = False
            self.state.update(running=True, started=_now(), finished=None, ranked=0, total=0, error="",
                              message="Starting AI ranking")
            self.thread = threading.Thread(target=self._work, args=(everything,), daemon=True)
            self.thread.start()
            return True

    def stop(self):
        if self.state["running"]:
            self.cancelled = True
            return True
        return False

    def status(self):
        return {**self.state, "pending": self.pending()}

    def _progress(self, line):
        self.state["message"] = line
        log.info(line)

    def _work(self, everything):
        try:
            cfg = self.load_cfg()
            db = self.db_factory(cfg)
            try:
                self.state["total"] = pending_count(db, _now() if everything else None)
                result = rank_pending(db, cfg, load_applicant(self.profile_dir), claude_run=self.claude_run,
                                      log=self._progress, stop=lambda: self.cancelled, everything=everything)
                companies = {"rated": 0, "error": ""}
                if not result["error"] and not self.cancelled:
                    try:
                        companies = rate_and_rescore(db, cfg, claude_run=self.claude_run, log=self._progress,
                                                     stop=lambda: self.cancelled)
                    except Exception as e:  # the company sizes are extra: never fail the job ranking for them
                        log.exception("company rating failed")
                        companies = {"rated": 0, "error": f"{type(e).__name__}: {e}"}
            finally:
                db.con.close()
            done = f"AI ranking done: {result['ranked']} jobs ranked"
            if companies["rated"]:
                done += f", {companies['rated']} companies rated"
            self.state.update(ranked=result["ranked"], error=result["error"],
                              message=result["error"] or done)
        except Exception as e:
            log.exception("AI ranking failed")
            self.state.update(error=f"{type(e).__name__}: {e}", message=f"AI ranking failed: {e}")
        finally:
            self.state.update(running=False, finished=_now())
