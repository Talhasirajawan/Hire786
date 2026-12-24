"""Cloud sync: the cloud run's database is merged into the local one without touching your statuses and notes."""
import gzip
import io
import os
import random
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import yaml

import main
from jobhunter import scoring
from jobhunter.core import Job, content_key, norm_url
from jobhunter.db import DB
from jobhunter.pipeline import sync_from

CFG = yaml.safe_load(open("config.yaml", encoding="utf-8"))


def add(db, url, title="QA Engineer", company="Acme", ts="2026-11-30T10:00:00+00:00", source="adzuna",
        description="English is our working language. Playwright."):
    job = scoring.enrich(Job(source=source, title=title, company=company, url=url, location="Berlin",
                             description=description), CFG)
    db.upsert(job, norm_url(url), content_key(company, title), ts)
    db.commit()


def ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")


def filtered(db, url, days, text="ad text"):
    """One filtered-out job (Filter Review), `days` old."""
    db.con.execute("INSERT INTO relevance_rejects(url_key, source, title, url, description, reason, rejected_at) "
                   "VALUES(?, 'jooble', 'Koch', ?, ?, 'irrelevant', ?)", (norm_url(url), url, text, ago(days)))
    db.commit()


class Merge(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.local = DB(os.path.join(self.dir, "local.db"))
        self.cloud_path = os.path.join(self.dir, "cloud.db")
        self.cloud = DB(self.cloud_path)

    def tearDown(self):
        self.local.con.close()
        self.cloud.con.close()

    def jobs(self):
        return {r["url"]: dict(r) for r in self.local.con.execute("SELECT * FROM jobs")}

    def test_new_jobs_added_and_your_status_and_notes_kept(self):
        add(self.local, "https://x/applied", title="Test Engineer", ts="2026-11-30T08:00:00+00:00",
            description="")
        jid = self.local.con.execute("SELECT id FROM jobs").fetchone()["id"]
        self.local.set_status(jid, "applied")
        self.local.set_notes(jid, "call Anna")
        self.local.commit()
        add(self.cloud, "https://x/applied", title="Test Engineer", ts="2026-11-30T11:00:00+00:00")  # seen again
        add(self.cloud, "https://x/new", title="SDET")
        self.cloud.meta_set("last_run_ts", "2026-11-30T11:00:00+00:00")
        self.cloud.add_run("2026-11-30T11:00:00+00:00", "2026-11-30T11:10:00+00:00", "all", False, 2, 1, "")
        self.cloud.commit()

        n = self.local.merge_from(self.cloud_path)

        self.assertEqual((n["new"], n["updated"], n["runs"]), (1, 1, 1))
        jobs = self.jobs()
        self.assertEqual(set(jobs), {"https://x/applied", "https://x/new"})
        mine = jobs["https://x/applied"]
        self.assertEqual((mine["status"], mine["notes"]), ("applied", "call Anna"))    # yours, untouched
        self.assertEqual(mine["last_seen"], "2026-11-30T11:00:00+00:00")             # cloud's newer fetch
        self.assertIn("Playwright", mine["description"])                              # filled in
        self.assertEqual(jobs["https://x/new"]["status"], "new")
        self.assertEqual(self.local.meta_get("last_run_ts"), "2026-11-30T11:00:00+00:00")

    def test_unchanged_snapshot_is_not_downloaded_again(self):
        """The open dashboard checks every few minutes: GitHub answers 304 (nothing sent) until a new cloud run."""
        add(self.cloud, "https://x/1")
        snap = os.path.join(self.dir, "s.db.gz")
        self.cloud.snapshot(snap)
        body = open(snap, "rb").read()

        class Http:
            def __init__(self):
                self.sent = []

            def get(self, url, headers=None, **kw):
                tag = (headers or {}).get("If-None-Match")
                self.sent.append(tag)
                if tag == '"v1"':
                    return SimpleNamespace(status_code=304, headers={}, content=b"", raise_for_status=lambda: None)
                return SimpleNamespace(status_code=200, headers={"ETag": '"v1"'}, content=body,
                                       raise_for_status=lambda: None)

        http = Http()
        self.assertEqual(sync_from("https://raw/jobs.db.gz", self.local, http)["new"], 1)
        again = sync_from("https://raw/jobs.db.gz", self.local, http)
        self.assertEqual((again["new"], again["updated"], again.get("unchanged")), (0, 0, True))
        self.assertEqual(http.sent, [None, '"v1"'])                       # asked "changed since v1?" the 2nd time
        self.local.clear()                                                # a cleared database downloads it again
        self.assertEqual(sync_from("https://raw/jobs.db.gz", self.local, http)["new"], 1)

    def test_cloud_applicant_note_reaches_the_local_copy(self):
        add(self.local, "https://li/7", source="linkedin", ts="2026-11-30T08:00:00+00:00")
        add(self.cloud, "https://li/7", source="linkedin", ts="2026-11-30T11:00:00+00:00")
        self.cloud.con.execute("UPDATE jobs SET applicants='Be an early applicant'")
        self.cloud.commit()
        self.local.merge_from(self.cloud_path)
        self.assertEqual(self.jobs()["https://li/7"]["applicants"], "Be an early applicant")

    def test_same_job_from_another_url_is_merged_not_duplicated(self):
        add(self.local, "https://linkedin/1", source="linkedin")
        add(self.cloud, "https://stepstone/9", source="stepstone")   # same company + title
        self.local.merge_from(self.cloud_path)
        rows = self.local.con.execute("SELECT sources FROM jobs").fetchall()
        self.assertEqual([r["sources"] for r in rows], ["linkedin,stepstone"])
        self.assertTrue(self.local.known(norm_url("https://stepstone/9")))

    def test_same_job_under_another_employer_name_is_merged(self):
        ad = ("We are looking for a Quality Assurance Engineer in Braunschweig to automate tests with Playwright "
              "and Python, report defects and work with developers in an agile Scrum team.")
        add(self.local, "https://jooble/1", title="Quality Assurance Engineer", company="Trimble Services GmbH",
            source="jooble", description=ad)
        add(self.cloud, "https://linkedin/2", title="Quality Assurance Engineer", company="Trimble Inc.",
            source="linkedin", description=ad)
        n = self.local.merge_from(self.cloud_path)
        self.assertEqual(n["new"], 0)
        self.assertEqual([r["sources"] for r in self.local.con.execute("SELECT sources FROM jobs")],
                         ["jooble,linkedin"])
        self.assertTrue(self.local.known(norm_url("https://linkedin/2")))

    def test_a_merged_duplicate_does_not_come_back_with_the_next_sync(self):
        ad = ("We are looking for a Quality Assurance Engineer in Braunschweig to automate tests with Playwright "
              "and Python, report defects and work with developers in an agile Scrum team.")
        for db in (self.local, self.cloud):  # stored before duplicates were recognised
            for url, company in (("https://jooble/1", "Trimble Services GmbH"), ("https://linkedin/2", "Trimble Inc.")):
                job = scoring.enrich(Job(source="jooble", title="Quality Assurance Engineer", company=company,
                                         url=url, location="Braunschweig", description=ad), CFG)
                db.upsert(job, norm_url(url), content_key(company, job.title), "2026-11-30T10:00:00+00:00",
                          by_content=False)
            db.commit()
        self.assertEqual(self.local.merge_duplicates(), 1)
        n = self.local.merge_from(self.cloud_path)
        self.assertEqual((n["new"], self.local.count()), (0, 1))

    def test_merging_twice_changes_nothing(self):
        add(self.cloud, "https://x/new", title="SDET")
        self.cloud.add_run("2026-11-30T11:00:00+00:00", "2026-11-30T11:10:00+00:00", "all", False, 1, 1, "")
        self.cloud.commit()
        self.local.merge_from(self.cloud_path)
        again = self.local.merge_from(self.cloud_path)
        self.assertEqual((again["new"], again["updated"], again["runs"]), (0, 0, 0))
        self.assertEqual(self.local.count(), 1)

    def test_older_cloud_copy_does_not_overwrite_newer_local_data(self):
        add(self.local, "https://x/1", ts="2026-11-30T12:00:00+00:00", description="Local newer text. Playwright.")
        add(self.cloud, "https://x/1", ts="2026-11-30T09:00:00+00:00", description="Cloud older text.")
        n = self.local.merge_from(self.cloud_path)
        self.assertEqual(n["updated"], 0)
        self.assertIn("Local newer text", self.jobs()["https://x/1"]["description"])

    # ---- the cloud file must stay far below GitHub's 100 MB (Dec 2026: 19 runs lost) ----
    def test_filtered_jobs_older_than_7_days_leave_both_databases(self):
        filtered(self.local, "https://x/old-here", 8)
        filtered(self.cloud, "https://x/old-there", 8)
        filtered(self.cloud, "https://x/recent", 6, text="full text " * 300)
        self.local.merge_from(self.cloud_path)
        rows = self.local.con.execute("SELECT url, description FROM relevance_rejects").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("https://x/recent", "full text " * 300)])

    def test_snapshot_holds_7_days_and_no_traces_of_deleted_text(self):
        filtered(self.cloud, "https://x/old", 8, text="OLDTEXT" * 900)
        filtered(self.cloud, "https://x/recent", 6, text="NEWTEXT" * 900)
        snap = os.path.join(self.dir, "s.db.gz")
        self.cloud.snapshot(snap)
        data = gzip.decompress(open(snap, "rb").read())
        self.assertNotIn(b"OLDTEXT", data)                                # not in unused pages of the file either
        self.assertIn(b"NEWTEXT" * 100, data)

    def test_snapshot_over_the_size_limit_drops_the_oldest_filtered_jobs(self):
        rnd = random.Random(1)
        for i in range(40):                                               # random text: does not pack
            filtered(self.cloud, f"https://x/{i}", 6 - i / 10, text="%x" % rnd.getrandbits(40_000))
        add(self.cloud, "https://x/job")
        snap = os.path.join(self.dir, "s.db.gz")
        self.assertGreater(self.cloud.snapshot(snap), 150_000)
        with self.assertLogs("jobhunter", "WARNING"):
            size = self.cloud.snapshot(snap, max_bytes=100_000)
        self.assertEqual(size, os.path.getsize(snap))
        self.assertLessEqual(size, 100_000)
        self.assertEqual(sync_from(snap, self.local, http=None)["new"], 1)   # real jobs are never dropped
        left = [r[0] for r in self.local.con.execute("SELECT url_key FROM relevance_rejects ORDER BY rejected_at")]
        self.assertIn("https://x/39", left)
        self.assertNotIn("https://x/0", left)
        self.assertEqual(self.cloud.con.execute("SELECT COUNT(*) FROM relevance_rejects").fetchone()[0], 40)  # a copy

    def test_file_saved_by_the_old_version_brings_each_ad_once(self):
        link = "https://de.jooble.org/away/{}?pos={}&ckey=QA"
        add(self.local, link.format(5, 1), source="jooble")
        self.cloud.con.execute("PRAGMA user_version=0")                   # saved before keys were one per ad
        for i in range(4):
            self.cloud.con.execute("INSERT INTO rejected VALUES(?)", (link.format(7, i),))
            self.cloud.con.execute("INSERT INTO relevance_rejects(url_key, title, url, rejected_at) VALUES(?, 'Koch', ?, ?)",
                                   (link.format(7, i), link.format(7, i), ago(4 - i)))
        self.cloud.con.execute("INSERT INTO jobs(url_key, title, company, url, last_seen, status) "
                               "VALUES(?, 'Other title', 'Other company', ?, ?, 'new')",
                               (link.format(5, 9), link.format(5, 9), ago(0)))
        cloud_job = self.cloud.con.execute("SELECT id FROM jobs").fetchone()["id"]
        self.cloud.con.execute("INSERT INTO aliases VALUES(?, ?)", (link.format(6, 3), cloud_job))
        self.cloud.commit()
        self.assertEqual(self.local.merge_from(self.cloud_path)["new"], 0)
        one = lambda sql: [r[0] for r in self.local.con.execute(sql)]
        self.assertEqual(one("SELECT url_key FROM rejected"), [norm_url(link.format(7, 0))])
        self.assertEqual(one("SELECT url FROM relevance_rejects"), [link.format(7, 3)])    # the newest copy
        self.assertEqual(one("SELECT url_key FROM aliases"), [norm_url(link.format(6, 0))])

    def test_merge_remembers_when_the_cloud_saved_last(self):
        self.cloud.add_run("2026-12-23T09:17:37+00:00", "2026-12-23T09:28:43+00:00", "all", False, 9, 1, "")
        self.cloud.commit()
        self.local.add_run("2026-12-24T09:00:00+00:00", "2026-12-24T09:10:00+00:00", "all", False, 9, 1, "")  # run here
        self.local.merge_from(self.cloud_path)
        self.assertEqual(self.local.meta_get("cloud_saved"), "2026-12-23T09:28:43+00:00")


