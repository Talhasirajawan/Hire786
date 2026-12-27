"""Dashboard server: page + static files, job filters, status/notes, config editing, language lab,
run button (with fake sources), .env editing, CSRF guard, companies validation."""
import base64
import copy
import datetime as dt
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import yaml

from jobhunter import pipeline, scoring
from jobhunter.core import Job, now_iso
from jobhunter.db import DB
from jobhunter.applier import run as applier_run
from jobhunter.applier.browser import BrowserError
from jobhunter.web import make_server
from tests.test_applier import EXPERIENCE, FAKE_COMPILER, PERSONAL, PROFILE_DATA, FakeClaude
from tests.test_mailwatch import FakeMail, mail
from tests.test_ranking import FakeRank, add_job


def fake(jobs):
    def fetch(cfg, http, ctx):
        for j in jobs:
            time.sleep(0.01)
            yield copy.deepcopy(j)
    return SimpleNamespace(fetch=fetch)


class FakeActions:
    """Stands in for the HIRETRON browser in dashboard tests."""
    def __init__(self):
        self.opened, self.text, self.ld, self.page_error, self.calls = [], "", [], None, []

    def open(self, url):
        self.opened.append(url)

    def page(self):
        if self.page_error:
            raise BrowserError(self.page_error)
        return {"url": "https://acme.jobs.personio.de/job/1", "title": "QA Engineer - Acme"}

    def read(self):
        return {"url": "https://acme.jobs.personio.de/job/1", "title": "QA Engineer - Acme", "text": self.text,
                "ld": self.ld}

    def fill(self, job, cfg, profile_dir, data_dir):
        self.calls.append(("fill", job["id"], job["title"]))
        return {"url": "u", "filled": [{"label": "First name", "source": "profile"}], "left": [], "message": "ok"}

    def remember(self, data_dir, include_sensitive=False):
        self.calls.append(("remember", include_sensitive))
        return 2

    def open_folder(self, path):
        self.calls.append(("folder", str(path)))


class DashboardTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.cfg_path = os.path.join(self.dir, "config.yaml")
        shutil.copy("config.yaml", self.cfg_path)
        cfg = yaml.safe_load(open(self.cfg_path, encoding="utf-8"))
        cfg["db_path"] = os.path.join(self.dir, "t.db")
        for v in cfg["sources"].values():
            v["enabled"] = False
        cfg["sources"]["arbeitnow"]["enabled"] = True
        cfg["ranking"] = {"enabled": True, "auto_after_run": False}
        cfg["sync"] = {}  # offline: no cloud download unless a test sets sync.url
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            yaml.safe_dump(cfg, f, sort_keys=False, allow_unicode=True)
        self.env = os.path.join(self.dir, ".env")
        open(self.env, "w").write("# keys\nADZUNA_APP_ID=\n")
        self.application_profile_dir = os.path.join(self.dir, "application-profile")
        os.makedirs(self.application_profile_dir)
        for name, profile in {
            "personal_information": {"first_name": "Test"},
            "profile_data": {"name": "Test"},
            "experience_data": {"skills": []},
        }.items():
            with open(os.path.join(self.application_profile_dir, name + ".json"), "w", encoding="utf-8") as f:
                json.dump(profile, f)
        db = DB(cfg["db_path"])
        for i, (title, company, desc) in enumerate([
                ("QA Engineer", "Old", "Wir suchen dich. Sehr gute Deutschkenntnisse erforderlich und du bist im Team."),
                ("Software Tester", "Co1", "English is our working language. Playwright.")]):
            j = scoring.enrich(Job(source="arbeitnow", title=title, company=company, location="Berlin",
                                   url=f"https://x/old{i}", description=desc), cfg)
            db.upsert(j, f"https://x/old{i}", f"old{i}", "2026-01-01T00:00:00")
        db.commit()
        self.old_sources = pipeline.SOURCES
        pipeline.SOURCES = {"arbeitnow": fake([
            Job(source="arbeitnow", title="QA Automation Engineer", company="Acme", url="https://x/1",
                location="Berlin", description="English is our working language. Playwright, TypeScript."),
            Job(source="arbeitnow", title="Bäcker", company="Brot", url="https://x/2"),
        ])}
        self.actions = FakeActions()
        self.fake_rank = FakeRank()
        self.fake_mail = FakeMail()
        self.srv = make_server(cfg, 0, cfg_path=self.cfg_path, env_path=self.env,
                               rank_claude_run=self.fake_rank, mail_claude_run=self.fake_mail,
                               application_profile_dir=self.application_profile_dir,
                               browser_actions=lambda c, d: self.actions)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        pipeline.SOURCES = self.old_sources
        self.srv.shutdown()
        self.srv.server_close()

    def raw(self, path):
        return urllib.request.urlopen(self.base + path)

    def get(self, path):
        return json.loads(self.raw(path).read())

    def post(self, path, body, headers=None):
        h = {"Content-Type": "application/json", **(headers or {})}
        req = urllib.request.Request(self.base + path, json.dumps(body).encode(), h)
        return json.loads(urllib.request.urlopen(req).read())

    def wait_run(self):
        for _ in range(200):
            s = self.get("/api/run")
            if not s["running"] and s["finished"]:
                return s
            time.sleep(0.05)
        self.fail("run did not finish")

    def _add_job(self, title, company="Acme GmbH", url="https://x/extra", **cols):
        cfg = yaml.safe_load(open(self.cfg_path, encoding="utf-8"))
        db = DB(cfg["db_path"])
        j = scoring.enrich(Job(source="arbeitnow", title=title, company=company, location="Berlin", url=url,
                               description="English is our working language. Playwright."), cfg)
        db.upsert(j, url, url, "2026-01-01T00:00:00")
        for k, v in cols.items():
            db.con.execute(f"UPDATE jobs SET {k}=? WHERE url_key=?", (v, url))
        db.commit()
        db.con.close()

    def _set_sync(self, url):
        cfg = yaml.safe_load(open(self.cfg_path, encoding="utf-8"))
        cfg["sync"] = {"url": url}
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            yaml.safe_dump(cfg, f, sort_keys=False, allow_unicode=True)
        return cfg

    def test_dashboard_run_merges_cloud_first(self):
        cloud = DB(os.path.join(self.dir, "cloud.db"))
        cfg = yaml.safe_load(open(self.cfg_path, encoding="utf-8"))
        j = scoring.enrich(Job(source="adzuna", title="QA Automation Engineer (m/w/d)", company="Acme Cloud GmbH",
                               location="Berlin", url="https://x/cloud", description="English is our working language."),
                           cfg)
        cloud.upsert(j, "https://x/cloud", "cloud", "2026-01-01T00:00:00")
        snap = os.path.join(self.dir, "jobs.db.gz")
        cloud.snapshot(snap)
        cloud.con.close()
        cfg = self._set_sync(snap)
        local = DB(cfg["db_path"])
        local.save_company_sizes([("acme cloud", "large")], "2026-01-02")   # AI rating the cloud does not have
        local.commit()
        local.con.close()
        self.assertTrue(self.post("/api/run", {"sources": ["arbeitnow"], "force": True})["started"])
        s = self.wait_run()
        self.assertEqual(s["error"], "")
        self.assertTrue(any("cloud sync: 1 new" in line for line in s["log"]), s["log"])
        row = DB(cfg["db_path"]).con.execute("SELECT top_company FROM jobs WHERE url_key='https://x/cloud'").fetchone()
        self.assertEqual(row["top_company"], 1)                          # rescored locally after the merge

    def test_dashboard_run_survives_failed_sync(self):
        self._set_sync(os.path.join(self.dir, "missing.db.gz"))
        self.assertTrue(self.post("/api/run", {"sources": ["arbeitnow"], "force": True})["started"])
        s = self.wait_run()
        self.assertEqual(s["error"], "")
        self.assertEqual(s["result"]["new"], 1)
        self.assertTrue(any("cloud sync skipped" in line for line in s["log"]), s["log"])

    def test_jobs_api_top_filter(self):
        self._add_job("QA Engineer (m/w/d)", company="Zalando SE", url="https://x/top", top_company=1)
        d = self.get("/api/jobs?min_score=0&top=1")
        self.assertEqual([j["title"] for j in d["jobs"]], ["QA Engineer (m/w/d)"])
        self.assertIs(d["jobs"][0]["top_company"], True)
        self.assertGreater(len(self.get("/api/jobs?min_score=0")["jobs"]), 1)

    def test_jobs_api_working_students_view(self):
        self._add_job("Werkstudent QA Automation (m/w/d)", url="https://x/ws")
        titles = lambda path: [j["title"] for j in self.get(path)["jobs"]]
        self.assertNotIn("Werkstudent QA Automation (m/w/d)", titles("/api/jobs?min_score=0"))
        self.assertEqual(titles("/api/jobs?min_score=0&students=1"), ["Werkstudent QA Automation (m/w/d)"])

    def test_every_answer_names_the_version_of_the_page(self):
        """An open page compares it with the version it was loaded with and offers to reload."""
        version = lambda: self.raw("/api/rank").headers["X-Page-Version"]  # noqa: E731
        with tempfile.TemporaryDirectory() as d, mock.patch("jobhunter.web.STATIC", Path(d)):
            for name in ("app.js", "style.css"):
                Path(d, name).write_text("x")
                os.utime(Path(d, name), (1000, 1000))
            before = version()
            self.assertTrue(before)
            self.assertEqual(version(), before)
            os.utime(Path(d, "style.css"), (2000, 2000))
            self.assertNotEqual(version(), before)

    def test_page_and_static_files(self):
        page = self.raw("/").read()
        self.assertIn(b"HIRETRON", page)
        self.assertIn(b"Filter Review", page)
        self.assertIn(b'id="review-export"', page)
        app_js = self.raw("/static/app.js").read()
        self.assertIn(b"Generate application", app_js)
        self.assertIn(b"Stop generating", app_js)
        self.assertIn(b"/api/job/generate", app_js)
        self.assertIn(b"/api/job/generate/cancel", app_js)
        self.assertIn(b'id="rescore-now"', page)                  # Settings > Ranking: rescore stored jobs
        self.assertIn(b'"/api/rescore"', app_js)
        for path, ctype in [("/static/style.css", "text/css"), ("/static/app.js", "text/javascript")]:
            r = self.raw(path)
            self.assertIn(ctype, r.headers["Content-Type"])
            self.assertGreater(len(r.read()), 1000)
        for bad in ["/static/web.py", "/static/../web.py", "/static/%2e%2e/db.py", "/static/nope.css"]:
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.raw(bad)
            self.assertEqual(e.exception.code, 404)

    def test_settings_sections_in_page(self):
        page = self.raw("/").read().decode()
        for sid in ["search", "sources", "ranking", "application-profile"]:
            self.assertIn(f'id="st-{sid}"', page)
            self.assertIn(f'data-tab="{sid}"', page)
        for part in ("profile-details", "profile-file", "profile-changes", "profile-cv", "profile-earlier"):
            self.assertIn(f'id="{part}"', page)
        self.assertNotIn("JSON", page[page.index('id="st-application-profile"'):page.index("</section>", page.index(
            'id="st-application-profile"'))])

    def add_jobs(self, rows):
        """rows: (title, fields to set). Returns {title: id}."""
        db = DB(os.path.join(self.dir, "t.db"))
        ids = {}
        for i, (title, fields) in enumerate(rows):
            db.upsert(Job(source="arbeitnow", title=title, company=f"Firm {i}", url=f"https://y/{i}"),
                      f"https://y/{i}", f"y{i}", "2026-12-01T00:00:00+00:00")
            jid = ids[title] = db.con.execute("SELECT id FROM jobs WHERE url=?", (f"https://y/{i}",)).fetchone()[0]
            db.con.execute(f"UPDATE jobs SET {', '.join(k + '=?' for k in fields)} WHERE id=?", (*fields.values(), jid))
        db.commit()
        return ids

    def test_the_applied_list_has_every_application(self):
        day = lambda n: f"2026-12-{n:02d}T09:00:00+00:00"  # noqa: E731
        self.add_jobs([
            ("Sent", {"status": "applied", "applied_at": day(10)}),
            ("Day unknown", {"status": "applied", "applied_at": ""}),
            ("Interview", {"status": "interview", "applied_at": day(12)}),
            ("Turned down", {"status": "rejected", "applied_at": day(11), "closed": 1}),  # the ad is gone, it still counts
            ("Student", {"status": "applied", "applied_at": day(9), "seniority": "working_student"}),
            ("Not a fit", {"status": "rejected"}), ("Open", {"ai_fit": 50})])
        d = self.get("/api/jobs?status=sent&sort=newest")
        self.assertEqual([j["title"] for j in d["jobs"]], ["Interview", "Turned down", "Sent", "Student", "Day unknown"])
        self.assertEqual((d["total"], d["counts"]["sent"]), (5, 5))
        self.assertEqual([j["title"] for j in self.get("/api/jobs?status=sent&q=turned")["jobs"]], ["Turned down"])

    ACME = [("Test Engineer (m/w/d)", {"company": "Acme GmbH", "status": "rejected", "applied_at": "2026-12-02T09:00:00+00:00"}),
            ("Data Engineer", {"company": "ACME", "status": "applied", "applied_at": "2026-12-20T09:00:00+00:00"}),
            ("Test Engineer - Quality Assurance", {"company": "Acme SE & Co. KG"}),
            ("Tester", {"company": "Acme Software"}), ("Test Engineer", {"company": "Beta AG"}),
            ("Passed on", {"company": "Gamma", "status": "rejected"}), ("Other", {"company": "Gamma"})]

    def test_a_job_where_you_applied_before_says_so(self):
        """Portals bring a job back again and again, under other employer spellings."""
        ids = self.add_jobs(self.ACME)
        jobs = {j["title"]: j.get("applied_before") for j in self.get("/api/jobs?status=all&limit=100")["jobs"]}
        copy = jobs["Test Engineer - Quality Assurance"]
        self.assertEqual((copy["id"], copy["title"], copy["status"], copy["applied_at"][:10], copy["same"]),
                         (ids["Test Engineer (m/w/d)"], "Test Engineer (m/w/d)", "rejected", "2026-12-02", True))
        self.assertEqual((jobs["Tester"]["title"], jobs["Tester"]["same"]), ("Data Engineer", False))  # else the newest
        self.assertFalse(copy["copy"])  # the employer's own name on both: the page shows the title applied for
        for title in ("Test Engineer", "Other", "Passed on", "Test Engineer (m/w/d)", "Data Engineer"):
            self.assertIsNone(jobs[title], title)
        self.assertEqual(self.get(f"/api/job?id={ids['Tester']}")["applied_before"]["title"], "Data Engineer")

    def test_a_copy_under_another_employer_name_is_the_same_job(self):
        """Portals leave the employer out, name a job board or a wrong company, and recruiters post the job too:
        title and ad text tell. A title that is only similar needs more of the text."""
        ad = ("concert tickets browser playwright review stories report defects coach developers nightly pipeline release "
              "plan checkout payment refund mobile seating gallery").split()
        text = lambda n: " ".join(ad[:n] + [f"other{'abcdefghijklmnopqrst'[i]}" for i in range(20 - n)])  # noqa: E731
        ids = self.add_jobs([
            ("QA Lead (m/f/d)", {"company": "Acme GmbH", "status": "rejected", "applied_at": "2026-12-20T09:00:00+00:00",
                                 "description": text(20) + " We offer thirty vacation days."}),
            ("QA Lead", {"company": "", "description": text(20)}),
            ("QA Lead (f/m/x)", {"company": "Beta Karriere", "description": text(16)}),
            ("QA Lead Ticket Shop", {"company": "Gamma Recruiting", "description": text(18)}),
            ("QA Lead (w/m/d)", {"company": "Delta", "description": text(12)}),
            ("QA Lead Mobile", {"company": "Epsilon", "description": text(16)}),
            ("QA Lead (x/f/m)", {"company": "Eta", "description": None}),
            ("Office Manager", {"company": "Theta", "description": text(20)})])
        jobs = {j["title"]: j for j in self.get("/api/jobs?status=all&limit=100")["jobs"]}
        for title in ("QA Lead", "QA Lead (f/m/x)", "QA Lead Ticket Shop"):
            before = jobs[title].get("applied_before") or {}
            self.assertEqual([before.get(k) for k in ("id", "company", "status", "same", "copy")],
                             [ids["QA Lead (m/f/d)"], "Acme GmbH", "rejected", True, True], title)
        for title in ("QA Lead (w/m/d)", "QA Lead Mobile", "QA Lead (x/f/m)", "Office Manager"):
            self.assertIsNone(jobs[title].get("applied_before"), title)
        self.assertNotIn("description", {k for j in jobs.values() for k in (*j, *(j.get("applied_before") or {}))})
        self.assertTrue(self.get(f"/api/job?id={ids['QA Lead']}")["applied_before"]["copy"])
        self.use_claude("print('application: done')\n")
        self.assertEqual(self.post("/api/job/generate", {"id": ids["QA Lead"]})["applied"]["id"], ids["QA Lead (m/f/d)"])
        self.actions.text = "Menu"
        self.actions.ld = [json.dumps({"@type": "JobPosting", "title": "QA Lead", "description": f"{text(20)}. " * 3,
                                       "hiringOrganization": {"name": "Iota Jobs"}})]
        manual = self.post("/api/job/manual", {"url": "https://jobs.example/iota/1"})
        self.assertEqual(manual.get("applied", {}).get("id"), ids["QA Lead (m/f/d)"], manual)

    def test_generate_application_asks_before_a_second_one(self):
        self.use_claude("print('application: done')\n")
        ids = self.add_jobs(self.ACME)
        copy, sent = ids["Test Engineer - Quality Assurance"], ids["Test Engineer (m/w/d)"]
        for job in (copy, sent):
            self.assertEqual(self.post("/api/job/generate", {"id": job})["applied"]["id"], sent)
            self.assertFalse(self.get(f"/api/job/generate/status?id={job}")["found"])  # nothing started
        for body in ({"id": copy, "again": True}, {"id": sent, "resume": True}, {"id": ids["Tester"]}):
            self.assertTrue(self.post("/api/job/generate", body)["started"], body)
            self.wait_generate(body["id"])

    def test_add_job_link_asks_before_a_second_application(self):
        self.use_claude("print('application: done')\n")
        ids = self.add_jobs(self.ACME)
        self.actions.text = "Menu"
        self.actions.ld = [json.dumps({"@type": "JobPosting", "title": "Test Engineer (f/m/d)",
                                       "hiringOrganization": {"name": "Acme"},
                                       "description": "We test with Playwright. " * 20})]
        url = "https://jobs.example/acme/9"
        self.assertEqual(self.post("/api/job/manual", {"url": url})["applied"]["id"], ids["Test Engineer (m/w/d)"])
        self.assertEqual(self.manual_jobs(), [])  # nothing saved
        self.assertEqual(self.post("/api/job/manual", {"url": "https://y/1"})["applied"]["id"], ids["Data Engineer"])
        self.assertEqual(self.get(f"/api/job?id={ids['Data Engineer']}")["sources"], "arbeitnow")
        started = self.post("/api/job/manual", {"url": url, "again": True})
        self.assertTrue(started["started"])
        self.wait_generate(started["job_id"])

    def test_undo_restores_the_status_and_the_applied_date(self):
        day = "2026-12-01T09:00:00+00:00"
        ids = self.add_jobs([("Sent", {"status": "interview", "applied_at": day}), ("Open", {"ai_fit": 50})])
        row = lambda t: [self.get(f"/api/job?id={ids[t]}")[k] for k in ("status", "applied_at")]
        r = self.post("/api/status", {"ids": list(ids.values()), "status": "new"})
        self.assertEqual(row("Sent"), ["new", None])
        self.assertEqual(self.post("/api/status", {"restore": r["before"]})["updated"], 2)
        self.assertEqual((row("Sent"), row("Open")), (["interview", day], ["new", None]))
        with self.assertRaises(urllib.error.HTTPError):
            self.post("/api/status", {"restore": [{"id": ids["Open"], "status": "hacked"}]})

    def test_newest_first_and_best_fit_first(self):
        ok = {"english_ok": 1, "ai_qa": "yes"}
        self.add_jobs([("Old great", {**ok, "posted": "2026-12-01", "ai_fit": 95}),
                       ("Today morning", {**ok, "posted": "2026-12-22T06:00:00+00:00", "ai_fit": 40}),
                       ("Today noon", {**ok, "posted": "2026-12-22T12:00:00+00:00", "ai_fit": 10}),
                       ("Day only, weak", {**ok, "posted": "2026-12-21", "ai_fit": 30}),
                       ("Day only, strong", {**ok, "posted": "2026-12-21", "ai_fit": 80})])
        titles = lambda sort: [j["title"] for j in self.get(f"/api/jobs?status=new&min_score=0&limit=5&sort={sort}")["jobs"]]
        self.assertEqual(titles("newest"), ["Today noon", "Today morning", "Day only, strong", "Day only, weak", "Old great"])
        self.assertEqual(titles("fit")[:2], ["Old great", "Day only, strong"])

    def test_counts_of_the_job_lists(self):
        """To review = new, English OK, not ruled out by the AI, fit 50+ or not rated yet, at most 14 days old (as the list
        starts); review_all = without fit and age. Not a fit leaves out jobs the employer rejected."""
        before = self.get("/api/jobs?min_score=0")["counts"]
        day = lambda n: {"posted": (dt.date.today() - dt.timedelta(days=n)).isoformat()}  # noqa: E731
        self.add_jobs([("Good", {"english_ok": 1, "ai_qa": "yes", "ai_fit": 50, **day(13)}),
                       ("Not ranked yet", {"english_ok": 1, **day(1)}),
                       ("Weak", {"english_ok": 1, "ai_qa": "yes", "ai_fit": 49, **day(1)}),
                       ("Old", {"english_ok": 1, "ai_qa": "yes", "ai_fit": 90, **day(16)}),
                       ("German", {"english_ok": 0, "ai_qa": "yes"}), ("Bakery", {"english_ok": 1, "ai_qa": "no"}),
                       ("Closed", {"english_ok": 1, "ai_qa": "yes", "closed": 1}),
                       ("Passed", {"status": "rejected"}),
                       ("Turned down", {"status": "rejected", "applied_at": "2026-12-05T00:00:00+00:00"})])
        d = self.get("/api/jobs?min_score=0&status=passed")
        self.assertEqual(d["counts"]["review"] - before["review"], 2)
        self.assertEqual(d["counts"]["review_all"] - before["review_all"], 4)
        self.assertEqual(d["counts"]["passed"], 1)
        self.assertEqual([j["title"] for j in d["jobs"]], ["Passed"])

    def test_language_filter_asks_the_ai_first(self):
        """The filter, To review and the statistics agree with the tag on the tile: the AI's answer, else the rules."""
        language = lambda: {r["k"]: r["c"] for r in self.get("/api/stats")["by_language"]}
        before, stats = self.get("/api/jobs?min_score=0")["counts"], language()
        ids = self.add_jobs([("AI none", {"english_ok": 0, "ai_qa": "yes", "ai_german": "none"}),
                             ("AI plus", {"english_ok": None, "ai_qa": "yes", "ai_german": "nice"}),
                             ("AI required", {"english_ok": 1, "ai_qa": "yes", "ai_german": "required"}),
                             ("Rules English", {"english_ok": 1}), ("Rules German", {"english_ok": 0}),
                             ("Nobody knows", {"english_ok": None})])
        found = lambda e: {j["title"] for j in self.get(f"/api/jobs?min_score=0&english={e}")["jobs"]} & set(ids)
        english = {"AI none", "AI plus", "Rules English"}
        self.assertEqual(found("ok"), english)
        self.assertEqual(found("german"), {"AI required", "Rules German"})
        self.assertEqual(found("unknown"), {"Nobody knows"})
        self.assertEqual(found("ok_or_unknown"), english | {"Nobody knows"})
        self.assertEqual(self.get("/api/jobs?min_score=0")["counts"]["review_all"] - before["review_all"], 3)
        self.assertEqual({k: n - stats.get(k, 0) for k, n in language().items()},
                         {"English OK": 3, "German required": 2, "Language unclear": 1})

    def test_fit_filter_keeps_jobs_the_ai_has_not_rated(self):
        ids = self.add_jobs([("Strong", {"ai_fit": 50}), ("Weak", {"ai_fit": 49}), ("Unrated", {"ai_fit": None})])
        found = lambda q: {j["title"] for j in self.get("/api/jobs?status=all" + q)["jobs"]} & set(ids)  # noqa: E731
        self.assertEqual(found("&fit=50"), {"Strong", "Unrated"})
        self.assertEqual(found("&fit=0"), set(ids))
        self.assertEqual(found("&fit=x"), set(ids))

    def test_one_job_has_everything_the_side_panel_shows(self):
        jid = self.add_jobs([("Tester", {"status": "applied", "applied_at": "2026-12-05T00:00:00+00:00"})])["Tester"]
        db = DB(os.path.join(self.dir, "t.db"))
        db.save_mail_event({"message_id": "m1", "job_id": jid, "received": "2026-12-06T08:00:00+00:00",
                            "kind": "confirmation", "subject": "Thanks", "company": "Firm 0"})
        db.commit()
        d = self.get(f"/api/job?id={jid}")
        self.assertEqual((d["applied_at"], [e["subject"] for e in d["emails"]], d["has_application"]),
                         ("2026-12-05T00:00:00+00:00", ["Thanks"], False))

    def test_filters_and_search(self):
        d = self.get("/api/jobs?status=new&min_score=0")
        self.assertEqual(len(d["jobs"]), 2)
        self.assertEqual(d["jobs"][0]["title"], "Software Tester")      # highest score first
        self.assertEqual(len(self.get("/api/jobs?english=ok&min_score=0")["jobs"]), 1)
        self.assertEqual(len(self.get("/api/jobs?q=playwright&min_score=0")["jobs"]), 1)  # matches skills
        self.assertEqual(len(self.get("/api/jobs?q=-playwright&min_score=0")["jobs"]), 1)
        self.assertEqual(len(self.get("/api/jobs?q=Deutschkenntnisse&min_score=0")["jobs"]), 0)
        self.assertEqual(len(self.get("/api/jobs?q=Deutschkenntnisse&in_desc=1&min_score=0")["jobs"]), 1)
        export = self.raw("/api/export.csv?status=new&min_score=0")
        self.assertIn("text/csv", export.headers["Content-Type"])
        self.assertIn("jobs.csv", export.headers["Content-Disposition"])
        self.assertIn(b"title", export.read())

    def test_company_feed_source_filter_and_stats(self):
        cfg = yaml.safe_load(open(self.cfg_path, encoding="utf-8"))
        db = DB(cfg["db_path"])
        for i, slug in enumerate(["acme", "beta"]):
            j = scoring.enrich(Job(source=f"greenhouse:{slug}", title="QA Engineer", company=slug,
                                   url=f"https://gh/{i}"), cfg)
            db.upsert(j, f"https://gh/{i}", f"gh{i}", "2026-01-01T00:00:00")
        db.commit()
        jobs = self.get("/api/jobs?status=all&min_score=0&source=ats_greenhouse")["jobs"]
        self.assertEqual(sorted(j["company"] for j in jobs), ["acme", "beta"])
        by_source = {r["k"]: r["c"] for r in self.get("/api/stats")["by_source"]}
        self.assertEqual(by_source["greenhouse"], 2)   # one bar per platform, not per company

    def test_status_notes_and_detail(self):
        jid = self.get("/api/jobs?min_score=0")["jobs"][0]["id"]
        self.assertEqual(self.post("/api/status", {"id": jid, "status": "applied"})["updated"], 1)
        self.assertEqual(self.get("/api/jobs?status=applied&min_score=0")["counts"]["applied"], 1)
        self.post("/api/notes", {"id": jid, "notes": "call Anna"})
        self.post("/api/status", {"ids": [jid], "status": "interested"})
        d = self.get(f"/api/job?id={jid}")
        self.assertEqual((d["notes"], d["status"]), ("call Anna", "interested"))
        self.assertIn("Playwright", d["description"])
        self.assertTrue(d["breakdown"])
        self.assertEqual(self.get("/api/jobs?status=all&min_score=0&notes=1")["total"], 1)
        with self.assertRaises(urllib.error.HTTPError):
            self.post("/api/status", {"id": jid, "status": "hacked"})

    def test_job_description_can_be_saved_for_auto_apply(self):
        jid = self.get("/api/jobs?min_score=0")["jobs"][0]["id"]
        self.assertEqual(
            self.post("/api/job/description", {"id": jid, "description": "Edited by applicant"})["updated"],
            1,
        )
        self.assertEqual(self.get(f"/api/job?id={jid}")["description"], "Edited by applicant")
        for body in (
            {"id": jid, "description": " "},
            {"id": jid, "description": "x" * 12001},
            {"id": 0, "description": "text"},
        ):
            with self.assertRaises(urllib.error.HTTPError) as err:
                self.post("/api/job/description", body)
            self.assertEqual(err.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.post("/api/job/description", {"id": 999999, "description": "text"})
        self.assertEqual(err.exception.code, 404)

    # ------------------------------------------------------------------ Claude applier
    def use_claude(self, main_py=None):
        """Give the config a fake LaTeX compiler and the profiles real-looking data, and
        optionally a fake main.py next to the config (the dashboard runs `main.py apply`)."""
        cfg = yaml.safe_load(open(self.cfg_path, encoding="utf-8"))
        compiler = os.path.join(self.dir, "fakelatex.py")
        with open(compiler, "w", encoding="utf-8") as f:
            f.write(FAKE_COMPILER)
        cfg["applier"].update(latex_cmd=[sys.executable, compiler],
                              output_dir=os.path.join(self.dir, "Applications"))
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            yaml.safe_dump(cfg, f, sort_keys=False, allow_unicode=True)
        for name, data in (("personal_information", PERSONAL), ("profile_data", PROFILE_DATA),
                           ("experience_data", EXPERIENCE)):
            with open(os.path.join(self.application_profile_dir, name + ".json"), "w", encoding="utf-8") as f:
                json.dump(data, f)
        if main_py:
            with open(os.path.join(self.dir, "main.py"), "w", encoding="utf-8") as f:
                f.write(main_py)
        return cfg

    def wait_generate(self, jid):
        for _ in range(200):
            status = self.get(f"/api/job/generate/status?id={jid}")
            if not status["running"]:
                return status
            time.sleep(0.05)
        self.fail("generate did not finish")

    def test_claude_engine_spawns_apply_command(self):
        self.use_claude("import sys\nprint(' '.join(sys.argv[1:]))\nprint('application: done')\n")
        jid = self.get("/api/jobs?min_score=0")["jobs"][0]["id"]
        self.assertTrue(self.post("/api/job/generate", {"id": jid, "description": "Pasted ad", "model": "sonnet",
                                                        "effort": "xhigh", "lang": "de"})["started"])
        self.assertEqual(self.wait_generate(jid)["exit_code"], 0)
        log = open(os.path.join(self.dir, "data", f"ai_application_{jid}.log"), encoding="utf-8").read()
        self.assertIn(f"apply {jid} --profile-dir", log)  # model and effort: config.yaml only, no choice per job
        self.assertNotIn("--model", log)
        self.assertNotIn("--effort", log)
        self.assertIn("--auto", log)
        self.assertIn("--lang de", log)
        self.assertIn("--window 1", log)  # the first free HIRETRON window
        desc_file = log.split("--description-file ")[1].split(" --window ")[0].strip()
        self.assertEqual(open(desc_file, encoding="utf-8").read(), "Pasted ad")

    def test_resume_runs_apply_on_the_open_page(self):
        self.use_claude("import sys\nprint(' '.join(sys.argv[1:]))\nprint('application: done')\n")
        jid = self.get("/api/jobs?min_score=0")["jobs"][0]["id"]
        self.assertTrue(self.post("/api/job/generate", {"id": jid, "resume": True})["started"])
        self.assertEqual(self.wait_generate(jid)["exit_code"], 0)
        log = open(os.path.join(self.dir, "data", f"ai_application_{jid}.log"), encoding="utf-8").read()
        self.assertIn(f"apply {jid} --profile-dir", log)
        self.assertIn("--resume", log)
        self.assertNotIn("--description-file", log)

    def test_jobs_say_which_have_an_application(self):
        jobs = self.get("/api/jobs?min_score=0")["jobs"]
        done, other = jobs[0]["id"], jobs[1]["id"]
        apps = Path(self.dir) / "applications"
        apps.mkdir(parents=True, exist_ok=True)
        (apps / "index.json").write_text(json.dumps({str(done): "Acme/QA Engineer 2026-12-12"}), encoding="utf-8")
        flags = {j["id"]: j["has_application"] for j in self.get("/api/jobs?min_score=0")["jobs"]}
        self.assertTrue(flags[done])   # its card offers Resume
        self.assertFalse(flags[other])

    def test_apply_runs_on_the_project_venv_python(self):
        """The form filling needs Playwright, which only the project's .venv has: a dashboard started with another
        Python (python3, VS Code's global interpreter) still runs `main.py apply` on the .venv Python."""
        from jobhunter import web
        root = tempfile.mkdtemp()
        self.assertEqual(web.app_python(root), sys.executable)               # no .venv: the dashboard's Python
        for parts in ((".venv", "bin", "python"), (".venv", "Scripts", "python.exe")):  # Linux / macOS, Windows
            os.makedirs(os.path.join(root, *parts[:-1]), exist_ok=True)
            open(os.path.join(root, *parts), "w").close()
            self.assertEqual(web.app_python(root), os.path.join(root, *parts))
        self.use_claude("print('application: done')\n")
        jid = self.get("/api/jobs?min_score=0")["jobs"][0]["id"]
        with mock.patch.object(web, "app_python", return_value=sys.executable) as pick:
            self.assertTrue(self.post("/api/job/generate", {"id": jid, "description": "Ad"})["started"])
        self.assertEqual(self.wait_generate(jid)["exit_code"], 0)
        pick.assert_called_once_with(Path(self.dir).resolve())               # the .venv next to main.py

    def use_windows(self, n):
        """A fake main.py that prints its arguments and works for 30 s when the pasted ad says "slow", with n
        HIRETRON windows."""
        self.use_claude("import sys, time\nprint(' '.join(sys.argv[1:]), flush=True)\n"
                        "if '--description-file' in sys.argv and "
                        "open(sys.argv[sys.argv.index('--description-file') + 1]).read() == 'slow':\n"
                        "    time.sleep(30)\n")
        cfg = yaml.safe_load(open(self.cfg_path, encoding="utf-8"))
        cfg["applier"]["browser_windows"] = n
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            yaml.safe_dump(cfg, f, sort_keys=False, allow_unicode=True)
        db = DB(cfg["db_path"])
        for i in range(2, 4):
            db.upsert(Job(source="arbeitnow", title=f"QA Tester {i}", company=f"Co{i}", url=f"https://x/old{i}"),
                      f"https://x/old{i}", f"old{i}", "2026-01-01T00:00:00")
        db.commit()
        return [r[0] for r in db.con.execute("SELECT id FROM jobs ORDER BY id")]

    def wait_status(self, jid, check):
        for _ in range(200):
            status = self.get(f"/api/job/generate/status?id={jid}")
            if check(status):
                return status
            time.sleep(0.05)
        self.fail(f"job {jid}: status never matched, last {status}")

    def log_of(self, jid):
        return open(os.path.join(self.dir, "data", f"ai_application_{jid}.log"), encoding="utf-8").read()

    def test_runs_take_free_windows_then_wait_in_line(self):
        """Each application runs in its own HIRETRON window, the lowest free one; with every window busy, the next
        ones wait in line and start as soon as a window frees up."""
        a, b, c, d = self.use_windows(2)
        self.assertEqual(self.post("/api/job/generate", {"id": a, "description": "slow"})["window"], 1)
        self.assertEqual(self.post("/api/job/generate", {"id": b, "description": "slow"})["window"], 2)
        self.assertEqual(self.post("/api/job/generate", {"id": c, "description": "slow"})["queued"], 1)
        self.assertEqual(self.post("/api/job/generate", {"id": d, "description": "slow"})["queued"], 2)
        self.assertEqual(self.get(f"/api/job/generate/status?id={c}")["queued"], 1)
        self.assertTrue(self.get(f"/api/job/generate/status?id={c}")["running"])
        with self.assertRaises(urllib.error.HTTPError) as err:  # the same job twice
            self.post("/api/job/generate", {"id": a, "description": "slow"})
        self.assertEqual(err.exception.code, 409)
        self.assertTrue(self.post("/api/job/generate/cancel", {"id": d})["cancelled"])  # leaves the line
        self.assertFalse(self.get(f"/api/job/generate/status?id={d}")["running"])
        self.assertTrue(self.post("/api/job/generate/cancel", {"id": a})["cancelled"])  # window 1 frees up
        status = self.wait_status(c, lambda s: s.get("window") == 1)
        self.assertNotIn("queued", status)
        self.wait_status(c, lambda s: "--window 1" in self.log_of(c))
        self.assertIn(f"apply {b} ", self.log_of(b))
        self.assertIn("--window 2", self.log_of(b))
        for jid in (b, c):
            self.post("/api/job/generate/cancel", {"id": jid})

    def test_resume_uses_the_window_of_the_jobs_run(self):
        """Resume fills the page open in the window the job ran in: it waits for that window, never another."""
        a, b = self.use_windows(2)[:2]
        self.assertEqual(self.post("/api/job/generate", {"id": b, "description": "quick"})["window"], 1)
        self.wait_generate(b)
        self.assertEqual(self.post("/api/job/generate", {"id": a, "description": "slow"})["window"], 1)
        queued = self.post("/api/job/generate", {"id": b, "resume": True})
        self.assertEqual(queued["queued"], 1)  # window 2 is free, but b's page is in window 1
        self.assertTrue(self.post("/api/job/generate/cancel", {"id": a})["cancelled"])
        self.wait_status(b, lambda s: s.get("window") == 1)
        self.wait_generate(b)
        self.assertIn("--resume", self.log_of(b))
        self.assertIn("--window 1", self.log_of(b))

    def use_run(self, *lines, then="time.sleep(30)"):
        """A fake main.py that prints these lines after its process id, then does `then`; the first job's id."""
        self.use_claude("import json, os, sys, time\nprint(f'PID: {os.getpid()}', flush=True)\n"
                        + "".join(f"print({line!r}, flush=True)\n" for line in lines) + then + "\n")
        return self.get("/api/jobs?min_score=0")["jobs"][0]["id"]

    READY = 'READY: {"form": true, "message": "Filled", "filled": [], "left": [], "at": "2026-12-20T20:30:00+00:00"}'

    def run_of(self, jid):
        """What the job list says about the job's run: all the page has after a reload."""
        return {j["id"]: j for j in self.get("/api/jobs?status=all&min_score=0")["jobs"]}[jid]["run"]

    def test_a_run_shows_after_a_reload_and_in_a_second_tab(self):
        jid = self.use_run("STAGE: Filling the form", self.READY)
        self.assertIsNone(self.run_of(jid))
        self.post("/api/job/generate", {"id": jid, "description": "Ad"})
        self.wait_status(jid, lambda s: s.get("state") == "ready")
        run = self.run_of(jid)
        self.assertEqual((run["state"], run["running"], run["window"], run["ready"]["message"]),
                         ("ready", True, 1, "Filled"))
        self.assertEqual(self.get(f"/api/job?id={jid}")["run"]["state"], "ready")
        self.assertTrue(self.post("/api/job/generate/cancel", {"id": jid})["cancelled"])
        for _ in range(2):  # both tabs get the same answer
            self.assertEqual(self.get(f"/api/job/generate/status?id={jid}")["state"], "stopped")
        self.assertIsNone(self.run_of(jid))  # the user stopped it: nothing to show later

    def test_a_run_that_ended_without_a_thank_you_asks_once(self):
        jid = self.use_run(self.READY, 'ENDED: {"how": "closed", "at": "2026-12-20T20:41:00+00:00"}', then="")
        self.post("/api/job/generate", {"id": jid, "description": "Ad"})
        self.wait_status(jid, lambda s: s["state"] == "ask")
        self.assertEqual(self.run_of(jid)["state"], "ask")
        self.assertEqual(self.post("/api/job/run/dismiss", {"id": jid}), {"dismissed": True})
        self.assertIsNone(self.run_of(jid))
        self.assertEqual(self.get(f"/api/job?id={jid}")["status"], "new")

    def test_yes_i_sent_it_marks_the_job_with_the_right_day(self):
        jid = self.use_run(self.READY, 'ENDED: {"how": "closed", "at": "2026-12-20T20:41:00+00:00"}', then="")
        self.post("/api/job/generate", {"id": jid, "description": "Ad"})
        self.wait_status(jid, lambda s: s["state"] == "ask")
        answer = self.post("/api/job/sent", {"id": jid})
        note = "Applied 2026-12-20 via HIRETRON."
        self.assertEqual(answer["before"], [{"id": jid, "status": "new", "applied_at": None, "note": note}])
        job = self.get(f"/api/job?id={jid}")
        self.assertEqual((job["status"], job["applied_at"], job["notes"], job["run"]),
                         ("applied", "2026-12-20T20:41:00+00:00", note, None))
        self.post("/api/status", {"restore": answer["before"]})  # Undo: the question is back, the note is gone
        job = self.get(f"/api/job?id={jid}")
        self.assertEqual((job["run"]["state"], job["notes"], job["applied_at"]), ("ask", "", None))

    def test_i_sent_it_ends_the_wait_and_frees_the_window(self):
        jid = self.use_run(self.READY)
        self.post("/api/job/generate", {"id": jid, "description": "Ad"})
        self.wait_status(jid, lambda s: s.get("state") == "ready")
        self.post("/api/job/sent", {"id": jid})
        status = self.get(f"/api/job/generate/status?id={jid}")
        self.assertEqual((status["running"], status["state"]), (False, "sent"))
        job = self.get(f"/api/job?id={jid}")
        self.assertEqual((job["status"], job["applied_at"][:10]), ("applied", now_iso()[:10]))

    def second_dashboard(self):
        """The dashboard started again on the same files while the first one's runs go on."""
        srv = make_server(yaml.safe_load(open(self.cfg_path, encoding="utf-8")), 0, cfg_path=self.cfg_path,
                          env_path=self.env, application_profile_dir=self.application_profile_dir,
                          browser_actions=lambda c, d: self.actions)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.base = f"http://127.0.0.1:{srv.server_address[1]}"

    def test_a_restarted_dashboard_takes_over_the_runs_that_still_work(self):
        jid = self.use_run(self.READY)
        other = self.get("/api/jobs?min_score=0")["jobs"][1]["id"]
        self.post("/api/job/generate", {"id": jid, "description": "Ad"})
        self.wait_status(jid, lambda s: s.get("state") == "ready")
        self.second_dashboard()
        self.assertEqual((self.run_of(jid)["state"], self.run_of(jid)["running"]), ("ready", True))
        self.assertEqual(self.post("/api/job/generate", {"id": other, "description": "Ad"})["window"], 2)  # 1 is taken
        with self.assertRaises(urllib.error.HTTPError):  # and the job itself is not started twice
            self.post("/api/job/generate", {"id": jid, "description": "Ad"})
        for j in (jid, other):
            self.assertTrue(self.post("/api/job/generate/cancel", {"id": j})["cancelled"])
            self.assertFalse(self.get(f"/api/job/generate/status?id={j}")["running"])

    def test_resume_takes_the_place_of_the_jobs_run_that_waits(self):
        jid = self.use_run(self.READY)
        self.post("/api/job/generate", {"id": jid, "description": "Ad"})
        with self.assertRaises(urllib.error.HTTPError):  # it still works: nothing to resume
            self.wait_status(jid, lambda s: s.get("state") == "working")
            self.post("/api/job/generate", {"id": jid, "resume": True})
        self.wait_status(jid, lambda s: s.get("state") == "ready")
        self.assertEqual(self.post("/api/job/generate", {"id": jid, "resume": True})["window"], 1)
        self.wait_status(jid, lambda s: s.get("state") == "ready")
        self.assertTrue(self.run_of(jid)["resume"])
        self.post("/api/job/generate/cancel", {"id": jid})

    def test_the_day_applied_can_be_changed_and_undone(self):
        ids = self.add_jobs([("Sent", {"status": "applied", "applied_at": ""}), ("Open", {"ai_fit": 50})])
        answer = self.post("/api/applied-date", {"id": ids["Sent"], "date": "2026-12-12"})
        self.assertEqual(self.get(f"/api/job?id={ids['Sent']}")["applied_at"], "2026-12-12")
        self.post("/api/status", {"restore": answer["before"]})
        self.assertEqual(self.get(f"/api/job?id={ids['Sent']}")["applied_at"], "")
        tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
        for job, date in ((ids["Sent"], "soon"), (ids["Sent"], tomorrow), (ids["Open"], "2026-12-12")):
            with self.assertRaises(urllib.error.HTTPError, msg=date):
                self.post("/api/applied-date", {"id": job, "date": date})

    def test_a_run_lost_in_line_says_so(self):
        """Runs that wait for a free window are gone when the dashboard closes: their card says it."""
        a, b = self.use_windows(1)[:2]
        self.post("/api/job/generate", {"id": a, "description": "slow"})
        self.assertEqual(self.post("/api/job/generate", {"id": b, "description": "slow"})["queued"], 1)
        self.assertEqual(self.run_of(b)["state"], "queued")
        self.second_dashboard()
        self.assertEqual(self.run_of(b)["state"], "failed")
        self.assertIn("in line", self.run_of(b)["message"])
        self.assertFalse(self.run_of(b)["resume"])  # trying again makes the CV first
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.post("/api/job/generate/cancel", {"id": b})
        self.post("/api/job/generate/cancel", {"id": a})

    def test_cancel_with_nothing_running(self):
        self.use_claude()
        jid = self.get("/api/jobs?min_score=0")["jobs"][0]["id"]
        self.assertEqual(self.post("/api/job/generate/cancel", {"id": jid}), {"cancelled": False, "running": False})

    def test_failed_application_reports_the_reason(self):
        self.use_claude("print('Reading the job ad')\nprint('Claude failed: usage limit reached')\nraise SystemExit(1)\n")
        jid = self.get("/api/jobs?min_score=0")["jobs"][0]["id"]
        self.assertTrue(self.post("/api/job/generate", {"id": jid, "description": "A job"})["started"])
        status = self.wait_generate(jid)
        self.assertEqual(status["exit_code"], 1)
        self.assertTrue(status["output"].endswith("Claude failed: usage limit reached"))

    def make_application(self, jid):
        cfg = self.use_claude()
        data_dir = os.path.dirname(cfg["db_path"])
        job = {"id": jid, "title": "QA Engineer", "company": "Zeta", "location": "Berlin", "language": "en",
               "description": "Playwright and Python."}
        applier_run.generate(job, cfg=cfg, profile_dir=self.application_profile_dir, data_dir=data_dir,
                             claude_run=FakeClaude())

    def test_application_review_endpoints(self):
        jid = self.get("/api/jobs?min_score=0")["jobs"][0]["id"]
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.get(f"/api/application?id={jid}")
        self.assertEqual(err.exception.code, 404)
        self.make_application(jid)
        app = self.get(f"/api/application?id={jid}")
        self.assertEqual(app["content"]["work"][0]["bullets"][2]["status"], "new")
        self.assertEqual(app["files"]["cv"], f"/api/application/file?id={jid}&name=cv")
        self.assertEqual(self.post("/api/application/decide", {"id": jid, "key": "w0.1", "action": "remove"}),
                         {"key": "w0.1", "decision": "remove"})
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.post("/api/application/decide", {"id": jid, "key": "w9.9", "action": "approve"})
        self.assertEqual(err.exception.code, 400)
        self.assertEqual(self.post("/api/application/rebuild", {"id": jid})["cv_pages"], 2)
        self.assertEqual(self.get(f"/api/application?id={jid}")["content"]["work"][0]["bullets"][1]["decision"],
                         "remove")
        pdf = self.raw(f"/api/application/file?id={jid}&name=cv")
        self.assertEqual(pdf.headers["Content-Type"].split(";")[0], "application/pdf")
        self.assertTrue(pdf.read().startswith(b"%PDF"))

    def test_app_js_is_one_button(self):
        app_js = self.raw("/static/app.js").read()
        for part in (b"Application filled", b"/api/application/open-folder", b"/api/job/sent"):
            self.assertIn(part, app_js)
        names = re.findall(rb"^(?:async )?function (\w+)", app_js, re.M)
        self.assertEqual([n for n in set(names) if names.count(n) > 1], [])  # the later one would silently win
        for gone in (b"Rebuild PDFs", b"Use this page for CV", b"Remember answers", b"ai-app-lang", b"ai-app-model"):
            self.assertNotIn(gone, app_js)

    def test_status_shows_steps_and_ready_report(self):
        self.use_claude("import json, sys, time\n"
                        "print('STAGE: Reading the job ad', flush=True)\n"
                        "print('STAGE: Filling the form', flush=True)\n"
                        "print('READY: ' + json.dumps({'message': 'Application filled', 'filled': [], 'left': [],"
                        " 'folder': 'x'}), flush=True)\n"
                        "time.sleep(30)\n")
        jobs = self.get("/api/jobs?min_score=0")["jobs"]
        self.assertTrue(self.post("/api/job/generate", {"id": jobs[0]["id"], "description": ""})["started"])
        for _ in range(100):
            status = self.get(f"/api/job/generate/status?id={jobs[0]['id']}")
            if status.get("ready"):
                break
            time.sleep(0.05)
        self.assertTrue(status["running"])
        self.assertEqual(status["stage"], "Filling the form")
        self.assertEqual(status["ready"]["message"], "Application filled")
        # a run that waits for the user's Submit keeps its window (it watches for the thank-you page there): with one
        # window the next run waits in line until the user submits or clicks "Stop waiting for Submit"
        cfg = yaml.safe_load(open(self.cfg_path, encoding="utf-8"))
        cfg["applier"]["browser_windows"] = 1
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            yaml.safe_dump(cfg, f, sort_keys=False, allow_unicode=True)
        self.assertEqual(self.post("/api/job/generate", {"id": jobs[1]["id"], "description": "B"})["queued"], 1)
        self.assertTrue(self.get(f"/api/job/generate/status?id={jobs[0]['id']}")["running"])
        self.assertTrue(self.post("/api/job/generate/cancel", {"id": jobs[0]["id"]})["cancelled"])
        self.wait_status(jobs[1]["id"], lambda s: s.get("window") == 1)
        self.post("/api/job/generate/cancel", {"id": jobs[1]["id"]})

    def test_application_file_rejects_other_names(self):
        jid = self.get("/api/jobs?min_score=0")["jobs"][0]["id"]
        self.make_application(jid)
        for name in ("content", "../config", "cv.pdf", ""):
            with self.assertRaises(urllib.error.HTTPError) as err:
                self.raw(f"/api/application/file?id={jid}&name={name}")
            self.assertEqual(err.exception.code, 404)

    # ------------------------------------------------------------------ part 2: HIRETRON browser
    def test_browser_open_uses_apply_url(self):
        jid = self.get("/api/jobs?min_score=0")["jobs"][0]["id"]
        detail = self.get(f"/api/job?id={jid}")
        self.assertEqual(self.post("/api/browser/open", {"id": jid})["opened"],
                         detail.get("apply_url") or detail["url"])
        self.assertEqual(self.actions.opened, [detail.get("apply_url") or detail["url"]])

    def test_use_page_saves_and_starts(self):
        self.use_claude("print('application: done')\n")
        jid = self.get("/api/jobs?min_score=0")["jobs"][0]["id"]
        self.actions.text = "Too short."
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.post("/api/job/use-page", {"id": jid})
        self.assertEqual(err.exception.code, 400)
        self.assertIn("This page has little text: open the full job ad first",
                      json.loads(err.exception.read())["error"])
        self.actions.text = "Full ad. " * 100
        self.assertTrue(self.post("/api/job/use-page", {"id": jid})["started"])
        self.assertEqual(self.wait_generate(jid)["exit_code"], 0)
        self.assertEqual(self.get(f"/api/job?id={jid}")["description"], ("Full ad. " * 100).strip())

    # ------------------------------------------------------------------ Manual apply (a pasted job link)
    def manual_jobs(self):
        return DB(os.path.join(self.dir, "t.db")).con.execute(
            "SELECT id, title, company, location, status, url FROM jobs WHERE source='manual'").fetchall()

    def test_manual_apply_asks_only_for_what_the_page_lacks(self):
        self.use_claude("import sys\nprint(' '.join(sys.argv[1:]))\nprint('application: done')\n")
        url = "https://careers.beta.example/jobs/42?utm_source=newsletter"
        self.actions.text = "Please log in to see this job."
        need = self.post("/api/job/manual", {"url": url})
        self.assertEqual(need["need"], ["description", "title", "company"])
        self.assertEqual(need["title"], "QA Engineer - Acme")                 # the page title as a suggestion
        self.assertIn("does not show the job ad", need["reason"])
        self.assertEqual(self.manual_jobs(), [])                              # nothing saved yet
        started = self.post("/api/job/manual", {"url": url, "title": "Software Tester", "company": "Beta GmbH",
                                                "description": "Full ad. " * 100})
        self.assertTrue(started["started"])
        self.assertEqual(self.wait_generate(started["job_id"])["exit_code"], 0)
        self.assertEqual(len(self.actions.opened), 1)                         # all three given: page not read again
        [row] = self.manual_jobs()
        self.assertEqual((row["id"], row["title"], row["company"], row["status"], row["url"]),
                         (started["job_id"], "Software Tester", "Beta GmbH", "interested",
                          "https://careers.beta.example/jobs/42"))
        log = open(os.path.join(self.dir, "data", f"ai_application_{row['id']}.log"), encoding="utf-8").read()
        self.assertIn(f"apply {row['id']} --profile-dir", log)

    def test_manual_apply_reads_job_posting_data_and_reuses_a_known_link(self):
        self.use_claude("print('application: done')\n")
        self.actions.text = "Menu"
        self.actions.ld = [json.dumps({"@type": "JobPosting", "title": "QA Engineer (m/w/d)",
                                       "hiringOrganization": {"name": "Acme GmbH"},
                                       "jobLocation": {"address": {"addressLocality": "Berlin"}},
                                       "description": "<p>" + "We test with Playwright. " * 20 + "</p>"})]
        url = "https://jobs.example/acme/7"
        first = self.post("/api/job/manual", {"url": url})
        self.assertTrue(first["started"])
        self.wait_generate(first["job_id"])
        job = self.get(f"/api/job?id={first['job_id']}")
        self.assertEqual((job["title"], job["company"], job["location"], job["sources"]),
                         ("QA Engineer (m/w/d)", "Acme GmbH", "Berlin", "manual"))
        self.assertTrue(job["description"].startswith("We test with Playwright."))
        again = self.post("/api/job/manual", {"url": url + "/"})
        self.assertEqual(again["job_id"], first["job_id"])                    # same job, no second row
        self.wait_generate(first["job_id"])
        self.assertEqual(len(self.manual_jobs()), 1)

    def test_manual_apply_page_lists_the_jobs_added_by_link(self):
        self.use_claude("print('application: done')\n")
        self.assertEqual(self.get("/api/manual-jobs")["jobs"], [])
        fetched = self.get("/api/jobs?min_score=0")["jobs"][0]                # a job a source found
        self.assertEqual(self.post("/api/job/manual", {"url": fetched["url"]})["job_id"], fetched["id"])
        self.wait_generate(fetched["id"])
        self.actions.text = "Menu"
        self.actions.ld = [json.dumps({"@type": "JobPosting", "title": "Werkstudent QA (m/w/d)",
                                       "hiringOrganization": {"name": "Acme GmbH"},
                                       "description": "We test with Playwright. " * 20})]
        new = self.post("/api/job/manual", {"url": "https://jobs.example/acme/8"})
        self.wait_generate(new["job_id"])
        listed = self.get("/api/manual-jobs")["jobs"]
        self.assertEqual([j["id"] for j in listed], [new["job_id"], fetched["id"]])  # newest first, students too
        self.assertIn("manual", listed[1]["sources"].split(","))

    def test_job_list_says_how_many_applied(self):
        self._add_job("QA Engineer Early", url="https://x/early", applicants="Be an early applicant")
        self._add_job("QA Engineer Busy", url="https://x/busy", applicants="Over 200 applicants")
        jobs = {j["title"]: j for j in self.get("/api/jobs?status=all")["jobs"]}
        self.assertEqual((jobs["QA Engineer Early"]["applicants"], jobs["QA Engineer Early"]["applicants_level"]),
                         ("Be an early applicant", "few"))
        self.assertEqual(jobs["QA Engineer Busy"]["applicants_level"], "many")
        self.assertEqual((jobs["Software Tester"]["applicants"], jobs["Software Tester"]["applicants_level"]),
                         ("", ""))

    def test_manual_apply_needs_a_web_link(self):
        for url in ("", "jobs.example/1", "file:///C:/x.html"):
            with self.assertRaises(urllib.error.HTTPError) as err:
                self.post("/api/job/manual", {"url": url})
            self.assertEqual(err.exception.code, 400)

    def test_fill_and_remember_endpoints(self):
        jid = self.get("/api/jobs?min_score=0")["jobs"][0]["id"]
        self.assertEqual(self.post("/api/application/fill", {"id": jid})["filled"][0]["label"], "First name")
        self.assertEqual(self.post("/api/application/remember", {"id": jid, "include_sensitive": True}),
                         {"saved": 2})
        self.assertEqual([c[0] for c in self.actions.calls], ["fill", "remember"])
        self.assertTrue(self.actions.calls[1][1])
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.post("/api/application/open-folder", {"id": jid})
        self.assertEqual(err.exception.code, 404)
        self.make_application(jid)
        self.assertTrue(self.post("/api/application/open-folder", {"id": jid})["opened"])
        self.assertEqual(self.actions.calls[-1][0], "folder")

    def test_browser_error_is_400(self):
        self.actions.page_error = "Open the HIRETRON browser first"
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.get("/api/browser/page")
        self.assertEqual(err.exception.code, 400)
        self.assertIn("Open the HIRETRON browser first", json.loads(err.exception.read())["error"])
        self.actions.page_error = None
        self.assertEqual(self.get("/api/browser/page")["title"], "QA Engineer - Acme")


    def wait_rank(self):
        for _ in range(200):
            s = self.get("/api/rank")
            if not s["running"] and s["finished"]:
                return s
            time.sleep(0.05)
        self.fail("ranking did not finish")

    def set_ranking(self, **values):
        cfg = yaml.safe_load(open(self.cfg_path, encoding="utf-8"))
        cfg["ranking"].update(values)
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            yaml.safe_dump(cfg, f, sort_keys=False, allow_unicode=True)

    def test_ai_sort_and_hide(self):
        cfg = yaml.safe_load(open(self.cfg_path, encoding="utf-8"))
        db = DB(cfg["db_path"])
        ids = {}
        for name, posted, qa, german in [("A", "2026-12-02", "yes", "required"), ("B", "2026-12-01", "yes", "none"),
                                         ("C", "2026-12-02", "yes", "nice"), ("D", "2026-12-02", "no", "none"),
                                         ("E", "2026-12-02", None, None)]:
            ids[name] = add_job(db, f"Job {name}", posted)
            if qa:
                db.con.execute("UPDATE jobs SET ai_qa=?, ai_german=?, ai_fit=70, ai_reason='r', ai_at='x' WHERE id=?",
                               (qa, german, ids[name]))
        db.commit()
        jobs = self.get("/api/jobs?status=all&sort=ai&ai_hide_nonqa=1")["jobs"]
        mine = [j["id"] for j in jobs if j["id"] in ids.values()]  # setUp's unranked English OK job sorts with B
        self.assertEqual(mine, [ids["B"], ids["C"], ids["A"], ids["E"]])   # E: not ranked, language unclear
        self.assertNotIn(ids["D"], [j["id"] for j in jobs])
        self.assertEqual(jobs[0]["ai_qa"], "yes")
        self.assertEqual(jobs[0]["ai_fit"], 70)
        jobs = self.get("/api/jobs?status=all&sort=ai")["jobs"]
        self.assertEqual(jobs[-1]["id"], ids["D"])

    def _cloud_snapshot_with(self, company):
        """A cloud snapshot (sync.url = a local file) holding one new job at `company`."""
        cloud = DB(os.path.join(self.dir, "cloud.db"))
        cfg = yaml.safe_load(open(self.cfg_path, encoding="utf-8"))
        j = scoring.enrich(Job(source="adzuna", title="QA Automation Engineer (m/w/d)", company=company,
                               location="Berlin", url="https://x/fresh", description="English is our working language."),
                           cfg)
        cloud.upsert(j, "https://x/fresh", "fresh", "2026-01-01T00:00:00")
        snap = os.path.join(self.dir, "jobs.db.gz")
        cloud.snapshot(snap)
        cloud.con.close()
        self._set_sync(snap)

    def test_open_dashboard_merges_new_cloud_jobs_and_ranks_them(self):
        """No run needed: the open dashboard pulls the cloud run's new jobs and the AI ranks them right away."""
        self.set_ranking(auto_after_run=True)
        self._cloud_snapshot_with("Fresh GmbH")
        self.srv.cloud.check()
        sync = self.get("/api/run")["sync"]
        self.assertEqual(sync["new"], 1)
        self.assertTrue(sync["merged"])
        self.assertEqual(self.wait_rank()["pending"], 0)
        fresh = [j for j in self.get("/api/jobs?status=all")["jobs"] if j["company"] == "Fresh GmbH"]
        self.assertEqual(fresh[0]["ai_qa"], "yes")
        merged = sync["merged"]
        self.srv.cloud.check()                                     # nothing new: the page does not reload
        self.assertEqual(self.get("/api/run")["sync"]["merged"], merged)

    def test_page_is_told_when_the_cloud_stopped_saving(self):
        """Dec 2026: the cloud file was over GitHub's limit, 19 runs were lost and the page only looked quiet."""
        def cloud_run(hours_ago):
            cloud = DB(os.path.join(self.dir, "cloud.db"))
            at = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours_ago)).isoformat(timespec="seconds")
            cloud.add_run(at, at, "all", False, 5, 0, "")
            snap = os.path.join(self.dir, "jobs.db.gz")
            cloud.snapshot(snap)
            cloud.con.close()
            self._set_sync(snap)
            self.srv.cloud.check()
            return at, self.get("/api/run")["sync"]
        self.assertFalse(self.get("/api/run")["sync"]["late"])     # not checked yet: nothing known
        at, sync = cloud_run(7)
        self.assertEqual((sync["late"], sync["saved"]), (True, at))
        self.srv.cloud.state["checked"] = "2026-01-01T00:00:00+00:00"  # the PC slept since: the next check decides
        self.assertFalse(self.get("/api/run")["sync"]["late"])
        self.assertFalse(cloud_run(1)[1]["late"])
        self._set_sync(os.path.join(self.dir, "missing.db.gz"))    # GitHub not reached: nothing known either
        self.srv.cloud.check()
        self.assertFalse(self.get("/api/run")["sync"]["late"])

    def test_newest_search_counts_the_cloud_and_this_pc(self):
        """Dec 2026: the header said "Finished Dec 25" (this PC's last run) while the cloud had searched all night."""
        self.assertIsNone(self.get("/api/run")["last_search"])
        db = DB(os.path.join(self.dir, "t.db"))
        db.add_run("2026-12-27T01:17:00+00:00", "2026-12-27T01:26:00+00:00", "all", False, 5, 0, "")  # the cloud
        db.add_run("2026-12-25T14:45:00+00:00", "2026-12-25T14:48:00+00:00", "all", False, 5, 0, "")  # here, merged later
        db.add_run("2026-12-27T02:00:00+00:00", "2026-12-27T02:01:00+00:00", "all", True, 5, 0, "")   # a dry run
        db.commit()
        self.assertEqual(self.get("/api/run")["last_search"], "2026-12-27T01:26:00+00:00")

    def test_new_jobs_since_the_last_launch(self):
        from jobhunter.web import visit
        db = DB(os.path.join(self.dir, "t.db"))
        at = lambda hour, minute=0: f"2026-12-26T{hour:02d}:{minute:02d}:00+00:00"  # noqa: E731
        ok = {"ai_german": "none", "ai_qa": "yes", "ai_fit": 70, "posted": dt.date.today().isoformat()}
        number = iter(range(100))

        def arrive(**fields):
            n = next(number)
            db.upsert(Job(source=fields.pop("source", "arbeitnow"), title=f"Job {n}", company=f"New {n}", url=f"https://n/{n}"),
                      f"https://n/{n}", f"n{n}", at(0))
            db.con.execute(f"UPDATE jobs SET {', '.join(k + '=?' for k in fields)} WHERE url=?",
                           (*fields.values(), f"https://n/{n}"))
            db.commit()
        self.assertEqual(visit(db, at(8)), {"since": "", "new": 0, "review": 0})   # the first launch ever
        arrive(**ok)                                                             # seen: the page was open
        visit(db, at(8, 20))
        arrive(**ok)                                                             # these came after the last look
        arrive(ai_german="required", ai_qa="yes")
        arrive(ai_german="none", ai_qa="no")
        now = {"since": at(8, 20), "new": 3, "review": 1}
        self.assertEqual(visit(db, at(12)), now)
        self.assertEqual(visit(db, at(12, 5)), now)                              # a reload is not a launch
        arrive(**ok)                                                             # comes in while the page is open
        self.assertEqual(visit(db, at(12, 25)), {"since": at(8, 20), "new": 4, "review": 2})
        self.assertEqual(visit(db, at(12, 50)), {"since": at(8, 20), "new": 4, "review": 2})
        self.assertEqual(visit(db, at(13, 20)), {"since": at(12, 50), "new": 0, "review": 0})
        arrive(source="email", status="applied", applied_at=at(13))              # not found by a search
        arrive(source="manual", status="interested")
        arrive(**ok, seniority="working_student")                                # not in the job lists either
        arrive(**ok, closed=1)
        self.assertEqual(visit(db, at(20)), {"since": at(13, 20), "new": 0, "review": 0})
        db.clear()
        db.commit()
        self.assertEqual(visit(db, at(23)), {"since": "", "new": 0, "review": 0})

    def test_looking_at_the_page_counts_as_a_visit(self):
        self.assertEqual(self.post("/api/visit", {}), {"since": "", "new": 0, "review": 0})
        db = DB(os.path.join(self.dir, "t.db"))
        seen = json.loads(db.meta_get("visit"))
        db.meta_set("visit", json.dumps({**seen, "seen": "2026-12-20T10:00:00+00:00", "top": 0}))
        db.commit()
        self.assertEqual(self.post("/api/visit", {}), {"since": "2026-12-20T10:00:00+00:00", "new": 2, "review": 0})  # both are old

    def test_link_to_the_cloud_runs_on_github(self):
        from jobhunter.web import cloud_page
        self.assertEqual(cloud_page("https://raw.githubusercontent.com/some-one/my.repo/data/jobs.db.gz"),
                         "https://github.com/some-one/my.repo/actions")
        self.assertEqual(cloud_page("D:/copy/jobs.db.gz"), "")
        self.assertEqual(cloud_page(None), "")

    def test_open_dashboard_ranks_waiting_jobs_only_when_auto_is_on(self):
        self.srv.cloud.check()                                     # auto_after_run off (setUp): nothing starts
        time.sleep(0.2)
        self.assertIsNone(self.get("/api/rank")["started"])
        self.set_ranking(auto_after_run=True)
        self.srv.cloud.check()                                     # no sync.url: still ranks the waiting jobs
        self.assertEqual(self.wait_rank()["pending"], 0)

    def test_ai_sort_keeps_fresh_unranked_english_jobs_up_front(self):
        """Jobs the AI has not ranked yet but the rules call English OK sort with the best by date, so new jobs
        never sink below old ones while they wait for the ranking."""
        cfg = yaml.safe_load(open(self.cfg_path, encoding="utf-8"))
        db = DB(cfg["db_path"])
        old = add_job(db, "Ranked old", "2026-12-01")
        fresh = add_job(db, "Fresh not ranked", "2026-12-12")
        unclear = add_job(db, "Fresh language unclear", "2026-12-12")
        db.con.execute("UPDATE jobs SET ai_qa='yes', ai_german='none', ai_fit=90, english_ok=1 WHERE id=?", (old,))
        db.con.execute("UPDATE jobs SET english_ok=1 WHERE id=?", (fresh,))
        db.commit()
        ids = [j["id"] for j in self.get("/api/jobs?status=all&sort=ai")["jobs"]]
        self.assertLess(ids.index(fresh), ids.index(old))
        self.assertLess(ids.index(old), ids.index(unclear))

    def test_rank_api_start_status(self):
        self.assertEqual(self.get("/api/rank")["pending"], 2)
        self.assertTrue(self.post("/api/rank", {})["started"])
        s = self.wait_rank()
        self.assertEqual((s["ranked"], s["pending"], s["error"]), (2, 0, ""))
        self.assertTrue(all(j["ai_qa"] == "yes" for j in self.get("/api/jobs?status=all&sort=ai")["jobs"]))

    def test_rank_api_refuses_when_off(self):
        self.set_ranking(enabled=False)
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.post("/api/rank", {})
        self.assertEqual(err.exception.code, 409)

    def test_ranking_starts_after_run(self):
        self.set_ranking(auto_after_run=True)
        self.post("/api/run", {"sources": ["arbeitnow"], "force": True})
        self.wait_run()
        s = self.wait_rank()
        self.assertGreaterEqual(s["ranked"], 3)
        self.assertEqual(s["pending"], 0)

    def test_no_ranking_after_dry_run(self):
        self.set_ranking(auto_after_run=True)
        self.post("/api/run", {"sources": ["arbeitnow"], "force": True, "dry_run": True})
        self.wait_run()
        time.sleep(0.3)
        self.assertEqual(self.fake_rank.requests, [])
        self.assertIsNone(self.get("/api/rank")["started"])

    def test_run_button_fetches_and_records_history(self):
        self.assertTrue(self.post("/api/run", {"sources": ["arbeitnow"], "force": True})["started"])
        s = self.wait_run()
        self.assertEqual(s["error"], "")
        self.assertEqual(s["result"]["new"], 1)
        self.assertTrue(any("arbeitnow" in line for line in s["log"]))
        d = self.get("/api/jobs?status=all&min_score=0&last_run=1")
        self.assertEqual([j["title"] for j in d["jobs"]], ["QA Automation Engineer"])
        self.assertEqual(len(self.get("/api/stats")["runs"]), 1)
        review = self.get("/api/filter-rejected")
        self.assertEqual(review["total"], 1)
        self.assertEqual(review["jobs"][0]["title"], "Bäcker")
        self.assertIn("matching QA/testing", review["jobs"][0]["reason"])
        filtered_export = self.raw("/api/filter-rejected.csv")
        self.assertIn("text/csv", filtered_export.headers["Content-Type"])
        self.assertIn("filter-review.csv", filtered_export.headers["Content-Disposition"])
        self.assertIn("Bäcker".encode("utf-8"), filtered_export.read())
        searched = self.raw("/api/filter-rejected.csv?q=nomatch").read().decode("utf-8-sig")
        self.assertEqual(len(searched.strip().splitlines()), 1)   # header only: the export uses the page search

    def test_run_with_size_records_it(self):
        self.post("/api/run", {"sources": ["arbeitnow"], "force": True, "size": "3d"})
        self.wait_run()
        self.assertEqual(self.get("/api/stats")["runs"][0]["size"], "3d")

    def test_unknown_size_refused(self):
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.post("/api/run", {"size": "2w"})
        self.assertEqual(e.exception.code, 400)

    def test_dry_run_saves_nothing(self):
        self.post("/api/run", {"sources": ["arbeitnow"], "force": True, "dry_run": True})
        s = self.wait_run()
        self.assertEqual(len(s["result"]["preview"]), 1)
        self.assertEqual(self.get("/api/jobs?status=all&min_score=0")["total"], 2)

    def test_config_save_keeps_comments_and_rescores(self):
        old = lambda: next(j for j in self.get("/api/jobs?status=all&min_score=0")["jobs"] if j["company"] == "Old")
        before = old()["score"]
        out = self.post("/api/config", {"config": {"language": {"extra_ok_patterns": ["wir suchen dich"]}},
                                        "rescore": True})
        self.assertTrue(out["saved"])
        self.assertEqual(out["rescored"], 2)
        self.assertEqual(self.get("/api/config")["config"]["language"]["extra_ok_patterns"], ["wir suchen dich"])
        self.assertGreater(old()["score"], before)
        with self.assertRaises(urllib.error.HTTPError):  # invalid regex is refused
            self.post("/api/config", {"config": {"filters": {"exclude_title_regex": ["(unclosed"]}}})

    def test_exclusion_hides_stored_jobs(self):
        self.post("/api/config", {"config": {"filters": {"exclude_company_regex": ["^Old$"]}}, "rescore": True})
        self.assertEqual(self.get("/api/jobs?status=all&min_score=0")["total"], 1)

    def test_language_lab_uses_unsaved_settings(self):
        body = {"title": "QA Engineer", "description": "Deutsch in Wort und Schrift. We are a team and you will work with us."}
        self.assertNotEqual(self.post("/api/lab", body)["german_required"], "required")
        body["config"] = {"language": {"extra_required_patterns": ["Deutsch in Wort und Schrift"]}}
        r = self.post("/api/lab", body)
        self.assertEqual(r["german_required"], "required")
        self.assertTrue(any("German required" in w for w, _ in r["breakdown"]))

    def test_env_keys_written(self):
        self.post("/api/env", {"env": {"ADZUNA_APP_ID": "abc", "EVIL": "x"}})
        text = open(self.env).read()
        self.assertIn("ADZUNA_APP_ID=abc", text)
        self.assertNotIn("EVIL", text)
        self.assertTrue(self.get("/api/config")["env"]["ADZUNA_APP_ID"])
        os.environ.pop("ADZUNA_APP_ID", None)

    def test_cross_site_post_refused(self):
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.post("/api/rescore", {}, {"Origin": "https://evil.example"})
        self.assertEqual(e.exception.code, 403)

    def test_companies_validation(self):
        with self.assertRaises(urllib.error.HTTPError):
            self.post("/api/companies", {"text": "companies:\n  - {name: X}\n"})

    def test_saving_companies_keeps_the_top_list(self):
        """companies/top.yaml shares the folder with the ATS lists: saving the company list must not empty it."""
        folder = os.path.join(self.dir, "companies")
        os.makedirs(folder)
        top = os.path.join(folder, "top.yaml")
        with open(top, "w", encoding="utf-8") as f:
            f.write("top: [SAP]\nnot_top: []\n")
        with open(os.path.join(folder, "lever.yaml"), "w", encoding="utf-8") as f:
            f.write("companies:\n  - {name: L, ats: lever, slug: l}\n")
        cfg = yaml.safe_load(open(self.cfg_path, encoding="utf-8"))
        for name, opts in cfg["sources"].items():
            if name.startswith("ats_"):
                opts["companies_file"] = folder
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            yaml.safe_dump(cfg, f, sort_keys=False, allow_unicode=True)
        self.post("/api/companies", {"text": "companies:\n  - {name: G, ats: greenhouse, slug: g}\n"})
        self.assertEqual(open(top, encoding="utf-8").read(), "top: [SAP]\nnot_top: []\n")
        self.assertIn("slug: g", open(os.path.join(folder, "greenhouse.yaml"), encoding="utf-8").read())
        self.assertEqual(open(os.path.join(folder, "lever.yaml"), encoding="utf-8").read(), "companies: []\n")

    def test_profile_is_saved_as_one_and_can_go_back(self):
        state = self.get("/api/profile")
        self.assertEqual((state["profiles"]["personal_information"], state["earlier"]), ({"first_name": "Test"}, []))
        mine = {**state["profiles"], "personal_information": {"first_name": "Updated", "custom": ["item"]}}
        saved = self.post("/api/profile", {"profiles": mine, "version": state["version"]})
        self.assertEqual(saved["profiles"]["personal_information"], {"first_name": "Updated", "custom": ["item"]})
        with open(os.path.join(self.application_profile_dir, "personal_information.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"first_name": "Updated", "custom": ["item"]})
        with self.assertRaises(urllib.error.HTTPError) as e:  # a page opened before that save
            self.post("/api/profile", {"profiles": state["profiles"], "version": state["version"]})
        self.assertEqual((e.exception.code, "Reload" in json.load(e.exception)["error"]), (409, True))
        for bad in ({}, {**mine, "personal_information": []}, {**mine, "extra": {}}):
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.post("/api/profile", {"profiles": bad, "version": saved["version"]})
            self.assertEqual(e.exception.code, 400)
        back = self.post("/api/profile/back", {"id": saved["earlier"][0]["id"]})
        self.assertEqual(back["profiles"]["personal_information"], {"first_name": "Test"})
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.post("/api/profile/back", {"id": "../.."})
        self.assertEqual(e.exception.code, 400)

    def upload(self, name, data):
        return self.post("/api/profile/cv", {"name": name, "data": base64.b64encode(data).decode()})

    CV_TEX = rb"""
\section{Profile}
QA Automation Engineer.
\section{Skills}
Test Automation & \begin{cvbullets}\item Playwright | Python\end{cvbullets}
Spoken Languages & \begin{cvbullets}\item English (C2) | German (B1)\end{cvbullets}
"""

    def test_a_cv_file_shows_its_changes_and_saves_the_ticked_ones(self):
        found = self.upload("cv.tex", self.CV_TEX)["changes"]
        self.assertEqual([(c["what"], c["after"], c["ticked"]) for c in found],
                         [("Profile text", "QA Automation Engineer.", True),
                          ("Skill group", "Test Automation: Playwright, Python", True),
                          ("Language", "English, C2", True), ("Language", "German, B1", True)])
        self.assertNotIn("ops", found[0])
        self.assertNotIn("summary", self.get("/api/profile")["profiles"]["experience_data"])  # nothing saved yet
        state = self.post("/api/profile/cv/use", {"ids": [0, 2]})
        self.assertEqual(state["profiles"]["experience_data"], {"summary": "QA Automation Engineer.", "skills": []})
        self.assertEqual(state["profiles"]["profile_data"]["languages"], [{"language": "English", "proficiency": "C2"}])
        with self.assertRaises(urllib.error.HTTPError) as e:  # used up: the places in the profile are others now
            self.post("/api/profile/cv/use", {"ids": [1]})
        self.assertEqual(e.exception.code, 400)

    def test_a_cv_compared_with_an_older_profile_is_not_used(self):
        self.upload("cv.tex", self.CV_TEX)
        state = self.get("/api/profile")
        state["profiles"]["personal_information"]["city"] = "Berlin"
        self.post("/api/profile", state)
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.post("/api/profile/cv/use", {"ids": [0]})
        self.assertEqual(e.exception.code, 409)

    def test_a_cv_that_cannot_be_read_says_why(self):
        for name, data, words in (("cv.docx", b"PK", "PDF or LaTeX"), ("cv.tex", b"hello", "as a PDF"),
                                  ("cv.pdf", b"broken", "cannot read")):
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.upload(name, data)
            self.assertEqual(e.exception.code, 400)
            self.assertIn(words, json.load(e.exception)["error"])
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.post("/api/profile/cv", {"name": "cv.tex", "data": "***"})
        self.assertEqual(e.exception.code, 400)

    def test_clear_database_endpoint(self):
        cfg = yaml.safe_load(open(self.cfg_path, encoding="utf-8"))
        db = DB(cfg["db_path"])
        db.reject("https://x/rejected")
        db.save_filter_reject(
            Job(source="arbeitnow", title="Chef", company="Cafe", url="https://x/rej"),
            "https://x/rej",
            "2026-01-01T00:00:00+00:00",
            "title",
        )
        db.add_run("2026-01-01T00:00:00+00:00", "2026-01-01T00:01:00+00:00", "arbeitnow", False, 5, 2, "")
        db.meta_set("last_run_ts", "2026-01-01T00:00:00+00:00")
        db.commit()

        out = self.post("/api/db/clear", {})
        self.assertEqual(out["cleared"]["jobs"], 2)
        self.assertEqual(out["cleared"]["rejected"], 1)
        self.assertEqual(out["cleared"]["relevance_rejects"], 1)
        self.assertEqual(out["cleared"]["runs"], 1)
        self.assertEqual(self.get("/api/jobs")["total"], 0)
        self.assertEqual(self.get("/api/filter-rejected")["total"], 0)
        self.assertEqual(self.get("/api/stats")["runs"], [])
        self.assertIsNone(self.get("/api/stats")["last_run_ts"])

        self.srv.runner.state["running"] = True
        try:
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.post("/api/db/clear", {})
            self.assertEqual(e.exception.code, 409)
        finally:
            self.srv.runner.state["running"] = False


    # ---------------------------------------------------------------- Pipeline (Outlook mail)
    def _pipeline_jobs(self):
        db = DB(yaml.safe_load(open(self.cfg_path, encoding="utf-8"))["db_path"])
        ids = {}
        for title, status in (("Sent", "applied"), ("Talking", "interview"), ("Won", "offer"), ("Lost", "rejected"),
                              ("Not a fit", "rejected"), ("Fresh", "new")):
            cur = db.con.execute("INSERT INTO jobs(url_key, title, company, status, first_seen, sources) "
                                 "VALUES(?,?,?,?,?,?)", (f"https://p/{title}", title, "Acme", status,
                                                         "2026-12-01T08:00:00+00:00", "arbeitnow"))
            ids[title] = cur.lastrowid
        db.con.execute("UPDATE jobs SET applied_at='2026-12-02T00:00:00+00:00' WHERE id IN (?,?,?,?)",
                       (ids["Sent"], ids["Talking"], ids["Won"], ids["Lost"]))
        base = {"sender": "hr@acme.de", "company": "Acme", "title": "", "summary": "", "next_step": "",
                "location": "", "contact": "", "deadline": "", "web_link": "", "checked_at": ""}
        db.save_mail_event({**base, "message_id": "m1", "job_id": ids["Talking"], "kind": "confirmation",
                            "received": "2026-12-03T10:00:00Z", "subject": "Thanks", "event_at": ""})
        db.save_mail_event({**base, "message_id": "m2", "job_id": ids["Talking"], "kind": "interview",
                            "received": "2026-12-20T10:00:00Z", "subject": "Interview",
                            "event_at": "2099-01-07T14:00:00+01:00", "location": "Teams"})
        db.commit()
        db.con.close()
        return ids

    def test_pipeline_shows_each_application_in_its_stage_with_its_emails(self):
        ids = self._pipeline_jobs()
        d = self.get("/api/pipeline")
        cols = {k: [j["id"] for j in v] for k, v in d["columns"].items()}
        self.assertEqual(cols, {"applied": [ids["Sent"]], "interview": [ids["Talking"]], "offer": [ids["Won"]],
                                "rejected": [ids["Lost"]]})
        card = d["columns"]["interview"][0]
        self.assertEqual([e["message_id"] for e in card["emails"]], ["m2", "m1"])
        self.assertEqual(card["next_event"]["event_at"], "2099-01-07T14:00:00+01:00")
        self.assertTrue(card["confirmed"])
        self.assertFalse(d["columns"]["applied"][0]["confirmed"])
        self.assertIn("mail", d)
        self.assertEqual(d["unmatched"], [])

    def test_a_task_is_done_and_a_date_changed_from_the_card(self):
        ids = self._pipeline_jobs()
        db = DB(os.path.join(self.dir, "t.db"))
        db.save_mail_event({"message_id": "m3", "job_id": ids["Sent"], "received": "2026-12-21T10:00:00Z", "kind": "update",
                            "next_step": "Send the form", "link": "https://form.example/1"})
        db.commit()
        db.con.close()

        def card(title):
            d = self.get(f"/api/job?id={ids[title]}")
            stage = next(j for v in self.get("/api/pipeline")["columns"].values() for j in v if j["id"] == ids[title])
            self.assertEqual((d["next_event"], d["tasks"]), (stage["next_event"], stage["tasks"]))  # panel and tile agree
            return d["status"], (d["next_event"] or {}).get("event_at"), [t["next_step"] for t in d["tasks"]]
        self.assertEqual(card("Sent"), ("applied", None, ["Send the form"]))
        undo = self.post("/api/job/task", {"message_id": "m3"})["before"]
        self.assertEqual(card("Sent")[2], [])
        self.post("/api/status", {"restore": undo})
        self.assertEqual(card("Sent")[2], ["Send the form"])

        undo = self.post("/api/job/date", {"id": ids["Sent"], "at": "2099-01-09T10:00", "link": "https://z.example/1"})["before"]
        status, at, _ = card("Sent")
        self.assertEqual((status, dt.datetime.fromisoformat(at)), ("interview", dt.datetime(2099, 1, 9, 10).astimezone()))
        self.post("/api/status", {"restore": undo})
        self.assertEqual(card("Sent")[:2], ("applied", None))
        self.post("/api/job/date", {"id": ids["Talking"], "at": ""})  # no date any more
        self.assertEqual(card("Talking")[:2], ("interview", None))
        for bad in ({"id": ids["Sent"], "at": "soon"}, {"id": ids["Fresh"], "at": "2099-01-09T10:00"},
                    {"id": ids["Sent"], "at": "2099-01-09T10:00", "link": "javascript:alert(1)"}):
            with self.assertRaises(urllib.error.HTTPError, msg=bad):
                self.post("/api/job/date", bad)

    def test_your_own_emails_are_not_a_reply_from_the_employer(self):
        ids = self._pipeline_jobs()
        db = DB(os.path.join(self.dir, "t.db"))
        db.save_mail_event({"message_id": "m3", "job_id": ids["Sent"], "received": "2026-12-21T10:00:00Z", "kind": "my_reply"})
        db.commit()
        db.con.close()
        cols = self.get("/api/pipeline")["columns"]
        self.assertEqual((cols["applied"][0]["confirmed"], cols["interview"][0]["confirmed"]), (False, True))

    def test_check_mail_now_reads_the_mail_and_moves_the_card(self):
        ids = self._pipeline_jobs()
        self.fake_mail.emails = [mail("m9", "offer", ids["Sent"])]
        self.assertTrue(self.post("/api/mail/check", {})["started"])
        for _ in range(200):
            s = self.get("/api/mail")
            if not s["running"] and s["finished"]:
                break
            time.sleep(0.05)
        self.assertEqual((s["error"], s["moved"]), ("", 1))
        self.assertEqual([j["id"] for j in self.get("/api/pipeline")["columns"]["offer"]],
                         sorted([ids["Won"], ids["Sent"]], reverse=True))
        self.assertTrue(self.fake_mail.calls[0]["connectors"])

    def test_check_mail_now_is_refused_when_mail_checks_are_off(self):
        cfg = yaml.safe_load(open(self.cfg_path, encoding="utf-8"))
        cfg["mail"] = {"enabled": False}
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            yaml.safe_dump(cfg, f, sort_keys=False, allow_unicode=True)
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.post("/api/mail/check", {})
        self.assertEqual(e.exception.code, 409)
        self.assertEqual(self.fake_mail.calls, [])


if __name__ == "__main__":
    unittest.main()
