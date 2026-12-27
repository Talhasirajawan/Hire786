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
from unittest.mock import patch

import yaml

import sys

from jobhunter.applier import bank, build, claude, latex, profile, run, style, validate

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
    "residence_permit": "Residence permit with work allowed", "relocation": "Would move anywhere in Germany",
    "citizenship": "CITIZEN-NEVER", "citizenship_de": "CITIZEN-NEVER", "citizenship_country": "COUNTRY-NEVER",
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
        self.assertIn("Professional Experience", en)
        self.assertIn("Berufserfahrung", de)
        for tex in (en, de):
            self.assertIn("QA Engineer", tex)
            self.assertIn("Acme GmbH", tex)
            self.assertIn("01.2023 – 12.2025", tex)
        self.assertIn(r"\usepackage[ngerman]{babel}", de)
        self.assertIn("Berlin, 02.12.2026", en)

    def test_cv_text_has_whole_words_for_ats(self):
        for lang in ("en", "de"):
            self.assertIn(r"\hyphenpenalty=10000", latex.render_cv(sample_facts(), sample_content(lang), lang, TODAY,
                                                                   None))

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

    def test_education_details_printed_under_institution(self):
        f = sample_facts()
        f["education"][0]["details"] = ["Master's thesis: Testing LLM Memory", "Compared 5 methods & tools"]
        tex = latex.render_cv(f, sample_content(), "en", TODAY, None)
        institution = tex.index("TU Example")
        self.assertLess(institution, tex.index(r"\item Master's thesis: Testing LLM Memory"))
        self.assertIn(r"\item Compared 5 methods \& tools", tex)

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
    def test_long_jobs_continue_on_the_next_page(self):
        bullet = ("Automated regression checks for the checkout and payment flows with Playwright and Pytest, so "
                  "every release candidate was verified in staging before rollout.")
        facts = sample_facts()
        facts["work"] = [dict(facts["work"][i % 2], id=f"w{i}") for i in range(3)]
        content = sample_content()
        content["work"] = [{"id": f"w{i}", "bullets": [{"text": bullet, "rank": r + 1} for r in range(10)]}
                           for i in range(3)]
        d = tempfile.mkdtemp()
        try:
            result = build.build_documents(facts, content, {"company": "Acme"}, "en", Path(d),
                                           [TECTONIC, "-X", "compile", "--keep-logs"], TODAY, None)
        finally:
            shutil.rmtree(d, ignore_errors=True)
        self.assertEqual(result["cv_pages"], 2)
        self.assertEqual(result["dropped"], [])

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



FAKE_COMPILER = r"""
import sys, pathlib
name = pathlib.Path(sys.argv[-1]).stem
text = pathlib.Path(sys.argv[-1]).read_text(encoding="utf-8")
if "BROKEN" in text:
    pathlib.Path(name + ".log").write_text("! Undefined control sequence.\nl.5 \BROKEN", encoding="utf-8")
    sys.exit(1)
pathlib.Path(name + ".pdf").write_bytes(b"%PDF-1.5 fake")
pages = 1 if name.startswith("cover") else 2
pathlib.Path(name + ".log").write_text("Output written on %s.xdv (%d pages, 100 bytes)." % (name, pages), encoding="utf-8")
"""


def ranked_content(ranks_by_entry):
    content = sample_content()
    content["work"] = [{"id": wid, "bullets": [{"text": f"{wid} bullet rank {r}", "rank": r} for r in ranks]}
                       for wid, ranks in ranks_by_entry.items()]
    return content


class FakeCompile:
    """Stands in for build.compile_tex: scripted page counts for the CV, 1 page for the letter."""
    def __init__(self, cv_pages, letter_pages=1):
        self.cv_pages, self.letter_pages, self.cv_texts = list(cv_pages), letter_pages, []

    def __call__(self, tex, out_dir, name, cmd, signature=None):
        if name == "cv":
            self.cv_texts.append(tex)
            pages = self.cv_pages.pop(0) if len(self.cv_pages) > 1 else self.cv_pages[0]
        else:
            pages = self.letter_pages
        return build.BuildResult(Path(out_dir) / f"{name}.pdf", pages)


