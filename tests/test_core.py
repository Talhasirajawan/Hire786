import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

import requests
import yaml

from jobhunter import scoring
from jobhunter.core import Job, content_key, norm_title, norm_url, parse_posted, strip_html, to_iso
from jobhunter.db import DB
from jobhunter.sources import SOURCES, ats

CFG = yaml.safe_load(open("config.yaml", encoding="utf-8"))
BA, ARBEITNOW = SOURCES["bundesagentur"], SOURCES["arbeitnow"]


class SmartRecruitersTest(unittest.TestCase):
    def test_parser_keeps_location_and_posted_date(self):
        from jobhunter.sources.ats import parse_smartrecruiters_list

        entry = {"name": "Wise", "ats": "smartrecruiters", "slug": "Wise"}
        data = {"content": [{
            "id": "123",
            "name": "QA Engineer",
            "company": {"name": "Wise"},
            "location": {"city": "Berlin", "country": "DE", "remote": False},
            "releasedDate": "2026-11-18T10:00:00Z",
        }]}
        jobs = list(parse_smartrecruiters_list(data, entry))
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].title, "QA Engineer")
        self.assertEqual(jobs[0].location, "Berlin, DE")
        self.assertEqual(jobs[0].source, "smartrecruiters:Wise")


class ATSRegistryTest(unittest.TestCase):
    def test_split_directory_loads_all_platforms(self):
        import tempfile
        from pathlib import Path
        from jobhunter.sources import ats

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for kind in ("greenhouse", "lever"):
                (root / f"{kind}.yaml").write_text(
                    f"companies:\n  - {{name: Test, ats: {kind}, slug: test}}\n",
                    encoding="utf-8")
            cfg = {"sources": {"ats": {"enabled": True, "companies_file": str(root)}}}
            entries = ats.load_companies(cfg)
            self.assertEqual({e["ats"] for e in entries}, {"greenhouse", "lever"})

    def test_parked_companies_are_skipped_and_country_is_added(self):
        from jobhunter.sources import ats
        companies = [{"name": "On", "ats": "personio", "slug": "on", "country": "DE"},
                     {"name": "Parked", "ats": "personio", "slug": "parked", "enabled": False}]
        asked = []

        def fetch(entry, http, ctx):
            asked.append(entry["slug"])
            return [Job(source="personio:on", title="QA Tester", url="https://x/1", location="Kaufungen"),
                    Job(source="personio:on", title="QA Tester", url="https://x/2", location="")]
        src = ats.ATSPlatformSource("personio")
        with mock.patch("jobhunter.sources.ats.load_companies", return_value=companies), \
                mock.patch("jobhunter.sources.ats.fetch_company", side_effect=fetch):
            jobs = list(src.fetch({}, None, None))
        self.assertEqual(asked, ["on"])                                 # parked company never requested
        self.assertEqual([j.location for j in jobs], ["Kaufungen, DE", "DE"])
        self.assertTrue(scoring.geo_ok(jobs[0].location, CFG))          # small town now counts as Germany
        self.assertEqual(src.fetched_ok, {"personio:on"})


    def test_discovered_feeds_are_polled_unless_the_list_parks_them(self):
        from types import SimpleNamespace
        from jobhunter.sources import ats
        listed = [{"name": "Parked", "ats": "ashby", "slug": "parked", "enabled": False}]
        found = [{"name": "Found", "ats": "ashby", "slug": "found"}, {"name": "Parked", "ats": "ashby", "slug": "Parked"},
                 {"name": "Other", "ats": "lever", "slug": "other"}]
        asked = []
        src = ats.ATSPlatformSource("ashby")
        ctx = SimpleNamespace(company_feeds=lambda: found)
        with mock.patch("jobhunter.sources.ats.load_companies", return_value=listed), \
                mock.patch("jobhunter.sources.ats.fetch_company", side_effect=lambda e, h, c: asked.append(e["slug"]) or []):
            list(src.fetch({}, None, ctx))
        self.assertEqual(asked, ["found"])   # a company parked in the list stays off; other platforms wait their turn


class Utils(unittest.TestCase):
    def test_title_normalisation(self):
        self.assertEqual(norm_title("QA Engineer (m/w/d)"), norm_title("QA Engineer (f/m/x)"))
        self.assertEqual(norm_title("QA Engineer m/w/d"), "qa engineer")
        self.assertEqual(content_key("Acme GmbH", "QA Engineer (m/w/d)"), content_key("ACME", "QA Engineer (w/m/d)"))

    def test_url_normalisation(self):
        self.assertEqual(norm_url("http://Jobs.X.com/a/b/?utm_source=z&id=5#top"), "https://jobs.x.com/a/b?id=5")

    def test_one_key_per_jooble_and_adzuna_ad(self):
        """Their links carry the search they came from (word, position, score, session). The ad is its number: without
        that one Jooble ad was stored 641 times and the cloud file grew past GitHub's 100 MB."""
        same = lambda *urls: self.assertEqual(len({norm_url(u) for u in urls}), 1, urls)
        same("https://de.jooble.org/away/-593781717166746517?p=1&pos=7&rgn=0&ckey=Test+Automation&jobAge=587&scr=413.3",
             "https://de.jooble.org/away/-593781717166746517?p=1&pos=3&rgn=0&ckey=QA+Automation&jobAge=589&scr=131.6",
             "https://de.jooble.org/desc/-593781717166746517?ckey=SDET&pos=1")
        same("https://www.adzuna.de/land/ad/5995842209?se=flrqqrz18RGj6o5JssM-ew&v=96C93A35",
             "https://www.adzuna.de/land/ad/5995842209?se=1kCerrz18RGSCe0hnxOY1A&v=96C93A35",
             "https://www.adzuna.de/details/5995842209?utm_medium=api&utm_source=x")
        self.assertNotEqual(norm_url("https://de.jooble.org/away/-5937?pos=1"), norm_url("https://de.jooble.org/away/5937?pos=1"))
        self.assertNotEqual(norm_url("https://www.adzuna.de/details/5937"), norm_url("https://de.jooble.org/desc/5937"))
        self.assertEqual(norm_url("https://de.jooble.org/SearchResult?ukw=qa"),       # not an ad: like any other link
                         "https://de.jooble.org/SearchResult?ukw=qa")

    def test_html_and_dates(self):
        self.assertEqual(strip_html("&lt;p&gt;Hello &amp;amp; bye&lt;/p&gt;&lt;ul&gt;&lt;li&gt;A&lt;/li&gt;&lt;/ul&gt;"),
                         "Hello & bye\n- A")
        self.assertEqual(to_iso(1700000000), "2023-11-14")
        self.assertEqual(to_iso(1700000000000), "2023-11-14")
        self.assertEqual(to_iso("2024-05-02T10:00:00+0000"), "2024-05-02")
        self.assertEqual(to_iso(None), "")


class HttpRetry(unittest.TestCase):
    def test_long_retry_after_is_not_waited_for(self):
        from urllib3.response import HTTPResponse
        from jobhunter.core import PoliteRetry
        r = PoliteRetry(total=3)
        self.assertEqual(r.get_retry_after(HTTPResponse(headers={"Retry-After": "30"}, status=429)), 30)
        self.assertIsNone(r.get_retry_after(HTTPResponse(headers={"Retry-After": "18934"}, status=429)))  # Jooble daily limit


