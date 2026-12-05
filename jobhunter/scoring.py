"""Enrichment (language / remote / seniority / skills / visa) and scoring. Pure functions, no I/O."""
import re
from datetime import datetime, timedelta, timezone

from . import top_companies
from .core import effective_posted, strip_html

I = re.IGNORECASE


def _any(patterns):
    return re.compile("|".join(f"(?:{p})" for p in patterns), I)


EXPLICIT_NO = _any([
    r"keine\s+deutsch(?:kenntnisse)?", r"ohne\s+deutsch", r"no\s+german\s+(?:is\s+)?(?:required|needed)",
    r"german\s+(?:is\s+)?not\s+(?:required|needed)", r"deutsch(?:kenntnisse)?\s+(?:sind\s+)?nicht\s+erforderlich",
])
PLUS = _any([
    r"german\s+(?:is\s+)?(?:a\s+)?(?:plus|nice\s+to\s+have|advantage|beneficial)",
    r"deutsch(?:kenntnisse)?\s+(?:sind\s+)?(?:ein\s+)?(?:plus|vorteil|von\s+vorteil|wünschenswert)",
    r"(?:nice\s+to\s+have|a\s+plus)[^.\n]{0,20}german",
])
STRONG = _any([
    r"(?:fließend|fliessend|verhandlungssicher|muttersprachlich|sehr\s+gut(?:e|en)?)\w*\s+(?:in\s+)?deutsch",
    r"deutsch(?:kenntnisse)?[^.\n]{0,40}\b(?:c1|c2|b2)\b", r"\b(?:c1|c2|b2)\b[^.\n]{0,30}deutsch",
    r"(?:fluent|native|business[- ]level|proficient)[^.\n]{0,25}german",
    r"german[^.\n]{0,25}(?:fluent|native|c1|c2|b2)", r"sehr\s+gute\s+deutschkenntnisse",
])
WORKLANG_EN = _any([
    r"english\s+(?:is\s+)?(?:our\s+)?(?:working|company|corporate)\s+language",
    r"englisch\s+als\s+(?:arbeits|firmen|unternehmens)sprache", r"working\s+language\s+is\s+english",
    r"we\s+work\s+in\s+english",
])
LIKELY = _any([r"deutschkenntnisse", r"gute[^.\n]{0,15}deutsch", r"german\s+(?:language\s+)?(?:skills|proficiency)",
               r"speak\s+german"])

DE_WORDS = set("und der die das mit für wir sie ein eine bei von zu im ist sind werden auf als oder aus nach "
               "ihre ihr deine dein unser unsere haben wird auch".split())
EN_WORDS = set("the and with for you we our to of in will is are as or from your have has be an on at that "
               "this".split())


_RX_CACHE = {}


def _user_rx(patterns):
    """Compile a user-supplied regex list from config.yaml -> language. Bad patterns are skipped."""
    key = tuple(patterns or ())
    if key not in _RX_CACHE:
        ok = []
        for p in key:
            try:
                re.compile(p)
                ok.append(p)
            except re.error:
                pass
        _RX_CACHE[key] = _any(ok) if ok else None
    return _RX_CACHE[key]


def lang_cfg(cfg):
    return (cfg or {}).get("language", {}) or {}


def detect_language(text, ratio=1.5, min_words=4):
    words = re.findall(r"[a-zäöüß]+", (text or "").lower()[:4000])
    de = sum(1 for w in words if w in DE_WORDS)
    en = sum(1 for w in words if w in EN_WORDS)
    if de + en < min_words:
        return "unknown"
    if de > en * ratio:
        return "de"
    if en > de * ratio:
        return "en"
    return "mixed"


ENGLISH_LISTING_SOURCES = {"englishjobs"}  # sites that only list jobs for English speakers


