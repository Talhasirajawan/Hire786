"""One `claude -p` call per application, isolated and lean, on the Claude Code login of whoever runs it.

Isolation (checked in the spike): no tools, no MCP servers, no settings files (so no plugins or hooks), no slash
commands or skills, no saved session, an empty working directory (no CLAUDE.md). API-key variables are removed
from the child's environment, so the call always runs on the subscription login and never bills an API key.
`--bare` is not used: it accepts only API keys."""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import style

PROMPT = Path(__file__).parent / "prompt.md"
MAX_DESCRIPTION = 12000
SCRUBBED_ENV = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
# Claude Code gives a model newer than itself only 32,000 output tokens, thinking included.
MAX_OUTPUT_TOKENS = "64000"
# Claude does not need these to write; the program prints them from the profile.
NOT_SENT = ("email", "phone", "linkedin", "github", "portfolio")
FORMS_ONLY = ("residence_permit", "residence_permit_de", "relocation")  # not for the CV and the letter

_BULLETS = {
    "type": "array",
    "items": {
        "type": "object", "additionalProperties": False, "required": ["text", "base", "rank"],
        "properties": {"text": {"type": "string"}, "base": {"type": ["integer", "null"]},
                       "rank": {"type": "integer"}},
    },
}
_ENTRY = {
    "type": "object", "additionalProperties": False, "required": ["id", "bullets"],
    "properties": {"id": {"type": "string"}, "bullets": _BULLETS},
}
OUTPUT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["language", "headline", "profile", "work", "skills", "projects", "cover_letter", "notes",
                 "application"],
    "properties": {
        "language": {"type": "string", "enum": ["en", "de"]},
        "headline": {"type": "string"},
        "profile": {"type": "string"},
        "work": {"type": "array", "items": _ENTRY},
        "skills": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["domain", "items"],
            "properties": {"domain": {"type": "string"}, "items": {"type": "array", "items": {"type": "string"}}},
        }},
        "projects": {"type": "array", "items": _ENTRY},
        "cover_letter": {
            "type": "object", "additionalProperties": False,
            "required": ["subject", "salutation", "paragraphs", "closing"],
            "properties": {"subject": {"type": "string"}, "salutation": {"type": "string"},
                           "paragraphs": {"type": "array", "items": {"type": "string"}},
                           "closing": {"type": "string"}},
        },
        "notes": {"type": "array", "items": {"type": "string"}},
        "application": {
            "type": "object", "additionalProperties": False, "required": ["method", "email", "subject", "body"],
            "properties": {"method": {"type": "string", "enum": ["form", "email"]}, "email": {"type": "string"},
                           "subject": {"type": "string"}, "body": {"type": "string"}},
        },
    },
}


class ClaudeError(Exception):
    pass


# ---------------------------------------------------------------------------- form questions (part 2)
ANSWERS_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["answers"],
    "properties": {"answers": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["id", "answer"],
        "properties": {"id": {"type": "string"}, "answer": {"type": "string"}},
    }}},
}
ANSWERS_RULES = """You answer the free-text questions of one job application form for the applicant. The request is JSON
with the job ad (`job`), the applicant's facts (`facts`) and the questions (`questions`: id and label).

- Answer each question in the language of its label, in plain first person, in at most 120 words.
- Use only the facts. Never invent experience, tools, numbers, employers, dates or personal circumstances.
- Give the answer that follows clearly from the facts: availability (for example "immediately, full-time" or "for
  the rest of my studies until 03.2027" from the education dates), years of experience from the work dates, the
  position type that matches this job. Return "" only when the facts give no basis (notice period, salary,
  personal plans); the applicant answers those.
- Moving, commuting or working on site in another city: answer from `relocation` and `city`; "" when `relocation` is
  empty.
- Work permit: only what `residence_permit` says. Never add an expiry date or a kind of permit it does not name.
- A checkbox labelled "Question: option": answer "yes" when that option is true for the applicant and fits this
  job, otherwise "".
- No greeting, no sign-off, no clichés, no flattery.
- A question with options: answer with exactly one of the options (copy its text), or "". If the label asks for
  all that apply, give every option that is true for the applicant, each copied exactly, separated by "; ".
- A "combo" question without options is a search box: answer with the plain value to search for (a city, a country).
- A number question: answer with the number only (for example years of experience from the facts), or "".
- Return one entry per question id.
"""