class Scoring(unittest.TestCase):
    def test_posted_iso_and_date_parsing_keep_fresh_bonus(self):
        today = datetime.now(timezone.utc).date().isoformat()
        iso = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(timespec="seconds")
        for posted in [today, iso, iso.replace("+00:00", "Z")]:
            job = scoring.enrich(
                Job(source="x", title="QA Engineer", location="Berlin",
                    description="English is our working language.", posted=posted),
                CFG,
            )
            explained = scoring.explain(job, CFG)
            self.assertIn("posted in the last 7 days", [text for text, _ in explained])

        self.assertIsNone(parse_posted("not-a-date"))

        first_seen = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(timespec="seconds")
        job = scoring.enrich(
            Job(source="x", title="QA Engineer", location="Berlin", description="", posted="", first_seen=first_seen),
            CFG,
        )
        explained = scoring.explain(job, CFG)
        self.assertIn("posted in the last 7 days", [text for text, _ in explained])

    def test_sqa_title_regex_is_compound_safe_and_rejects_hardware_roles(self):
        for title in [
            "Softwaretester (m/w/d)", "Testautomatisierung Engineer", "Testingenieur",
            "Testmanager", "Testautomatisierer", "QA Engineer", "SQA Engineer",
            "Automation Engineer",
        ]:
            self.assertTrue(scoring.qa_test_title_matches(title), title)
        for title in [
            "Qatar Operations Manager", "Customer Success Manager",
        ]:
            self.assertFalse(scoring.qa_test_title_matches(title), title)
        for title in [
            "SCADA Test Engineer", "PLC Test Engineer", "RPA Developer",
            "Marketing Automation Specialist", "Supplier Quality Engineer",
            "Quality Inspector", "Supply Chain Quality Manager",
            "Hardware Testing Engineer", "LabVIEW Developer",
            "Photonics Test Engineer", "Optik Test Engineer", "Battery Testing Engineer",
        ]:
            self.assertTrue(scoring.non_sqa_test_title_matches(title), title)

    def test_title_filter_knows_german_compounds_and_software_vnv(self):
        for title in ["Expert Software- und Testengineering (w/m/d)", "Embedded Software Testentwickler (m/w/d)",
                      "Testexperte SAP (m/w/d)", "Testspezialist (m/w/d)", "Testleiter Automotive (m/w/d)",
                      "Software Verification Engineer (m/f/d)", "Softwarevalidierung Medizintechnik (m/w/d)"]:
            self.assertTrue(scoring.qa_test_title_matches(title), title)
        self.assertFalse(scoring.qa_test_title_matches("Head of Silicon Validation"))   # hardware V&V stays out

    def test_software_qa_verdict_drops_hardware_and_factory_jobs(self):
        v = lambda title, description="": scoring.software_qa_verdict(title, description)[0]
        factory = "IATF 16949, FMEA und 8D-Reports in der Fertigung, Lieferantenaudits"
        web = "You test our web app with Cypress and Playwright in a Scrum team, CI/CD with GitLab."
        self.assertTrue(v("Test Automation Engineer (m/w/d)"))                   # names software QA
        self.assertTrue(v("Software Test Engineer HiL (m/w/d)"))                 # software word wins
        self.assertTrue(v("Quality Engineer (m/w/d)", web))                      # generic: description decides
        self.assertFalse(v("Quality Engineer (m/w/d)", factory))
        self.assertTrue(v("Test Engineer (m/w/d)"))                              # generic, no description: kept
        self.assertFalse(v("Testingenieur Elektronik (m/w/d)"))                  # hardware word in the title
        self.assertFalse(v("Automation Engineer (m/w/d) Prozessleittechnik"))
        self.assertFalse(v("Process Automation & AI Specialist (m/w/d)"))         # "automation" alone is not QA
        self.assertFalse(v("Penetration Tester (m/w/d)"))
        self.assertTrue(v("QA Engineer (m/w/d)", factory))                       # names QA: description not needed

    def test_top_company_matching_and_bonus(self):
        from unittest import mock
        from jobhunter import top_companies as tc
        lists, empty = {"top": ["SAP"], "not_top": []}, {"top": [], "not_top": []}
        self.assertTrue(tc.is_top("SAP Deutschland SE & Co. KG", lists))
        self.assertTrue(tc.is_top("SAP SE", lists))
        self.assertFalse(tc.is_top("Sapient GmbH", lists))
        self.assertTrue(tc.is_top("Acme GmbH", empty, "large"))
        self.assertFalse(tc.is_top("Acme GmbH", {"top": [], "not_top": ["Acme"]}, "large"))
        self.assertFalse(tc.is_top("Hays AG", empty, "agency"))
        self.assertFalse(tc.is_top("", lists, None))
        mk = lambda company, sizes=None: scoring.enrich(Job(source="adzuna", title="QA Engineer", company=company,
                                                            description="English is our working language."),
                                                        CFG, sizes)
        with mock.patch.object(tc, "load", return_value={"top": ["Zalando"], "not_top": []}):
            z, a, big = mk("Zalando SE"), mk("Acme GmbH"), mk("Acme GmbH", {"acme": "large"})
        self.assertTrue(z.top_company)
        self.assertFalse(a.top_company)
        self.assertTrue(big.top_company)
        self.assertEqual(z.score - a.score, CFG["scoring"]["top_company"])
        self.assertIn("top company", [why for why, _ in scoring.explain(z, CFG)])
        top_file = yaml.safe_load(open("companies/top.yaml", encoding="utf-8"))
        self.assertNotIn("companies", top_file)          # load_companies (ATS feeds) never reads it
        self.assertGreater(len(top_file["top"]), 100)

    def test_linkedin_stops_descriptions_after_429(self):
        from unittest import mock
        from jobhunter.sources.scrapers import LinkedIn

        class Http429:
            def __init__(self):
                self.urls = []

            def get(self, url, **kw):
                self.urls.append(url)
                return type("R", (), {"status_code": 429, "text": ""})()

        ctx = type("C", (), {"known": staticmethod(lambda url: False),
                             "relevant_title": staticmethod(lambda title: True)})
        http, state, src = Http429(), {"details_left": 60}, LinkedIn()
        jobs = [Job(source="linkedin", title=f"QA Engineer {i}", url=f"https://li/{i}") for i in range(2)]
        with mock.patch("time.sleep"):
            kept = [src.keep(j, str(100 + i), {"delay": 0}, http, ctx, state) for i, j in enumerate(jobs)]
        self.assertEqual(kept, [True, True])                     # jobs are kept without a description
        self.assertEqual(len(http.urls), 1)                      # no more description requests after the 429
        self.assertEqual(state["details_left"], 0)
        self.assertEqual(CFG["sources"]["linkedin"]["max_details_per_run"], 60)

    def test_working_student_seniority(self):
        for t in ["Werkstudent QA Automation (m/w/d)", "Working Student Software Testing",
                  "Studentische Hilfskraft Softwaretest"]:
            self.assertEqual(scoring.detect_seniority(t), "working_student", t)
        for t in ["Praktikum QA", "Masterarbeit Testautomatisierung", "QA Intern"]:
            self.assertEqual(scoring.detect_seniority(t), "student", t)
        ws = scoring.enrich(Job(source="adzuna", title="Werkstudent QA Automation", company="Acme",
                                description="English is our working language."), CFG)
        self.assertNotIn("student / intern role", [why for why, _ in scoring.explain(ws, CFG)])

    def test_generic_quality_titles_need_software_evidence(self):
        v = lambda t, d="": scoring.software_qa_verdict(t, d)[0]
        web = "You test our web app with Cypress and Playwright in a Scrum team, CI/CD with GitLab."
        factory = "IATF 16949, FMEA und 8D-Reports in der Fertigung, Lieferantenaudits"
        for t in ["Quality Engineer (m/w/d)", "Quality Manager", "Quality Specialist", "Project Quality Engineer (m/w/d)",
                  "Team Lead – Quality Engineering", "Qualitätsingenieur (m/w/d)"]:
            self.assertFalse(v(t), t)                 # no description: dropped
            self.assertFalse(v(t, factory), t)
            self.assertTrue(v(t, web), t)
        for t in ["Quality Assurance Engineer (m/w/d)", "QA Engineer", "Software Quality Engineer", "QE Engineer",
                  "Quality Engineer – Test Automation", "Quality & Evaluation Engineer AI & Agent (m/w/d)",
                  "Test Engineer (m/w/d)"]:
            self.assertTrue(v(t), t)                  # not generic: kept without description

    def test_sdet_qe_uat_and_ai_evaluation_titles_are_software_qa(self):
        v = lambda title, description="": scoring.software_qa_verdict(title, description)[0]
        factory = "IATF 16949, FMEA und 8D-Reports in der Fertigung, Lieferantenaudits"
        for title in ["Software Engineer in Test", "Software Developer in Test (m/f/x)", "Senior QE Engineer",
                      "UAT Specialist (m/w/d)", "Testberater SAP (m/w/d)", "AI Evaluation Engineer",
                      "LLM Evaluation Engineer (m/w/d)", "Evaluation Engineer (GenAI)", "AI Red Teaming Specialist",
                      "KI-Evaluation Spezialist (m/w/d)"]:
            self.assertTrue(v(title), title)
        self.assertTrue(v("Engineer in Test (m/w/d)", factory))                  # names software QA outright
        self.assertTrue(v("UAT Lead", factory))
        for title in ["Clinical Evaluation Manager", "Red Team Operator", "Site Reliability Engineer",
                      "Release Manager", "Model Validation Analyst"]:
            self.assertFalse(v(title), title)

    def test_sdet_qe_and_ai_evaluation_titles_earn_title_points(self):
        words = scoring.relevance_keywords(CFG)
        for title in ["Software Engineer in Test", "Senior Software Developer in Test", "Team Lead – Quality Engineering",
                      "QE Engineer", "Test Developer", "Testentwickler (m/w/d)", "Testberater (m/w/d)",
                      "UAT Specialist", "AI Evaluation Engineer", "Quality & Evaluation Engineer AI & Agent (m/w/d)"]:
            self.assertTrue(scoring.title_matches(title, words), title)

    def test_penalty_words_are_whole_words_and_consultancies_rank_lower(self):
        from jobhunter.pipeline import exclusion
        job = lambda title, company: scoring.enrich(Job(source="adzuna", title=title, company=company,
                                                        description="English is our working language."), CFG)
        consultancy = job("Test Automation Engineer (m/w/d)", "FERCHAU GmbH Niederlassung Mannheim")
        direct = job("Test Automation Engineer (m/w/d)", "Acme GmbH")
        self.assertEqual(direct.score - consultancy.score, -CFG["scoring"]["negative_keyword"])
        self.assertFalse(exclusion(CFG)(consultancy.title, consultancy.company))       # kept, not dropped
        self.assertTrue(exclusion(CFG)("Software Tester (m/w/d)", "Randstad Deutschland"))  # temp agency: dropped
        self.assertEqual(job("Salesforce QA Engineer", "Acme").score, job("Platform QA Engineer", "Acme").score)
        self.assertEqual(job("QA Engineer", "Kaltenbach GmbH").score, job("QA Engineer", "Acme GmbH").score)

    def test_german_detection(self):
        c = lambda text, lang: scoring.german_verdict(text, lang)[0]
        self.assertEqual(c("Sehr gute Deutschkenntnisse (C1) erforderlich", "de"), "required")
        self.assertEqual(c("Fluent German and English required", "en"), "required")
        self.assertEqual(c("Keine Deutschkenntnisse erforderlich, English only", "de"), "no")
        self.assertEqual(c("German is a plus", "en"), "plus")
        self.assertEqual(c("Our working language is English", "en"), "no")
        self.assertEqual(c("Wir suchen Verstärkung für unser Team und bieten Ihnen viel", "de"), "likely")

    def test_english_ok_from(self):
        f = scoring.english_ok_from
        self.assertFalse(f("likely", "mixed"))
        self.assertIsNone(f("likely", "en"))
        self.assertTrue(f("unlikely", "en"))
        self.assertIsNone(f("unknown", "unknown"))

    def test_language(self):
        self.assertEqual(scoring.detect_language("We are looking for a tester to join our team and you will work"), "en")
        self.assertEqual(scoring.detect_language("Wir suchen einen Tester für unser Team und Sie arbeiten mit uns"), "de")

    def test_seniority(self):
        self.assertEqual(scoring.detect_seniority("Senior QA Engineer"), "senior")
        self.assertEqual(scoring.detect_seniority("Junior Test Automation Engineer"), "junior")
        self.assertEqual(scoring.detect_seniority("Lead QA Engineer"), "very_senior")
        self.assertEqual(scoring.detect_seniority("Principal Software Tester"), "very_senior")
        self.assertEqual(scoring.detect_seniority("Werkstudent QA"), "working_student")
        self.assertEqual(scoring.detect_seniority("Praktikum QA"), "student")
        self.assertEqual(scoring.detect_seniority("QA Engineer (m/w/d)"), "unspecified")

    def test_seniority_preference_order_and_no_visa_bonus(self):
        desc = "We are looking for a QA engineer. English is our working language."
        titles = ["QA Engineer", "Senior QA Engineer", "Junior QA Engineer", "Lead QA Engineer", "Intern QA Engineer"]
        jobs = [scoring.enrich(Job(source="x", title=t, location="Berlin", description=desc), CFG) for t in titles]
        self.assertEqual(
            [j.seniority for j in jobs],
            ["unspecified", "senior", "junior", "very_senior", "student"],
        )
        self.assertEqual(sorted((j.score for j in jobs), reverse=True), [j.score for j in jobs])
        score_before = jobs[0].score
        jobs[0].visa = True
        self.assertEqual(scoring.score(jobs[0], CFG), score_before)

    def test_remote(self):
        j = Job(source="x", title="QA Engineer", location="Remote (Germany)")
        self.assertEqual(scoring.detect_remote(j), "remote")
        j = Job(source="x", title="QA Engineer", location="Berlin", description="Homeoffice möglich")
        self.assertEqual(scoring.detect_remote(j), "hybrid")
        j = Job(source="x", title="IT Support", location="Köln", description="Support for remote servers")
        self.assertEqual(scoring.detect_remote(j), "onsite")  # 'remote servers' must not count

    def test_scoring_order(self):
        good = Job(source="x", title="QA Automation Engineer (m/w/d)", location="Remote", remote_hint="remote",
                   description="We are looking for a QA engineer to join our team. You will write Playwright and "
                               "Pytest tests. English is our working language.",
                   posted=date.today().isoformat())
        bad = Job(source="x", title="Senior QA Manager", location="München",
                  description="Wir suchen Verstärkung. Sehr gute Deutschkenntnisse erforderlich.")
        scoring.enrich(good, CFG)
        scoring.enrich(bad, CFG)
        self.assertGreater(good.score, 60)
        self.assertLess(bad.score, 30)
        self.assertIn("Playwright", good.skills)
        self.assertTrue(good.english_ok)
        self.assertFalse(bad.english_ok)