def german_verdict(text, lang, cfg=None, english_listing=False):
    """Returns (verdict, reason). Order: explicit 'no German' > user OK patterns > 'German is a plus' >
    strong requirement > user required patterns > English working language > weak hints >
    English-only job site > page language."""
    lc = lang_cfg(cfg)
    checks = [
        (EXPLICIT_NO, "no", "says no German needed"),
        (_user_rx(lc.get("extra_ok_patterns")), "no", "matches your 'English OK' pattern"),
        (PLUS, "plus", "German is only a plus"),
        (STRONG, "required", "asks for fluent / B2+ German"),
        (_user_rx(lc.get("extra_required_patterns")), "required", "matches your 'German required' pattern"),
        (WORKLANG_EN, "no", "English is the working language"),
        (LIKELY, "likely", "mentions German skills"),
        (_user_rx(lc.get("extra_likely_patterns")), "likely", "matches your 'German likely' pattern"),
    ]
    for rx, verdict, why in checks:
        if rx is None:
            continue
        m = rx.search(text)
        if m:
            return verdict, f"{why}: \"{m.group(0)[:60]}\""
    if english_listing:  # only a snippet is known; the text above can still say German is required
        return "no", "listed on an English-jobs site and the text does not ask for German"
    if lang == "de":
        return ("likely" if lc.get("german_text_means_likely", True) else "unknown"), "posting is written in German"
    if lang == "en":
        return "unlikely", "posting is written in English"
    return "unknown", "no description / no language signal"


def english_ok_from(german_required, lang):
    if german_required in ("no", "plus", "unlikely"):
        return True
    if german_required == "required":
        return False
    if german_required == "likely":
        return None if lang == "en" else False
    return None


REMOTE_STRONG = _any([r"100\s*%\s*remote", r"fully[\s-]remote", r"remote[\s-]first", r"vollst[aä]ndig\s+remote",
                      r"komplett\s+remote", r"work\s+from\s+anywhere", r"voll\s+remote"])
HYBRID = _any([r"hybrid", r"home\s?office", r"mobiles?\s+arbeiten", r"mobile\s+work", r"remote\s+work",
               r"teilweise\s+remote", r"work\s+from\s+home", r"flexible\s+work\s+location"])


def detect_remote(job):
    loc_title = f"{job.location} {job.title}".lower()
    if "remote" in loc_title or "homeoffice" in job.location.lower():
        return "remote"
    if job.remote_hint == "remote" or REMOTE_STRONG.search(job.description or ""):
        return "remote"
    if job.remote_hint == "hybrid" or HYBRID.search(f"{job.title} {job.description}"):
        return "hybrid"
    return "onsite" if job.location else "unknown"


STUDENT = re.compile(r"werkstudent|praktik|\bintern(?:ship)?\b|ausbildung|azubi|duales?\s+studium|"
                     r"bachelor-?arbeit|master-?arbeit|\bthesis\b", I)
WORKING_STUDENT = re.compile(r"werkstudent|working[- ]student|studentische\s+(?:hilfskraft|mitarbeit)", I)
VERY_SENIOR = re.compile(r"\b(?:lead|principal|staff|head(?:\s+of)?|director|vp|vice[- ]president)\b", I)
SENIOR = re.compile(r"\b(?:senior|sr\.?|leiter(?:in)?|leitung|architect|architekt(?:in)?|manager)\b", I)
JUNIOR = re.compile(r"\b(?:junior|jr\.?|entry|graduate|berufseinsteiger(?:in)?|trainee|einsteiger(?:in)?|"
                    r"absolvent(?:in)?)\b", I)


def detect_seniority(title):
    if WORKING_STUDENT.search(title):  # own dashboard view, no student penalty
        return "working_student"
    if STUDENT.search(title):
        return "student"
    if JUNIOR.search(title):
        return "junior"
    if VERY_SENIOR.search(title):
        return "very_senior"
    if SENIOR.search(title):
        return "senior"
    return "unspecified"


VISA = re.compile(r"blue\s*card|visa\s+sponsor|visum|relocation|relocat|umzugs|sponsoring|work\s+permit", I)


def _kw_regex(kw):
    return re.compile(r"(?<!\w)" + re.escape(kw), I)


def title_matches(title, keywords):
    return any(_kw_regex(k).search(title or "") for k in keywords)


# Testing of AI / LLM systems: evaluation, evals, red teaming. Only next to an AI word: "Clinical Evaluation" and
# "Red Team Operator" are other jobs.
_AI_WORD = r'(?:\bai\b|\bki\b|\bllms?\b|gen ?ai|\bagents?\b)'
AI_EVAL = (r'(?:' + _AI_WORD + r'[\w &/,()-]{0,25}?(?:evaluation|\bevals?\b|red[- ]?team)'
           r'|(?:evaluation|\bevals?\b|red[- ]?team)[\w &/,()-]{0,25}?' + _AI_WORD + r')')

