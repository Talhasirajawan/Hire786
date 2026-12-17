"""Job sources with a JSON API. One class per source; the class `name` is its key under `sources:` in config.yaml.
Bundesagentur, Arbeitnow (Germany), Adzuna, Jooble (keys in .env)."""
import base64
import logging
import os
import re
from urllib.parse import urlsplit

import requests

from ..core import Job, RetryNextRun, Source, first, strip_tracking, to_iso, to_iso_datetime

log = logging.getLogger("jobhunter")
OPEN_TO_GERMANY = re.compile(r"\b(germany|deutschland|dach|europe|european|eu|emea)\b", re.I)
UPPERCASE_DE_CODE = re.compile(r"(?:,\s*|\b)(?:DE|DEU)\b")


def _location_opens_to_germany(location):
    text = f"{location or ''}"
    return bool(OPEN_TO_GERMANY.search(text) or UPPERCASE_DE_CODE.search(text))


def _sample(data, key):
    return {"top_level_keys": list(data.keys()), "first_items": data.get(key, [])[:2]}


def _window(ctx):
    """-> (since, window_days) of this run for this source, or (None, None) when there is no window."""
    since = getattr(ctx, "since", None)
    return since, (getattr(ctx, "window_days", None) if since else None)


def _cap(ctx, search):
    """Tell the pipeline a search stopped at the page ceiling while pages were still full."""
    if getattr(ctx, "cap_hit", None):
        ctx.cap_hit(search)


# --------------------------------------------------------------------------- Bundesagentur
class Bundesagentur(Source):
    """Bundesagentur für Arbeit (unofficial public API behind arbeitsagentur.de/jobsuche). No key.
    Search /pc/v6/jobs, details /pc/v4/jobdetails/{base64(refnr)}. Field names verified Nov 2026 (`inspect` re-checks)."""
    name = "bundesagentur"
    BASE = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc"
    HEAD = {"X-API-Key": "jobboerse-jobsuche", "Accept": "application/json"}
    PUBLIC = "https://www.arbeitsagentur.de/jobsuche/jobdetail/{ref}"

    def items(self, data):
        for k in ("ergebnisliste", "stellenangebote"):
            if isinstance(data.get(k), list):
                return data[k]
        return []

    def _name(self, v):
        return first(v, "name", "bezeichnung") if isinstance(v, dict) else (v or "")

    def _location(self, it):
        """v6: stellenlokationen = [{adresse: {ort, ...}}, ...]; older shape: arbeitsort dict."""
        cities = []
        for loc in it.get("stellenlokationen") or []:
            ort = (loc.get("adresse") or {}).get("ort")
            if ort and ort not in cities:
                cities.append(ort)
        if not cities:
            ao = it.get("arbeitsort")
            if isinstance(ao, dict):
                return ", ".join(c for c in (ao.get("ort"), ao.get("region")) if c)
            if ao:
                cities = [ao]
        if len(cities) > 3:
            return "; ".join(cities[:3]) + f" (+{len(cities) - 3} more)"
        return "; ".join(cities)

    def _homeoffice(self, it, remote_mode):
        if it.get("homeofficemoeglich"):
            typ = str(it.get("homeofficetyp") or "").upper()
            return "remote" if "VOLL" in typ or (it.get("homeofficeprozent") or 0) >= 80 else "hybrid"
        return "hybrid" if remote_mode == "ho" else ""

    def parse_item(self, it, remote_mode=None):
        """-> (Job, refnr) or None."""
        ref = first(it, "referenznummer", "refnr")
        if not ref:
            return None
        posted = first(it, "datumErsteVeroeffentlichung", "aktuelleVeroeffentlichungsdatum", "aenderungsdatum") or \
            (it.get("veroeffentlichungszeitraum") or {}).get("von", "")
        return Job(source=self.name, title=first(it, "stellenangebotsTitel", "titel", "beruf", "hauptberuf"),
                   company=self._name(first(it, "firma", "arbeitgeber")), location=self._location(it),
                   url=self.PUBLIC.format(ref=ref), apply_url=first(it, "externeUrl"), posted=to_iso(posted),
                   remote_hint=self._homeoffice(it, remote_mode)), ref

    def fetch(self, cfg, http, ctx):
        c = self.opts(cfg)
        size, ceiling = c.get("size", 50), c.get("pages", 20)
        days = _window(ctx)[1]
        modes = [None] + (["ho"] if c.get("include_remote_search", True) else [])  # "ho" = home-office pass
        seen, details_left = set(), c.get("max_details_per_run", 300)
        for kw in ctx.keywords:
            for mode in modes:
                for page in range(1, ceiling + 1):
                    params = {"was": kw, "angebotsart": 1, "page": page, "size": size, "pav": "false"}
                    if days:
                        params["veroeffentlichtseit"] = days
                    if mode:
                        params["arbeitszeit"] = mode
                    items = self.items(http.json(f"{self.BASE}/v6/jobs", headers=self.HEAD, params=params))
                    for parsed in filter(None, (self.parse_item(it, mode) for it in items)):
                        job, ref = parsed
                        if ref in seen:
                            continue
                        seen.add(ref)
                        if details_left > 0 and not ctx.known(job.apply_url or job.url) and ctx.relevant_title(job.title):
                            details_left -= 1
                            self.details(job, ref, http)
                        yield job
                    if len(items) < size:
                        break
                else:
                    _cap(ctx, f"'{kw}'")

    def details(self, job, ref, http):
        """Add description / apply link / agency flag from the details call. False if the call failed."""
        try:
            d = http.json(f"{self.BASE}/v4/jobdetails/{base64.b64encode(ref.encode()).decode()}", headers=self.HEAD)
        except Exception as e:  # a failed detail call should not kill the run
            log.warning("bundesagentur details failed for %s: %s", ref, e)
            return False
        job.description = first(d, "stellenangebotsBeschreibung", "beschreibung")
        job.apply_url = job.apply_url or first(d, "externeUrl")
        job.company = job.company or self._name(first(d, "firma", "arbeitgeber"))
        # only the details response says whether this is a staffing agency / temp-work posting
        job.agency = bool(d.get("istPrivateArbeitsvermittlung") or d.get("istArbeitnehmerUeberlassung"))
        return True

    def raw_sample(self, cfg, http, query):
        data = http.json(f"{self.BASE}/v6/jobs", headers=self.HEAD,
                         params={"was": query or "QA Automation", "angebotsart": 1, "page": 1, "size": 2})
        out = {"top_level_keys": list(data.keys()), "first_items": self.items(data)[:2]}
        ref = first(out["first_items"][0], "referenznummer", "refnr") if out["first_items"] else ""
        if ref:
            d = http.json(f"{self.BASE}/v4/jobdetails/{base64.b64encode(ref.encode()).decode()}", headers=self.HEAD)
            out["first_item_details"] = {k: (v[:150] + "..." if isinstance(v, str) and len(v) > 150 else v)
                                         for k, v in d.items()}
        return out


