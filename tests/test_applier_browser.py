"""Claude applier part 2: HIRETRON browser window, form logic, filling. Browser tests run only when Microsoft Edge
and Playwright are installed (headless, temporary profile, port 9339); everything else is offline."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from jobhunter.applier import answers, browser, forms

EDGE_PATHS = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]
try:
    import playwright  # noqa: F401
    HAVE_PLAYWRIGHT = True
except ImportError:
    HAVE_PLAYWRIGHT = False
HAVE_BROWSER = HAVE_PLAYWRIGHT and any(os.path.isfile(p) for p in EDGE_PATHS)
TEST_PORT = 9339


def write_pages(d, files):
    for name, html in files.items():
        Path(d, name).write_text(html, encoding="utf-8")
    return Path(d, next(iter(files))).as_uri()


class BrowserBasics(unittest.TestCase):
    def test_best_text_picks_longest_and_collapses(self):
        self.assertEqual(browser.best_text(["a", "Job  ad\t here\n\n\n\ntext ", ""]), "Job ad here\n\ntext")
        self.assertEqual(browser.best_text([]), "")
        self.assertEqual(len(browser.best_text(["x" * 30000])), 20000)

    def test_not_running_message(self):
        b = browser.HiretronBrowser({}, Path(tempfile.mkdtemp()), port=9341)
        self.assertFalse(b.is_running())
        with self.assertRaises(browser.BrowserError) as err:
            b.read_page()
        self.assertIn("Open the HIRETRON browser first", str(err.exception))



def field(label, kind="text", value="", name="", fid=None, options=None, required=False):
    return {"id": fid or label, "kind": kind, "label": label, "name": name, "required": required, "value": value,
            "options": options or []}


VALUES = {"first_name": "Alex", "last_name": "Muster", "full_name": "Alex Muster", "email": "alex@example.com",
          "phone": "+49 100 0000", "city": "Berlin", "linkedin": "https://linkedin.com/in/example", "github": "",
          "website": "", "letter_text": "Dear team, ..."}


class FormLogic(unittest.TestCase):
    def test_classify_en_de(self):
        cases = [
            (field("First name*"), "first_name"), (field("Vorname"), "first_name"),
            (field("Last name"), "last_name"), (field("Nachname"), "last_name"), (field("Full name"), "full_name"),
            (field("E-Mail-Adresse"), "email"), (field("Contact", kind="email"), "email"),
            (field("Telefonnummer"), "phone"), (field("Mobile phone"), "phone"),
            (field("Wohnort"), "city"), (field("City"), "city"), (field("LinkedIn Profile"), "linkedin"),
            (field("GitHub"), "github"), (field("Website / Portfolio"), "website"),
            (field("Lebenslauf", kind="file"), "cv_file"), (field("Resume/CV", kind="file"), "cv_file"),
            (field("Anschreiben", kind="file"), "letter_file"), (field("Cover Letter", kind="file"), "letter_file"),
            (field("Anschreiben", kind="textarea"), "letter_text"),
            (field("Gehaltsvorstellung"), "sensitive"), (field("Do you require visa sponsorship?"), "sensitive"),
            (field("Geschlecht", kind="select"), "sensitive"), (field("Date of birth", kind="date"), "sensitive"),
            (field("Ich habe die Datenschutzerklärung gelesen", kind="checkbox"), "consent"),
            (field("Why do you want to join us?", kind="textarea"), "question"),
            (field("Zeugnisse", kind="file"), "other_file"),
        ]
        for f, key in cases:
            self.assertEqual(forms.classify(f), key, f["label"])

    def test_refused_domains(self):
        for url in ("https://www.linkedin.com/jobs/view/1", "https://www.xing.com/jobs/x", "https://www.stepstone.de/a",
                    "https://de.indeed.com/viewjob", "https://www.glassdoor.de/job"):
            self.assertTrue(forms.refused_domain(url), url)
        self.assertIsNone(forms.refused_domain("https://acme.jobs.personio.de/job/1"))
        self.assertIsNone(forms.refused_domain("https://boards.greenhouse.io/acme/jobs/1"))

    def test_answer_match_and_normalize(self):
        self.assertEqual(answers.normalize("Notice period (in weeks)*"), "notice period in weeks")
        self.assertEqual(answers.normalize("Software Tester (m/w/d)?"), "software tester")
        saved = answers.remember([], "Notice period in weeks", "4", "text")
        saved = answers.remember(saved, "How many years of Python experience do you have?", "4", "text")
        self.assertEqual(answers.match(saved, "Notice period (in weeks)*")["answer"], "4")
        self.assertEqual(answers.match(saved, "How many years of experience with Python do you have?")["answer"], "4")
        self.assertIsNone(answers.match(saved, "What is your notice period?"))
        saved = answers.remember(saved, "notice period in weeks!", "6", "text")
        self.assertEqual([e["answer"] for e in saved if e["norm"] == "notice period in weeks"], ["6"])
        path = Path(tempfile.mkdtemp()) / "a" / "answers.json"
        answers.save(path, saved)
        self.assertEqual(answers.load(path), saved)

    def test_plan_skips_filled_fields(self):
        p = forms.plan([field("Phone", value="+1 555"), field("First name")], VALUES, [])
        self.assertEqual([a["id"] for a in p["actions"]], ["First name"])

    def test_plan_sensitive_only_from_saved(self):
        fields = [field("Salary expectation"), field("Do you need a visa?", kind="select", options=["Yes", "No"])]
        p = forms.plan(fields, VALUES, [])
        self.assertEqual({x["reason"] for x in p["left"]}, {"sensitive"})
        saved = answers.remember([], "Salary expectation", "60000", "text")
        saved = answers.remember(saved, "Salary expectations per year", "65000", "text")
        p = forms.plan(fields, VALUES, saved)
        self.assertEqual([(a["id"], a["value"], a["source"]) for a in p["actions"]],
                         [("Salary expectation", "60000", "saved")])

    def test_plan_consent_never(self):
        saved = answers.remember([], "I accept the privacy policy", "yes", "checkbox")
        p = forms.plan([field("I accept the privacy policy", kind="checkbox")], VALUES, saved)
        self.assertEqual((p["actions"], [x["reason"] for x in p["left"]]), ([], ["consent"]))

    def test_plan_files(self):
        fields = [field("Resume", kind="file"), field("Cover letter", kind="file"), field("Zeugnisse", kind="file")]
        p = forms.plan(fields, VALUES, [])
        self.assertEqual([x["reason"] for x in p["left"]],
                         ["no CV yet: Generate first", "no CV yet: Generate first", "file"])
        p = forms.plan(fields, {**VALUES, "cv_file": "C:/a/cv.pdf", "letter_file": "C:/a/cover_letter.pdf"}, [])
        self.assertEqual([(a["value"], a["source"]) for a in p["actions"]],
                         [("C:/a/cv.pdf", "file"), ("C:/a/cover_letter.pdf", "file")])

    def test_plan_free_text_goes_to_claude_choice_does_not(self):
        fields = [field("Why us?", kind="textarea", fid="q1"),
                  field("Relocate?", kind="select", fid="q2", options=["Yes", "No"])]
        p = forms.plan(fields, VALUES, [])
        self.assertEqual(p["ask_claude"], [{"id": "q1", "label": "Why us?"}])
        self.assertEqual([x["reason"] for x in p["left"]], ["choice"])
        p = forms.plan(fields, VALUES, [], claude_answers={"q1": "Because of your test culture."})
        self.assertEqual([(a["id"], a["source"]) for a in p["actions"]], [("q1", "claude")])
        p = forms.plan(fields, VALUES, [], claude_answers={"q1": ""})
        self.assertEqual([x["reason"] for x in p["left"]], ["no answer", "choice"])

    def test_profile_values(self):
        d = Path(tempfile.mkdtemp())
        (d / "cv.pdf").write_bytes(b"%PDF")
        (d / "content.json").write_text('{"content": {"cover_letter": {"salutation": "Dear team,", '
                                        '"paragraphs": ["One.", "Two."], "closing": "Kind regards,"}}}',
                                        encoding="utf-8")
        prof = {"personal": {"first_name": "Alex", "last_name": "Muster", "city": "Berlin"},
                "profile": {"name": "Alex Muster", "email": "a@example.com", "phone": "+49 1", "linkedin": "L",
                            "portfolio": "P"}, "experience": {}}
        v = forms.profile_values(prof, d)
        self.assertEqual((v["first_name"], v["full_name"], v["city"], v["website"]),
                         ("Alex", "Alex Muster", "Berlin", "P"))
        self.assertTrue(v["cv_file"].endswith("cv.pdf"))
        self.assertNotIn("letter_file", v)
        self.assertEqual(v["letter_text"], "Dear team,\n\nOne.\n\nTwo.\n\nKind regards,\nAlex Muster")
        self.assertNotIn("cv_file", forms.profile_values(prof, None))


@unittest.skipUnless(HAVE_BROWSER, "Edge and Playwright not installed")
class BrowserLive(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.b = browser.HiretronBrowser({}, Path(self.dir), headless=True, port=TEST_PORT)

    def tearDown(self):
        self.b.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_open_and_read_local_page(self):
        url = write_pages(self.dir, {
            "page.html": "<html><head><title>Job page</title></head><body><nav>Menu Login</nav>"
                         "<iframe src='ad.html' width=800 height=600></iframe></body></html>",
            "ad.html": "<html><body><main><h1>QA Automation Engineer</h1>"
                       + "<p>We test our product with Playwright and Python every day.</p>" * 20
                       + "</main></body></html>",
        })
        self.b.open_url(url)
        self.assertTrue(self.b.is_running())
        page = self.b.read_page()
        self.assertEqual(page["title"], "Job page")
        self.assertIn("QA Automation Engineer", page["text"])
        self.assertNotIn("Menu Login", page["text"])
        self.assertTrue(self.b.is_running())  # reading must not close the window


if __name__ == "__main__":
    unittest.main()