QA_TEST_TITLE = re.compile(
    r'(?:\bqa\b|\bsqa\b|\bqe\b|\buat\b|quality|sdet|qualität|playwright|cypress|selenium|' + AI_EVAL + r'|'
    # "automation" alone also means process / business / building automation: only these forms count
    r'automation[- ]?(?:engineer|tester|test|developer)|automatisierungs(?:ingenieur|test)|'
    r'\btest(?:ing|s|er|ers|en)?\b|softwaretest|testautomatisier|testmanager|testmanagement|teststrateg|'
    r'testingenieur|testanalyst|testarchitekt|testkoordinator|systemtest|integrationstest|abnahmetest|'
    r'testengineer|testentwickl|testexpert|testspezialist|testleit|testberat|'  # German compounds: Testengineering ...
    r'software[- ]?(?:verification|validation|verifikation|validierung))',     # software only, not hardware V&V
    I,
)

NON_SQA_TEST_TITLE = re.compile(
    r'(?:\bfsqa\b|flight|mechanical|electrical|pcba|non-destructive|\bait\b|\bmait\b|wafer|mems|heat pump|'
    r'electro-optical|photonics|\boptik\b|battery testing|automotive manufacturing|power tool|vehicle test|'
    r'hardware-tester|pos hardware|simulationssysteme|prüfstand|antriebstechnik|umweltsimulation|\bemv\b|'
    r'hochfrequenz|account executive|\bscada\b|\bplc\b|\brpa\b|marketing automation|supplier quality|'
    r'regulatory affairs|quality inspector|supply chain quality|quality technician|quality investigator|'
    r'hardware testing|schwerpunkt hardware|hardware-tests|\blabview\b|penetration|pentest|test ?driver|testfahrer|uipath|intelligent automation|robotic process|\bqa\s*/\s*qc\b)',
    I,
)


def qa_test_title_matches(title):
    return bool(QA_TEST_TITLE.search(title or ""))


def non_sqa_test_title_matches(title):
    return bool(NON_SQA_TEST_TITLE.search(title or ""))


# Titles that name software QA outright. Generic ones ("Quality Engineer", "Test Engineer", "Testingenieur",
# "Automation Engineer", "QA Specialist" ...) also exist in hardware, factories and labs: they need software context.
STRONG_QA_TITLE = re.compile(
    r'sdet|(?:engineer|developer) in test|\bqe\b|\buat\b|' + AI_EVAL + r'|'
    r'software[- ]?test|softwaretest|software[- ]?qa|software[- ]?quality|softwarequalität|'
    r'qualitätssicherung software|test[- ]?automation|testautomatis|automation[- ]?test|automated test|'
    r'automatisierungstest|qa[- ]?(?:automation|engineer|analyst|lead|tester)|'
    r'test[- ]?(?:analyst|manager|architect|lead|coordinator)|testanalyst|testmanager|testarchitekt|testkoordinator|'
    r'selenium|cypress|playwright|appium|istqb', I)
# Words that put a job in software (title or description). "IT" only in capitals: "it" is an English word.
SOFTWARE_CONTEXT = re.compile(
    r'software|(?-i:\bIT\b)|\bsw\b|sdet|\bweb\b|webapp|web-?anwendung|mobile|\bapps?\b|\bapis?\b|\bcloud|saas|'
    r'front-?end|back-?end|full-?stack|devops|ci/cd|jenkins|gitlab|github|\bjira\b|selenium|cypress|playwright|'
    r'appium|postman|python|\bjava\b|javascript|typescript|\bc#|\.net\b|kotlin|\bsql\b|microservice|agile|'
    r'\bscrum\b|\bsap\b|salesforce|\bcrm\b|\berp\b|e-?commerce|fintech|\bgames?\b|firmware|embedded', I)
# Words that put a job in hardware, factories, labs or plants.
HARDWARE_CONTEXT = re.compile(
    r'elektronik|electronics?\b|hardware|prüfstand|test ?bench|teststand|mechanik|mechanical|mechanisch|'
    r'mechatron|erprobung|versuchs|werkstoff|messtechnik|\bemv\b|\bemc\b|batter|baugruppe|\bpcb|platine|'
    r'produktion|production line|fertigung|manufactur|montage|assembly line|lieferant|supplier|wareneingang|'
    r'lebensmittel|\bfood\b|chemie|chemical|\blabor|laboratory|test (?:&|and) measurement|messgerät|pharma|\bgmp\b|schweiß|welding|metall|kunststoff|'
    r'\bcnc\b|\bsps\b|\bplc\b|prozessleittechnik|gebäudeautomation|halbleiter|semiconductor|wafer|\basic\b|'
    r'\bfpga\b|optronic|antenna|hochfrequenz|oszilloskop|oscilloscope|löten|solder|iso 9001|iatf|\bfmea\b|'
    r'\b8d\b|\bppap\b|\bapqp\b|\bspc\b', I)