# --------------------------------------------------------------------------- Arbeitnow
class Arbeitnow(Source):
    """arbeitnow.com public job board API. No key and no keyword search: relevance is filtered by the pipeline."""
    name = "arbeitnow"
    URL = "https://www.arbeitnow.com/api/job-board-api"

    def parse(self, data, allowed_hosts=None):
        """allowed_hosts e.g. ['arbeitnow.com']; the API also returns .ch/.nl/.co.uk sites (other countries)."""
        for it in data.get("data", []):
            host = urlsplit(it.get("url") or "").netloc.lower().removeprefix("www.")
            if allowed_hosts and host not in allowed_hosts:
                # other country site: keep only remote jobs that say they are open to Germany/DACH/EU
                if not (it.get("remote") and _location_opens_to_germany(f"{it.get('location', '')} {it.get('title', '')}")):
                    continue
            yield Job(source=self.name, title=it.get("title", ""), company=it.get("company_name", ""),
                      location=it.get("location", ""), url=it.get("url", ""), description=it.get("description", ""),
                      posted=to_iso(it.get("created_at")), remote_hint="remote" if it.get("remote") else "")

    def fetch(self, cfg, http, ctx):
        c = self.opts(cfg)
        since = _window(ctx)[0]
        for page in range(1, c.get("pages", 20) + 1):
            params = {"page": page, **({"visa_sponsorship": "true"} if c.get("visa_only") else {})}
            data = http.json(self.URL, params=params)
            if not data.get("data"):
                break
            yield from self.parse(data, c.get("allowed_hosts", ["arbeitnow.com"]))
            # newest first (roughly): a page that is entirely older than the window means we are done
            if since and all((to_iso(it.get("created_at")) or "9999") < since.date().isoformat() for it in data["data"]):
                break
        else:
            _cap(ctx, "the job board")

    def raw_sample(self, cfg, http, query):
        return _sample(http.json(self.URL), "data")


