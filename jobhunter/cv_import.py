import re
import uuid


def extract_brace_args(text, start_pos, num_args):
    args = []
    pos = start_pos
    while len(args) < num_args:
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos >= len(text) or text[pos] != "{":
            break
        arg_start = pos + 1
        pos = arg_start
        depth = 1
        while pos < len(text):
            char = text[pos]
            escaped = pos > 0 and text[pos - 1] == "\\"
            if char == "{" and not escaped:
                depth += 1
            elif char == "}" and not escaped:
                depth -= 1
                if depth == 0:
                    args.append(text[arg_start:pos].strip())
                    pos += 1
                    break
            pos += 1
    return args


def clean_text(text):
    text = re.sub(r"\\vspace(?:\*)?\{[^}]*\}", "", text)
    text = re.sub(r"\\(?:textbf|textit|emph|jobtitle)\{([^}]*)\}", r"\1", text)
    text = re.sub(r"\\href\{[^}]*\}\{([^}]*)\}", r"\1", text)
    replacements = {
        r"\&": "&", r"\%": "%", r"\$": "$", r"\_": "_",
        r"\textendash": "-", r"\textemdash": "-", r"\newline": " ",
        r"\break": " ",
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    text = re.sub(r"\\[A-Za-z]+(?:\[[^\]]*\])?(?:\{[^}]*\})?", " ", text)
    text = text.replace("~", " ").replace("’", "'").replace("‘", "'")
    text = text.replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", text).strip(" \t\r\n,; ")


def extract_bullets(block):
    items = re.findall(r"\\item\s+(.*?)(?=\\item|\\end\{cvbullets\})", block, re.S)
    return [clean_text(re.sub(r"^[\-\u2013\u2014]\s*", "", item)) for item in items if clean_text(item)]


def split_date_location(raw):
    parts = [clean_text(part) for part in re.split(r"\\newline|\\\\", raw)]
    date_part = parts[0] if parts else ""
    location = parts[1] if len(parts) > 1 else ""
    date_tokens = re.split(r"\s*[\-\u2013\u2014]\s*", date_part, maxsplit=1)
    return (
        date_tokens[0].strip() if date_tokens else "",
        date_tokens[1].strip() if len(date_tokens) > 1 else "",
        location,
    )


def split_degree(degree):
    degree = clean_text(degree)
    match = re.match(r"^(Master's|Bachelor's|PhD|Doctorate|B\.Sc\.|M\.Sc\.|BSc|MSc)\s+(?:of|in)\s+(.+)$", degree, re.I)
    if match:
        return match.group(1), match.group(2).strip()
    return "", degree


def parse_latex_cv(tex_text):
    tex = re.sub(r"(?<!\\)%.*", "", tex_text)

    name_match = re.search(r"\\fontsize\{22\}\{26\}\\selectfont\\bfseries\s+([^}]+)", tex)
    if not name_match:
        name_match = re.search(r"\\(?:huge|Huge|LARGE)\s*(?:\\bfseries\s*)?([^}\\\n]+)", tex)
    role_match = re.search(r"\\(?:large\s*)?\\jobtitle\{([^}]+)\}", tex)

    def labeled(label):
        match = re.search(r"\\textbf\{" + re.escape(label) + r":?\}\s*([^&\\\n]+)", tex, re.I)
        return clean_text(match.group(1)) if match else ""

    location = labeled("Location")
    email = labeled("Email")
    phone = labeled("Phone")
    linkedin_match = re.search(r"\\href\{(https?://[^}]*linkedin[^}]*)\}", tex, re.I)
    github_match = re.search(r"\\href\{(https?://[^}]*github[^}]*)\}", tex, re.I)

    sections = re.split(r"\\section\{([^}]+)\}", tex)
    section_map = {clean_text(sections[i]): sections[i + 1] for i in range(1, len(sections), 2)}

    summary = ""
    availability = ""
    if "Profile" in section_map:
        profile_block = re.split(r"\\vspace", section_map["Profile"])[0]
        # a bold availability sentence ("Available immediately ...") is kept apart so the CV prints it unchanged
        bold = re.search(r"\\textbf\{([^{}]*(?:available|verfügbar)[^{}]*)\}", profile_block, re.I)
        if bold:
            availability = clean_text(bold.group(1))
            profile_block = profile_block[:bold.start()] + profile_block[bold.end():]
        summary = clean_text(profile_block)

    work_history = []
    work_block = section_map.get("Work History", "")
    for match in re.finditer(r"\\cventryfull\b", work_block):
        args = extract_brace_args(work_block, match.end(), 4)
        if len(args) == 4:
            start, end, company_location = split_date_location(args[0])
            work_history.append({
                "company_name": clean_text(args[1]),
                "job_title": clean_text(args[2]),
                "company_location": company_location,
                "start_date": start,
                "end_date": end,
                "responsibilities": extract_bullets(args[3]),
            })

    education = []
    for match in re.finditer(r"\\cventryedu\b", section_map.get("Education", "")):
        args = extract_brace_args(section_map["Education"], match.end(), 3)
        if len(args) == 3:
            start, end, education_location = split_date_location(args[0])
            degree_type, degree_name = split_degree(args[1])
            bullets = extract_bullets(args[2])
            institution = re.sub(r"\s*\([^)]*available[^)]*\)", "", bullets[0] if bullets else "").strip()
            education.append({
                "type_of_degree": degree_type,
                "degree": degree_name,
                "institution_name": institution,
                "education_location": education_location,
                "start_year": start,
                "end_year": end,
            })

    skills = []
    languages = []
    skills_block = section_map.get("Skills", "")
    for line in skills_block.splitlines():
        cells = re.split(r"(?<!\\)&", line, maxsplit=1)  # the column &, not an escaped \& inside a name
        if len(cells) < 2:
            continue
        domain_raw, technology_block = cells
        domain = clean_text(domain_raw)
        technology_match = re.search(r"\\item\s+(.*?)(?:\\end\{cvbullets\}|$)", technology_block, re.S)
        technologies = clean_text(technology_match.group(1).replace(r"\item", "")) if technology_match else clean_text(technology_block)
        if domain.lower() == "spoken languages":
            for entry in technologies.split("|"):
                entry = clean_text(entry)
                language_match = re.match(r"^([^(]+)\(([^)]+)\)$", entry)
                if language_match:
                    languages.append({"language": language_match.group(1).strip(), "proficiency": language_match.group(2).strip()})
                elif entry:
                    languages.append({"language": entry, "proficiency": ""})
        elif domain:
            skills.append({"domain": domain, "technologies": technologies})

    projects = []
    projects_block = section_map.get("Projects", "")
    for match in re.finditer(r"\\cventryshort\b", projects_block):
        args = extract_brace_args(projects_block, match.end(), 3)
        if len(args) == 3:
            start, end, project_location = split_date_location(args[0])
            projects.append({"name": clean_text(args[1]), "start_date": start, "end_date": end,
                             "location": project_location, "descriptions": extract_bullets(args[2])})

    certifications = []
    achievements = []
    certifications_block = section_map.get("Certifications & Achievements", "")
    for year, certificate in re.findall(
        r"([0-9.]+)\s*&\s*\\(?:vspace\{[^}]*\})?\s*\\begin\{cvbullets\}\s*\\item\s*(.*?)\s*\\end\{cvbullets\}",
        certifications_block,
        re.S,
    ):
        text = clean_text(certificate).rstrip(".")
        if re.search(r"certif|zertifi", text, re.I):
            certifications.append({"certificate": text, "certification_provider": "", "issue_year": year.strip()})
        else:
            achievements.append({"date": year.strip(), "text": text})

    return {
        "name": clean_text(name_match.group(1)) if name_match else "",
        "headline": clean_text(role_match.group(1)) if role_match else "",
        "location": location,
        "email": email,
        "phone": phone,
        "linkedin": linkedin_match.group(1).strip() if linkedin_match else "",
        "github": github_match.group(1).strip() if github_match else "",
        "summary": summary,
        "availability": availability,
        "work_history": work_history,
        "education": education,
        "skills": skills,
        "languages": languages,
        "projects": projects,
        "certifications": certifications,
        "achievements": achievements,
    }


def merge_application_profiles(tex_text, existing):
    parsed = parse_latex_cv(tex_text)
    personal = dict(existing.get("personal_information") or {})
    profile = dict(existing.get("profile_data") or {})
    experience = dict(existing.get("experience_data") or {})

    if parsed["name"]:
        parts = parsed["name"].split()
        personal["first_name"] = parts[0]
        personal["last_name"] = " ".join(parts[1:])
    for key in ("email", "phone"):
        if parsed[key]:
            personal[key] = parsed[key].replace(" ", "") if key == "phone" else parsed[key]
    if parsed["availability"]:
        personal["availability"] = parsed["availability"]
    if "immediate" in (parsed["summary"] + " " + parsed["availability"]).lower():
        personal["immediate_start"] = True

    profile["name"] = parsed["name"] or profile.get("name", "")
    for source, target in (
        ("email", "email"), ("phone", "phone"), ("location", "address"),
        ("linkedin", "linkedin"), ("github", "github"),
    ):
        if parsed[source]:
            profile[target] = parsed[source].replace(" ", "") if source == "phone" else parsed[source]
    if parsed["education"]:
        profile["education"] = parsed["education"]
    if parsed["certifications"]:
        profile["certifications"] = parsed["certifications"]
    if parsed["achievements"]:
        profile["achievements"] = parsed["achievements"]
    if parsed["languages"]:
        profile["languages"] = parsed["languages"]

    existing_jobs = {
        (job.get("company_name", "").lower(), job.get("job_title", "").lower()):
        job for job in experience.get("professional_experience", []) if isinstance(job, dict)
    }
    if parsed["work_history"]:
        updated_jobs = []
        for job in parsed["work_history"]:
            key = (job["company_name"].lower(), job["job_title"].lower())
            previous = existing_jobs.get(key, {})
            updated_jobs.append({
                "_id": previous.get("_id", str(uuid.uuid4())),
                "is_tailored": True,
                "job_title": job["job_title"],
                "company_name": job["company_name"],
                "company_location": job["company_location"],
                "start_date": job["start_date"],
                "end_date": job["end_date"],
                "responsibilities": job["responsibilities"],
            })
        experience["professional_experience"] = updated_jobs
    if parsed["headline"]:
        experience["title"] = parsed["headline"]
    if parsed["summary"]:
        experience["summary"] = parsed["summary"]
    if parsed["skills"]:
        experience["skills"] = parsed["skills"]
    if parsed["projects"]:
        experience["projects"] = parsed["projects"]

    return {
        "personal_information": personal,
        "profile_data": profile,
        "experience_data": experience,
    }