# German (and some English) quality titles that in Germany almost always mean factory / lab quality work.
# Kept only with clear software evidence in the description.
FACTORY_QUALITY_TITLE = re.compile(
    r'qualitätssicher|qualitätsprüf|qualitätskontroll|qualitätsmanage|qualitätsingenieur|qualitätstechni|'
    r'qualitätsspezialist|qualitätsfachkraft|qualitätsbeauftragt|\bqs[- ]|\bqm\b|quality control|quality manager', I)
# English quality titles that say nothing about software (Quality Engineer, Quality Specialist ...): in Germany
# mostly factory, hardware or lab quality. Kept only with clear software evidence in the description.
GENERIC_QUALITY_TITLE = re.compile(
    r'quality[- ]?(?:engineer|manager|specialist|lead|expert|consultant)|qualitätsingenieur|qualitätsmanag', I)


def software_qa_verdict(title, description=""):
    """-> (keep, reason). Is this a software QA / test automation job?
    1. the title must look like QA / testing and not like hardware testing (QA_TEST_TITLE, NON_SQA_TEST_TITLE)
    2. a software word in the title keeps it; a hardware / factory word in the title drops it
    3. titles that name software QA (SDET, QA Engineer, Test Automation, Testmanager ...) are kept
    4. generic quality titles (Quality Engineer, Qualitätsingenieur ...) need software evidence in the description:
       at least 2 software words and more software than hardware words; no description = dropped
    5. other generic titles (Test Engineer, Testingenieur ...) are decided by the description: more hardware /
       factory words than software words drops them; no description = kept (no evidence)"""
    title = title or ""
    if not qa_test_title_matches(title):
        return False, "No matching QA/testing title keyword"
    if non_sqa_test_title_matches(title):
        return False, "Title matches a non-software or hardware testing exclusion"
    if SOFTWARE_CONTEXT.search(title):
        return True, ""
    # Elektrotechnik: title only (software ads often list it as an accepted degree in the description)
    if HARDWARE_CONTEXT.search(title) or re.search("elektrotechn", title, I):
        return False, "Hardware, factory or lab role (title)"
    if STRONG_QA_TITLE.search(title) or (re.search(r"\bqa\b|quality assurance", title, I)
                                         and re.search(r"\btest", title, I)):   # "QA-Spezialist ... Testing"
        return True, ""
    text = strip_html(description or "")
    software, hardware = len(SOFTWARE_CONTEXT.findall(text)), len(HARDWARE_CONTEXT.findall(text))
    if FACTORY_QUALITY_TITLE.search(title):
        if software >= 2 and software > hardware:
            return True, ""
        return False, "German quality title without clear software context (factory / lab quality)"
    if GENERIC_QUALITY_TITLE.search(title):
        if software >= 2 and software > hardware:
            return True, ""
        return False, "Generic quality title without software evidence"
    if hardware > software:
        return False, "Generic quality / test title; the description is about hardware, factories or labs"
    return True, ""


def software_qa_title(title):
    """Title-only check: could this be a software QA job? (decides whether a source fetches its description)"""
    return software_qa_verdict(title)[0]


def find_skills(text, skills):
    out = []
    for s in skills:
        if re.search(r"(?<![\w])" + re.escape(s) + r"(?![\w])", text, I):
            out.append(s)
    return out


def all_keywords(cfg):
    roles = cfg.get("roles", {})
    kws = []
    for r in roles.get("active", []):
        kws += roles.get(r, [])
    return kws


def relevance_keywords(cfg):
    return all_keywords(cfg) + cfg.get("relevance", {}).get("extra_title_words", [])


def enrich(job, cfg, sizes=None):
    """Fill the detected fields and the score. `sizes`: AI company sizes (DB.company_sizes()) for the top-company
    check; without them only companies/top.yaml counts."""
    job.description = strip_html(job.description)
    text = f"{job.title}\n{job.description}"
    lc = lang_cfg(cfg)
    lang = detect_language(job.description or job.title, lc.get("ratio", 1.5), lc.get("min_words", 4))
    job.language = lang
    job.german_required, job.german_reason = german_verdict(text, lang, cfg,
                                                            english_listing=job.source in ENGLISH_LISTING_SOURCES)
    job.english_ok = english_ok_from(job.german_required, lang)
    job.remote = detect_remote(job)
    job.seniority = detect_seniority(job.title)
    job.skills = find_skills(text, cfg.get("skills", []))
    job.visa = bool(VISA.search(text))
    job.top_company = top_companies.is_top(job.company, top_companies.load(),
                                           (sizes or {}).get(top_companies.key(job.company)))
    job.score = score(job, cfg)
    return job


