"""The applicant's facts, read from the three profile JSONs (profile/*.json; Settings › My profile, my_profile.py).
`facts()` is an allow-list: only fields a CV or cover letter needs. Sensitive fields never leave this module."""
import json
import re
from pathlib import Path

FILES = {"personal": "personal_information.json", "profile": "profile_data.json", "experience": "experience_data.json"}

# Never sent to Claude, never printed (spec: anti-goals). facts() does not copy them; this set documents and tests it.
SENSITIVE = frozenset({
    "portal_login_password", "date_of_birth", "age", "gender", "race", "Veteran_status", "disability_status",
    "street", "house_number", "postal_code", "expected_salary", "username",
    "citizenship", "citizenship_de", "citizenship_country",
})


def load(profile_dir):
    """The three profile files as {"personal": ..., "profile": ..., "experience": ...}; a missing file is {}."""
    out = {}
    for key, name in FILES.items():
        path = Path(profile_dir) / name
        out[key] = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return out


_LEADING_DASH = re.compile(r"^\s*[-–—•]\s*")


def _bullets(items):
    """Saved bullet texts without a leading dash (older imports kept the "– " of the PDF)."""
    return [t for t in (_LEADING_DASH.sub("", b or "").strip() for b in items or []) if t]


def _items(technologies):
    return [t.strip() for t in re.split(r"[|,]", technologies or "") if t.strip()]


def facts(p):
    """Allow-listed facts with stable ids (work "w0", "w1" ...; projects "p0" ...)."""
    personal, prof, exp = p.get("personal") or {}, p.get("profile") or {}, p.get("experience") or {}
    name = prof.get("name") or " ".join(x for x in (personal.get("first_name"), personal.get("last_name")) if x)
    address = prof.get("address") or ""
    return {
        "name": name,
        "headline": exp.get("title") or "",
        "location": address,
        "city": personal.get("city") or address.split(",")[0].strip(),
        "email": prof.get("email") or personal.get("email") or "",
        "phone": prof.get("phone") or personal.get("phone") or "",
        "linkedin": prof.get("linkedin") or "",
        "github": prof.get("github") or "",
        "portfolio": prof.get("portfolio") or "",
        "summary": exp.get("summary") or "",
        "availability": personal.get("availability") or "",
        "availability_de": personal.get("availability_de") or "",
        "work_permit": personal.get("work_permit") or "",
        "work_permit_de": personal.get("work_permit_de") or "",
        # answers for application forms (claude.FORMS_ONLY: the CV writer does not get them)
        "residence_permit": personal.get("residence_permit") or "",
        "residence_permit_de": personal.get("residence_permit_de") or "",
        "relocation": personal.get("relocation") or "",
        "immediate_start": bool(personal.get("immediate_start")),
        "work": [{
            "id": f"w{i}",
            "job_title": w.get("job_title") or "",
            "company_name": w.get("company_name") or "",
            "company_location": w.get("company_location") or "",
            "start_date": w.get("start_date") or "",
            "end_date": w.get("end_date") or "",
            "bullets": _bullets(w.get("responsibilities")),
        } for i, w in enumerate(exp.get("professional_experience") or [])],
        "education": [dict(e) for e in prof.get("education") or []],
        "skills": [{"domain": s.get("domain") or "", "items": _items(s.get("technologies"))}
                   for s in exp.get("skills") or []],
        "languages": [dict(x) for x in prof.get("languages") or []],
        "projects": [{
            "id": f"p{i}",
            "name": pr.get("name") or "",
            "start_date": pr.get("start_date") or "",
            "end_date": pr.get("end_date") or "",
            "location": pr.get("location") or "",
            "bullets": _bullets(pr.get("descriptions")),
        } for i, pr in enumerate(exp.get("projects") or [])],
        "certifications": [dict(c) for c in prof.get("certifications") or []],
        "achievements": [dict(a) for a in prof.get("achievements") or []],
    }