# ---------------------------------------------------------------------------- the form agent (part 3)
AGENT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["status", "filled", "left", "note"],
    "properties": {
        "status": {"type": "string", "enum": ["ready", "login", "captcha", "no_form", "stuck"]},
        "filled": {"type": "array", "items": {"type": "string"}},
        "left": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["label", "reason"],
            "properties": {"label": {"type": "string"}, "reason": {"type": "string"}}}},
        "note": {"type": "string"},
    },
}
AGENT_RULES = """You finish one job application in an already open browser tab for the applicant, using only the
browser tools. The request is JSON: the job, the applicant's facts and contact details, the paths of the CV and
cover letter PDFs, and the fields a script could not fill (`fields_left`).

- Work in the tab that is open. If it shows a job ad, not a form, you may click the ad's link to the application
  form (Apply / Bewerben on the ad, never a button inside a form) and fill that.
- Fill every empty field you can answer truthfully from the facts: dropdowns, radio buttons, checkboxes, dates,
  free text. Free-text answers: in the label's language, first person, at most 120 words, no clichés.
- Never change a field that already has a value.
- Never invent experience, numbers, employers, dates, salaries or personal details. Leave personal questions
  (salary, citizenship, gender, ethnicity, disability, date of birth) empty unless they are already filled.
- Work permit for Germany: answer only what `residence_permit` clearly says. Leave the question empty when that fact
  is missing, and always when it is about visa sponsorship, another country, an expiry date or a permanent permit.
- Moving or commuting to the job: answer from `relocation` and `city`; leave it empty when `relocation` is missing.
- Upload the CV and cover letter PDFs to empty upload fields meant for them.
- Never tick privacy, consent, terms or newsletter boxes.
- Fill only the page that is open. NEVER click Next, Continue, Weiter, Review, Überprüfen, Submit, Send, Absenden,
  Apply, Bewerben or any other button that moves the form on or sends it: on many sites the last page's Continue
  sends the application. HIRETRON moves the form on itself, holding back what a click would send. Stop when
  everything you can fill on this page is filled.
- If a login, registration or captcha appears, stop.
- Reply with the result: status (ready = everything you could fill on this page is filled; login;
  captcha; no_form; stuck), the labels you filled, the fields left for the applicant with a short reason, and a
  short note.
"""


def agent_system_prompt():
    return (AGENT_RULES + "\n---\n\n# Humanizer skill (MIT License, https://github.com/blader/humanizer, used "
            "verbatim)\n\n" + style.humanizer_text())


def answers_system_prompt():
    return (ANSWERS_RULES + "\n---\n\n# Humanizer skill (MIT License, https://github.com/blader/humanizer, "
            "used verbatim)\n\n" + style.humanizer_text())


def answers_request(facts, job, questions):
    job = job or {}
    return json.dumps({
        "job": {"title": job.get("title") or "", "company": job.get("company") or "",
                "description": (job.get("description") or "")[:6000]},
        "facts": {k: v for k, v in facts.items() if k not in NOT_SENT},
        "questions": [{"id": q["id"], "label": q["label"], "kind": q.get("kind") or "text",
                       "options": q.get("options") or []} for q in questions],
    }, ensure_ascii=False, indent=1)


def system_prompt():
    """The applier's writing rules followed by the humanizer skill, verbatim."""
    return (PROMPT.read_text(encoding="utf-8")
            + "\n\n---\n\n# Humanizer skill (MIT License, https://github.com/blader/humanizer, used verbatim)\n\n"
            + style.humanizer_text())


def request_text(facts, job, lang, bank_lines, new_lines=False):
    """The user message: job ad, language, facts (contact details left out), approved lines and whether new lines
    beyond the facts are allowed, as JSON."""
    job = job or {}
    return json.dumps({
        "job": {"title": job.get("title") or "", "company": job.get("company") or "",
                "location": job.get("location") or "",
                "description": (job.get("description") or "")[:MAX_DESCRIPTION]},
        "language": "de" if lang == "de" else "en",
        "new_lines": bool(new_lines),
        "facts": {k: v for k, v in facts.items() if k not in NOT_SENT + FORMS_ONLY},
        "approved_lines": [{k: line.get(k) for k in ("entry_id", "base", "lang", "text")} for line in bank_lines],
    }, ensure_ascii=False, indent=1)


