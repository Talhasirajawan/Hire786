"""Job sites without an API, read from their public (no-login) search pages: LinkedIn, StepStone, XING, EnglishJobs.
These break when a site changes its HTML: `main.py inspect <name>` shows what is parsed. Keep the delays polite."""
import html
import json
import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

from ..core import Job, Source, html_line, parse_relative_time, strip_html, to_iso_datetime
from .apis import _cap, _window

log = logging.getLogger("jobhunter")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
GERMAN_PAGE = {"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
               "Accept-Language": "de-DE,de;q=0.9,en;q=0.8"}


class RateLimited(Exception):
    pass


class SourceIncomplete(Exception):
    """Some searches failed: the run records an error, so the next Auto run covers this window again."""


def _unescape(m):
    return html.unescape(m.group(1)).strip() if m else ""


def _remote_hint(text):
    t = text.lower()
    if "remote" in t or "homeoffice" in t or "home office" in t:
        return "remote"
    return "hybrid" if "hybrid" in t else ""


def _page(http, name, url, params, headers, kw, page, utf8=True):
    """HTML of one search-results page, or None (logged; stop this keyword). Raises RateLimited on HTTP 429."""
    try:
        r = http.get(url, params=params, headers=headers)
    except Exception as e:
        log.warning("%s request failed for '%s': %s", name, kw, e)
        return None
    if utf8:
        r.encoding = "utf-8"
    if r.status_code == 429:
        log.warning("%s rate limited (429), pausing search", name)
        raise RateLimited()
    if r.status_code != 200:
        log.warning("%s returned status %s for '%s' page %d", name, r.status_code, kw, page)
        return None
    return r.text


def _sample(r, jobs):
    """`inspect` output for a scraper: what got parsed from one page."""
    keys = ("title", "company", "location", "url", "posted", "remote_hint")
    return {"status_code": r.status_code, "content_length": len(r.text), "total_parsed": len(jobs),
            "sample_jobs": [{**{k: getattr(j, k) for k in keys}, "snippet": j.description[:100]} for j in jobs[:3]]}


class _Scraper(Source):
    """Shared search loop: keywords x pages, skip repeated URLs, stop a keyword on a short page, stop on 429."""
    page_size = 10
    headers = GERMAN_PAGE
    delay = 2.0         # default seconds between result pages (config: delay)
    force_utf8 = True   # decode pages as UTF-8 whatever the response header says
    newest_first = False  # results sorted newest first: stop once a whole page is older than the window
    SEARCH_MARGIN = timedelta(hours=2)  # extra time searched before the last fetch (late listings, clock skew)

    def keywords(self, c, ctx):
        """These sites match loosely, so config.yaml gives them a short list of broad words."""
        return c.get("keywords") or ctx.keywords

    def search(self, c, kw, page, since=None):
        """-> (url, params) for results page number `page` (0-based), limited to jobs since `since` if the site can."""
        raise NotImplementedError

    def cards(self, html_text):
        """-> list of (Job, extra) parsed from one results page."""
        raise NotImplementedError

    def keep(self, job, extra, c, http, ctx, state):
        """Last check / enrichment before a job is yielded (details call, age filter)."""
        return True

    def fetch(self, cfg, http, ctx):
        c = self.opts(cfg)
        since = _window(ctx)[0]
        # Sites with a time filter search only what is new since the last fetch (plus a margin), not the full Auto
        # re-read of one day: fewer results per search, so the few pages allowed per run cover all of it.
        # Jobs are still kept or dropped by the full window (the pipeline checks ctx.since).
        search_since = since + getattr(ctx, "overlap", timedelta(0)) - self.SEARCH_MARGIN if since else None
        if search_since and since and search_since < since:
            search_since = since
        seen, state = set(), {"details_left": c.get("max_details_per_run", 50)}
        in_a_row = failed = 0
        try:
            for kw in self.keywords(c, ctx):
                mine = set()  # this word's results: a page with nothing new means the site is repeating itself
                for page in range(c.get("pages", 10)):
                    url, params = self.search(c, kw, page, search_since)
                    if not url:
                        break
                    text = _page(http, self.name, url, params, self.headers, kw, page + 1, self.force_utf8)
                    if text is None:
                        in_a_row, failed = in_a_row + 1, failed + 1
                        if in_a_row >= 2:
                            raise SourceIncomplete(f"{in_a_row} failed requests in a row - stopped for this run")
                        break
                    in_a_row = 0
                    cards, fresh = self.cards(text), 0
                    for job, extra in cards:
                        if job.url and job.url not in mine:
                            mine.add(job.url)
                            fresh += 1
                        if job.url and job.url not in seen:
                            seen.add(job.url)
                            if self.keep(job, extra, c, http, ctx, state):
                                yield job
                    if len(cards) < self.page_size or not fresh:
                        break
                    if self.newest_first and since and all(
                            (j.posted or "9999")[:10] < since.date().isoformat() for j, _ in cards):
                        break  # newest first and this whole page is older than the window: nothing newer follows
                    time.sleep(c.get("delay", self.delay))
                else:
                    _cap(ctx, f"'{kw}'")
        except RateLimited:
            raise SourceIncomplete("rate limited (HTTP 429) - stopped for this run")
        if failed:
            raise SourceIncomplete(f"{failed} search(es) failed - the next Auto run covers this window again")

    def raw_sample(self, cfg, http, query):
        url, params = self.search(self.opts(cfg), query or "QA Automation", 0)
        r = http.get(url, params=params, headers=self.headers)
        if self.force_utf8:
            r.encoding = "utf-8"
        return _sample(r, [j for j, _ in self.cards(r.text)])


