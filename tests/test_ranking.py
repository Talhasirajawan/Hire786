"""AI job ranking: request, parsing, the batch loop over the database. Offline: Claude is a fake."""
import json
import unittest

from jobhunter import ranking
from jobhunter.applier.claude import ClaudeError
from jobhunter.db import DB
from tests.test_applier import sample_facts

CFG = {"ranking": {"enabled": True, "model": "haiku", "effort": "low", "batch_size": 2, "desc_chars": 50}}


def add_job(db, title, posted, status="new", closed=0, desc="We test web apps with Playwright."):
    cur = db.con.execute(
        "INSERT INTO jobs(url_key, title, company, location, description, posted, status, closed, score, "
        "first_seen) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (f"k-{title}", title, "Acme", "Berlin", desc, posted, status, closed, 50, posted + "T08:00:00+00:00"))
    return cur.lastrowid


class FakeRank:
    """Answers every job in the request (except `skip` ids) as software QA; raises on call number `fail_on`."""

    def __init__(self, skip=(), fail_on=None):
        self.skip, self.fail_on, self.requests, self.company_requests = set(skip), fail_on, [], []

    def __call__(self, stdin, **kw):
        if "companies" in json.loads(stdin):  # the company-size pass after the job ranking: every company "mid"
            names = json.loads(stdin)["companies"]
            self.company_requests.append(names)
            return {"content": {"companies": [{"name": n, "size": "mid"} for n in names]}, "usage": {}}
        self.requests.append(json.loads(stdin))
        if self.fail_on == len(self.requests):
            raise ClaudeError("Claude failed: usage limit reached, resets 5pm")
        jobs = [{"id": j["id"], "qa": "yes", "german": "none", "fit": 80, "reason": "Playwright test automation"}
                for j in self.requests[-1]["jobs"] if j["id"] not in self.skip]
        return {"content": {"jobs": jobs}, "usage": {}, "cost_usd": 0}


class Request(unittest.TestCase):
    def test_request_has_jobs_and_no_contact_details(self):
        rows = [{"id": 7, "title": "QA Engineer", "company": "Acme", "location": "Berlin",
                 "description": "x" * 200}]
        text = ranking.request_text(rows, ranking.applicant(sample_facts()), 50)
        req = json.loads(text)
        self.assertEqual(req["jobs"][0]["id"], 7)
        self.assertEqual(req["jobs"][0]["title"], "QA Engineer")
        self.assertEqual(len(req["jobs"][0]["description"]), 50)
        for value in ("alex@example.com", "+49 100 0000", "linkedin.com"):
            self.assertNotIn(value, text)
        self.assertIn("Playwright", json.dumps(req["applicant"]))
        self.assertIn("QA Engineer", json.dumps(req["applicant"]))

    def test_parse_keeps_valid_known_ids(self):
        content = {"jobs": [
            {"id": 1, "qa": "yes", "german": "none", "fit": 140, "reason": "r" * 300},
            {"id": 2, "qa": "maybe", "german": "none", "fit": 50, "reason": "bad qa value"},
            {"id": 3, "qa": "no", "german": "required", "fit": -5, "reason": "hardware"},
            {"id": 99, "qa": "yes", "german": "none", "fit": 90, "reason": "not asked for"},
        ]}
        out = ranking.parse(content, {1, 2, 3})
        self.assertEqual([r["id"] for r in out], [1, 3])
        self.assertEqual(out[0]["fit"], 100)
        self.assertEqual(len(out[0]["reason"]), 160)
        self.assertEqual(out[1]["fit"], 0)

    def test_prompt_defines_software_qa_and_german(self):
        text = ranking.system_prompt()
        self.assertIn("hardware", text)
        self.assertIn("required", text)

    def test_prompt_rules_out_hardware_near_and_student_jobs(self):
        text = ranking.system_prompt()
        yes = text.split('- "yes":')[1].split('- "no":')[0].lower()
        no = text.split('- "no":')[1].split('- "unclear":')[0].lower()
        self.assertNotIn("embedded", yes)
        for word in ("embedded", "firmware", "hil", "vehicle", "intern", "thesis"):
            self.assertIn(word, no)
        self.assertIn("working-student (werkstudent) job is judged like any other job", " ".join(no.split()))

    def test_prompt_judges_german_from_title_when_ad_text_is_missing(self):
        german = ranking.system_prompt().split("german:")[1].split("fit:")[0]
        self.assertIn("no ad text", german)
        self.assertIn("job title", german)


class Loop(unittest.TestCase):
    def setUp(self):
        self.db = DB(":memory:")
        self.old = add_job(self.db, "QA Engineer old", "2026-11-28")
        self.new = add_job(self.db, "QA Engineer new", "2026-12-02")
        self.mid = add_job(self.db, "Test Automation Engineer", "2026-12-01")
        add_job(self.db, "Closed QA", "2026-12-02", closed=1)
        add_job(self.db, "Applied QA", "2026-12-02", status="applied")

    def ranked(self):
        return {r["title"]: (r["ai_qa"], r["ai_fit"]) for r in self.db.con.execute(
            "SELECT title, ai_qa, ai_fit FROM jobs WHERE ai_at IS NOT NULL")}

    def run_rank(self, fake, **kw):
        return ranking.rank_pending(self.db, CFG, {"headline": "QA"}, claude_run=fake, log=lambda *_: None, **kw)

    def test_rank_pending_ranks_newest_first_in_batches(self):
        fake = FakeRank()
        result = self.run_rank(fake)
        self.assertEqual(result["ranked"], 3)
        self.assertEqual(len(fake.requests), 2)
        self.assertEqual([j["id"] for j in fake.requests[0]["jobs"]], [self.new, self.mid])
        self.assertEqual(set(self.ranked()), {"QA Engineer old", "QA Engineer new", "Test Automation Engineer"})
        self.assertEqual(self.ranked()["QA Engineer new"], ("yes", 80))

    def test_missing_ids_tried_once_per_run(self):
        fake = FakeRank(skip={self.mid})
        result = self.run_rank(fake)
        self.assertEqual(result["ranked"], 2)
        self.assertEqual(len(fake.requests), 2)
        self.assertNotIn("Test Automation Engineer", self.ranked())
        self.assertEqual(ranking.pending_count(self.db), 1)

    def test_claude_error_stops_and_keeps_saved_batches(self):
        result = self.run_rank(FakeRank(fail_on=2))
        self.assertEqual(result["ranked"], 2)
        self.assertIn("usage limit", result["error"])
        self.assertEqual(ranking.pending_count(self.db), 1)

    def test_limit_and_stop(self):
        self.assertEqual(self.run_rank(FakeRank(), limit=1)["ranked"], 1)
        self.assertEqual(self.run_rank(FakeRank(), stop=lambda: True)["ranked"], 0)

    def test_everything_reranks(self):
        self.run_rank(FakeRank())
        self.assertEqual(ranking.pending_count(self.db), 0)
        fake = FakeRank()
        self.assertEqual(self.run_rank(fake, everything=True)["ranked"], 3)
        self.assertEqual(len(fake.requests), 2)


if __name__ == "__main__":
    unittest.main()


class FakeSizes:
    """Answers company-size requests from `sizes` (name -> size); `extra` items are appended to every answer."""
    def __init__(self, sizes, extra=()):
        self.sizes, self.extra, self.requests = sizes, list(extra), []

    def __call__(self, stdin, **kw):
        self.requests.append(stdin)
        names = json.loads(stdin)["companies"]
        items = [{"name": n, "size": self.sizes[n]} for n in names if n in self.sizes] + self.extra
        return {"content": {"companies": items}, "usage": {}, "cost_usd": 0}


class CompanySizes(unittest.TestCase):
    def setUp(self):
        self.db = DB(":memory:")
        for title, company, desc in [("QA Engineer", "Zalando SE", "SECRET-AD-TEXT with Playwright"),
                                     ("Test Engineer", "Acme GmbH", "We test web apps."),
                                     ("QA Lead", "Zalando SE", "Another Zalando ad.")]:
            self.db.con.execute("INSERT INTO jobs(url_key, title, company, description, status, closed, score) "
                                "VALUES(?,?,?,?,?,?,?)", (f"k-{title}", title, company, desc, "new", 0, 50))

    def test_rate_companies_sends_only_names_and_caches(self):
        fake = FakeSizes({"Zalando SE": "large", "Acme GmbH": "small"})
        out = ranking.rate_companies(self.db, CFG, claude_run=fake)
        self.assertEqual(out, {"rated": 2, "error": ""})
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(sorted(json.loads(fake.requests[0])["companies"]), ["Acme GmbH", "Zalando SE"])
        self.assertNotIn("SECRET-AD-TEXT", fake.requests[0])
        self.assertEqual(self.db.company_sizes(), {"zalando": "large", "acme": "small"})
        self.assertEqual(ranking.rate_companies(self.db, CFG, claude_run=fake)["rated"], 0)
        self.assertEqual(len(fake.requests), 1)                       # cached: no second call

    def test_rate_companies_ignores_bad_answers(self):
        fake = FakeSizes({"Acme GmbH": "huge"}, extra=[{"name": "Other GmbH", "size": "large"}])
        out = ranking.rate_companies(self.db, CFG, claude_run=fake)
        self.assertEqual(out["rated"], 0)
        self.assertEqual(self.db.company_sizes(), {})
        self.assertEqual(len(fake.requests), 1)                       # unanswered names: not retried in this pass

    def test_rate_companies_stops_on_claude_error(self):
        def broken(stdin, **kw):
            raise ClaudeError("usage limit reached")
        out = ranking.rate_companies(self.db, CFG, claude_run=broken)
        self.assertEqual(out["rated"], 0)
        self.assertIn("usage limit", out["error"])