class Database(unittest.TestCase):
    def job(self, url, title="QA Engineer (m/w/d)", company="Acme GmbH", source="arbeitnow"):
        j = Job(source=source, title=title, company=company, url=url)
        return scoring.enrich(j, CFG)

    def test_dedupe_flow(self):
        db = DB(":memory:")
        up = lambda j, **k: db.upsert(j, norm_url(j.url), content_key(j.company, j.title), "2026-01-01T00:00:00", **k)
        self.assertEqual(up(self.job("https://a.com/1")), "new")
        self.assertEqual(up(self.job("https://a.com/1?utm_source=x")), "seen")
        self.assertEqual(up(self.job("https://b.com/other", title="QA Engineer (f/m/x)", company="ACME", source="adzuna")), "dup")
        self.assertEqual(up(self.job("https://b.com/other", title="QA Engineer (f/m/x)", company="ACME", source="adzuna")), "seen")
        self.assertEqual(up(self.job("https://c.com/3", title="Test Engineer")), "new")
        self.assertEqual(db.count(), 2)
        self.assertTrue(db.known(norm_url("https://b.com/other")))

    def test_rescore_uses_company_sizes(self):
        from jobhunter.pipeline import rescore_all
        db = DB(":memory:")
        db.upsert(self.job("https://a.com/acme", company="Acme GmbH"), "https://a.com/acme", "acme", "2026-01-01")
        rescore_all(db, CFG)
        self.assertEqual(db.con.execute("SELECT top_company FROM jobs").fetchone()[0], 0)
        db.con.execute("INSERT INTO company_size(company_key, size, at) VALUES ('acme', 'large', '2026-01-02')")
        self.assertEqual(db.company_sizes(), {"acme": "large"})
        rescore_all(db, CFG)
        self.assertEqual(db.con.execute("SELECT top_company FROM jobs").fetchone()[0], 1)

    def test_rescore_reranks_old_working_student_verdicts_once(self):
        from jobhunter.pipeline import rescore_all
        db = DB(":memory:")
        j = self.job("https://a.com/ws", title="Werkstudent Softwaretest (m/w/d)")
        db.upsert(j, "https://a.com/ws", "ws", "2026-01-01T00:00:00")
        db.con.execute("UPDATE jobs SET seniority='student', ai_qa='no', ai_fit=10, ai_at='2026-01-02'")
        rescore_all(db, CFG)
        r = db.con.execute("SELECT seniority, ai_qa, ai_at FROM jobs").fetchone()
        self.assertEqual(tuple(r), ("working_student", None, None))
        db.con.execute("UPDATE jobs SET ai_qa='no', ai_at='2026-01-03'")
        rescore_all(db, CFG)
        self.assertEqual(db.con.execute("SELECT ai_qa FROM jobs").fetchone()[0], "no")   # only once

    def test_new_jobs_list_leaves_out_working_students(self):
        db = DB(":memory:")
        for url, title in [("https://a.com/1", "QA Engineer"), ("https://a.com/2", "Werkstudent QA Engineer")]:
            j = self.job(url, title=title, company=title)
            j.score = 90
            db.upsert(j, url, url, "2026-01-01T00:00:00")
        self.assertEqual([r["title"] for r in db.new_since("2026-01-01T00:00:00")], ["QA Engineer"])

    def test_alias_and_close(self):
        db = DB(":memory:")
        j = self.job("https://public/1", source="greenhouse:acme")
        db.upsert(j, norm_url("https://employer/apply/1"), "k1", "2026-01-01T00:00:00", alt_key=norm_url(j.url))
        self.assertTrue(db.known(norm_url("https://public/1")))
        self.assertEqual(db.close_missing("greenhouse:acme", "2026-01-02T00:00:00"), 1)
        self.assertEqual(len(db.top(10, "new")), 0)
        db.upsert(j, norm_url("https://employer/apply/1"), "k1", "2026-01-03T00:00:00")  # reappears
        self.assertEqual(len(db.top(10, "new")), 1)

    def test_dry_run_persists_nothing(self):
        import os, tempfile
        path = os.path.join(tempfile.mkdtemp(), "t.db")
        db = DB(path, dry_run=True)
        db.upsert(self.job("https://a.com/1"), "https://a.com/1", "k", "2026-01-01T00:00:00")
        db.commit()
        self.assertFalse(os.path.exists(path))

    def test_filter_rejects_expire_after_7_days(self):
        db = DB(":memory:")
        ago = lambda days: (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        old, recent = self.job("https://a.com/old", title="Bäcker"), self.job("https://a.com/recent", title="Koch")
        recent.description = "Full ad text. " * 400
        db.save_filter_reject(old, norm_url(old.url), ago(7.1), "irrelevant")
        db.save_filter_reject(recent, norm_url(recent.url), ago(6.9), "irrelevant")
        total, rows = db.filter_rejects()
        self.assertEqual((total, [r["title"] for r in rows]), (1, ["Koch"]))   # hidden right away (reading never writes)
        self.assertEqual(rows[0]["description"], recent.description)           # full details for those 7 days
        self.assertEqual(db.purge_filter_rejects(), 1)                         # deleted at the next run start
        self.assertEqual([r[0] for r in db.con.execute("SELECT title FROM relevance_rejects")], ["Koch"])

    def test_a_job_filtered_again_keeps_the_day_it_was_filtered_first(self):
        db = DB(":memory:")
        ago = lambda days: (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        first = ago(3)
        j = self.job("https://a.com/irrelevant", title="Bäcker")
        db.save_filter_reject(j, norm_url(j.url), first, "irrelevant")
        db.save_filter_reject(j, norm_url(j.url), ago(0), "excluded")          # every run sees the ad again
        _, rows = db.filter_rejects()
        self.assertEqual([(r["rejected_at"], r["reason"]) for r in rows], [(first, "excluded")])

    def test_old_databases_get_one_key_per_ad_once(self):
        import os, tempfile
        path = os.path.join(tempfile.mkdtemp(), "t.db")
        away = "https://de.jooble.org/away/77?p=1&pos={}&ckey=QA&scr={}"
        db = DB(path)
        db.con.execute("PRAGMA user_version=0")                                # as stored before: a key per search
        stored = self.job("https://de.jooble.org/desc/5?pos=1")
        db.con.execute("INSERT INTO jobs(url_key, title, url, status) VALUES(?, 'QA Engineer', ?, 'applied')",
                       (stored.url, stored.url))
        job_id = db.con.execute("SELECT id FROM jobs").fetchone()["id"]
        db.con.executemany("INSERT INTO aliases VALUES(?, ?)",
                           [(f"https://de.jooble.org/desc/6?pos={i}", job_id) for i in range(5)] + [("mail:abc", job_id)])
        db.con.executemany("INSERT INTO rejected VALUES(?)", [(away.format(i, i * 1.5),) for i in range(9)])
        for i in range(9):
            db.con.execute("INSERT INTO relevance_rejects(url_key, title, url, description, reason, rejected_at) "
                           "VALUES(?, 'Koch', ?, ?, 'irrelevant', ?)",
                           (away.format(i, i * 1.5), away.format(i, i * 1.5), f"text {i}", f"2026-12-2{i % 4}T10:0{i}:00"))
        db.con.execute("INSERT INTO relevance_rejects(url_key, title, rejected_at) VALUES('no-url:1f', 'Bäcker', '2026-12-20')")
        db.commit()
        db.con.close()

        db = DB(path)
        one = lambda sql: [r[0] for r in db.con.execute(sql)]
        self.assertEqual(one("SELECT url_key FROM jobs"), [norm_url(stored.url)])
        self.assertEqual(one("SELECT url FROM jobs"), [stored.url])            # the link itself stays complete
        self.assertEqual(sorted(one("SELECT url_key FROM aliases")), [norm_url("https://de.jooble.org/desc/6"), "mail:abc"])
        self.assertEqual(one("SELECT url_key FROM rejected"), [norm_url(away.format(0, 0))])
        rows = db.con.execute("SELECT url_key, description FROM relevance_rejects ORDER BY url_key").fetchall()
        self.assertEqual([tuple(r) for r in rows], [(norm_url(away.format(0, 0)), "text 7"), ("no-url:1f", None)])  # the newest
        self.assertTrue(db.known(norm_url(away.format(99, 1))))
        self.assertEqual(db.con.execute("PRAGMA user_version").fetchone()[0], 1)
        db.con.close()

    def test_compact_gives_the_space_of_deleted_rows_back(self):
        import os, tempfile
        path = os.path.join(tempfile.mkdtemp(), "t.db")
        db = DB(path)
        db.con.executemany("INSERT INTO relevance_rejects(url_key, description, rejected_at) VALUES(?, ?, '2026-11-01')",
                           [(f"https://x/{i}", "text " * 800) for i in range(500)])
        db.commit()
        self.assertFalse(db.compact(min_free_mb=1))                            # nothing deleted yet
        db.purge_filter_rejects()
        self.assertTrue(db.compact(min_free_mb=1))
        db.con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.assertLess(os.path.getsize(path), 300_000)
        db.con.close()

    def test_reading_filter_review_never_takes_the_write_lock(self):
        """The dashboard reads the Filter Review while a run may be writing: reading must not open a write
        transaction, or the next writer waits 30 s and fails with 'database is locked'."""
        import os, tempfile
        path = os.path.join(tempfile.mkdtemp(), "t.db")
        dashboard = DB(path)
        dashboard.filter_rejects()
        dashboard.filter_rejects(q="qa")
        self.assertFalse(dashboard.con.in_transaction)
        run = DB(path)
        run.con.execute("PRAGMA busy_timeout=0")                      # fail at once instead of waiting
        j = self.job("https://a.com/irrelevant", title="Bäcker")
        run.save_filter_reject(j, norm_url(j.url), "2026-11-30T00:00:00+00:00", "irrelevant")
        run.commit()
        dashboard.con.close()
        run.con.close()

    def test_filter_rejects_searches_job_fields(self):
        db = DB(":memory:")
        j = self.job("https://a.com/qa", title="QA Engineer", company="Acme Berlin")
        from datetime import datetime, timedelta, timezone
        yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")
        db.save_filter_reject(j, norm_url(j.url), yesterday,  # Filter Review shows the last 7 days
                              "Location is outside the configured Germany/Europe coverage")
        total, rows = db.filter_rejects(q="acme")
        self.assertEqual(total, 1)
        self.assertEqual(rows[0]["title"], "QA Engineer")

    def test_dashboard_can_read_while_a_run_is_writing(self):
        import os, tempfile
        path = os.path.join(tempfile.mkdtemp(), "t.db")
        writer = DB(path)
        self.assertEqual(writer.con.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        writer.upsert(self.job("https://a.com/1"), "https://a.com/1", "k1", "2026-01-01T00:00:00")
        writer.commit()
        writer.upsert(self.job("https://a.com/2", title="Test Engineer"), "https://a.com/2", "k2", "2026-01-01T00:00:00")
        reader = DB(path)  # the write above is not committed yet: a rollback journal could block this reader
        reader.con.execute("PRAGMA busy_timeout=0")
        self.assertEqual(reader.count(), 1)
        writer.commit()
        self.assertEqual(reader.count(), 2)
        reader.con.close()
        writer.con.close()


AD = ("We are looking for a Quality Assurance Engineer to join our team in Braunschweig. You will design automated "
      "tests with Playwright and Python, review requirements, report defects and work closely with developers "
      "in an agile Scrum team. English is our working language; German is a plus.")
OTHER_AD = ("Our hospital group needs a quality manager for medical devices: audits, ISO 13485 documentation, "
            "supplier visits, risk files and training of nursing staff across five clinics in Lower Saxony.")


def posting(company, location="Braunschweig", description=AD, posted="2026-12-10", title="Quality Assurance Engineer"):
    return {"company": company, "title": title, "location": location, "description": description,
            "posted": posted, "first_seen": posted + "T08:00:00+00:00"}


class SameJobAcrossPortals(unittest.TestCase):
    """One job posted on several portals under slightly different employer names is one job."""

    def test_same_employer_by_name(self):
        from jobhunter.core import same_employer
        for a, b in [("Trimble Services GmbH", "Trimble Inc."), ("Materna", "Materna Information & Communications SE"),
                     ("rohlik", "Rohlik Group"), ("Deutsche Apotheker- und Ärztebank", "Deutsche Apotheker- und Ärztebank eG"),
                     ("BarmeniaGothaer", "Barmenia")]:
            self.assertTrue(same_employer(a, b), (a, b))
        for a, b in [("Deutsche Bahn AG", "Deutsche Bank AG"), ("TÜV SÜD", "TÜV Rheinland"), ("DB Systel", "DB Cargo"),
                     ("SAP SE", "Sartorius AG"), ("Acme", ""), ("Stadtwerke München", "Stadtwerke Köln")]:
            self.assertFalse(same_employer(a, b), (a, b))

    def test_place_words_ignore_country_and_state(self):
        from jobhunter.core import place_words
        self.assertTrue(place_words("Munich, Bavaria, Germany") & place_words("München"))
        self.assertTrue(place_words("Düsseldorf, North Rhine-Westphalia") & place_words("Dusseldorf"))
        self.assertFalse(place_words("Berlin, Germany") & place_words("Hamburg, Germany"))
        self.assertFalse(place_words("Nuremberg, Bavaria") & place_words("Augsburg, Bavaria, Germany"))

    def test_same_ad_text_is_the_same_job(self):
        from jobhunter.core import same_job
        a = posting("Trimble Services GmbH")
        b = posting("Trimble Inc.", location="Germany", posted="2026-11-01")  # a month apart, place unknown
        self.assertTrue(same_job(a, b))

    def test_short_snippets_count_when_place_and_date_match(self):
        from jobhunter.core import same_job
        a = posting("Bertrandt Group", location="Schwäbisch Hall, Baden-Württemberg", description="Test Engineer")
        b = posting("Bertrandt", location="Schwäbisch Hall", description="", posted="2026-12-12")
        self.assertTrue(same_job(a, b))
        self.assertFalse(same_job(a, {**b, "posted": "2027-01-20"}), "seven weeks apart")
        self.assertFalse(same_job(a, {**b, "location": "Ingolstadt"}), "another city")

    def test_different_jobs_stay_apart(self):
        from jobhunter.core import same_job
        a = posting("Trimble Services GmbH")
        self.assertFalse(same_job(a, posting("Trimble Inc.", title="Software Developer")))
        self.assertFalse(same_job(posting("Deutsche Bahn AG"), posting("Deutsche Bank AG")))
        self.assertFalse(same_job(a, posting("Trimble Inc.", location="Germany", description=OTHER_AD)))


class DuplicatesInTheDatabase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.db = DB(os.path.join(self.dir, "jobs.db"))

    def tearDown(self):
        self.db.con.close()

    def add(self, url, company, source="jooble", by_content=True, **kw):
        p = posting(company, **kw)
        job = Job(source=source, title=p["title"], company=company, url=url, location=p["location"],
                  description=p["description"], posted=p["posted"])
        return self.db.upsert(job, norm_url(url), content_key(company, job.title), p["first_seen"],
                              by_content=by_content)

    def rows(self):
        return [dict(r) for r in self.db.con.execute("SELECT * FROM jobs ORDER BY id")]

    def test_same_job_from_another_portal_is_a_duplicate(self):
        self.assertEqual(self.add("https://jooble.org/1", "Trimble Services GmbH"), "new")
        self.assertEqual(self.add("https://linkedin.com/jobs/2", "Trimble Inc.", source="linkedin"), "dup")
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.rows()[0]["sources"], "jooble,linkedin")
        self.assertTrue(self.db.known(norm_url("https://linkedin.com/jobs/2")))
        self.assertEqual(self.add("https://x.com/3", "Trimble Inc.", title="Software Developer"), "new")

    def test_stored_duplicates_merge_and_keep_your_work(self):
        self.add("https://jooble.org/1", "Trimble Services GmbH", by_content=False, posted="2026-12-09")
        self.add("https://linkedin.com/jobs/2", "Trimble Inc.", source="linkedin", by_content=False)
        first, second = [r["id"] for r in self.rows()]
        self.db.set_notes(first, "asked Anna")
        self.db.set_status(second, "applied")
        self.db.con.execute("INSERT INTO aliases(url_key, job_id) VALUES('https://old/link', ?)", (first,))

        self.assertEqual(self.db.merge_duplicates(), 1)

        [kept] = self.rows()
        self.assertEqual((kept["id"], kept["status"], kept["notes"]), (second, "applied", "asked Anna"))
        self.assertEqual(kept["sources"], "jooble,linkedin")
        self.assertEqual(kept["first_seen"][:10], "2026-12-09")
        for url in ("https://jooble.org/1", "https://old/link"):
            self.assertTrue(self.db.known(norm_url(url)), url)
        self.assertEqual(self.db.merge_duplicates(), 0)

    def test_the_job_with_an_application_is_kept(self):
        self.add("https://jooble.org/1", "Trimble Services GmbH", by_content=False)
        self.add("https://linkedin.com/jobs/2", "Trimble Inc.", source="linkedin", by_content=False)
        second = self.rows()[1]["id"]
        os.makedirs(os.path.join(self.dir, "applications"))
        with open(os.path.join(self.dir, "applications", "index.json"), "w", encoding="utf-8") as f:
            json.dump({str(second): "Trimble QA"}, f)
        self.db.merge_duplicates()
        self.assertEqual([r["id"] for r in self.rows()], [second])

    def test_two_applications_are_never_merged(self):
        self.add("https://jooble.org/1", "Trimble Services GmbH", by_content=False)
        self.add("https://linkedin.com/jobs/2", "Trimble Inc.", source="linkedin", by_content=False)
        ids = [r["id"] for r in self.rows()]
        os.makedirs(os.path.join(self.dir, "applications"))
        with open(os.path.join(self.dir, "applications", "index.json"), "w", encoding="utf-8") as f:
            json.dump({str(i): f"app {i}" for i in ids}, f)
        self.assertEqual(self.db.merge_duplicates(), 0)
        self.assertEqual(len(self.rows()), 2)


class Parsers(unittest.TestCase):
    def test_personio(self):
        xml = """<workzag-jobs><position><id>42</id><office>Berlin</office><name>QA Engineer (m/w/d)</name>
        <jobDescriptions><jobDescription><name>Tasks</name><value>&lt;p&gt;Write tests&lt;/p&gt;</value></jobDescription>
        </jobDescriptions><seniority>entry-level</seniority><createdAt>2024-05-02T10:00:00+00:00</createdAt></position></workzag-jobs>"""
        jobs = list(ats.parse_personio(xml, {"ats": "personio", "slug": "acme", "name": "Acme"}))
        self.assertEqual(jobs[0].url, "https://acme.jobs.personio.de/job/42")
        self.assertEqual(jobs[0].location, "Berlin")
        self.assertEqual(jobs[0].posted, "2024-05-02")
        self.assertIn("Write tests", strip_html(jobs[0].description))

    def test_personio_remote_and_description(self):
        xml = """<workzag-jobs><position><id>99</id><office>Berlin</office><name>QA Engineer</name>
        <schedule>Full-time, Remote</schedule><jobDescriptions><jobDescription><name>Tasks</name>
        <value>&lt;p&gt;Automate software tests&lt;/p&gt;</value></jobDescription></jobDescriptions>
        <seniority>mid-level</seniority><createdAt>2026-11-21T10:00:00+00:00</createdAt></position></workzag-jobs>"""
        jobs = list(ats.parse_personio(xml, {"ats": "personio", "slug": "personio", "name": "Personio"}))
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].url, "https://personio.jobs.personio.de/job/99")
        self.assertEqual(jobs[0].location, "Berlin")
        self.assertEqual(jobs[0].remote_hint, "remote")
        self.assertEqual(jobs[0].posted, "2026-11-21")
        self.assertIn("Automate software tests", strip_html(jobs[0].description))

    def test_greenhouse_lever(self):
        e = {"ats": "greenhouse", "slug": "acme", "name": "Acme"}
        g = list(ats.parse_greenhouse({"jobs": [{"title": "SDET", "absolute_url": "https://x/1",
              "location": {"name": "Berlin"}, "content": "&lt;p&gt;Hi&lt;/p&gt;", "updated_at": "2026-01-02T00:00:00Z"}]}, e))
        self.assertEqual((g[0].title, g[0].location, g[0].posted), ("SDET", "Berlin", "2026-01-02"))
        l = list(ats.parse_lever([{"text": "QA", "hostedUrl": "https://l/1", "workplaceType": "remote",
              "categories": {"location": "Berlin"}, "createdAt": 1700000000000}], e))
        self.assertEqual((l[0].remote_hint, l[0].posted), ("remote", "2023-11-14"))

    def test_ashby(self):
        e = {"ats": "ashby", "slug": "DeepL", "name": "DeepL"}
        data = {"jobs": [
            {"title": "QA Engineer", "jobUrl": "https://jobs.ashbyhq.com/DeepL/1", "applyUrl": "https://jobs.ashbyhq.com/DeepL/1/application",
             "location": "Cologne", "address": {"postalAddress": {"addressLocality": "Cologne", "addressCountry": "Germany"}},
             "secondaryLocations": [{"location": "Berlin", "address": {"postalAddress": {"addressCountry": "Germany"}}}],
             "isRemote": True, "workplaceType": "Hybrid", "publishedAt": "2026-12-01T06:27:37.168+00:00",
             "descriptionPlain": "Write Playwright tests.", "isListed": True},
            {"title": "Hidden", "jobUrl": "https://jobs.ashbyhq.com/DeepL/2", "location": "London", "isListed": False}]}
        jobs = list(ats.parse_ashby(data, e))
        self.assertEqual(len(jobs), 1)                                   # unlisted jobs are left out
        j = jobs[0]
        self.assertEqual((j.source, j.company, j.title, j.posted), ("ashby:DeepL", "DeepL", "QA Engineer", "2026-12-01"))
        self.assertEqual(j.location, "Cologne, Germany; Berlin, Germany")
        self.assertEqual((j.remote_hint, j.apply_url), ("hybrid", "https://jobs.ashbyhq.com/DeepL/1/application"))
        self.assertIn("Playwright", j.description)

    def test_recruitee(self):
        e = {"ats": "recruitee", "slug": "acme", "name": "Acme"}
        data = {"offers": [{"title": "Test Automation Engineer", "careers_url": "https://acme.recruitee.com/o/qa",
                            "careers_apply_url": "https://acme.recruitee.com/o/qa/c/new", "location": "Berlin, Germany",
                            "country": "Germany", "remote": True, "hybrid": False, "company_name": "Acme GmbH",
                            "published_at": "2026-12-15 10:26:39 UTC", "description": "<p>Cypress</p>",
                            "requirements": "<ul><li>English</li></ul>", "status": "published"}]}
        j = list(ats.parse_recruitee(data, e))[0]
        self.assertEqual((j.source, j.company, j.location), ("recruitee:acme", "Acme GmbH", "Berlin, Germany"))
        self.assertEqual((j.url, j.apply_url, j.remote_hint), ("https://acme.recruitee.com/o/qa",
                                                               "https://acme.recruitee.com/o/qa/c/new", "remote"))
        self.assertTrue(j.posted.startswith("2026-12-15"))
        self.assertIn("Cypress", j.description)
        self.assertIn("English", j.description)

    def test_bundesagentur_both_shapes(self):
        v6 = {"ergebnisliste": [{"referenznummer": "10000-1-S", "titel": "Tester", "arbeitgeber": "Acme",
                                 "arbeitsort": {"ort": "Cottbus", "region": "Brandenburg"}}]}
        v4 = {"stellenangebote": [{"refnr": "10000-2-S", "beruf": "Softwaretester", "arbeitgeber": "Beta",
                                   "arbeitsort": {"ort": "Berlin"}, "externeUrl": "https://beta.jobs/2"}]}
        a = [BA.parse_item(i, "ho") for i in BA.items(v6)]
        b = [BA.parse_item(i) for i in BA.items(v4)]
        self.assertEqual(a[0][0].location, "Cottbus, Brandenburg")
        self.assertEqual(a[0][0].remote_hint, "hybrid")
        self.assertEqual(b[0][0].apply_url, "https://beta.jobs/2")
        self.assertTrue(a[0][0].url.endswith("10000-1-S"))

    def test_bundesagentur_real_v6_shape(self):
        it = {"stellenangebotsTitel": "Lead QA Automation Engineer - BundesMessenger (m/w/d)", "firma": "BWI GmbH",
              "referenznummer": "13509-00002111170001-S", "homeofficemoeglich": True,
              "homeofficetyp": "NACH_VEREINBARUNG", "datumErsteVeroeffentlichung": "2026-08-25",
              "stellenlokationen": [{"adresse": {"ort": c}} for c in ("Berlin", "Leipzig", "Ulm, Donau", "Hamburg", "Bonn")]}
        job, ref = BA.parse_item(it)
        self.assertEqual(job.title, "Lead QA Automation Engineer - BundesMessenger (m/w/d)")
        self.assertEqual(job.company, "BWI GmbH")
        self.assertEqual(job.location, "Berlin; Leipzig; Ulm, Donau (+2 more)")
        self.assertEqual((job.posted, job.remote_hint), ("2026-08-25", "hybrid"))
        it2 = {"stellenangebotsTitel": "QA Automation & DevOps Engineer (m/f/x)", "firma": "Lawo AG",
               "referenznummer": "10001-1", "homeofficemoeglich": True, "homeofficetyp": "ANGABE_IN_PROZENT",
               "homeofficeprozent": 60, "stellenlokationen": [{"adresse": {"ort": "Rastatt"}}]}
        self.assertEqual(BA.parse_item(it2)[0].remote_hint, "hybrid")
        it2["homeofficeprozent"] = 100
        self.assertEqual(BA.parse_item(it2)[0].remote_hint, "remote")

    def test_arbeitnow_only_german_site(self):
        data = {"data": [{"title": "QA", "url": "https://www.arbeitnow.com/jobs/a"},
                         {"title": "QA", "url": "https://www.arbeitnow.ch/jobs/b"},
                         {"title": "QA", "url": "https://www.arbeitnow.nl/jobs/c"}]}
        self.assertEqual([j.url for j in ARBEITNOW.parse(data, ["arbeitnow.com"])], ["https://www.arbeitnow.com/jobs/a"])
        self.assertEqual(len(list(ARBEITNOW.parse(data))), 3)

    def test_arbeitnow_foreign_site_remote_open_to_germany(self):
        data = {"data": [
            {"title": "QA", "url": "https://www.arbeitnow.ch/jobs/a", "remote": True, "location": "Remote, Germany or Switzerland"},
            {"title": "QA", "url": "https://www.arbeitnow.ch/jobs/b", "remote": True, "location": "Remote - Switzerland"},
            {"title": "QA", "url": "https://www.arbeitnow.nl/jobs/c", "remote": False, "location": "Germany"}]}
        urls = [j.url for j in ARBEITNOW.parse(data, ["arbeitnow.com"])]
        self.assertEqual(urls, ["https://www.arbeitnow.ch/jobs/a"])

    def test_geo_ok(self):
        g = lambda loc: scoring.geo_ok(loc, CFG)
        for ok in ["", "Remote", "Berlin", "Remote (EU)", "London, UK; Munich, Germany", "Frankfurt am Main",
                   "Remote - Germany", "EMEA", "Hybrid, Hamburg", "Abstatt, DE", "Reutlingen, DE",
                   "Berlin, DEU"]:
            self.assertTrue(g(ok), ok)
        for bad in ["San Francisco, CA", "Remote - US", "London, UK", "Toronto, Canada", "Warsaw, Poland",
                    "Rio de Janeiro", "Palma de Mallorca"]:
            self.assertFalse(g(bad), bad)

        cfg = dict(CFG)
        cfg["geo"] = dict(CFG["geo"], eu_country_codes=["FR", "NL"])
        self.assertTrue(scoring.geo_ok("Paris, FR", cfg))
        self.assertTrue(scoring.geo_ok("Amsterdam, NL", cfg))
        self.assertFalse(scoring.geo_ok("Paris, fr", cfg))

    def test_title_exclusions_from_config(self):
        import re
        rx = re.compile("|".join(CFG["filters"]["exclude_title_regex"]), re.I)
        for t in ["AI Speech Tester (Italian native speaker - Switzerland regional variant)", "AI Tester with French",
                  "App Testers wanted in Switzerland!", "Associate Support Engineer (Dutch Speaking)",
                  "Global Support Engineer (CTP equipment)"]:
            self.assertTrue(rx.search(t), t)
        for t in ["QA Engineer (m/w/d)", "Software Test Engineer", "IT Support Engineer", "Junior Tester",
                  "Werkstudent QA", "Praktikum QA", "QA Intern"]:
            self.assertFalse(rx.search(t), t)

    def test_linkedin_guest_parse(self):
        sample_html = '''
        <li>
          <div class="base-card" data-entity-urn="urn:li:jobPosting:12345678">
            <a class="base-card__full-link" href="https://de.linkedin.com/jobs/view/test-job-12345678?refId=abc">
              <span class="sr-only">QA Automation Engineer</span>
            </a>
            <div class="base-search-card__info">
              <h3 class="base-search-card__title">QA Automation Engineer (m/w/d)</h3>
              <h4 class="base-search-card__subtitle">
                <a class="hidden-nested-link" href="https://de.linkedin.com/company/acme">Acme Corp</a>
              </h4>
              <div class="base-search-card__metadata">
                <span class="job-search-card__location">Berlin, Germany</span>
                <time datetime="2026-11-17">2 hours ago</time>
              </div>
            </div>
          </div>
        </li>
        '''
        jobs = [j for j, _ in SOURCES["linkedin"].cards(sample_html)]
        self.assertEqual(len(jobs), 1)
        j = jobs[0]
        self.assertEqual(j.source, "linkedin")
        self.assertEqual(j.title, "QA Automation Engineer (m/w/d)")
        self.assertEqual(j.company, "Acme Corp")
        self.assertEqual(j.location, "Berlin, Germany")
        self.assertEqual(j.url, "https://de.linkedin.com/jobs/view/test-job-12345678")
        two_hours_ago = datetime.now(timezone.utc) - timedelta(hours=2)   # "2 hours ago", not a fixed month
        self.assertLess(abs((datetime.fromisoformat(j.posted) - two_hours_ago).total_seconds()), 300)
        undated = sample_html.replace('<time datetime="2026-11-17">2 hours ago</time>', "")
        self.assertEqual(SOURCES["linkedin"].cards(undated)[0][0].posted, "")  # not "just now"

    def test_stepstone_parse(self):
        sample_html = '''
        <article data-at="job-item">
          <a data-at="job-item-title" href="https://www.stepstone.de/stellenangebote--QA-Tester-Berlin-Acme--123-inline.html">
            QA Tester (m/w/d)
          </a>
          <span data-at="job-item-company-name"><span data-genesis-element="TEXT"><div>Acme Corp</div></span></span>
          <span data-at="job-item-location"><span data-genesis-element="TEXT">Berlin</span></span>
          <div data-at="jobcard-content">Testing and automation with Playwright.</div>
          <time data-at="job-item-timeago">vor 2 Stunden</time>
        </article>
        '''
        jobs = [j for j, _ in SOURCES["stepstone"].cards(sample_html)]
        self.assertEqual(len(jobs), 1)
        j = jobs[0]
        self.assertEqual(j.source, "stepstone")
        self.assertEqual(j.title, "QA Tester (m/w/d)")
        self.assertEqual(j.company, "Acme Corp")
        self.assertEqual(j.location, "Berlin")
        self.assertEqual(j.url, "https://www.stepstone.de/stellenangebote--QA-Tester-Berlin-Acme--123-inline.html")
        self.assertEqual(j.description, "Testing and automation with Playwright.")

    def test_xing_parse(self):
        sample_html = '''
        <article>
          <a href="/jobs/berlin-qa-tester-12345"></a>
          <h2 data-testid="job-teaser-list-title">QA Tester (m/w/d)</h2>
          <p class="Company" data-xds="ProfileImage" title="Acme Tech GmbH"></p>
          <p class="multi-location">Berlin</p>
          <ul class="summary__List">
            <li class="summary__Item">Automatisierung von Tests.</li>
          </ul>
        </article>
        '''
        jobs = [j for j, _ in SOURCES["xing"].cards(sample_html)]
        self.assertEqual(len(jobs), 1)
        j = jobs[0]
        self.assertEqual(j.source, "xing")
        self.assertEqual(j.title, "QA Tester (m/w/d)")
        self.assertEqual(j.company, "Acme Tech GmbH")
        self.assertEqual(j.location, "Berlin")
        self.assertEqual(j.url, "https://www.xing.com/jobs/berlin-qa-tester-12345")
        self.assertEqual(j.description, "Automatisierung von Tests.")


