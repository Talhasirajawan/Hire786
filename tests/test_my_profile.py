"""Settings › My profile: saving with earlier versions, and the comparison of an uploaded CV with the profile."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from jobhunter import cv_import, my_profile
from jobhunter.applier import bank, claude, latex, profile
from tests.test_applier import EXPERIENCE, PERSONAL, PROFILE_DATA, TODAY, profile_dir, sample_content, sample_facts


def profiles():
    return copy.deepcopy({"personal_information": PERSONAL, "profile_data": PROFILE_DATA, "experience_data": EXPERIENCE})


def same_cv():
    """The made-up applicant's CV, read back from a file."""
    e, d = EXPERIENCE, PROFILE_DATA
    return copy.deepcopy({
        "name": d["name"], "headline": e["title"], "location": d["address"], "email": d["email"], "phone": d["phone"],
        "linkedin": d["linkedin"], "github": "", "website": "", "summary": e["summary"], "availability": "",
        "work_history": [{k: v for k, v in j.items() if k != "_id"} for j in e["professional_experience"]],
        "education": d["education"], "skills": e["skills"], "languages": d["languages"], "projects": e["projects"],
        "certifications": d["certifications"], "achievements": d["achievements"]})


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = profile_dir()
        self.store = my_profile.Store(self.dir, self.dir / "bank.json")

    def save(self, change):
        state = self.store.state()
        change(state["profiles"])
        return self.store.save(state["profiles"], state["version"])

    def test_save_keeps_other_keys_and_the_version_before(self):
        self.save(lambda p: p["personal_information"].update(city="Hamburg"))
        now = profile.load(self.dir)
        self.assertEqual((now["personal"]["city"], now["personal"]["gender"]), ("Hamburg", "GENDER-NEVER"))
        state = self.store.state()
        self.assertEqual(len(state["earlier"]), 1)
        state = self.store.go_back(state["earlier"][0]["id"])
        self.assertEqual(state["profiles"]["personal_information"]["city"], "Berlin")
        self.assertEqual(len(state["earlier"]), 2)  # Hamburg is kept too: going back can be undone
        state = self.store.go_back(state["earlier"][0]["id"])
        self.assertEqual(state["profiles"]["personal_information"]["city"], "Hamburg")

    def test_saving_nothing_new_keeps_no_version_and_only_the_last_ten_stay(self):
        self.save(lambda p: p["personal_information"].update(city="Hamburg"))
        self.save(lambda p: None)
        self.assertEqual(len(self.store.state()["earlier"]), 1)
        for n in range(12):
            self.save(lambda p: p["personal_information"].update(city=f"City {n}"))
        earlier = self.store.state()["earlier"]
        self.assertEqual(len(earlier), 10)
        self.assertEqual(self.store.go_back(earlier[0]["id"])["profiles"]["personal_information"]["city"], "City 10")

    def test_entries_of_the_old_tool_are_dropped_from_the_file_and_from_the_kept_version(self):
        self.save(lambda p: p["personal_information"].update(city="Hamburg"))
        everything = "".join(f.read_text(encoding="utf-8") for f in self.dir.rglob("*.json"))
        for word in ("portal_login_password", "pw-NEVER-SEND", "USER-NEVER", "driving_licence"):
            self.assertNotIn(word, everything)
        self.assertIn("SALARY-NEVER", everything)

    def test_a_page_opened_before_another_save_does_not_overwrite_it(self):
        old = self.store.state()
        self.save(lambda p: p["personal_information"].update(city="Hamburg"))
        with self.assertRaises(my_profile.Changed):
            self.store.save(old["profiles"], old["version"])
        self.assertEqual(self.store.read()["personal_information"]["city"], "Hamburg")

    def test_what_the_applier_cannot_read_is_refused(self):
        for name, value in (("experience_data", {"professional_experience": ["text"]}), ("profile_data", []),
                            ("experience_data", {"skills": {"domain": "x"}})):
            state = self.store.state()
            state["profiles"][name] = value
            with self.assertRaises(ValueError):
                self.store.save(state["profiles"], state["version"])
        with self.assertRaises(ValueError):
            self.store.go_back("../defaults")
        self.assertEqual(self.store.read()["experience_data"], EXPERIENCE)

    def test_empty_entries_are_not_saved(self):
        def add(p):
            p["experience_data"]["professional_experience"].append({"job_title": " ", "company_name": "", "responsibilities": []})
            p["experience_data"]["skills"].append({"domain": "", "technologies": ""})
        self.save(add)
        now = self.store.read()["experience_data"]
        self.assertEqual((len(now["professional_experience"]), len(now["skills"])), (2, 1))

    def test_a_profile_that_does_not_exist_yet_is_empty(self):
        store = my_profile.Store(Path(tempfile.mkdtemp()) / "profile")
        state = store.state()
        self.assertEqual((state["profiles"]["personal_information"], state["earlier"]), ({}, []))
        state["profiles"]["personal_information"]["city"] = "Berlin"
        self.assertEqual(store.save(state["profiles"], state["version"])["profiles"]["personal_information"], {"city": "Berlin"})

    def test_approved_lines_stay_with_their_job(self):
        """They are stored by the job's place in the list: a new first job must not inherit the old one's lines."""
        lines = [{"entry_id": e, "lang": "en", "text": t} for e, t in
                 (("w0", "Acme line"), ("w1", "Beta line"), ("p0", "Library line"))]
        bank.save(self.dir / "bank.json", lines)

        def move(p):
            jobs = p["experience_data"]["professional_experience"]
            jobs[:] = [{"_id": "c", "job_title": "Lead", "company_name": "New GmbH", "responsibilities": ["Led."]}, jobs[0]]
        self.save(move)
        self.assertEqual([(x["entry_id"], x["text"]) for x in bank.load(self.dir / "bank.json")],
                         [("w1", "Acme line"), ("p0", "Library line")])


