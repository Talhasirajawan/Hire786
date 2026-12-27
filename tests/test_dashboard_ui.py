"""The dashboard page in a real browser (headless Edge, a server on a temporary database): the job tile, the side
panel, filters, Undo, page tabs. Skipped when Edge or Playwright is not installed."""
import datetime as dt
import json
import re
import socket
import unittest
from pathlib import Path

from tests import test_web
from tests.test_applier import EXPERIENCE, PERSONAL, PROFILE_DATA
from tests.test_applier_browser import HAVE_BROWSER

NOW = dt.datetime.now(dt.timezone.utc)
LOCAL_NOON_YESTERDAY = (dt.datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
                        - dt.timedelta(days=1)).astimezone(dt.timezone.utc)
OK = {"english_ok": 1, "ai_qa": "yes", "ai_german": "none", "score": 60}


def iso(when):
    return when.isoformat(timespec="seconds")


class ServerQueueTest(unittest.TestCase):
    def test_many_connections_at_once_wait_instead_of_failing(self):
        """Two dashboard tabs open more connections than Python's default queue of 5 holds; Windows refuses the rest."""
        web = test_web.DashboardTest("test_page_and_static_files")
        web.setUp()
        port = web.srv.server_address[1]
        web.srv.shutdown()  # nobody takes the connections: all of them have to wait in the queue
        waiting = []
        try:
            for _ in range(30):
                waiting.append(socket.create_connection(("127.0.0.1", port), timeout=5))
        finally:
            for s in waiting:
                s.close()
            test_web.pipeline.SOURCES = web.old_sources
            web.srv.server_close()


