"""Mandatory filters deciding whether a job appears in the main results / gets notified."""
from __future__ import annotations

import re

from storage.models import Classification, Job

EXCLUDED_TYPE_PATTERNS = {
    "internship": re.compile(r"\b(?:intern|internship|trainee)\b", re.I),
    "unpaid": re.compile(r"\bunpaid\b", re.I),
    "freelance-only bidding": re.compile(r"\b(?:bid on|upwork|fiverr)\b", re.I),
}


def primary_decision(job: Job, search_config: dict | None = None) -> tuple[bool, list[str]]:
    cfg = search_config or {}
    reasons = []
    if job.classification != Classification.EMAIL_APPLICATION_CONFIRMED.value:
        reasons.append(f"classification {job.classification}")
    if not job.recruiter_email:
        reasons.append("no verified recruiter email")
    if not job.evidence.get("excerpt"):
        reasons.append("no saved evidence sentence")
    min_score = cfg.get("min_match_score", 60)
    if job.match.get("score", 0) < min_score:
        reasons.append(f"match score {job.match.get('score', 0)} < {min_score}")
    blocked = {c.lower() for c in cfg.get("blocked_companies", [])}
    if job.company and job.company.lower() in blocked:
        reasons.append("company is blocked in config")
    excluded = {e.lower() for e in cfg.get("excluded_job_types", [])}
    for name, rx in EXCLUDED_TYPE_PATTERNS.items():
        if name in excluded and rx.search(job.title or ""):
            reasons.append(f"excluded job type: {name}")
    return (not reasons), reasons
