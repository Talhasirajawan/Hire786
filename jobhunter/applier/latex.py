"""Fill the LaTeX templates (templates/*.tex) with the applicant's facts and Claude's validated content.

Everything that is not template code goes through escape(). Job titles, employers, dates, education and
certificates always come from the profile facts, never from Claude's content (spec: anti-goals)."""
import re
from pathlib import Path

TEMPLATES = Path(__file__).parent / "templates"

HEADINGS = {
    "en": {"profile": "Profile", "work": "Professional Experience", "education": "Education", "skills": "Skills",
           "projects": "Projects", "certs": "Certifications & Achievements", "languages": "Spoken Languages",
           "present": "Present", "location": "Location", "email": "Email", "phone": "Phone",
           "linkedin": "LinkedIn", "github": "GitHub", "babel": "english"},
    "de": {"profile": "Profil", "work": "Berufserfahrung", "education": "Ausbildung", "skills": "Kenntnisse",
           "projects": "Projekte", "certs": "Zertifikate & Auszeichnungen", "languages": "Sprachen",
           "present": "heute", "location": "Wohnort", "email": "E-Mail", "phone": "Telefon",
           "linkedin": "LinkedIn", "github": "GitHub", "babel": "ngerman"},
}

_ESCAPES = {
    "\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#",
    "_": r"\_", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}", '"': r"\textquotedbl{}",
}
# emoji, pictographs, dingbats, variation selectors and joiners: TeX Gyre Heros has no glyphs for them
_NO_GLYPH = re.compile("[\U00010000-\U0010FFFF\u2600-\u27BF\uFE00-\uFE0F\u200D]")


def escape(text):
    """Plain text -> LaTeX-safe text (one pass, so an escape is never escaped twice)."""
    text = _NO_GLYPH.sub("", str(text or ""))
    return "".join(_ESCAPES.get(ch, ch) for ch in text)


def _url(url):
    return str(url or "").replace("\\", "/").replace("%", r"\%").replace("#", r"\#")


def _fill(template, values):
    return re.sub(r"%%([A-Z_]+)%%", lambda m: values.get(m.group(1), ""), template)


def _preamble(lang):
    text = (TEMPLATES / "preamble.tex").read_text(encoding="utf-8")
    return _fill(text, {"BABEL": r"\usepackage[%s]{babel}" % HEADINGS[lang]["babel"]})


def _lang(lang):
    return "de" if lang == "de" else "en"


def _dates(start, end, h):
    start, end = (start or "").strip(), (end or "").strip()
    if start and not end:
        end = h["present"]
    return " – ".join(escape(x) for x in (start, end) if x)


def _bullets(texts, top_space=True):
    if not texts:
        return ""
    items = "\n".join(r"      \item " + escape(t) for t in texts)
    return ("    \\begin{cvbullets}\n" + ("      \\vspace{4pt}\n" if top_space else "") + items
            + "\n    \\end{cvbullets}%")


def _content_bullets(content, key, entry, fallback=2):
    """Bullet texts for one facts entry: Claude's (validated) bullets, or the entry's first profile bullets."""
    for item in content.get(key) or []:
        if item.get("id") == entry["id"]:
            texts = [b.get("text", "") for b in item.get("bullets") or [] if b.get("text")]
            if texts:
                return texts
    return entry["bullets"][:fallback]


def _contact(facts, h):
    cells = []
    if facts.get("location"):
        cells.append(r"\textbf{%s:} %s" % (h["location"], escape(facts["location"])))
    if facts.get("linkedin"):
        shown = re.sub(r"^https?://(www\.)?", "", facts["linkedin"]).rstrip("/")
        cells.append(r"\textbf{%s:} \href{%s}{%s}" % (h["linkedin"], _url(facts["linkedin"]), escape(shown)))
    if facts.get("email"):
        cells.append(r"\textbf{%s:} %s" % (h["email"], escape(facts["email"])))
    if facts.get("phone"):
        cells.append(r"\textbf{%s:} %s" % (h["phone"], escape(facts["phone"])))
    if facts.get("github"):
        shown = re.sub(r"^https?://(www\.)?", "", facts["github"]).rstrip("/")
        cells.append(r"\textbf{%s:} \href{%s}{%s}" % (h["github"], _url(facts["github"]), escape(shown)))
    rows = []
    for i in range(0, len(cells), 2):
        pair = cells[i:i + 2] + [""] * (2 - len(cells[i:i + 2]))
        rows.append("  %s & %s \\\\[4pt]" % tuple(pair))
    return "\n".join(rows)


