"""Build the sanitised public JSON consumed by the GitHub Pages dashboard.

Only whitelisted, job-related public fields are exported. Candidate data (name, contact,
CV text) is never part of a Job record, and scripts/validate_data.py double-checks.
"""
from __future__ import annotations

from collections import Counter
from datetime import timedelta

from common.utils import iso, parse_iso, truncate, utcnow
from engine.cv_matcher import ROLE_FAMILY
from storage.models import Classification, Job

PUBLIC_FIELDS = ("id", "title", "company", "location", "work_mode", "experience_text", "exp_min", "exp_max",
                 "recruiter_email", "application_instructions", "original_url", "linkedin_url", "career_url",
                 "posted_at", "discovered_at", "updated_at", "classification", "source", "source_type",
                 "evidence_type", "engagement")


def source_label(source: str) -> str:
    base = source.split(":")[0]
    return {"linkedin_posts": "LinkedIn posts", "linkedin_freelance": "LinkedIn freelance posts", "hn_whoishiring": "Hacker News", "remotive": "Remotive",
            "arbeitnow": "Arbeitnow", "remoteok": "Remote OK", "jobicy": "Jobicy", "himalayas": "Himalayas",
            "career_pages": "Career pages"}.get(base, base)


def public_contact(job: Job) -> dict | None:
    """Freelance contact taken from the post itself (email, WhatsApp number, or 'DM the poster')."""
    if job.engagement != "freelance":
        return None
    c = job.contact or {}
    return {"method": c.get("method"), "email": c.get("email") or job.recruiter_email, "whatsapp": (c.get("whatsapp") or [])[:2],
            "dm": bool(c.get("dm")), "post_url": job.linkedin_url or job.original_url}


def freelance_flags(job: Job) -> list[str]:
    flags = []
    if not (job.contact or {}).get("method"):
        flags.append("No contact shown in the indexed post text: open the post to see how to reach the poster")
    if not job.match.get("primary"):
        low = [r for r in job.match.get("filter_reasons", []) if "score" in r]
        if low:
            flags.append("Low CV match (" + low[0] + ")")
    return flags


def to_public(job: Job, excerpt_chars: int = 600) -> dict:
    d = {f: getattr(job, f) for f in PUBLIC_FIELDS}
    m = job.match or {}
    d.update({
        "source_label": source_label(job.source),
        "sources_seen": [source_label(s) for s in job.sources_seen],
        "skills": job.skills[:25],
        "match_score": m.get("score", 0),
        "match_category": m.get("category"),
        "matched_skills": m.get("matched_skills", [])[:20],
        "missing_skills": m.get("missing_skills", [])[:15],
        "match_explanation": m.get("explanation", ""),
        "match_gaps": m.get("gaps", ""),
        "evidence_excerpt": (job.evidence or {}).get("excerpt"),
        "evidence_url": (job.evidence or {}).get("source_url"),
        "description_excerpt": truncate(job.description, excerpt_chars),
        "contact": public_contact(job),
        "verification_status": "Email application confirmed" if job.classification ==
        Classification.EMAIL_APPLICATION_CONFIRMED.value else job.classification,
    })
    return d


def build_dashboard_data(jobs: list[Job], state: dict, settings: dict) -> dict:
    cfg = settings.get("dashboard", {})
    include = set(cfg.get("include_classifications", [Classification.EMAIL_APPLICATION_CONFIRMED.value]))
    strong = settings.get("matching", {}).get("strong_match_threshold", 80)
    now = utcnow()
    today = now.date()

    listed = [j for j in jobs if j.engagement != "freelance" and j.classification in include and j.match.get("primary")]
    # Freelance: list every freelance post that is not Easy Apply / ATS-only / expired (Kishan asked for all of them);
    # ones without a visible contact or below the match threshold are flagged, and only primary ones are notified.
    from engine.job_filter import FREELANCE_OK
    freelance = [j for j in jobs if j.engagement == "freelance" and j.classification in FREELANCE_OK]
    freelance.sort(key=lambda j: (bool(j.match.get("primary")), j.match.get("score", 0), j.posted_at or j.discovered_at),
                   reverse=True)
    listed.sort(key=lambda j: (j.match.get("score", 0), j.posted_at or j.discovered_at), reverse=True)
    listed = listed[: cfg.get("max_jobs", 2000)]

    def disc_date(j):
        dt = parse_iso(j.discovered_at)
        return dt.date() if dt else None

    # Near-misses: clearly separate, never notified. Role-relevant only.
    review = []
    for j in jobs:
        if j in listed or j.engagement == "freelance" or not ROLE_FAMILY.search(j.title or ""):
            continue
        score = j.match.get("score", 0)
        if j.classification == Classification.EMAIL_APPLICATION_CONFIRMED.value and score >= cfg.get("review_min_score", 40):
            review.append((j, "Email application confirmed, but match score below threshold: " +
                           "; ".join(j.match.get("filter_reasons", []) + j.match.get("caps_applied", []))))
        elif j.classification == Classification.NEEDS_MANUAL_VERIFICATION.value and score >= cfg.get("review_min_score", 40):
            review.append((j, "Email application mentioned but the address could not be verified automatically: " +
                           "; ".join(j.classification_reasons)))
    review.sort(key=lambda x: x[0].match.get("score", 0), reverse=True)

    scores = [j.match.get("score", 0) for j in listed]
    by_source_all = Counter(source_label(j.source) for j in jobs)
    by_source_listed = Counter(source_label(j.source) for j in listed)
    by_class = Counter(j.classification for j in jobs)
    src_state = state.get("sources", {})
    sources = []
    for name, st in sorted(src_state.items()):
        sources.append({
            "name": source_label(name), "key": name,
            "last_run": st.get("last_run"), "last_success": st.get("last_success"),
            "last_status": st.get("last_status"), "last_error": st.get("last_error"),
            "last_note": st.get("last_note"),
            "discovered": by_source_all.get(source_label(name), 0),
            "listed": by_source_listed.get(source_label(name), 0),
        })

    return {
        "schema_version": 1,
        "generated_at": iso(now),
        "last_successful_scan": state.get("last_successful_scan"),
        "last_run": state.get("last_run"),
        "stats": {
            "total_discovered": len(jobs),
            "confirmed_email_jobs": by_class.get(Classification.EMAIL_APPLICATION_CONFIRMED.value, 0),
            "listed_jobs": len(listed),
            "review_jobs": len(review),
            "freelance_projects": len(freelance),
            "new_today": sum(1 for j in listed if disc_date(j) == today),
            "new_7_days": sum(1 for j in listed if (d := disc_date(j)) and d >= today - timedelta(days=7)),
            "strong_matches": sum(1 for s in scores if s >= strong),
            "average_match_score": round(sum(scores) / len(scores), 1) if scores else 0,
            "by_classification": dict(by_class),
            "by_source": sources,
        },
        "jobs": [to_public(j, cfg.get("description_excerpt_chars", 600)) for j in listed],
        "freelance_jobs": [{**to_public(j, cfg.get("description_excerpt_chars", 600)), "freelance_flags": freelance_flags(j)}
                           for j in freelance[: cfg.get("max_freelance_jobs", 200)]],
        "review_jobs": [{**to_public(j, cfg.get("description_excerpt_chars", 600)), "review_reason": truncate(r, 300)}
                        for j, r in review[: cfg.get("max_review_jobs", 200)]],
    }