def command(model, effort, schema_path, system_path, mcp_config=None, allowed_tools=None, connectors=False,
            disallowed_tools=None):
    """The isolated call. With mcp_config / allowed_tools the call also gets those MCP tools (the form agent: the
    Playwright browser tool only); built-in tools (shell, files, web) stay off either way.

    connectors=True (the mail check, jobhunter/mailwatch.py): the claude.ai connectors (Microsoft 365) load only with
    the user's settings, so neither --strict-mcp-config nor --setting-sources "" may be passed. The call is locked
    down instead: dontAsk refuses every tool not in allowed_tools (whatever defaultMode the user set), hooks are off
    (no plugin hook sees what the call reads) and disallowed_tools are removed from the context."""
    cmd = ["claude", "-p", "--model", model, "--effort", effort, "--output-format", "json",
           "--json-schema", Path(schema_path).read_text(encoding="utf-8"), "--tools", ""]
    if connectors:
        cmd += ["--permission-mode", "dontAsk", "--settings", json.dumps({"disableAllHooks": True})]
    else:
        cmd += ["--strict-mcp-config"]
    if mcp_config:
        cmd += ["--mcp-config", str(mcp_config)]
    if allowed_tools:
        cmd += ["--allowedTools", ",".join(allowed_tools)]
    if disallowed_tools:
        cmd += ["--disallowedTools", ",".join(disallowed_tools)]
    if not connectors:
        cmd += ["--setting-sources", ""]
    return cmd + ["--disable-slash-commands", "--no-session-persistence", "--system-prompt-file", str(system_path)]


def run(stdin, *, model, effort, timeout, workdir, runner=subprocess.run, system=None, schema=None,
        mcp_config=None, allowed_tools=None, cwd=None, connectors=False, disallowed_tools=None):
    """Run Claude once (default: the CV / letter prompt and schema). Returns {"content": structured output, "usage": ..., "cost_usd": ...}; raises ClaudeError
    with Claude's own message (usage limit, login) when the call fails."""
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    system_path, schema_path = workdir / "system_prompt.md", workdir / "schema.json"
    system_path.write_text(system or system_prompt(), encoding="utf-8")
    schema_path.write_text(json.dumps(schema or OUTPUT_SCHEMA), encoding="utf-8")
    # an empty folder (no CLAUDE.md); the form agent gets the job's application folder instead: its browser tool may
    # upload files only from there, so the CV and cover letter can be attached and nothing else
    cwd = Path(cwd) if cwd else Path(tempfile.mkdtemp(prefix="claude_cwd_", dir=workdir))
    cmd = command(model, effort, schema_path, system_path, mcp_config=mcp_config, allowed_tools=allowed_tools,
                  connectors=connectors, disallowed_tools=disallowed_tools)
    cmd[0] = shutil.which("claude") or "claude"
    env = {k: v for k, v in os.environ.items() if k not in SCRUBBED_ENV}
    env.setdefault("CLAUDE_CODE_MAX_OUTPUT_TOKENS", MAX_OUTPUT_TOKENS)
    kwargs = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
    try:
        r = runner(cmd, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(cwd),
                   env=env, timeout=timeout, **kwargs)
    except FileNotFoundError:
        raise ClaudeError("Claude Code CLI not found: install Claude Code and log in (`claude`), or check PATH")
    except subprocess.TimeoutExpired:
        raise ClaudeError(f"Claude took longer than {timeout} s")
    try:
        data = json.loads(r.stdout or "")
    except ValueError:
        tail = (r.stderr or r.stdout or "").strip().splitlines()
        raise ClaudeError(f"Claude failed: {tail[-1] if tail else 'no output'}")
    if r.returncode != 0 or data.get("is_error"):
        raise ClaudeError(f"Claude failed: {data.get('result') or (r.stderr or '').strip() or 'unknown error'}")
    content = data.get("structured_output")
    if not isinstance(content, dict):
        raise ClaudeError("Claude returned no structured output")
    return {"content": content, "usage": data.get("usage") or {}, "cost_usd": data.get("total_cost_usd") or 0.0}
