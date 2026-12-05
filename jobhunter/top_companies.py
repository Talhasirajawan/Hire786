"""Top companies: big employers whose jobs get a badge, a dashboard filter and a score bonus.

A company is "top" when its name is on the `top:` list in companies/top.yaml, or when the AI rated it "large"
(ranking.rate_companies, stored in the company_size table) and it is not on the `not_top:` list. Recruiters and
job boards (AI size "agency") are never top. Names are compared after core.norm_company (lower case, legal forms
such as GmbH / SE / AG removed), as whole words: "SAP" matches "SAP Deutschland SE & Co. KG", not "Sapient"."""
import re
from pathlib import Path

import yaml

from .core import norm_company

TOP_FILE = Path("companies/top.yaml")
_cache = {}


def key(company):
    return norm_company(company)


def load(path=TOP_FILE):
    """-> {"top": [names], "not_top": [names]}; re-read when the file changes, empty lists without a file."""
    p = Path(path)
    try:
        mtime = p.stat().st_mtime
    except OSError:
        return {"top": [], "not_top": []}
    hit = _cache.get(str(p))
    if hit and hit[0] == mtime:
        return hit[1]
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    lists = {k: [str(n) for n in data.get(k) or [] if str(n).strip()] for k in ("top", "not_top")}
    _cache[str(p)] = (mtime, lists)
    return lists


def _on(company_key, names):
    return any(re.search(r"(?<!\w)" + re.escape(key(n)) + r"(?!\w)", company_key) for n in names if key(n))


def is_top(company, lists, size=None):
    k = key(company)
    if not k or _on(k, lists.get("not_top") or []):
        return False
    return _on(k, lists.get("top") or []) or size == "large"
