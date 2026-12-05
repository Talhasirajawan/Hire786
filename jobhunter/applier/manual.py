"""Manual apply: the job fields Generate application needs, from the page of a job link the user pasted.

Title, company, location, date and ad come from the page's schema.org JobPosting data (most job boards and ATS
career pages embed it as application/ld+json), the ad otherwise from the page text. Whatever is still missing is
listed in `need`, so the dashboard asks the user only for that: the ad text (login wall, blocked, nearly empty or
expired page) and / or the title and company (a page without job data)."""
import json

from ..core import strip_html, to_iso
from .flow import job_gone

MIN_AD_CHARS = 300
MAX_AD_CHARS = 12000


def _postings(ld_texts):
    """JobPosting objects in the page's JSON-LD blocks (also inside lists and @graph)."""
    found = []

    def walk(node):
        if isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            kind = node.get("@type")
            if "JobPosting" in (kind if isinstance(kind, list) else [kind]):
                found.append(node)
            walk(node.get("@graph"))

    for text in ld_texts or []:
        try:
            walk(json.loads(text))
        except (TypeError, ValueError):  # a broken or non-JSON script block
            continue
    return found


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _company(posting):
    org = posting.get("hiringOrganization")
    org = org[0] if isinstance(org, list) and org else org
    return _text(org.get("name")) if isinstance(org, dict) else _text(org)


def _location(posting):
    place = posting.get("jobLocation")
    place = place[0] if isinstance(place, list) and place else place
    address = place.get("address") if isinstance(place, dict) else None
    if isinstance(address, dict):
        country = address.get("addressCountry")
        country = country.get("name") if isinstance(country, dict) else country
        return ", ".join(x for x in (_text(address.get("addressLocality")), _text(country)) if x)
    if _text(address):
        return _text(address)
    return "Remote" if posting.get("jobLocationType") == "TELECOMMUTE" else ""


def job_from_page(page, given=None):
    """page: {"url", "title", "text", "ld"} from HiretronBrowser.read_page(); given: what the user typed (title,
    company, description). -> {"title", "company", "location", "posted", "description", "need", "reason"}.
    With a non-empty `need`, `title` is a suggestion (the page title) for the user to correct."""
    given = {k: _text((given or {}).get(k)) for k in ("title", "company", "description")}
    posting = (_postings((page or {}).get("ld")) or [{}])[0]
    text = _text((page or {}).get("text"))
    ad = strip_html(_text(posting.get("description"))).strip()
    gone = not given["description"] and job_gone(text)
    description = given["description"] or next((t for t in (ad, text) if len(t) >= MIN_AD_CHARS), "")
    info = {"title": given["title"] or _text(posting.get("title")),
            "company": given["company"] or _company(posting),
            "location": _location(posting), "posted": to_iso(posting.get("datePosted")),
            "description": "" if gone else description[:MAX_AD_CHARS], "need": [], "reason": ""}
    reasons = []
    if not info["description"]:
        info["need"].append("description")
        reasons.append("The page says this job is no longer available: paste the job ad text if you still have it."
                       if gone else "This page does not show the job ad (login, blocked or very short page): "
                                    "paste the job ad text.")
    missing = [k for k in ("title", "company") if not info[k]]
    if missing:
        info["need"] += missing
        reasons.append(f"Could not read the job {' and '.join(missing)} from this page: please check them.")
        info["title"] = info["title"] or _text((page or {}).get("title"))
    info["reason"] = " ".join(reasons)
    return info
