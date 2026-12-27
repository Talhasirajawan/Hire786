"""Claude applier part 2: HIRETRON browser window, form logic, filling. Browser tests run only when Microsoft Edge
and Playwright are installed (headless, temporary profile, a free port each, so parts of this file can run side by
side); everything else is offline."""
import email
import email.policy
import json
import os
import random
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from jobhunter.applier import answers, browser, flow, forms, manual, profile
from jobhunter.applier import run as applier_run
from tests.test_applier import FakeCompile, claude_content, profile_dir

EDGE_PATHS = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]
try:
    import playwright  # noqa: F401
    HAVE_PLAYWRIGHT = True
except ImportError:
    HAVE_PLAYWRIGHT = False
HAVE_BROWSER = HAVE_PLAYWRIGHT and any(os.path.isfile(p) for p in EDGE_PATHS)


def free_ports(n=1):
    """The first of n ports in a row that nothing uses, below the ones Windows hands out by itself (a connection to
    such a port with nothing behind it can end up connected to itself)."""
    while True:
        first = random.randrange(20000, 40000)
        held = [socket.socket() for _ in range(n)]
        try:
            for i, s in enumerate(held):
                s.bind(("127.0.0.1", first + i))
            return first
        except OSError:
            continue
        finally:
            for s in held:
                s.close()


class Site:
    """A local web site for the form tests: serves a folder and records every POST, i.e. what a click sent."""

    def __init__(self, folder):
        import functools
        import http.server
        posts = self.posts = []

        class Handler(http.server.SimpleHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                posts.append(self.path)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *args):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=folder))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/"

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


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

    def test_each_window_has_its_own_port_and_profile(self):
        """Up to applier.browser_windows HIRETRON windows run applications side by side: window 1 keeps the
        original profile (its logins), window n uses the next port and its own profile folder."""
        d = Path(tempfile.mkdtemp())
        one = browser.HiretronBrowser({}, d)
        two = browser.HiretronBrowser({"applier": {"browser_port": 9400}}, d, window=2)
        three = browser.HiretronBrowser({}, d, window=3)
        self.assertEqual((one.port, one.profile), (browser.DEFAULT_PORT, d / "applier" / "browser"))
        self.assertEqual((two.port, two.profile), (9401, d / "applier" / "browser-2"))
        self.assertEqual((three.port, three.profile), (browser.DEFAULT_PORT + 2, d / "applier" / "browser-3"))

    def test_logins_are_copied_only_into_windows_2_and_up_while_window_1_is_open(self):
        d = Path(tempfile.mkdtemp())
        cfg = {"applier": {"browser_port": 9450}}  # nothing listens there: window 1 is closed
        self.assertEqual(browser.HiretronBrowser(cfg, d).take_logins(), 0)
        self.assertEqual(browser.HiretronBrowser(cfg, d, window=2).take_logins(), 0)
        off = browser.HiretronBrowser({"applier": {"browser_port": 9450, "share_logins": False}}, d, window=2)
        self.assertFalse(off.share_logins)
        self.assertTrue(browser.HiretronBrowser(cfg, d, window=2).share_logins)



def field(label, kind="text", value="", name="", fid=None, options=None, required=False, ctx="", in_form=False):
    return {"id": fid or label, "kind": kind, "label": label, "name": name, "required": required, "value": value,
            "options": options or [], "ctx": ctx, "in_form": in_form}


