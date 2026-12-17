import os
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import main
from jobhunter import web
from jobhunter.core import Job
from jobhunter.db import DB


class ProcessTreeTest(unittest.TestCase):
    @patch("jobhunter.web.subprocess.run")
    def test_stop_process_tree_uses_bounded_taskkill(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, "", "")

        web.stop_process_tree(4321)

        args, kwargs = run.call_args
        self.assertEqual(args[0], ["taskkill.exe", "/PID", "4321", "/T", "/F"])
        self.assertEqual(kwargs["timeout"], 10)


class ApplyCommandTest(unittest.TestCase):
    """The dashboard's choice (Opus at high or extra high effort) reaches every Claude call of an application."""

    def test_effort_option_overrides_the_config(self):
        with patch("sys.argv", ["main.py", "apply", "7", "--effort", "xhigh"]):
            a = main.parse_args()
        d = tempfile.mkdtemp()
        db = DB(os.path.join(d, "test.db"))
        db.upsert(Job(source="arbeitnow", title="QA", company="Acme", url="https://x/1"), "https://x/1", "c1",
                  "2026-01-01")
        db.commit()
        a.job_id = db.con.execute("SELECT id FROM jobs").fetchone()[0]
        with patch("jobhunter.applier.run.generate", return_value=d) as generate:
            main.cmd_apply(a, {"db_path": os.path.join(d, "test.db"), "applier": {"effort": "high"}})
        self.assertEqual(generate.call_args.kwargs["cfg"]["applier"]["effort"], "xhigh")

    def test_resume_fills_the_open_page_without_a_new_cv(self):
        with patch("sys.argv", ["main.py", "apply", "7", "--auto", "--resume"]):
            a = main.parse_args()
        d = tempfile.mkdtemp()
        db = DB(os.path.join(d, "test.db"))
        db.upsert(Job(source="arbeitnow", title="QA", company="Acme", url="https://x/1"), "https://x/1", "c1",
                  "2026-01-01")
        db.commit()
        a.job_id = db.con.execute("SELECT id FROM jobs").fetchone()[0]
        with patch("jobhunter.applier.flow.resume_flow", return_value={"applied": False}) as resume, \
                patch("jobhunter.applier.flow.run_flow") as full:
            main.cmd_apply(a, {"db_path": os.path.join(d, "test.db"), "applier": {}})
        resume.assert_called_once()
        full.assert_not_called()
        self.assertEqual(resume.call_args.args[0]["id"], a.job_id)


class ServeCommandTest(unittest.TestCase):
    """`main.py serve` only opens the dashboard: no local agent process is started."""

    @patch("jobhunter.web.serve")
    def test_serve_opens_the_dashboard(self, serve):
        main.cmd_serve(SimpleNamespace(port=8001, no_browser=True, config="config.yaml"), {"applier": {}})
        serve.assert_called_once_with({"applier": {}}, 8001, open_browser=False, cfg_path="config.yaml")


class ClearCommandTest(unittest.TestCase):
    def _make_db(self):
        d = tempfile.mkdtemp()
        db_path = os.path.join(d, "test.db")
        db = DB(db_path)
        db.upsert(Job(source="arbeitnow", title="QA", company="Acme", url="https://x/1"), "https://x/1", "c1", "2026-01-01")
        db.commit()
        return db_path

    def test_clear_with_yes_flag(self):
        db_path = self._make_db()
        main.cmd_clear(SimpleNamespace(yes=True), {"db_path": db_path})
        self.assertEqual(DB(db_path).count(), 0)

    @patch("builtins.input", return_value="n")
    def test_clear_cancelled_on_no(self, _mock_input):
        db_path = self._make_db()
        main.cmd_clear(SimpleNamespace(yes=False), {"db_path": db_path})
        self.assertEqual(DB(db_path).count(), 1)


class RankCommandTest(unittest.TestCase):
    def test_rank_command_ranks_pending_jobs(self):
        from tests.test_ranking import FakeRank
        db_path = ClearCommandTest._make_db(self)
        fake = FakeRank()
        cfg = {"db_path": db_path, "ranking": {"enabled": True}}
        with patch("jobhunter.applier.claude.run", fake), patch("builtins.print") as out:
            main.cmd_rank(SimpleNamespace(limit=None, all=False, model="sonnet", profile_dir=tempfile.mkdtemp()), cfg)
        self.assertEqual(len(fake.requests), 1)
        row = DB(db_path).con.execute("SELECT ai_qa, ai_fit FROM jobs").fetchone()
        self.assertEqual((row["ai_qa"], row["ai_fit"]), ("yes", 80))
        self.assertIn("1 ranked", " ".join(str(c.args[0]) for c in out.call_args_list))

    def test_rank_command_off(self):
        with patch("builtins.print") as out:
            main.cmd_rank(SimpleNamespace(limit=None, all=False, model=None, profile_dir=None),
                          {"db_path": ":memory:", "ranking": {"enabled": False}})
        self.assertIn("off", out.call_args.args[0])


class FetchScheduleTest(unittest.TestCase):
    def test_workflow_runs_every_two_hours(self):
        text = open(".github/workflows/fetch-jobs.yml", encoding="utf-8").read()
        self.assertIn('cron: "17 */2 * * *"', text)

    def test_sync_command_rescores_merged_jobs(self):
        from jobhunter import scoring
        d = tempfile.mkdtemp()
        cfg = {"db_path": os.path.join(d, "local.db"), "dedupe_by_content": True, "sync": {}}
        cloud = DB(os.path.join(d, "cloud.db"))
        j = scoring.enrich(Job(source="adzuna", title="QA Engineer", company="Acme Cloud GmbH", url="https://x/c"), {})
        cloud.upsert(j, "https://x/c", "c", "2026-01-01T00:00:00")
        cloud.snapshot(os.path.join(d, "jobs.db.gz"))
        cloud.con.close()
        local = DB(cfg["db_path"])
        local.save_company_sizes([("acme cloud", "large")], "2026-01-02")
        local.commit()
        local.con.close()
        with patch("builtins.print"):
            main.cmd_sync(SimpleNamespace(source=os.path.join(d, "jobs.db.gz")), cfg)
        row = DB(cfg["db_path"]).con.execute("SELECT top_company FROM jobs").fetchone()
        self.assertEqual(row["top_company"], 1)


if __name__ == "__main__":
    unittest.main()
