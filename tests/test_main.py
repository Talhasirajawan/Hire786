import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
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
    """--model / --effort on the command line reach every Claude call of an application."""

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

    def test_model_option_takes_a_full_model_name(self):
        with patch("sys.argv", ["main.py", "apply", "7", "--model", "claude-opus-5-6"]):
            self.assertEqual(main.parse_args().model, "claude-opus-5-6")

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

    def apply_auto(self, **flow_result):
        """main.py apply --auto with the flow replaced; (the job's row afterwards, the lines it printed, exit code)."""
        import contextlib
        import io
        d = tempfile.mkdtemp()
        db = DB(os.path.join(d, "test.db"))
        db.upsert(Job(source="arbeitnow", title="QA", company="Acme", url="https://x/1"), "https://x/1", "c1",
                  "2026-01-01")
        db.con.execute("UPDATE jobs SET status='interested', notes='call Anna'")
        db.commit()
        job_id, out, code = db.con.execute("SELECT id FROM jobs").fetchone()[0], io.StringIO(), 0
        with patch("sys.argv", ["main.py", "apply", str(job_id), "--auto"]):
            a = main.parse_args()
        with patch("jobhunter.applier.flow.run_flow", **flow_result), contextlib.redirect_stdout(out):
            try:
                main.cmd_apply(a, {"db_path": os.path.join(d, "test.db"), "applier": {}})
            except SystemExit as e:
                code = e.code
        return db.con.execute("SELECT * FROM jobs").fetchone(), out.getvalue().splitlines(), code

    def test_a_noticed_submit_is_stored_with_its_day(self):
        """Regression: the status changed without a date, and the next start took the day the job was first seen."""
        row, lines, _ = self.apply_auto(return_value={"applied": True, "ended": "sent", "folder": "F"})
        today = datetime.now(timezone.utc).date().isoformat()
        self.assertEqual((row["status"], row["applied_at"][:10]), ("applied", today))
        self.assertTrue(row["notes"].startswith("call Anna\nApplied "))
        self.assertTrue(row["notes"].endswith("via HIRETRON. Files: F"))
        self.assertTrue(lines[0].startswith("PID: "))
        self.assertEqual(json.loads(lines[-1].split(": ", 1)[1])["how"], "sent")

    def test_the_log_says_how_a_run_ended(self):
        row, lines, code = self.apply_auto(return_value={"applied": False, "ended": "closed"})
        self.assertEqual((row["status"], row["applied_at"], code), ("interested", None, 0))
        self.assertEqual(json.loads(lines[-1].split(": ", 1)[1])["how"], "closed")
        _, lines, code = self.apply_auto(side_effect=RuntimeError("Claude: usage limit reached"))
        end = json.loads(lines[-1].split(": ", 1)[1])
        self.assertEqual((end["how"], end["message"], code), ("error", "Claude: usage limit reached", 1))

    def test_window_option_picks_the_hiretron_window(self):
        """The dashboard runs up to three applications at once, each in its own HIRETRON window (--window n)."""
        d = tempfile.mkdtemp()
        db = DB(os.path.join(d, "test.db"))
        db.upsert(Job(source="arbeitnow", title="QA", company="Acme", url="https://x/1"), "https://x/1", "c1",
                  "2026-01-01")
        db.commit()
        job_id = db.con.execute("SELECT id FROM jobs").fetchone()[0]
        cfg = {"db_path": os.path.join(d, "test.db"), "applier": {"browser_port": 9400}}
        for argv, port in ((["--window", "2"], 9401), ([], 9400)):
            with patch("sys.argv", ["main.py", "apply", str(job_id), "--auto", *argv]):
                a = main.parse_args()
            with patch("jobhunter.applier.flow.run_flow", return_value={"applied": False}) as full:
                main.cmd_apply(a, cfg)
            self.assertEqual(full.call_args.kwargs["browser"].port, port)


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


