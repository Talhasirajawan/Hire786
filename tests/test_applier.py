"""Claude applier: style lint, profile facts, LaTeX, build, bank, validation, Claude runner, orchestration.
All profiles here are made up; no test calls Claude or needs a LaTeX compiler (except the guarded smoke test)."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import date
from pathlib import Path

from jobhunter.applier import latex, profile, style

TECTONIC = os.path.expandvars(r"%LOCALAPPDATA%\Programs\tectonic\tectonic.exe")
TODAY = date(2026, 12, 2)

# A made-up applicant (never a real person's data).
PERSONAL = {
    "first_name": "Alex", "last_name": "Muster", "email": "alex@example.com", "phone": "+49 100 0000",
    "city": "Berlin", "street": "Secretstraße", "house_number": "99", "postal_code": "10999",
    "portal_login_password": "pw-NEVER-SEND", "date_of_birth": "01.01.1990-NEVER", "age": "36-NEVER",
    "gender": "GENDER-NEVER", "race": "RACE-NEVER", "Veteran_status": "VET-NEVER",
    "disability_status": "DIS-NEVER", "expected_salary": "SALARY-NEVER", "username": "USER-NEVER",
    "immediate_start": True, "availability": "Available immediately.", "availability_de": "Ab sofort verfügbar.",
    "work_permit": "", "work_permit_de": "",
}
PROFILE_DATA = {
    "name": "Alex Muster", "email": "alex@example.com", "address": "Berlin, DE", "phone": "+49 100 0000",
    "linkedin": "https://www.linkedin.com/in/example", "github": "",
    "education": [{"type_of_degree": "Master's", "degree": "Computer Science", "institution_name": "TU Example",
                   "education_location": "Berlin, DE", "start_year": "2020", "end_year": "2022"}],
    "certifications": [{"certificate": "ISTQB Foundation", "certification_provider": "", "issue_year": "2023"}],
    "achievements": [{"date": "05.2024", "text": "Talk at a meetup"}],
    "languages": [{"language": "English", "proficiency": "C2"}],
}
EXPERIENCE = {
    "title": "QA Engineer", "summary": "QA engineer with 3 years of tests.",
    "professional_experience": [
        {"_id": "a", "job_title": "QA Engineer", "company_name": "Acme GmbH", "company_location": "Berlin, DE",
         "start_date": "01.2023", "end_date": "12.2025",
         "responsibilities": ["Wrote 200 Playwright tests for checkout.", "Set up CI runs in GitHub Actions.",
                              "Tested 40 REST endpoints in Postman."]},
        {"_id": "b", "job_title": "Junior Tester", "company_name": "Beta Inc.", "company_location": "Remote",
         "start_date": "01.2022", "end_date": "12.2022",
         "responsibilities": ["Ran manual regression checks.", "Filed bugs in Jira."]},
    ],
    "skills": [{"domain": "Test Automation", "technologies": "Playwright | Pytest | Selenium"}],
    "projects": [{"name": "Test Library", "start_date": "03.2024", "end_date": "09.2024", "location": "Berlin",
                  "descriptions": ["Built a shared Playwright library."]}],
}


def profile_dir():
    d = tempfile.mkdtemp()
    for name, data in (("personal_information.json", PERSONAL), ("profile_data.json", PROFILE_DATA),
                       ("experience_data.json", EXPERIENCE)):
        with open(os.path.join(d, name), "w", encoding="utf-8") as f:
            json.dump(data, f)
    return Path(d)


def sample_facts():
    return profile.facts(profile.load(profile_dir()))


class Facts(unittest.TestCase):
    def test_facts_never_contain_sensitive_fields(self):
        text = json.dumps(sample_facts(), ensure_ascii=False)
        for value in ("NEVER", "Secretstraße", "10999"):
            self.assertNotIn(value, text)
        self.assertTrue(profile.SENSITIVE >= {"portal_login_password", "date_of_birth", "expected_salary"})

    def test_facts_ids_stable(self):
        f = sample_facts()
        self.assertEqual([w["id"] for w in f["work"]], ["w0", "w1"])
        self.assertEqual([p["id"] for p in f["projects"]], ["p0"])
        self.assertEqual(f["work"][0]["bullets"][0], "Wrote 200 Playwright tests for checkout.")
        self.assertEqual(f["skills"][0]["items"], ["Playwright", "Pytest", "Selenium"])
        self.assertEqual((f["name"], f["city"], f["availability"]), ("Alex Muster", "Berlin", "Available immediately."))


class Style(unittest.TestCase):
    def test_banned_words_found_case_insensitive(self):
        self.assertEqual(style.lint("Spearheaded a seamless rollout.", "en"), ["spearheaded", "seamless"])
        self.assertEqual(style.lint("Nahtlose Einbindung, fundiert.", "de"), ["nahtlos", "fundiert"])

    def test_whole_words_only(self):
        self.assertEqual(style.lint("robustness tests", "en"), [])

    def test_more_than_one_dash_aside(self):
        self.assertIn("dash", " ".join(style.lint("A — b — c — d.", "en")))
        self.assertEqual(style.lint("Tested APIs — fast.", "en"), [])

    def test_repeated_openings(self):
        self.assertTrue(style.lint_entry(["Built a", "Built b", "Built c"]))
        self.assertEqual(style.lint_entry(["Built a", "Wrote b", "Built c"]), [])

    def test_humanizer_vendored_verbatim(self):
        self.assertIn("humanizer", style.humanizer_text().lower())




def sample_content(lang="en"):
    return {
        "language": lang,
        "headline": "QA Engineer",
        "profile": "QA engineer with 3 years of Playwright and API tests.",
        "work": [
            {"id": "w0", "bullets": [{"text": "Wrote 200 Playwright tests for checkout.", "rank": 1},
                                     {"text": "Tested 40 REST endpoints in Postman.", "rank": 2}]},
            {"id": "w1", "bullets": [{"text": "Ran manual regression checks.", "rank": 1}]},
        ],
        "skills": [{"domain": "Test Automation", "items": ["Pytest", "Playwright"]}],
        "projects": [{"id": "p0", "bullets": [{"text": "Built a shared Playwright library.", "rank": 1}]}],
        "cover_letter": {"subject": "Application for QA Engineer", "salutation": "Dear hiring team,",
                         "paragraphs": ["I cut test time by 100% & more.", "Second paragraph."],
                         "closing": "Kind regards,"},
        "notes": [],
    }


class Latex(unittest.TestCase):
    def test_escape_specials_and_emoji(self):
        self.assertEqual(latex.escape("100% C# a_b & {x} ~ ^ \ $ \U0001F600"),
                         r"100\% C\# a\_b \& \{x\} \textasciitilde{} \textasciicircum{} \textbackslash{} \$ ")
        self.assertEqual(latex.escape('say "hi"'), r"say \textquotedbl{}hi\textquotedbl{}")

    def test_render_cv_en_and_de_headings(self):
        f = sample_facts()
        en = latex.render_cv(f, sample_content("en"), "en", TODAY, None)
        de = latex.render_cv(f, sample_content("de"), "de", TODAY, None)
        self.assertIn("Work History", en)
        self.assertIn("Berufserfahrung", de)
        for tex in (en, de):
            self.assertIn("QA Engineer", tex)
            self.assertIn("Acme GmbH", tex)
            self.assertIn("01.2023 – 12.2025", tex)
        self.assertIn(r"\usepackage[ngerman]{babel}", de)
        self.assertIn("Berlin, 02.12.2026", en)

    def test_titles_dates_from_profile_not_content(self):
        content = sample_content()
        content["work"][0].update({"job_title": "CEO", "start_date": "01.1999"})
        tex = latex.render_cv(sample_facts(), content, "en", TODAY, None)
        self.assertNotIn("CEO", tex)
        self.assertNotIn("1999", tex)

    def test_entry_missing_from_content_prints_profile_bullets(self):
        content = sample_content()
        content["work"] = content["work"][:1]
        tex = latex.render_cv(sample_facts(), content, "en", TODAY, None)
        self.assertIn("Junior Tester", tex)
        self.assertIn("Filed bugs in Jira.", tex)

    def test_leading_dash_in_saved_bullets_removed(self):
        p = profile.load(profile_dir())
        p["experience"]["projects"][0]["descriptions"] = ["– Built a library.", "- Skills used: Git"]
        self.assertEqual(profile.facts(p)["projects"][0]["bullets"], ["Built a library.", "Skills used: Git"])

    def test_language_level_with_brackets_not_doubled(self):
        f = sample_facts()
        f["languages"] = [{"language": "English", "proficiency": "C2 (Proficient)"},
                          {"language": "German", "proficiency": "B1"}]
        tex = latex.render_cv(f, sample_content(), "en", TODAY, None)
        self.assertIn("English – C2 (Proficient) | German (B1)", tex)

    def test_optional_sections_omitted(self):
        f = sample_facts()
        f.update(projects=[], certifications=[], achievements=[])
        content = sample_content()
        content["projects"] = []
        tex = latex.render_cv(f, content, "en", TODAY, None)
        for absent in ("Projects", "Certifications", r"\includegraphics"):
            self.assertNotIn(absent, tex)
        self.assertIn(r"\includegraphics", latex.render_cv(f, content, "en", TODAY, Path("signature.png")))

    def test_availability_and_permit_lines(self):
        f = sample_facts()
        self.assertIn(r"\textbf{Available immediately.}", latex.render_cv(f, sample_content(), "en", TODAY, None))
        self.assertIn(r"\textbf{Ab sofort verfügbar.}", latex.render_cv(f, sample_content("de"), "de", TODAY, None))
        self.assertNotIn("Work permit", latex.render_cv(f, sample_content(), "en", TODAY, None))
        f["work_permit"] = "Work permit: EU Blue Card – no sponsorship required"
        self.assertIn("EU Blue Card", latex.render_cv(f, sample_content(), "en", TODAY, None))
        self.assertIn("EU Blue Card", latex.render_letter(f, sample_content(), {"company": "Acme"}, "en", TODAY, None))

    def test_letter_render(self):
        tex = latex.render_letter(sample_facts(), sample_content(), {"company": "Zeta & Co", "location": "Berlin"},
                                  "en", TODAY, None)
        for part in ("Application for QA Engineer", "Dear hiring team,", r"100\% \& more.", "Second paragraph.",
                     "Kind regards,", r"Zeta \& Co", "Alex Muster"):
            self.assertIn(part, tex)

    @unittest.skipUnless(os.path.isfile(TECTONIC), "Tectonic not installed")
    def test_real_compile_smoke(self):
        d = tempfile.mkdtemp()
        try:
            for lang in ("en", "de"):
                for kind, tex in (("cv", latex.render_cv(sample_facts(), sample_content(lang), lang, TODAY, None)),
                                  ("letter", latex.render_letter(sample_facts(), sample_content(lang),
                                                                 {"company": "Acme"}, lang, TODAY, None))):
                    name = f"{kind}_{lang}"
                    Path(d, name + ".tex").write_text(tex, encoding="utf-8")
                    r = subprocess.run([TECTONIC, "-X", "compile", "--keep-logs", name + ".tex"], cwd=d,
                                       capture_output=True, text=True, encoding="utf-8", errors="replace")
                    self.assertEqual(r.returncode, 0, r.stderr[-800:])
                    log = Path(d, name + ".log").read_text(encoding="utf-8", errors="replace")
                    pages = int(re.search(r"Output written on .*?\((\d+) pages?", log).group(1))
                    self.assertLessEqual(pages, 2 if kind == "cv" else 1, name)
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