class Build(unittest.TestCase):
    def run_build(self, content, fake):
        return build.build_documents(sample_facts(), content, {"company": "Acme"}, "en", Path(tempfile.mkdtemp()),
                                     ["tectonic"], TODAY, None, compile=fake)

    def test_trims_lowest_ranked_until_two_pages(self):
        fake = FakeCompile([3, 3, 2])
        result = self.run_build(ranked_content({"w0": [1, 2, 5], "w1": [1, 2, 3, 4]}), fake)
        self.assertEqual(result["dropped"], ["w1 bullet rank 4", "w0 bullet rank 5"])
        self.assertEqual((result["cv_pages"], result["letter_pages"]), (2, 1))
        self.assertNotIn("w0 bullet rank 5", fake.cv_texts[-1])

    def test_never_below_two_bullets_per_entry(self):
        with self.assertRaises(build.BuildError) as err:
            self.run_build(ranked_content({"w0": [1, 2], "w1": [1, 2, 9]}), FakeCompile([3]))
        self.assertIn("2 pages", str(err.exception))

    def test_projects_shrink_before_a_job_goes_below_three(self):
        content = ranked_content({"w0": [1, 2, 3], "w1": [4, 5, 6]})
        content["projects"] = [{"id": "p0", "bullets": [{"text": "p0 bullet rank 7", "rank": 7},
                                                        {"text": "p0 bullet rank 8", "rank": 8}]}]
        result = self.run_build(content, FakeCompile([3, 3, 2]))
        self.assertEqual(result["dropped"], ["p0 bullet rank 8", "w1 bullet rank 6"])

    def test_gives_up_after_ten_rounds(self):
        fake = FakeCompile([3])
        with self.assertRaises(build.BuildError):
            self.run_build(ranked_content({"w0": list(range(1, 10)), "w1": list(range(1, 10))}), fake)
        self.assertEqual(len(fake.cv_texts), 11)

    def test_letter_over_one_page_fails(self):
        with self.assertRaises(build.BuildError) as err:
            self.run_build(sample_content(), FakeCompile([2], letter_pages=2))
        self.assertIn("cover letter", str(err.exception).lower())

    def test_missing_compiler_message(self):
        with self.assertRaises(build.BuildError) as err:
            build.latex_cmd({"applier": {"latex_cmd": ["C:/nope/tectonic.exe", "-X", "compile"]}})
        self.assertIn("not found", str(err.exception))

    def test_compile_tex_runs_command_and_reads_pages(self):
        d = Path(tempfile.mkdtemp())
        script = d / "fakelatex.py"
        script.write_text(FAKE_COMPILER, encoding="utf-8")
        out = d / "out"
        result = build.compile_tex("hello", out, "cv", [sys.executable, str(script)])
        self.assertEqual((result.pages, result.pdf.name), (2, "cv.pdf"))
        self.assertFalse((out / "cv.tex").exists())
        with self.assertRaises(build.BuildError) as err:
            build.compile_tex("BROKEN", out, "letter", [sys.executable, str(script)])
        self.assertIn("Undefined control sequence", str(err.exception))



class Bank(unittest.TestCase):
    def test_load_missing_file_is_empty(self):
        self.assertEqual(bank.load(Path(tempfile.mkdtemp()) / "none.json"), [])

    def test_add_dedupes(self):
        entries = bank.add([], entry_id="w0", base=0, lang="en", text="Wrote tests.", keywords={"playwright"})
        entries = bank.add(entries, entry_id="w0", base=0, lang="en", text="Wrote tests.", keywords={"pytest"})
        self.assertEqual(len(entries), 1)
        entries = bank.add(entries, entry_id="w0", base=0, lang="de", text="Schrieb Tests.", keywords=set())
        self.assertEqual(len(entries), 2)
        path = Path(tempfile.mkdtemp()) / "sub" / "bank.json"
        bank.save(path, entries)
        self.assertEqual(bank.load(path), entries)

    def test_keywords(self):
        self.assertEqual(bank.keywords("We test the Playwright and Cypress suites with Python"),
                         {"playwright", "cypress", "suites", "python"})

    def test_select_ranks_by_overlap_and_limits(self):
        entries = []
        for i, kws in enumerate(({"java"}, {"playwright", "python"}, {"playwright"})):
            entries = bank.add(entries, entry_id=f"w{i}", base=0, lang="en", text=f"line {i}", keywords=kws)
        chosen = bank.select(entries, "Playwright and Python test automation", limit=2)
        self.assertEqual([e["text"] for e in chosen], ["line 1", "line 2"])



