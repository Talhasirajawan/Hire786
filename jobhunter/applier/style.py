"""Human-voice rules: the banned word list shared by the Claude prompt and the free style lint.
English words come from the spec and the humanizer skill's "Overused AI words" (vendor/humanizer/SKILL.md, MIT);
the German list is ours. A hit is a flag for the user to look at, never a reason to stop a build."""
import re
from pathlib import Path

VENDOR = Path(__file__).parent / "vendor" / "humanizer"

BANNED_EN = (
    "spearheaded", "leveraged", "delve", "seamless", "seamlessly", "robust", "cutting-edge", "passionate",
    "dynamic", "synergy", "fast-paced", "proven track record", "results-driven", "not only",
    # humanizer §12
    "bolstered", "crucial", "deep dive", "enduring", "garner", "interplay", "intricate", "intricacies",
    "meticulous", "meticulously", "pivotal", "showcase", "tapestry", "testament", "underscore", "vibrant",
)
# German words are reported by their stem; the pattern also matches inflected forms (nahtlose, fundierter ...).
BANNED_DE = (
    "nahtlos", "versiert", "fundiert", "ausgeprägt", "lösungsorientiert", "zielorientiert",
    "hohe systemqualitätsstandards",
)

_DASH_ASIDE = re.compile(r"—|\s–\s")
MAX_DASHES = 2  # one aside = a pair of dashes


def _pattern(word, inflected):
    body = re.escape(word).replace(r"\ ", r"\s+")
    return re.compile(r"(?<!\w)" + body + (r"\w*" if inflected else "") + r"(?!\w)", re.I)


_RULES = {
    "en": [(w, _pattern(w, False)) for w in BANNED_EN],
    "de": [(w, _pattern(w, True)) for w in BANNED_DE],
}


def lint(text, lang):
    """Banned words in `text` (in order of appearance), plus a note when dashes are used for more than one aside."""
    hits = []
    for word, rx in _RULES["de" if lang == "de" else "en"]:
        m = rx.search(text or "")
        if m:
            hits.append((m.start(), word))
    found = [w for _, w in sorted(hits)]
    if len(_DASH_ASIDE.findall(text or "")) > MAX_DASHES:
        found.append("more than one dash aside")
    return found


def lint_entry(bullets):
    """Notes about one job's bullets as a group: three or more starting with the same word."""
    firsts = [re.split(r"\W+", b.strip(), maxsplit=1)[0].lower() for b in bullets if b.strip()]
    repeated = sorted({w for w in firsts if w and firsts.count(w) >= 3})
    return [f"{len(firsts)} bullets, {firsts.count(w)} start with '{w}'" for w in repeated]


def humanizer_text():
    """The humanizer skill's instructions, verbatim (MIT)."""
    return (VENDOR / "SKILL.md").read_text(encoding="utf-8")