def box(question, option, fid, value=""):
    """A checkbox as forms.scan reads it: one answer of a question."""
    return {**field(f"{question}: {option}", kind="checkbox", fid=fid, value=value), "question": question,
            "option": option}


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

    def test_classify_personio_short_names_and_start_date(self):
        self.assertEqual(forms.classify(field("First")), "first_name")
        self.assertEqual(forms.classify(field("Last")), "last_name")
        for label in ("Available from* (required)", "Verfügbar ab", "Frühester Eintrittstermin", "Earliest start date",
                      "Start date"):
            self.assertEqual(forms.classify(field(label)), "availability", label)

    def test_availability_value_follows_label_language(self):
        prof = {"personal": {"first_name": "A", "immediate_start": True}, "profile": {}, "experience": {}}
        values = forms.profile_values(prof, None)
        self.assertEqual(values["availability"], "Immediately")
        p = forms.plan([field("Verfügbar ab"), field("Available from")], values, [])
        self.assertEqual([a["value"] for a in p["actions"]], ["Ab sofort", "Immediately"])
        self.assertNotIn("availability", forms.profile_values({"personal": {}, "profile": {}, "experience": {}}, None))

    def test_site_search_alerts_and_cookie_fields_are_noise(self):
        # what Adzuna's job page showed (Brainlab, job 1416)
        noise = [field("Was?", name="q", ctx="form action=https://www.adzuna.de/search"),
                 field("Wo?", name="w", ctx="form action=https://www.adzuna.de/search"),
                 field("Jetzt ähnliche Jobs per E-Mail erhalten", kind="email", name="email_alert"),
                 field("PERFORMANCE", kind="checkbox", name="cookiescript_category_performance",
                       ctx="cookiescript_injected"),
                 field("Ja bitte - ich möchte ähnliche Jobs erhalten", kind="checkbox"),
                 field("Newsletter abonnieren", kind="checkbox")]
        for f in noise:
            self.assertTrue(forms.is_noise(f), f["label"])
        for f in (field("Vorname"), field("E-Mail", kind="email"), field("I accept the privacy policy", kind="checkbox"),
                  field("Lebenslauf", kind="file"), field("Wohnort")):
            self.assertFalse(forms.is_noise(f), f["label"])

    def test_looks_like_application(self):
        self.assertFalse(flow.looks_like_application([field("Was?"), field("Wo?"), field("Your email", kind="email")]))
        self.assertTrue(flow.looks_like_application([field("Vorname"), field("E-Mail", kind="email")]))
        self.assertTrue(flow.looks_like_application([field("Upload CV", kind="file")]))

    def test_confirmation_box_is_consent(self):
        self.assertEqual(forms.classify(field("Confirmed: I confirm that my details are correct", kind="checkbox")),
                         "consent")
        self.assertEqual(forms.classify(field("Hiermit bestätige ich die Richtigkeit", kind="checkbox")), "consent")

    def test_how_did_you_hear_from_the_job_source(self):
        self.assertEqual(forms.classify(field("How did you hear about us?")), "found_via")
        self.assertEqual(forms.classify(field("Wie sind Sie auf uns aufmerksam geworden?", kind="select")), "found_via")
        self.assertEqual(forms.found_via("linkedin"), "LinkedIn")
        self.assertEqual(forms.found_via("adzuna"), "Job board")
        p = forms.plan([field("How did you hear about us?", kind="select",
                              options=["Please select", "Friend", "Online job board", "Other"])],
                       {"found_via": "Job board"}, [])
        self.assertEqual([a["value"] for a in p["actions"]], ["Online job board"])
        p = forms.plan([field("Woher kennen Sie uns?", kind="select", options=["Bitte wählen", "Messe", "Sonstiges"])],
                       {"found_via": "Job board"}, [])
        self.assertEqual([a["value"] for a in p["actions"]], ["Sonstiges"])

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

    def test_plan_free_text_and_choice_go_to_claude(self):
        fields = [field("Why us?", kind="textarea", fid="q1"),
                  field("Relocate?", kind="select", fid="q2", options=["Yes", "No"]),
                  field("Start date", kind="date", fid="q3")]
        p = forms.plan(fields, {}, [])
        self.assertEqual(p["ask_claude"], [{"id": "q1", "label": "Why us?", "kind": "textarea", "options": []},
                                           {"id": "q2", "label": "Relocate?", "kind": "select",
                                            "options": ["Yes", "No"]}])
        p = forms.plan(fields, {}, [], claude_answers={"q1": "Because of your test culture.", "q2": "no"})
        self.assertEqual([(a["id"], a["value"], a["source"]) for a in p["actions"]],
                         [("q1", "Because of your test culture.", "claude"), ("q2", "No", "claude")])
        p = forms.plan(fields, {}, [], claude_answers={"q1": "", "q2": "Maybe"})
        self.assertEqual([(x["id"], x["reason"]) for x in p["left"]],
                         [("q1", "no answer"), ("q2", "no answer"), ("q3", "no answer")])

    def test_input_dropdowns_are_choice_questions(self):
        # React-Select and the like: options are read by opening the list; a list that fills only while typing
        # (a city search) has none yet
        fields = [field("Can you commute?", kind="combo", fid="c1", options=["Yes", "No"]),
                  field("Languages (select all that apply)", kind="combo", fid="c2",
                        options=["English", "German", "French"]),
                  field("Nearest office", kind="combo", fid="c3")]
        p = forms.plan(fields, {}, [])
        self.assertEqual([(q["id"], q["kind"], q["options"]) for q in p["ask_claude"]],
                         [("c1", "combo", ["Yes", "No"]), ("c2", "combo", ["English", "German", "French"]),
                          ("c3", "combo", [])])
        p = forms.plan(fields, {}, [], claude_answers={"c1": "yes", "c2": "English; German", "c3": "Berlin"})
        self.assertEqual([(a["id"], a["value"]) for a in p["actions"]],
                         [("c1", "Yes"), ("c2", "English; German"), ("c3", "Berlin")])
        p = forms.plan(fields[:1], {}, [], claude_answers={"c1": "Maybe"})
        self.assertEqual([(x["id"], x["reason"]) for x in p["left"]], [("c1", "no answer")])
        p = forms.plan([field("How did you hear about us?*", kind="combo", options=["Referral", "Job Board - LinkedIn"])],
                       {"found_via": "LinkedIn"}, [])
        self.assertEqual([a["value"] for a in p["actions"]], ["Job Board - LinkedIn"])

    def test_profile_value_that_is_none_of_the_options_makes_it_a_question(self):
        # "location" in the label makes this the city field, but no option is a city: Claude picks one
        relocate = field("Do you currently live or are you willing to relocate to the job's location?*", kind="combo",
                         fid="r1", options=["I currently live in this job's location.",
                                            "I am willing to relocate to this job's location.",
                                            "I do not live and not willing to relocate to this job's location."])
        country = field("Country*", kind="select", fid="c1", options=["France", "Germany"])
        p = forms.plan([relocate, country], VALUES, [])
        self.assertEqual([q["id"] for q in p["ask_claude"]], ["r1", "c1"])
        p = forms.plan([field("City", kind="combo", fid="c2", options=["Hamburg", "Berlin (Mitte)"])], VALUES, [])
        self.assertEqual([(a["id"], a["value"], a["source"]) for a in p["actions"]],
                         [("c2", "Berlin (Mitte)", "profile")])

    def test_pick_option_matches_whole_words_and_never_guesses_between_two_noes(self):
        self.assertIsNone(forms.pick_option(["I do not know", "Yes"], "No"))
        self.assertEqual(forms.pick_option(["Female", "Male (he/him)"], "Male"), "Male (he/him)")
        self.assertEqual(forms.pick_option(["Yes, I need a visa", "No, I hold a valid work permit"], "No"),
                         "No, I hold a valid work permit")
        self.assertIsNone(forms.pick_option(["Yes", "No, I am an EU citizen", "No, I hold a work permit"], "No"))
        self.assertEqual(forms.pick_option(["New Berlin, Wisconsin", "Berlin, Germany"], "Berlin"), "Berlin, Germany")
        self.assertEqual(forms.pick_many(["English", "German", "French"], "English, German"), ["English", "German"])
        long = "No, because I hold a valid work permit (student permit)."
        self.assertEqual(forms.pick_many(["Yes", long], long), [long])
        self.assertEqual(forms.pick_many(["Yes", "No"], "Maybe"), [])

    def test_stay_in_touch_dropdowns_are_consent_and_citizenship_is_personal(self):
        yes = "Yes, I would like to stay in touch about future job opportunities."
        self.assertEqual(forms.classify(field("Stay in the know!*", kind="combo", options=[yes, "No"])), "consent")
        self.assertEqual(forms.classify(field("Updates", kind="combo", options=[yes, "No"])), "consent")
        self.assertEqual(forms.classify(field("Do you accept our privacy policy?", kind="select",
                                              options=["Yes", "No"])), "consent")
        self.assertEqual(forms.classify(field("How did you hear about us?", kind="combo",
                                              options=["Talent pool", "LinkedIn"])), "found_via")
        self.assertEqual(forms.classify(field("Your Citizenship(s) (select all that apply)*", kind="combo")),
                         "sensitive")
        saved = answers.remember([], "Stay in the know!*", yes, "combo")
        p = forms.plan([field("Stay in the know!*", kind="combo", options=[yes, "No"])], VALUES, saved)
        self.assertEqual((p["actions"], [x["reason"] for x in p["left"]]), ([], ["consent"]))

    def test_sensitive_from_personal_file(self):
        personal = {"expected_salary": "55000", "sponsorship_needed": False, "gender": "Male",
                    "date_of_birth": "01.01.1990"}
        cases = [(field("Expected salary"), "55000"),
                 (field("Do you require visa sponsorship?", kind="select", options=["Yes", "No"]), "No"),
                 (field("Are you authorized to work in Germany?", kind="radio", options=["Yes", "No"]), "Yes"),
                 (field("Benötigen Sie ein Visum?", kind="radio", options=["Ja", "Nein"]), "Nein"),
                 (field("Anrede", kind="select", options=["Frau", "Herr", "Divers"]), "Herr"),
                 (field("Geschlecht", kind="select", options=["weiblich", "männlich", "divers"]), "männlich"),
                 (field("Nationality"), None)]
        for f, want in cases:
            self.assertEqual(forms.sensitive_value(f, personal), want, f["label"])
        p = forms.plan([field("Expected salary"), field("Nationality")], {}, [], personal=personal)
        self.assertEqual([(a["value"], a["source"]) for a in p["actions"]], [("55000", "profile")])
        self.assertEqual([x["reason"] for x in p["left"]], ["sensitive"])

    def test_yes_and_no_boxes_get_one_tick(self):
        """Regression (2026-12-20): Yes and No were both ticked for the work permit question."""
        q = "Do you currently have a valid work permit?*"
        yes, no = box(q, "Yes", "0:4"), box(q, "No", "0:5")
        for needs, ticked in ((False, "0:4"), (True, "0:5")):
            p = forms.plan([yes, no], {}, [], personal={"sponsorship_needed": needs})
            self.assertEqual([(a["id"], a["kind"], a["value"], a["source"]) for a in p["actions"]],
                             [(ticked, "checkbox", "yes", "profile")])
            self.assertEqual(p["left"], [])
        p = forms.plan([yes, no], {}, [])  # no answer in the profile: one line for the user, not two
        self.assertEqual((p["actions"], [(x["label"], x["reason"]) for x in p["left"]]), ([], [(q, "sensitive")]))
        p = forms.plan([{**yes, "value": "on"}, no], {}, [], personal={"sponsorship_needed": True})
        self.assertEqual((p["actions"], p["left"]), ([], []))  # answered already

    def test_yes_and_no_boxes_are_one_question_for_claude_and_for_saved_answers(self):
        q = "Can you work on site twice a week?"
        boxes = [box(q, "Ja", "0:1"), box(q, "Nein", "0:2"), box(q, "Keine Angabe", "0:3")]
        p = forms.plan(boxes, {}, [])
        self.assertEqual(p["ask_claude"], [{"id": "0:1", "label": q, "kind": "radio",
                                            "options": ["Ja", "Nein", "Keine Angabe"]}])
        p = forms.plan(boxes, {}, [], claude_answers={"0:1": "Nein"})
        self.assertEqual([(a["id"], a["value"], a["source"]) for a in p["actions"]], [("0:2", "yes", "claude")])
        p = forms.plan(boxes, {}, answers.remember([], q, "Yes", "boxes"))
        self.assertEqual([(a["id"], a["value"], a["source"]) for a in p["actions"]], [("0:1", "yes", "saved")])

    def test_two_questions_with_the_same_heading_keep_their_own_boxes(self):
        boxes = [box("Please choose", "Yes", "1"), box("Please choose", "No", "2"),
                 box("Please choose", "Yes", "3"), box("Please choose", "No", "4")]
        p = forms.plan(boxes, {}, [], claude_answers={"1": "Yes", "3": "No"})
        self.assertEqual([a["id"] for a in p["actions"]], ["1", "4"])

    def test_gender_boxes_get_one_tick_and_lists_of_choices_stay_separate(self):
        boxes = [box("Gender", o, o) for o in ("Female", "Male", "Diverse")]
        p = forms.plan(boxes, {}, [], personal={"gender": "Male"})
        self.assertEqual([(a["id"], a["value"]) for a in p["actions"]], [("Male", "yes")])
        q = "Which type of position are you applying for?"
        boxes = [box(q, "Internship", "1"), box(q, "Working Student", "2")]  # several can be true: asked one by one
        p = forms.plan(boxes, {}, [])
        self.assertEqual([x["label"] for x in p["ask_claude"]], [f"{q}: Internship", f"{q}: Working Student"])

    def test_yes_and_no_boxes_for_a_consent_are_the_users(self):
        q = "Do you accept our privacy policy?"
        p = forms.plan([box(q, "Yes", "1"), box(q, "No", "2")], {}, answers.remember([], q, "Yes", "boxes"))
        self.assertEqual((p["actions"], [(x["label"], x["reason"]) for x in p["left"]]), ([], [(q, "consent")]))

    def test_the_answer_the_user_ticks_is_kept_with_its_question(self):
        q = "Can you work on site twice a week?"
        yes, no = box(q, "Yes", "1"), box(q, "No", "2")
        tracker = forms.AnswerTracker()
        tracker.see([yes, no])
        tracker.see([yes, {**no, "value": "on"}])
        self.assertEqual(tracker.answers(), [(q, "No", "boxes")])

    def test_work_permit_questions(self):
        """Answered from the profile for Germany and the EU only; another country, freelance work and open questions
        are the user's."""
        yes_no = dict(kind="radio", options=["Yes", "No"])
        personal = {"sponsorship_needed": False}
        cases = [("Are you currently legally allowed to work in Germany?*", "Yes"),
                 ("Are you legally eligible to work in the country in which this job is located?", "Yes"),
                 ("Are you eligible to work in Germany?", "Yes"),
                 ("Are you legally permitted to work here?", "Yes"),
                 ("Are you legally allowed to work in our Berlin digital team?", "Yes"),
                 ("Do you have an unrestricted work permit for Germany? *", "Yes"),
                 ("Do you have valid working visa in Germany?*", "Yes"),
                 ("Are you authorised to work in Germany without requiring sponsorship?", "Yes"),
                 ("Do you require a visa/work permit to work in the EU?*", "No"),
                 ("Will you need sponsorship to be legally authorized to work in Germany?", "No"),
                 ("Will you now or in the future require company visa sponsorship?", "No"),
                 ("Are you legally authorized to work in the United States without requiring sponsorship?", None),
                 ("Do you have the right to work in the UK?", None),
                 ("Do you currently have a valid work permit for EU or UK? *", None),
                 ("Are you legally permitted to work as a freelancer?", None)]
        for label, want in cases:
            f = field(label, **yes_no)
            self.assertEqual(forms.classify(f), "sensitive", label)
            self.assertEqual(forms.sensitive_value(f, personal), want, label)
        self.assertIsNone(forms.sensitive_value(field("What is your right to work in Germany or Hungary?"), personal))
        german = field("Dürfen Sie in Deutschland arbeiten?", kind="radio", options=["Ja", "Nein"])
        self.assertEqual((forms.classify(german), forms.sensitive_value(german, personal)), ("sensitive", "Ja"))
        self.assertEqual(forms.classify(field("Do you like to work with us?", **yes_no)), "question")

    PERMIT = {"sponsorship_needed": False, "residence_permit": "Residence permit with work allowed",
              "residence_permit_de": "Aufenthaltserlaubnis mit Arbeitserlaubnis"}

    def test_a_permit_label_without_a_question_asks_whether_you_have_one(self):
        """Regression (2026-12-27): "Work permit: Yes / No" was answered No, like "Do you need a visa?"."""
        yes_no, ja_nein = dict(kind="radio", options=["Yes", "No"]), dict(kind="radio", options=["Ja", "Nein"])
        cases = [(field("Work permit", **yes_no), "Yes"),
                 (field("Valid work permit?", **yes_no), "Yes"),
                 (field("Arbeitserlaubnis vorhanden?", **ja_nein), "Ja"),
                 (field("Gültige Arbeitserlaubnis für Deutschland", **ja_nein), "Ja"),
                 (field("Visa sponsorship", **yes_no), "No"),
                 (field("Benötigen Sie eine Arbeitserlaubnis?", **ja_nein), "Nein"),
                 (field("Are you able to work in Germany without needing a visa?", **yes_no), "Yes"),
                 (field("Visa", **yes_no), None)]  # have one or need one?
        for f, want in cases:
            self.assertEqual(forms.sensitive_value(f, {"sponsorship_needed": False}), want, f["label"])
        self.assertEqual(forms.sensitive_value(field("Work permit", **yes_no), {"sponsorship_needed": True}), "No")

    def test_open_work_permit_questions_get_the_permit(self):
        en, de = self.PERMIT["residence_permit"], self.PERMIT["residence_permit_de"]
        status = ["EU citizen", "EU Blue Card", "Permanent residence permit", "Residence permit", "None"]
        cases = [(field("Which work permit do you have?"), en),
                 (field("What is your current visa status?"), en),
                 (field("Work permit"), en),
                 (field("Aufenthaltstitel"), de),
                 (field("Welche Arbeitserlaubnis haben Sie?", kind="textarea"), de),
                 (field("Do you need a visa?"), "No"),
                 (field("Work permit status", kind="select", options=status), "Residence permit"),
                 (field("Work permit status", kind="select", options=status[:3]), None),
                 (field("What is your right to work in Germany or Hungary?"), None)]
        for f, want in cases:
            self.assertEqual(forms.sensitive_value(f, self.PERMIT), want, f["label"])
        self.assertIsNone(forms.sensitive_value(field("Work permit"), {"sponsorship_needed": False}))

    def test_how_long_the_permit_lasts_is_the_users_to_answer(self):
        yes_no = dict(kind="radio", options=["Yes", "No"])
        for f in (field("Work permit valid until"), field("Arbeitserlaubnis gültig bis"),
                  field("Until when is your residence permit valid?"), field("Residence permit", kind="date"),
                  field("Residence permit number"), field("Is your work permit valid for at least 12 months?", **yes_no),
                  field("Do you have a permanent work permit?", **yes_no),
                  field("Besitzen Sie eine unbefristete Arbeitserlaubnis?", kind="radio", options=["Ja", "Nein"])):
            self.assertEqual(forms.classify(f), "sensitive", f["label"])
            self.assertIsNone(forms.sensitive_value(f, self.PERMIT), f["label"])

    CITIZEN = {"citizenship": "Canadian", "citizenship_de": "kanadisch", "citizenship_country": "Canada"}

    def test_citizenship_comes_from_the_profile(self):
        cases = [(field("Nationality"), "Canadian"),
                 (field("Staatsangehörigkeit"), "kanadisch"),
                 (field("Which citizenship do you have?"), "Canadian"),
                 (field("Your Citizenship(s)*", kind="combo"), "Canada"),  # its list fills while typing
                 (field("Citizenship", kind="select", options=["Dutch", "Canadian"]), "Canadian"),
                 (field("Staatsangehörigkeit", kind="select", options=["deutsch", "kanadisch"]), "kanadisch"),
                 (field("Nationality", kind="select", options=["Germany", "Canada"]), "Canada"),
                 (field("Nationality", kind="select", options=["EU", "Other"]), None)]
        for f, want in cases:
            self.assertEqual(forms.classify(f), "sensitive", f["label"])
            self.assertEqual(forms.sensitive_value(f, self.CITIZEN), want, f["label"])
        self.assertIsNone(forms.sensitive_value(field("Nationality"), {"citizenship": ""}))
        f = field("Your Citizenship(s) (select all that apply)*", kind="combo", options=["Netherlands", "Canada"])
        p = forms.plan([f], {}, [], personal=self.CITIZEN)
        self.assertEqual([(a["value"], a["source"]) for a in p["actions"]], [("Canada", "profile")])

    def test_are_you_a_citizen_of(self):
        """Yes only for the country in the profile, No when others are named, and nothing in between is guessed."""
        yes_no = dict(kind="radio", options=["Yes", "No"])
        cases = [("Are you a citizen or dual citizen of Cuba, Iran, North Korea, Syria or North Sudan?", "No"),
                 ("Are you a citizen of Canada or Iceland?", "Yes"),
                 ("Are you a citizen of any of the following countries: Cuba, Iran?", "No"),
                 ("Are you an EU citizen?", "No"),
                 ("Are you a German citizen?", "No"),
                 ("Are you an EU citizen or do you have a valid work permit?", "Yes"),
                 ("Are you a citizen of a non-EU country?", None),
                 ("Are you a citizen or resident of the EU?", None),
                 ("Are you a citizen of a Commonwealth country?", None),
                 ("Do you hold any other citizenship?", None),
                 ("Have you ever been a citizen of Iran?", None),
                 ("Are you a US citizen or authorized to work in the United States?", None)]
        for label, want in cases:
            f = field(label, **yes_no)
            self.assertEqual(forms.classify(f), "sensitive", label)
            self.assertEqual(forms.sensitive_value(f, {**self.CITIZEN, **self.PERMIT}), want, label)
            self.assertIsNone(forms.sensitive_value(f, {}), label)
        german = field("Besitzen Sie die deutsche Staatsangehörigkeit?", kind="radio", options=["Ja", "Nein"])
        self.assertEqual(forms.sensitive_value(german, self.CITIZEN), "Nein")
        eu = field("Are you an EU citizen?", **yes_no)
        for own, eu_answer, german_answer in (("deutsch", "Yes", "Ja"), ("norwegisch", None, "Nein")):
            p = {"citizenship_de": own, "citizenship_country": {"deutsch": "Germany"}.get(own, "Norway")}
            self.assertEqual((forms.sensitive_value(eu, p), forms.sensitive_value(german, p)),
                             (eu_answer, german_answer), own)

    def test_moving_is_a_question_for_claude_not_the_city(self):
        for label in ("Are you willing to relocate to our location?", "Would you relocate to another country?",
                      "Umzugsbereitschaft an den Standort Köln", "Sind Sie bereit, an unseren Standort umzuziehen?"):
            self.assertEqual(forms.classify(field(label)), "question", label)
        self.assertEqual(forms.classify(field("Location")), "city")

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

    # ---- salary: the ad's range first, then the user's range; one number = the middle
    def test_salary_range_from_ad_text(self):
        cases = [("Salary: €55,000 – €65,000 per year", (55000, 65000)),
                 ("Gehalt: 60.000 bis 75.000 € brutto jährlich", (60000, 75000)),
                 ("We pay 55k-70k EUR plus equity", (55000, 70000)),
                 ("Vergütung 4.500 – 5.500 € brutto monatlich", (54000, 66000)),
                 ("Founded 2018 - 2024 in Berlin, teams of 5-10, 40h/week", None),
                 ("Hourly rate €25-35", None),
                 ("", None)]
        for text, want in cases:
            self.assertEqual(forms.salary_range(text), want, text)
        self.assertEqual(forms.salary_range("55000 to 65000", bare=True), (55000, 65000))
        self.assertIsNone(forms.salary_range("55000 to 65000"))  # no currency or salary word: not an ad range

    def test_salary_answer_prefers_the_ads_range(self):
        personal = {"expected_salary": "55000 to 65000"}
        ad = "Python and Playwright. Salary €70,000 – €80,000 depending on experience."
        self.assertEqual(forms.sensitive_value(field("Expected salary"), personal, ad), "70000 to 80000")
        self.assertEqual(forms.sensitive_value(field("Salary expectation (EUR)", kind="number"), personal, ad),
                         "75000")

    def test_salary_answer_falls_back_to_the_users_range(self):
        personal = {"expected_salary": "55000 to 65000"}
        self.assertEqual(forms.sensitive_value(field("Expected salary"), personal, "No salary here."),
                         "55000 to 65000")
        self.assertEqual(forms.sensitive_value(field("Gehaltsvorstellung"), personal), "55000 bis 65000")
        self.assertEqual(forms.sensitive_value(field("Expected annual salary", kind="number"), personal), "60000")
        bands = ["Bitte wählen", "40.000 - 50.000 €", "50.000 - 60.000 €", "60.000 - 70.000 €", "über 70.000 €"]
        self.assertEqual(forms.sensitive_value(field("Gehaltsvorstellung", kind="select", options=bands), personal),
                         "60.000 - 70.000 €")
        p = forms.plan([field("Salary (EUR)", kind="number")], {}, [], personal=personal,
                       job_text="Salary €70,000 – €80,000.")
        self.assertEqual([a["value"] for a in p["actions"]], ["75000"])

    def test_hourly_salary_is_never_the_yearly_range(self):
        personal = {"expected_salary": "55000 to 65000"}
        for label in ("Salary expectation (per hour)", "Stundensatz", "Daily rate (EUR)", "Tagessatz"):
            self.assertIsNone(forms.sensitive_value(field(label), personal), label)
        p = forms.plan([field("Salary expectation (per hour)")], {}, [], personal=personal)
        self.assertEqual([x["reason"] for x in p["left"]], ["sensitive"])
        self.assertEqual(forms.sensitive_value(field("Salary expectation (per hour)"),
                                               {**personal, "expected_hourly_rate": "55"}), "55")

    def test_monthly_salary_is_the_yearly_range_over_12(self):
        personal = {"expected_salary": "55000 to 65000"}
        self.assertEqual(forms.sensitive_value(field("Expected salary (per month)", kind="number"), personal), "5000")
        self.assertEqual(forms.sensitive_value(field("Gehaltsvorstellung (brutto/Monat)"), personal), "4600 bis 5400")

    # ---- answers the user types are kept for the next form
    def test_answers_the_user_typed_are_kept(self):
        yesno = ["Yes", "No"]
        t = forms.AnswerTracker()
        t.see([field("Why us?", kind="textarea"), field("First name", value="Alex"),
               field("Expected salary", value="55000 to 65000"), field("Salary expectation (per hour)"),
               field("IMS experience?", kind="select", value="No", options=yesno),
               field("I accept the privacy policy", kind="checkbox")])
        t.see([field("Why us?", kind="textarea", value="Your product."), field("First name", value="Alexander"),
               field("Expected salary", value="70000"), field("Salary expectation (per hour)", value="60"),
               field("IMS experience?", kind="select", value="No", options=yesno),
               field("I accept the privacy policy", kind="checkbox", value="on")])
        t.see([field("Notice period", value="")])           # a later page, not answered
        self.assertEqual(t.answers(), [("Why us?", "Your product.", "textarea"),
                                       ("Salary expectation (per hour)", "60", "text")])
        d = Path(tempfile.mkdtemp())
        self.assertEqual(forms.save_user_answers(d, t.answers()), 2)
        saved = answers.load(forms.answers_path(d))
        p = forms.plan([field("Why us?", kind="textarea"), field("Salary expectation (per hour)")], {}, saved,
                       personal={"expected_salary": "55000 to 65000"})
        self.assertEqual([(a["value"], a["source"]) for a in p["actions"]],
                         [("Your product.", "saved"), ("60", "saved")])
        self.assertEqual(forms.save_user_answers(d, []), 0)

    # ---- address: street, postal code and the full address are separate fields
    def test_address_fields_are_separate(self):
        self.assertEqual([forms.classify(field(x)) for x in ("PLZ", "Postleitzahl", "Zip code", "Postal code")],
                         ["postal_code"] * 4)
        self.assertEqual([forms.classify(field(x)) for x in ("Straße und Hausnummer", "Street")], ["street"] * 2)
        self.assertEqual([forms.classify(field(x)) for x in ("Address", "Adresse")], ["address"] * 2)
        prof = {"personal": {"street": "Musterstraße", "house_number": "12", "postal_code": "10115",
                             "city": "Berlin"}, "profile": {}, "experience": {}}
        v = forms.profile_values(prof, None)
        self.assertEqual((v["street"], v["postal_code"], v["address"]),
                         ("Musterstraße 12", "10115", "Musterstraße 12, 10115 Berlin"))
        v = forms.profile_values({"personal": {"postal_code": "10115", "city": "Berlin"}}, None)
        self.assertEqual((v.get("street"), v.get("postal_code"), v.get("address")), (None, "10115", None))