# --------------------------------------------------------------------------- Adzuna
class Adzuna(Source):
    """Adzuna API (Germany). Needs free ADZUNA_APP_ID / ADZUNA_APP_KEY in .env (developer.adzuna.com).
    More keys: ADZUNA_APP_ID_2 / ADZUNA_APP_KEY_2, _3 ... One key per run: a run that hits the key's usage limit
    (HTTP 429 "Usage limits exceeded") fails as usual and the next run takes the next key, after the last one the
    first again. The key in use is remembered in meta `adzuna:key` (0 = the first key).
    A switch to a key that has not failed yet skips the rest period (RetryNextRun: the very next run uses it); once
    every key failed in a row (`adzuna:failed`), the rest period applies until a run works again."""
    name = "adzuna"
    URL = "https://api.adzuna.com/v1/api/jobs/de/search/{page}"
    KEY_META = "adzuna:key"
    FAILED_META = "adzuna:failed"  # usage-limit failures in a row, any key; a good run sets it back to 0

    def parse(self, data):
        for it in data.get("results", []):
            yield Job(source=self.name, title=it.get("title", ""),
                      company=(it.get("company") or {}).get("display_name", ""),
                      location=(it.get("location") or {}).get("display_name", ""),
                      url=strip_tracking(it.get("redirect_url", "")),  # its utm_source is your app ID
                      description=it.get("description", ""),
                      posted=to_iso_datetime(it.get("created")))

    @staticmethod
    def _key_pairs():
        """[(number, {"app_id", "app_key"})] for every complete key pair in the environment, in order 1, 2, 3 ..."""
        pairs = []
        for n in range(1, 10):
            sfx = "" if n == 1 else f"_{n}"
            app_id, app_key = os.getenv(f"ADZUNA_APP_ID{sfx}"), os.getenv(f"ADZUNA_APP_KEY{sfx}")
            if app_id and app_key:
                pairs.append((n, {"app_id": app_id, "app_key": app_key}))
        return pairs

    @staticmethod
    def _usage_limit(e):
        """True when Adzuna refused the request because the key's usage limit is reached (HTTP 429). The HTTP client
        retries 429s first, so it usually arrives as a RetryError ("too many 429 error responses")."""
        if isinstance(e, requests.HTTPError):
            return getattr(e.response, "status_code", None) == 429
        return isinstance(e, requests.exceptions.RetryError) and "429" in str(e)

    def fetch(self, cfg, http, ctx):
        pairs = self._key_pairs()
        if not pairs:
            log.warning("adzuna: ADZUNA_APP_ID / ADZUNA_APP_KEY not set, skipping")
            return
        meta_get, meta_set = getattr(ctx, "meta_get", None), getattr(ctx, "meta_set", None)
        i = int((meta_get(self.KEY_META, 0) if meta_get else 0) or 0) % len(pairs)
        num, keys = pairs[i]
        if len(pairs) > 1:
            log.info("adzuna: using key %d of %d", num, len(pairs))
        c = self.opts(cfg)
        days = _window(ctx)[1]
        try:
            for kw in ctx.keywords:
                for page in range(1, c.get("pages", 20) + 1):
                    params = {**keys, "what": kw, "results_per_page": 50, "sort_by": "date",
                              **({"max_days_old": days} if days else {})}
                    jobs = list(self.parse(http.json(self.URL.format(page=page), params=params)))
                    yield from jobs
                    if len(jobs) < 50:
                        break
                else:
                    _cap(ctx, f"'{kw}'")
        except (requests.HTTPError, requests.exceptions.RetryError) as e:
            if not self._usage_limit(e):
                raise
            if len(pairs) == 1:
                raise RuntimeError(f"key {num} hit its usage limit; add another key or wait for the reset") from None
            nxt = (i + 1) % len(pairs)
            failed = int((meta_get(self.FAILED_META, 0) if meta_get else 0) or 0) + 1
            if meta_set:
                meta_set(self.KEY_META, nxt)
                meta_set(self.FAILED_META, failed)
            msg = f"key {num} hit its usage limit; the next run uses key {pairs[nxt][0]}"
            if failed < len(pairs):  # the next key is still fresh: try it on the very next run
                raise RetryNextRun(msg) from None
            raise RuntimeError(msg) from None
        if meta_set and meta_get and str(meta_get(self.FAILED_META, 0) or 0) != "0":
            meta_set(self.FAILED_META, 0)

    def raw_sample(self, cfg, http, query):
        pairs = self._key_pairs()
        if not pairs:
            return {"error": "set ADZUNA_APP_ID and ADZUNA_APP_KEY in .env"}
        keys = pairs[0][1]
        params = {**keys, "what": query or "QA Automation", "results_per_page": 2}
        return _sample(http.json(self.URL.format(page=1), params=params), "results")


# --------------------------------------------------------------------------- Jooble
class Jooble(Source):
    """Jooble API. Needs JOOBLE_API_KEY in .env (key needs approval: jooble.org/api/about)."""
    name = "jooble"

    def parse(self, data):
        for it in data.get("jobs", []):
            yield Job(source=self.name, title=it.get("title", ""), company=it.get("company", ""),
                      location=it.get("location", ""), url=it.get("link", ""),
                      description=it.get("snippet", ""), posted=to_iso(it.get("updated")))

    def _post(self, http, body):
        r = http.post(f"https://de.jooble.org/api/{os.getenv('JOOBLE_API_KEY')}", json=body)
        r.raise_for_status()
        return r.json()

    def fetch(self, cfg, http, ctx):
        if not os.getenv("JOOBLE_API_KEY"):
            log.warning("jooble: JOOBLE_API_KEY not set, skipping")
            return
        for kw in ctx.keywords:  # no date filter on Jooble's side: the pipeline drops jobs older than the window
            for page in range(1, self.opts(cfg).get("pages", 20) + 1):
                jobs = list(self.parse(self._post(http, {"keywords": kw, "location": "Deutschland", "page": page})))
                if not jobs:
                    break
                yield from jobs
            else:
                _cap(ctx, f"'{kw}'")

    def raw_sample(self, cfg, http, query):
        if not os.getenv("JOOBLE_API_KEY"):
            return {"error": "set JOOBLE_API_KEY in .env"}
        return _sample(self._post(http, {"keywords": query or "QA", "location": "Deutschland"}), "jobs")