EJ_CARD = ('<div id="{id}" class="job js-job min-h-40 w-full" itemprop="itemListElement"><div class="p-3">'
           '<a href="/clickout/{id}?ql=q&amp;sig=abc&amp;e={e}&amp;prev=X&amp;p=1" class="js-joblink" itemprop="url" '
           'source="stepstone"><svg class="h-7 w-7 text-gray-400"><path d="M0"></path></svg>'
           '<h3 class="h-full pl-1" itemprop="title">{title}</h3></a><ul class="space-y-1">{items}</ul>'
           '<div class="mr-4 flex-1 pt-0 text-sm leading-5 text-gray-400 sm:pt-3"><img src="x.gif" alt="Logo">'
           '{snippet}</div></div></div><!-- end result -->')


class EnglishJobsSource(unittest.TestCase):
    def page(self, e="1"):
        li = lambda *xs: "".join(f'<li class="flex text-sm"> {x}</li>' for x in xs)
        return ('<div id="results">'
                + EJ_CARD.format(id="f636b09a141c11de", e=e, title="QA Automation Engineer (m/f/d)",
                                 items=li("Acme GmbH", "Berlin", "November 1"),
                                 snippet="You write <em>Playwright</em> tests &amp; review code.")
                + EJ_CARD.format(id="1404189330969c34", e=e, title="Software Tester", items=li("Beta AG", "today"),
                                 snippet="Manual and automated testing.") + "</div>")

    def test_cards_parse_and_keep_a_stable_url(self):
        src = SOURCES["englishjobs"]
        jobs = [j for j, _ in src.cards(self.page())]
        self.assertEqual([j.title for j in jobs], ["QA Automation Engineer (m/f/d)", "Software Tester"])
        a, b = jobs
        self.assertEqual((a.company, a.location), ("Acme GmbH", "Berlin"))
        self.assertEqual(a.url, "https://englishjobs.de/clickout/f636b09a141c11de")
        self.assertEqual(a.description, "You write Playwright tests & review code.")
        self.assertRegex(a.posted, r"^\d{4}-11-01$")
        self.assertEqual(b.location, "")                       # no location line: the date is not a place
        self.assertEqual(b.posted, datetime.now(timezone.utc).date().isoformat())
        # the signed link parameters change on every page load; the stored URL must not
        self.assertEqual([j.url for j, _ in src.cards(self.page(e="2"))], [a.url, b.url])

    def test_search_url_and_dates(self):
        from jobhunter.sources.scrapers import _posted
        src = SOURCES["englishjobs"]
        self.assertEqual(src.search({}, "Test Engineer", 0), ("https://englishjobs.de/jobs/Test_Engineer", {"sort": "date"}))
        self.assertEqual(src.search({}, "QA", 2)[1], {"sort": "date", "page": 3})
        today = date(2026, 11, 30)
        self.assertEqual(_posted("November 1", today), "2026-11-01")
        self.assertEqual(_posted("December 24", today), "2025-12-24")    # no year given: never in the future
        self.assertEqual(_posted("Acme GmbH", today), "")

    def test_listing_counts_as_english_unless_the_text_asks_for_german(self):
        j = scoring.enrich(Job(source="englishjobs", title="QA Engineer", company="Acme",
                               description="Join our QA team."), CFG)
        self.assertEqual((j.german_required, j.english_ok), ("no", True))
        j = scoring.enrich(Job(source="englishjobs", title="QA Engineer", company="Acme",
                               description="Fluent German (C1) required."), CFG)
        self.assertEqual(j.german_required, "required")
        j = scoring.enrich(Job(source="arbeitnow", title="QA Engineer", company="Acme",
                               description="Join our QA team."), CFG)
        self.assertNotEqual(j.german_required, "no")             # other sources: no hint


