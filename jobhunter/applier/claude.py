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
# Claude does not need these to write; the program prints them from the profile.
NOT_SENT = ("email", "phone", "linkedin", "github", "portfolio")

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
    "required": ["language", "headline", "profile", "work", "skills", "projects", "cover_letter", "notes"],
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
    },
}


class ClaudeError(Exception):
    pass


def system_prompt():
    """The applier's writing rules followed by the humanizer skill, verbatim."""
    return (PROMPT.read_text(encoding="utf-8")
            + "\n\n---\n\n# Humanizer skill (MIT License, https://github.com/blader/humanizer, used verbatim)\n\n"
            + style.humanizer_text())


def request_text(facts, job, lang, bank_lines):
    """The user message: job ad, language, facts (contact details left out) and approved lines, as JSON."""
    job = job or {}
    return json.dumps({
        "job": {"title": job.get("title") or "", "company": job.get("company") or "",
                "location": job.get("location") or "",
                "description": (job.get("description") or "")[:MAX_DESCRIPTION]},
        "language": "de" if lang == "de" else "en",
        "facts": {k: v for k, v in facts.items() if k not in NOT_SENT},
        "approved_lines": [{k: line.get(k) for k in ("entry_id", "base", "lang", "text")} for line in bank_lines],
    }, ensure_ascii=False, indent=1)


def command(model, effort, schema_path, system_path):
    return ["claude", "-p", "--model", model, "--effort", effort, "--output-format", "json",
            "--json-schema", Path(schema_path).read_text(encoding="utf-8"),
            "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands",
            "--no-session-persistence", "--system-prompt-file", str(system_path)]


def run(stdin, *, model, effort, timeout, workdir, runner=subprocess.run):
    """Run Claude once. Returns {"content": structured output, "usage": ..., "cost_usd": ...}; raises ClaudeError
    with Claude's own message (usage limit, login) when the call fails."""
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    system_path, schema_path = workdir / "system_prompt.md", workdir / "schema.json"
    system_path.write_text(system_prompt(), encoding="utf-8")
    schema_path.write_text(json.dumps(OUTPUT_SCHEMA), encoding="utf-8")
    cwd = Path(tempfile.mkdtemp(prefix="claude_cwd_", dir=workdir))
    cmd = command(model, effort, schema_path, system_path)
    cmd[0] = shutil.which("claude") or "claude"
    env = {k: v for k, v in os.environ.items() if k not in SCRUBBED_ENV}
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