def explain(job, cfg):
    """List of (reason, points). score() is their sum clamped to 0..100."""
    w = cfg.get("scoring", {})
    parts = []
    add = lambda why, pts: parts.append((why, pts)) if pts else None
    if title_matches(job.title, relevance_keywords(cfg)):
        add("title matches a search keyword", w.get("title_match", 30))
    if job.skills:
        add(f"{len(job.skills)} skills: {', '.join(job.skills[:6])}",
            min(len(job.skills) * w.get("skill_each", 3), w.get("skill_cap", 18)))
    if job.english_ok is True:
        add("English is fine", w.get("english_ok", 15))
    if job.german_required == "required":
        add("German required", w.get("german_required", -35))
    elif job.german_required == "likely" and job.english_ok is False:
        add("German likely needed", w.get("german_likely", -15))
    elif job.english_ok is None:
        add("language unknown", w.get("german_unknown", 0))
    add(f"work mode: {job.remote}", {"remote": w.get("remote", 12), "hybrid": w.get("hybrid", 6)}.get(job.remote, 0))
    seniority = "mid" if job.seniority == "unspecified" else job.seniority
    add(f"seniority preference ({seniority})", w.get(f"seniority_{seniority}", 0))
    if job.seniority == "student":
        add("student / intern role", w.get("student", -30))
    if job.top_company:
        add("top company", w.get("top_company", 10))
    if job.posted or job.first_seen:
        posted_at = effective_posted(job.posted, job.first_seen)
        if posted_at is not None:
            age = datetime.now(timezone.utc) - posted_at
            if timedelta(0) <= age <= timedelta(days=7):
                add("posted in the last 7 days", w.get("fresh_7d", 5))
    neg = cfg.get("filters", {}).get("negative_words", [])
    # whole words only: "Sales" must not hit "Salesforce QA", nor "ALTEN" the word "gestalten"
    if neg and re.search(r"(?<!\w)(?:" + "|".join(re.escape(n) for n in neg) + r")(?!\w)",
                         f"{job.title} {job.company}", I):
        add("negative keyword in title/company", w.get("negative_keyword", -25))
    return parts


def score(job, cfg):
    return round(max(0.0, min(100.0, float(sum(p for _, p in explain(job, cfg))))), 1)


_GEO_STRIP = re.compile(r"\b(remote|hybrid|home\s?office|on-?site|fully|work\s+from\s+home|wfh|flexible|all)\b", I)


def geo_ok(location, cfg):
    """True if a location string fits 'Germany or open to Germany'.
    Empty / just 'Remote' -> True (benefit of the doubt). 'Remote - US', 'London, UK' -> False.
    'Berlin', 'Remote (EU)', 'London, UK; Munich, Germany' -> True."""
    loc = (location or "").strip()
    if not re.sub(r"[^\w\s]", " ", _GEO_STRIP.sub(" ", loc)).strip():
        return True

    # Uppercase ISO country codes are unambiguous; keep this check case-sensitive so
    # lowercase "de" in place names such as "Rio de Janeiro" is not treated as Germany.
    if re.search(r"(?:,\s*|\b)(?:DE|DEU)\b", loc):
        return True

    g = cfg.get("geo", {}) or {}
    configured_codes = []
    for key in ("country_codes", "eu_country_codes"):
        configured_codes.extend(g.get(key, []) or [])
    # Also accept explicitly uppercase code-shaped entries from existing geo lists.
    for w in g.get("allow_words", []) + g.get("german_places", []):
        if re.fullmatch(r"[A-Z]{2,3}", str(w)):
            configured_codes.append(w)
    for code in configured_codes:
        code = str(code).strip()
        if code and re.fullmatch(r"[A-Z]{2,3}", code):
            if re.search(r"(?:,\s*|\b)" + re.escape(code) + r"\b", loc):
                return True

    words = g.get("allow_words", []) + g.get("german_places", [])
    return any(re.search(r"(?<!\w)" + re.escape(w) + r"(?!\w)", loc, I) for w in words)
