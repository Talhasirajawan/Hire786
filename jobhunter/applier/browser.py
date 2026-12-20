"""The HIRETRON browser: a separate Microsoft Edge window with its own profile (logins stay) and a local debugging
port. The user browses in it; HIRETRON connects with Playwright for one action at a time (read the page, fill the
form) and disconnects. Nothing here clicks buttons or submits anything.

While the window is open, programs on this computer can control it through the debugging port (127.0.0.1 only).
It is a separate profile, so the user's normal browser is not affected."""
import json
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request
from contextlib import contextmanager
from pathlib import Path

EDGE_PATHS = (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
              "/usr/bin/microsoft-edge", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")
DEFAULT_PORT = 9333
MAX_TEXT = 20000
INTERNAL = ("edge://", "chrome://", "devtools://", "chrome-extension://", "about:")
NOT_RUNNING = "Open the HIRETRON browser first (Open in HIRETRON browser on the job card)"

# Visible text of the main part of a document, without scripts, styles and site navigation.
_LD_JS = """() => [...document.querySelectorAll('script[type="application/ld+json"]')].map(s => s.textContent)"""
_TEXT_JS = """() => {
  const root = document.querySelector('main, article, [role=main]') || document.body;
  if (!root) return '';
  const clone = root.cloneNode(true);
  clone.querySelectorAll('script, style, nav, header, footer, noscript, template').forEach(e => e.remove());
  return clone.innerText || clone.textContent || '';
}"""


class BrowserError(Exception):
    pass


def best_text(blocks):
    """The longest text block, with runs of spaces collapsed and at most one blank line in a row."""
    def clean(t):
        t = re.sub(r"[ \t\r\f\v\u00a0]+", " ", t or "")
        t = re.sub(r" *\n *", "\n", t)
        return re.sub(r"\n{3,}", "\n\n", t).strip()
    texts = [clean(b) for b in blocks or []]
    return max(texts, key=len, default="")[:MAX_TEXT]


class HiretronBrowser:
    """One HIRETRON window. Applications run side by side in up to applier.browser_windows of them: window 1 uses
    applier.browser_port and data/applier/browser (the original profile and its logins), window n the n-1th port
    after it and data/applier/browser-n. Each window keeps its own logins."""

    def __init__(self, cfg, data_dir, headless=False, port=None, window=1):
        a = (cfg or {}).get("applier") or {}
        window = max(1, int(window or 1))
        self.port = int(port or int(a.get("browser_port") or DEFAULT_PORT) + window - 1)
        self.edge = a.get("browser_path") or next((p for p in EDGE_PATHS if os.path.isfile(p)), "")
        self.profile = Path(data_dir) / "applier" / ("browser" if window == 1 else f"browser-{window}")
        self.headless = headless
        self._proc = None

    @property
    def endpoint(self):
        return f"http://127.0.0.1:{self.port}"

    def is_running(self):
        try:
            with urllib.request.urlopen(self.endpoint + "/json/version", timeout=1) as r:
                return r.status == 200
        except OSError:
            return False

    def open_url(self, url):
        """Show `url` in the HIRETRON window: start the window when it is not open, else open a new tab."""
        if not self.is_running():
            if not self.edge:
                raise BrowserError("Microsoft Edge not found: set applier.browser_path in config.yaml")
            self.profile.mkdir(parents=True, exist_ok=True)
            args = [self.edge, f"--remote-debugging-port={self.port}", f"--user-data-dir={self.profile}",
                    "--no-first-run", "--no-default-browser-check", "--disable-sync"]
            if self.headless:
                args.append("--headless=new")
            self._proc = subprocess.Popen(args + [url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(75):
                if self.is_running():
                    break
                time.sleep(0.2)
            else:
                raise BrowserError("The HIRETRON browser did not start")
            self._wait_loaded()
            return
        req = urllib.request.Request(self.endpoint + "/json/new?" + urllib.parse.quote(url, safe=":/?&=%#+@,;~"),
                                     method="PUT")
        with urllib.request.urlopen(req, timeout=10) as r:
            target = json.load(r)
        urllib.request.urlopen(self.endpoint + "/json/activate/" + target["id"], timeout=5).close()
        self._wait_loaded()

    def _wait_loaded(self):
        try:
            with self.page() as p:
                p.wait_for_load_state("domcontentloaded", timeout=15000)
        except Exception:  # a slow page still opens; reading it later works once it has loaded
            pass

    @contextmanager
    def page(self):
        """The tab the user is looking at, as a Playwright Page, for the duration of the `with` block."""
        if not self.is_running():
            raise BrowserError(NOT_RUNNING)
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(self.endpoint)
            pages = [pg for ctx in browser.contexts for pg in ctx.pages]
            # Edge's own pages (new tab, sync dialog, settings) are never the page the user means
            pages = [pg for pg in pages if not pg.url.startswith(INTERNAL)] or pages
            if not pages:
                raise BrowserError(NOT_RUNNING)
            visible = []
            for pg in pages:
                try:
                    if pg.evaluate("document.visibilityState") == "visible":
                        visible.append(pg)
                except Exception:
                    pass
            yield (visible or pages)[-1]

    def page_info(self):
        with self.page() as p:
            return {"url": p.url, "title": p.title()}

    def read_page(self):
        with self.page() as p:
            blocks = []
            for frame in p.frames:
                try:
                    blocks.append(frame.evaluate(_TEXT_JS))
                except Exception:  # a frame that navigated away or blocks scripts
                    pass
            try:  # schema.org job data (JobPosting) the page embeds: manual apply reads title / company from it
                ld = p.evaluate(_LD_JS)
            except Exception:
                ld = []
            return {"url": p.url, "title": p.title(), "text": best_text(blocks), "ld": ld}

    def stop(self):
        """End the Edge this object started (tests); the user's own window is closed by the user. Edge's launcher
        process can exit right after starting the browser, so the browser is closed over its debugging port."""
        if not self._proc:
            return
        if self.is_running():
            try:
                from playwright.sync_api import sync_playwright
                with sync_playwright() as p:
                    p.chromium.connect_over_cdp(self.endpoint).new_browser_cdp_session().send("Browser.close")
            except Exception:  # the connection drops as the browser closes
                pass
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        self._proc = None
