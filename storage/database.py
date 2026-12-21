"""Git-backed JSON storage.

Why JSON instead of a SQLite file: GitHub Actions runners are ephemeral, so state must be
committed somewhere. JSON diffs are reviewable, merge-friendly and small at this scale
(thousands of jobs), and they can't silently corrupt the way a half-written binary DB can.
Files are written atomically (tmp file + rename).

Files (in the data directory, which lives on the `data` branch in CI):
  jobs_db.json  - every job ever seen (all classifications), used for dedup
  state.json    - per-source scheduling state, query cursor, run history
"""
from __future__ import annotations

from pathlib import Path

from common.config import load_json, write_json_atomic
from common.utils import iso, utcnow
from engine.duplicate_checker import DuplicateChecker, fingerprints
from storage.models import Classification, Job

SCHEMA_VERSION = 1
CLASS_RANK = {
    Classification.EMAIL_APPLICATION_CONFIRMED.value: 7,
    Classification.EXPIRED_OR_CLOSED.value: 8,  # closing a job always wins
    Classification.NEEDS_MANUAL_VERIFICATION.value: 5,
    Classification.LINKEDIN_EASY_APPLY.value: 6,
    Classification.LINKEDIN_DIRECT_APPLICATION.value: 4,
    Classification.EXTERNAL_ATS_ONLY.value: 3,
    Classification.EMAIL_CONTACT_FOUND_NOT_APPLICATION_CONFIRMED.value: 2,
    Classification.NO_EMAIL_FOUND.value: 1,
}
MERGE_FIELDS = ("title", "company", "location", "work_mode", "experience_text", "exp_min", "exp_max",
                "posted_at", "career_url", "linkedin_url", "apply_url", "posting_id")


class JobDatabase:
    def __init__(self, data_dir: str | Path, dedup_threshold: float = 0.88):
        self.dir = Path(data_dir)
        self.db_path = self.dir / "jobs_db.json"
        self.state_path = self.dir / "state.json"
        db = load_json(self.db_path, default={"schema_version": SCHEMA_VERSION, "jobs": {}})
        self.jobs: dict[str, dict] = db.get("jobs", {})
        self.state: dict = load_json(self.state_path, default={"sources": {}, "runs": []})
        self.dedup = DuplicateChecker(self.jobs, dedup_threshold)

    # --------------------------------------------------------------- upsert
    def upsert(self, job: Job) -> tuple[str, Job]:
        """Insert or merge. Returns (status, stored_job) with status new|updated|unchanged."""
        job.fingerprints = fingerprints(job)
        existing_id, _signal = self.dedup.find(job)
        now = iso(utcnow())
        if existing_id is None:
            self.jobs[job.id] = job.to_dict()
            self.dedup.register(job)
            return "new", job

        old = Job.from_dict(self.jobs[existing_id])
        changed = False
        for f in MERGE_FIELDS:
            new_v, old_v = getattr(job, f), getattr(old, f)
            placeholder = old_v in (None, "", "Unknown role", "Unknown company", "Not specified", "unknown")
            if new_v not in (None, "", "Unknown role", "Unknown company", "Not specified", "unknown") and (placeholder and new_v != old_v):
                setattr(old, f, new_v)
                changed = True
        if len(job.description or "") > len(old.description or "") + 40:
            old.description = job.description
            old.skills = job.skills
            old.certifications = job.certifications
            old.evidence_type = job.evidence_type
            changed = True
        new_rank = CLASS_RANK.get(job.classification, 0)
        old_rank = CLASS_RANK.get(old.classification, 0)
        if job.classification != old.classification and new_rank >= old_rank:
            old.classification = job.classification
            old.classification_reasons = job.classification_reasons
            old.recruiter_email = job.recruiter_email or old.recruiter_email
            old.application_instructions = job.application_instructions or old.application_instructions
            old.evidence = job.evidence or old.evidence
            changed = True
        for e in job.all_emails:
            if e not in old.all_emails:
                old.all_emails.append(e)
        for s in job.sources_seen:
            if s not in old.sources_seen:
                old.sources_seen.append(s)
                changed = True
        for u in job.urls_seen:
            if u not in old.urls_seen:
                old.urls_seen.append(u)
                changed = True
        old.last_seen_at = now
        if changed:
            old.updated_at = now
        old.fingerprints = {**fingerprints(old), **old.fingerprints}
        self.jobs[existing_id] = old.to_dict()
        self.dedup.register(old)
        return ("updated" if changed else "unchanged"), old

    def get(self, job_id: str) -> Job | None:
        d = self.jobs.get(job_id)
        return Job.from_dict(d) if d else None

    def put(self, job: Job) -> None:
        self.jobs[job.id] = job.to_dict()

    def all_jobs(self) -> list[Job]:
        return [Job.from_dict(d) for d in self.jobs.values()]

    # ---------------------------------------------------------------- state
    def source_state(self, name: str) -> dict:
        return self.state.setdefault("sources", {}).setdefault(name, {})

    def record_run(self, summary: dict, keep: int = 100) -> None:
        runs = self.state.setdefault("runs", [])
        runs.append(summary)
        del runs[:-keep]

    def save(self) -> None:
        write_json_atomic(self.db_path, {"schema_version": SCHEMA_VERSION, "updated_at": iso(utcnow()),
                                         "jobs": self.jobs})
        write_json_atomic(self.state_path, self.state)
