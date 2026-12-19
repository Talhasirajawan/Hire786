"""Company feed discovery: find the public career board (Personio, Greenhouse, Lever, Ashby, Recruitee,
SmartRecruiters) of the employers in the database, so the ats_* sources poll them once a day next to the lists in
companies/*.yaml. `main.py discover` (each cloud run) looks up `discovery.per_run` employers that were not looked up
yet, the most promising first (AI-rated software QA without German, then English OK, then most jobs).

A board is found by trying slugs made from the employer name (`slug_candidates`) on each platform's public API: an
unknown slug is a 404 everywhere except SmartRecruiters (200 with 0 jobs: it must have jobs and the same company
name). The first word of a name ("avelios" for "Avelios Medical") is only tried where the board names its company
(Greenhouse, Recruitee, SmartRecruiters), so another company's board is never taken. A board with more than
`max_jobs` jobs, or 50+ jobs with less than `min_germany_share` in Germany, is a global firm: remembered as
"global" and not polled (the job sites cover those). Results live in the company_feeds table (DB.save_feed)."""
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

from .core import Http, norm_company, norm_title
from .pipeline import exclusion
from .scoring import _GEO_STRIP, geo_ok
from .sources.ats import ashby_location, load_companies, recruitee_location

log = logging.getLogger("jobhunter")

DEFAULTS = {"enabled": True, "per_run": 40, "recheck_days": 90, "max_jobs": 1500, "min_germany_share": 0.2,
            "min_jobs_for_share": 50}
_TRANSLIT = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "é": "e", "è": "e", "á": "a", "à": "a",
                           "ó": "o", "ø": "o", "å": "a", "ç": "c", "ñ": "n"})
_LEGAL = {"gmbh", "mbh", "ag", "se", "kg", "kgaa", "co", "ug", "ev", "inc", "ltd", "llc", "limited", "plc", "bv", "nv",
          "sa", "sas", "sarl", "srl", "spa", "corp", "corporation", "holding", "holdings", "group", "gruppe",
          "deutschland", "germany", "europe", "international", "the"}


def settings(cfg):
    return {**DEFAULTS, **((cfg or {}).get("discovery") or {})}


def _words(name):
    words = re.split(r"[^a-z0-9]+", (name or "").lower().translate(_TRANSLIT))
    return [w for w in words if len(w) > 1 and w not in _LEGAL]


def slug_candidates(name):
    """Board names to try for an employer: 'Talon.One GmbH' -> ['talonone', 'talon-one']. Names of more than three
    words (after legal forms) are sentences, not company names: none."""
    w = _words(name)
    if not w or len(w) > 3:
        return []
    return list(dict.fromkeys(["".join(w), "-".join(w)]))


def first_word(name):
    """'Avelios Medical GmbH' -> 'avelios' (only tried where the board names its company); '' for one-word names
    and short first words ('IT & Internet Karriere')."""
    w = _words(name)
    return w[0] if len(w) > 1 and len(w[0]) >= 4 else ""


def same_company(a, b):
    """'Avelios' and 'Avelios Medical GmbH' are the same; 'Acme Tools Inc' and 'Acme Cloud GmbH' are not."""
    x, y = "".join(_words(a)), "".join(_words(b))
    return bool(x and y) and (x == y or x.startswith(y) or y.startswith(x))


# ---------------------------------------------------------------- one probe per platform
# -> None (no board under this slug) or {"name": company name the board shows or None, "locations": [...],
#    "titles": [...], "total": job count if more than the locations listed, "eu"/"domain": extra entry fields}
def _get(http, url, **kw):
    try:
        return http.get(url, **kw)
    except Exception as e:  # DNS error (Recruitee/Personio subdomains), timeout: no board here
        log.debug("discover: %s failed: %s", url, e)
        return None


def _ok(r):
    return r is not None and r.status_code == 200


def _json(r):
    """The JSON of a 200 answer, or None: some boards answer an unknown name with an HTML page (status 200)."""
    if not _ok(r):
        return None
    try:
        return r.json()
    except ValueError:
        return None


def probe_personio(http, slug):
    for domain in ("personio.de", "personio.com"):
        r = _get(http, f"https://{slug}.jobs.{domain}/xml")
        if _ok(r) and "<workzag-jobs" in (r.text or "")[:500]:
            try:
                positions = ET.fromstring(r.text).findall("position")
            except ET.ParseError:
                return None
            return {"name": None, "locations": [(x.findtext("office") or "").strip() for x in positions],
                    "titles": [(x.findtext("name") or "").strip() for x in positions],
                    **({"domain": domain} if domain != "personio.de" else {})}
    return None


