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


def _answers(endpoint):
    """True when an Edge debugging port answers at `endpoint`."""
    try:
        with urllib.request.urlopen(endpoint + "/json/version", timeout=1) as r:
            return r.status == 200
    except OSError:
        return False


class HiretronBrowser:
    """One HIRETRON window. Applications run side by side in up to applier.browser_windows of them: window 1 uses
    applier.browser_port and data/applier/browser (the original profile and its logins), window n the n-1th port
    after it and data/applier/browser-n. Windows 2 and up take window 1's cookies (its logins) each time they open a
    page while window 1 is open (applier.share_logins, on by default): log in once, in window 1."""

    def __init__(self, cfg, data_dir, headless=False, port=None, window=1):
        a = (cfg or {}).get("applier") or {}
        self.window = max(1, int(window or 1))
        first = int(a.get("browser_port") or DEFAULT_PORT)
        self.port = int(port or first + self.window - 1)
        self.first_endpoint = f"http://127.0.0.1:{first}"  # window 1: where the logins come from
        self.share_logins = bool(a.get("share_logins", True))
        self.edge = a.get("browser_path") or next((p for p in EDGE_PATHS if os.path.isfile(p)), "")
        self.profile = Path(data_dir) / "applier" / ("browser" if self.window == 1 else f"browser-{self.window}")
        self.headless = headless
        self._proc = None

    @property
    def endpoint(self):
        return f"http://127.0.0.1:{self.port}"

    def is_running(self):
        return _answers(self.endpoint)

    def _takes_logins(self):
        return self.window > 1 and self.share_logins and self.first_endpoint != self.endpoint \
            and _answers(self.first_endpoint)

    def take_logins(self):
        """Copy window 1's cookies (its logins) into this window while both are open, so a site logged in there is
        logged in here too. Cookies of the same name, site and path are replaced; this window's other cookies stay.
        Returns how many were copied (0: window 1, sharing off, or a window not open). Never raises: a run goes on
        without them."""
        if not self._takes_logins() or not self.is_running():
            return 0
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                cookies = p.chromium.connect_over_cdp(self.first_endpoint).contexts[0].cookies()
                if not cookies:
                    return 0
                target = p.chromium.connect_over_cdp(self.endpoint).contexts[0]
                try:
                    target.add_cookies(cookies)
                    return len(cookies)
                except Exception:  # one cookie Edge will not take fails them all: copy the rest one by one
                    copied = 0
                    for cookie in cookies:
                        try:
                            target.add_cookies([cookie])
                            copied += 1
                        except Exception:
                            pass
                    return copied
        except Exception:
            return 0

    def open_url(self, url):
        """Show `url` in the HIRETRON window: start the window when it is not open, else open a new tab. Window 2
        and up take window 1's logins first (take_logins), so the page opens logged in."""
        if not self.is_running():
            if not self.edge:
                raise BrowserError("Microsoft Edge not found: set applier.browser_path in config.yaml")
            self.profile.mkdir(parents=True, exist_ok=True)
            args = [self.edge, f"--remote-debugging-port={self.port}", f"--user-data-dir={self.profile}",
                    "--no-first-run", "--no-default-browser-check", "--disable-sync"]
            if self.headless:
                args.append("--headless=new")
            sharing = self._takes_logins()  # start on a blank page, take the logins, then open the page
            self._proc = subprocess.Popen(args + ["about:blank" if sharing else url],
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(75):
                if self.is_running():
                    break
                time.sleep(0.2)
            else:
                raise BrowserError("The HIRETRON browser did not start")
            if sharing:
                self.take_logins()
                self._go(url)
            self._wait_loaded()
            return
        self.take_logins()
        req = urllib.request.Request(self.endpoint + "/json/new?" + urllib.parse.quote(url, safe=":/?&=%#+@,;~"),
                                     method="PUT")
        with urllib.request.urlopen(req, timeout=10) as r:
            target = json.load(r)
        urllib.request.urlopen(self.endpoint + "/json/activate/" + target["id"], timeout=5).close()
        self._wait_loaded()

    def _go(self, url):
        try:
            with self.page() as p:
                p.goto(url, wait_until="domcontentloaded", timeout=30000)
        except Exception:  # a slow page still opens; reading it later works once it has loaded
            pass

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