# --------------------------------------------------------------------------- LinkedIn
class LinkedIn(_Scraper):
    """LinkedIn guest job search (public endpoints used by the logged-out jobs page). 10 results per page."""
    name = "linkedin"
    SEARCH = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
    DETAIL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"
    headers = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9,de;q=0.8"}
    delay = 1.5
    force_utf8 = False

    def search(self, c, kw, page, since=None):
        params = {"keywords": kw, "location": c.get("location", "Germany"), "start": page * 10}
        if since:  # f_TPR=r<seconds>: only jobs posted in that many seconds
            params["f_TPR"] = f"r{int((datetime.now(timezone.utc) - since).total_seconds())}"
        return self.SEARCH, params

    def cards(self, html_text):
        """-> [(Job, job_id)] from the guest search HTML."""
        out = []
        for card in re.findall(r"<li[^>]*>(.*?)</li>", html_text or "", re.DOTALL):
            title = _unescape(re.search(r'<h3 class="base-search-card__title">\s*([^<]+?)\s*</h3>', card))
            if not title:
                continue
            company = _unescape(
                re.search(r'<h4 class="base-search-card__subtitle">[\s\S]*?<a[^>]*>\s*([^<]+?)\s*</a>', card)
                or re.search(r'<h4 class="base-search-card__subtitle">\s*([^<]+?)\s*</h4>', card))
            location = _unescape(re.search(r'<span class="job-search-card__location">\s*([^<]+?)\s*</span>', card))
            url = _unescape(re.search(r'<a[^>]+class="[^"]*base-card__full-link[^"]*"[^>]+href="([^"]+)"', card)
                            or re.search(r'<a[^>]+href="([^"]+)"[^>]+class="[^"]*base-card__full-link[^"]*"', card)
                            or re.search(r'href="(https://[a-z]{2,3}\.linkedin\.com/jobs/view/[^"]+)"', card)).split("?")[0]
            t = re.search(r'<time[^>]*datetime="([^"]+)"[^>]*>(.*?)</time>', card, re.DOTALL)
            # no <time> on the card: leave posted empty (first_seen stands in) instead of claiming "just now"
            posted = parse_relative_time(t.group(2), fallback_date=t.group(1)) if t else ""
            m = re.search(r'data-entity-urn="urn:li:jobPosting:(\d+)"', card) or re.search(r"-(\d{8,})(?:\?|$)", url)
            # "Be an early applicant" while few have applied; "" (not None): LinkedIn says so on every card
            early = re.search(r'class="job-posting-benefits__text">\s*([^<]*early applicant[^<]*?)\s*<', card, re.I)
            out.append((Job(source=self.name, title=title, company=company, location=location, url=url, posted=posted,
                            remote_hint=_remote_hint(f"{title} {location}"),
                            applicants=" ".join(early.group(1).split()) if early else ""), m.group(1) if m else ""))
        return out

    def keep(self, job, job_id, c, http, ctx, state):
        if (c.get("fetch_details", True) and state["details_left"] > 0 and not ctx.known(job.url)
                and ctx.relevant_title(job.title)):
            state["details_left"] -= 1
            time.sleep(c.get("delay", 1.5))
            if self.details(job, job_id, http) == "limited":
                # LinkedIn says "too many requests": no more descriptions this run (the jobs are still kept)
                log.warning("linkedin: descriptions rate limited (429), the rest of this run has none")
                state["details_left"] = 0
        return True

    def details(self, job, job_id, http):
        if not job_id:
            return False
        try:
            r = http.get(self.DETAIL.format(job_id=job_id), headers=self.headers)
            if r.status_code == 429:
                return "limited"
            if r.status_code != 200:
                return False
            m = re.search(r'<div class="show-more-less-html__markup[^"]*"[^>]*>(.*?)</div>', r.text, re.DOTALL)
            if m:
                job.description = strip_html(m.group(1))
            n = re.search(r'class="num-applicants__caption[^"]*"[^>]*>\s*([^<]+?)\s*<', r.text)
            if n:  # "Be among the first 25 applicants" / "Over 200 applicants": more exact than the card's note
                job.applicants = " ".join(n.group(1).split())
            if not job.remote_hint:
                if re.search(r"\b(remote|telecommute|home[- ]office)\b", r.text, re.I):
                    job.remote_hint = "remote"
                elif re.search(r"\bhybrid\b", r.text, re.I):
                    job.remote_hint = "hybrid"
            return True
        except Exception as e:
            log.warning("linkedin detail failed for %s: %s", job_id, e)
            return False


