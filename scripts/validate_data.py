"""Validate generated data before it is committed / published.

Checks
  * jobs.json is valid and every listed job is EMAIL_APPLICATION_CONFIRMED with evidence + URL
  * no listed job is Easy Apply / LinkedIn-only / ATS-only
  * no duplicate ids or URLs
  * the public files contain none of the candidate's private details (name, email, phone,
    LinkedIn URL) when a CV is available via CANDIDATE_CV_PATH, and no secret values

    python -m scripts.validate_data --site-data-dir dashboard/data --data-dir data
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SECRET_ENV = ("NTFY_TOKEN", "BRAVE_API_KEY", "SERPER_API_KEY", "SERPAPI_API_KEY", "GITHUB_TOKEN")


def private_strings(cv_path: str | None) -> list[str]:
    if not cv_path or not Path(cv_path).exists():
        return []
    from engine.cv_parser import parse_cv_file

    cv = parse_cv_file(cv_path)
    vals = [cv.name or ""] + cv.emails + cv.phones + cv.linkedin
    vals += [re.sub(r"\D", "", p) for p in cv.phones]
    return [v for v in vals if v and len(v) >= 6]


def validate(site_dir: Path, data_dir: Path | None, cv_path: str | None) -> list[str]:
    errors = []
    jobs_file = site_dir / "jobs.json"
    if not jobs_file.exists():
        return [f"{jobs_file} missing"]
    raw = jobs_file.read_text(encoding="utf-8")
    data = json.loads(raw)
    ids, urls = set(), set()
    for j in data.get("jobs", []):
        jid = j.get("id")
        if jid in ids:
            errors.append(f"duplicate id {jid}")
        ids.add(jid)
        if j.get("original_url") in urls:
            errors.append(f"duplicate url {j.get('original_url')}")
        urls.add(j.get("original_url"))
        if j.get("classification") != "EMAIL_APPLICATION_CONFIRMED":
            errors.append(f"{jid}: listed with classification {j.get('classification')}")
        if not j.get("recruiter_email") or not j.get("evidence_excerpt"):
            errors.append(f"{jid}: missing recruiter email or evidence")
        elif j["recruiter_email"].lower() not in (j.get("evidence_excerpt") or "").lower() and "obfusc" not in json.dumps(j):
            # evidence must contain the address (or its obfuscated form, flagged in reasons)
            if not re.search(re.escape(j["recruiter_email"].split("@")[0]), j.get("evidence_excerpt") or "", re.I):
                errors.append(f"{jid}: evidence excerpt does not contain the recruiter email")
        if not j.get("original_url", "").startswith("https://"):
            errors.append(f"{jid}: original_url is not https")
        if re.search(r"easy\s*apply", j.get("evidence_excerpt") or "", re.I):
            errors.append(f"{jid}: evidence mentions Easy Apply")
    for j in data.get("jobs", []):
        if j.get("engagement") == "freelance":
            errors.append(f"{j.get('id')}: freelance project in the email-jobs list")
    free_ok = {"EMAIL_APPLICATION_CONFIRMED", "LINKEDIN_DIRECT_APPLICATION",
               "EMAIL_CONTACT_FOUND_NOT_APPLICATION_CONFIRMED", "NO_EMAIL_FOUND"}
    for j in data.get("freelance_jobs", []):
        jid = j.get("id")
        if jid in ids:
            errors.append(f"duplicate id {jid}")
        ids.add(jid)
        if j.get("engagement") != "freelance":
            errors.append(f"{jid}: non-freelance entry in freelance list")
        if j.get("classification") not in free_ok:
            errors.append(f"{jid}: freelance list contains {j.get('classification')}")
        if not (j.get("contact") or {}).get("method") and not j.get("freelance_flags"):
            errors.append(f"{jid}: freelance project without a contact method is not flagged")
        if not (j.get("original_url") or "").startswith("https://"):
            errors.append(f"{jid}: original_url is not https")
    for j in data.get("review_jobs", []):
        if j.get("classification") not in ("EMAIL_APPLICATION_CONFIRMED", "NEEDS_MANUAL_VERIFICATION"):
            errors.append(f"{j.get('id')}: review list contains {j.get('classification')}")
    blobs = [raw]
    if data_dir and (data_dir / "jobs_db.json").exists():
        blobs.append((data_dir / "jobs_db.json").read_text(encoding="utf-8"))
    for s in private_strings(cv_path):
        for b in blobs:
            if s.lower() in b.lower():
                errors.append("candidate private detail found in public data")
                break
    for name in SECRET_ENV:
        v = os.environ.get(name)
        if v and len(v) >= 8 and any(v in b for b in blobs):
            errors.append(f"secret {name} found in public data")
    return errors


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--site-data-dir", default=str(ROOT / "dashboard" / "data"))
    ap.add_argument("--data-dir", default=str(ROOT / "data"))
    ap.add_argument("--cv", default=os.environ.get("CANDIDATE_CV_PATH"))
    args = ap.parse_args(argv)
    errors = validate(Path(args.site_data_dir), Path(args.data_dir), args.cv)
    if errors:
        for e in errors:
            print(f"::error::{e}")
        return 1
    print("data validation passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
