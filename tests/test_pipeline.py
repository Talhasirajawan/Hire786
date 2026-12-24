import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

import yaml

from jobhunter import pipeline
from jobhunter.core import Job
from jobhunter.db import DB

CFG = yaml.safe_load(open("config.yaml", encoding="utf-8"))
NOW = datetime(2026, 11, 18, 12, tzinfo=timezone.utc)


def fake_source(jobs=None, boom=False):
    def fetch(cfg, http, ctx):
        if boom:
            raise RuntimeError("API down")
        yield from jobs
    return SimpleNamespace(fetch=fetch)


JOBS = lambda: [
    Job(source="fake", title="QA Automation Engineer (m/w/d)", company="Acme GmbH", url="https://x/1",
        location="Berlin", description="Join our team. You will write Playwright tests. English is our working language."),
    Job(source="fake", title="QA Automation Engineer (f/m/x)", company="ACME", url="https://y/9", location="Berlin"),
    Job(source="fake", title="Bäcker (m/w/d)", company="Brot AG", url="https://x/2"),            # irrelevant title
    Job(source="fake", title="Test Engineer", company="Randstad Technik", url="https://x/3"),     # agency
    Job(source="fake", title="Werkstudent QA", company="Beta", url="https://x/4"),                # included, low-priority role
    Job(source="fake", title="QA Engineer", company="TempCo", url="https://x/5", agency=True),    # flagged agency
]


