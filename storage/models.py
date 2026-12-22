"""Data models shared across scrapers, engine and storage."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class Classification(str, Enum):
    EMAIL_APPLICATION_CONFIRMED = "EMAIL_APPLICATION_CONFIRMED"
    EMAIL_CONTACT_FOUND_NOT_APPLICATION_CONFIRMED = "EMAIL_CONTACT_FOUND_NOT_APPLICATION_CONFIRMED"
    LINKEDIN_EASY_APPLY = "LINKEDIN_EASY_APPLY"
    LINKEDIN_DIRECT_APPLICATION = "LINKEDIN_DIRECT_APPLICATION"
    EXTERNAL_ATS_ONLY = "EXTERNAL_ATS_ONLY"
    NO_EMAIL_FOUND = "NO_EMAIL_FOUND"
    EXPIRED_OR_CLOSED = "EXPIRED_OR_CLOSED"
    NEEDS_MANUAL_VERIFICATION = "NEEDS_MANUAL_VERIFICATION"


class EvidenceType(str, Enum):
    FULL_PAGE = "full_page"            # original page fetched and read
    API_DESCRIPTION = "api_description"  # full description from an official/public API
    SEARCH_SNIPPET = "search_snippet"  # text indexed by a search engine (page itself not fetchable)


@dataclass
class RawPosting:
    """What a scraper returns: unprocessed text + whatever metadata the source exposes."""
    source: str                  # e.g. "linkedin_posts", "remotive", "career_pages:greenhouse"
    source_type: str             # "linkedin_post" | "career_page" | "public_board"
    url: str                     # original posting URL (never a search-result URL)
    text: str                    # full text we could legitimately read
    evidence_type: str = EvidenceType.API_DESCRIPTION.value
    title: str | None = None
    company: str | None = None
    location: str | None = None
    posted_at: str | None = None  # ISO-8601
    posting_id: str | None = None
    apply_url: str | None = None
    career_url: str | None = None
    tags: list[str] = field(default_factory=list)
    remote: bool | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class Job:
    id: str
    source: str
    source_type: str
    title: str
    company: str
    location: str
    work_mode: str               # remote | hybrid | onsite | unknown
    experience_text: str | None
    exp_min: float | None
    exp_max: float | None
    skills: list[str]
    certifications: list[str]
    description: str
    original_url: str
    linkedin_url: str | None
    career_url: str | None
    apply_url: str | None
    posting_id: str | None
    posted_at: str | None
    discovered_at: str
    updated_at: str
    last_seen_at: str
    classification: str = Classification.NEEDS_MANUAL_VERIFICATION.value
    classification_reasons: list[str] = field(default_factory=list)
    recruiter_email: str | None = None
    all_emails: list[str] = field(default_factory=list)
    application_instructions: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    match: dict[str, Any] = field(default_factory=dict)
    fingerprints: dict[str, str] = field(default_factory=dict)
    sources_seen: list[str] = field(default_factory=list)
    urls_seen: list[str] = field(default_factory=list)
    notification: dict[str, Any] = field(default_factory=dict)
    evidence_type: str = EvidenceType.API_DESCRIPTION.value
    engagement: str = "job"                      # job | freelance
    contact: dict[str, Any] = field(default_factory=dict)  # freelance contact methods found in the post

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Job":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})

    @property
    def is_primary(self) -> bool:
        return bool(self.match.get("primary"))