class FakePage:
    url = "https://www.linkedin.com/jobs/view/123"


class FakeBrowser:
    from contextlib import contextmanager

    @contextmanager
    def page(self):
        yield FakePage()


class FillOffline(unittest.TestCase):
    def test_refused_domain_page(self):
        report = forms.fill_open_page(FakeBrowser(), job={"id": 1}, cfg={}, profile_dir=profile_dir(),
                                      data_dir=Path(tempfile.mkdtemp()))
        self.assertIn("HIRETRON does not fill forms on linkedin.com", report["message"])
        self.assertEqual(report["filled"], [])



class FlowLogic(unittest.TestCase):
    def test_job_gone_pages(self):
        gone = ["Stelle nicht verfügbar.Leider ist diese Stellenanzeige nicht mehr verfügbar. Sehen Sie sich an",
                "QA Engineer · Acme · Berlin. No longer accepting applications.", "This job has expired.",
                "Diese Stelle ist leider bereits besetzt.", "Sorry, this position has been filled."]
        alive = ["We are hiring a QA Engineer in Berlin. Apply now with your CV.",
                 "QA Engineer. " + "Playwright and Python. " * 100 + "Older jobs: no longer available"]
        for text in gone:
            self.assertTrue(flow.job_gone(text), text)
        for text in alive:
            self.assertFalse(flow.job_gone(text), text[:40])

    def test_apply_controls(self):
        yes = [("Apply for this job", "a", False, ""), ("Jetzt bewerben", "button", False, "button"),
               ("Easy Apply", "button", False, "button"), ("Apply now", "a", False, ""), ("Bewerben", "a", False, "")]
        no = [("Submit application", "button", True, "submit"), ("Apply", "button", True, "submit"),
              ("Bewerbung absenden", "button", False, "button"), ("Apply", "button", True, "button"),
              ("We are looking for people who apply their skills to " + "x" * 80, "a", False, ""),
              ("Ich bin interessiert", "button", False, "button"), ("Interessiert", "a", False, "")]
        for args in yes:
            self.assertTrue(flow.is_apply_control(*args), args[0])
        for args in no:
            self.assertFalse(flow.is_apply_control(*args), args[0])

    def test_login_pages(self):
        for url in ("https://www.adzuna.de/authenticate/register?redirect_to=5985511822",
                    "https://www.linkedin.com/login?session_redirect=x", "https://accounts.google.com/signin",
                    "https://www.stepstone.de/candidate/login", "https://karriere.example.de/anmelden"):
            self.assertTrue(flow.login_page(url), url)
        for url in ("https://acme.jobs.personio.de/job/1/apply", "https://www.adzuna.de/details/1"):
            self.assertFalse(flow.login_page(url), url)

    def test_next_and_final_buttons(self):
        """Buttons that may move a form on; never one that names the final step (those are the user's)."""
        for t in ("Next", "Weiter", "Continue", "Review", "Überprüfen", "Save and continue", "Nächste Seite"):
            self.assertTrue(flow.is_next(t), t)
        for t in ("Submit application", "Bewerbung absenden", "Send", "Apply", "Absenden", "Jetzt bewerben",
                  "Finish", "Abschließen", "Review and submit", "Continue to submit", "Confirm and send"):
            self.assertFalse(flow.is_next(t), t)

    def test_resume_needs_an_application(self):
        with self.assertRaises(ValueError) as err:
            flow.resume_flow({"id": 99}, cfg={}, profile_dir=profile_dir(), data_dir=Path(tempfile.mkdtemp()),
                             browser=FakeBrowser(), out=lambda line: None)
        self.assertIn("Generate application first", str(err.exception))

    def test_resume_takes_window_1_logins_and_opens_the_job_when_the_window_is_closed(self):
        from contextlib import contextmanager
        data = Path(tempfile.mkdtemp())
        cfg = {"applier": {"latex_cmd": [sys.executable], "output_dir": str(data / "Applications"), "agent": False}}
        job = {"id": 12, "title": "QA Engineer", "company": "Acme", "location": "Berlin", "language": "en",
               "description": "short", "url": "https://acme.example/jobs/12", "apply_url": ""}
        applier_run.generate(job, cfg=cfg, profile_dir=profile_dir(), data_dir=data, compile=WritingCompile([2]),
                             claude_run=lambda stdin, **kw: {"content": claude_content(), "usage": {}, "cost_usd": 0})
        calls = []

        class Window2:
            def take_logins(self):
                calls.append("logins")

            @contextmanager
            def tabs(self):
                calls.append("tabs")
                raise browser.BrowserError(browser.NOT_RUNNING)
                yield

            def open_url(self, url):
                calls.append(url)
                raise browser.BrowserError("no Edge in this test")

        with self.assertRaises(browser.BrowserError):
            flow.resume_flow(job, cfg=cfg, profile_dir=profile_dir(), data_dir=data, browser=Window2(),
                             out=lambda line: None)
        self.assertEqual(calls, ["logins", "tabs", "https://acme.example/jobs/12"])

    def test_needs_agent(self):
        done = {"filled": [{"label": "Vorname"}], "left": [{"label": "Privacy", "reason": "consent"},
                                                         {"label": "Salary", "reason": "sensitive"}]}
        self.assertFalse(flow.needs_agent(done, True, ""))
        stuck = {"filled": [{"label": "Vorname"}], "left": [{"label": "Source", "reason": "no answer"}]}
        self.assertTrue(flow.needs_agent(stuck, True, ""))
        self.assertTrue(flow.needs_agent({"filled": [], "left": []}, False, ""))       # no form found
        self.assertFalse(flow.needs_agent({"filled": [], "left": []}, False, "log in first"))  # login: the user
        self.assertTrue(flow.needs_agent({"filled": [{"label": "Vorname"}], "left": [], "custom": 1}, True, ""))

    def test_agent_request_and_merge(self):
        calls = []

        def fake_run(stdin, **kw):
            calls.append((stdin, kw))
            return {"content": {"status": "ready", "filled": ["How did you hear about us?"],
                                "left": [{"label": "Expected salary", "reason": "personal question"}],
                                "note": ""}, "usage": {}, "cost_usd": 0}

        report = {"filled": [{"label": "Vorname", "source": "profile", "value": "Alex"}],
                  "left": [{"id": "0:3", "label": "How did you hear about us?", "reason": "no answer"}],
                  "message": "x"}
        facts = {"name": "Alex Muster", "email": "alex@example.com", "summary": "QA", "work": []}
        merged = flow.agent_finish(report, job={"title": "QA", "company": "Acme", "source": "linkedin"}, facts=facts,
                                   files={"cv": "C:/a/Alex_Muster_CV.pdf", "letter": "C:/a/Alex_Muster_Cover_Letter.pdf"},
                                   cfg={}, port=9333, claude_run=fake_run)
        stdin, kw = calls[0]
        self.assertEqual((kw["model"], kw["effort"], kw["timeout"]), ("claude-opus-5-6", "high", 2400))  # the applier's settings
        self.assertIn("How did you hear about us?", stdin)
        self.assertIn("Alex_Muster_CV.pdf", stdin)
        self.assertNotIn("expected_salary", stdin)
        self.assertEqual(kw["schema"], flow.claude_module().AGENT_SCHEMA)
        self.assertIn("--cdp-endpoint", json.loads(Path(kw["mcp_config"]).read_text(encoding="utf-8"))
                      ["mcpServers"]["playwright"]["args"])
        self.assertEqual([f["source"] for f in merged["filled"]], ["profile", "claude agent"])
        self.assertEqual(merged["left"], [{"label": "Expected salary", "reason": "personal question"}])
        self.assertEqual(Path(kw["cwd"]), Path("C:/a"))
        self.assertIn('"found_via"', stdin)

    def test_the_agent_gets_the_permit_and_moving_but_not_the_citizenship(self):
        seen = []

        def fake_run(stdin, **kw):
            seen.append((json.loads(stdin)["applicant"], kw["system"]))
            return {"content": {"status": "ready", "filled": [], "left": [], "note": ""}, "usage": {}, "cost_usd": 0}

        facts = profile.facts({"personal": {"residence_permit": "Residence permit with work allowed",
                                            "relocation": "Would move anywhere in Germany", "citizenship": "Canadian",
                                            "citizenship_country": "Canada"}})
        flow.agent_finish({"filled": [], "left": []}, job={"title": "QA"}, facts=facts, files={}, cfg={}, port=9333,
                          claude_run=fake_run)
        applicant, rules = seen[0]
        self.assertEqual((applicant["residence_permit"], applicant["relocation"]),
                         ("Residence permit with work allowed", "Would move anywhere in Germany"))
        self.assertNotIn("Canad", json.dumps(applicant))
        self.assertIn("residence_permit", rules)

    def test_agent_report_drops_what_the_script_did(self):
        def fake_run(stdin, **kw):
            return {"content": {"status": "ready", "filled": ["First name", "How did you hear about us?"],
                                "left": [{"label": "Resume", "reason": "upload blocked"},
                                         {"label": "Privacy", "reason": "consent"}], "note": ""},
                    "usage": {}, "cost_usd": 0}
        report = {"filled": [{"label": "First name *", "source": "profile", "value": "Alex"},
                             {"label": "Resume *", "source": "file", "value": "Alex_Muster_CV.pdf"}],
                  "left": [{"label": "How did you hear about us?", "reason": "no answer"}], "message": "x"}
        merged = flow.agent_finish(report, job={"title": "QA", "source": "adzuna"}, facts={"name": "A"},
                                   files={"cv": "C:/a/A_CV.pdf"}, cfg={}, port=9333, claude_run=fake_run)
        self.assertEqual([f["label"] for f in merged["filled"]], ["First name *", "Resume *", "How did you hear about us?"])
        self.assertEqual(merged["left"], [{"label": "Privacy", "reason": "consent"}])

    def test_thank_you(self):
        self.assertTrue(flow.thank_you("https://acme.jobs.personio.de/job/1/thank-you", ""))
        self.assertTrue(flow.thank_you("https://x/apply", "Vielen Dank für Ihre Bewerbung!"))
        self.assertTrue(flow.thank_you("https://x/apply", "Thank you for applying to Acme."))
        self.assertFalse(flow.thank_you("https://x/apply", "Apply now. We thank our customers."))

    def test_stage_lines(self):
        self.assertEqual(flow.last_stage("x\nSTAGE: Reading the job ad\nSTAGE: Filling the form\n"),
                         {"stage": "Filling the form"})
        out = flow.last_stage('STAGE: a\nREADY: {"filled": 3, "left": []}\n')
        self.assertEqual(out["ready"], {"filled": 3, "left": []})
        self.assertTrue(flow.last_stage('READY: {"filled": 1}\nAPPLIED\n')["applied"])

    def test_what_the_card_shows_comes_from_the_log_alone(self):
        """So it survives a reload of the page and a restart of the dashboard, and never disappears without a word."""
        pid = "WINDOW: 2\nPID: 4\n"
        ready = pid + 'READY: {"form": true, "message": "m", "filled": [], "left": [], "at": "T1"}\n'
        wait = ready.replace("true", "false")

        def ended(how, **kw):
            return "ENDED: " + json.dumps({"how": how, "at": "T3", **kw}) + "\n"
        for log, alive, state in (
                (pid, True, "working"), (ready, True, "ready"), (wait, True, "waiting"),
                (ready + "STAGE: Filling the next page\n", True, "working"),
                (ready + "ASK: T2\n", True, "ask"), (ready + "ASK: T2\nBACK\n", True, "ready"),
                (ready + "APPLIED\n" + ended("sent"), False, "sent"), (ready + ended("closed"), False, "ask"),
                (ready + ended("timeout"), False, "ask"), (ready, False, "ask"),       # computer switched off
                (wait + ended("timeout"), False, "failed"), (wait + ended("closed"), False, "failed"),
                (pid, False, "failed"), (pid + ended("error", message="usage limit"), False, "failed"),
                ("QUEUED: T0\n", False, "failed"), (ready + ended("stopped"), False, "stopped"),
                (pid + ended("done"), False, "done"), (wait + ended("done"), False, "done"),  # the job is gone
                (ready + ended("done"), False, "ready")):                    # an email, sent from the mail program
            self.assertEqual(flow.run_state(log, alive)["state"], state, log)
        self.assertEqual(flow.run_state(pid + ended("error", message="usage limit"), False)["message"], "usage limit")
        for log, resume in ((pid, False), (pid + "STAGE: Writing CV and cover letter\n", False), ("RESUME\n", True),
                            (pid + "STAGE: Opening the application form\n", True)):
            self.assertEqual(flow.run_state(log, False)["resume"], resume, log)  # trying again: is the CV there?
        self.assertIn("in line", flow.run_state("QUEUED: T0\n", False)["message"])
        self.assertIn("window", flow.run_state(wait + ended("closed"), False)["message"])

    def test_when_an_application_was_most_likely_sent(self):
        ready = 'PID: 4\nREADY: {"form": true, "at": "T1"}\n'
        end = 'ENDED: {"how": "%s", "at": "T3"}\n'
        self.assertEqual(flow.run_state(ready + "ASK: T2\n" + end % "timeout", False)["sent_at"], "T2")  # form gone
        self.assertEqual(flow.run_state(ready + end % "closed", False)["sent_at"], "T3")  # sent, window closed
        self.assertEqual(flow.run_state(ready + end % "timeout", False)["sent_at"], "T3")  # still open at the end
        self.assertEqual(flow.run_state(ready, False)["sent_at"], "T1")  # computer switched off
        self.assertNotIn("sent_at", flow.run_state(ready, True))  # it still waits: now

    def test_the_question_whether_it_was_sent(self):
        """ASK: the form is gone and nothing says why. BACK: it shows again. A page filled meanwhile answers it too."""
        ready = 'READY: {"filled": [], "left": [], "at": "2026-12-24T17:00:00+00:00"}\n'
        ask = "ASK: 2026-12-24T17:05:00+00:00\n"
        self.assertEqual(flow.last_stage(ready + ask)["ask"], "2026-12-24T17:05:00+00:00")
        self.assertNotIn("ask", flow.last_stage(ready + ask + "BACK\n"))
        self.assertNotIn("ask", flow.last_stage(ready + ask + ready))
        self.assertEqual(flow.last_stage("ASK: x\nENDED: " + json.dumps({"how": "closed", "at": "y"}))["ended"],
                         {"how": "closed", "at": "y"})


