"""Company career feeds (public ATS endpoints), driven by companies/<ats>.yaml (or one companies.yaml):
    - {name: Example GmbH, ats: personio, slug: example}
plus the boards jobhunter/discover.py found (ctx.company_feeds(), the company_feeds table).
Each platform has a pure parse_<ats>() (testable offline) and a fetch_<ats>(). Job.source is '<ats>:<slug>'."""
import logging
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import yaml

from ..core import Job, Source, first, to_iso

log = logging.getLogger("jobhunter")


def _tag(entry):
    return f"{entry['ats']}:{entry['slug']}"


def _company(entry):
    return entry.get("name") or entry["slug"]


def _job(entry, **kw):
    return Job(source=_tag(entry), company=kw.pop("company", None) or _company(entry), **kw)


# ---------------------------------------------------------------- Greenhouse
def parse_greenhouse(data, entry):
    for it in data.get("jobs", []):
        yield _job(entry, title=it.get("title", ""), location=(it.get("location") or {}).get("name", ""),
                   url=it.get("absolute_url", ""), description=it.get("content", ""), posted=to_iso(it.get("updated_at")))


def fetch_greenhouse(entry, http, ctx):
    d = http.json(f"https://boards-api.greenhouse.io/v1/boards/{entry['slug']}/jobs", params={"content": "true"})
    return list(parse_greenhouse(d, entry))


# ---------------------------------------------------------------------- Lever
def parse_lever(data, entry):
    for it in data if isinstance(data, list) else []:
        wt = (it.get("workplaceType") or "").lower()
        yield _job(entry, title=it.get("text", ""), location=(it.get("categories") or {}).get("location", ""),
                   url=it.get("hostedUrl", ""), apply_url=it.get("applyUrl", ""),
                   description=first(it, "descriptionPlain", "description"), posted=to_iso(it.get("createdAt")),
                   remote_hint=wt if wt in ("remote", "hybrid") else "")


def fetch_lever(entry, http, ctx):
    host = "api.eu.lever.co" if entry.get("eu") else "api.lever.co"
    out, skip, limit = [], 0, 100
    while True:
        page = http.json(f"https://{host}/v0/postings/{entry['slug']}", params={"mode": "json", "skip": skip, "limit": limit})
        out += list(parse_lever(page, entry))
        if not isinstance(page, list) or len(page) < limit:
            return out
        skip += limit


# ------------------------------------------------------------------- Personio
def parse_personio(xml_text, entry):
    domain = entry.get("domain", "personio.de")
    for pos in ET.fromstring(xml_text).findall("position"):
        parts = [f"{(jd.findtext('name') or '').strip()}\n{jd.findtext('value') or ''}"
                 for jd in pos.findall("jobDescriptions/jobDescription")]
        seniority = (pos.findtext("seniority") or "").strip()
        location = (pos.findtext("office") or "").strip()
        schedule = (pos.findtext("schedule") or "").strip()
        text = f"{location} {schedule}"
        remote_hint = "remote" if re.search(r"\b(remote|home.?office)\b", text, re.I) \
            else "hybrid" if re.search(r"\bhybrid\b", text, re.I) else ""
        yield _job(entry, title=(pos.findtext("name") or "").strip(), location=(pos.findtext("office") or "").strip(),
                   url=f"https://{entry['slug']}.jobs.{domain}/job/{(pos.findtext('id') or '').strip()}",
                   description="\n\n".join(parts) + (f"\n\nSeniority: {seniority}" if seniority else ""),
                   posted=to_iso(pos.findtext("createdAt")), remote_hint=remote_hint)


def fetch_personio(entry, http, ctx):
    params = {"language": entry["lang"]} if entry.get("lang") else None
    xml_text = http.text(f"https://{entry['slug']}.jobs.{entry.get('domain', 'personio.de')}/xml", params=params)
    return list(parse_personio(xml_text, entry))


