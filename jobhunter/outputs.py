"""What a run sends out: the digest (file / Telegram / email) and the Notion push. Secrets come from .env."""
import json
import logging
import os
import smtplib
import time
from email.message import EmailMessage
from pathlib import Path

log = logging.getLogger("jobhunter")
NOTION_API = "https://api.notion.com/v1/pages"


# --------------------------------------------------------------------------- digest
def build_digest(rows, run_ts):
    if not rows:
        return f"Job digest {run_ts[:10]}: no new jobs above the score threshold."
    lines = [f"Job digest {run_ts[:10]} - {len(rows)} new jobs", ""]
    for r in rows:
        eng = {1: "EN ok", 0: "German needed", None: "lang ?"}[r["english_ok"]]
        skills = ", ".join(json.loads(r["skills"] or "[]")[:5])
        lines += [f"[{r['score']:.0f}] {r['title']} - {r['company']} ({r['location'] or 'n/a'})",
                  f"     {r['remote']} | {eng} | {r['seniority']} | {skills}",
                  f"     {r['apply_url'] or r['url']}", ""]
    return "\n".join(lines)


def deliver(text, cfg, http, day, data_dir="data"):
    """Print the digest, write data/digest_<day>.md, and send it to Telegram / email if enabled."""
    d = cfg.get("digest", {})
    print("\n" + text)
    if d.get("write_file", True):
        Path(data_dir).mkdir(exist_ok=True)
        (Path(data_dir) / f"digest_{day}.md").write_text(text, encoding="utf-8")
    if d.get("telegram"):
        _telegram(text, http)
    if d.get("email"):
        _email(text)


def _telegram(text, http):
    tok, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (tok and chat):
        return log.warning("telegram enabled but TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID missing")
    try:
        http.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                  json={"chat_id": chat, "text": text[:4000], "disable_web_page_preview": True}).raise_for_status()
    except Exception as e:
        log.warning("telegram digest failed: %s", e)


def _email(text):
    host, to = os.getenv("SMTP_HOST"), os.getenv("EMAIL_TO")
    if not (host and to):
        return log.warning("email enabled but SMTP_HOST / EMAIL_TO missing")
    try:
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = "Job digest", os.getenv("SMTP_USER", to), to
        msg.set_content(text)
        with smtplib.SMTP(host, int(os.getenv("SMTP_PORT", "587")), timeout=30) as s:
            s.starttls()
            s.login(os.getenv("SMTP_USER", ""), os.getenv("SMTP_PASS", ""))
            s.send_message(msg)
    except Exception as e:
        log.warning("email digest failed: %s", e)


# --------------------------------------------------------------------------- Notion
# Database properties (exact names, types): Title (title), Company (rich text), Location (rich text),
# Remote (select), Source (select), URL (url), Posted (date), Score (number), English OK (checkbox),
# Skills (multi-select), Status (select).
def _text(s):
    return [{"text": {"content": (s or "")[:1900]}}]


def page_payload(row, database_id):
    props = {
        "Title": {"title": _text(row["title"])},
        "Company": {"rich_text": _text(row["company"])},
        "Location": {"rich_text": _text(row["location"])},
        "Remote": {"select": {"name": row["remote"] or "unknown"}},
        "Source": {"select": {"name": (row["sources"] or row["source"]).split(",")[0] or "unknown"}},
        "Score": {"number": row["score"]},
        "English OK": {"checkbox": bool(row["english_ok"])},
        "Skills": {"multi_select": [{"name": s[:90]} for s in json.loads(row["skills"] or "[]")[:10]]},
        "Status": {"select": {"name": "New"}},
    }
    if row["apply_url"] or row["url"]:
        props["URL"] = {"url": row["apply_url"] or row["url"]}
    if row["posted"]:
        props["Posted"] = {"date": {"start": row["posted"]}}
    return {"parent": {"database_id": database_id}, "properties": props}


def push_notion(db, cfg, http):
    """Create a Notion page for each not-yet-pushed job above notion.min_score. Returns how many were pushed."""
    token, dbid = os.getenv("NOTION_TOKEN"), os.getenv("NOTION_DATABASE_ID")
    if not (token and dbid):
        log.warning("notion enabled but NOTION_TOKEN / NOTION_DATABASE_ID missing")
        return 0
    n = cfg.get("notion", {})
    headers = {"Authorization": f"Bearer {token}", "Notion-Version": "2022-06-28", "Content-Type": "application/json"}
    pushed = 0
    for row in db.unpushed(n.get("min_score", 40), n.get("max_per_run", 50)):
        r = http.post(NOTION_API, headers=headers, json=page_payload(row, dbid))
        if r.status_code == 200:
            db.set_notion(row["id"], r.json().get("id"))
            db.commit()
            pushed += 1
        else:
            log.warning("notion push failed (%s): %s", r.status_code, r.text[:300])
            if r.status_code in (400, 401, 403, 404):  # config problem: stop instead of hammering
                break
        time.sleep(0.35)  # Notion allows ~3 requests/second
    return pushed