def probe_greenhouse(http, slug):
    board = _json(_get(http, f"https://boards-api.greenhouse.io/v1/boards/{slug}"))
    if not isinstance(board, dict):
        return None
    jobs = (_json(_get(http, f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")) or {}).get("jobs") or []
    return {"name": board.get("name"), "locations": [(x.get("location") or {}).get("name", "") for x in jobs],
            "titles": [x.get("title", "") for x in jobs]}


def probe_lever(http, slug):
    for host, eu in (("api.lever.co", False), ("api.eu.lever.co", True)):
        posts = _json(_get(http, f"https://{host}/v0/postings/{slug}", params={"mode": "json"}))
        if isinstance(posts, list):
            return {"name": None, "locations": [(x.get("categories") or {}).get("location", "") for x in posts],
                    "titles": [x.get("text", "") for x in posts], **({"eu": True} if eu else {})}
    return None


def probe_ashby(http, slug):
    board = _json(_get(http, f"https://api.ashbyhq.com/posting-api/job-board/{slug}"))
    if not isinstance(board, dict):
        return None
    jobs = board.get("jobs") or []
    return {"name": None, "locations": [ashby_location(x) for x in jobs], "titles": [x.get("title", "") for x in jobs]}


def probe_recruitee(http, slug):
    board = _json(_get(http, f"https://{slug}.recruitee.com/api/offers/"))
    if not isinstance(board, dict):
        return None
    offers = board.get("offers") or []
    return {"name": offers[0].get("company_name") if offers else None,
            "locations": [recruitee_location(o) for o in offers], "titles": [o.get("title", "") for o in offers]}


def probe_smartrecruiters(http, slug):
    d = _json(_get(http, f"https://api.smartrecruiters.com/v1/companies/{slug}/postings", params={"limit": 100}))
    if not isinstance(d, dict):
        return None
    content = d.get("content") or []
    if not d.get("totalFound") or not content:  # any slug answers 200: only a board with jobs is one
        return None
    locs = [", ".join(x for x in ((c.get("location") or {}).get("city"),
                                  ((c.get("location") or {}).get("country") or "").upper()) if x) for c in content]
    return {"name": (content[0].get("company") or {}).get("name") or "", "locations": locs,
            "titles": [c.get("name", "") for c in content], "total": d["totalFound"]}


# (platform, probe, the board shows its company name: the first word of a name may be tried)
PROBES = (("personio", probe_personio, False), ("greenhouse", probe_greenhouse, True), ("lever", probe_lever, False),
          ("ashby", probe_ashby, False), ("recruitee", probe_recruitee, True),
          ("smartrecruiters", probe_smartrecruiters, True))


def _shares_a_title(mine, board):
    return bool({norm_title(t) for t in mine} & {norm_title(t) for t in board})


def find_feed(http, name, titles=None):
    """-> (entry {name, ats, slug, eu?, domain?} or None, job count, job locations) for one employer.
    titles: the employer's job titles in the database. A one-word name on a board that shows no company name
    (Personio, Lever, Ashby: "amazon" can be anyone's board) needs one of them on the board; None = not checked."""
    full, short = slug_candidates(name), first_word(name)
    one_word = len(_words(name)) == 1
    for ats, probe, named in PROBES:
        for slug in full + ([short] if named and short and short not in full else []):
            got = probe(http, slug)
            if not got:
                continue
            shown = got.get("name")
            if shown is not None and shown != "" and not same_company(shown, name):
                continue  # another company's board under this slug
            if slug not in full and not shown:
                continue  # first word only counts when the board's company name matches
            if ats == "smartrecruiters" and not shown:
                continue
            if titles is not None and not named and one_word and not _shares_a_title(titles, got.get("titles", [])):
                continue  # a common word as board name: only the employer's own jobs prove it is theirs
            entry = {"name": name, "ats": ats, "slug": slug}
            entry.update({k: got[k] for k in ("eu", "domain") if got.get(k)})
            return entry, got.get("total", len(got["locations"])), got["locations"]
    return None, 0, []


def in_germany(location, cfg):
    """A place open to Germany. Unlike geo_ok, a location that names no place ("Hybrid", "Remote") does not count."""
    named = re.sub(r"[^\w\s]", " ", _GEO_STRIP.sub(" ", location or "")).strip()
    return bool(named) and geo_ok(location, cfg)


def verdict(total, locations, cfg):
    """-> ("on" | "global", jobs in Germany). The Germany share comes from the locations seen (a sample of up to 100
    on SmartRecruiters) and is scaled to the total."""
    s = settings(cfg)
    share = sum(in_germany(loc, cfg) for loc in locations) / len(locations) if locations else 1.0
    de = round(share * total)
    if total > s["max_jobs"] or (total >= s["min_jobs_for_share"] and share < s["min_germany_share"]):
        return "global", de
    return "on", de


def probe_http(cfg):
    """Probes are single small GETs to many different hosts: a short pause and one retry are enough."""
    h = (cfg or {}).get("http") or {}
    return Http({**(cfg or {}), "http": {**h, "delay_seconds": 0.1, "retries": 1, "timeout": min(h.get("timeout", 25), 15)}})


def discover(db, cfg, http=None, limit=None, log=print):
    """Look up the boards of up to `limit` (discovery.per_run) employers. -> {checked, found, global, left}"""
    s = settings(cfg)
    out = {"checked": 0, "found": 0, "global": 0, "left": 0}
    if not s["enabled"]:
        return out
    http = http or probe_http(cfg)
    now = datetime.now(timezone.utc)
    listed = {norm_company(e.get("name") or e.get("slug")) for e in load_companies(cfg)}
    excluded, sizes = exclusion(cfg), db.company_sizes()
    names = [n for n in db.discovery_candidates((now - timedelta(days=s["recheck_days"])).isoformat(timespec="seconds"))
             if norm_company(n) not in listed and not excluded("", n) and sizes.get(norm_company(n)) != "agency"]
    todo = names[:limit or s["per_run"]]
    out["left"] = len(names) - len(todo)
    for name in todo:
        try:
            entry, total, locations = find_feed(http, name, db.employer_titles(name))
        except Exception as e:  # never stops the run; not saved, so the next run tries this employer again
            log(f"  {name}: lookup failed ({type(e).__name__}: {e})")
            continue
        status, de = verdict(total, locations, cfg) if entry else ("none", 0)
        db.save_feed(norm_company(name), name, entry, status, total, de, now.isoformat(timespec="seconds"))
        out["checked"] += 1
        if entry:
            out["found" if status == "on" else "global"] += 1
            log(f"  {name}: {entry['ats']}/{entry['slug']}, {total} jobs, {de} in Germany"
                + (" - global, not polled" if status == "global" else ""))
    db.commit()
    return out
