"""Daily: put one Gmail draft per new confirmed email job into the user's Drafts (never sends).

    GMAIL_ADDRESS=... GMAIL_APP_PASSWORD=... CANDIDATE_CV_PATH=cv.pdf \
      python -m scripts.create_drafts --data-dir state/data

Only job ids and timestamps are stored in state.json; the CV and personal details stay in secrets.
"""
from __future__ import annotations

import argparse
import imaplib
import json
import os
import sys
from datetime import timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from common.config import load_json, write_json_atomic  # noqa: E402
from common.utils import iso, parse_iso, utcnow  # noqa: E402
from engine.email_drafts import GmailDrafts, compose, draft_eligible  # noqa: E402
from storage.database import JobDatabase  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))


def headline_skills(prof: dict) -> list[str]:
    cats = prof.get("skills", {}).get("by_category", {})
    out = []
    for cat in ("cloud", "containers", "iac", "ci_cd", "security", "observability"):
        out += [x for x in cats.get(cat, [])[:2] if x not in out]
    return out[:8]


def candidate_from_cv(cv_path: str | None) -> dict:
    prof = load_json(ROOT / "config" / "candidate_profile.json", default={})
    out = {"years": prof.get("experience", {}).get("total_years"),
           "skills": headline_skills(prof)}
    if cv_path and Path(cv_path).exists():
        from engine.cv_parser import parse_cv_file

        cv = parse_cv_file(cv_path)
        out.update({"name": cv.name, "phone": (cv.phones or [None])[0]})
    return out


def select_jobs(db: JobDatabase, st: dict, since, include_all: bool) -> list:
    drafted = st.setdefault("jobs", {})
    out = []
    for jid in db.jobs:
        job = db.get(jid)
        to = draft_eligible(job)
        if not to or jid in drafted:
            continue
        # every listed job not drafted before: older posts can become a match later (more text indexed),
        # so "discovered since the last run" would miss them; drafts.json already prevents repeats
        out.append((job, to))
    out.sort(key=lambda x: -x[0].match.get("score", 0))
    return out


def make_test_draft(db: JobDatabase) -> int:
    addr, pw = os.environ.get("GMAIL_ADDRESS", "").strip(), os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "")
    cv_path = os.environ.get("CANDIDATE_CV_PATH")
    missing = [n for n, v in (("GMAIL_ADDRESS", addr), ("GMAIL_APP_PASSWORD", pw)) if not v]
    if not (cv_path and Path(cv_path).exists()):
        missing.append("CANDIDATE_CV_B64")
    if missing:
        print("::error::missing secret(s): " + ", ".join(missing))
        return 1
    picked = select_jobs(db, {}, None, True)
    if not picked:
        print("::error::no listed email job to use as the test sample")
        return 1
    job, _real_to = picked[0]
    cand = candidate_from_cv(cv_path)
    msg = compose(job, addr, cand, addr, Path(cv_path).read_bytes(),
                  (cand.get("name") or "Candidate").replace(" ", "_") + "_CV.pdf")
    subject = msg["Subject"]
    del msg["Subject"]
    msg["Subject"] = "[TEST DRAFT] " + subject
    try:
        with GmailDrafts(addr, pw) as gm:
            gm.add(msg)
    except imaplib.IMAP4.error as exc:
        print(f"::error::Gmail login/draft failed: {str(exc)[:200]}. Check GMAIL_ADDRESS and that GMAIL_APP_PASSWORD "
              "is a 16-letter App Password (2-Step Verification must be on)")
        return 1
    print(json.dumps({"msg": "test draft created in your own Gmail Drafts", "sample_job": job.title,
                      "attachment_bytes": len(Path(cv_path).read_bytes())}))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="data")
    ap.add_argument("--force", action="store_true", help="run even if drafts were already made today")
    ap.add_argument("--all", action="store_true", help="draft every listed job not drafted before")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--max", type=int, default=40)
    ap.add_argument("--test", action="store_true",
                    help="make ONE test draft of the best current job, addressed to your own GMAIL_ADDRESS; nothing recorded")
    args = ap.parse_args(argv)

    db = JobDatabase(args.data_dir)
    # own file (not state.json) so scans and the draft run never conflict on push
    st_path = Path(args.data_dir) / "drafts.json"
    st = load_json(st_path, default={})
    today = utcnow().astimezone(IST).date().isoformat()
    if args.test:
        return make_test_draft(db)
    if st.get("last_run_date") == today and not args.force:
        print(json.dumps({"msg": "drafts already prepared today", "date": today}))
        return 0
    since = parse_iso(st.get("last_run_at")) or (utcnow() - timedelta(hours=24))
    picked = select_jobs(db, st, since, args.all)[: args.max]
    print(json.dumps({"msg": "jobs selected for drafts", "count": len(picked)}))

    addr, pw = os.environ.get("GMAIL_ADDRESS", "").strip(), os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "")
    cv_path = os.environ.get("CANDIDATE_CV_PATH")
    if not args.dry_run and picked and not (addr and pw):
        print("::error::GMAIL_ADDRESS / GMAIL_APP_PASSWORD secrets are not set")
        return 1
    if not args.dry_run and picked and not (cv_path and Path(cv_path).exists()):
        print("::error::CANDIDATE_CV_B64 secret is not set, so the CV cannot be attached")
        return 1
    cand = candidate_from_cv(cv_path)
    cv_bytes = Path(cv_path).read_bytes() if cv_path and Path(cv_path).exists() else None
    cv_name = ((cand.get("name") or "Candidate").replace(" ", "_") + "_CV.pdf")

    made = []
    if picked and not args.dry_run:
        try:
            with GmailDrafts(addr, pw) as gm:
                for job, to in picked:
                    gm.add(compose(job, to, cand, addr, cv_bytes, cv_name))
                    st.setdefault("jobs", {})[job.id] = iso(utcnow())
                    made.append(job)
        except Exception as exc:  # noqa: BLE001 - keep the record of drafts already made
            write_json_atomic(st_path, st)
            print(f"::error::Gmail draft step failed after {len(made)} draft(s): {type(exc).__name__}: {str(exc)[:200]}")
            return 1
    elif args.dry_run:
        made = [j for j, _ in picked]
    st["last_run_at"], st["last_run_date"] = iso(utcnow()), today
    st["last_count"] = len(made)
    if not args.dry_run:
        write_json_atomic(st_path, st)
    print(json.dumps({"msg": "drafts prepared", "count": len(made), "dry_run": args.dry_run}))

    if made and not args.dry_run and os.environ.get("NTFY_TOPIC"):
        import requests

        server = (os.environ.get("NTFY_SERVER") or "https://ntfy.sh").rstrip("/")
        body = "\n".join(f"- {j.title} @ {j.company} ({j.match.get('score', 0)})" for j in made[:20])
        headers = {"Authorization": f"Bearer {os.environ['NTFY_TOKEN']}"} if os.environ.get("NTFY_TOKEN") else {}
        requests.post(server + "/", json={
            "topic": os.environ["NTFY_TOPIC"], "title": f"{len(made)} CV email drafts ready in Gmail",
            "message": "Review and send them from Gmail > Drafts (nothing was sent automatically).\n" + body,
            "tags": ["email", "memo"], "priority": 4,
            "click": "https://mail.google.com/mail/u/0/#drafts",
            "actions": [{"action": "view", "label": "Open Gmail drafts", "url": "https://mail.google.com/mail/u/0/#drafts"}],
        }, headers=headers, timeout=20)
    return 0


if __name__ == "__main__":
    sys.exit(main())
