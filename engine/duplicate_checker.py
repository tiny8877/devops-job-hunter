"""Duplicate detection across runs and across sources.

Signals (any one is enough):
  * same canonical URL (also every URL previously seen for that job)
  * same posting identifier (LinkedIn activity id, ATS job id, API id)
  * same company + normalised title + recruiter email
  * same normalised description hash
  * near-identical description (word-shingle Jaccard >= threshold) for jobs sharing
    the same recruiter email or company
"""
from __future__ import annotations

import re

from common.utils import canonical_url, normalize_text, sha1
from storage.models import Job

_LEVEL = re.compile(r"\b(senior|sr|junior|jr|lead|principal|staff|associate|mid level|urgent|immediate)\b")


def norm_company(c: str | None) -> str:
    c = normalize_text(c)
    c = re.sub(r"\b(pvt|private|ltd|limited|llc|inc|corp|corporation|technologies|technology|solutions|gmbh|co)\b", "", c)
    return re.sub(r"\s+", " ", c).strip()


def norm_title(t: str | None) -> str:
    t = normalize_text(t).replace("sr.", "senior")
    return re.sub(r"\s+", " ", t).strip()


def norm_description(d: str | None) -> str:
    d = normalize_text(d)
    d = re.sub(r"\d+", "0", d)
    return d[:4000]


def shingles(text: str, k: int = 5) -> set[str]:
    words = text.split()
    if len(words) < k:
        return {" ".join(words)} if words else set()
    return {" ".join(words[i:i + k]) for i in range(len(words) - k + 1)}


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def fingerprints(job: Job) -> dict[str, str]:
    fp: dict[str, str] = {}
    url = canonical_url(job.original_url)
    if url:
        fp["url"] = sha1(url)
    if job.posting_id:
        fp["posting_id"] = sha1(job.posting_id)
    company, title = norm_company(job.company), norm_title(job.title)
    if job.recruiter_email and title and title != "unknown role":
        fp["company_title_email"] = sha1(f"{company}|{title}|{job.recruiter_email.lower()}")
    if company and company not in ("unknown", "unknown company") and title and title != "unknown role":
        fp["company_title"] = sha1(f"{company}|{_LEVEL.sub('', title).strip()}")
    desc = norm_description(job.description)
    if len(desc) > 80:
        fp["description"] = sha1(desc)
    return fp


STRONG_KEYS = ("url", "posting_id", "company_title_email", "description")


class DuplicateChecker:
    def __init__(self, jobs: dict[str, dict], threshold: float = 0.88):
        self.jobs = jobs
        self.threshold = threshold
        self.index: dict[str, str] = {}
        self._shingles: dict[str, set] = {}
        for jid, j in jobs.items():
            self._index(jid, j.get("fingerprints", {}), j.get("urls_seen", []))

    def _index(self, jid: str, fps: dict, urls: list[str]) -> None:
        for key, value in fps.items():
            self.index.setdefault(f"{key}:{value}", jid)
        for u in urls or []:
            cu = canonical_url(u)
            if cu:
                self.index.setdefault(f"url:{sha1(cu)}", jid)

    def register(self, job: Job) -> None:
        self._index(job.id, job.fingerprints, job.urls_seen)
        self._shingles.pop(job.id, None)

    def _sh(self, jid: str) -> set:
        if jid not in self._shingles:
            self._shingles[jid] = shingles(norm_description(self.jobs[jid].get("description", "")))
        return self._shingles[jid]

    def find(self, job: Job) -> tuple[str | None, str | None]:
        """Return (existing_job_id, matched_signal)."""
        fps = job.fingerprints or fingerprints(job)
        for key in STRONG_KEYS:
            if key in fps:
                hit = self.index.get(f"{key}:{fps[key]}")
                if hit and hit in self.jobs:
                    return hit, key
        # near-duplicate text among same-email / same-company jobs
        new_sh = shingles(norm_description(job.description))
        if not new_sh:
            return None, None
        email = (job.recruiter_email or "").lower()
        comp = norm_company(job.company)
        for jid, existing in self.jobs.items():
            same_email = email and (existing.get("recruiter_email") or "").lower() == email
            same_company = comp and comp not in ("unknown", "unknown company") and norm_company(existing.get("company")) == comp
            if not (same_email or same_company):
                continue
            if jaccard(new_sh, self._sh(jid)) >= self.threshold:
                return jid, "description_similarity"
        # same company+title (weak): only merge when emails don't conflict
        if "company_title" in fps:
            hit = self.index.get(f"company_title:{fps['company_title']}")
            if hit and hit in self.jobs:
                other = (self.jobs[hit].get("recruiter_email") or "").lower()
                if not email or not other or other == email:
                    return hit, "company_title"
        return None, None