class RunWindow(unittest.TestCase):
    """API sources turn the run window into site parameters and read pages until the window is covered."""

    class FakeHttp:
        def __init__(self, page_len):
            self.page_len, self.calls = page_len, []

        def json(self, url, params=None, headers=None):
            self.calls.append(dict(params or {}))
            n = len(self.calls)
            if "adzuna" in url:
                return {"results": [{"title": "QA", "redirect_url": f"https://a/{n}-{i}"} for i in range(self.page_len(n))]}
            return {"ergebnisliste": [{"referenznummer": f"{n}-{i}", "titel": "QA"} for i in range(self.page_len(n))]}

    def ctx(self, days=3):
        hits = []
        return SimpleNamespace(keywords=["QA"], known=lambda u: True, relevant_title=lambda t: False,
                               since=datetime.now(timezone.utc) - timedelta(days=days), window_days=days,
                               cap_hit=hits.append), hits

    BA_CFG = {"sources": {"bundesagentur": {"pages": 20, "size": 50, "include_remote_search": False}}}

    def test_bundesagentur_window_and_paging(self):
        http, (ctx, hits) = self.FakeHttp(lambda n: 50 if n < 3 else 10), self.ctx(3)
        list(BA.fetch(self.BA_CFG, http, ctx))
        self.assertEqual(len(http.calls), 3)                      # stops on the short page
        self.assertEqual(http.calls[0]["veroeffentlichtseit"], 3)
        self.assertEqual(hits, [])
        http, (ctx, hits) = self.FakeHttp(lambda n: 50), self.ctx(3)
        list(BA.fetch(self.BA_CFG, http, ctx))
        self.assertEqual(len(http.calls), 20)                     # page ceiling
        self.assertEqual(hits, ["'QA'"])

    @mock.patch.dict(os.environ, {"ADZUNA_APP_ID": "i", "ADZUNA_APP_KEY": "k"})
    def test_adzuna_window(self):
        http, (ctx, hits) = self.FakeHttp(lambda n: 50 if n < 2 else 5), self.ctx(7)
        list(SOURCES["adzuna"].fetch({"sources": {"adzuna": {"pages": 20}}}, http, ctx))
        self.assertEqual(len(http.calls), 2)
        self.assertEqual((http.calls[0]["max_days_old"], http.calls[0]["sort_by"]), (7, "date"))

    @mock.patch.dict(os.environ, {"ADZUNA_APP_ID": "i", "ADZUNA_APP_KEY": "k"})
    def test_api_sources_without_window(self):
        bare = SimpleNamespace(keywords=["QA"], known=lambda u: True, relevant_title=lambda t: False)
        http = self.FakeHttp(lambda n: 1)
        list(BA.fetch(self.BA_CFG, http, bare))
        self.assertNotIn("veroeffentlichtseit", http.calls[0])
        http = self.FakeHttp(lambda n: 1)
        list(SOURCES["adzuna"].fetch({"sources": {"adzuna": {}}}, http, bare))
        self.assertNotIn("max_days_old", http.calls[0])