def shown(text="", fields=(), url="https://jobs.acme.example/apply/1", buttons=(), frames=()):
    """What flow.look reads from the open page."""
    return {"tab": "T1", "url": url, "frames": list(frames), "text": text, "fields": list(fields),
            "buttons": list(buttons)}


class SentOrNot(unittest.TestCase):
    """Has the application gone out? Sites say so in their own words, in a frame, or not at all, and a form page can
    hold the same words. FormMemory knows the pages of the form and what they said before the user sent it."""
    FORM = [field("First name"), field("Email", kind="email"), field("Why us?", kind="textarea")]

    def memory(self, text="", url="https://jobs.acme.example/apply/1", job=None, form=None):
        m = flow.FormMemory(job)
        m.see(shown(text, self.FORM if form is None else form, url), sure=True)
        return m

    def test_words_of_a_sent_application(self):
        for text in ("Your application was successfully submitted. We'll contact you if there are next steps.",
                     "Success\nWe've received your application!", "Your application has been submitted",
                     "Application sent!", "You have successfully applied for this job.",
                     "Ihre Bewerbung wurde erfolgreich übermittelt.", "Deine Bewerbung ist bei uns eingegangen!",
                     "Wir haben deine Unterlagen erhalten.", "Thank you for applying to Acme",
                     "Thank you\nfor applying", "Thanks for submitting your application",
                     "Vielen Dank für Ihre Bewerbung!", "Thank you so much for your application."):
            self.assertEqual(self.memory().verdict(shown(text)), "sent", text)

    def test_words_that_do_not_say_it_was_sent(self):
        for text in ("Once your application has been submitted, you cannot change it.",
                     "Sobald deine Bewerbung eingegangen ist, melden wir uns.",
                     "Your application could not be sent.", "Every application received is read by a person.",
                     "Do you have applied knowledge of test automation?", "About us. We build payment software."):
            self.assertEqual(self.memory().verdict(shown(text)), "gone", text)

    def test_only_words_that_were_not_there_before_count(self):
        """A job link with "success" in it, a form page or an ad that already thanks you."""
        m = self.memory("Vielen Dank für Ihr Interesse an Acme", "https://acme.example/customer-success-qa/apply")
        self.assertEqual(m.verdict(shown("Vielen Dank für Ihr Interesse an Acme",
                                         url="https://acme.example/customer-success-qa")), "gone")
        ad = {"url": "https://acme.example/jobs/1", "description": "Send your CV. Thank you for your interest!"}
        self.assertEqual(self.memory(job=ad).verdict(shown("QA Engineer. Thank you for your interest!")), "gone")
        self.assertEqual(self.memory(job=ad).verdict(shown("Done", url="https://acme.example/jobs/1/success")), "sent")

    def test_a_form_page_that_thanks_for_the_interest_is_not_sent(self):
        page2 = [field("Notice period"), field("Salary"), field("Email", kind="email", value="a@example.com")]
        self.assertEqual(self.memory().verdict(shown("Thank you for your interest in Acme!", page2)), "next")
        self.assertEqual(self.memory().verdict(shown("Thank you for your interest in Acme!", self.FORM)), "form")

    def test_words_over_a_form_that_still_shows_are_a_question_for_the_user(self):
        self.assertEqual(self.memory().verdict(shown("Your application has been submitted", self.FORM)), "asked")
        for text in ("Thank you for applying! Please confirm your email address to finish.",
                     "Thank you for applying! Enter the security code we sent you."):
            self.assertEqual(self.memory().verdict(shown(text)), "asked", text)

    def test_the_form_locked_while_it_sends_is_not_a_new_page(self):
        """Regression (2026-12-21): the fields are locked while the site sends them, the shorter list looked like the
        next page and HIRETRON began to fill it."""
        form = self.FORM + [field("Phone"), field("CV", kind="file")]
        self.assertEqual(self.memory(form=form).verdict(shown("Sending", [field("Phone")])), "gone")
        self.assertEqual(self.memory(form=form).verdict(shown("Sending", form[:3])), "form")

    def test_the_next_page_of_the_form(self):
        """The user moved on: at least half of the questions are new, one is empty, on the same site."""
        m = self.memory()
        page2 = [field("Notice period"), field("CV", kind="file")]
        self.assertEqual(m.verdict(shown("", page2)), "next")
        self.assertEqual(m.verdict(shown("", page2, url="https://other.example/contact")), "gone")
        self.assertEqual(m.verdict(shown("", [field("Notice period", value="4 weeks")])), "form")  # nothing to fill
        self.assertEqual(m.verdict(shown("", self.FORM[:2] + [field("a"), field("b", value="x")])), "form")
        m.see(shown("", page2), sure=True)
        self.assertEqual(m.verdict(shown("", self.FORM)), "form")            # back on the first page
        self.assertEqual(m.verdict(shown("", [field("Website"), field("Phone")])), "next")

    def test_a_review_page_without_questions_is_still_the_form(self):
        self.assertEqual(self.memory().verdict(shown("Check your answers", buttons=["Back", "Submit application"])),
                         "form")
        self.assertEqual(self.memory().verdict(shown("Danke!", url="https://jobs.acme.example/danke",
                                                     buttons=["Zur Startseite"])), "sent")

    def test_the_address_of_the_frame_with_the_form_counts(self):
        """A form in a frame (Greenhouse on the company's own site): the page around it keeps its address."""
        form = [{**f, "frame_url": "https://boards.example/embed/job_app?token=1"} for f in self.FORM]
        done = ["https://boards.example/embed/job_app/confirmation?token=1"]
        self.assertEqual(self.memory(form=form).verdict(shown("", frames=done)), "sent")
        self.assertEqual(self.memory().verdict(shown("", frames=["https://ads.example/pixel/success"])), "gone")

    def test_before_the_form_is_open(self):
        """Apply was held back, or the site wants a login: HIRETRON waits for the form and never decides by itself
        that the application went out (an account page lists the older ones)."""
        m = flow.FormMemory({"url": "https://jobs.example/1"})
        self.assertEqual(m.verdict(shown("Log in", url="https://jobs.example/login")), "waiting")
        self.assertEqual(m.verdict(shown("My applications. Application submitted")), "asked")
        self.assertEqual(m.verdict(shown("Apply", self.FORM, url="https://ats.example/apply")), "next")
        self.assertEqual(m.verdict(shown("Register", self.FORM[:2], url="https://ats.example/register")), "waiting")

    def test_an_email_is_sent_when_the_mail_page_says_so(self):
        m = flow.FormMemory(mail=True)
        m.see(shown("Inbox. Thank you for applying to Acme"), sure=True)
        self.assertEqual(m.verdict(shown("Inbox. Thank you for applying to Beta")), "waiting")
        self.assertEqual(m.verdict(shown("Nachricht gesendet")), "sent")

    def test_words_shown_for_a_moment_with_the_form_still_count_later(self):
        """The page says thanks while the form fades out: that must not make the words old news."""
        m = self.memory()
        now = shown("Thank you for applying", self.FORM)
        self.assertEqual(m.verdict(now), "form")
        m.see(now)
        self.assertEqual(m.verdict(shown("Thank you for applying")), "sent")
        m.see(now)  # seen twice with the form: part of the page
        self.assertEqual(m.verdict(shown("Thank you for applying")), "gone")