class CompareTest(unittest.TestCase):
    def changes(self, cv, kind=None):
        return [c for c in my_profile.compare(cv, profiles()) if kind in (None, c["kind"])]

    def use(self, cv, pick=lambda c: c["ticked"]):
        before = profiles()
        found = my_profile.compare(cv, before)
        after = my_profile.apply(before, [c for c in found if pick(c)])
        self.assertEqual(before, profiles())  # the profile given is not touched
        return after

    def test_the_same_cv_changes_nothing(self):
        self.assertEqual(self.changes(same_cv()), [])
        cv = same_cv()  # what a PDF does to the same text
        cv["work_history"][0]["responsibilities"][0] = "Wrote 200 Play-wright tests for check\u00adout"
        cv["work_history"][0].update(start_date="01/2023", end_date="December 2025")
        cv.update(phone="+49 (100) 0000", linkedin="linkedin.com/in/example/")
        self.assertEqual(self.changes(cv), [])

    def test_a_job_running_until_today(self):
        now = profiles()
        now["experience_data"]["professional_experience"][0]["end_date"] = ""
        cv = same_cv()
        cv["work_history"][0]["end_date"] = "Present"
        self.assertEqual(my_profile.compare(cv, now), [])

    def test_new_and_changed_are_ticked_and_saved(self):
        cv = same_cv()
        cv["headline"] = "Senior QA Engineer"
        job = cv["work_history"][0]
        job["end_date"] = "03.2026"
        job["responsibilities"][1] = "Set up nightly CI runs in GitHub Actions."
        job["responsibilities"].append("Mentored two juniors.")
        cv["skills"][0]["technologies"] = "Playwright | Pytest | Selenium | Appium"
        cv["skills"].append({"domain": "AI", "technologies": "LangChain, Playwright"})
        cv["languages"][0]["proficiency"] = "Native"
        cv["languages"].append({"language": "German", "proficiency": "B1"})
        found = self.changes(cv)
        self.assertEqual([(c["kind"], c["what"]) for c in found],
                         [("changed", "Job title on the CV"), ("changed", "Until"), ("changed", "Bullet"), ("new", "Bullet"),
                          ("new", "Skills"), ("new", "Skill group"), ("changed", "Level"), ("new", "Language")])
        self.assertTrue(all(c["ticked"] for c in found))
        self.assertEqual((found[2]["before"], found[2]["after"]),
                         ("Set up CI runs in GitHub Actions.", "Set up nightly CI runs in GitHub Actions."))
        self.assertIn("Acme", found[1]["entry"])
        after = self.use(cv)
        job = after["experience_data"]["professional_experience"][0]
        self.assertEqual((job["_id"], job["end_date"], len(job["responsibilities"])), ("a", "03.2026", 4))
        self.assertEqual(job["responsibilities"][1], "Set up nightly CI runs in GitHub Actions.")
        self.assertEqual([s["technologies"] for s in after["experience_data"]["skills"]],
                         ["Playwright | Pytest | Selenium | Appium", "LangChain"])  # Playwright stands there already
        self.assertEqual(after["profile_data"]["languages"],
                         [{"language": "English", "proficiency": "Native"}, {"language": "German", "proficiency": "B1"}])

    def test_what_is_only_in_the_profile_stays_unless_ticked(self):
        cv = same_cv()
        del cv["work_history"][1], cv["work_history"][0]["responsibilities"][2]
        cv["skills"][0]["technologies"] = "Playwright | Pytest"
        cv["achievements"] = []  # the CV has no such section: that says nothing about the entries
        found = self.changes(cv)
        self.assertEqual([(c["kind"], c["what"], c["ticked"]) for c in found],
                         [("missing", "Bullet", False), ("missing", "Job", False), ("missing", "Skills", False)])
        self.assertEqual(self.use(cv), profiles())
        after = self.use(cv, pick=lambda c: True)["experience_data"]
        self.assertEqual([j["_id"] for j in after["professional_experience"]], ["a"])
        self.assertEqual(len(after["professional_experience"][0]["responsibilities"]), 2)
        self.assertEqual(after["skills"][0]["technologies"], "Playwright | Pytest")

    def test_all_kinds_of_changes_at_once_hit_the_right_entries(self):
        cv = same_cv()
        cv["work_history"] = [
            {"job_title": "Test Lead", "company_name": "Gamma AG", "company_location": "Köln", "start_date": "02.2026",
             "end_date": "", "responsibilities": ["Led four testers."]},
            {**cv["work_history"][1], "responsibilities": ["Filed bugs in Jira.", "Wrote test plans."]}]
        after = self.use(cv, pick=lambda c: True)["experience_data"]["professional_experience"]
        self.assertEqual([j["company_name"] for j in after], ["Gamma AG", "Beta Inc."])
        self.assertTrue(after[0]["_id"])
        self.assertEqual(after[1]["responsibilities"], ["Filed bugs in Jira.", "Wrote test plans."])

    def test_a_new_job_is_put_in_by_date(self):
        cv = same_cv()
        cv["work_history"].append({"job_title": "Intern", "company_name": "Delta", "company_location": "", "start_date":
                                   "06.2022", "end_date": "09.2022", "responsibilities": ["Tested."]})
        after = self.use(cv)["experience_data"]["professional_experience"]
        self.assertEqual([j["company_name"] for j in after], ["Acme GmbH", "Delta", "Beta Inc."])

    def test_two_jobs_at_one_company_are_told_apart(self):
        now = profiles()
        now["experience_data"]["professional_experience"][1]["company_name"] = "Acme GmbH"
        cv = same_cv()
        cv["work_history"][1]["company_name"] = "ACME"
        cv["work_history"].reverse()
        self.assertEqual([c["what"] for c in my_profile.compare(cv, now)], ["Company"])  # only the spelling, on one job

    def test_contact_data_goes_where_the_applier_reads_it(self):
        cv = same_cv()
        cv.update(name="Alex M. Muster", email="new@example.com", phone="+49 200 1111", location="Hamburg, DE")
        after = self.use(cv)
        self.assertEqual((after["personal_information"]["first_name"], after["personal_information"]["last_name"]),
                         ("Alex", "M. Muster"))
        self.assertEqual({after[f][k] for f, k in (("personal_information", "email"), ("profile_data", "email"))},
                         {"new@example.com"})
        self.assertEqual({after[f]["phone"] for f in ("personal_information", "profile_data")}, {"+49 200 1111"})
        self.assertEqual(after["profile_data"]["address"], "Hamburg, DE")

    def test_the_first_cv_fills_an_empty_profile(self):
        empty = {"personal_information": {}, "profile_data": {}, "experience_data": {}}
        after = my_profile.apply(empty, my_profile.compare(same_cv(), empty))
        facts = profile.facts({"personal": after["personal_information"], "profile": after["profile_data"],
                               "experience": after["experience_data"]})
        self.assertEqual((facts["name"], facts["headline"], len(facts["work"]), facts["education"][0]["degree"]),
                         ("Alex Muster", "QA Engineer", 2, "Computer Science"))
        self.assertEqual(facts["skills"][0]["items"], ["Playwright", "Pytest", "Selenium"])