def claude_content(lang="en", work=None, skills=None):
    """Claude's raw output shape (before validation)."""
    c = sample_content(lang)
    c["work"] = work if work is not None else [
        {"id": "w0", "bullets": [{"text": "Wrote 200 Playwright tests for checkout.", "base": 0, "rank": 1},
                                 {"text": "Set up CI runs in GitHub Actions for every pull request.", "base": 1,
                                  "rank": 2},
                                 {"text": "Mentored two juniors on API testing.", "base": None, "rank": 3}]},
        {"id": "w1", "bullets": [{"text": "Ran manual regression checks.", "base": 0, "rank": 1}]},
    ]
    c["projects"] = [{"id": "p0", "bullets": [{"text": "Built a shared Playwright library.", "base": 0, "rank": 1}]}]
    if skills is not None:
        c["skills"] = skills
    return c


class Validate(unittest.TestCase):
    def check(self, content, lang="en", bank_entries=()):
        return validate.check(content, sample_facts(), list(bank_entries), lang)

    def test_statuses(self):
        out = self.check(claude_content())
        b = out["work"][0]["bullets"]
        self.assertEqual([x["status"] for x in b], ["unchanged", "edited", "new"])
        self.assertEqual(b[1]["original"], "Set up CI runs in GitHub Actions.")
        self.assertEqual([x["key"] for x in b], ["w0.0", "w0.1", "w0.2"])
        self.assertIsNone(b[0]["decision"])
        de = claude_content("de", work=[{"id": "w0", "bullets": [
            {"text": "Schrieb 200 Playwright-Tests für den Checkout.", "base": 0, "rank": 1}]}])
        self.assertEqual(self.check(de, "de")["work"][0]["bullets"][0]["status"], "translated")

    def test_number_not_in_profile_flagged(self):
        work = [{"id": "w0", "bullets": [{"text": "Wrote 300 Playwright tests for checkout.", "base": 0, "rank": 1},
                                         {"text": "Wrote 200 Playwright UI tests for checkout.", "base": 0,
                                          "rank": 2}]}]
        b = self.check(claude_content(work=work))["work"][0]["bullets"]
        self.assertTrue(any('"300"' in f for f in b[0]["flags"]))
        self.assertFalse(any("number" in f for f in b[1]["flags"]))
        self.assertEqual(validate.numbers("Cut 4 days to 3,5 h for 100+ tests (95%)"), {"4", "3,5", "100+", "95%"})

    def test_unknown_skill_removed_with_note(self):
        out = self.check(claude_content(skills=[{"domain": "Test Automation", "items": ["Playwright", "Kubernetes"]}]))
        self.assertEqual(out["skills"], [{"domain": "Test Automation", "items": ["Playwright"]}])
        self.assertTrue(any("Kubernetes" in n for n in out["notes"]))

    def test_unknown_id_rejected(self):
        with self.assertRaises(validate.ValidationError):
            self.check(claude_content(work=[{"id": "w9", "bullets": []}]))

    def test_empty_entry_falls_back_to_profile(self):
        work = claude_content()["work"]
        work[1]["bullets"] = []
        b = self.check(claude_content(work=work))["work"][1]["bullets"]
        self.assertEqual([x["text"] for x in b], ["Ran manual regression checks.", "Filed bugs in Jira."])
        self.assertEqual({x["status"] for x in b}, {"unchanged"})

    def test_bank_line_counts_as_unchanged_only_same_lang(self):
        entries = bank.add([], entry_id="w0", base=None, lang="en", text="Mentored two juniors on API testing.",
                           keywords=set())
        self.assertEqual(self.check(claude_content(), "en", entries)["work"][0]["bullets"][2]["status"], "unchanged")
        de = claude_content("de")
        self.assertEqual(self.check(de, "de", entries)["work"][0]["bullets"][2]["status"], "new")

    def test_style_hits_become_flags(self):
        work = [{"id": "w0", "bullets": [{"text": "Spearheaded a seamless rollout.", "base": None, "rank": 1}]}]
        out = self.check(claude_content(work=work))
        self.assertIn("sounds generated: 'spearheaded'", out["work"][0]["bullets"][0]["flags"])
        content = claude_content()
        content["profile"] = "A passionate tester with 9 years."
        out = self.check(content)
        self.assertTrue(any("passionate" in f for f in out["profile_flags"]))
        self.assertTrue(any('"9"' in f for f in out["profile_flags"]))
        self.assertEqual(len(out["cover_letter"]["paragraph_flags"]), 2)



