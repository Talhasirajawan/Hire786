"""Application pipeline from Outlook mail: the database side, the locked-down Claude call, reading the answer and
moving the cards. Offline: Claude is a fake."""
import json
import unittest

from jobhunter.core import content_key
from jobhunter.db import DB


def add_job(db, title, company="Acme GmbH", status="new", first_seen="2026-12-01T08:00:00+00:00", **cols):
    cur = db.con.execute(
        "INSERT INTO jobs(url_key, content_key, source, sources, title, company, location, url, status, first_seen, "
        "last_seen, title_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (f"https://x/{company}/{title}", content_key(company, title), "arbeitnow", "arbeitnow", title, company,
         "Berlin", f"https://x/{company}/{title}", status, first_seen, first_seen, title.lower()))
    if cols:
        db.con.execute(f"UPDATE jobs SET {', '.join(f'{k}=?' for k in cols)} WHERE id=?",
                       [*cols.values(), cur.lastrowid])
    return cur.lastrowid


def event(message_id, job_id, kind="confirmation", received="2026-12-20T10:00:00+00:00", **extra):
    return {"message_id": message_id, "job_id": job_id, "received": received, "sender": "jobs@acme.de",
            "subject": "Your application", "kind": kind, "company": "Acme GmbH", "title": "QA Engineer",
            "summary": "", "next_step": "", "event_at": "", "location": "", "contact": "", "deadline": "",
            "web_link": "", "checked_at": "2026-12-22T10:00:00+00:00", **extra}