class RefreshCommandTest(unittest.TestCase):
    """`main.py refresh` = sync + rank for the Windows task (pythonw, no console window)."""
    ARGS = SimpleNamespace(port=8001)

    def test_dashboard_running_sees_a_listening_port(self):
        import socket
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        self.assertTrue(main.dashboard_running(port))
        server.close()
        self.assertFalse(main.dashboard_running(port))

    def test_refresh_syncs_ranks_then_reads_the_mail(self):
        calls = []
        with patch("main.dashboard_running", return_value=False), \
                patch("main.cmd_sync", lambda a, cfg: calls.append("sync")), \
                patch("main.cmd_rank", lambda a, cfg: calls.append(("rank", a.model, a.limit, a.all))), \
                patch("main.cmd_mail", lambda a, cfg: calls.append("mail")), \
                patch("builtins.print"):
            main.cmd_refresh(self.ARGS, {})
        self.assertEqual(calls, ["sync", ("rank", None, None, False), "mail"])

    def test_refresh_reads_the_mail_even_when_ranking_fails(self):
        calls = []

        def boom(a, cfg):
            raise RuntimeError("usage limit")
        with patch("main.dashboard_running", return_value=False), patch("main.cmd_sync", lambda a, cfg: None), \
                patch("main.cmd_rank", boom), patch("main.cmd_mail", lambda a, cfg: calls.append("mail")), \
                patch("traceback.print_exc"), patch("builtins.print"):
            main.cmd_refresh(self.ARGS, {})
        self.assertEqual(calls, ["mail"])

    def test_refresh_leaves_the_mail_alone_when_mail_checks_are_off(self):
        calls = []
        with patch("main.dashboard_running", return_value=False), patch("main.cmd_sync", lambda a, cfg: None), \
                patch("main.cmd_rank", lambda a, cfg: None), patch("main.cmd_mail", lambda a, cfg: calls.append(1)), \
                patch("builtins.print"):
            main.cmd_refresh(self.ARGS, {"mail": {"enabled": False}})
        self.assertEqual(calls, [])

    def test_mail_command_prints_what_moved(self):
        cfg = {"db_path": os.path.join(tempfile.mkdtemp(), "t.db")}
        with patch("jobhunter.mailwatch.check",
                   return_value={"emails": 4, "moved": 2, "created": 1, "error": ""}) as check, \
                patch("builtins.print") as out:
            main.cmd_mail(SimpleNamespace(), cfg)
        self.assertTrue(check.called)
        self.assertIn("4 new emails", " ".join(str(c.args[0]) for c in out.call_args_list))

    def test_refresh_skips_while_the_dashboard_is_open(self):
        calls = []
        with patch("main.dashboard_running", return_value=True), \
                patch("main.cmd_sync", lambda a, cfg: calls.append("sync")), \
                patch("main.cmd_rank", lambda a, cfg: calls.append("rank")), \
                patch("builtins.print") as out:
            main.cmd_refresh(self.ARGS, {})
        self.assertEqual(calls, [])
        self.assertIn("dashboard", " ".join(str(c.args[0]) for c in out.call_args_list))

    def test_without_a_console_output_and_errors_go_to_the_log(self):
        log = os.path.join(tempfile.mkdtemp(), "refresh.log")

        def boom(a, cfg):
            raise RuntimeError("claude not found")
        with patch("main.REFRESH_LOG", log), patch("sys.stdout", None), patch("sys.stderr", None), \
                patch("main.dashboard_running", return_value=False), \
                patch("main.cmd_sync", lambda a, cfg: print("sync: 3 new jobs")), patch("main.cmd_rank", boom), \
                patch("main.cmd_mail", lambda a, cfg: None):
            main.cmd_refresh(self.ARGS, {})
        text = open(log, encoding="utf-8").read()
        self.assertIn("sync: 3 new jobs", text)
        self.assertIn("RuntimeError: claude not found", text)

    def test_a_big_log_starts_fresh(self):
        log = os.path.join(tempfile.mkdtemp(), "refresh.log")
        with open(log, "w", encoding="utf-8") as f:
            f.write("x" * (main.REFRESH_LOG_MAX + 1))
        with patch("main.REFRESH_LOG", log), patch("sys.stdout", None), patch("sys.stderr", None), \
                patch("main.dashboard_running", return_value=True):
            main.cmd_refresh(self.ARGS, {})
        self.assertLess(os.path.getsize(log), 1000)
        self.assertTrue(os.path.exists(log + ".1"))


class DiscoverCommandTest(unittest.TestCase):
    def test_discover_command_reports_what_it_found(self):
        cfg = {"db_path": os.path.join(tempfile.mkdtemp(), "jobs.db"), "discovery": {"per_run": 5}}
        seen = {}

        def fake(db, c, http=None, limit=None, log=print):
            seen["limit"] = limit
            log("  Star GmbH: ashby/star, 5 jobs, 5 in Germany")
            return {"checked": 3, "found": 1, "global": 1, "left": 7}
        with patch("jobhunter.discover.discover", fake), patch("builtins.print") as out:
            main.cmd_discover(SimpleNamespace(limit=2), cfg)
        text = " ".join(str(c.args[0]) for c in out.call_args_list)
        self.assertEqual(seen["limit"], 2)
        self.assertIn("3 employers looked up, 1 board found, 1 global (not polled), 7 left", text)

    def test_workflow_looks_up_boards_after_the_fetch(self):
        text = open(".github/workflows/fetch-jobs.yml", encoding="utf-8").read()
        self.assertLess(text.index("main.py run"), text.index("main.py discover"))
        self.assertLess(text.index("main.py discover"), text.index("main.py snapshot"))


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
