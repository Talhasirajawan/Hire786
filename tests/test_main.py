import os
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import main
from jobhunter import agent
from jobhunter.core import Job
from jobhunter.db import DB


class AgentShutdownTest(unittest.TestCase):
    @patch("jobhunter.agent.subprocess.run")
    def test_stop_process_tree_uses_bounded_taskkill(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, "", "")

        agent.stop_process_tree(4321)

        args, kwargs = run.call_args
        self.assertEqual(args[0], ["taskkill.exe", "/PID", "4321", "/T", "/F"])
        self.assertEqual(kwargs["timeout"], 10)

    @patch("jobhunter.agent.stop_process_tree")
    @patch("jobhunter.agent.sys.platform", "win32")
    def test_already_exited_agent_needs_no_process_tree_query(self, stop_tree):
        process = Mock()
        process.poll.return_value = 0

        agent.stop(process)

        stop_tree.assert_not_called()
        process.wait.assert_not_called()

    @patch("jobhunter.agent.stop_process_tree", side_effect=RuntimeError("process exited during stop"))
    @patch("jobhunter.agent.sys.platform", "win32")
    def test_agent_exit_race_does_not_fail_shutdown(self, stop_tree):
        process = Mock()
        process.poll.side_effect = [None, 0]

        agent.stop(process)

        process.wait.assert_called_once_with(timeout=5)


class ServeCommandTest(unittest.TestCase):
    """`main.py serve` starts the WorkyAI agent only when the applier engine is workyai."""
    args = SimpleNamespace(port=8001, no_browser=True, config="config.yaml")

    @patch("jobhunter.web.serve")
    @patch("main.agent")
    def test_claude_engine_does_not_launch_workyai(self, agent_mod, serve):
        main.cmd_serve(self.args, {"applier": {"engine": "claude"}})
        agent_mod.start.assert_not_called()
        self.assertIsNone(serve.call_args.kwargs["agent_restart"])

    @patch("jobhunter.web.serve")
    @patch("main.agent")
    def test_workyai_engine_launches_and_stops_the_agent(self, agent_mod, serve):
        main.cmd_serve(self.args, {"applier": {"engine": "workyai"}})
        agent_mod.start.assert_called_once()
        self.assertIsNotNone(serve.call_args.kwargs["agent_restart"])
        agent_mod.stop.assert_called_once_with(agent_mod.start.return_value)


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