class MailDatabase(unittest.TestCase):
    def setUp(self):
        self.db = DB(":memory:")
        self.addCleanup(self.db.con.close)

    def test_applied_at_is_stamped_once_when_a_job_reaches_applied(self):
        j = add_job(self.db, "QA Engineer")
        self.db.set_status(j, "applied")
        first = self.db.con.execute("SELECT applied_at FROM jobs WHERE id=?", (j,)).fetchone()[0]
        self.assertTrue(first)
        self.db.con.execute("UPDATE jobs SET applied_at='2026-12-01T00:00:00+00:00' WHERE id=?", (j,))
        self.db.set_status(j, "interview")
        self.assertEqual(self.db.con.execute("SELECT applied_at FROM jobs WHERE id=?", (j,)).fetchone()[0],
                         "2026-12-01T00:00:00+00:00")

    def test_moving_a_job_back_clears_applied_at(self):
        """A mistaken Mark applied, undone, must not keep the job among the applications."""
        for back in ("new", "interested"):
            j = add_job(self.db, "QA Engineer " + back)
            self.db.set_status(j, "applied")
            self.db.set_status(j, back)
            self.assertIsNone(self.db.con.execute("SELECT applied_at FROM jobs WHERE id=?", (j,)).fetchone()[0])

    def test_archiving_a_job_does_not_stamp_applied_at(self):
        j = add_job(self.db, "QA Engineer")
        self.db.set_status(j, "rejected")
        self.assertIsNone(self.db.con.execute("SELECT applied_at FROM jobs WHERE id=?", (j,)).fetchone()[0])

    def test_jobs_already_applied_get_applied_at_from_first_seen(self):
        import os
        import tempfile
        path = os.path.join(tempfile.mkdtemp(), "t.db")
        db = DB(path)
        j = add_job(db, "QA Engineer", status="interview", first_seen="2026-12-03T09:00:00+00:00")
        db.con.execute("UPDATE jobs SET applied_at=NULL")
        db.commit()
        db.con.close()
        db = DB(path)
        self.addCleanup(db.con.close)
        self.assertEqual(db.con.execute("SELECT applied_at FROM jobs WHERE id=?", (j,)).fetchone()[0],
                         "2026-12-03T09:00:00+00:00")

    def test_an_email_is_saved_once(self):
        j = add_job(self.db, "QA Engineer")
        self.assertTrue(self.db.save_mail_event(event("m1", j)))
        self.assertFalse(self.db.save_mail_event(event("m1", j, kind="rejection")))
        self.assertEqual(self.db.con.execute("SELECT kind FROM mail_events").fetchall()[0][0], "confirmation")

    def test_pipeline_has_applied_jobs_and_rejections_after_applying_but_not_jobs_archived_as_not_a_fit(self):
        applied = add_job(self.db, "QA Engineer", status="applied")
        interview = add_job(self.db, "Tester", status="interview")
        offer = add_job(self.db, "SDET", status="offer")
        turned_down = add_job(self.db, "QA Lead", status="rejected", applied_at="2026-12-02T00:00:00+00:00")
        rejected_by_mail = add_job(self.db, "QA Analyst", status="rejected")
        self.db.save_mail_event(event("m1", rejected_by_mail, kind="rejection"))
        not_a_fit = add_job(self.db, "Werkstudent QA", status="rejected")
        new = add_job(self.db, "Test Manager")
        ids = {r["id"] for r in self.db.pipeline_rows()}
        self.assertEqual(ids, {applied, interview, offer, turned_down, rejected_by_mail})
        self.assertNotIn(not_a_fit, ids)
        self.assertNotIn(new, ids)

    def test_job_alert_emails_do_not_put_a_job_in_the_pipeline(self):
        j = add_job(self.db, "QA Engineer")
        self.db.save_mail_event(event("m1", j, kind="not_application"))
        self.assertEqual(self.db.pipeline_rows(), [])

    def test_emails_are_listed_per_job_newest_first(self):
        j = add_job(self.db, "QA Engineer", status="applied")
        self.db.save_mail_event(event("m1", j, received="2026-12-10T10:00:00+00:00"))
        self.db.save_mail_event(event("m2", j, kind="interview", received="2026-12-15T10:00:00+00:00"))
        self.db.save_mail_event(event("m3", 0, kind="not_application"))
        by_job = self.db.mail_events_by_job()
        self.assertEqual([e["message_id"] for e in by_job[j]], ["m2", "m1"])
        self.assertNotIn(0, by_job)

    def test_a_merged_duplicate_keeps_its_emails(self):
        keep = add_job(self.db, "QA Engineer", company="Acme GmbH", status="applied")
        dup = add_job(self.db, "QA Engineer", company="Acme", status="new",
                      description="We test web apps with Playwright and Cypress. " * 5)
        self.db.con.execute("UPDATE jobs SET description=(SELECT description FROM jobs WHERE id=?) WHERE id=?",
                            (dup, keep))
        self.db.save_mail_event(event("m1", dup))
        self.assertEqual(self.db.merge_duplicates(), 1)
        self.assertEqual(self.db.con.execute("SELECT job_id FROM mail_events").fetchone()[0], keep)

    def test_clear_empties_the_emails_too(self):
        j = add_job(self.db, "QA Engineer")
        self.db.save_mail_event(event("m1", j))
        self.db.clear()
        self.assertEqual(self.db.con.execute("SELECT COUNT(*) FROM mail_events").fetchone()[0], 0)

    def test_an_email_job_finds_the_stored_job_by_company_and_title(self):
        j = add_job(self.db, "QA Engineer", company="Acme GmbH")
        self.assertEqual(self.db.add_email_job("Acme GmbH", "QA Engineer", "https://outlook.live.com/m1", "m1",
                                               "2026-12-22T10:00:00+00:00"), j)

    def test_an_email_about_an_unknown_job_creates_one(self):
        j = self.db.add_email_job("Neu GmbH", "Software Tester", "https://outlook.live.com/m1", "m1",
                                  "2026-12-22T10:00:00+00:00")
        row = self.db.con.execute("SELECT source, sources, company, title, url FROM jobs WHERE id=?", (j,)).fetchone()
        self.assertEqual(tuple(row), ("email", "email", "Neu GmbH", "Software Tester", "https://outlook.live.com/m1"))