# --------------------------------------------------------------------------- StepStone
class StepStone(_Scraper):
    """stepstone.de search pages, 25 cards per page. `age`: age_1 = 24h, age_7 = 7 days, empty = all."""
    name = "stepstone"
    BASE = "https://www.stepstone.de"
    page_size = 25

    BUCKETS = [(timedelta(days=1), "age_1"), (timedelta(days=7), "age_7")]  # the only ones the site honours

    def search(self, c, kw, page, since=None):
        slug = re.sub(r"[^a-z0-9\-äöüß]", "", re.sub(r"[\s/]+", "-", kw.strip().lower()))
        slug = quote(slug.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss").strip("-"))
        if not slug:
            return None, None
        window = datetime.now(timezone.utc) - since if since else None
        bucket = next((b for span, b in self.BUCKETS if window and window <= span), None)
        params = {"ag": bucket} if bucket else {}  # longer windows: the pipeline drops older jobs
        if page:
            params["page"] = page + 1
        return f"{self.BASE}/jobs/{slug}/in-deutschland", params

    def cards(self, html_text):
        out = []
        for card in re.findall(r'<article[^>]*data-at="job-item"[^>]*>(.*?)</article>', html_text or "", re.DOTALL):
            t = (re.search(r'data-at="job-item-title"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', card, re.DOTALL)
                 or re.search(r'href="([^"]*stellenangebote--[^"]+)"[^>]*>(.*?)</a>', card, re.DOTALL))
            title = html_line(t.group(2)) if t else ""
            if not title:
                continue
            url = t.group(1).split("?")[0]
            url = f"{self.BASE}{url}" if url.startswith("/") else url
            text_after = r'[\s\S]*?<span[^>]*data-genesis-element="TEXT"[^>]*>(?:<div[^>]*>)?([^<]+)'
            company = _unescape(re.search(r'data-at="job-item-company-name"' + text_after, card)
                                or re.search(r'alt="([^"]+)"[^>]*data-genesis-element="COMPANY_LOGO_IMAGE"', card))
            location = _unescape(re.search(r'data-at="job-item-location"' + text_after, card))
            sn = re.search(r'data-at="jobcard-content"[^>]*>(.*?)</div>', card, re.DOTALL)
            snippet = html_line(sn.group(1)) if sn else ""
            ago = re.search(r'data-at="job-item-timeago"[^>]*>(.*?)</time>', card, re.DOTALL)
            out.append((Job(source=self.name, title=title, company=company, location=location, url=url,
                            description=snippet, posted=parse_relative_time(html_line(ago.group(1))) if ago else "",
                            remote_hint=_remote_hint(f"{title} {location} {snippet}")), None))
        return out


# --------------------------------------------------------------------------- XING
class Xing(_Scraper):
    """xing.com job search, 20 per page. Reads the embedded GraphQL cache, falls back to the HTML cards."""
    name = "xing"
    BASE = "https://www.xing.com"
    page_size = 20
    # relevance order, no date filter: the page ceiling is just how deep we look

    def search(self, c, kw, page, since=None):  # no date filter on XING's side: the pipeline drops older jobs
        params = {"keywords": kw, "location": c.get("location", "Deutschland")}
        if page:
            params["page"] = page + 1
        return f"{self.BASE}/jobs/search", params

    def cards(self, html_text):
        jobs = self._from_cache(html_text or "")
        return [(j, None) for j in (self._from_html(html_text or "") if jobs is None else jobs)]

    def _from_cache(self, text):
        """Jobs from the embedded Apollo cache, or None if the page has no cache entries (-> use the HTML)."""
        found = re.findall(r'"VisibleJob:\d+\.[a-z0-9]+":(\{.*?"__typename":"VisibleJob".*?\})(?=,"[A-Z]|\}\})', text)
        if not found:
            return None
        out = []
        for raw in found:
            try:  # one odd entry must not lose the page
                d = json.loads(raw)
                title = d.get("title") or ""
                if not title:
                    continue
                url = (d.get("url") or (f"{self.BASE}/jobs/{d['slug']}" if d.get("slug") else "")).split("?")[0]
                company = (d.get("companyInfo") or {}).get("companyNameOverride") or \
                    (d["company"].get("name", "") if isinstance(d.get("company"), dict) else "")
                location = (d.get("location") or {}).get("city") or \
                    ", ".join(loc.get("city", "") for loc in d.get("locations") or [] if loc.get("city"))
                resps = ((d.get("summaryV2") or {}).get("content") or {}).get("keyResponsibilities") or []
                desc = "\n".join(resps) if isinstance(resps, list) else ""
                out.append(Job(source=self.name, title=title, company=company, location=location, url=url,
                               description=desc, posted=to_iso_datetime(d.get("refreshedAt")),
                               remote_hint=_remote_hint(f"{title} {location} {desc}")))
            except Exception:
                continue
        return out

    def _from_html(self, text):
        out = []
        for card in re.findall(r"<article[^>]*>(.*?)</article>", text, re.DOTALL):
            u = re.search(r'<a\s+[^>]*href="(/jobs/[^"]+)"', card)
            t = (re.search(r'data-testid="job-teaser-list-title"[^>]*>(.*?)</h2>', card, re.DOTALL)
                 or re.search(r'class="[^"]*Title[^"]*"[^>]*>(.*?)</h2>', card, re.DOTALL))
            title = html_line(t.group(1)) if t else ""
            if not u or not title:
                continue
            c = (re.search(r'data-xds="ProfileImage"[^>]*title="([^"]+)"', card)
                 or re.search(r'class="[^"]*Company[^"]*"[^>]*>(.*?)</p>', card, re.DOTALL))
            loc = re.search(r'class="[^"]*multi-location[^"]*"[^>]*>(.*?)</p>', card, re.DOTALL)
            location = html_line(loc.group(1)) if loc else ""
            desc = "\n".join(html_line(b) for b in
                             re.findall(r'<li class="[^"]*summary__Item[^"]*"[^>]*>(.*?)</li>', card, re.DOTALL))
            out.append(Job(source=self.name, title=title, company=html_line(c.group(1)) if c else "", location=location,
                           url=f"{self.BASE}{u.group(1).split('?')[0]}", description=desc,
                           remote_hint=_remote_hint(f"{title} {location} {desc}")))
        return out


# --------------------------------------------------------------------------- EnglishJobs.de
MONTHS = {m: i for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august",
                                      "september", "october", "november", "december"), 1)}