def _permit(facts, lang):
    text = facts.get("work_permit_de") if lang == "de" and facts.get("work_permit_de") else facts.get("work_permit")
    return (text or "").strip()


def _availability(facts, lang):
    text = facts.get("availability_de") if lang == "de" and facts.get("availability_de") else facts.get("availability")
    return (text or "").strip()


def _work(facts, content, h):
    blocks = []
    for entry in facts.get("work") or []:
        where = escape(entry.get("company_location"))
        blocks.append("\\cventryfull\n  {%s%s}\n  {%s}\n  {%s}\n  {%%\n%s\n  }" % (
            _dates(entry.get("start_date"), entry.get("end_date"), h), (r" \newline " + where) if where else "",
            escape(entry.get("company_name")), escape(entry.get("job_title")),
            _bullets(_content_bullets(content, "work", entry))))
    return "\n\n\\vspace{10pt}\n\n".join(blocks)


def _education(facts, h):
    blocks = []
    for e in facts.get("education") or []:
        degree = " in ".join(x for x in (e.get("type_of_degree"), e.get("degree")) if x)
        where = escape(e.get("education_location"))
        lines = ([e["institution_name"]] if e.get("institution_name") else []) + [d for d in e.get("details") or [] if d]
        blocks.append("\\cventryedu\n  {%s%s}\n  {%s}\n  {%%\n%s\n  }" % (
            _dates(e.get("start_year"), e.get("end_year"), h), (r" \newline " + where) if where else "",
            escape(degree), _bullets(lines, top_space=False)))
    return "\n\n\\vspace{8pt}\n\n".join(blocks)


def _language(x):
    level = (x.get("proficiency") or "").strip()
    if not level:
        return x["language"]
    # "C2 (Proficient)" already has brackets: "English – C2 (Proficient)", not "English (C2 (Proficient))"
    return f"{x['language']} – {level}" if "(" in level else f"{x['language']} ({level})"


def _skills(facts, content, h):
    groups = [g for g in (content.get("skills") or []) if g.get("items")] or facts.get("skills") or []
    rows = [r"\cvrow{%s}{%s}" % (escape(g.get("domain")), " | ".join(escape(i) for i in g.get("items") or []))
            for g in groups if g.get("items")]
    langs = [_language(x) for x in facts.get("languages") or [] if x.get("language")]
    if langs:
        rows.append(r"\cvrow{%s}{%s}" % (escape(h["languages"]), " | ".join(escape(x) for x in langs)))
    return r"\cvtable{%s}" % "\n  ".join(rows) if rows else ""


def _projects(facts, content, h):
    chosen = {p.get("id") for p in content.get("projects") or []} if "projects" in content else None
    blocks = []
    for entry in facts.get("projects") or []:
        if chosen is not None and entry["id"] not in chosen:
            continue
        where = escape(entry.get("location"))
        blocks.append("\\cventryshort\n  {%s%s}\n  {%s}\n  {%%\n%s\n  }" % (
            _dates(entry.get("start_date"), entry.get("end_date"), h), (r" \newline " + where) if where else "",
            escape(entry.get("name")), _bullets(_content_bullets(content, "projects", entry), top_space=False)))
    if not blocks:
        return ""
    return "\\section{%s}\n\n%s" % (escape(h["projects"]), "\n\n\\vspace{8pt}\n\n".join(blocks))


def _sort_key(when):
    m = re.match(r"(?:(\d{1,2})\.)?(\d{4})", (when or "").strip())
    return (int(m.group(2)), int(m.group(1) or 0)) if m else (0, 0)