class AdzunaKeys(unittest.TestCase):
    """Several Adzuna keys: one key at a time. When the key in use hits its usage limit, the same run carries on
    with the next key (after the last key: the first again); the next run starts with the key now in use."""
    ENV = {"ADZUNA_APP_ID": "appid0001", "ADZUNA_APP_KEY": "appkey0001",
           "ADZUNA_APP_ID_2": "appid0002", "ADZUNA_APP_KEY_2": "appkey0002"}
    CFG = {"sources": {"adzuna": {}}}

    class Http:
        """limited: app IDs over their limit after `works` good calls; retry_error: the limit arrives the way the
        retrying HTTP client reports it (RetryError "too many 429 error responses")."""
        def __init__(self, limited=(), works=0, retry_error=False, error=None):
            self.limited, self.works, self.retry_error, self.error, self.calls = set(limited), works, retry_error, error, []

        def json(self, url, params=None, headers=None):
            app = params["app_id"]
            self.calls.append(app)
            if self.error:
                raise self.error
            if app in self.limited and self.calls.count(app) > self.works:
                if self.retry_error:
                    raise requests.exceptions.RetryError(
                        "Max retries exceeded (Caused by ResponseError('too many 429 error responses'))")
                r = requests.Response()
                r.status_code = 429
                raise requests.HTTPError("429 Client Error: Too Many Requests", response=r)
            return {"results": [{"title": "QA", "redirect_url": f"https://a/{len(self.calls)}"}]}

    @staticmethod
    def ctx(meta):
        return SimpleNamespace(keywords=["QA", "SDET"], known=lambda u: True, relevant_title=lambda t: False,
                               meta_get=lambda k, d=None: meta.get(k, d), meta_set=meta.__setitem__)

    def fetch(self, http, meta):
        return list(SOURCES["adzuna"].fetch(self.CFG, http, self.ctx(meta)))

    def setUp(self):
        patcher = mock.patch.dict(os.environ, self.ENV)
        patcher.start()
        self.addCleanup(patcher.stop)
        for k in [k for k in os.environ if k.startswith("ADZUNA_") and k not in self.ENV]:
            os.environ.pop(k)                                    # patch.dict restores the whole environment

    def test_uses_the_key_saved_for_this_run(self):
        http = self.Http()
        self.assertEqual(len(self.fetch(http, {"adzuna:key": "1"})), 2)
        self.assertEqual(set(http.calls), {"appid0002"})

    def test_limit_mid_run_carries_on_with_the_next_key(self):
        """Key 1 works for the first search, then hits its limit: the same run finishes with key 2."""
        meta, http = {}, self.Http(limited={"appid0001"}, works=1)
        self.assertEqual(len(self.fetch(http, meta)), 2)               # no search lost
        self.assertEqual(http.calls, ["appid0001", "appid0001", "appid0002"])
        self.assertEqual(str(meta["adzuna:key"]), "1")                 # the next run starts with key 2
        http = self.Http(limited={"appid0001"})
        self.assertEqual(len(self.fetch(http, meta)), 2)
        self.assertEqual(set(http.calls), {"appid0002"})

    def test_after_the_last_key_it_goes_back_to_the_first(self):
        meta, http = {"adzuna:key": "1"}, self.Http(limited={"appid0002"})
        self.assertEqual(len(self.fetch(http, meta)), 2)
        self.assertEqual(http.calls, ["appid0002", "appid0001", "appid0001"])
        self.assertEqual(str(meta["adzuna:key"]), "0")

    def test_four_keys_hand_over_in_order(self):
        """Keys 1-3 used up: the same run walks on to key 4 and the next run starts there."""
        os.environ.update({"ADZUNA_APP_ID_3": "appid0003", "ADZUNA_APP_KEY_3": "appkey0003",
                           "ADZUNA_APP_ID_4": "appid0004", "ADZUNA_APP_KEY_4": "appkey0004"})
        meta, http = {}, self.Http(limited={"appid0001", "appid0002", "appid0003"})
        self.assertEqual(len(self.fetch(http, meta)), 2)
        self.assertEqual(http.calls, ["appid0001", "appid0002", "appid0003", "appid0004", "appid0004"])
        self.assertEqual(str(meta["adzuna:key"]), "3")

    def test_retry_error_from_429s_counts_as_the_limit(self):
        meta, http = {}, self.Http(limited={"appid0001"}, retry_error=True)
        self.assertEqual(len(self.fetch(http, meta)), 2)
        self.assertEqual(str(meta["adzuna:key"]), "1")

    def test_every_key_used_up_fails_the_run(self):
        meta, http = {}, self.Http(limited={"appid0001", "appid0002"})
        with self.assertRaisesRegex(RuntimeError, "all 2 Adzuna keys hit their usage limit"):
            self.fetch(http, meta)
        self.assertEqual(http.calls, ["appid0001", "appid0002"])        # each key tried once

    def test_other_errors_keep_the_key(self):
        meta, r = {}, requests.Response()
        r.status_code = 500
        with self.assertRaises(requests.HTTPError):
            self.fetch(self.Http(error=requests.HTTPError("500 Server Error", response=r)), meta)
        self.assertNotIn("adzuna:key", meta)

    def test_one_key_only(self):
        os.environ.pop("ADZUNA_APP_ID_2")
        os.environ.pop("ADZUNA_APP_KEY_2")
        meta = {}
        with self.assertRaisesRegex(RuntimeError, "key 1 hit its usage limit; add another key or wait for the reset"):
            self.fetch(self.Http(limited={"appid0001"}), meta)
        self.assertEqual(str(meta.get("adzuna:key", "0")), "0")

    def test_saved_key_number_beyond_the_keys_starts_over(self):
        http = self.Http()
        self.fetch(http, {"adzuna:key": "5"})
        self.assertEqual(set(http.calls), {"appid0002"})          # 5 % 2 = 1

    def test_redact_masks_every_adzuna_key(self):
        from jobhunter.core import redact
        out = redact("failed appid0002 appkey0002 appkey0001")
        for secret in ("appid0002", "appkey0002", "appkey0001"):
            self.assertNotIn(secret, out)