class LockedDownCall(unittest.TestCase):
    """The mail call needs the claude.ai connectors, which load only with the user's settings: no --strict-mcp-config,
    no --setting-sources. It is locked down instead: dontAsk, no hooks, no built-in tools, write tools denied."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        d = Path(tempfile.mkdtemp())
        (d / "schema.json").write_text("{}", encoding="utf-8")
        (d / "system.md").write_text("x", encoding="utf-8")
        self.schema, self.system = d / "schema.json", d / "system.md"

    def test_connectors_mode_keeps_the_users_connectors_but_runs_nothing_else(self):
        from jobhunter.applier import claude
        cmd = claude.command("haiku", "low", self.schema, self.system, allowed_tools=["mcp__a__read"],
                             connectors=True, disallowed_tools=["mcp__a__send", "mcp__plugin_*"])
        self.assertNotIn("--strict-mcp-config", cmd)
        self.assertNotIn("--setting-sources", cmd)
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "dontAsk")
        self.assertEqual(json.loads(cmd[cmd.index("--settings") + 1]), {"disableAllHooks": True})
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertEqual(cmd[cmd.index("--allowedTools") + 1], "mcp__a__read")
        self.assertEqual(cmd[cmd.index("--disallowedTools") + 1], "mcp__a__send,mcp__plugin_*")
        self.assertIn("--no-session-persistence", cmd)

    def test_the_applier_call_stays_isolated(self):
        from jobhunter.applier import claude
        cmd = claude.command("opus", "high", self.schema, self.system)
        self.assertIn("--strict-mcp-config", cmd)
        self.assertEqual(cmd[cmd.index("--setting-sources") + 1], "")
        self.assertNotIn("--permission-mode", cmd)
        self.assertNotIn("--disallowedTools", cmd)


def mail(msg_id, kind, job_id=0, received="2026-12-20T10:00:00Z", company="Acme GmbH", title="QA Engineer", **extra):
    return {"id": msg_id, "received": received, "sender": "jobs@acme.de", "subject": f"About your application ({kind})",
            "web_link": f"https://outlook.live.com/mail/{msg_id}", "kind": kind, "job_id": job_id, "company": company,
            "title": title, "summary": "", "next_step": "", "event_at": "", "location": "", "contact": "",
            "deadline": "", **extra}


class FakeMail:
    """Stands in for claude.run: records each call and answers with `emails` (or raises / reports `error`)."""

    def __init__(self, emails=(), error="", raises=None):
        self.emails, self.error, self.raises, self.calls = list(emails), error, raises, []

    def __call__(self, stdin, **kw):
        self.calls.append({"request": json.loads(stdin), **kw})
        if self.raises:
            raise self.raises
        return {"content": {"emails": self.emails, "error": self.error}, "usage": {}, "cost_usd": 0}


CFG = {"mail": {"enabled": True, "model": "haiku", "since": "2026-12-01", "overlap_hours": 24}}
NOW = "2026-12-22T15:00:00+00:00"


class ReadingTheAnswer(unittest.TestCase):
    def test_unknown_kinds_and_emails_without_an_id_are_dropped(self):
        from jobhunter import mailwatch
        out = mailwatch.parse({"emails": [mail("m1", "interview"), mail("", "interview"), mail("m3", "party")]}, {1})
        self.assertEqual([e["message_id"] for e in out], ["m1"])

    def test_a_job_id_claude_was_not_given_counts_as_no_job(self):
        from jobhunter import mailwatch
        out = mailwatch.parse({"emails": [mail("m1", "rejection", job_id=99), mail("m2", "offer", job_id=7)]}, {7})
        self.assertEqual([e["job_id"] for e in out], [0, 7])

    def test_long_texts_are_cut(self):
        from jobhunter import mailwatch
        out = mailwatch.parse({"emails": [mail("m1", "update", summary="x" * 1000)]}, set())
        self.assertLessEqual(len(out[0]["summary"]), 300)


class MovingTheCards(unittest.TestCase):
    def setUp(self):
        self.db = DB(":memory:")
        self.addCleanup(self.db.con.close)

    def status(self, job_id):
        return self.db.con.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()[0]

    def test_a_confirmation_marks_a_job_applied_from_the_day_of_the_email(self):
        from jobhunter import mailwatch
        j = add_job(self.db, "QA Engineer")
        mailwatch.apply(self.db, mailwatch.parse({"emails": [mail("m1", "confirmation", j)]}, {j}), NOW)
        self.assertEqual(self.status(j), "applied")
        self.assertEqual(self.db.con.execute("SELECT applied_at FROM jobs WHERE id=?", (j,)).fetchone()[0],
                         "2026-12-20T10:00:00Z")

    def test_interview_offer_and_rejection_move_the_card(self):
        from jobhunter import mailwatch
        a, b, c = (add_job(self.db, t, status="applied") for t in ("QA Engineer", "Tester", "SDET"))
        emails = [mail("m1", "assessment", a), mail("m2", "offer", b), mail("m3", "rejection", c)]
        result = mailwatch.apply(self.db, mailwatch.parse({"emails": emails}, {a, b, c}), NOW)
        self.assertEqual([self.status(x) for x in (a, b, c)], ["interview", "offer", "rejected"])
        self.assertEqual(result["moved"], 3)

    def test_emails_count_oldest_first_and_an_offer_never_goes_back(self):
        from jobhunter import mailwatch
        j = add_job(self.db, "QA Engineer", status="applied")
        emails = [mail("m2", "interview", j, received="2026-12-21T10:00:00Z"),
                  mail("m1", "offer", j, received="2026-12-19T10:00:00Z")]
        mailwatch.apply(self.db, mailwatch.parse({"emails": emails}, {j}), NOW)
        self.assertEqual(self.status(j), "offer")

    def test_a_rejection_after_an_interview_archives_the_job(self):
        from jobhunter import mailwatch
        j = add_job(self.db, "QA Engineer", status="applied")
        emails = [mail("m1", "interview", j, received="2026-12-10T10:00:00Z"),
                  mail("m2", "rejection", j, received="2026-12-18T10:00:00Z")]
        mailwatch.apply(self.db, mailwatch.parse({"emails": emails}, {j}), NOW)
        self.assertEqual(self.status(j), "rejected")
        self.assertIn(j, {r["id"] for r in self.db.pipeline_rows()})

    def test_a_reply_about_an_application_made_elsewhere_gets_its_own_card(self):
        from jobhunter import mailwatch
        result = mailwatch.apply(self.db, mailwatch.parse(
            {"emails": [mail("m1", "confirmation", company="Neu GmbH", title="Software Tester")]}, set()), NOW)
        row = self.db.con.execute("SELECT id, source, status FROM jobs").fetchone()
        self.assertEqual((row["source"], row["status"]), ("email", "applied"))
        self.assertEqual(result["created"], 1)
        self.assertEqual(self.db.con.execute("SELECT job_id FROM mail_events").fetchone()[0], row["id"])

    def test_a_reply_finds_the_stored_job_when_claude_gave_no_id(self):
        from jobhunter import mailwatch
        j = add_job(self.db, "QA Engineer", company="Acme GmbH")
        result = mailwatch.apply(self.db, mailwatch.parse({"emails": [mail("m1", "confirmation")]}, set()), NOW)
        self.assertEqual((self.status(j), result["created"]), ("applied", 0))

    def test_a_reply_naming_no_role_goes_to_the_one_application_at_that_employer(self):
        from jobhunter import mailwatch
        add_job(self.db, "Tester", company="Acme GmbH")  # never applied: not the one
        j = add_job(self.db, "QA Engineer", company="Acme GmbH", status="applied")
        mailwatch.apply(self.db, mailwatch.parse({"emails": [mail("m1", "interview", company="ACME", title="")]},
                                                 set()), NOW)
        self.assertEqual(self.db.con.execute("SELECT job_id FROM mail_events").fetchone()[0], j)
        self.assertEqual(self.status(j), "interview")

    def test_a_reply_naming_no_role_stays_unmatched_when_two_applications_fit(self):
        from jobhunter import mailwatch
        add_job(self.db, "QA Engineer Mobile", company="Acme GmbH", status="applied")
        add_job(self.db, "QA Engineer Backend", company="Acme GmbH", status="applied")
        result = mailwatch.apply(self.db, mailwatch.parse(
            {"emails": [mail("m1", "confirmation", company="Acme GmbH", title="")]}, set()), NOW)
        self.assertEqual(self.db.con.execute("SELECT job_id FROM mail_events").fetchone()[0], 0)
        self.assertEqual(result["created"], 0)

    def test_a_reply_naming_no_role_from_an_employer_without_applications_gets_a_card(self):
        from jobhunter import mailwatch
        add_job(self.db, "Tester", company="Neu GmbH")  # in the database, never applied
        result = mailwatch.apply(self.db, mailwatch.parse(
            {"emails": [mail("m1", "confirmation", company="Neu GmbH", title="")]}, set()), NOW)
        row = self.db.con.execute("SELECT id, title, status FROM jobs WHERE source='email'").fetchone()
        self.assertEqual((row["title"], row["status"], result["created"]), ("", "applied", 1))

    def test_a_reply_naming_no_employer_stays_unmatched(self):
        from jobhunter import mailwatch
        result = mailwatch.apply(self.db, mailwatch.parse(
            {"emails": [mail("m1", "confirmation", company="", title="")]}, set()), NOW)
        self.assertEqual((result["emails"], result["created"]), (1, 0))
        self.assertEqual([e["message_id"] for e in self.db.unmatched_mail()], ["m1"])

    def test_unmatched_replies_are_tried_again_on_the_next_check(self):
        from jobhunter import mailwatch
        a = add_job(self.db, "QA Engineer Mobile", company="Acme GmbH", status="applied")
        b = add_job(self.db, "QA Engineer Backend", company="Acme GmbH", status="applied")
        mailwatch.apply(self.db, mailwatch.parse(
            {"emails": [mail("m1", "rejection", company="Acme GmbH", title="")]}, set()), NOW)
        self.db.set_status(b, "rejected")  # the user archived one: now only one application fits
        self.db.con.execute("UPDATE jobs SET applied_at=NULL WHERE id=?", (b,))
        result = mailwatch.rematch(self.db, NOW)
        self.assertEqual(self.db.con.execute("SELECT job_id FROM mail_events").fetchone()[0], a)
        self.assertEqual((self.status(a), result["moved"]), ("rejected", 1))

    def test_job_alerts_are_kept_but_make_no_card(self):
        from jobhunter import mailwatch
        mailwatch.apply(self.db, mailwatch.parse({"emails": [mail("m1", "not_application", company="LinkedIn",
                                                                   title="20 new QA jobs")]}, set()), NOW)
        self.assertEqual(self.db.con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)
        self.assertEqual(self.db.con.execute("SELECT job_id FROM mail_events").fetchone()[0], 0)

    def test_an_email_read_twice_changes_nothing_the_second_time(self):
        from jobhunter import mailwatch
        j = add_job(self.db, "QA Engineer", status="applied")
        emails = mailwatch.parse({"emails": [mail("m1", "interview", j)]}, {j})
        mailwatch.apply(self.db, emails, NOW)
        self.db.set_status(j, "applied")  # the user moved it back by hand
        result = mailwatch.apply(self.db, emails, NOW)
        self.assertEqual((self.status(j), result["emails"], result["moved"]), ("applied", 0, 0))


class Checking(unittest.TestCase):
    def setUp(self):
        self.db = DB(":memory:")
        self.addCleanup(self.db.con.close)

    def test_the_call_gets_only_the_outlook_read_tools_and_every_write_tool_is_denied(self):
        from jobhunter import mailwatch
        fake = FakeMail()
        mailwatch.check(self.db, CFG, claude_run=fake, now=NOW)
        kw = fake.calls[0]
        self.assertTrue(kw["connectors"])
        self.assertEqual(sorted(t.split("__")[-1] for t in kw["allowed_tools"]),
                         ["outlook_calendar_search", "outlook_email_search", "read_resource"])
        for tool in ("outlook_send_mail", "outlook_send_draft", "outlook_forward_mail", "outlook_batch_delete_messages",
                     "outlook_trash_thread", "outlook_create_reply_draft", "outlook_create_event"):
            self.assertIn("mcp__claude_ai_Microsoft_365__" + tool, kw["disallowed_tools"])
        self.assertIn("mcp__plugin_*", kw["disallowed_tools"])
        self.assertEqual(kw["model"], "haiku")

    def test_the_request_lists_the_applications_without_their_ads(self):
        from jobhunter import mailwatch
        j = add_job(self.db, "QA Engineer", status="applied", description="Long ad text")
        add_job(self.db, "Werkstudent", status="new")
        fake = FakeMail()
        mailwatch.check(self.db, CFG, claude_run=fake, now=NOW)
        req = fake.calls[0]["request"]
        self.assertEqual(req["applications"], [{"id": j, "company": "Acme GmbH", "title": "QA Engineer",
                                                "status": "applied"}])
        self.assertEqual(req["since"], "2026-12-01T00:00:00+00:00")

    def test_a_good_check_moves_the_start_of_the_next_one_with_a_day_of_overlap(self):
        from jobhunter import mailwatch
        fake = FakeMail()
        out = mailwatch.check(self.db, CFG, claude_run=fake, now=NOW)
        self.assertEqual(out["error"], "")
        self.assertEqual(self.db.meta_get("mail:since"), NOW)
        mailwatch.check(self.db, CFG, claude_run=fake, now="2026-12-22T17:00:00+00:00")
        self.assertEqual(fake.calls[1]["request"]["since"], "2026-12-21T15:00:00+00:00")

    def test_a_failed_check_keeps_the_start_and_says_why(self):
        from jobhunter import mailwatch
        from jobhunter.applier.claude import ClaudeError
        out = mailwatch.check(self.db, CFG, claude_run=FakeMail(raises=ClaudeError("Claude failed: usage limit")),
                              now=NOW)
        self.assertIn("usage limit", out["error"])
        self.assertIsNone(self.db.meta_get("mail:since"))
        self.assertIn("usage limit", self.db.meta_get("mail:error"))
        out = mailwatch.check(self.db, CFG, claude_run=FakeMail(error="Outlook tools are not available"), now=NOW)
        self.assertIn("Outlook tools are not available", out["error"])
        self.assertIsNone(self.db.meta_get("mail:since"))

    def test_an_error_field_that_only_looks_empty_is_no_error(self):
        from jobhunter import mailwatch
        j = add_job(self.db, "QA Engineer", status="applied")
        for empty in ('""', "''", " none ", "null", "N/A"):
            self.db.con.execute("DELETE FROM mail_events")
            self.db.con.execute("DELETE FROM meta")
            out = mailwatch.check(self.db, CFG, claude_run=FakeMail([mail("m1", "interview", j)], error=empty), now=NOW)
            self.assertEqual((out["error"], out["emails"]), ("", 1), empty)
            self.assertEqual(self.db.meta_get("mail:since"), NOW)

    def test_emails_found_before_a_search_failed_are_kept_but_the_next_check_reads_them_again(self):
        from jobhunter import mailwatch
        j = add_job(self.db, "QA Engineer", status="applied")
        out = mailwatch.check(self.db, CFG, claude_run=FakeMail([mail("m1", "interview", j)],
                                                                error="the second search page failed"), now=NOW)
        self.assertIn("second search page failed", out["error"])
        self.assertEqual(out["emails"], 1)
        self.assertEqual(self.db.con.execute("SELECT status FROM jobs WHERE id=?", (j,)).fetchone()[0], "interview")
        self.assertIsNone(self.db.meta_get("mail:since"))

    def test_a_check_saves_the_emails_and_reports_what_moved(self):
        from jobhunter import mailwatch
        j = add_job(self.db, "QA Engineer", status="applied")
        out = mailwatch.check(self.db, CFG, claude_run=FakeMail([mail("m1", "interview", j,
                                                                      event_at="2027-01-07T14:00:00+01:00")]), now=NOW)
        self.assertEqual((out["emails"], out["moved"], out["created"]), (1, 1, 0))
        self.assertEqual(self.db.mail_events_by_job()[j][0]["event_at"], "2027-01-07T14:00:00+01:00")
        self.assertEqual(self.db.meta_get("mail:error"), "")


if __name__ == "__main__":
    unittest.main()
