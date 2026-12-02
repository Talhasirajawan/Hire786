"""Claude applier part 2: HIRETRON browser window, form logic, filling. Browser tests run only when Microsoft Edge
and Playwright are installed (headless, temporary profile, port 9339); everything else is offline."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from jobhunter.applier import browser

EDGE_PATHS = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]
try:
    import playwright  # noqa: F401
    HAVE_PLAYWRIGHT = True
except ImportError:
    HAVE_PLAYWRIGHT = False
HAVE_BROWSER = HAVE_PLAYWRIGHT and any(os.path.isfile(p) for p in EDGE_PATHS)
TEST_PORT = 9339


def write_pages(d, files):
    for name, html in files.items():
        Path(d, name).write_text(html, encoding="utf-8")
    return Path(d, next(iter(files))).as_uri()


class BrowserBasics(unittest.TestCase):
    def test_best_text_picks_longest_and_collapses(self):
        self.assertEqual(browser.best_text(["a", "Job  ad\t here\n\n\n\ntext ", ""]), "Job ad here\n\ntext")
        self.assertEqual(browser.best_text([]), "")
        self.assertEqual(len(browser.best_text(["x" * 30000])), 20000)

    def test_not_running_message(self):
        b = browser.HiretronBrowser({}, Path(tempfile.mkdtemp()), port=9341)
        self.assertFalse(b.is_running())
        with self.assertRaises(browser.BrowserError) as err:
            b.read_page()
        self.assertIn("Open the HIRETRON browser first", str(err.exception))


@unittest.skipUnless(HAVE_BROWSER, "Edge and Playwright not installed")
class BrowserLive(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.b = browser.HiretronBrowser({}, Path(self.dir), headless=True, port=TEST_PORT)

    def tearDown(self):
        self.b.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_open_and_read_local_page(self):
        url = write_pages(self.dir, {
            "page.html": "<html><head><title>Job page</title></head><body><nav>Menu Login</nav>"
                         "<iframe src='ad.html' width=800 height=600></iframe></body></html>",
            "ad.html": "<html><body><main><h1>QA Automation Engineer</h1>"
                       + "<p>We test our product with Playwright and Python every day.</p>" * 20
                       + "</main></body></html>",
        })
        self.b.open_url(url)
        self.assertTrue(self.b.is_running())
        page = self.b.read_page()
        self.assertEqual(page["title"], "Job page")
        self.assertIn("QA Automation Engineer", page["text"])
        self.assertNotIn("Menu Login", page["text"])
        self.assertTrue(self.b.is_running())  # reading must not close the window


if __name__ == "__main__":
    unittest.main()