class SnapshotAndSync(unittest.TestCase):
    def test_snapshot_round_trip(self):
        d = tempfile.mkdtemp()
        cloud = DB(os.path.join(d, "cloud.db"))
        add(cloud, "https://x/1")
        snap = os.path.join(d, "jobs.db.gz")
        cloud.snapshot(snap)
        cloud.con.close()
        with gzip.open(snap) as f:
            self.assertEqual(f.read(16), b"SQLite format 3\x00")
        local = DB(os.path.join(d, "local.db"))
        self.assertEqual(sync_from(snap, local, http=None)["new"], 1)
        self.assertEqual(local.count(), 1)
        local.con.close()

    def run_sync(self, url, source=None):
        cfg = {"db_path": os.path.join(tempfile.mkdtemp(), "t.db"), "sync": {"url": url}}
        out = io.StringIO()
        with redirect_stdout(out):
            main.cmd_sync(SimpleNamespace(source=source), cfg)  # must never raise: Play.bat runs it before serve
        return out.getvalue()

    def test_sync_off_without_url(self):
        self.assertIn("sync: off", self.run_sync(""))

    def test_sync_problem_is_reported_not_raised(self):
        self.assertIn("sync: skipped", self.run_sync("", source=os.path.join(tempfile.mkdtemp(), "missing.db.gz")))