AD = "We test our web shop with Playwright and Python. " * 10
POSTING = json.dumps({"@context": "https://schema.org", "@graph": [
    {"@type": "WebSite", "name": "Jobs"},
    {"@type": "JobPosting", "title": "QA Engineer (m/w/d)", "datePosted": "2026-12-01T09:00:00+01:00",
     "hiringOrganization": {"@type": "Organization", "name": "Acme GmbH"},
     "jobLocation": [{"@type": "Place", "address": {"addressLocality": "Berlin", "addressCountry": "DE"}}],
     "description": "<p>" + AD + "</p>"}]})


class ManualApply(unittest.TestCase):
    """manual.job_from_page: the job fields from a pasted link's page; asks only for what the page lacks."""

    def page(self, text="", ld=(), title="QA Engineer - Acme | Jobs"):
        return {"url": "https://jobs.example/1", "title": title, "text": text, "ld": list(ld)}

    def test_job_posting_data_gives_everything(self):
        info = manual.job_from_page(self.page("Menu Login", ["not json", POSTING]))
        self.assertEqual(info["need"], [])
        self.assertEqual((info["title"], info["company"], info["location"], info["posted"]),
                         ("QA Engineer (m/w/d)", "Acme GmbH", "Berlin, DE", "2026-12-01"))
        self.assertEqual(info["description"], AD.strip())

    def test_page_text_without_job_data_asks_for_title_and_company(self):
        info = manual.job_from_page(self.page(AD))
        self.assertEqual(info["need"], ["title", "company"])
        self.assertEqual(info["description"], AD.strip())
        self.assertEqual(info["title"], "QA Engineer - Acme | Jobs")        # the page title as a suggestion
        self.assertIn("title and company", info["reason"])

    def test_short_or_expired_page_asks_for_the_ad(self):
        short = manual.job_from_page(self.page("Please log in to see this job.", [POSTING.replace(AD, "Short.")]))
        self.assertEqual(short["need"], ["description"])
        self.assertIn("does not show the job ad", short["reason"])
        gone = manual.job_from_page(self.page("This job is no longer available. " + AD))
        self.assertIn("description", gone["need"])
        self.assertIn("no longer available", gone["reason"])

    def test_what_the_user_typed_fills_the_gaps(self):
        info = manual.job_from_page(self.page("Log in"), {"title": "Tester", "company": "Beta", "description": AD})
        self.assertEqual(info["need"], [])
        self.assertEqual((info["title"], info["company"], info["description"]), ("Tester", "Beta", AD.strip()))


class EmailDraft(unittest.TestCase):
    def test_build_eml_has_attachments_and_is_unsent(self):
        d = Path(tempfile.mkdtemp())
        (d / "A_CV.pdf").write_bytes(b"%PDF cv")
        (d / "A_Cover_Letter.pdf").write_bytes(b"%PDF letter")
        raw = flow.build_eml("jobs@acme.de", "Bewerbung als QA Engineer", "Sehr geehrte Damen und Herren, ...",
                             [d / "A_CV.pdf", d / "A_Cover_Letter.pdf"])
        msg = email.message_from_bytes(raw, policy=email.policy.default)
        self.assertEqual((msg["To"], msg["X-Unsent"]), ("jobs@acme.de", "1"))
        self.assertEqual([part.get_filename() for part in msg.iter_attachments()], ["A_CV.pdf", "A_Cover_Letter.pdf"])


# A small stand-in for React-Select as Greenhouse job boards use it: the input's value stays empty, the choice shows
# next to it, the options exist only while the list is open (the city list only after typing), and a hidden required
# input sits next to each dropdown.
REACT_SELECT = r"""<html><body><form>
<label for="fn">First name</label><input id="fn">
<div><label id="q1-label" for="q1">Can you commute to Düsseldorf?*</label><div class="rs" data-id="q1" data-options="Yes|No"></div></div>
<div><label id="q2-label" for="q2">Which language(s) can you write and speak fluently?*</label>
<div class="rs" data-id="q2" data-multi="1" data-options="English|German|French"></div></div>
<div><label id="q3-label" for="q3">How did you hear about us?*</label>
<div class="rs" data-id="q3" data-options="Referral|Job Board - LinkedIn|Other"></div></div>
<div><label id="q4-label" for="q4">Location (City)*</label>
<div class="rs" data-id="q4" data-async="1" data-options="New Berlin, Wisconsin, United States|Berlin, Germany|Hamburg, Germany"></div></div>
<div><label id="q5-label" for="q5">Stay in the know!*</label>
<div class="rs" data-id="q5" data-options="Yes, I would like to stay in touch about future job opportunities.|No, thank you."></div></div>
</form><script>
for (const rs of document.querySelectorAll('.rs')) {
  const id = rs.dataset.id, multi = !!rs.dataset.multi, isAsync = !!rs.dataset.async;
  const all = rs.dataset.options.split('|');
  rs.innerHTML = '<div class="select__control"><div class="select__value-container">'
    + '<div class="select__input-container" data-value=""><input id="' + id + '" role="combobox" type="text"'
    + ' aria-autocomplete="list" aria-expanded="false" aria-haspopup="true" aria-labelledby="' + id + '-label"'
    + ' autocomplete="off"></div></div><div class="select__indicators">v</div></div>'
    + '<input class="requiredInput" tabindex="-1" aria-hidden="true" required value="">';
  const input = rs.querySelector('input[role=combobox]'), box = rs.querySelector('.select__value-container');
  const hidden = rs.querySelector('.requiredInput');
  let chosen = [], menu = null;
  const render = () => {
    box.querySelectorAll('.select__placeholder, .select__single-value, .select__multi-value').forEach(e => e.remove());
    const at = box.querySelector('.select__input-container');
    if (!chosen.length && !input.value) {
      const ph = document.createElement('div');
      ph.className = 'select__placeholder'; ph.id = 'react-select-' + id + '-placeholder'; ph.textContent = 'Select...';
      box.insertBefore(ph, at);
    } else if (multi) {
      for (const c of chosen) {
        const chip = document.createElement('div');
        chip.className = 'select__multi-value';
        chip.innerHTML = '<div class="select__multi-value__label"></div><div role="button" aria-label="Remove"></div>';
        chip.firstChild.textContent = c;
        box.insertBefore(chip, at);
      }
    } else if (chosen.length && !input.value) {
      const v = document.createElement('div');
      v.className = 'select__single-value'; v.textContent = chosen[0];
      box.insertBefore(v, at);
    }
    hidden.value = chosen.join(',');
  };
  const close = () => {
    if (menu) menu.remove();
    menu = null;
    input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-controls');
  };
  const open = () => {
    close();
    const q = input.value.toLowerCase();
    const opts = isAsync && !q ? [] : all.filter(o => o.toLowerCase().includes(q) && !chosen.includes(o));
    menu = document.createElement('div');
    menu.id = 'react-select-' + id + '-listbox'; menu.setAttribute('role', 'listbox');
    if (!opts.length) menu.innerHTML = '<div class="select__menu-notice">' + (q ? 'No options' : 'Start typing') + '</div>';
    for (const o of opts) {
      const d = document.createElement('div');
      d.setAttribute('role', 'option'); d.textContent = o;
      d.addEventListener('mousedown', e => e.preventDefault());
      d.addEventListener('click', () => { chosen = multi ? chosen.concat([o]) : [o]; input.value = ''; close(); render(); });
      menu.appendChild(d);
    }
    rs.appendChild(menu);
    input.setAttribute('aria-expanded', 'true'); input.setAttribute('aria-controls', menu.id);
  };
  rs.querySelector('.select__control').addEventListener('mousedown', () => { if (!menu) open(); });
  input.addEventListener('input', () => {
    render();
    if (!isAsync) return open();
    close();
    const q = input.value;  // a search result that comes late (the text changed since) is dropped
    setTimeout(() => { if (input.value === q && document.activeElement === input) open(); }, 300);
  });
  input.addEventListener('keydown', e => {
    if (e.key === 'Escape') { input.value = ''; close(); render(); }
    if (e.key === 'ArrowDown' && !menu) open();
  });
  input.addEventListener('blur', () => { input.value = ''; close(); render(); });
  render();
}
</script></body></html>"""
COMMUTE, LANGUAGES, HEARD = ("Can you commute to Düsseldorf?*", "Which language(s) can you write and speak fluently?*",
                             "How did you hear about us?*")
CITY, STAY = "Location (City)*", "Stay in the know!*"


class WritingCompile(FakeCompile):  # also writes the PDFs, so the form's file inputs get them
    def __call__(self, tex, out_dir_, name, cmd, signature=None):
        (Path(out_dir_) / f"{name}.pdf").write_bytes(b"%PDF")
        return super().__call__(tex, out_dir_, name, cmd, signature)