class PipelineTest(unittest.TestCase):
    def test_posted_before_handles_date_and_iso_datetime(self):
        since = datetime(2026, 11, 18, 12, tzinfo=timezone.utc)
        self.assertTrue(pipeline._posted_before("2026-11-17", since))
        self.assertFalse(pipeline._posted_before("2026-11-20T19:08:20+00:00", since))
        self.assertFalse(pipeline._posted_before("", since))
        self.assertFalse(pipeline._posted_before("invalid-date", since))
        first_seen = "2026-11-17T09:00:00+00:00"
        self.assertTrue(pipeline._posted_before("", since, first_seen))

    def setUp(self):
        for k, v in CFG["sources"].items():
            v["enabled"] = False
        CFG["sources"]["arbeitnow"]["enabled"] = True
        CFG["sources"]["xing"]["enabled"] = True
        self.cfg = CFG
        self.real_sources = pipeline.SOURCES

    def tearDown(self):
        pipeline.SOURCES = self.real_sources

    def run_with(self, db, **srcs):
        pipeline.SOURCES = {"arbeitnow": srcs["arbeitnow"], "xing": srcs["xing"]}
        run = pipeline.Run(self.cfg, db, http=None, force=True)
        run.run()
        return run

    def test_flow_and_failure_isolation(self):
        db = DB(":memory:")
        run = self.run_with(db, arbeitnow=fake_source(JOBS()), xing=fake_source(boom=True))
        s = run.stats["arbeitnow"]
        self.assertEqual((s["fetched"], s["new"], s["dup"], s["filtered"]), (6, 2, 1, 3))
        self.assertIn("API down", run.stats["xing"]["error"])   # one broken source did not stop the run
        self.assertEqual(db.count(), 2)
        # second run: everything already known
        run2 = self.run_with(db, arbeitnow=fake_source(JOBS()), xing=fake_source([]))
        self.assertEqual(run2.stats["arbeitnow"]["new"], 0)
        self.assertEqual(db.count(), 2)

    def test_rescore_empty_description_and_missing_posted_use_title_and_first_seen(self):
        db = DB(":memory:")
        job = Job(
            source="fake", title="QA Engineer", company="Acme", location="Berlin",
            url="https://x/title-only", description="", posted="",
        )
        job.first_seen = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(timespec="seconds")
        db.upsert(job, "https://x/title-only", "title-only-key", job.first_seen)

        pipeline.rescore_all(db, self.cfg)
        rows = db.all_rows()
        self.assertEqual(len(rows), 1)
        self.assertIn("QA Engineer", rows[0]["title"])
        self.assertEqual(rows[0]["description"], "")

    def test_rescore_closes_jobs_without_sqa_title_and_hardware_titles(self):
        db = DB(":memory:")
        jobs = [
            Job(source="fake", title="Facilities Manager", company="Acme", url="https://x/facilities"),
            Job(source="fake", title="SCADA Test Engineer", company="Acme", url="https://x/scada"),
            Job(source="fake", title="Marketing Automation Specialist", company="Acme", url="https://x/rpa-marketing"),
            Job(source="fake", title="Photonics Test Engineer", company="Acme", url="https://x/photonics"),
            Job(source="fake", title="Optik Test Engineer", company="Acme", url="https://x/optik"),
            Job(source="fake", title="Battery Testing Engineer", company="Acme", url="https://x/battery"),
            Job(source="fake", title="Automation Engineer", company="Acme", url="https://x/automation"),
            Job(source="fake", title="Embedded Firmware Test Engineer", company="Acme", url="https://x/firmware"),
            Job(source="fake", title="Software QA Engineer", company="Acme", url="https://x/software-qa"),
            Job(source="fake", title="QA Engineer", company="Acme", url="https://x/qa"),
        ]
        for i, job in enumerate(jobs):
            db.upsert(job, job.url, f"title-key-{i}", "2026-11-20T12:00:00+00:00")

        pipeline.rescore_all(db, self.cfg)
        open_titles = [r["title"] for r in db.all_rows() if r["closed"] == 0]
        closed_titles = [r["title"] for r in db.all_rows() if r["closed"] == 1]
        self.assertCountEqual(
            open_titles,
            ["Automation Engineer", "Embedded Firmware Test Engineer", "Software QA Engineer", "QA Engineer"],
        )
        self.assertCountEqual(
            closed_titles,
            [
                "Facilities Manager",
                "SCADA Test Engineer",
                "Marketing Automation Specialist",
                "Photonics Test Engineer",
                "Optik Test Engineer",
                "Battery Testing Engineer",
            ],
        )

    def test_rescore_hides_factory_quality_jobs_but_never_yours(self):
        db = DB(":memory:")
        factory = "Sie verantworten FMEA, 8D-Reports und IATF 16949 in der Fertigung und betreuen Lieferanten."
        for i, (title, desc) in enumerate([("Quality Engineer (m/w/d)", factory),
                                           ("Qualitätsingenieur (m/w/d)", factory),
                                           ("Quality Engineer (m/w/d)", "Web app testing with Cypress, CI/CD.")]):
            db.upsert(Job(source="fake", title=title, company=f"Co{i}", url=f"https://x/q{i}", description=desc),
                      f"https://x/q{i}", f"q{i}", "2026-11-20T12:00:00+00:00")
        mine = db.con.execute("SELECT id FROM jobs WHERE url='https://x/q1'").fetchone()["id"]
        db.set_status(mine, "applied")                                   # you applied: never hidden
        pipeline.rescore_all(db, self.cfg)
        state = {r["url"]: r["closed"] for r in db.all_rows()}
        self.assertEqual(state, {"https://x/q0": 1, "https://x/q1": 0, "https://x/q2": 0})

    def test_zero_result_health_warning(self):
        db = DB(":memory:")
        self.run_with(db, arbeitnow=fake_source(JOBS()), xing=fake_source([]))
        run = self.run_with(db, arbeitnow=fake_source([]), xing=fake_source([]))
        self.assertIn("check API", run.stats["arbeitnow"]["error"])

    def test_description_relevance_does_not_depend_on_personal_skills(self):
        run = pipeline.Run(self.cfg, DB(":memory:"), http=None)
        software_qa = Job(
            source="fake", title="Software QA Engineer", company="Software Co", url="https://x/software-qa",
            description="Drive software quality assurance and test web applications.",
        )
        industrial_quality = Job(
            source="fake", title="SCADA Test Engineer", company="Factory Co", url="https://x/industrial-quality",
            description="Inspect manufacturing processes and ensure product quality standards.",
        )

        self.assertEqual(run._judge(software_qa, False), "new")
        self.assertEqual(run._judge(industrial_quality, False), "filtered")

    def test_description_keywords_do_not_make_an_unrelated_title_eligible(self):
        run = pipeline.Run(self.cfg, DB(":memory:"), http=None)
        job = Job(
            source="fake", title="Facilities Manager", company="Software Co",
            url="https://x/facilities", description="Manage QA automation and software test environments.",
        )

        self.assertEqual(run._judge(job, False), "filtered")

    def test_require_english_default_keeps_all_language_results(self):
        cfg = dict(self.cfg)
        cfg["filters"] = dict(self.cfg["filters"], require_english=False)
        db = DB(":memory:")
        run = pipeline.Run(cfg, db, http=None, force=True)
        jobs = [
            Job(source="fake", title="QA Engineer", company="English Co", url="https://x/en",
                description="English is our working language."),
            Job(source="fake", title="SQA Engineer", company="German Co", url="https://x/de",
                description="Fließend Deutsch und sehr gute Deutschkenntnisse erforderlich."),
            Job(source="fake", title="Test Engineer", company="Unknown Co", url="https://x/unknown",
                description=""),
        ]
        self.assertEqual([run._judge(job, False) for job in jobs], ["new", "new", "new"])

    def test_filter_review_records_non_relevance_rejection_details(self):
        db = DB(":memory:")
        run = pipeline.Run(self.cfg, db, http=None)
        job = Job(source="fake", title="QA Engineer", company="Acme", url="https://x/abroad",
                  location="Paris, France", description="Build and test software.")

        self.assertEqual(run.process(job, pipeline._blank(), geo=True), None)
        total, rows = db.filter_rejects()
        self.assertEqual(total, 1)
        self.assertEqual(rows[0]["reason"], "Location is outside the configured Germany/Europe coverage")
        self.assertEqual((rows[0]["title"], rows[0]["location"], rows[0]["description"]),
                         ("QA Engineer", "Paris, France", "Build and test software."))


    # ---- run size ---------------------------------------------------------
    def test_window_since(self):
        w = pipeline.window_since
        self.assertEqual(w("7d", None, NOW), NOW - timedelta(days=7))
        self.assertEqual(w("6h", "2026-11-17T00:00:00+00:00", NOW), NOW - timedelta(hours=6))
        self.assertEqual(w("auto", "2026-11-17T12:00:00+00:00", NOW), NOW - timedelta(days=2))  # last fetch - 1 day
        self.assertEqual(w("auto", None, NOW), NOW - timedelta(days=15))
        self.assertEqual(w("auto", "2026-10-01T00:00:00+00:00", NOW), NOW - timedelta(days=15))  # capped at 15 days
        self.assertEqual(w("auto", "garbage", NOW), NOW - timedelta(days=15))
        with self.assertRaises(ValueError):
            w("2w", None, NOW)

    def test_company_feed_failure_keeps_that_companys_jobs_open(self):
        """One company feed failing must not close its jobs; companies that loaded still close vanished jobs."""
        from jobhunter.sources.ats import ATSPlatformSource
        job = lambda slug, i: Job(source=f"greenhouse:{slug}", title="QA Engineer", company=slug,
                                  url=f"https://gh/{slug}/{i}", location="Berlin")
        feeds = {"acme": [job("acme", 1), job("acme", 2)], "beta": [job("beta", 1)]}
        src = ATSPlatformSource("greenhouse")
        companies = [{"name": s, "ats": "greenhouse", "slug": s} for s in ("acme", "beta")]
        CFG["sources"]["ats_greenhouse"]["enabled"] = True
        old_sources = pipeline.SOURCES
        try:
            db = DB(":memory:")
            pipeline.SOURCES = {"ats_greenhouse": src}
            with mock.patch("jobhunter.sources.ats.load_companies", return_value=companies), \
                    mock.patch("jobhunter.sources.ats.fetch_company",
                               side_effect=lambda e, http, ctx: list(feeds[e["slug"]])):
                pipeline.Run(self.cfg, db, http=None, force=True).run()
                feeds["acme"] = [job("acme", 1)]                 # acme's job 2 was filled

                def beta_down(e, http, ctx):
                    if e["slug"] == "beta":
                        raise RuntimeError("503 Service Unavailable")
                    return list(feeds[e["slug"]])
                with mock.patch("jobhunter.sources.ats.fetch_company", side_effect=beta_down):
                    pipeline.Run(self.cfg, db, http=None, force=True).run()
            open_urls = {r["url"] for r in db.con.execute("SELECT url FROM jobs WHERE closed=0")}
            self.assertEqual(open_urls, {"https://gh/acme/1", "https://gh/beta/1"})
        finally:
            pipeline.SOURCES = old_sources
            CFG["sources"]["ats_greenhouse"]["enabled"] = False

    def test_run_merges_one_job_stored_from_two_portals(self):
        db = DB(":memory:")
        for url, company in (("https://jooble/1", "Trimble Services GmbH"), ("https://linkedin/2", "Trimble Inc.")):
            job = Job(source="fake", title="Quality Assurance Engineer", company=company, url=url,
                      location="Braunschweig", posted="2026-12-10")
            db.upsert(job, url, company, "2026-12-10T08:00:00+00:00", by_content=False)  # stored before the check
        old_sources = pipeline.SOURCES
        try:
            pipeline.SOURCES = {}
            pipeline.Run(self.cfg, db, http=None, force=True).run()
        finally:
            pipeline.SOURCES = old_sources
        self.assertEqual(db.count(), 1)
        self.assertTrue(db.known("https://linkedin/2"))

    def test_ctx_overlap_only_for_auto_runs_after_a_fetch(self):
        """Only an Auto window after an earlier fetch contains the one-day re-read that sources may skip."""
        db = DB(":memory:")
        db.meta_set("last_fetch:linkedin", (datetime.now(timezone.utc) - timedelta(hours=6)).isoformat())
        self.assertEqual(pipeline.Run(self.cfg, db, http=None).ctx("linkedin").overlap, pipeline.OVERLAP)
        self.assertEqual(pipeline.Run(self.cfg, db, http=None, size="3d").ctx("linkedin").overlap, timedelta(0))
        self.assertEqual(pipeline.Run(self.cfg, db, http=None).ctx("xing").overlap, timedelta(0))  # never fetched

    def test_ctx_reads_and_writes_meta(self):
        """Sources keep small state between runs (Adzuna: which key is in use) through ctx.meta_get / meta_set."""
        db = DB(":memory:")
        ctx = pipeline.Run(self.cfg, db, http=None).ctx("adzuna")
        ctx.meta_set("adzuna:key", 1)
        self.assertEqual(ctx.meta_get("adzuna:key"), "1")
        self.assertEqual(db.meta_get("adzuna:key"), "1")

    def test_rest_hours_per_weekday(self):
        """<day>_interval_hours (sat_interval_hours, sun_interval_hours ...) replaces min_interval_hours on that day."""
        base = datetime(2026, 11, 16, 12, tzinfo=timezone.utc)
        mon = base - timedelta(days=base.weekday())
        c = {"min_interval_hours": 4, "sat_interval_hours": 8, "sun_interval_hours": 12}
        self.assertEqual(pipeline.rest_hours(c, mon), 4)
        self.assertEqual(pipeline.rest_hours(c, mon + timedelta(days=4)), 4)       # Friday
        self.assertEqual(pipeline.rest_hours(c, mon + timedelta(days=5)), 8)       # Saturday
        self.assertEqual(pipeline.rest_hours(c, mon + timedelta(days=6)), 12)      # Sunday
        self.assertEqual(pipeline.rest_hours({"min_interval_hours": 3}, mon + timedelta(days=6)), 3)
        self.assertIsNone(pipeline.rest_hours({}, mon))

    def test_rest_period_has_ten_minutes_leeway(self):
        """Cloud runs come every 2 hours but start a few seconds or minutes apart: a 2-hour rest period that is
        short by a little must not skip the source until the run after."""
        db = DB(":memory:")
        run = pipeline.Run(self.cfg, db, http=None)
        db.meta_set("last_fetch:xing", (datetime.now(timezone.utc) - timedelta(hours=1, minutes=55)).isoformat())
        self.assertFalse(run._skip_recent("xing", 2))
        db.meta_set("last_fetch:xing", (datetime.now(timezone.utc) - timedelta(hours=1, minutes=40)).isoformat())
        self.assertTrue(run._skip_recent("xing", 2))

    def test_sunday_rest_period_skips_a_source_that_weekdays_would_fetch(self):
        CFG["sources"]["xing"]["enabled"] = True
        saved = {k: CFG["sources"]["xing"].get(k) for k in ("min_interval_hours", "sun_interval_hours")}
        CFG["sources"]["xing"].update(min_interval_hours=4, sun_interval_hours=12)
        old_sources = pipeline.SOURCES
        try:
            db = DB(":memory:")
            db.meta_set("last_fetch:xing", (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat())
            pipeline.SOURCES = {"xing": fake_source(JOBS())}
            base = datetime.now(timezone.utc)
            mon = base - timedelta(days=base.weekday())
            sunday = pipeline.Run(self.cfg, db, http=None)
            sunday.now = mon + timedelta(days=6)
            sunday.run()
            self.assertEqual(sunday.stats["xing"]["error"], "skipped (recent)")
            monday = pipeline.Run(self.cfg, db, http=None)
            monday.now = mon
            monday.run()
            self.assertEqual(monday.stats["xing"]["error"], "")
        finally:
            pipeline.SOURCES = old_sources
            for k, v in saved.items():
                if v is None:
                    CFG["sources"]["xing"].pop(k, None)
                else:
                    CFG["sources"]["xing"][k] = v
            CFG["sources"]["xing"]["enabled"] = False

    def test_failed_source_waits_its_rest_period_before_retrying(self):
        """A source that failed (rate limit, outage) is not retried on every run: its rest period applies too."""
        CFG["sources"]["xing"]["enabled"] = True
        rest = CFG["sources"]["xing"].get("min_interval_hours")
        CFG["sources"]["xing"]["min_interval_hours"] = 12
        old_sources = pipeline.SOURCES
        try:
            db = DB(":memory:")
            pipeline.SOURCES = {"xing": fake_source(boom=True)}
            first = pipeline.Run(self.cfg, db, http=None)
            first.run()
            self.assertIn("API down", first.stats["xing"]["error"])
            second = pipeline.Run(self.cfg, db, http=None)
            second.run()
            self.assertEqual(second.stats["xing"]["error"], "skipped (recent)")
        finally:
            pipeline.SOURCES = old_sources
            CFG["sources"]["xing"]["min_interval_hours"] = rest
            CFG["sources"]["xing"]["enabled"] = False

    def test_older_jobs_dropped_except_company_feeds(self):
        today = datetime.now(timezone.utc)
        old = today - timedelta(days=40)  # older than filters.max_age_days too
        job = lambda i, posted: Job(source="fake", title="QA Automation Engineer", company=f"Co{i}",
                                    url=f"https://x/{i}", location="Berlin", posted=posted)
        jobs = [job(1, (today - timedelta(days=2)).date().isoformat()), job(2, old.date().isoformat()),
                job(3, old.astimezone(timezone(timedelta(hours=2))).isoformat(timespec="seconds")), job(4, "")]
        CFG["sources"]["ats_greenhouse"]["enabled"] = True
        ats_job = Job(source="greenhouse:acme", title="QA Engineer", company="Acme Feed",
                      url="https://a/old", location="Berlin", posted=old.date().isoformat())
        try:
            db = DB(":memory:")
            pipeline.SOURCES = {"arbeitnow": fake_source(jobs), "xing": fake_source([]),
                                "ats_greenhouse": fake_source([ats_job])}
            run = pipeline.Run(self.cfg, db, http=None, force=True, size="7d")
            run.run()
            s = run.stats["arbeitnow"]
            self.assertEqual((s["fetched"], s["new"], s["filtered"]), (4, 2, 2))
            self.assertEqual(run.stats["ats_greenhouse"]["new"], 1)  # ATS feeds are never windowed
        finally:
            CFG["sources"]["ats_greenhouse"]["enabled"] = False

    def _window_run(self, jobs, db, max_age):
        f = CFG.setdefault("filters", {})
        before = f.get("max_age_days")
        f["max_age_days"] = max_age
        try:
            pipeline.SOURCES = {"arbeitnow": fake_source(jobs), "xing": fake_source([])}
            run = pipeline.Run(self.cfg, db, http=None, force=True, size="7d")
            run.run()
            return run.stats["arbeitnow"]
        finally:
            f["max_age_days"] = before

    def _aged(self, i, days):
        posted = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
        return Job(source="fake", title="QA Automation Engineer", company=f"Aged{i}", url=f"https://aged/{i}",
                   location="Berlin", posted=posted)

    def test_never_seen_job_outside_the_window_kept_up_to_max_age(self):
        db = DB(":memory:")
        s = self._window_run([self._aged(1, 20), self._aged(2, 40)], db, max_age=30)
        self.assertEqual((s["fetched"], s["new"], s["filtered"]), (2, 1, 1))
        self.assertEqual([r["company"] for r in db.all_rows()], ["Aged1"])
        why = db.con.execute("SELECT reason FROM relevance_rejects").fetchone()["reason"]
        self.assertEqual(why, "Outside the selected run date window")

    def test_known_job_outside_the_window_still_dropped(self):
        db = DB(":memory:")
        db.reject("https://aged/1")  # an earlier run saw it (e.g. filtered for its title)
        s = self._window_run([self._aged(1, 20)], db, max_age=30)
        self.assertEqual((s["new"], s["filtered"]), (0, 1))

    def test_a_job_filtered_before_keeps_its_reason_in_filter_review(self):
        db = DB(":memory:")
        baker = lambda: Job(source="fake", title="Bäcker", company="Brot", url="https://x/baker", location="Berlin",
                            posted=(datetime.now(timezone.utc) - timedelta(days=20)).date().isoformat())
        pipeline.Run(self.cfg, db, http=None)._judge(baker(), False)
        reasons = lambda: [r[0] for r in db.con.execute("SELECT reason FROM relevance_rejects")]
        why = reasons()
        self.assertNotIn("Outside the selected run date window", why)
        self.assertEqual(self._window_run([baker()], db, max_age=30)["filtered"], 1)   # seen again, now an old ad
        self.assertEqual(reasons(), why)

    def test_a_stored_job_outside_the_window_is_not_listed_as_filtered(self):
        db = DB(":memory:")
        self._window_run([self._aged(1, 20)], db, max_age=30)                          # never seen: kept
        self._window_run([self._aged(1, 20)], db, max_age=30)
        self.assertEqual((db.count(), db.filter_rejects()[0]), (1, 0))

    def test_one_jooble_ad_found_by_many_searches_is_stored_once(self):
        """Jooble writes the search word, position and score into each link: every search used to add a new copy."""
        link = "https://de.jooble.org/away/{}?p=1&pos={}&ckey=word{}&scr={}.5"
        ad = lambda title, number, i: Job(source="jooble", title=title, company="Acme", url=link.format(number, i, i, i),
                                          location="Berlin", description="Test our product.")
        db = DB(":memory:")
        for _ in range(2):  # two runs, five search words each
            run = pipeline.Run(self.cfg, db, http=None)
            res = [run._judge(ad("Bäcker", 1, i), False) for i in range(5)]
            res += [run._judge(ad("QA Automation Engineer", 2, i), False) for i in range(5)]
        self.assertEqual(res, ["filtered"] * 5 + ["seen"] * 5)
        count = lambda table: db.con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        self.assertEqual([count(t) for t in ("relevance_rejects", "rejected", "jobs", "aliases")], [1, 1, 1, 0])

    def test_max_age_zero_keeps_the_plain_window(self):
        db = DB(":memory:")
        s = self._window_run([self._aged(1, 20)], db, max_age=0)
        self.assertEqual((s["new"], s["filtered"]), (0, 1))

    def test_config_keeps_never_seen_jobs_for_30_days(self):
        self.assertEqual(yaml.safe_load(open("config.yaml", encoding="utf-8"))["filters"]["max_age_days"], 30)

    def test_ctx_hands_found_company_boards_to_the_feeds(self):
        db = DB(":memory:")
        db.save_feed("star", "Star GmbH", {"ats": "ashby", "slug": "star"}, "on", 5, 5, "2026-12-20T00:00:00+00:00")
        db.save_feed("big", "Big", {"ats": "greenhouse", "slug": "big"}, "global", 9000, 10, "2026-12-20T00:00:00+00:00")
        feeds = pipeline.Run(self.cfg, db, http=None).ctx("ats_ashby").company_feeds()
        self.assertEqual(feeds, [{"name": "Star GmbH", "ats": "ashby", "slug": "star"}])

    def test_auto_respects_rest_explicit_size_ignores_it(self):
        db = DB(":memory:")
        db.meta_set("last_fetch:arbeitnow", (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat())
        CFG["sources"]["arbeitnow"]["min_interval_hours"] = 3
        try:
            pipeline.SOURCES = {"arbeitnow": fake_source(JOBS()), "xing": fake_source([])}
            auto = pipeline.Run(self.cfg, db, http=None, size="auto")
            auto.run()
            self.assertEqual(auto.stats["arbeitnow"]["error"], "skipped (recent)")
            pipeline.SOURCES = {"arbeitnow": fake_source(JOBS()), "xing": fake_source([])}
            sized = pipeline.Run(self.cfg, db, http=None, size="3d")
            sized.run()
            self.assertEqual(sized.stats["arbeitnow"]["fetched"], 6)
        finally:
            CFG["sources"]["arbeitnow"].pop("min_interval_hours", None)

    def test_ctx_gets_window_and_cap_hit(self):
        seen = {}

        def fetch(cfg, http, ctx):
            seen["since"], seen["days"] = ctx.since, ctx.window_days
            ctx.cap_hit("'QA'")
            yield from []
        db = DB(":memory:")
        pipeline.SOURCES = {"arbeitnow": SimpleNamespace(fetch=fetch), "xing": fake_source([])}
        run = pipeline.Run(self.cfg, db, http=None, force=True, size="3d")
        run.run()
        start = datetime.fromisoformat(run.ts)
        self.assertEqual(seen["days"], 3)
        self.assertLess(abs((seen["since"] - (start - timedelta(days=3))).total_seconds()), 1.5)
        self.assertEqual(run.stats["arbeitnow"]["capped"], 1)


if __name__ == "__main__":
    unittest.main()