class Redaction(unittest.TestCase):
    FAKE = "0a1b2c3d-1111-2222-3333-444455556666"   # a made-up Jooble-style key

    def test_keys_removed_from_error_text_even_when_cut_short(self):
        from jobhunter.core import redact
        err = (f"RetryError: HTTPSConnectionPool(host='de.jooble.org', port=443): Max retries exceeded with url: "
               f"/api/{self.FAKE} (Caused by ResponseError('too many 429 error responses'))")
        self.assertNotIn("0a1b2c3d", redact(err))
        self.assertNotIn("0a1b2c3d", redact(err[:120]))                       # the shortened form that leaked
        self.assertIn("/api/***", redact(err[:120]))
        self.assertEqual(redact("GET /search?app_id=abc123&app_key=SECRETVALUE&what=qa"),
                         "GET /search?app_id=***&app_key=***&what=qa")
        os.environ["JOOBLE_API_KEY"] = "plain-secret-value"
        try:
            self.assertEqual(redact("failed: plain-secret-value"), "failed: ***")
        finally:
            del os.environ["JOOBLE_API_KEY"]

    def test_adzuna_links_lose_the_app_id_in_parser_and_snapshot(self):
        from jobhunter.sources import SOURCES
        link = "https://www.adzuna.de/land/ad/123?se=abc&utm_medium=api&utm_source=myappid42&v=9"
        job = next(SOURCES["adzuna"].parse({"results": [{"title": "QA Engineer", "redirect_url": link}]}))
        self.assertEqual(job.url, "https://www.adzuna.de/land/ad/123?se=abc&v=9")
        d = tempfile.mkdtemp()
        db = DB(os.path.join(d, "cloud.db"))
        add(db, link)                                                     # a row saved before the fix
        db.con.execute("UPDATE jobs SET apply_url=?", (link,))
        db.commit()
        snap = os.path.join(d, "jobs.db.gz")
        db.snapshot(snap)
        db.con.close()
        self.assertNotIn(b"myappid42", gzip.decompress(open(snap, "rb").read()))

    def test_snapshot_scrubs_run_history_already_stored(self):
        d = tempfile.mkdtemp()
        db = DB(os.path.join(d, "cloud.db"))
        db.con.execute("INSERT INTO runs(started, errors) VALUES(?, ?)",       # a row saved before the fix
                       ("2026-12-01T05:42:00+00:00", f"jooble: RetryError: ... with url: /api/{self.FAKE[:19]}"))
        db.commit()
        snap = os.path.join(d, "jobs.db.gz")
        db.snapshot(snap)
        db.con.close()
        self.assertNotIn(b"0a1b2c3d", gzip.decompress(open(snap, "rb").read()))


if __name__ == "__main__":
    unittest.main()