class FakeRunner:
    """Stands in for subprocess.run: records the call, returns a scripted result or raises."""
    def __init__(self, stdout="", returncode=0, stderr="", raises=None):
        self.stdout, self.returncode, self.stderr, self.raises, self.calls = stdout, returncode, stderr, raises, []

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        if self.raises:
            raise self.raises
        return subprocess.CompletedProcess(cmd, self.returncode, self.stdout, self.stderr)



class AutoResolve(unittest.TestCase):
    def test_numbers_not_in_profile_are_fixed_without_review(self):
        work = [{"id": "w0", "bullets": [
            {"text": "Wrote 300 Playwright tests for checkout.", "base": 0, "rank": 1},
            {"text": "Set up CI runs in GitHub Actions for every pull request.", "base": 1, "rank": 2},
            {"text": "Cut flaky runs by 75% with retries.", "base": None, "rank": 3}]}]
        content = claude_content(work=work)
        content["profile"] = "QA engineer with 9 years of tests."
        checked = validate.check(content, sample_facts(), [], "en")
        fixed = validate.auto_resolve(checked, sample_facts())
        texts = [b["text"] for b in fixed["work"][0]["bullets"]]
        self.assertEqual(texts, ["Wrote 200 Playwright tests for checkout.",
                                 "Set up CI runs in GitHub Actions for every pull request."])
        self.assertEqual(fixed["profile"], "QA engineer with 3 years of tests.")
        self.assertEqual(fixed["profile_flags"], [])
        self.assertEqual(len([n for n in fixed["notes"] if "number" in n]), 3)
        self.assertFalse(any('number "' in f for b in fixed["work"][0]["bullets"] for f in b["flags"]))


class NewLines(unittest.TestCase):
    def content(self):
        work = [{"id": "w0", "bullets": [
            {"text": "Wrote 300 Playwright tests for checkout.", "base": 0, "rank": 1},
            {"text": "Cut flaky runs by 75% with retries.", "base": None, "rank": 2}]}]
        return claude_content(work=work, skills=[{"domain": "Test Automation", "items": ["Playwright", "Cypress"]}])

    def test_new_lines_and_added_skills_kept_when_allowed(self):
        checked = validate.check(self.content(), sample_facts(), [], "en", new_lines=True)
        fixed = validate.auto_resolve(checked, sample_facts(), new_lines=True)
        bullets = fixed["work"][0]["bullets"]
        # an edited line still keeps the applicant's own numbers; a new line keeps its own
        self.assertEqual([b["text"] for b in bullets],
                         ["Wrote 200 Playwright tests for checkout.", "Cut flaky runs by 75% with retries."])
        self.assertEqual(bullets[1]["status"], "new")
        self.assertEqual(fixed["skills"], [{"domain": "Test Automation", "items": ["Playwright", "Cypress"]}])
        self.assertEqual(fixed["added_skills"], ["Cypress"])

    def test_profile_may_use_numbers_from_new_lines(self):
        content = self.content()
        content["profile"] = "QA engineer who cut flaky runs by 75%."
        fixed = validate.auto_resolve(validate.check(content, sample_facts(), [], "en", new_lines=True),
                                      sample_facts(), new_lines=True)
        self.assertEqual(fixed["profile"], "QA engineer who cut flaky runs by 75%.")
        content["profile"] = "QA engineer with 9 years of tests."
        fixed = validate.auto_resolve(validate.check(content, sample_facts(), [], "en", new_lines=True),
                                      sample_facts(), new_lines=True)
        self.assertEqual(fixed["profile"], "QA engineer with 3 years of tests.")

    def test_strict_by_default(self):
        checked = validate.check(self.content(), sample_facts(), [], "en")
        fixed = validate.auto_resolve(checked, sample_facts())
        self.assertEqual([b["text"] for b in fixed["work"][0]["bullets"]], ["Wrote 200 Playwright tests for checkout."])
        self.assertEqual(fixed["skills"], [{"domain": "Test Automation", "items": ["Playwright"]}])
        self.assertEqual(fixed["added_skills"], [])

    def test_request_says_whether_new_lines_are_allowed(self):
        job = {"title": "QA", "description": "x"}
        self.assertFalse(json.loads(claude.request_text(sample_facts(), job, "en", []))["new_lines"])
        self.assertTrue(json.loads(claude.request_text(sample_facts(), job, "en", [], new_lines=True))["new_lines"])

    def test_prompt_has_new_lines_and_ats_rules(self):
        text = claude.system_prompt()
        self.assertIn("## New lines", text)
        self.assertIn("## ATS and recruiters", text)

    def test_prompt_never_turns_training_into_certification(self):
        truth = claude.system_prompt().split("## Truth")[1].split("## New lines")[0]
        self.assertIn("trained", truth)
        self.assertIn("never call it certified", truth)