def _posted(text, today=None):
    """'November 1' (no year: the latest such date not in the future), 'today', '3 days ago' -> YYYY-MM-DD or ''."""
    t = (text or "").strip().lower()
    m = re.fullmatch(r"([a-z]+)\s+(\d{1,2})", t)
    if m and m.group(1) in MONTHS:
        today = today or datetime.now(timezone.utc).date()
        try:
            d = date(today.year, MONTHS[m.group(1)], int(m.group(2)))
        except ValueError:
            return ""
        return (d if d <= today else d.replace(year=today.year - 1)).isoformat()
    if t == "today":
        return (today or datetime.now(timezone.utc).date()).isoformat()
    if re.search(r"\b(yesterday|\d+\s*(?:hour|minute|day)s?\s+ago)\b", t):
        return parse_relative_time(t.replace("yesterday", "1 day"))[:10]
    return ""


class EnglishJobs(_Scraper):
    """EnglishJobs.de: jobs in Germany posted in English (it re-lists StepStone, jobg8 ... postings).
    Public search pages /jobs/<Words_With_Underscores>?page=N, 20 cards per page; its jobs count as English OK
    unless the text asks for German."""
    name = "englishjobs"
    BASE = "https://englishjobs.de"
    geo_filter = True
    page_size = 20
    delay = 2.0
    newest_first = True  # sorted by date, no date filter: paging stops at the first page older than the window

    def search(self, c, kw, page, since=None):
        slug = re.sub(r"\s+", "_", kw.strip())
        if not slug:
            return None, None
        params = {"sort": "date"}
        if page:
            params["page"] = page + 1
        return f"{self.BASE}/jobs/{slug}", params

    def cards(self, html_text):
        """-> [(Job, None)]. The job link is /clickout/<id>?<signed params that change on every page load>;
        only /clickout/<id> is kept, so the same job keeps the same URL (it still redirects to the posting)."""
        out = []
        parts = re.split(r'<div id="([0-9a-f]{16})" class="job js-job', html_text or "")
        for job_id, card in zip(parts[1::2], parts[2::2]):
            card = card.split("<!-- end result -->")[0]
            title = html_line((re.search(r'itemprop="title"[^>]*>(.*?)</h3>', card, re.S) or [None, ""])[1])
            if not title:
                continue
            items = [html_line(li) for li in re.findall(r"<li[^>]*>(.*?)</li>", card, re.S)]
            posted = next((p for p in map(_posted, items) if p), "")
            company, location = (items + ["", ""])[:2]
            if _posted(location):  # card without a location: second line is already the date
                location = ""
            snippet = re.search(r'<div class="[^"]*text-gray-400[^"]*"[^>]*>(.*?)</div>', card, re.S)  # not the icon
            text = html_line(re.sub(r"<img[^>]*>", "", snippet.group(1))) if snippet else ""
            out.append((Job(source=self.name, title=title, company=company, location=location,
                            url=f"{self.BASE}/clickout/{job_id}", description=text, posted=posted,
                            remote_hint="remote" if re.search(r"\bremote\b", f"{title} {location}", re.I) else ""),
                        None))
        return out
