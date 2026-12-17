"""Shared building blocks: the Job record, the Source base class, the HTTP client and text/date/URL helpers."""
import hashlib
import html
import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import List, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

log = logging.getLogger("jobhunter")


# --------------------------------------------------------------------------- Job
@dataclass
class Job:
    source: str
    title: str
    company: str = ""
    location: str = ""
    url: str = ""
    apply_url: str = ""          # employer/ATS link if the source has one
    description: str = ""
    posted: str = ""             # YYYY-MM-DD or ISO datetime
    remote_hint: str = ""        # "remote" | "hybrid" | "" (from source flags)
    agency: bool = False         # source says: staffing agency / temp work posting
    # LinkedIn's applicant note ("Be an early applicant", "Over 200 applicants"); "" = LinkedIn shows none,
    # None = the source never says (every other source). Kept up to date by later runs (DB.upsert).
    applicants: Optional[str] = None
    # filled by scoring.enrich()
    remote: str = "unknown"      # remote | hybrid | onsite | unknown
    german_required: str = "unknown"  # required | likely | plus | no | unlikely | unknown
    german_reason: str = ""
    language: str = "unknown"    # de | en | mixed | unknown (language the posting is written in)
    english_ok: Optional[bool] = None
    skills: List[str] = field(default_factory=list)
    seniority: str = "unspecified"
    visa: bool = False
    top_company: bool = False    # big employer (jobhunter/top_companies.py)
    score: float = 0.0
    first_seen: str = ""

    @classmethod
    def from_row(cls, r):
        """Rebuild a Job from a DB row for re-scoring. Keeps the stored remote/hybrid flag (not always in the text)."""
        return cls(source=r["source"], title=r["title"], company=r["company"] or "", location=r["location"] or "",
                   url=r["url"], apply_url=r["apply_url"] or "", description=r["description"] or "",
                   posted=r["posted"] or "", remote_hint=r["remote"] if r["remote"] in ("remote", "hybrid") else "",
                   first_seen=r["first_seen"] or "")


# --------------------------------------------------------------------------- Source
class RetryNextRun(RuntimeError):
    """A source failed but should be fetched again on the next run, without its rest period
    (Adzuna switched to a fresh key)."""


class Source:
    """One job source; `name` is its key under `sources:` in config.yaml.
    fetch(cfg, http, ctx) yields Jobs. raw_sample(cfg, http, query) returns raw API data for `main.py inspect`.
    ctx: ctx.keywords (search terms), ctx.known(url) -> already stored, ctx.relevant_title(title) -> worth details.
    geo_filter = True: the source lists every country, so the pipeline keeps only locations open to Germany."""
    name = ""
    geo_filter = False

    def opts(self, cfg):
        return (cfg.get("sources") or {}).get(self.name) or {}

    def fetch(self, cfg, http, ctx):
        raise NotImplementedError

    def raw_sample(self, cfg, http, query):
        raise NotImplementedError


# --------------------------------------------------------------------------- HTTP
class PoliteRetry(Retry):
    """Retry that honours a short Retry-After but never sleeps for long ones: a site saying "come back in 5 hours"
    (e.g. a daily limit) would otherwise freeze the whole run. Long waits fall back to the short backoff, and the
    source fails for this run once its retries are used up."""
    MAX_WAIT = 60

    def get_retry_after(self, response):
        wait = super().get_retry_after(response)
        return wait if wait is None or wait <= self.MAX_WAIT else None


class Http:
    """requests wrapper: timeout, retries with backoff, polite delay between calls."""

    def __init__(self, cfg):
        h = (cfg or {}).get("http", {})
        self.timeout = h.get("timeout", 25)
        self.delay = h.get("delay_seconds", 0.4)
        self.s = requests.Session()
        retry = PoliteRetry(total=h.get("retries", 3), backoff_factor=1.5, status_forcelist=(429, 500, 502, 503, 504),
                      allowed_methods=frozenset(["GET", "POST"]), respect_retry_after_header=True)
        self.s.mount("https://", HTTPAdapter(max_retries=retry))
        self.s.headers["User-Agent"] = h.get("user_agent", "job-hunter/1.0 (personal job search)")

    def get(self, url, **kw):
        time.sleep(self.delay)
        return self.s.get(url, **{"timeout": self.timeout, **kw})

    def post(self, url, **kw):
        time.sleep(self.delay)
        return self.s.post(url, **{"timeout": self.timeout, **kw})

    def json(self, url, **kw):
        r = self.get(url, **kw)
        r.raise_for_status()
        return r.json()

    def text(self, url, **kw):
        r = self.get(url, **kw)
        r.raise_for_status()
        return r.text


