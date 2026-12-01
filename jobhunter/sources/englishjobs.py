"""EnglishJobs.de: jobs in Germany that are posted in English (it re-lists StepStone, jobg8 ... postings).
Read from its public search pages, /jobs/<Words_With_Underscores>?page=N, 20 cards per page."""
import re
from datetime import date, datetime, timezone

from ..core import Job, html_line, parse_relative_time
from .scrapers import _Scraper

BASE = "https://englishjobs.de"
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
    name = "englishjobs"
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
        return f"{BASE}/jobs/{slug}", params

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
                            url=f"{BASE}/clickout/{job_id}", description=text, posted=posted,
                            remote_hint="remote" if re.search(r"\bremote\b", f"{title} {location}", re.I) else ""),
                        None))
        return out