@unittest.skipUnless(HAVE_BROWSER, "Edge and Playwright not installed")
class SharedLogins(unittest.TestCase):
    """Log in once in window 1: windows 2 and 3 take its cookies whenever they open a page."""

    def setUp(self):
        import functools
        import http.server
        self.dir = tempfile.mkdtemp()
        seen = self.seen = []  # (path, Cookie header) of every page request

        class Handler(http.server.SimpleHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, self.headers.get("Cookie") or ""))
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html><body><main>Job ad</main></body></html>")

            def log_message(self, *args):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=self.dir))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/"
        cfg = {"applier": {"browser_port": free_ports(2)}}
        self.one = browser.HiretronBrowser(cfg, Path(self.dir), headless=True)
        self.two = browser.HiretronBrowser(cfg, Path(self.dir), headless=True, window=2)

    def tearDown(self):
        self.two.stop()
        self.one.stop()
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def log_in_window_1(self, name, value):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.connect_over_cdp(self.one.endpoint).contexts[0].add_cookies([{
                "name": name, "value": value, "domain": "127.0.0.1", "path": "/", "httpOnly": True,
                "expires": time.time() + 3600}])

    def cookies_sent(self, path):
        return [cookie for p, cookie in self.seen if p == path]

    def test_window_2_opens_its_first_page_already_logged_in(self):
        self.one.open_url(self.url + "start")
        self.log_in_window_1("session", "abc123")

        self.two.open_url(self.url + "job-ad")
        self.assertIn("session=abc123", self.cookies_sent("/job-ad")[0])

        self.log_in_window_1("li_at", "later")  # a login made in window 1 after window 2 opened
        self.two.open_url(self.url + "next-ad")
        self.assertIn("li_at=later", self.cookies_sent("/next-ad")[0])

    def test_window_2_opens_without_window_1(self):
        self.two.open_url(self.url + "job-ad")
        self.assertEqual(self.cookies_sent("/job-ad"), [""])