@unittest.skipUnless(HAVE_BROWSER, "Edge and Playwright not installed")
class PageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.web = test_web.DashboardTest("test_page_and_static_files")
        cls.web.setUp()
        cls.addClassCleanup(cls.web.tearDown)
        cls.ids = cls.web.add_jobs([
            ("Five days old", {**OK, "posted": iso(NOW - dt.timedelta(days=5)), "ai_fit": 90}),
            ("Fresh job", {**OK, "posted": iso(NOW), "ai_fit": 50, "ai_reason": "Playwright and API tests. " * 12}),
            ("Yesterday job", {**OK, "posted": iso(LOCAL_NOON_YESTERDAY), "ai_fit": 70}),
            ("Already applied", {**OK, "posted": iso(NOW), "status": "applied", "applied_at": iso(NOW)}),
            ("Nameless", {"title": "", "status": "applied", "sources": "email", "applied_at": iso(NOW)}),
            ("Sent some day", {**OK, "posted": iso(NOW - dt.timedelta(days=9)), "status": "applied", "applied_at": ""}),
            ("Interview soon", {**OK, "posted": iso(NOW - dt.timedelta(days=9)), "status": "interview", "applied_at": iso(NOW)}),
        ])
        cls.call = (dt.datetime.now().astimezone() + dt.timedelta(days=5)).replace(hour=15, minute=0, second=0, microsecond=0)
        db = test_web.DB(test_web.os.path.join(cls.web.dir, "t.db"))
        for n, mail in enumerate((
                {"kind": "interview", "subject": "Your interview", "event_at": cls.call.isoformat(), "contact": "Anna (HR)",
                 "location": "Teams (https://teams.example/short)", "link": "https://teams.example/join/1?a=b"},
                {"kind": "update", "subject": "One more form", "next_step": "Fill in the consent form",
                 "deadline": (dt.date.today() + dt.timedelta(days=2)).isoformat(), "link": "https://form.example/1"},
                {"kind": "my_reply", "subject": "Re: Your interview"})):
            db.save_mail_event({"message_id": f"mail{n}", "job_id": cls.ids["Interview soon"], "sender": "hr@firm.example",
                                "received": iso(NOW - dt.timedelta(hours=9 - n) if n < 2 else NOW - dt.timedelta(days=1)), **mail})
        db.commit()
        db.con.close()
        play = sync_playwright().start()
        cls.addClassCleanup(play.stop)
        cls.browser = play.chromium.launch(channel="msedge", headless=True)
        cls.addClassCleanup(cls.browser.close)

    def open(self, width=1672, height=892, stored=None):
        ctx = self.browser.new_context(viewport={"width": width, "height": height})
        self.addCleanup(ctx.close)
        page = ctx.new_page()
        page.set_default_timeout(8000)
        self.errors = []
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        for k, v in (stored or {}).items():
            page.add_init_script(f"localStorage.setItem({k!r}, {v!r})")
        page.goto(self.web.base)
        return page

    def open_with(self, answers, **size):
        """The page with these answers from the server: {address: body}."""
        page = self.open(**size)
        for path, body in answers.items():
            self.answer(page, path, body)
        page.reload()
        page.wait_for_selector(".tile.job")
        page.wait_for_load_state("networkidle")
        return page

    def tile(self, page, title):
        return page.locator(".tile.job", has=page.locator(".tile-title", has_text=title))

    def test_newest_jobs_first_with_the_two_main_buttons(self):
        page = self.open()
        page.wait_for_selector(".tile.job")
        titles = page.locator("#jlist .tile-title").all_inner_texts()
        self.assertEqual([t for t in titles if t in self.ids], ["Fresh job", "Yesterday job", "Five days old"])
        self.assertEqual(page.locator("#jlist .day").all_inner_texts()[:3], ["Today", "Yesterday", "Last 7 days"])
        heat = {t: self.tile(page, t).locator(".age").get_attribute("class") for t in ("Fresh job", "Five days old")}
        self.assertEqual(heat, {"Fresh job": "age now", "Five days old": "age mild"})
        buttons = self.tile(page, "Fresh job").locator(".tile-actions > .btn")
        self.assertEqual(buttons.all_inner_texts()[:2], ["Generate application", "Open posting"])
        self.assertIn("primary", buttons.nth(0).get_attribute("class"))
        self.assertEqual(buttons.nth(1).get_attribute("target"), "_blank")
        self.assertEqual(page.locator("#panel h2").inner_text(), "Fresh job")  # the first job is open beside the list
        self.assertIn("German not needed (AI)", page.locator("#panel .lines").inner_text())  # agrees with the tag
        self.assertEqual(self.errors, [])

    def test_every_move_is_a_button_beside_open_posting(self):
        """Save, Mark applied and Not a fit right on the tile, in one row with the two main buttons."""
        for width, closed in ((1280, "true"), (1280, "false"), (1672, "true"), (1672, "false")):  # one or two columns
            with self.subTest(width=width, closed=closed):
                page = self.open(width=width, stored={"hiretron.panelClosed": closed})
                page.wait_for_selector(".tile.job")
                self.tiles(page)
                buttons = self.tile(page, "Fresh job").locator(".tile-actions > .btn")
                self.assertEqual(buttons.all_inner_texts(),
                                 ["Generate application", "Open posting", "Save", "Mark applied", "Not a fit"])
                places = [buttons.nth(i).bounding_box() for i in range(5)]
                self.assertEqual(len({(p["y"], p["height"]) for p in places}), 1)
                self.assertLess(places[2]["x"] - places[1]["x"] - places[1]["width"], 12)  # next to it
        self.tile(page, "Yesterday job").get_by_role("button", name="Mark applied").click()
        page.get_by_role("button", name="Undo").click()
        page.click('[data-list="all"]')
        self.tile(page, "Already applied").wait_for()
        self.assertEqual(self.tile(page, "Already applied").locator(".tile-actions > .btn").all_inner_texts(),
                         ["Open posting", "Interview", "Rejected", "Not applied"])  # nothing left to apply to
        self.assertEqual(self.errors, [])

    def test_the_moves_are_in_the_side_panel_only_without_the_card_beside_it(self):
        moves = ["Save", "Mark applied", "Not a fit"]
        shown = lambda p: [t for t in p.locator("#panel .btn:visible").all_inner_texts()  # noqa: E731
                           if t in moves + ["Interview", "Rejected", "Not applied"]]
        page = self.open()
        page.locator("#panel h2").wait_for()  # the first job is open beside the list
        self.assertEqual(shown(page), [])
        self.assertEqual([t for t in page.locator("#panel .btn:visible").all_inner_texts() if t],
                         ["Generate application", "Open posting"])
        page.click('[data-view="pipeline"]')  # its cards have no buttons
        page.locator(".tile.pl", has_text="Already applied").click()
        page.locator("#panel h2", has_text="Already applied").wait_for()
        self.assertEqual(shown(page), ["Interview", "Rejected", "Not applied"])
        page = self.open(width=1000)  # the panel covers the list
        self.tile(page, "Fresh job").locator(".tile-title").click()
        page.locator("#panel h2", has_text="Fresh job").wait_for()
        self.assertEqual(shown(page), moves)
        self.assertEqual(self.errors, [])

    def test_a_page_opened_before_an_update_offers_to_reload(self):
        page = self.open()
        page.wait_for_selector(".tile.job")
        reload = page.get_by_role("button", name="New version: reload")
        self.assertFalse(reload.is_visible())
        page.evaluate("window.fromBefore = true")
        with test_web.mock.patch("jobhunter.web.page_version", return_value="newer"):
            page.click('[data-view="pipeline"]')  # any answer of the server tells it
            reload.wait_for()
            reload.click()
            page.wait_for_function("!window.fromBefore")
            page.wait_for_selector(".tile")
            self.assertFalse(reload.is_visible())
        self.assertEqual(self.errors, [])

    def tiles(self, page):
        """Place of every job tile, its buttons and the day headings, once the page has settled."""
        return page.evaluate("""() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => {
            const box = e => { const r = e.getBoundingClientRect(); return {x: Math.round(r.left), y: Math.round(r.top),
                                                                           w: Math.round(r.width), h: Math.round(r.height)}; };
            const all = s => [...document.querySelectorAll('#jlist ' + s)].map(box);
            done({tile: all('.tile.job'), buttons: all('.tile-actions'), day: all('.day'),
                  list: box(document.querySelector('#jlist'))});
        })))""")

    def columns(self, page):
        return len({t["x"] for t in self.tiles(page)["tile"]})

    def test_two_tiles_side_by_side_while_no_job_is_open(self):
        for width, columns in ((2560, 2), (1672, 2), (1280, 2), (1000, 1), (420, 1)):
            with self.subTest(width=width):
                page = self.open(width=width, stored={"hiretron.panelClosed": "true", "hiretron.jobList": '"all"'})
                page.wait_for_selector(".tile.job")
                at = self.tiles(page)
                self.assertEqual(self.columns(page), columns)
                self.assertEqual({d["w"] for d in at["day"]}, {at["list"]["w"]})  # headings go across both columns
                self.assertLessEqual(max(t["x"] + t["w"] for t in at["tile"]), at["list"]["x"] + at["list"]["w"] + 1)
                self.assertTrue(page.evaluate("""() => [...document.querySelectorAll('#jlist .tile-actions .btn')].every(
                    b => b.getBoundingClientRect().right <= b.closest('.tile').getBoundingClientRect().right - 8
                         && b.scrollWidth <= b.clientWidth + 1)"""))  # no button cut off or outside its tile
                if columns == 2:
                    (left, right), (b1, b2) = at["tile"][:2], at["buttons"][:2]
                    self.assertEqual((left["y"], left["h"]), (right["y"], right["h"]))
                    self.assertLess(left["x"], right["x"])  # newest first, left to right
                    self.assertEqual((b1["y"], b1["h"]), (b2["y"], b2["h"]))

    def test_one_column_beside_an_open_job_and_the_clicked_tile_stays_in_place(self):
        page = self.open(width=1920, height=420, stored={"hiretron.panelClosed": "true", "hiretron.jobList": '"all"'})
        page.wait_for_selector(".tile.job")
        tile = self.tile(page, "Five days old")
        tile.scroll_into_view_if_needed()
        self.tiles(page)
        before = tile.bounding_box()["y"]
        tile.locator(".tile-title").click()
        page.wait_for_selector("#panel h2")
        self.assertEqual(self.columns(page), 1)
        self.assertAlmostEqual(tile.bounding_box()["y"], before, delta=2)
        page.locator("#panel").get_by_role("button", name="Close").click()
        self.assertEqual(self.columns(page), 2)
        self.assertAlmostEqual(tile.bounding_box()["y"], before, delta=2)
        self.assertEqual(self.errors, [])

    def test_a_job_you_applied_to_has_no_orange_button(self):
        page = self.open()
        page.click('[data-list="all"]')
        self.tile(page, "Already applied").wait_for()
        self.assertEqual(self.tile(page, "Already applied").locator(".ai-app-btn").count(), 0)
        self.tile(page, "Already applied").locator(".tile-title").click()
        page.locator("#panel h2", has_text="Already applied").wait_for()
        self.assertNotIn("primary", page.locator("#panel .ai-app-btn").get_attribute("class"))
        self.assertIn("primary", self.tile(page, "Fresh job").locator(".ai-app-btn").get_attribute("class"))
        self.assertEqual(self.tile(page, "Role not named in the email").count(), 1)
        self.assertEqual(page.get_by_text("Untitled job").count(), 0)

    def test_a_job_marked_applied_is_in_the_applied_list_at_once(self):
        page = self.open()
        tab, tile = page.locator('[data-list="sent"]'), self.tile(page, "Yesterday job")
        tile.wait_for()
        self.assertEqual(tab.inner_text(), "Applied4")
        tile.get_by_role("button", name="Mark applied").click()
        tile.wait_for(state="detached")
        tab.locator(".n", has_text="5").wait_for()
        tab.click()
        tile.wait_for()
        self.assertEqual(page.locator("#jlist .tile-title").first.inner_text(), "Yesterday job")  # newest application first
        self.assertEqual(page.locator("#jlist .day").all_inner_texts(), ["Today", "Day unknown"])
        self.assertEqual(tile.locator(".age").inner_text().split(), ["Today", "applied"])  # not the age of the ad
        self.assertEqual(self.tile(page, "Interview soon").locator(".chip", has_text="Interview").count(), 1)
        tile.get_by_role("button", name="Not applied").click()
        tile.wait_for(state="detached")
        tab.locator(".n", has_text="4").wait_for()
        self.assertEqual(self.errors, [])

    def test_every_card_says_where_the_job_is_listed(self):
        """All portals, first the one Open posting opens; a job added by link: that website."""
        db = test_web.DB(test_web.os.path.join(self.web.dir, "t.db"))
        self.addCleanup(db.con.close)
        rows = {"Fresh job": ("https://www.linkedin.com/jobs/view/1", "jooble,stepstone,linkedin,manual"),
                "Yesterday job": ("https://www.arbeitsagentur.de/jobsuche/1", "adzuna,bundesagentur"),
                "Five days old": ("https://www.acme.example/jobs/1", "manual"),
                "Interview soon": ("https://de.jooble.org/jdp/1", "jooble")}
        for title, new in rows.items():
            old = tuple(db.con.execute("SELECT url, sources FROM jobs WHERE id=?", (self.ids[title],)).fetchone())
            db.con.execute("UPDATE jobs SET url=?, sources=? WHERE id=?", (*new, self.ids[title]))
            self.addCleanup(lambda o=old, i=self.ids[title]: (
                db.con.execute("UPDATE jobs SET url=?, sources=? WHERE id=?", (*o, i)), db.commit()))
        db.commit()
        page = self.open()
        listed = lambda tile: tile.locator(".facts .listed").inner_text()  # noqa: E731
        self.assertEqual(listed(self.tile(page, "Fresh job")), "Listed on LinkedIn, Jooble, StepStone")
        self.assertEqual(listed(self.tile(page, "Yesterday job")), "Listed on Bundesagentur, Adzuna")
        self.assertEqual(listed(self.tile(page, "Five days old")), "Listed on acme.example")
        page.locator("#panel .lines", has_text="Listed on").wait_for()  # the side panel says it in the same words
        page.locator('[data-list="sent"]').click()
        self.assertEqual(listed(self.tile(page, "Role not named in the email")), "Known from an Outlook reply")
        page.click('[data-view="pipeline"]')
        self.assertEqual(listed(page.locator(".tile.pl", has_text="Interview soon")), "Listed on Jooble")
        self.assertEqual(self.errors, [])

    def test_a_second_application_to_the_same_job_is_never_an_accident(self):
        db = test_web.DB(test_web.os.path.join(self.web.dir, "t.db"))
        ad = " ".join(f"word{a}{b}" for a in "abcde" for b in "vwxyz")
        for name, title, company, status in (("a", "Zeta Tester", "Zeta GmbH", "applied"), ("b", "Zeta Tester", "Zeta AG", "new"),
                                             ("c", "Tester Zeta (m/f/d)", "Job board", "new")):
            db.con.execute("INSERT INTO jobs(url, url_key, content_key, title, company, status, applied_at, posted, first_seen, "
                           "last_seen, closed, score, english_ok, sources, description) "
                           "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 50, 1, 'x', ?)",
                           (f"https://z/{name}", f"z{name}", f"z{name}", title, company, status,
                            iso(NOW) if status == "applied" else None, iso(NOW), iso(NOW), iso(NOW), ad))
        db.commit()
        self.addCleanup(lambda: (db.con.execute("DELETE FROM jobs WHERE url LIKE 'https://z/%'"), db.commit(), db.con.close()))
        page = self.open()
        copy = self.tile(page, "Tester Zeta (m/f/d)")  # another employer name, the same ad
        self.assertEqual(copy.locator(".applied-before").inner_text(), "You applied to this job at Zeta GmbH today")
        tile = self.tile(page, "Zeta Tester")
        self.assertEqual(tile.locator(".applied-before").inner_text(), "You applied here today: Zeta Tester")
        self.assertTrue(tile.locator(".applied-before").is_visible())
        self.web.use_run("STAGE: Writing the CV", then="time.sleep(30)")
        tile.get_by_role("button", name="Generate application").click()
        note = tile.locator(".ai-app-progress")
        note.get_by_text("You applied here today: Zeta Tester").wait_for()
        tile.get_by_role("button", name="Generate application").wait_for()  # it did not start
        note.get_by_role("button", name="Apply again").click()
        tile.get_by_text("Window 1: Writing the CV").wait_for()
        tile.get_by_role("button", name="Stop generating").click()
        note.get_by_text("Stopped").wait_for()
        self.assertEqual(self.errors, [])

    def test_more_filters_is_whole_on_every_width(self):
        for width in (1672, 1200, 900, 420):
            with self.subTest(width=width):
                page = self.open(width=width)
                page.wait_for_selector(".tile.job")
                page.click("#f-more summary")
                self.assertTrue(page.evaluate("""() => {
                    const b = document.querySelector('.filters-more').getBoundingClientRect(), y = b.top + 20;
                    return b.left >= 0 && b.right <= innerWidth && [b.left + 4, b.right - 24].every(x =>
                        document.elementFromPoint(x, y)?.closest('.filters-more'));
                }"""), "part of the filter box is hidden")
                right = page.evaluate("document.querySelector('.topbar').lastElementChild.lastElementChild"
                                      ".getBoundingClientRect().right")
                self.assertLessEqual(right, width)

    def test_not_a_fit_leaves_the_list_and_undo_brings_it_back(self):
        page = self.open()
        self.tile(page, "Yesterday job").get_by_role("button", name="Not a fit").click()
        self.tile(page, "Yesterday job").wait_for(state="detached")
        self.assertEqual(self.web.get(f"/api/job?id={self.ids['Yesterday job']}")["status"], "rejected")
        page.locator("#toast-container").get_by_role("button", name="Undo").click()
        self.tile(page, "Yesterday job").wait_for()
        self.assertEqual(self.web.get(f"/api/job?id={self.ids['Yesterday job']}")["status"], "new")

    def extra_jobs(self, rows):
        """Jobs only this test sees: {title: fields}."""
        db = test_web.DB(test_web.os.path.join(self.web.dir, "t.db"))

        def remove():
            db.con.execute("DELETE FROM jobs WHERE url LIKE 'https://extra/%'")
            db.commit()
            db.con.close()
        self.addCleanup(remove)
        for n, (title, fields) in enumerate(rows.items()):
            url = f"https://extra/{n}"
            db.upsert(test_web.Job(source="arbeitnow", title=title, company=f"Extra {n}", url=url), url, f"extra{n}", iso(NOW))
            db.con.execute(f"UPDATE jobs SET {', '.join(k + '=?' for k in fields)} WHERE url=?", (*fields.values(), url))
        db.commit()

    def test_to_review_starts_with_good_and_recent_jobs(self):
        ago = lambda days: iso(NOW - dt.timedelta(days=days))  # noqa: E731
        self.extra_jobs({"Weak match": {**OK, "ai_fit": 49, "posted": ago(3)}, "Old match": {**OK, "ai_fit": 90, "posted": ago(40)},
                         "Unrated match": {"english_ok": 1, "score": 40, "posted": ago(3)}})
        page = self.open()
        seen = lambda: {t for t in page.locator("#jlist .tile-title").all_inner_texts() if t.endswith("match")}  # noqa: E731
        chips = lambda: page.locator("#f-active .chip").all_inner_texts()  # noqa: E731
        self.tile(page, "Unrated match").wait_for()
        self.assertEqual(seen(), {"Unrated match"})
        self.assertEqual([c.split("\n")[0].rstrip("✕") for c in chips()], ["Last 14 days", "Fit 50+"])
        shown, every = re.fullmatch(r"(\d+) of (\d+) jobs", page.locator("#jcount").inner_text()).groups()
        self.assertIn(shown, page.locator('[data-list="new"]').inner_text())
        page.locator("#f-active .chip", has_text="Fit 50+").click()  # one click opens a filter
        self.tile(page, "Weak match").wait_for()
        self.assertEqual(seen(), {"Unrated match", "Weak match"})
        page.locator("#f-active .chip", has_text="Last 14 days").click()
        self.tile(page, "Old match").wait_for()
        self.assertEqual((page.locator("#jcount").inner_text(), chips()), (f"{every} jobs", []))
        page.select_option("#f-fit", "50")
        self.tile(page, "Weak match").wait_for(state="detached")
        page.click('[data-list="all"]')  # the other lists start with everything
        self.tile(page, "Weak match").wait_for()
        self.assertEqual((page.input_value("#f-fit"), page.input_value("#f-days")), ("0", "0"))
        self.assertEqual(self.errors, [])

    def test_to_review_done_offers_the_rest(self):
        self.extra_jobs({"Weak match": {**OK, "ai_fit": 20, "posted": iso(NOW)}})
        page = self.open()
        page.wait_for_selector(".tile.job")
        page.select_option("#f-fit", "80")
        page.select_option("#f-days", "0.5")
        page.fill("#f-q", "Weak match")
        page.get_by_text("No jobs match these filters.").wait_for()
        page.fill("#f-q", "")
        answer = self.web.get("/api/jobs?status=new&english=ok&fit=50&days=14")
        self.answer(page, "**/api/jobs?*fit=50*", {**answer, "jobs": [], "total": 0, "counts": {**answer["counts"], "review": 0, "review_all": 7}})
        page.select_option("#f-fit", "50")
        page.select_option("#f-days", "14")
        page.get_by_text("Nothing left to review with a fit of 50 or more from the last 14 days.").wait_for()
        page.get_by_role("button", name="Show the other 7").click()
        self.tile(page, "Weak match").wait_for()
        self.assertEqual(self.errors, [])

    def test_a_filter_shows_as_a_chip_and_clears(self):
        page = self.open()
        page.wait_for_selector(".tile.job")
        page.fill("#f-q", "Five days")
        page.select_option("#f-days", "7")
        self.tile(page, "Fresh job").wait_for(state="detached")
        self.assertEqual(self.tile(page, "Five days old").count(), 1)
        page.locator("#f-active").get_by_role("button", name="Clear all").click()
        self.tile(page, "Fresh job").wait_for()
        self.assertEqual(page.input_value("#f-q"), "")

    def answer(self, page, path, *bodies):
        """The server's answers for one address, in order (the last one repeats). Returns what the page sent."""
        sent, left = [], list(bodies)

        def handle(route):
            sent.append(route.request.post_data_json)
            route.fulfill(json=left.pop(0) if len(left) > 1 else left[0])
        page.route(path, handle)
        return sent

    def test_generate_application_from_start_to_submitted(self):
        page, jid = self.open(), self.ids["Fresh job"]
        sent = self.answer(page, "**/api/job/generate", {"started": True, "window": 1})
        run = {"found": True, "running": True, "window": 1, "started": iso(NOW)}
        ready = {"message": "Filled", "filled": [], "left": [], "files": []}
        self.answer(page, "**/api/job/generate/status?*",
                    {**run, "state": "working", "stage": "Writing the CV"}, {**run, "state": "ready", "ready": ready},
                    {**run, "running": False, "exit_code": 0, "state": "sent", "ready": ready})
        tile, panel = self.tile(page, "Fresh job"), page.locator("#panel")
        tile.get_by_role("button", name="Generate application").click()
        tile.get_by_role("button", name="Stop generating").wait_for()
        panel.get_by_role("button", name="Stop generating").wait_for()  # the same run, seen in both places
        self.assertEqual(sent[0]["id"], jid)
        tile.get_by_text("Window 1: Writing the CV").wait_for()
        tile.get_by_role("button", name="Stop waiting for Submit").wait_for()
        tile.wait_for(state="detached")  # submitted: no longer in To review
        self.assertEqual(self.errors, [])

    def generate(self, page, title, *lines, then=""):
        """Click Generate application with a fake main.py that prints these lines; the job's tile."""
        self.web.use_run(*lines, then=then)
        tile = self.tile(page, title)
        tile.get_by_role("button", name="Generate application").click()
        return tile

    def test_a_filled_application_is_still_there_after_a_reload(self):
        page, jid = self.open(), self.ids["Yesterday job"]
        tile = self.generate(page, "Yesterday job", self.web.READY, then="time.sleep(30)")
        tile.get_by_text("Window 1: Application filled").wait_for()
        page.reload()
        tile.get_by_text("Window 1: Application filled").wait_for()
        tile.get_by_role("button", name="Stop waiting for Submit").wait_for()
        tile.get_by_role("button", name="I sent it").click()
        tile.wait_for(state="detached")
        self.assertEqual(self.web.get(f"/api/job?id={jid}")["status"], "applied")
        page.locator("#toast-container").get_by_role("button", name="Undo").click()
        tile.wait_for()
        self.assertEqual(self.web.get(f"/api/job?id={jid}")["status"], "new")
        self.assertEqual(self.errors, [])

    def test_a_run_that_ended_without_a_thank_you_asks_until_you_answer(self):
        page = self.open()
        tile = self.generate(page, "Yesterday job", self.web.READY, 'ENDED: {"how": "closed", "at": "' + iso(NOW) + '"}')
        tile.get_by_text("Did you send this application?").wait_for()
        page.reload()
        tile.get_by_text("Did you send this application?").wait_for()
        note = tile.locator(".ai-app-progress")
        self.assertEqual(note.locator(".btn").all_inner_texts(), ["Yes, I sent it", "No, resume it"])
        note.get_by_role("button", name="Dismiss").click()
        note.wait_for(state="detached")
        page.reload()
        tile.wait_for()
        self.assertEqual(note.count(), 0)
        self.assertEqual(self.errors, [])

    def test_a_failed_run_says_why_and_can_be_tried_again(self):
        page = self.open()
        tile = self.generate(page, "Yesterday job", "STAGE: Reading the job ad",
                             'ENDED: {"how": "error", "message": "Claude: usage limit reached"}', then="sys.exit(1)")
        tile.get_by_text("Claude: usage limit reached").wait_for()
        page.reload()
        tile.get_by_text("Claude: usage limit reached").wait_for()
        self.web.use_run('ENDED: {"how": "stopped"}', then="print(sys.argv)")
        tile.get_by_role("button", name="Try again").click()
        tile.get_by_text("Stopped").wait_for()
        log = self.web.log_of(self.ids["Yesterday job"])
        self.assertIn("--auto", log)
        self.assertNotIn("--resume", log)  # it failed before there was a CV to resume with
        self.assertEqual(self.errors, [])

    def test_the_day_you_applied_can_be_set(self):
        page = self.open()
        page.click('[data-view="pipeline"]')
        card = page.locator(".tile.pl", has_text="Sent some day")
        card.get_by_text("Applied, date unknown").wait_for()
        card.locator(".tile-title").click()
        panel = page.locator("#panel")
        panel.get_by_role("button", name="Set date").click()
        panel.get_by_label("Day you applied").fill((dt.date.today() - dt.timedelta(days=5)).isoformat())
        panel.get_by_role("button", name="Save date").click()
        card.get_by_text("Applied 5 days ago").wait_for()
        panel.get_by_role("button", name="Change").wait_for()
        page.locator("#toast-container").get_by_role("button", name="Undo").click()
        card.get_by_text("Applied, date unknown").wait_for()
        self.assertEqual(self.errors, [])

    def test_an_interview_card_joins_the_call_and_ticks_off_tasks(self):
        page = self.open()
        page.click('[data-view="pipeline"]')
        card = page.locator(".tile.pl", has_text="Interview soon")
        join = card.get_by_role("link", name="Join call")
        join.wait_for()
        self.assertEqual((join.get_attribute("href"), join.get_attribute("target")),
                         ("https://teams.example/join/1?a=b", "_blank"))
        self.assertIn("in 5 days", card.locator(".event").inner_text())
        self.assertEqual(card.locator(".event a").nth(0).get_attribute("href"), "https://teams.example/short")  # no ")"
        task = card.locator(".task")
        self.assertIn("Fill in the consent form", task.inner_text())
        self.assertIn("Due in 2 days", task.inner_text())
        self.assertEqual(task.get_by_role("link", name="Open link").get_attribute("href"), "https://form.example/1")
        task.get_by_role("button", name="Done").click()
        task.wait_for(state="detached")
        page.locator("#toast-container").get_by_role("button", name="Undo").click()
        task.wait_for()
        card.locator(".tile-title").click()
        panel = page.locator("#panel")
        panel.get_by_role("link", name="Join call").wait_for()
        self.assertIn("You replied", panel.inner_text())
        self.assertEqual(self.errors, [])

    def test_the_interview_date_can_be_changed_removed_and_added(self):
        page = self.open()
        page.click('[data-view="pipeline"]')
        page.locator(".tile.pl", has_text="Interview soon").locator(".tile-title").click()
        panel = page.locator("#panel")
        panel.get_by_role("button", name="Change date").click()
        self.assertEqual(panel.get_by_label("Day and time").input_value(), self.call.strftime("%Y-%m-%dT%H:%M"))
        panel.get_by_label("Day and time").fill((self.call + dt.timedelta(days=1)).strftime("%Y-%m-%dT10:30"))
        panel.get_by_role("button", name="Save", exact=True).click()
        panel.locator(".event", has_text="in 6 days").wait_for()
        self.assertEqual(panel.get_by_role("link", name="Join call").count(), 1)  # the link stays
        page.locator("#toast-container").get_by_role("button", name="Undo").click()
        panel.locator(".event", has_text="in 5 days").wait_for()
        panel.get_by_role("button", name="Remove date").click()
        panel.get_by_role("button", name="Add interview date").wait_for()
        self.assertEqual(panel.locator(".event").count(), 0)
        page.locator("#toast-container").get_by_role("button", name="Undo").last.click()
        panel.locator(".event", has_text="in 5 days").wait_for()
        self.assertEqual(self.errors, [])

    def test_add_job_link_asks_only_for_what_the_page_lacks(self):
        page = self.open()
        sent = self.answer(page, "**/api/job/manual", {"need": ["company"], "reason": "No company on the page", "title": "QA"})
        page.click("#ma-open")
        page.fill("#ma-url", "https://jobs.example/1")
        page.click("#ma-go")
        page.locator("#ma-company").wait_for()
        self.assertFalse(page.locator("#ma-description").is_visible())
        page.fill("#ma-company", "Acme")
        page.click("#ma-go")
        page.wait_for_function("document.querySelector('#ma-go').textContent === 'Generate application'")
        self.assertEqual(sent[-1], {"url": "https://jobs.example/1", "title": "QA", "company": "Acme"})

    def test_add_job_link_asks_before_a_second_application(self):
        page = self.open()
        before = {"id": 1, "title": "Tester", "company": "Acme", "status": "rejected", "applied_at": iso(NOW), "same": True}
        sent = self.answer(page, "**/api/job/manual", {"applied": before}, {"need": ["company"], "reason": "No company"})
        page.click("#ma-open")
        page.fill("#ma-url", "https://jobs.example/1")
        go = page.locator("#ma-go")
        go.click()
        page.locator("#ma-reason", has_text="You applied here today: Tester (rejected)").wait_for()
        self.assertEqual(go.inner_text(), "Apply again")
        self.assertFalse(page.locator("#ma-title").is_visible())
        go.click()
        page.locator("#ma-company").wait_for()
        self.assertEqual(sent, [{"url": "https://jobs.example/1"}, {"url": "https://jobs.example/1", "again": True}])
        page.fill("#ma-url", "https://jobs.example/2")  # another link starts over
        self.assertEqual(go.inner_text(), "Generate application")
        self.assertFalse(page.locator("#ma-reason").is_visible())
        self.assertEqual(self.errors, [])

    def test_select_several_jobs_and_change_them_together(self):
        page = self.open()
        page.wait_for_selector(".tile.job")
        page.click("#j-menu summary")
        page.click("#sel-toggle")
        for title in ("Fresh job", "Five days old"):
            self.tile(page, title).locator(".job-cb").check()
        self.assertEqual(page.locator("#bulk-n").inner_text(), "2 selected")
        page.locator("#bulk").get_by_role("button", name="Save").click()
        self.tile(page, "Fresh job").wait_for(state="detached")
        status = lambda t: self.web.get(f"/api/job?id={self.ids[t]}")["status"]
        self.assertEqual([status("Fresh job"), status("Five days old")], ["interested", "interested"])
        page.locator("#toast-container").get_by_role("button", name="Undo").click()
        self.tile(page, "Fresh job").wait_for()
        self.assertEqual([status("Fresh job"), status("Five days old")], ["new", "new"])

    def test_every_page_and_tab_opens(self):
        page = self.open()
        for view, tabs in {"pipeline": [], "activity": ["runs", "review", "stats"],
                           "settings": ["search", "sources", "ranking", "application-profile"], "jobs": []}.items():
            page.click(f'[data-view="{view}"]')
            page.locator(f"#v-{view}").wait_for()
            for tab in tabs:
                page.click(f'#v-{view} [data-tab="{tab}"]')
                page.locator(f'#{"av" if view == "activity" else "st"}-{tab}').wait_for()
                self.assertEqual(page.locator(f"#v-{view} .sub:visible").count(), 1)
        self.assertEqual(self.errors, [])

    def test_filter_review_says_loading_until_the_jobs_are_there(self):
        page = self.open()
        held = []
        page.route("**/api/filter-rejected?*", lambda route: held.append(route))
        page.click('[data-view="activity"]')
        page.click('[data-tab="review"]')
        page.wait_for_timeout(200)
        self.assertEqual(page.locator("#av-review .list-head").inner_text(), "Loading…")
        held[0].continue_()
        page.get_by_text("No jobs were filtered out in the last 7 days.").wait_for()

    def test_jobs_page_says_when_the_cloud_stopped_saving(self):
        page = self.open()
        page.wait_for_selector(".tile.job")
        self.assertFalse(page.locator("#cloud-late").is_visible())
        self.answer(page, "**/api/run", {**self.web.get("/api/run"), "sync": {
            "late": True, "saved": iso(NOW - dt.timedelta(hours=30)), "page": "https://github.com/a/b/actions"}})
        page.reload()
        page.locator("#cloud-late").wait_for()
        self.assertIn("The cloud has saved no new jobs since", page.locator("#cloud-late").inner_text())
        self.assertEqual(page.locator("#cloud-late a").get_attribute("href"), "https://github.com/a/b/actions")
        self.assertEqual(self.errors, [])

    def test_header_says_when_the_newest_search_was(self):
        state = self.web.get("/api/run")
        at = lambda days: iso(LOCAL_NOON_YESTERDAY + dt.timedelta(days=days))  # noqa: E731
        for change, words in (({"last_search": at(0), "finished": at(-3)}, "Last search yesterday, 12:00"),
                              ({"last_search": at(-9), "finished": None}, "Last search [A-Z][a-z]{2} \\d+.*12:00"),
                              ({"last_search": at(0), "finished": at(-3), "error": "x"}, "Last search yesterday"),
                              ({"last_search": at(-3), "finished": at(0), "error": "x"}, "Failed"),
                              ({"last_search": None}, "Idle")):
            with self.subTest(words=words):
                page = self.open_with({"**/api/run": {**state, **change}})
                self.assertRegex(page.locator("#runpill").inner_text(), words)
                self.assertEqual(self.errors, [])

    def test_header_says_what_came_in_since_the_last_launch(self):
        noon = iso(LOCAL_NOON_YESTERDAY)
        for answer, words in (({"since": noon, "new": 28, "review": 2}, "28 new jobs since last launch (yesterday, 12:00 PM), 2 to review"),
                              ({"since": noon, "new": 1, "review": 0}, "1 new job since last launch (yesterday, 12:00 PM), 0 to review"),
                              ({"since": noon, "new": 0, "review": 0}, "No new jobs since last launch (yesterday, 12:00 PM)")):
            with self.subTest(words=words):
                page = self.open_with({"**/api/visit": answer})
                self.assertEqual(page.locator("#since").inner_text(), words)
        page = self.open()  # the first launch ever: nothing to compare with
        page.wait_for_selector(".tile.job")
        self.assertFalse(page.locator("#since").is_visible())
        self.assertEqual(self.errors, [])

    def test_header_line_is_whole_on_every_width(self):
        long = {"since": iso(NOW - dt.timedelta(days=9)), "new": 1288, "review": 194}
        run = {**self.web.get("/api/run"), "last_search": long["since"]}
        page = self.open_with({"**/api/visit": long, "**/api/run": run})
        for width in (1900, 1440, 1401, 1280, 1000, 700, 420):
            with self.subTest(width=width):
                page.set_viewport_size({"width": width, "height": 892})
                line, bar = page.locator("#since"), page.locator(".topbar")
                self.assertTrue(line.evaluate("e => e.scrollWidth <= e.clientWidth"))
                self.assertTrue(bar.evaluate("e => e.scrollWidth <= e.clientWidth && e.scrollHeight <= e.clientHeight"))
                box, others = line.bounding_box(), page.locator(".nav button, .topbar-right > :visible")
                for i in range(others.count()):  # nothing lies on top of it
                    o = others.nth(i).bounding_box()
                    self.assertTrue(o["x"] >= box["x"] + box["width"] or o["x"] + o["width"] <= box["x"]
                                    or o["y"] + o["height"] <= box["y"], (width, i))

    def test_a_late_refill_does_not_spoil_the_list_opened_meanwhile(self):
        """Mark applied, Undo and All jobs, quicker than the server answers: All jobs has its newest jobs too."""
        page, held = self.open(), []
        self.tile(page, "Yesterday job").wait_for()
        page.route("**/api/jobs?*", lambda route: held.append(route))
        self.tile(page, "Yesterday job").get_by_role("button", name="Mark applied").click()
        page.get_by_role("button", name="Undo").click()
        while len(held) < 2:  # the refill after Mark applied, the list after Undo
            page.wait_for_timeout(20)
        page.click('[data-list="all"]')
        page.wait_for_timeout(100)
        for route in held:  # the answers, in the order they were asked for; a new question joins the line
            route.continue_()
            page.wait_for_timeout(200)
        titles = page.locator("#jlist .tile-title").all_inner_texts()
        self.assertEqual(len(titles), len(set(titles)))
        self.assertLessEqual({"Fresh job", "Yesterday job", "Already applied", "Five days old"}, set(titles))
        self.assertEqual(self.errors, [])

    def test_the_page_starts_at_the_top(self):
        """The first job opens by itself: the filters then need two rows, but the lists above them stay in sight."""
        for width in (1200, 1300, 1672):
            with self.subTest(width=width):
                page = self.open(width=width, height=420)
                page.wait_for_selector("#panel h2")
                self.assertEqual(page.evaluate("document.getElementById('main').scrollTop"), 0)

    def test_only_a_page_you_look_at_counts_as_a_visit(self):
        page = self.open()
        page.wait_for_selector(".tile.job")
        sent = self.answer(page, "**/api/visit", {"since": iso(LOCAL_NOON_YESTERDAY), "new": 5, "review": 1})
        turn = ("s => { Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => s});"
                " document.dispatchEvent(new Event('visibilitychange')); }")
        page.evaluate(turn, "hidden")
        page.wait_for_timeout(150)
        self.assertEqual(len(sent), 0)
        page.evaluate(turn, "visible")  # back on the tab: the line is fresh at once
        page.get_by_text("5 new jobs").wait_for()
        self.assertEqual(len(sent), 1)