def _certs(facts, h):
    rows = [(c.get("issue_year") or "", c.get("certificate") or "") for c in facts.get("certifications") or []]
    rows += [(a.get("date") or "", a.get("text") or "") for a in facts.get("achievements") or []]
    rows = sorted([r for r in rows if r[1]], key=lambda r: _sort_key(r[0]), reverse=True)
    if not rows:
        return ""
    body = "\n  ".join(r"\cvrow{%s}{%s}" % (escape(w), escape(t.rstrip(".") + ".")) for w, t in rows)
    return "\\section{%s}\n\\cvtable{%s}" % (escape(h["certs"]), body)


def _signature(facts, today, signature, rule=True):
    place = ", ".join(x for x in (escape(facts.get("city")), today.strftime("%d.%m.%Y")) if x)
    image = r"\includegraphics[height=2.0cm]{signature.png} \\[6pt]" + "\n" if signature else ""
    top = "\\vspace{8pt}\n\\noindent{\\color{accentblue}\\rule{\\linewidth}{1.2pt}}\n\n" if rule else ""
    return (top + "\\vspace{16pt}\n\\noindent\\begin{minipage}{\\linewidth}\n%s \\\\[6pt]\n%s%s\n\\end{minipage}"
            % (place, image, escape(facts.get("name"))))


def render_cv(facts, content, lang, today, signature):
    """The CV as LaTeX source. `signature` is a path (or None); the tex refers to it as signature.png."""
    lang = _lang(lang)
    h = HEADINGS[lang]
    availability = _availability(facts, lang)
    profile = escape(content.get("profile") or facts.get("summary"))
    if availability:
        profile += r" \textbf{%s}" % escape(availability)
    permit = _permit(facts, lang)
    return _fill((TEMPLATES / "cv.tex").read_text(encoding="utf-8"), {
        "PREAMBLE": _preamble(lang),
        "NAME": escape(facts.get("name")),
        "HEADLINE": escape(content.get("headline") or facts.get("headline")),
        "CONTACT": _contact(facts, h),
        "PERMIT": ("\n\\vspace{2pt}\n\\noindent %s" % escape(permit)) if permit else "",
        "H_PROFILE": escape(h["profile"]), "PROFILE": profile,
        "H_WORK": escape(h["work"]), "WORK": _work(facts, content, h),
        "H_EDUCATION": escape(h["education"]), "EDUCATION": _education(facts, h),
        "H_SKILLS": escape(h["skills"]), "SKILLS": _skills(facts, content, h),
        "PROJECTS": _projects(facts, content, h),
        "CERTS": _certs(facts, h),
        "SIGNATURE": _signature(facts, today, signature),
    })


def render_letter(facts, content, job, lang, today, signature):
    """The cover letter as LaTeX source; `job` needs company (and optionally location)."""
    lang = _lang(lang)
    letter = content.get("cover_letter") or {}
    contact = " · ".join(escape(x) for x in (facts.get("email"), facts.get("phone"), facts.get("location")) if x)
    recipient = r" \\ ".join(escape(x) for x in ((job or {}).get("company"), (job or {}).get("location")) if x)
    paragraphs = [escape(p) for p in letter.get("paragraphs") or [] if p]
    permit = _permit(facts, lang)
    if permit:
        paragraphs.append(escape(permit))
    place = ", ".join(x for x in (escape(facts.get("city")), today.strftime("%d.%m.%Y")) if x)
    image = "\n\n\\vspace{6pt}\n\\includegraphics[height=2.0cm]{signature.png}" if signature else ""
    return _fill((TEMPLATES / "cover_letter.tex").read_text(encoding="utf-8"), {
        "PREAMBLE": _preamble(lang),
        "NAME": escape(facts.get("name")),
        "HEADLINE": escape(content.get("headline") or facts.get("headline")),
        "CONTACT_LINE": contact,
        "RECIPIENT": recipient,
        "PLACE_DATE": place,
        "SUBJECT": escape(letter.get("subject")),
        "SALUTATION": escape(letter.get("salutation")),
        "BODY": "\n\n\\medskip\n".join(paragraphs),
        "CLOSING": escape(letter.get("closing")),
        "SIGNATURE": image + "\n\n\\vspace{6pt}\n" + escape(facts.get("name")),
    })