class AdzunaNarrowWords(unittest.TestCase):
    """Adzuna returns only jobs containing every word searched, so a word list whose words include another word's
    words ('QA Automation Engineer' vs 'QA Automation') only re-finds jobs: skip_narrow_keywords leaves it out."""
    KWS = ["QA Engineer", "Lead QA Engineer", "QA Automation", "QA Automation Engineer", "SDET", "sdet",
           "Automation QA"]

    def test_broad_keywords(self):
        from jobhunter.sources.apis import broad_keywords
        self.assertEqual(broad_keywords(self.KWS), ["QA Engineer", "QA Automation", "SDET"])

    def fetch(self, opts):
        searched = []

        class Http:
            def json(self, url, params=None, headers=None):
                searched.append(params["what"])
                return {"results": []}
        ctx = SimpleNamespace(keywords=self.KWS, meta_get=lambda k, d=None: d, meta_set=lambda k, v: None)
        with mock.patch.dict(os.environ, {"ADZUNA_APP_ID": "appid0001", "ADZUNA_APP_KEY": "appkey0001"}):
            list(SOURCES["adzuna"].fetch({"sources": {"adzuna": opts}}, Http(), ctx))
        return searched

    def test_adzuna_skips_narrow_words_when_set(self):
        self.assertEqual(self.fetch({"skip_narrow_keywords": True}), ["QA Engineer", "QA Automation", "SDET"])

    def test_adzuna_searches_every_word_by_default(self):
        self.assertEqual(self.fetch({}), self.KWS)


class JoobleKeys(unittest.TestCase):
    """Jooble keys work like Adzuna's: JOOBLE_API_KEY, JOOBLE_API_KEY_2 ... one at a time, the same run carries on
    with the next key when the key in use hits its daily limit, the next run starts with the key in use."""
    ENV = {"JOOBLE_API_KEY": "jkey0001-aaaa", "JOOBLE_API_KEY_2": "jkey0002-bbbb"}
    CFG = {"sources": {"jooble": {}}}

    class Http:
        def __init__(self, limited=(), works=0):
            self.limited, self.works, self.calls = set(limited), works, []

        def post(self, url, json=None, headers=None):
            key = url.rsplit("/", 1)[1]
            self.calls.append(key)
            if key in self.limited and self.calls.count(key) > self.works:
                raise requests.exceptions.RetryError(
                    "Max retries exceeded (Caused by ResponseError('too many 429 error responses'))")
            jobs = [{"title": "QA", "link": f"https://j/{len(self.calls)}"}] if json["page"] == 1 else []
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"jobs": jobs})

    @staticmethod
    def ctx(meta):
        return SimpleNamespace(keywords=["QA", "SDET"], meta_get=lambda k, d=None: meta.get(k, d),
                               meta_set=meta.__setitem__)

    def fetch(self, http, meta):
        return list(SOURCES["jooble"].fetch(self.CFG, http, self.ctx(meta)))

    def setUp(self):
        patcher = mock.patch.dict(os.environ, self.ENV)
        patcher.start()
        self.addCleanup(patcher.stop)
        for k in [k for k in os.environ if k.startswith("JOOBLE_") and k not in self.ENV]:
            os.environ.pop(k)

    def test_uses_the_key_saved_for_this_run(self):
        http = self.Http()
        self.assertEqual(len(self.fetch(http, {"jooble:key": "1"})), 2)
        self.assertEqual(set(http.calls), {"jkey0002-bbbb"})

    def test_limit_mid_run_carries_on_with_the_next_key(self):
        meta, http = {}, self.Http(limited={"jkey0001-aaaa"}, works=1)
        self.assertEqual(len(self.fetch(http, meta)), 2)
        self.assertEqual(http.calls, ["jkey0001-aaaa", "jkey0001-aaaa", "jkey0002-bbbb"])
        self.assertEqual(str(meta["jooble:key"]), "1")

    def test_every_key_used_up_fails_the_run(self):
        with self.assertRaisesRegex(RuntimeError, "all 2 Jooble keys hit their usage limit"):
            self.fetch(self.Http(limited={"jkey0001-aaaa", "jkey0002-bbbb"}), {})

    def test_one_key_only(self):
        os.environ.pop("JOOBLE_API_KEY_2")
        with self.assertRaisesRegex(RuntimeError, "key 1 hit its usage limit; add another key or wait for the reset"):
            self.fetch(self.Http(limited={"jkey0001-aaaa"}), {})

    def test_redact_masks_every_jooble_key(self):
        from jobhunter.core import redact
        self.assertNotIn("jkey0002-bbbb", redact("failed with jkey0002-bbbb"))


class JoobleRun(unittest.TestCase):
    """New-jobs setup: date filter from the run's window, 100 jobs a request, `pages` per word, a request budget
    per run that stops before the daily limits, the next run starting where this one stopped, per-word QA counts."""
    WORDS = ["a", "b", "c", "d", "e"]

    class Http:
        def __init__(self, full=False):
            self.full, self.bodies = full, []

        def post(self, url, json=None, headers=None):
            self.bodies.append(dict(json))
            n = json.get("ResultOnPage", 30) if self.full else 2
            jobs = [{"title": f"QA {json['keywords']} {i}" if i == 0 else "Bauleiter", "link": f"https://j/{len(self.bodies)}/{i}"}
                    for i in range(n)]
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"jobs": jobs})

    def run_once(self, http, meta, opts, since=None, caps=None):
        ctx = SimpleNamespace(keywords=self.WORDS, since=since, window_days=2,
                              relevant_title=lambda t: t.startswith("QA"),
                              cap_hit=(caps.append if caps is not None else (lambda s: None)),
                              meta_get=lambda k, d=None: meta.get(k, d), meta_set=meta.__setitem__)
        with mock.patch.dict(os.environ, {"JOOBLE_API_KEY": "jkey0001-aaaa"}):
            return list(SOURCES["jooble"].fetch({"sources": {"jooble": opts}}, http, ctx))

    def test_request_has_date_filter_and_100_jobs(self):
        http = self.Http()
        self.run_once(http, {}, {}, since=datetime(2026, 12, 18, 5, 17, tzinfo=timezone.utc))
        self.assertEqual(http.bodies[0], {"keywords": "a", "location": "Deutschland", "page": 1,
                                          "ResultOnPage": 100, "datecreatedfrom": "2026-12-18"})

    def test_one_page_per_word_without_ceiling_warnings(self):
        http, caps = self.Http(full=True), []
        self.run_once(http, {}, {"pages": 1}, caps=caps)
        self.assertEqual([b["keywords"] for b in http.bodies], self.WORDS)   # full pages, still one each
        self.assertEqual(caps, [])

    def test_more_pages_until_a_short_page(self):
        http = self.Http(full=True)
        self.run_once(http, {}, {"pages": 2})
        self.assertEqual([(b["keywords"], b["page"]) for b in http.bodies][:3], [("a", 1), ("a", 2), ("b", 1)])

    def test_budget_stops_the_run_and_the_next_run_carries_on(self):
        meta = {}
        for expected in (["a", "b"], ["c", "d"], ["e", "a"]):
            http = self.Http()
            self.run_once(http, meta, {"budget": 2})
            self.assertEqual([b["keywords"] for b in http.bodies], expected)

    def test_full_round_starts_the_next_run_at_the_same_word(self):
        meta = {"jooble:next": "3"}
        http = self.Http()
        self.run_once(http, meta, {"budget": 0})
        self.assertEqual([b["keywords"] for b in http.bodies], ["d", "e", "a", "b", "c"])
        self.assertEqual(str(meta["jooble:next"]), "3")

    def test_word_stats_count_requests_and_qa_titles(self):
        meta = {"jooble:word_stats": json.dumps({"a": [3, 1]})}
        self.run_once(self.Http(), meta, {"budget": 2})
        self.assertEqual(json.loads(meta["jooble:word_stats"]), {"a": [4, 2], "b": [1, 1]})


