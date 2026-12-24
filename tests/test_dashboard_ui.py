"""The dashboard page in a real browser (headless Edge, a server on a temporary database): the job tile, the side
panel, filters, Undo, page tabs. Skipped when Edge or Playwright is not installed."""
import datetime as dt
import socket
import unittest

from tests import test_web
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
        self.assertEqual(self.tile(page, "Already applied").locator(".tile-actions > .btn").all_inner_texts()[2:],
                         ["Interview", "Rejected", "Not applied"])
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
        button = self.tile(page, "Already applied").locator(".ai-app-btn")
        self.assertNotIn("primary", button.get_attribute("class"))
        self.assertIn("primary", self.tile(page, "Fresh job").locator(".ai-app-btn").get_attribute("class"))
        self.assertEqual(self.tile(page, "Role not named in the email").count(), 1)
        self.assertEqual(page.get_by_text("Untitled job").count(), 0)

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


if __name__ == "__main__":
    unittest.main()
