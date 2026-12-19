"""Job sources with a JSON API. One class per source; the class `name` is its key under `sources:` in config.yaml.
Bundesagentur, Arbeitnow (Germany), Adzuna, Jooble (keys in .env)."""
import base64
import json
import logging
import os
import re
from urllib.parse import urlsplit

import requests

from ..core import Job, Source, first, strip_tracking, to_iso, to_iso_datetime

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


def broad_keywords(keywords):
    """Keywords minus the ones that only re-find another keyword's jobs on an all-words search (Adzuna): a keyword
    whose words include every word of another one ('QA Automation Engineer' vs 'QA Automation', case-insensitive),
    and repeats of the same words in another order."""
    sets = [frozenset(k.lower().split()) for k in keywords]
    return [k for i, (k, s) in enumerate(zip(keywords, sets))
            if s and not any(o and o < s for o in sets) and s not in sets[:i]]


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


# --------------------------------------------------------------------------- API keys
class KeyRing:
    """A source's API keys from numbered env vars (NAME, NAME_2 ... NAME_9), used one at a time. When the key in
    use hits its usage limit (HTTP 429), the same run carries on with the next key (after the last one the first
    again) and remembers it in meta `<source>:key` (0 = the first key), so the next run starts with it. A run fails
    only when every key is used up. `names`: the env vars that together make one key (Adzuna: app ID + app key)."""

    def __init__(self, label, source, names, ctx):
        self.label, self.meta = label, f"{source}:key"
        self.keys = []  # [(number, {env name: value})]
        for n in range(1, 10):
            sfx = "" if n == 1 else f"_{n}"
            vals = {name: os.getenv(name + sfx) for name in names}
            if all(vals.values()):
                self.keys.append((n, vals))
        self._get, self._set = getattr(ctx, "meta_get", None), getattr(ctx, "meta_set", None)
        saved = (self._get(self.meta, 0) if self._get else 0) or 0
        self.i = int(saved) % len(self.keys) if self.keys else 0
        self.used = 1  # keys used in this run
        if len(self.keys) > 1:
            log.info("%s: using key %d of %d", source, self.keys[self.i][0], len(self.keys))

    def __bool__(self):
        return bool(self.keys)

    @staticmethod
    def usage_limit(e):
        """True when the API refused the request because the key's usage limit is reached (HTTP 429). The HTTP
        client retries 429s first, so it usually arrives as a RetryError ("too many 429 error responses")."""
        if isinstance(e, requests.HTTPError):
            return getattr(e.response, "status_code", None) == 429
        return isinstance(e, requests.exceptions.RetryError) and "429" in str(e)

    def call(self, request):
        """request(key values) -> result. On a usage limit: the next key, same request; error when all are used up."""
        while True:
            try:
                return request(self.keys[self.i][1])
            except (requests.HTTPError, requests.exceptions.RetryError) as e:
                if not self.usage_limit(e):
                    raise
                self._next()

    def _next(self):
        num = self.keys[self.i][0]
        if len(self.keys) == 1:
            raise RuntimeError(f"key {num} hit its usage limit; add another key or wait for the reset") from None
        if self.used >= len(self.keys):
            raise RuntimeError(f"all {len(self.keys)} {self.label} keys hit their usage limit; "
                               "wait for the reset or add another key") from None
        self.i, self.used = (self.i + 1) % len(self.keys), self.used + 1
        log.warning("%s: key %d hit its usage limit, carrying on with key %d", self.label, num, self.keys[self.i][0])
        if self._set:
            self._set(self.meta, self.i)  # the next run starts with this key


# --------------------------------------------------------------------------- Adzuna
class Adzuna(Source):
    """Adzuna API (Germany). Needs free ADZUNA_APP_ID / ADZUNA_APP_KEY in .env (developer.adzuna.com).
    More keys: ADZUNA_APP_ID_2 / ADZUNA_APP_KEY_2, _3 ... used one at a time (KeyRing: the same run carries on with
    the next key when one hits its usage limit, meta `adzuna:key`)."""
    name = "adzuna"
    URL = "https://api.adzuna.com/v1/api/jobs/de/search/{page}"
    ENV = ("ADZUNA_APP_ID", "ADZUNA_APP_KEY")

    def parse(self, data):
        for it in data.get("results", []):
            yield Job(source=self.name, title=it.get("title", ""),
                      company=(it.get("company") or {}).get("display_name", ""),
                      location=(it.get("location") or {}).get("display_name", ""),
                      url=strip_tracking(it.get("redirect_url", "")),  # its utm_source is your app ID
                      description=it.get("description", ""),
                      posted=to_iso_datetime(it.get("created")))

    @staticmethod
    def _params(key):
        return {"app_id": key["ADZUNA_APP_ID"], "app_key": key["ADZUNA_APP_KEY"]}

    def fetch(self, cfg, http, ctx):
        keys = KeyRing("Adzuna", self.name, self.ENV, ctx)
        if not keys:
            log.warning("adzuna: ADZUNA_APP_ID / ADZUNA_APP_KEY not set, skipping")
            return
        c = self.opts(cfg)
        days = _window(ctx)[1]
        # skip_narrow_keywords: Adzuna returns only jobs with every word searched, so narrower word lists cost a
        # request each and find nothing new (checked Dec 2026: 129 of 130 jobs also came from the broader words)
        words = broad_keywords(ctx.keywords) if c.get("skip_narrow_keywords") else ctx.keywords
        for kw in words:
            for page in range(1, c.get("pages", 20) + 1):
                params = {"what": kw, "results_per_page": 50, "sort_by": "date",
                          **({"max_days_old": days} if days else {})}
                data = keys.call(lambda key: http.json(self.URL.format(page=page),
                                                       params={**self._params(key), **params}))
                jobs = list(self.parse(data))
                yield from jobs
                if len(jobs) < 50:
                    break
            else:
                _cap(ctx, f"'{kw}'")

    def raw_sample(self, cfg, http, query):
        keys = KeyRing("Adzuna", self.name, self.ENV, None)
        if not keys:
            return {"error": "set ADZUNA_APP_ID and ADZUNA_APP_KEY in .env"}
        params = {**self._params(keys.keys[0][1]), "what": query or "QA Automation", "results_per_page": 2}
        return _sample(http.json(self.URL.format(page=1), params=params), "results")