class ScraperWindow(unittest.TestCase):
    """Scraped sites: window -> site filter, own word list, page until short page, ceiling reported."""

    class FakeHttp:
        def __init__(self, page):
            self.page, self.calls = page, []

        def get(self, url, params=None, headers=None):
            self.calls.append(dict(params or {}))
            return SimpleNamespace(status_code=200, text=self.page(len(self.calls)), encoding=None)

    @staticmethod
    def li_cards(n, page):
        return "".join(f'<li><h3 class="base-search-card__title">QA {page}-{i}</h3>'
                       f'<a class="base-card__full-link" href="https://de.linkedin.com/jobs/view/qa-{page}{i:03d}1234567"></a></li>'
                       for i in range(n))

    @staticmethod
    def xing_cards(n, page):
        return "".join(f'<article><a href="/jobs/qa-{page}-{i}"></a><h2 data-testid="job-teaser-list-title">QA {i}</h2></article>'
                       for i in range(n))

    def ctx(self, hours, keywords=("Other",)):
        hits = []
        since = datetime.now(timezone.utc) - timedelta(hours=hours)
        return SimpleNamespace(keywords=list(keywords), known=lambda u: True, relevant_title=lambda t: False,
                               since=since, window_days=max(1, -(-hours // 24)), cap_hit=hits.append), hits

    def test_linkedin_uses_window_seconds_and_own_keywords(self):
        http = self.FakeHttp(lambda n: self.li_cards(10 if n == 1 else 3, n))
        ctx, hits = self.ctx(6)
        cfg = {"sources": {"linkedin": {"keywords": ["QA"], "pages": 10, "delay": 0, "fetch_details": False}}}
        jobs = list(SOURCES["linkedin"].fetch(cfg, http, ctx))
        self.assertEqual((len(http.calls), len(jobs)), (2, 13))      # stops on the short page
        self.assertTrue(all(c["keywords"] == "QA" for c in http.calls))  # own word list, not ctx.keywords
        self.assertLess(abs(int(http.calls[0]["f_TPR"][1:]) - 21600), 60)

    def test_stepstone_bucket(self):
        short = lambda n: ""                                          # empty page: one request per word
        for hours, bucket in [(6, "age_1"), (48, "age_7"), (240, None)]:
            http, (ctx, _) = self.FakeHttp(short), self.ctx(hours)
            list(SOURCES["stepstone"].fetch({"sources": {"stepstone": {"keywords": ["QA"], "delay": 0}}}, http, ctx))
            self.assertEqual(http.calls[0].get("ag"), bucket, hours)

    def test_auto_runs_search_only_what_is_new_since_the_last_fetch(self):
        """Auto window = time since last fetch + one day re-read. Sites with a time filter search the fresh part
        (plus a 2 h margin), so an hourly run asks LinkedIn for ~8 h and StepStone for 24 h, not 30 h / 7 days."""
        ctx, _ = self.ctx(30)                                          # last fetch 6 h ago + 24 h overlap
        ctx.overlap = timedelta(days=1)
        http = self.FakeHttp(lambda n: self.li_cards(3, n))
        cfg = {"sources": {"linkedin": {"keywords": ["QA"], "pages": 3, "delay": 0, "fetch_details": False}}}
        list(SOURCES["linkedin"].fetch(cfg, http, ctx))
        self.assertLess(abs(int(http.calls[0]["f_TPR"][1:]) - 8 * 3600), 60)
        http = self.FakeHttp(lambda n: "")
        list(SOURCES["stepstone"].fetch({"sources": {"stepstone": {"keywords": ["QA"], "delay": 0}}}, http, ctx))
        self.assertEqual(http.calls[0].get("ag"), "age_1")

    def test_englishjobs_stops_at_the_first_page_older_than_the_window(self):
        old = date.today() - timedelta(days=10)
        li = f'<li class="flex text-sm"> Acme</li><li class="flex text-sm"> Berlin</li>' \
             f'<li class="flex text-sm"> {old.strftime("%B")} {old.day}</li>'
        page = "".join(EJ_CARD.format(id=f"{i:016x}", e="1", title=f"QA {i}", items=li, snippet="x") for i in range(20))
        http = self.FakeHttp(lambda n: page)
        ctx, hits = self.ctx(30)
        list(SOURCES["englishjobs"].fetch({"sources": {"englishjobs": {"keywords": ["QA"], "pages": 5, "delay": 0}}},
                                          http, ctx))
        self.assertEqual((len(http.calls), hits), (1, []))             # newest first: page 2 would be older still

    def test_scraper_ceiling_hits_cap(self):
        http = self.FakeHttp(lambda n: self.li_cards(10, n))        # new jobs on every page
        ctx, hits = self.ctx(48)
        cfg = {"sources": {"linkedin": {"keywords": ["QA"], "pages": 10, "delay": 0, "fetch_details": False}}}
        list(SOURCES["linkedin"].fetch(cfg, http, ctx))
        self.assertEqual(len(http.calls), 10)
        self.assertEqual(hits, ["'QA'"])

    def test_scraper_stops_when_page_brings_nothing_new(self):
        http = self.FakeHttp(lambda n: self.li_cards(10, 1))        # LinkedIn repeating the same page
        ctx, hits = self.ctx(48)
        cfg = {"sources": {"linkedin": {"keywords": ["QA"], "pages": 10, "delay": 0, "fetch_details": False}}}
        self.assertEqual(len(list(SOURCES["linkedin"].fetch(cfg, http, ctx))), 10)
        self.assertEqual((len(http.calls), hits), (2, []))

    def test_xing_reaching_ceiling_is_reported(self):
        http = self.FakeHttp(lambda n: self.xing_cards(20, n))
        ctx, hits = self.ctx(48)
        list(SOURCES["xing"].fetch({"sources": {"xing": {"keywords": ["QA"], "pages": 5, "delay": 0}}}, http, ctx))
        self.assertEqual((len(http.calls), hits), (5, ["'QA'"]))

    def test_failed_searches_mark_source_incomplete(self):
        from jobhunter.sources.scrapers import SourceIncomplete

        class Down(self.FakeHttp):
            def get(self, url, params=None, headers=None):
                self.calls.append(params)
                raise ConnectionError("read timeout")
        http, (ctx, _) = Down(None), self.ctx(24)
        cfg = {"sources": {"stepstone": {"keywords": ["A", "B", "C", "D"], "delay": 0}}}
        with self.assertRaises(SourceIncomplete):
            list(SOURCES["stepstone"].fetch(cfg, http, ctx))
        self.assertEqual(len(http.calls), 2)                         # gives up after 2 failures in a row
        class Flaky(self.FakeHttp):                                    # first request times out, the rest answer
            def get(self, url, params=None, headers=None):
                self.calls.append(params)
                if len(self.calls) == 1:
                    raise ConnectionError("read timeout")
                return SimpleNamespace(status_code=200, text="", encoding=None)

        class Limited(self.FakeHttp):                                  # "too many requests"
            def get(self, url, params=None, headers=None):
                self.calls.append(params)
                return SimpleNamespace(status_code=429, text="", encoding=None)
        flaky, limited = Flaky(None), Limited(None)
        with self.assertRaises(SourceIncomplete):
            list(SOURCES["stepstone"].fetch(cfg, flaky, self.ctx(24)[0]))
        self.assertEqual(len(flaky.calls), 4)                         # the other words were still searched
        with self.assertRaises(SourceIncomplete):
            list(SOURCES["stepstone"].fetch(cfg, limited, self.ctx(24)[0]))
        self.assertEqual(len(limited.calls), 1)                       # HTTP 429 stops the site at once


if __name__ == "__main__":
    unittest.main()


class DeadSourcesGone(unittest.TestCase):
    def test_dead_sources_are_gone(self):
        from jobhunter.sources import SOURCES
        for name in ("remotive", "himalayas", "ats_workable", "ats_breezy"):
            self.assertNotIn(name, SOURCES)
            self.assertNotIn(name, CFG["sources"])


class ApplicantCounts(unittest.TestCase):
    """LinkedIn's applicant note: "Be an early applicant" on its search cards, the count on the job page."""
    CARD = '''<li><div class="base-card" data-entity-urn="urn:li:jobPosting:12345678">
      <a class="base-card__full-link" href="https://de.linkedin.com/jobs/view/qa-12345678"></a>
      <h3 class="base-search-card__title">QA Engineer</h3>
      <h4 class="base-search-card__subtitle">Acme</h4>
      <div class="job-posting-benefits text-sm"><span class="job-posting-benefits__text">
        Be an early applicant
      </span></div></div></li>'''

    def test_levels(self):
        from jobhunter.core import applicant_level
        cases = {"Be an early applicant": "few", "Be among the first 25 applicants": "few", "12 applicants": "few",
                 "38 applicants": "some", "Over 100 applicants": "many", "Over 200 applicants": "many",
                 "1,204 applicants": "many", "": "", None: "", "Actively Hiring": ""}
        for text, level in cases.items():
            self.assertEqual(applicant_level(text), level, text)

    def test_linkedin_card_says_early_applicant_or_nothing(self):
        early = SOURCES["linkedin"].cards(self.CARD)[0][0]
        self.assertEqual(early.applicants, "Be an early applicant")
        plain = SOURCES["linkedin"].cards(self.CARD.replace("Be an early applicant", "Actively Hiring"))[0][0]
        self.assertEqual(plain.applicants, "")                         # LinkedIn looked: not early any more
        self.assertIsNone(Job(source="xing", title="QA").applicants)   # other sources never say

    def test_linkedin_job_page_count(self):
        from jobhunter.sources.scrapers import LinkedIn
        first = ('<figcaption class="num-applicants__caption"> Be among the first 25 applicants </figcaption>'
                 '<div class="show-more-less-html__markup">Test the app</div>')
        busy = ('<span class="num-applicants__caption topcard__flavor--metadata topcard__flavor--bullet">\n'
                '   Over 200 applicants\n  </span>')
        for page, note in ((first, "Be among the first 25 applicants"), (busy, "Over 200 applicants")):
            response = type("R", (), {"status_code": 200, "text": page})()
            http = type("H", (), {"get": lambda self, url, **kw: response})()
            job = Job(source="linkedin", title="QA", applicants="Be an early applicant")
            LinkedIn().details(job, "123", http)
            self.assertEqual(job.applicants, note)

    def test_saved_and_refreshed_by_later_runs(self):
        db = DB(":memory:")

        def save(note, url="https://li/1"):
            return db.upsert(Job(source="linkedin", title="QA Engineer", company="Acme", url=url, applicants=note),
                             url, "acme|qa", "2026-12-06T10:00:00")

        def stored():
            return db.con.execute("SELECT applicants FROM jobs").fetchone()[0]

        save("Be among the first 25 applicants")
        self.assertEqual(stored(), "Be among the first 25 applicants")
        save(None)                                    # a source that never says: unchanged
        self.assertEqual(stored(), "Be among the first 25 applicants")
        save("")                                      # LinkedIn's card no longer says early: no longer few
        self.assertEqual(stored(), "")
        db.con.execute("UPDATE jobs SET applicants='Over 200 applicants'")
        save("")                                      # a count from the job page stays
        self.assertEqual(stored(), "Over 200 applicants")
        self.assertEqual(save("Be an early applicant", url="https://li/2"), "dup")   # same job, other link
        self.assertEqual(stored(), "Be an early applicant")
        save(None, url="https://x/3")
        self.assertEqual(db.con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 1)
