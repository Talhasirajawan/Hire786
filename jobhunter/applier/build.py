"""Compile the rendered LaTeX into PDFs (Tectonic by default) and keep the CV within 2 pages.

When the CV runs over, the bullet Claude ranked least important is dropped and the CV is built again, at most
MAX_TRIM_ROUNDS times. Jobs keep 3 bullets and projects 1 while anything else can go; only then do jobs go down to 2.
A cover letter over 1 page is an error."""
import copy
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import NamedTuple

from . import latex

MAX_CV_PAGES = 2
MAX_LETTER_PAGES = 1
MAX_TRIM_ROUNDS = 10
# the fewest bullets an entry keeps while trimming, tried in this order
MIN_BULLETS = ({"work": 3, "projects": 1}, {"work": 2, "projects": 1})
COMPILE_TIMEOUT = 300  # the first build downloads LaTeX packages


class BuildResult(NamedTuple):
    pdf: Path
    pages: int


class BuildError(Exception):
    pass


def latex_cmd(cfg):
    """The compiler command from config.yaml (applier.latex_cmd), environment variables expanded."""
    cmd = [os.path.expandvars(str(x)) for x in ((cfg or {}).get("applier") or {}).get("latex_cmd") or []]
    if not cmd:
        raise BuildError("No LaTeX compiler configured: set applier.latex_cmd in config.yaml")
    if not (Path(cmd[0]).is_file() or shutil.which(cmd[0])):
        raise BuildError(f"LaTeX compiler not found: {cmd[0]} – install Tectonic (see README, Claude applier) "
                         "or fix applier.latex_cmd in config.yaml")
    return cmd


def _first_error(log, stderr):
    for line in log.splitlines():
        if line.startswith("!"):
            return line.lstrip("! ").strip()
    tail = [x for x in (stderr or "").strip().splitlines() if x.strip()]
    return tail[-1] if tail else "unknown error"


def compile_tex(tex, out_dir, name, cmd, signature=None):
    """Write <name>.tex into out_dir, compile it, return the PDF and its page count. The .tex and .log are removed
    after a successful build; on failure they stay for inspection and BuildError carries LaTeX's first error."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{name}.tex").write_text(tex, encoding="utf-8")
    if signature and Path(signature).is_file() and Path(signature).resolve() != (out_dir / "signature.png").resolve():
        shutil.copyfile(signature, out_dir / "signature.png")
    try:
        r = subprocess.run(list(cmd) + [f"{name}.tex"], cwd=out_dir, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=COMPILE_TIMEOUT)
    except FileNotFoundError:
        raise BuildError(f"LaTeX compiler not found: {cmd[0]}")
    except subprocess.TimeoutExpired:
        raise BuildError(f"LaTeX build of {name} took longer than {COMPILE_TIMEOUT} s")
    log_path, pdf = out_dir / f"{name}.log", out_dir / f"{name}.pdf"
    log = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
    if r.returncode != 0 or not pdf.is_file():
        raise BuildError(f"LaTeX build of {name} failed: {_first_error(log, r.stderr)}")
    m = re.search(r"Output written on .*?\((\d+) pages?", log)
    if not m:
        raise BuildError(f"LaTeX build of {name}: page count not found in the log")
    for leftover in (out_dir / f"{name}.tex", log_path):
        leftover.unlink(missing_ok=True)
    return BuildResult(pdf, int(m.group(1)))


def _drop_lowest_ranked(content):
    """Remove the least important bullet (highest rank; on a tie the later one) from an entry that stays above its
    minimum (MIN_BULLETS, the stricter minimum first). Returns its text, or None when nothing can be dropped."""
    entries = [(key, e) for key in ("work", "projects") for e in content.get(key) or []]
    for floor in MIN_BULLETS:
        best = None
        for ei, (key, entry) in enumerate(entries):
            bullets = entry.get("bullets") or []
            if len(bullets) <= floor[key]:
                continue
            for bi, b in enumerate(bullets):
                score = (b.get("rank") or 99, ei, bi)
                if best is None or score > best[0]:
                    best = (score, entry, bi)
        if best is not None:
            _, entry, bi = best
            return entry["bullets"].pop(bi).get("text", "")
    return None


def build_documents(facts, content, job, lang, out_dir, cmd, today, signature, compile=compile_tex):
    """Build cv.pdf and cover_letter.pdf in out_dir. Returns pages, the dropped bullet texts and the content as
    printed (after trimming)."""
    content = copy.deepcopy(content)
    dropped = []
    for round_no in range(MAX_TRIM_ROUNDS + 1):
        cv = compile(latex.render_cv(facts, content, lang, today, signature), out_dir, "cv", cmd, signature)
        if cv.pages <= MAX_CV_PAGES:
            break
        victim = _drop_lowest_ranked(content) if round_no < MAX_TRIM_ROUNDS else None
        if victim is None:
            raise BuildError(f"The CV is longer than {MAX_CV_PAGES} pages ({cv.pages}) even after dropping "
                             f"{len(dropped)} bullet(s). Remove lines in the review, or shorten your profile.")
        dropped.append(victim)
    letter = compile(latex.render_letter(facts, content, job, lang, today, signature), out_dir, "cover_letter",
                     cmd, signature)
    if letter.pages > MAX_LETTER_PAGES:
        raise BuildError(f"The cover letter is longer than {MAX_LETTER_PAGES} page ({letter.pages}). "
                         "Shorten it in the review and rebuild.")
    return {"cv_pages": cv.pages, "letter_pages": letter.pages, "dropped": dropped, "content": content}