# ------------------------------------------------------------- SmartRecruiters
def parse_smartrecruiters_list(data, entry):
    for it in data.get("content", []):
        loc = it.get("location") or {}
        yield _job(entry, title=it.get("name", ""), company=(it.get("company") or {}).get("name"),
                   location=", ".join(x for x in (loc.get("city"), loc.get("country", "").upper()) if x),
                   url=f"https://jobs.smartrecruiters.com/{entry['slug']}/{it.get('id', '')}",
                   posted=to_iso(it.get("releasedDate")), remote_hint="remote" if loc.get("remote") else "")


def fetch_smartrecruiters(entry, http, ctx):
    api = f"https://api.smartrecruiters.com/v1/companies/{entry['slug']}/postings"
    out, offset, limit = [], 0, 100
    while True:
        d = http.json(api, params={"limit": limit, "offset": offset})
        out += list(parse_smartrecruiters_list(d, entry))
        if len(d.get("content", [])) < limit:
            break
        offset += limit
    for job in out:  # the description needs a 2nd call: only for new, relevant jobs
        if ctx.known(job.url) or not ctx.relevant_title(job.title):
            continue
        pid = job.url.rsplit("/", 1)[-1]
        try:
            det = http.json(f"{api}/{pid}")
            sections = (det.get("jobAd") or {}).get("sections") or {}
            job.description = "\n\n".join(f"{s.get('title', '')}\n{s.get('text', '')}"
                                          for s in sections.values() if isinstance(s, dict))
            job.apply_url = det.get("applyUrl", "")
        except Exception as e:
            log.warning("smartrecruiters detail failed %s: %s", pid, e)
    return out


# ---------------------------------------------------------------------- Ashby
def _place(name, address):
    country = ((address or {}).get("postalAddress") or {}).get("addressCountry") or ""
    locality = ((address or {}).get("postalAddress") or {}).get("addressLocality") or name or ""
    return ", ".join(x for x in (locality, country) if x)


def ashby_location(it):
    """'Cologne, Germany; Berlin, Germany' from the main and secondary locations of one Ashby job."""
    places = [_place(it.get("location"), it.get("address"))]
    places += [_place(x.get("location"), x.get("address")) for x in it.get("secondaryLocations") or []]
    return "; ".join(dict.fromkeys(p for p in places if p))


def parse_ashby(data, entry):
    for it in data.get("jobs", []):
        if it.get("isListed") is False:
            continue
        wt = (it.get("workplaceType") or "").lower()
        hint = wt if wt in ("remote", "hybrid") else "remote" if it.get("isRemote") and not wt else ""
        yield _job(entry, title=(it.get("title") or "").strip(), location=ashby_location(it), url=it.get("jobUrl", ""),
                   apply_url=it.get("applyUrl", ""), description=first(it, "descriptionPlain", "descriptionHtml"),
                   posted=to_iso(it.get("publishedAt")), remote_hint=hint)


def fetch_ashby(entry, http, ctx):
    return list(parse_ashby(http.json(f"https://api.ashbyhq.com/posting-api/job-board/{entry['slug']}"), entry))


# ------------------------------------------------------------------ Recruitee
def recruitee_location(o):
    return o.get("location") or ", ".join(x for x in (o.get("city"), o.get("country")) if x)


def parse_recruitee(data, entry):
    for o in data.get("offers", []):
        if o.get("status", "published") != "published":
            continue
        hint = "remote" if o.get("remote") else "hybrid" if o.get("hybrid") else ""
        published = str(o.get("published_at") or o.get("created_at") or "").replace(" UTC", "+00:00").replace(" ", "T", 1)
        yield _job(entry, title=(o.get("title") or "").strip(), company=o.get("company_name"),
                   location=recruitee_location(o), url=o.get("careers_url", ""), apply_url=o.get("careers_apply_url", ""),
                   description="\n\n".join(x for x in (o.get("description"), o.get("requirements")) if x),
                   posted=to_iso(published), remote_hint=hint)


def fetch_recruitee(entry, http, ctx):
    return list(parse_recruitee(http.json(f"https://{entry['slug']}.recruitee.com/api/offers/"), entry))


FETCHERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever, "personio": fetch_personio,
            "smartrecruiters": fetch_smartrecruiters, "ashby": fetch_ashby, "recruitee": fetch_recruitee}


def fetch_company(entry, http, ctx):
    ats = entry.get("ats", "").lower()
    if ats not in FETCHERS:
        raise ValueError(f"unknown ATS '{ats}' for {entry.get('name')} (supported: {', '.join(FETCHERS)})")
    return FETCHERS[ats]({**entry, "ats": ats}, http, ctx)


# ------------------------------------------------------------- company registry
def companies_path(cfg):
    sources = cfg.get("sources") or {}
    if sources.get("ats", {}).get("companies_file"):
        return sources["ats"]["companies_file"]
    for name, opts in sources.items():
        if name.startswith("ats_") and opts.get("companies_file"):
            return opts["companies_file"]
    return "companies.yaml"


def load_companies(cfg):
    """Load entries from a YAML file or a directory of YAML files split by ATS type."""
    p = Path(companies_path(cfg))
    if not p.exists():
        log.warning("companies file %s not found, skipping company feeds", p)
        return []
    if p.is_dir():
        entries = []
        for file in sorted(p.glob("*.yaml")):
            entries.extend((yaml.safe_load(file.read_text(encoding="utf-8")) or {}).get("companies") or [])
        return entries
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("companies") or []


def check_slugs(cfg, http):
    """Try every company feed once (no detail calls). -> [{name, ats, slug, ok, jobs | error}]"""
    ctx = SimpleNamespace(known=lambda u: True, relevant_title=lambda t: False)
    out = []
    for e in load_companies(cfg):
        row = {"name": e.get("name"), "ats": e.get("ats"), "slug": e.get("slug")}
        try:
            out.append({**row, "ok": True, "jobs": len(fetch_company(e, http, ctx))})
        except Exception as ex:
            out.append({**row, "ok": False, "error": f"{type(ex).__name__}: {str(ex)[:100]}"})
    return out


class ATSPlatformSource(Source):
    """One ATS platform from a split company registry, runnable independently."""
    geo_filter = True

    def __init__(self, ats_type):
        self.ats_type = ats_type
        self.name = f"ats_{ats_type}"
        self.fetched_ok = set()  # '<ats>:<slug>' of the companies whose feed loaded in the last fetch

    def entries(self, cfg, ctx):
        """This platform's companies: companies/*.yaml, then the boards discover.py found that the list does not
        name (a company parked in the list with `enabled: false` stays off, whatever discovery says)."""
        listed = load_companies(cfg)
        named = {(str(e.get("ats", "")).lower(), str(e.get("slug", "")).lower()) for e in listed}
        found = getattr(ctx, "company_feeds", None) if ctx is not None else None
        extra = [e for e in (found() if found else []) if (e["ats"], e["slug"].lower()) not in named]
        return [e for e in listed + extra if str(e.get("ats", "")).lower() == self.ats_type]

    def fetch(self, cfg, http, ctx):
        self.fetched_ok = set()
        for entry in self.entries(cfg, ctx):
            if entry.get("enabled") is False:
                continue  # parked in companies/*.yaml with `enabled: false`
            try:
                jobs = fetch_company(entry, http, ctx)
                if entry.get("country"):  # e.g. DE: small-town office names are not in the location word lists
                    for job in jobs:
                        if entry["country"] not in (job.location or ""):
                            job.location = f"{job.location}, {entry['country']}" if job.location else entry["country"]
            except Exception as e:
                log.warning("%s %s failed: %s", self.ats_type, entry.get("slug"), e)
                continue
            self.fetched_ok.add(f"{self.ats_type}:{entry['slug']}")
            yield from jobs

    def raw_sample(self, cfg, http, query):
        for entry in load_companies(cfg):
            if entry.get("ats", "").lower() == self.ats_type:
                jobs = fetch_company(entry, http, ctx=SimpleNamespace(
                    known=lambda url: True,
                    relevant_title=lambda title: False,
                ))
                return {"name": entry["name"], "slug": entry["slug"], "jobs": jobs[:5]}
        return {"jobs": []}


