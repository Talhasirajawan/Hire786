"""Claude applier: style lint, profile facts, LaTeX, build, bank, validation, Claude runner, orchestration.
All profiles here are made up; no test calls Claude or needs a LaTeX compiler (except the guarded smoke test)."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from jobhunter.applier import profile, style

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


if __name__ == "__main__":
    unittest.main()