@unittest.skipUnless(HAVE_BROWSER, "Edge and Playwright not installed")
class ProfilePageTest(unittest.TestCase):
    """Settings › My profile: the form, the CV by hand, a CV file, earlier versions. A new server for every test."""
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        play = sync_playwright().start()
        cls.addClassCleanup(play.stop)
        cls.browser = play.chromium.launch(channel="msedge", headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.web = test_web.DashboardTest("test_page_and_static_files")
        self.web.setUp()
        self.addCleanup(self.web.tearDown)
        for name, data in (("personal_information", PERSONAL), ("profile_data", PROFILE_DATA), ("experience_data", EXPERIENCE)):
            self.file(name).write_text(json.dumps(data), encoding="utf-8")
        ctx = self.browser.new_context(viewport={"width": 1280, "height": 900})
        self.addCleanup(ctx.close)
        self.page = ctx.new_page()
        self.page.set_default_timeout(8000)
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.add_init_script("localStorage.setItem('hiretron.view', '\"settings\"');"
                                  "localStorage.setItem('hiretron.settingsTab', '\"application-profile\"')")
        self.page.goto(self.web.base)
        self.page.wait_for_selector("#pf-city")

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def file(self, name):
        return Path(self.web.application_profile_dir) / (name + ".json")

    def saved(self, name):
        return json.loads(self.file(name).read_text(encoding="utf-8"))

    def save(self):
        self.page.click("#sb-save")
        self.page.wait_for_selector("#savebar", state="hidden")

    def test_the_form_saves_and_an_earlier_version_comes_back(self):
        page = self.page
        self.assertEqual((page.input_value("#pf-email"), page.input_value("#pf-address")), ("alex@example.com", "Berlin, DE"))
        self.assertFalse(page.is_visible("#savebar"))
        self.assertFalse(page.is_visible("#profile-earlier"))
        page.fill("#pf-last_name", "Beispiel")
        page.fill("#pf-email", "alex.b@example.com")
        page.select_option("#pf-sponsorship_needed", label="No")
        self.assertTrue(page.is_visible("#savebar"))
        self.assertFalse(page.is_visible("#sb-rescore-line"))  # nothing to rescore
        self.save()
        me, contact = self.saved("personal_information"), self.saved("profile_data")
        self.assertEqual((contact["name"], contact["email"], me["email"], me["sponsorship_needed"], me["gender"]),
                         ("Alex Beispiel", "alex.b@example.com", "alex.b@example.com", False, "GENDER-NEVER"))
        self.assertNotIn("portal_login_password", me)
        self.assertNotIn("github_url", contact)
        page.click("#profile-back")
        page.wait_for_function("document.getElementById('pf-last_name').value === 'Muster'")
        self.assertEqual(self.saved("profile_data")["name"], "Alex Muster")
        self.assertEqual(page.locator("#profile-earlier option").count(), 2)

    def test_typing_and_deleting_it_again_is_no_change_and_discard_goes_back(self):
        page = self.page
        page.fill("#pf-expected_hourly_rate", "50")
        page.fill("#pf-expected_hourly_rate", "")
        self.assertFalse(page.is_visible("#savebar"))
        page.fill("#pf-city", "Hamburg")
        page.click("#sb-discard")
        self.assertEqual(page.input_value("#pf-city"), "Berlin")
        self.assertFalse(page.is_visible("#savebar"))

    def test_jobs_and_skills_are_edited_by_hand(self):
        page = self.page
        jobs = page.locator("#pl-professional_experience")
        self.assertEqual(jobs.locator("summary").all_inner_texts()[0].split("\n")[0], "QA Engineer, Acme GmbH")
        jobs.get_by_role("button", name="Add job").click()
        new = jobs.locator(".prof-entry").first
        new.get_by_label("Job title").fill("Test Lead")
        new.get_by_label("Company").fill("Gamma AG")
        new.get_by_label("What you did").fill("Led four testers.\n\n  Planned releases. ")
        jobs.locator(".prof-entry").nth(2).locator("summary").click()
        jobs.locator(".prof-entry").nth(2).get_by_role("button", name="Remove").click()
        skills = page.locator("#pl-skills")
        skills.get_by_label("Skills, separated").fill("Playwright | Appium")
        skills.get_by_role("button", name="Add skill group").click()  # left empty: not saved
        self.save()
        now = self.saved("experience_data")
        self.assertEqual([(j["company_name"], len(j["responsibilities"])) for j in now["professional_experience"]],
                         [("Gamma AG", 2), ("Acme GmbH", 3)])
        self.assertEqual(now["professional_experience"][0]["responsibilities"][1], "Planned releases.")
        self.assertTrue(now["professional_experience"][0]["_id"])
        self.assertEqual(now["skills"], [{"domain": "Test Automation", "technologies": "Playwright | Appium"}])
        jobs.locator(".prof-entry").first.get_by_role("button", name="Move down").click()
        self.save()
        self.assertEqual([j["company_name"] for j in self.saved("experience_data")["professional_experience"]],
                         ["Acme GmbH", "Gamma AG"])

    def test_a_cv_file_shows_its_changes_and_only_the_ticked_ones_are_saved(self):
        page = self.page
        self.assertTrue(page.is_disabled("#profile-read"))
        page.set_input_files("#profile-file", {"name": "cv.tex", "mimeType": "text/plain", "buffer": self.web.CV_TEX})
        page.fill("#pf-city", "Hamburg")
        page.click("#profile-read")  # compared with what is saved: the open change first
        page.get_by_text("Save or discard your changes first").wait_for()
        page.click("#sb-discard")
        page.click("#profile-read")
        box = page.locator(".cv-changes")
        box.wait_for()
        self.assertEqual(box.locator(".cv-change:visible b").all_inner_texts(),
                         ["Profile text", "New: Skills", "New: Language"])
        self.assertTrue(box.get_by_role("button", name="Use this CV (3 changes)").is_enabled())
        box.locator(".cv-change", has_text="Profile text").locator("input").uncheck()
        box.locator("summary").click()
        self.assertIn("Pytest, Selenium", box.locator("details").inner_text())
        self.assertFalse(box.locator("details .cv-change input").first.is_checked())
        box.get_by_role("button", name="Use this CV (2 changes)").click()
        page.get_by_text("Profile updated from your CV").wait_for()
        now = self.saved("experience_data")
        self.assertEqual((now["summary"], now["skills"][0]["technologies"], len(now["professional_experience"])),
                         (EXPERIENCE["summary"], "Playwright | Pytest | Selenium | Python", 2))
        self.assertEqual(box.count(), 0)
        self.assertEqual(page.locator("#pl-languages .prof-line:not(.lbl)").count(), 2)

    def test_a_file_that_cannot_be_read_says_why_and_nothing_runs_over_the_edge(self):
        page = self.page
        page.set_input_files("#profile-file", {"name": "cv.pdf", "mimeType": "application/pdf", "buffer": b"broken"})
        page.click("#profile-read")
        page.locator("#profile-changes .warnbox").wait_for()
        self.assertIn("cannot read this PDF", page.inner_text("#profile-changes"))
        for width in (1672, 900, 420):
            page.set_viewport_size({"width": width, "height": 800})
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0, width)


if __name__ == "__main__":
    unittest.main()