# --------------------------------------------------------------------------- URLs, titles, companies
TRACKING_PARAMS = {"ref", "source", "gh_src", "trk", "fbclid", "gclid", "src"}
_GENDER_PAREN = re.compile(r"[\(\[]\s*[mwfdxgn*:/|,\s]+[\)\]]", re.I)
_GENDER_BARE = re.compile(r"\b[mwfdx](?:\s*[/|]\s*[mwfdx\*]){1,3}\b", re.I)
_TITLE_NOISE = re.compile(
    r"\b(all genders|remote|hybrid|homeoffice|home office|vollzeit|teilzeit|full[- ]time|part[- ]time)\b", re.I)
_COMPANY_SUFFIX = re.compile(
    r"\b(gmbh|mbh|ag|se|kg|ug|inc|ltd|llc|co|corp|haftungsbeschränkt|haftungsbeschraenkt)\b", re.I)


def norm_url(url):
    """Dedupe key: https, lower-case host, no trailing slash / fragment / tracking params."""
    if not url:
        return ""
    p = urlsplit(url.strip())
    q = [(k, v) for k, v in parse_qsl(p.query)
         if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS]
    return urlunsplit(("https", p.netloc.lower(), p.path.rstrip("/"), urlencode(q), ""))


def strip_tracking(url):
    """The URL without utm_* / tracking parameters, otherwise unchanged. Adzuna puts your app ID into utm_source of
    every job link, and job links end up in the public cloud database."""
    if not url or "?" not in url:
        return url or ""
    p = urlsplit(url.strip())
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
         if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS]
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), p.fragment))


def _squash(s):
    return re.sub(r"\s+", " ", re.sub(r"[^\w]+", " ", s)).strip()


def norm_title(title):
    t = _GENDER_BARE.sub(" ", _GENDER_PAREN.sub(" ", title or ""))
    return _squash(_TITLE_NOISE.sub(" ", t).lower())


def norm_company(name):
    return _squash(_COMPANY_SUFFIX.sub(" ", (name or "").lower()))


def applicant_level(note):
    """LinkedIn's applicant note -> "few" (early applicant, under 25), "some" (25-99), "many" (100+) or ""."""
    t = (note or "").lower()
    if "early applicant" in t or "first 25" in t:
        return "few"
    m = re.search(r"(\d[\d,.]*)\s*applicants", t)
    if not m:
        return ""
    n = int(re.sub(r"\D", "", m.group(1))) + ("over" in t)
    return "few" if n < 25 else "some" if n < 100 else "many"


def content_key(company, title):
    """Same company + same title (ignoring m/w/d, GmbH, 'remote' ...) = same job."""
    return hashlib.sha1(f"{norm_company(company)}|{norm_title(title)}".encode()).hexdigest()


# --------------------------------------------------------------------------- text
def strip_html(s):
    if not s:
        return ""
    if "&lt;" in s:
        s = html.unescape(s)
    s = re.sub(r"(?i)<\s*(br|/p|/li|/div|/h\d|/tr)\s*/?>", "\n", s)
    s = re.sub(r"(?i)<li[^>]*>", "- ", s)
    s = re.sub(r"<[a-zA-Z/!][^>]*>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\r\f\v ]+", " ", s)
    s = re.sub(r" *\n *", "\n", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def html_line(s):
    """HTML snippet -> one line of plain text (titles, company names, card fields). strip_html keeps line breaks."""
    if not s:
        return ""
    s = re.sub(r"<(style|script)[^>]*>.*?</\1>", "", s, flags=re.DOTALL)
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s))).strip()