@unittest.skipUnless(HAVE_BROWSER, "Edge and Playwright not installed")
class BrowserLive(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.port = free_ports()
        self.b = browser.HiretronBrowser({}, Path(self.dir), headless=True, port=self.port)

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

    def test_read_page_returns_job_posting_data(self):
        self.b.open_url(write_pages(self.dir, {
            "job.html": "<html><head><script type='application/ld+json'>" + POSTING + "</script></head>"
                        "<body><main>" + AD + "</main></body></html>"}))
        info = manual.job_from_page(self.b.read_page())
        self.assertEqual((info["title"], info["company"], info["need"]), ("QA Engineer (m/w/d)", "Acme GmbH", []))

    def test_stop_closes_the_browser_it_started(self):
        # Edge's launcher process can exit right after starting the browser; stop must still end the browser,
        # or the next test talks to this one
        self.b.open_url(write_pages(self.dir, {"a.html": "<html><body>x</body></html>"}))
        self.b.stop()
        for _ in range(40):
            if not self.b.is_running():
                break
            time.sleep(0.25)
        self.assertFalse(self.b.is_running())

    def test_stop_leaves_a_window_it_did_not_start(self):
        self.b.open_url(write_pages(self.dir, {"a.html": "<html><body>x</body></html>"}))
        other = browser.HiretronBrowser({}, Path(self.dir), headless=True, port=self.port)
        other.stop()
        time.sleep(1)
        self.assertTrue(self.b.is_running())

    def test_each_job_has_its_own_tabs(self):
        """Several jobs run in one window, one after the other, each in its own tab. The tab the user has in front may
        belong to another job: a run never reads or fills that one."""
        pages = {n: f"<html><head><title>{n}</title></head><body><main>{n}</main></body></html>"
                 for n in ("old", "form", "mail")}
        url = write_pages(self.dir, {n + ".html": html for n, html in pages.items()})
        first = browser.HiretronBrowser({}, Path(self.dir), headless=True, port=self.port)
        self.addCleanup(first.stop)
        first.begin(1, fresh=True)
        first.open_url(url)                                               # job 1 in the first tab
        second = browser.HiretronBrowser({}, Path(self.dir), headless=True, port=self.port)
        second.begin(2, fresh=True)
        second.open_url(url.replace("old.html", "form.html"))             # job 2 in a second one
        self.assertEqual(second.page_info()["title"], "form")
        first.open_url(url.replace("old.html", "mail.html"))              # now in front, not job 2's
        self.assertEqual(second.page_info()["title"], "form")
        again = browser.HiretronBrowser({}, Path(self.dir), headless=True, port=self.port)
        again.begin(2)                                                    # Resume, in a new process
        self.assertEqual(again.page_info()["title"], "form")
        with again.tabs() as tabs:
            self.assertEqual([t.title() for t in tabs], ["form"])
        with second.page() as page:
            page.close()
        with self.assertRaises(browser.BrowserError):                     # its tab is closed: no other job's page
            again.page_info()

    def make_application(self, job_id=7):
        apps = Path(self.dir) / "data" / "applications"
        folder = apps / "2026-12-02_Acme_QA"
        folder.mkdir(parents=True)
        (folder / "cv.pdf").write_bytes(b"%PDF-1.5 test")
        (folder / "content.json").write_text(json.dumps({"content": {"cover_letter": {
            "salutation": "Dear team,", "paragraphs": ["One."], "closing": "Kind regards,"}}}), encoding="utf-8")
        (apps / "index.json").write_text(json.dumps({str(job_id): folder.name}), encoding="utf-8")
        return Path(self.dir) / "data"

    def open_form(self):
        url = write_pages(self.dir, {
            "form.html": """<html><body><form>
<label for="fn">First name*</label><input id="fn" name="first_name">
<input aria-label="Last name" name="ln">
<input placeholder="City" name="c">
<label>Phone <input type="tel" name="phone" value="+1 555 0100"></label>
<label for="src">How did you hear about us?</label>
<select id="src"><option value="">Please select</option><option>Friend</option><option>Job board</option></select>
<label for="cv">Resume</label><input type="file" id="cv">
<label><input type="checkbox" name="privacy"> I accept the privacy policy</label>
<iframe src="inner.html" width="600" height="300"></iframe>
</form></body></html>""",
            "inner.html": """<html><body><label for="em">Email</label><input type="email" id="em">
<label for="why">Why do you want to work with us?</label><textarea id="why"></textarea></body></html>""",
        })
        self.b.open_url(url)

    def fake_claude(self, stdin, **kw):
        questions = json.loads(stdin)["questions"]
        self.asked, self.claude_kw = questions, kw
        return {"content": {"answers": [{"id": q["id"], "answer": "Job board" if q.get("options")
                                         else "Your QA culture fits my work."} for q in questions]},
                "usage": {}, "cost_usd": 0}

    def test_fill_local_form(self):
        data_dir = self.make_application()
        self.open_form()
        report = forms.fill_open_page(self.b, job={"id": 7, "title": "QA", "company": "Acme", "description": "Ad",
                                                   "source": "adzuna"},
                                      cfg={}, profile_dir=profile_dir(), data_dir=data_dir,
                                      claude_run=self.fake_claude)
        self.assertEqual([q["label"] for q in self.asked], ["Why do you want to work with us?"])
        self.assertEqual({k: self.claude_kw[k] for k in ("model", "effort", "timeout")},
                         {"model": "claude-opus-5-6", "effort": "high", "timeout": 1200})
        with self.b.page() as page:
            get = lambda sel: page.evaluate(f"document.querySelector('{sel}').value")
            self.assertEqual((get("#fn"), get("[name=ln]"), get("[name=c]")), ("Alex", "Muster", "Berlin"))
            self.assertEqual(get("[name=phone]"), "+1 555 0100")
            self.assertFalse(page.evaluate("document.querySelector('[name=privacy]').checked"))
            self.assertEqual(page.evaluate("document.querySelector('#cv').files[0].name"), "cv.pdf")
            inner = page.frames[1]
            self.assertEqual(inner.evaluate("document.querySelector('#em').value"), "alex@example.com")
            self.assertEqual(inner.evaluate("document.querySelector('#why').value"), "Your QA culture fits my work.")
        sources = {f["label"]: f["source"] for f in report["filled"]}
        self.assertEqual(sources["Why do you want to work with us?"], "claude")
        self.assertEqual(sources["Resume"], "file")
        self.assertEqual(sources["How did you hear about us?"], "profile")  # the job's source: a job board
        reasons = {x["label"]: x["reason"] for x in report["left"]}
        self.assertEqual(reasons["I accept the privacy policy"], "consent")

    def test_fill_page_without_form(self):
        self.b.open_url(write_pages(self.dir, {"ad.html": "<html><body><p>Just a job ad.</p></body></html>"}))
        report = forms.fill_open_page(self.b, job={"id": 7}, cfg={}, profile_dir=profile_dir(),
                                      data_dir=Path(self.dir) / "data")
        self.assertEqual((report["filled"], report["message"]), ([], "No form fields found on this page"))

    def test_remember_saves_question_answers(self):
        data_dir = self.make_application()
        self.open_form()
        with self.b.page() as page:
            page.frames[1].fill("#why", "I like testing payment flows.")
            page.select_option("#src", label="Friend")
            page.check("[name=privacy]")
        self.assertEqual(forms.remember_open_page(self.b, data_dir=data_dir), 1)  # "how did you hear" is per job
        saved = {e["question"]: e["answer"] for e in answers.load(data_dir / "applier" / "answers.json")}
        self.assertEqual(saved, {"Why do you want to work with us?": "I like testing payment flows."})


    def flow_fixture(self):
        return write_pages(self.dir, {
            "ad.html": "<html><head><title>QA Engineer at Acme</title></head><body><main><h1>QA Engineer</h1>"
                       + "<p>We need Playwright and Python test automation for our payment platform.</p>" * 15
                       + "<a href='form.html'>Apply now</a></main></body></html>",
            "form.html": """<html><body><form id="f" onsubmit="window.__submitted = true; return false;">
<div id="s1"><label for="fn">First name</label><input id="fn"><label for="em">Email</label><input id="em" type="email">
<button type="button" onclick="document.getElementById('s1').style.display='none';
document.getElementById('s2').style.display='block'">Next</button></div>
<div id="s2" style="display:none"><label for="cv">Resume</label><input type="file" id="cv">
<label for="why">Why Acme?</label><textarea id="why"></textarea>
<label><input type="checkbox" id="privacy"> I accept the privacy policy</label>
<button type="submit">Submit application</button></div>
</form></body></html>""",
            "thanks.html": "<html><body><h1>Thank you for applying!</h1></body></html>",
        })

    def test_one_button_flow_fills_every_page_and_never_submits(self):
        url = self.flow_fixture()
        lines, descriptions = [], []
        out_dir = Path(self.dir) / "Applications"
        cfg = {"applier": {"latex_cmd": [sys.executable], "output_dir": str(out_dir)}}
        models = []

        def fake_claude(stdin, **kw):
            request = json.loads(stdin)
            models.append(kw["model"])
            if "questions" in request:
                return {"content": {"answers": [{"id": q["id"], "answer": "Your payment platform."}
                                                for q in request["questions"]]}, "usage": {}, "cost_usd": 0}
            content = claude_content()
            content["application"] = {"method": "form", "email": "", "subject": "", "body": ""}
            return {"content": content, "usage": {}, "cost_usd": 0}

        job = {"id": 7, "title": "QA Engineer", "company": "Acme", "location": "Berlin", "language": "en",
               "description": "short", "url": url, "apply_url": ""}
        report = flow.run_flow(job, cfg=cfg, profile_dir=profile_dir(), data_dir=Path(self.dir) / "data",
                               browser=self.b, claude_run=fake_claude, compile=WritingCompile([2]),
                               out=lines.append, watch_seconds=0, on_description=descriptions.append, model="sonnet")
        self.assertEqual(set(models), {"sonnet"})  # the model picked for the job also answers the form questions
        self.assertGreaterEqual(len(models), 2)
        self.assertIn("Playwright and Python", descriptions[0])
        self.assertEqual([l for l in lines if l.startswith("STAGE: ")],
                         ["STAGE: Reading the job ad", "STAGE: Writing CV and cover letter",
                          "STAGE: Opening the application form", "STAGE: Filling the form",
                          "STAGE: Filling the form (page 2)"])
        self.assertTrue(lines[-1].startswith("READY: "))
        with self.b.page() as page:
            self.assertTrue(page.url.endswith("form.html"))
            self.assertEqual(page.evaluate("document.getElementById('fn').value"), "Alex")
            self.assertEqual(page.evaluate("document.getElementById('em').value"), "alex@example.com")
            self.assertEqual(page.evaluate("document.getElementById('cv').files[0].name"), "Alex_Muster_CV.pdf")
            self.assertEqual(page.evaluate("document.getElementById('why').value"), "Your payment platform.")
            self.assertFalse(page.evaluate("document.getElementById('privacy').checked"))
            self.assertIsNone(page.evaluate("window.__submitted || null"))
        self.assertIn("ready to submit", report["message"])
        folder = out_dir / "Acme" / f"QA Engineer {__import__('datetime').date.today().isoformat()}"
        self.assertIn("Your payment platform.", (folder / "form_answers.txt").read_text(encoding="utf-8"))

    def site(self, pages):
        for name, html in pages.items():
            Path(self.dir, name).write_text(html, encoding="utf-8")
        site = Site(self.dir)
        self.addCleanup(site.close)
        return site

    def resume_on(self, url, job_id=11, watch_seconds=0, out=lambda line: None):
        cfg = {"applier": {"latex_cmd": [sys.executable], "output_dir": str(Path(self.dir) / "Applications"),
                           "agent": False}}
        data = Path(self.dir) / "data"
        job = {"id": job_id, "title": "QA Engineer", "company": "Acme", "location": "Berlin", "language": "en",
               "description": "short", "url": url, "apply_url": ""}
        applier_run.generate(job, cfg=cfg, profile_dir=profile_dir(), data_dir=data, compile=WritingCompile([2]),
                             claude_run=lambda stdin, **kw: {"content": claude_content(), "usage": {}, "cost_usd": 0})
        self.b.open_url(url)
        return flow.resume_flow(job, cfg=cfg, profile_dir=profile_dir(), data_dir=data, browser=self.b,
                                claude_run=lambda stdin, **kw: {"content": {"answers": [
                                    {"id": q["id"], "answer": "Yes."} for q in json.loads(stdin)["questions"]]},
                                    "usage": {}, "cost_usd": 0},
                                out=out, watch_seconds=watch_seconds)

    def test_a_continue_that_sends_the_application_is_blocked(self):
        """Regression (2026-12-20): the last page's button says Continue and sends the application.
        HIRETRON may click Continue, but nothing the click tries to send reaches the site: it stops there and the
        user clicks."""
        site = self.site({"setup.html": """<html><body><form onsubmit="return false;">
<label for="net">Do you have a stable internet connection?</label><input id="net">
<label for="note">Note to the reviewers</label><textarea id="note"></textarea>
<label for="cv">CV</label><input id="cv" type="file">
<button type="button" onclick="fetch('/send', {method: 'POST', body: 'application'})
  .then(() => { document.body.innerHTML = '<h1>Application sent</h1>'; })">Continue</button>
</form></body></html>"""})
        report = self.resume_on(site.url + "setup.html")
        self.assertEqual(site.posts, [])  # nothing was sent
        self.assertTrue(report["filled"])
        self.assertIn("click it yourself", report["message"])
        with self.b.page() as p:
            self.assertEqual(p.evaluate("document.getElementById('note').value"), "Yes.")
            self.assertNotIn("Application sent", p.evaluate("document.body.innerText"))

    def test_next_moves_on_while_its_tracking_is_held_back(self):
        """A Next that only shows the next step moves on (its tracking request is held back), and the next page is
        filled; the final button is never clicked."""
        site = self.site({"steps.html": """<html><body><form onsubmit="window.__submitted = true; return false;">
<div id="s1"><label for="net">Do you have a stable internet connection?</label><input id="net">
<label for="cv">CV</label><input id="cv" type="file">
<button type="button" onclick="fetch('/track', {method: 'POST', body: 'next'}).catch(() => {});
  document.getElementById('s1').style.display = 'none'; document.getElementById('s2').style.display = 'block'">
Next</button></div>
<div id="s2" style="display:none"><label for="note">Note to the reviewers</label><textarea id="note"></textarea>
<button type="submit">Submit application</button></div></form></body></html>"""})
        report = self.resume_on(site.url + "steps.html", job_id=12)
        self.assertEqual(site.posts, [])
        with self.b.page() as p:
            self.assertEqual(p.evaluate("document.getElementById('net').value"), "Yes.")
            self.assertEqual(p.evaluate("document.getElementById('note').value"), "Yes.")
            self.assertIsNone(p.evaluate("window.__submitted || null"))
        self.assertIn("ready to submit", report["message"])

    def test_the_next_page_is_filled_after_the_user_moves_on(self):
        """Where HIRETRON stops (the click would send something), the user clicks Continue; HIRETRON then fills
        the new page and says READY again."""
        site = self.site({"steps.html": """<html><body><form onsubmit="window.__submitted = true; return false;">
<div id="s1"><label for="net">Do you have a stable internet connection?</label><input id="net">
<label for="cv">CV</label><input id="cv" type="file">
<button type="button" id="go" onclick="fetch('/step', {method: 'POST', body: 'page 1'}).then(() => {
  document.getElementById('s1').style.display = 'none'; document.getElementById('s2').style.display = 'block'; })">
Continue</button></div>
<div id="s2" style="display:none"><label for="note">Note to the reviewers</label><textarea id="note"></textarea>
<button type="submit">Submit application</button></div></form></body></html>"""})
        lines = []

        def out(line):
            if line.startswith("READY: ") and not any(l.startswith("READY: ") for l in lines):
                with self.b.page() as p:
                    p.click("#go")  # the user
            lines.append(line)
        self.resume_on(site.url + "steps.html", job_id=13, watch_seconds=6, out=out)
        self.assertEqual(site.posts, ["/step"])  # the user's own click went through, HIRETRON's did not
        self.assertEqual(len([l for l in lines if l.startswith("READY: ")]), 2)
        self.assertIn("STAGE: Filling the next page", lines)
        with self.b.page() as p:
            self.assertEqual(p.evaluate("document.getElementById('note').value"), "Yes.")
            self.assertIsNone(p.evaluate("window.__submitted || null"))

    def test_flow_opens_the_ad_again_when_the_window_was_closed(self):
        url = self.flow_fixture()
        lines = []
        cfg = {"applier": {"latex_cmd": [sys.executable], "output_dir": str(Path(self.dir) / "Applications")}}

        def fake_claude(stdin, **kw):
            request = json.loads(stdin)
            if "questions" in request:
                return {"content": {"answers": [{"id": q["id"], "answer": "Your payment platform."}
                                                for q in request["questions"]]}, "usage": {}, "cost_usd": 0}
            self.b.stop()  # the user closes the HIRETRON window while Claude writes the CV
            for _ in range(40):
                if not self.b.is_running():
                    break
                time.sleep(0.25)
            content = claude_content()
            content["application"] = {"method": "form", "email": "", "subject": "", "body": ""}
            return {"content": content, "usage": {}, "cost_usd": 0}

        job = {"id": 8, "title": "QA Engineer", "company": "Acme", "location": "Berlin", "language": "en",
               "description": "short", "url": url, "apply_url": ""}
        flow.run_flow(job, cfg=cfg, profile_dir=profile_dir(), data_dir=Path(self.dir) / "data", browser=self.b,
                      claude_run=fake_claude, compile=WritingCompile([2]), out=lines.append, watch_seconds=0)
        self.assertIn("STAGE: Filling the form", lines)
        self.assertTrue(lines[-1].startswith("READY: "))
        with self.b.page() as page:
            self.assertTrue(page.url.endswith("form.html"))
            self.assertEqual(page.evaluate("document.getElementById('fn').value"), "Alex")

    def test_resume_fills_what_is_missing_on_the_open_page(self):
        url = self.flow_fixture()
        cfg = {"applier": {"latex_cmd": [sys.executable], "output_dir": str(Path(self.dir) / "Applications")}}
        data = Path(self.dir) / "data"
        job = {"id": 9, "title": "QA Engineer", "company": "Acme", "location": "Berlin", "language": "en",
               "description": "short", "url": url, "apply_url": ""}
        applier_run.generate(job, cfg=cfg, profile_dir=profile_dir(), data_dir=data, compile=WritingCompile([2]),
                             claude_run=lambda stdin, **kw: {"content": claude_content(), "usage": {}, "cost_usd": 0})
        self.b.open_url(url.replace("ad.html", "form.html"))  # a form page the first run did not fill
        with self.b.page() as page:
            page.fill("#fn", "Sam")  # what the user typed stays
        requests, lines = [], []

        def fake_claude(stdin, **kw):  # form questions only: Resume never writes a new CV
            request = json.loads(stdin)
            requests.append(request)
            return {"content": {"answers": [{"id": q["id"], "answer": "Your payment platform."}
                                            for q in request["questions"]]}, "usage": {}, "cost_usd": 0}

        report = flow.resume_flow(job, cfg=cfg, profile_dir=profile_dir(), data_dir=data, browser=self.b,
                                  claude_run=fake_claude, out=lines.append, watch_seconds=0)
        self.assertTrue(all("questions" in r for r in requests))  # no new CV
        self.assertIn("STAGE: Filling the form", lines)
        self.assertTrue(lines[-1].startswith("READY: "))
        self.assertIn("ready to submit", report["message"])
        with self.b.page() as page:
            self.assertEqual(page.evaluate("document.getElementById('fn').value"), "Sam")
            self.assertEqual(page.evaluate("document.getElementById('em').value"), "alex@example.com")
            self.assertEqual(page.evaluate("document.getElementById('cv').files[0].name"), "Alex_Muster_CV.pdf")
            self.assertEqual(page.evaluate("document.getElementById('why').value"), "Your payment platform.")
            self.assertIsNone(page.evaluate("window.__submitted || null"))

    def watch(self, pages, seconds=12, **kw):
        """Open form.html, note it as HIRETRON does when it fills it, then wait for Submit while the page's own go()
        plays what happens then. Returns how it ended and the lines it printed."""
        self.b.open_url(write_pages(self.dir, {"form.html": pages.pop("form.html"), **pages}))
        memory, lines = flow.FormMemory(), []
        with self.b.page() as page:
            memory.see(flow.look(page), sure=True)
            for frame in page.frames:
                frame.evaluate("window.go && setTimeout(go, 300)")
        how = flow.watch_for_thank_you(self.b, seconds=seconds, every=0.3, memory=memory, say=lines.append, **kw)
        return how, [line.split(":")[0] for line in lines]

    FORM = """<label for="fn">First name</label><input id="fn"><label for="em">Email</label>
<input id="em" type="email"><label for="why">Why us?</label><textarea id="why"></textarea>"""

    def test_watch_sees_the_thank_you_page(self):
        how, lines = self.watch({
            "form.html": f"<html><body><form>{self.FORM}</form><script>function go() {{ location = 'done.html' }}"
                         "</script></body></html>",
            "done.html": "<html><body><p>" + "Our products. " * 600 + "</p>"  # far down on a long page
                         "<h1>Your application was successfully submitted.</h1></body></html>"})
        self.assertEqual((how, lines), ("sent", []))

    def test_watch_sees_the_thank_you_inside_a_frame(self):
        """Regression (2026-12-12): the form and its thank-you sit in a frame of the company's page."""
        how, _ = self.watch({
            "form.html": "<html><body><h1>Careers</h1><iframe src='f1.html' width=700 height=500></iframe></body></html>",
            "f1.html": f"<html><body><form>{self.FORM}</form><script>function go() {{ location = 'f2.html' }}"
                       "</script></body></html>",
            "f2.html": "<html><body><h1>Thank you for applying.</h1></body></html>"})
        self.assertEqual(how, "sent")

    def test_watch_asks_when_the_form_is_gone_without_a_word(self):
        how, lines = self.watch({
            "form.html": f"<html><body><div id=a><form>{self.FORM}</form></div><script>function go() {{ "
                         "const a = document.getElementById('a').style; a.display = 'none'; "
                         "setTimeout(() => { a.display = 'block' }, 5000) }</script></body></html>"},
            seconds=10, ask_after=1.5)
        self.assertEqual((how, lines), ("timeout", ["ASK", "BACK"]))  # back on the form: the question goes away

    def test_watch_ends_when_the_tab_with_the_form_is_closed(self):
        """The window stays open with other tabs in it: only the form's tab counts."""
        self.b.open_url(write_pages(self.dir, {"x.html": "<html><body>Another job</body></html>"}))
        mine = browser.HiretronBrowser({}, Path(self.dir), headless=True, port=self.port)
        mine.begin(6, fresh=True)
        mine.open_url(write_pages(self.dir, {"form.html": f"<html><body><form>{self.FORM}</form></body></html>"}))
        memory = flow.FormMemory()
        with mine.page() as page:
            memory.see(flow.look(page), sure=True)
            page.close()
        self.assertEqual(flow.watch_for_thank_you(mine, seconds=20, every=0.2, memory=memory), "closed")
        self.assertTrue(mine.is_running())

    def test_watch_ignores_a_thank_you_in_another_tab(self):
        """The user reads mail, or an earlier application's page, in the HIRETRON window meanwhile."""
        self.b.begin(5, fresh=True)
        self.b.open_url(write_pages(self.dir, {
            "form.html": f"<html><body><form>{self.FORM}</form></body></html>",
            "mail.html": "<html><body><h1>Inbox</h1><p>Thank you for applying to Beta. We received your application."
                         "</p></body></html>"}))
        memory = flow.FormMemory()
        with self.b.page() as page:
            memory.see(flow.look(page), sure=True)
            mail = page.context.new_page()
            mail.goto(page.url.replace("form.html", "mail.html"))
        how = flow.watch_for_thank_you(self.b, seconds=2, every=0.3, memory=memory)
        self.assertEqual(how, "timeout")

    def test_watch_keeps_what_the_user_types(self):
        url = self.flow_fixture()
        self.b.open_url(url.replace("ad.html", "form.html"))
        with self.b.page() as page:  # step 2 of the form, where the question is
            page.evaluate("document.getElementById('s1').style.display='none';"
                          "document.getElementById('s2').style.display='block'")
        tracker = forms.AnswerTracker()
        self.assertEqual(flow.watch_for_thank_you(self.b, seconds=0.5, every=0.2, on_fields=tracker.see), "timeout")
        with self.b.page() as page:
            page.evaluate("document.getElementById('why').value = 'Your payment platform.'")
        flow.watch_for_thank_you(self.b, seconds=0.5, every=0.2, on_fields=tracker.see)
        self.assertIn(("Why Acme?", "Your payment platform.", "textarea"), tracker.answers())


    def board_fixture(self):
        return write_pages(self.dir, {
            "board.html": """<html><body>
<form action="https://board.example/search"><input name="q" placeholder="Was?"><input name="w" placeholder="Wo?"></form>
<label for="al">Jetzt ähnliche Jobs per E-Mail erhalten</label><input id="al" type="email" name="email_alert">
<div id="cookiescript_injected"><label><input type="checkbox" name="cookiescript_category_performance"> PERFORMANCE</label>
<label><input type="checkbox" name="cookiescript_category_targeting"> TARGETING</label></div>
<main><h1>Working Student QA</h1><p>The job.</p><a href="apply.html">Auf diesen Job bewerben</a></main>
<a href="other.html">Weiter</a></body></html>""",
            "apply.html": """<html><body><a href="elsewhere.html">Weiter</a><form>
<label for="fn">Vorname</label><input id="fn"><label for="ln">Nachname</label><input id="ln">
<label for="em">E-Mail</label><input id="em" type="email"><label for="cv">Lebenslauf</label><input id="cv" type="file">
<button type="submit">Bewerbung absenden</button></form></body></html>""",
        })

    def test_go_to_form_clicks_apply_past_search_and_cookie_fields(self):
        self.b.open_url(self.board_fixture())
        self.assertEqual(flow.go_to_form(self.b), (True, ""))
        with self.b.page() as page:
            self.assertTrue(page.url.endswith("apply.html"))

    def test_next_link_outside_the_form_is_not_clicked(self):
        self.b.open_url(self.board_fixture().replace("board.html", "apply.html"))
        report = flow._fill_form(self.b, Path(self.dir), job={"id": 9, "title": "QA"}, cfg={"applier": {"agent": False}},
                                 profile_dir=profile_dir(), data_dir=Path(self.dir) / "data", claude_run=None,
                                 out=lambda line: None)
        with self.b.page() as page:
            self.assertTrue(page.url.endswith("apply.html"))
            self.assertEqual(page.evaluate("document.getElementById('fn').value"), "Alex")
        self.assertIn("Vorname", [f["label"] for f in report["filled"]])


    def test_apply_link_with_a_script_that_blocks_the_click(self):
        url = write_pages(self.dir, {
            "ad.html": """<html><body><main><h1>QA</h1>
<a href="apply.html" onclick="event.preventDefault(); document.getElementById('m').style.display='block';">
Auf diesen Job bewerben</a></main>
<div id="m" style="display:none;position:fixed;inset:0;background:#fff">Enter your email first
<input type="email" name="apply-capture-email"></div></body></html>""",
            "apply.html": """<html><body><form><label for="fn">Vorname</label><input id="fn">
<label for="em">E-Mail</label><input id="em" type="email"></form></body></html>""",
        })
        self.b.open_url(url)
        self.assertEqual(flow.go_to_form(self.b), (True, ""))
        with self.b.page() as page:
            self.assertTrue(page.url.endswith("apply.html"))

    def test_checkbox_group_label_carries_the_question(self):
        self.b.open_url(write_pages(self.dir, {"f.html": """<html><body><form>
<label for="fn">Vorname</label><input id="fn">
<div class="question"><p>Which type of position are you applying for?</p>
<label><input type="checkbox" name="t1"> Compulsory Internship</label>
<label><input type="checkbox" name="t2"> Working Student</label></div></form></body></html>"""}))
        with self.b.page() as page:
            found = [f for f in forms.scan(page) if f["kind"] == "checkbox"]
        self.assertEqual([f["label"] for f in found],
                         ["Which type of position are you applying for?: Compulsory Internship",
                          "Which type of position are you applying for?: Working Student"])
        self.assertEqual([(f["question"], f["option"]) for f in found],
                         [("Which type of position are you applying for?", "Compulsory Internship"),
                          ("Which type of position are you applying for?", "Working Student")])

    def test_a_yes_no_question_built_from_checkboxes_gets_one_tick(self):
        data_dir = self.make_application()
        self.b.open_url(write_pages(self.dir, {"f.html": """<html><body><form>
<label for="fn">First name</label><input id="fn">
<fieldset><legend>Do you have a valid work permit?*</legend>
<label><input type="checkbox" id="y"> Yes</label><label><input type="checkbox" id="n"> No</label></fieldset>
</form></body></html>"""}))
        prof = profile_dir()
        personal = json.loads((prof / "personal_information.json").read_text(encoding="utf-8"))
        (prof / "personal_information.json").write_text(json.dumps({**personal, "sponsorship_needed": False}),
                                                        encoding="utf-8")
        report = forms.fill_open_page(self.b, job={"id": 7}, cfg={}, profile_dir=prof, data_dir=data_dir,
                                      claude_run=self.fake_claude)
        with self.b.page() as page:
            self.assertEqual(page.evaluate("[document.getElementById('y').checked, document.getElementById('n').checked]"),
                             [True, False])
        self.assertIn(("Do you have a valid work permit?*: Yes", "yes"),
                      [(f["label"], f["value"]) for f in report["filled"]])
        self.assertEqual(report["left"], [])


    def test_custom_dropdowns_are_counted(self):
        self.b.open_url(write_pages(self.dir, {"c.html": """<html><body><form>
<label for="fn">First name</label><input id="fn">
<span id="l">How did you hear about us?</span><div role="combobox" aria-labelledby="l" tabindex="0">Select</div>
</form></body></html>"""}))
        report = forms.fill_open_page(self.b, job={"id": 1}, cfg={}, profile_dir=profile_dir(),
                                      data_dir=Path(self.dir) / "data")
        self.assertEqual(report["custom"], 1)

    def pick(self, page, combo, option):
        """What a person does: open the dropdown, click the option."""
        page.click(f"#{combo}")
        page.locator(f"#react-select-{combo}-listbox [role=option]", has_text=option).click()

    def test_input_dropdowns_are_scanned_with_their_question_and_choice(self):
        self.b.open_url(write_pages(self.dir, {"rs.html": REACT_SELECT}))
        with self.b.page() as page:
            fields = {f["label"]: f for f in forms.scan(page)}
            self.assertEqual(sorted(fields), sorted(["First name", COMMUTE, LANGUAGES, HEARD, CITY, STAY]))
            self.assertEqual({fields[l]["kind"] for l in (COMMUTE, LANGUAGES, HEARD, CITY, STAY)}, {"combo"})
            self.assertEqual(fields[COMMUTE]["value"], "")
            self.pick(page, "q1", "No")
            self.pick(page, "q2", "English")
            self.pick(page, "q2", "German")
            values = {f["label"]: f["value"] for f in forms.scan(page)}
        self.assertEqual((values[COMMUTE], values[LANGUAGES], values[HEARD]), ("No", "English, German", ""))

    def test_input_dropdowns_are_filled_by_clicking_their_options(self):
        data_dir = self.make_application()
        self.b.open_url(write_pages(self.dir, {"rs.html": REACT_SELECT}))
        asked = []

        def fake_claude(stdin, **kw):
            questions = json.loads(stdin)["questions"]
            asked.extend(questions)
            given = {COMMUTE: "yes", LANGUAGES: "English; German"}
            return {"content": {"answers": [{"id": q["id"], "answer": given.get(q["label"], "")} for q in questions]},
                    "usage": {}, "cost_usd": 0}

        report = forms.fill_open_page(self.b, job={"id": 7, "title": "QA", "company": "Acme", "description": "Ad",
                                                   "source": "linkedin"},
                                      cfg={}, profile_dir=profile_dir(), data_dir=data_dir, claude_run=fake_claude)
        self.assertEqual({q["label"]: (q["kind"], q["options"]) for q in asked},
                         {COMMUTE: ("combo", ["Yes", "No"]), LANGUAGES: ("combo", ["English", "German", "French"])})
        with self.b.page() as page:
            values = {f["label"]: f["value"] for f in forms.scan(page)}
            self.assertEqual(page.locator("[role=listbox]").count(), 0)  # every list closed again
        self.assertEqual([values[l] for l in (COMMUTE, LANGUAGES, HEARD, CITY, STAY)],
                         ["Yes", "English, German", "Job Board - LinkedIn", "Berlin, Germany", ""])
        filled = {f["label"]: f["value"] for f in report["filled"]}
        self.assertEqual((filled[HEARD], filled[CITY]), ("Job Board - LinkedIn", "Berlin, Germany"))
        self.assertEqual([(x["label"], x["reason"]) for x in report["left"]], [(STAY, "consent")])

    def test_dropdown_without_the_saved_answer_is_left_for_the_claude_agent(self):
        data_dir = self.make_application()
        answers.save(forms.answers_path(data_dir), answers.remember([], COMMUTE, "Maybe", "combo"))
        self.b.open_url(write_pages(self.dir, {"rs.html": REACT_SELECT}))
        report = forms.fill_open_page(self.b, job={"id": 7, "source": "linkedin"}, cfg={}, profile_dir=profile_dir(),
                                      data_dir=data_dir, claude_run=lambda stdin, **kw: {
                                          "content": {"answers": []}, "usage": {}, "cost_usd": 0})
        self.assertIn((COMMUTE, "could not fill"), [(x["label"], x["reason"]) for x in report["left"]])
        with self.b.page() as page:
            self.assertEqual(page.evaluate("document.getElementById('q1').value"), "")  # nothing half typed
            self.assertEqual(page.locator("[role=listbox]").count(), 0)

    def test_tracker_ignores_what_hiretron_fills_on_a_new_page(self):
        tracker = forms.AnswerTracker()
        tracker.see([field("Why Acme?", kind="textarea")])                     # the user moved on: empty
        filled = [field("Why Acme?", kind="textarea", value="Your payment platform.")]
        tracker.restart(filled)                                                  # HIRETRON filled it
        tracker.see(filled)
        self.assertEqual(tracker.answers(), [])
        tracker.see([field("Why Acme?", kind="textarea", value="I use your app.")])  # the user changes it
        self.assertEqual(tracker.answers(), [("Why Acme?", "I use your app.", "textarea")])

    def test_watch_keeps_the_dropdown_answers_the_user_picks(self):
        self.b.open_url(write_pages(self.dir, {"rs.html": REACT_SELECT}))
        tracker = forms.AnswerTracker()
        flow.watch_for_thank_you(self.b, seconds=0.5, every=0.2, on_fields=tracker.see)
        with self.b.page() as page:
            self.pick(page, "q1", "No")
            self.pick(page, "q5", "Yes, I would like")
        flow.watch_for_thank_you(self.b, seconds=0.5, every=0.2, on_fields=tracker.see)
        self.assertEqual(tracker.answers(), [(COMMUTE, "No", "combo")])  # never the stay-in-touch consent



if __name__ == "__main__":
    unittest.main()