class ReadCvTest(unittest.TestCase):
    def test_hiretrons_own_latex_reads_back_as_the_same_cv(self):
        facts = sample_facts()
        content = sample_content()
        tex = latex.render_cv(facts, content, "en", TODAY, None)
        cv = cv_import.read_cv("cv.tex", tex.encode("utf-8"), profiles=profiles())["cv"]
        self.assertEqual([j["company_name"] for j in cv["work_history"]], ["Acme GmbH", "Beta Inc."])
        self.assertEqual(cv["education"][0]["institution_name"], "TU Example")

    def test_an_unknown_layout_asks_for_the_pdf(self):
        for tex in (r"\documentclass{moderncv}\begin{document}\cventry{2020}{QA}{Acme}{}{}{}\end{document}", "", "hello"):
            with self.assertRaisesRegex(ValueError, "PDF"):
                cv_import.read_cv("cv.tex", tex.encode(), profiles=profiles())

    def test_pdf_text_goes_to_claude_and_foreign_text_is_marked(self):
        calls = []
        answer = {**same_cv(), "work_history": [{**same_cv()["work_history"][0], "responsibilities":
                                                 ["Wrote 200 Playwright tests for checkout.", "Grew sales by 40 %."]}]}

        def fake(stdin, **kw):
            calls.append((json.loads(stdin), kw))
            return {"content": answer, "usage": {}, "cost_usd": 0}

        text = "Alex Muster QA Engineer Acme GmbH\nWrote 200 Playwright tests\nfor checkout. English is the language of this CV and it is the same."
        out = cv_import.read_cv("My CV.PDF", b"%PDF", profiles=profiles(), claude_run=fake, pdf_text=lambda data: text)
        self.assertEqual(calls[0][0], {"cv_text": text})
        self.assertEqual(calls[0][1]["schema"], cv_import.CV_SCHEMA)
        self.assertIn("word for word", calls[0][1]["system"])
        found = my_profile.compare(out["cv"], profiles(), source=out["text"])
        notes = {c["after"]: c["note"] for c in found if c["kind"] != "missing"}
        self.assertIn("not found", notes["Grew sales by 40 %."])
        self.assertFalse(any(n for t, n in notes.items() if t != "Grew sales by 40 %."))
        self.assertFalse(next(c for c in found if c["after"] == "Grew sales by 40 %.")["ticked"])

    def test_a_cv_in_the_other_language_is_refused(self):
        german = ("Ich bin Tester und habe für die Firma mit dem Team an der Software gearbeitet. Wir haben die Tests "
                  "geschrieben und ich war für die Qualität verantwortlich, auch bei der Einführung der Werkzeuge.")
        with self.assertRaisesRegex(ValueError, "German"):
            cv_import.read_cv("cv.pdf", b"%PDF", profiles=profiles(), claude_run=lambda *a, **k: self.fail("asked Claude"),
                              pdf_text=lambda data: german)

    def test_unreadable_files(self):
        for name, data, words in (("cv.docx", b"PK", "PDF or LaTeX"), ("cv.pdf", b"not a pdf", "cannot read"),
                                  ("cv.pdf", b"", "empty")):
            with self.assertRaisesRegex(ValueError, words):
                cv_import.read_cv(name, data, profiles=profiles())
        with self.assertRaisesRegex(ValueError, "no text"):
            cv_import.read_cv("scan.pdf", b"%PDF", profiles=profiles(), pdf_text=lambda data: " \n ")

    def test_claude_errors_reach_the_page(self):
        def fail(*a, **k):
            raise claude.ClaudeError("Claude usage limit reached")
        with self.assertRaisesRegex(claude.ClaudeError, "usage limit"):
            cv_import.read_cv("cv.pdf", b"%PDF", profiles=profiles(), claude_run=fail, pdf_text=lambda d: "Alex Muster QA")


if __name__ == "__main__":
    unittest.main()