# API keys that may sit inside request URLs: the Jooble key is part of its URL path, Adzuna's are query parameters.
# A failed request's error message repeats that URL.
SECRET_ENV_KEYS = ("ADZUNA_APP_ID", "ADZUNA_APP_KEY", "JOOBLE_API_KEY")
_EXTRA_KEY_NAME = re.compile(r"^ADZUNA_APP_(?:ID|KEY)_\d+$")                # more Adzuna keys: ADZUNA_APP_ID_2 ...
_SECRET_PATTERNS = [
    (re.compile(r"(/api/)[0-9A-Fa-f][0-9A-Fa-f-]{7,}"), r"\1***"),        # Jooble key in the URL path (also cut short)
    (re.compile(r"((?:app_id|app_key)=)[^&\s)'\"]+"), r"\1***"),          # Adzuna keys in the query string
]


def redact(text):
    """Text with API keys replaced by ***. Use it on anything shown or stored (run errors, run history): it is run
    BEFORE shortening, because a key cut in half no longer matches GitHub's log masking or an exact replace."""
    text = str(text)
    names = set(SECRET_ENV_KEYS) | {k for k in os.environ if _EXTRA_KEY_NAME.match(k)}
    for name in names:
        value = (os.getenv(name) or "").strip()
        if len(value) >= 6:
            text = text.replace(value, "***")
    for rx, repl in _SECRET_PATTERNS:
        text = rx.sub(repl, text)
    return text


def first(d, *keys, default=""):
    """First non-empty value among keys of dict d."""
    for k in keys:
        v = d.get(k)
        if v not in (None, "", [], {}):
            return v
    return default


# --------------------------------------------------------------------------- dates
def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_posted(value):
    """Safely parse a YYYY-MM-DD date or ISO datetime into a timezone-aware datetime."""
    if value in (None, ""):
        return None
    try:
        s = str(value).strip()
        if not s:
            return None
        if s.endswith(("Z", "z")):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (TypeError, ValueError, OverflowError):
        return None


def effective_posted(posted, first_seen=""):
    """Use posted when valid, otherwise fall back to first_seen."""
    return parse_posted(posted) or parse_posted(first_seen)


def to_iso_datetime(value):
    """YYYY-MM-DDTHH:MM:SS, YYYY-MM-DD or ''. Accepts ISO-ish strings, epoch seconds and epoch ms."""
    if value in (None, "", 0):
        return ""
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().isdigit()):
        v = float(value)
        try:
            return datetime.fromtimestamp(v / 1000 if v > 1e11 else v, tz=timezone.utc).isoformat(timespec="seconds")
        except (OverflowError, OSError, ValueError):
            return ""
    dt = parse_posted(value)
    if dt is None:
        return ""
    if "T" not in str(value).strip() and " " not in str(value).strip():
        return dt.date().isoformat()
    return dt.isoformat(timespec="seconds")


def to_iso(value):
    """YYYY-MM-DD or ''."""
    return to_iso_datetime(value)[:10]


def parse_relative_time(text, fallback_date=""):
    """'2 hours ago', 'vor 3 Stunden', '45m ago', 'gestern' -> ISO timestamp (now if nothing matches)."""
    now = datetime.now(timezone.utc)
    t = (text or "").lower().strip()
    for rx, unit in ((r"(\d+)\s*(?:min|minute)", "minutes"), (r"(\d+)\s*(?:hour|stunde|std)", "hours")):
        m = re.search(rx, t)
        if m:
            return (now - timedelta(**{unit: int(m.group(1))})).isoformat(timespec="seconds")
    if "gestern" in t:
        return (now - timedelta(days=1)).isoformat(timespec="seconds")
    m = re.search(r"(\d+)\s*(?:day|tag)", t)
    if m:
        return (now - timedelta(days=int(m.group(1)))).isoformat(timespec="seconds")
    return to_iso_datetime(fallback_date) if fallback_date else now.isoformat(timespec="seconds")