class Claude(unittest.TestCase):
    def test_agent_never_moves_a_form_on(self):
        """The browser agent fills the open page only: Next / Continue / Weiter can send the application on the last
        page (TalentGlade, 2026-12-20); HIRETRON's script moves the form on, with everything the click would send
        held back."""
        rules = claude.AGENT_RULES
        self.assertNotIn("to move on", rules)
        never = rules[rules.index("NEVER click"):]
        for word in ("Next", "Continue", "Weiter", "Review", "Submit", "Absenden"):
            self.assertIn(word, never[:400], word)

    def run_claude(self, runner):
        return claude.run("{}", model="sonnet", effort="medium", timeout=5, workdir=Path(tempfile.mkdtemp()),
                          runner=runner)

    def test_command_flags(self):
        d = Path(tempfile.mkdtemp())
        (d / "schema.json").write_text(json.dumps(claude.OUTPUT_SCHEMA), encoding="utf-8")
        cmd = claude.command("sonnet", "medium", d / "schema.json", d / "system.md")
        self.assertEqual(cmd[:2], ["claude", "-p"])
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertEqual(cmd[cmd.index("--setting-sources") + 1], "")
        self.assertEqual(cmd[cmd.index("--model") + 1], "sonnet")
        self.assertEqual(cmd[cmd.index("--system-prompt-file") + 1], str(d / "system.md"))
        self.assertEqual(json.loads(cmd[cmd.index("--json-schema") + 1]), claude.OUTPUT_SCHEMA)
        for flag in ("--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"):
            self.assertIn(flag, cmd)
        self.assertNotIn("--bare", cmd)

    def test_env_scrubbed(self):
        names = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
        old = {n: os.environ.get(n) for n in names}
        os.environ.update({n: "set" for n in names})
        try:
            runner = FakeRunner(stdout=json.dumps({"is_error": False, "structured_output": {"a": 1}}))
            self.run_claude(runner)
        finally:
            for n, v in old.items():
                if v is None:
                    os.environ.pop(n, None)
                else:
                    os.environ[n] = v
        env = runner.calls[0][1]["env"]
        self.assertFalse(set(names) & set(env))
        self.assertEqual(runner.calls[0][1]["input"], "{}")
        self.assertEqual(list(Path(runner.calls[0][1]["cwd"]).iterdir()), [])

    def test_sensitive_fields_not_in_request(self):
        text = claude.request_text(sample_facts(), {"title": "QA", "company": "Zeta", "location": "Berlin",
                                                    "description": "x" * 20000}, "en", [])
        for value in ("NEVER", "alex@example.com", "+49 100 0000", "linkedin.com",
                      "Residence permit", "move anywhere"):  # the last two answer forms, they are not for the CV
            self.assertNotIn(value, text)
        request = json.loads(text)
        self.assertEqual(len(request["job"]["description"]), 12000)
        self.assertEqual(request["language"], "en")

    def test_usage_limit_message_surfaces(self):
        runner = FakeRunner(returncode=1, stdout=json.dumps({"is_error": True,
                                                             "result": "Claude usage limit reached, resets 5pm"}))
        with self.assertRaises(claude.ClaudeError) as err:
            self.run_claude(runner)
        self.assertIn("usage limit reached", str(err.exception))

    def test_timeout_and_missing_cli(self):
        with self.assertRaises(claude.ClaudeError) as err:
            self.run_claude(FakeRunner(raises=subprocess.TimeoutExpired("claude", 5)))
        self.assertIn("longer than 5 s", str(err.exception))
        with self.assertRaises(claude.ClaudeError) as err:
            self.run_claude(FakeRunner(raises=FileNotFoundError()))
        self.assertIn("not found", str(err.exception))
        with self.assertRaises(claude.ClaudeError) as err:
            self.run_claude(FakeRunner(stdout="not json", stderr="boom"))
        self.assertIn("boom", str(err.exception))
        with self.assertRaises(claude.ClaudeError) as err:
            self.run_claude(FakeRunner(stdout=json.dumps({"is_error": False, "result": "text only"})))
        self.assertIn("no structured output", str(err.exception))

    def test_room_for_a_long_answer(self):
        """Claude Code gives a model it does not know yet 32,000 output tokens; thinking counts too."""
        ok = json.dumps({"is_error": False, "structured_output": {"a": 1}})
        with patch.dict(os.environ):
            os.environ.pop("CLAUDE_CODE_MAX_OUTPUT_TOKENS", None)
            runner = FakeRunner(stdout=ok)
            self.run_claude(runner)
            self.assertEqual(runner.calls[0][1]["env"]["CLAUDE_CODE_MAX_OUTPUT_TOKENS"], "64000")
            os.environ["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = "50000"  # the user's own setting wins
            runner = FakeRunner(stdout=ok)
            self.run_claude(runner)
            self.assertEqual(runner.calls[0][1]["env"]["CLAUDE_CODE_MAX_OUTPUT_TOKENS"], "50000")

    def test_structured_output_returned(self):
        out = self.run_claude(FakeRunner(stdout=json.dumps({
            "is_error": False, "structured_output": {"headline": "QA"}, "usage": {"output_tokens": 9},
            "total_cost_usd": 0.02})))
        self.assertEqual(out, {"content": {"headline": "QA"}, "usage": {"output_tokens": 9}, "cost_usd": 0.02})

    def test_answers_call_uses_own_schema(self):
        runner = FakeRunner(stdout=json.dumps({"is_error": False, "structured_output": {"answers": []}}))
        workdir = Path(tempfile.mkdtemp())
        claude.run("{}", model="sonnet", effort="low", timeout=5, workdir=workdir, runner=runner,
                   system=claude.answers_system_prompt(), schema=claude.ANSWERS_SCHEMA)
        cmd = runner.calls[0][0]
        self.assertEqual(json.loads(cmd[cmd.index("--json-schema") + 1]), claude.ANSWERS_SCHEMA)
        self.assertIn("120 words", (workdir / "system_prompt.md").read_text(encoding="utf-8"))
        rules = (workdir / "system_prompt.md").read_text(encoding="utf-8")
        self.assertIn("follows clearly from the facts", rules)
        self.assertIn('"Question: option"', rules)
        request = json.loads(claude.answers_request(sample_facts(), {"title": "QA", "company": "Zeta",
                                                                     "description": "x" * 9000},
                                                    [{"id": "0:4", "label": "Why us?"}]))
        self.assertEqual(request["questions"], [{"id": "0:4", "label": "Why us?", "kind": "text", "options": []}])
        self.assertNotIn("alex@example.com", json.dumps(request))
        self.assertNotIn("NEVER", json.dumps(request))
        self.assertEqual((request["facts"]["residence_permit"], request["facts"]["relocation"]),
                         ("Residence permit with work allowed", "Would move anywhere in Germany"))
        self.assertIn("`relocation`", rules)  # what the facts say about moving is an answer

    def test_agent_command_gets_the_browser_tool(self):
        d = Path(tempfile.mkdtemp())
        (d / "schema.json").write_text(json.dumps(claude.AGENT_SCHEMA), encoding="utf-8")
        cmd = claude.command("sonnet", "low", d / "schema.json", d / "system.md", mcp_config=d / "mcp.json",
                             allowed_tools=["mcp__playwright"])
        self.assertEqual(cmd[cmd.index("--mcp-config") + 1], str(d / "mcp.json"))
        self.assertEqual(cmd[cmd.index("--allowedTools") + 1], "mcp__playwright")
        self.assertIn("--strict-mcp-config", cmd)
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")  # still no Bash, files or web tools
        plain = claude.command("sonnet", "low", d / "schema.json", d / "system.md")
        self.assertNotIn("--mcp-config", plain)
        self.assertNotIn("--allowedTools", plain)

    def test_run_in_a_given_folder(self):
        runner = FakeRunner(stdout=json.dumps({"is_error": False, "structured_output": {"a": 1}}))
        folder = Path(tempfile.mkdtemp())
        claude.run("{}", model="sonnet", effort="low", timeout=5, workdir=Path(tempfile.mkdtemp()), runner=runner,
                   cwd=folder)
        self.assertEqual(Path(runner.calls[0][1]["cwd"]), folder)

    def test_system_prompt_has_rules_and_humanizer(self):
        text = claude.system_prompt()
        self.assertIn("Never invent employers", text)
        self.assertIn('no pronouns ("er", "sie", "ich")', text)
        self.assertIn("without gender tags", text)
        self.assertIn(style.humanizer_text(), text)
        self.assertIn("MIT", text)



JOB = {"id": 7, "title": "QA Automation Engineer", "company": "Zeta & Co", "location": "Berlin", "language": "en",
       "description": "We need Playwright and Python test automation.", "url": "https://example.com/job/7"}


class FakeClaude:
    def __init__(self, content=None, error=None):
        self.content, self.error, self.requests = content, error, []

    def __call__(self, stdin, **kw):
        self.requests.append(json.loads(stdin))
        if self.error:
            raise self.error
        return {"content": self.content or claude_content(), "usage": {"output_tokens": 900}, "cost_usd": 0.05}


class Orchestrator(unittest.TestCase):
    def setUp(self):
        self.data = Path(tempfile.mkdtemp())
        self.profiles = profile_dir()
        self.out = Path(tempfile.mkdtemp())
        self.cfg = {"applier": {"latex_cmd": [sys.executable], "output_dir": str(self.out)}}

    def generate(self, job=JOB, fake=None, compile=None, **kw):
        return run.generate(job, cfg=self.cfg, profile_dir=self.profiles, data_dir=self.data,
                            claude_run=fake or FakeClaude(), compile=compile or FakeCompile([2]), today=TODAY, **kw)

    def test_applying_uses_opus_5_6_at_high_effort(self):
        """The full model name: the short name "opus" is whatever Opus the installed Claude Code knows (2.1.332:
        Opus 5.5)."""
        shipped = yaml.safe_load((Path(__file__).resolve().parents[1] / "config.yaml").read_text(encoding="utf-8"))
        for cfg in ({}, shipped):
            s = run.settings(cfg)
            self.assertEqual((s["model"], s["effort"]), ("claude-opus-5-6", "high"))
            self.assertGreaterEqual(int(s["timeout_seconds"]), 1200)  # high effort thinks long

    def test_parallel_runs_keep_every_index_entry(self):
        """Up to three applications run at once (one per HIRETRON window): each adds its folder to index.json, and
        no run loses another's entry or reads a half-written file."""
        import threading
        errors = []

        def add(start):
            try:
                for i in range(start, start + 15):
                    run.add_to_index(self.data, i, f"/apps/{i}")
                    run.index(self.data)
            except Exception as e:  # noqa: BLE001 - the test reports it
                errors.append(e)
        threads = [threading.Thread(target=add, args=(n * 100,)) for n in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(run.index(self.data)), 45)
        self.assertEqual(run.index(self.data)["101"], "/apps/101")

    def test_generate_writes_folder_and_index(self):
        folder = self.generate()
        self.assertEqual(folder, self.out / "Zeta & Co" / "QA Automation Engineer 2026-12-02")
        self.assertEqual(run.index(self.data), {"7": str(folder)})
        saved = run.load(7, self.data)
        self.assertEqual(saved["model"], "claude-opus-5-6")
        self.assertEqual(saved["labels"], {"w0": "Acme GmbH · QA Engineer", "w1": "Beta Inc. · Junior Tester",
                                           "p0": "Test Library"})
        self.assertEqual(saved["content"]["work"][0]["bullets"][2]["status"], "new")
        self.assertEqual((folder / "job_ad.txt").read_text(encoding="utf-8"), JOB["description"])
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["content.json", "job_ad.txt", "new_lines.txt"])

    def test_new_lines_listed_for_the_applicant(self):
        self.cfg["applier"]["new_lines"] = True
        fake = FakeClaude(content=claude_content(skills=[{"domain": "Test Automation",
                                                          "items": ["Playwright", "Cypress"]}]))
        folder = self.generate(fake=fake)
        self.assertTrue(fake.requests[0]["new_lines"])
        text = (folder / "new_lines.txt").read_text(encoding="utf-8")
        self.assertIn("Mentored two juniors on API testing.", text)
        self.assertIn("Cypress", text)
        self.assertNotIn("Wrote 200 Playwright tests", text)

    def test_nothing_new_no_list(self):
        work = [{"id": "w0", "bullets": [{"text": "Wrote 200 Playwright tests for checkout.", "base": 0, "rank": 1}]}]
        fake = FakeClaude(content=claude_content(work=work))
        folder = self.generate(fake=fake)
        self.assertFalse(fake.requests[0]["new_lines"])
        self.assertFalse((folder / "new_lines.txt").exists())

    def test_failed_claude_leaves_no_folder(self):
        with self.assertRaises(claude.ClaudeError):
            self.generate(fake=FakeClaude(error=claude.ClaudeError("Claude failed: usage limit reached")))
        apps = self.data / "applications"
        self.assertEqual([p for p in apps.iterdir() if p.is_dir()] if apps.exists() else [], [])
        self.assertIsNone(run.load(7, self.data))

    def test_folder_name_sanitized(self):
        company, job = run.folder_name({"company": 'A/B: "C"', "title": "QA <Lead> | x?*"}, TODAY)
        self.assertEqual((company, job), ("A B C", "QA Lead x 2026-12-02"))
        company, job = run.folder_name({"company": "x" * 200, "title": "y" * 200}, TODAY)
        self.assertLessEqual(len(company), 60)
        self.assertTrue(job.endswith(" 2026-12-02") and len(job) <= 80)

    def test_pdfs_named_after_the_applicant(self):
        class WritingCompile(FakeCompile):
            def __call__(self, tex, out_dir, name, cmd, signature=None):
                (Path(out_dir) / f"{name}.pdf").write_bytes(b"%PDF")
                return super().__call__(tex, out_dir, name, cmd, signature)
        folder = self.generate(compile=WritingCompile([2]))
        self.assertTrue((folder / "Alex_Muster_CV.pdf").is_file())
        self.assertTrue((folder / "Alex_Muster_Cover_Letter.pdf").is_file())
        self.assertFalse((folder / "cv.pdf").exists())
        self.assertEqual(run.pdf_paths(folder), {"cv": folder / "Alex_Muster_CV.pdf",
                                                 "letter": folder / "Alex_Muster_Cover_Letter.pdf"})
        run.rebuild(7, cfg=self.cfg, profile_dir=self.profiles, data_dir=self.data, compile=WritingCompile([2]))
        self.assertEqual(sorted(x.name for x in folder.glob("*.pdf")),
                         ["Alex_Muster_CV.pdf", "Alex_Muster_Cover_Letter.pdf"])

    def test_language_from_job(self):
        fake = FakeClaude()
        self.generate(job={**JOB, "language": "de"}, fake=fake)
        self.generate(job={**JOB, "language": "de"}, fake=fake, lang="en")
        self.assertEqual([r["language"] for r in fake.requests], ["de", "en"])

    def test_decide_approve_adds_to_bank_and_rebuild_uses_decisions(self):
        self.generate()
        run.decide(7, "w0.2", "approve", data_dir=self.data)
        run.decide(7, "w0.1", "remove", data_dir=self.data)
        run.decide(7, "w0.0", "edit", "Edited first line.", data_dir=self.data)
        run.decide(7, "letter.1", "edit", "New closing paragraph.", data_dir=self.data)
        texts = [e["text"] for e in bank.load(self.data / "applier" / "approved_lines.json")]
        self.assertEqual(texts, ["Mentored two juniors on API testing.", "Edited first line."])
        fake = FakeCompile([2])
        result = run.rebuild(7, cfg=self.cfg, profile_dir=self.profiles, data_dir=self.data, compile=fake)
        self.assertEqual(result["cv_pages"], 2)
        tex = fake.cv_texts[-1]
        self.assertIn("Edited first line.", tex)
        self.assertNotIn("Set up CI runs in GitHub Actions for every pull request.", tex)
        self.assertEqual(run.load(7, self.data)["content"]["cover_letter"]["paragraphs"][1], "New closing paragraph.")
        with self.assertRaises(ValueError):
            run.decide(7, "w9.9", "approve", data_dir=self.data)

    def test_rebuild_updates_the_new_lines_list(self):
        folder = self.generate()
        self.assertIn("Mentored two juniors", (folder / "new_lines.txt").read_text(encoding="utf-8"))
        run.decide(7, "w0.2", "remove", data_dir=self.data)
        run.rebuild(7, cfg=self.cfg, profile_dir=self.profiles, data_dir=self.data, compile=FakeCompile([2]))
        self.assertFalse((folder / "new_lines.txt").exists())

    def test_cli_apply_reports_failure(self):
        import io
        from contextlib import redirect_stdout
        from types import SimpleNamespace

        import main
        cfg = {"db_path": str(self.data / "jobs.db"), "applier": self.cfg["applier"]}
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as code:
            main.cmd_apply(SimpleNamespace(job_id=999, model=None, lang=None, description_file=None,
                                           profile_dir=str(self.profiles)), cfg)
        self.assertEqual(code.exception.code, 1)
        self.assertIn("application failed: job 999 not found", out.getvalue())


if __name__ == "__main__":
    unittest.main()