# --------------------------------------------------------------------------- Jooble
class Jooble(Source):
    """Jooble API. Needs JOOBLE_API_KEY in .env (key needs approval: de.jooble.org/api/about; a key from another
    country's site gets HTTP 403 here). More keys: JOOBLE_API_KEY_2, _3 ... used one at a time like Adzuna's
    (KeyRing, meta `jooble:key`): a key allows about 100 requests a day (then HTTP 429, Retry-After of hours).
    Jooble's search is loose ("QA Engineer" = thousands of jobs, mostly not QA), so a run asks only for what is new:
    datecreatedfrom = start of the run's window, `results_per_page` jobs a request (default 100), `pages` per
    search word (default 1), at most `budget` requests a run (0 = no limit) so runs end before the daily limits.
    The next run starts at the word after the last one searched (meta `jooble:next`). Meta `jooble:word_stats` =
    {word: [requests, QA titles]} so words that never bring QA jobs can be dropped."""
    name = "jooble"
    ENV = ("JOOBLE_API_KEY",)
    NEXT_META, STATS_META = "jooble:next", "jooble:word_stats"

    def parse(self, data):
        for it in data.get("jobs", []):
            yield Job(source=self.name, title=it.get("title", ""), company=it.get("company", ""),
                      location=it.get("location", ""), url=it.get("link", ""),
                      description=it.get("snippet", ""), posted=to_iso(it.get("updated")))

    @staticmethod
    def _post(http, key, body):
        r = http.post(f"https://de.jooble.org/api/{key['JOOBLE_API_KEY']}", json=body)
        r.raise_for_status()
        return r.json()

    def fetch(self, cfg, http, ctx):
        keys = KeyRing("Jooble", self.name, self.ENV, ctx)
        words = list(ctx.keywords)
        if not keys or not words:
            if not keys:
                log.warning("jooble: JOOBLE_API_KEY not set, skipping")
            return
        c = self.opts(cfg)
        per_page, pages = int(c.get("results_per_page", 100)), int(c.get("pages", 1))
        budget = int(c.get("budget", 0) or 0)
        since = _window(ctx)[0]
        get, put = getattr(ctx, "meta_get", None), getattr(ctx, "meta_set", None)
        is_qa = getattr(ctx, "relevant_title", None) or (lambda title: False)
        start = int((get(self.NEXT_META, 0) if get else 0) or 0) % len(words)
        stats = json.loads((get(self.STATS_META) if get else None) or "{}")
        used = 0
        try:
            for n in range(len(words)):
                kw = words[(start + n) % len(words)]
                for page in range(1, pages + 1):  # pages limited on purpose: no page-ceiling warning
                    if budget and used >= budget:
                        log.info("jooble: %d requests used (budget), the next run starts at '%s'", used, kw)
                        return
                    body = {"keywords": kw, "location": "Deutschland", "page": page, "ResultOnPage": per_page,
                            **({"datecreatedfrom": since.date().isoformat()} if since else {})}
                    jobs = list(self.parse(keys.call(lambda key: self._post(http, key, body))))
                    used += 1
                    s = stats.setdefault(kw, [0, 0])
                    s[0], s[1] = s[0] + 1, s[1] + sum(1 for j in jobs if is_qa(j.title))
                    yield from jobs
                    if len(jobs) < per_page:
                        break
                if put:
                    put(self.NEXT_META, (start + n + 1) % len(words))
        finally:
            if put:
                put(self.STATS_META, json.dumps(stats, ensure_ascii=False))

    def raw_sample(self, cfg, http, query):
        keys = KeyRing("Jooble", self.name, self.ENV, None)
        if not keys:
            return {"error": "set JOOBLE_API_KEY in .env"}
        body = {"keywords": query or "QA", "location": "Deutschland"}
        return _sample(self._post(http, keys.keys[0][1], body), "jobs")
