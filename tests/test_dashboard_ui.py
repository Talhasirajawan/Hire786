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
        ])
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
        self.assertEqual(buttons.all_inner_texts(), ["Generate application", "Open posting"])
        self.assertIn("primary", buttons.nth(0).get_attribute("class"))
        self.assertEqual(buttons.nth(1).get_attribute("target"), "_blank")
        self.assertEqual(page.locator("#panel h2").inner_text(), "Fresh job")  # the first job is open beside the list
        self.assertIn("German not needed (AI)", page.locator("#panel .lines").inner_text())  # agrees with the tag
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
        ready = {"message": "Filled", "filled": [], "left": [], "files": []}
        self.answer(page, "**/api/job/generate/status?*",
                    {"found": True, "running": True, "stage": "Writing the CV", "window": 1},
                    {"found": True, "running": True, "ready": ready, "window": 1},
                    {"found": True, "running": False, "exit_code": 0, "applied": True, "ready": ready})
        tile, panel = self.tile(page, "Fresh job"), page.locator("#panel")
        tile.get_by_role("button", name="Generate application").click()
        tile.get_by_role("button", name="Stop generating").wait_for()
        panel.get_by_role("button", name="Stop generating").wait_for()  # the same run, seen in both places
        self.assertEqual(sent[0]["id"], jid)
        tile.get_by_text("Window 1: Writing the CV").wait_for()
        tile.get_by_role("button", name="Stop waiting for Submit").wait_for()
        tile.wait_for(state="detached")  # submitted: no longer in To review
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
