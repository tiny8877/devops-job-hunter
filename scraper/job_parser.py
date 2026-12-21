"""Turn a RawPosting into a structured Job (title, company, location, experience, skills)."""
from __future__ import annotations

import re

from common.utils import canonical_url, iso, normalize_text, sha1, utcnow
from engine.skill_extractor import SkillExtractor, default_extractor
from storage.models import Job, RawPosting

ROLE_WORDS = r"(?:devops|dev\s*ops|devsecops|sre|site reliability|cloud|platform|infrastructure|kubernetes|build\s*(?:and|&)\s*release|release|systems?|linux|azure|aws|gcp|automation|mlops|data)"
ROLE_NOUN = r"(?:engineer|engineers|developer|architect|administrator|admin|specialist|consultant|lead|manager|sre)"
_NOT_STOP = r"(?!(?:as|a|an|the|our|team|for|with|and|to|of|in|is|are|we|you|who|role|join|hiring|seeking|need|needs|want|urgent|looking|immediate)\b)"
TITLE_RE = re.compile(
    rf"\b((?:(?:senior|sr\.?|junior|jr\.?|lead|principal|staff|associate|mid[- ]level)\s+)?(?:{_NOT_STOP}[A-Z][\w/&+.\-]*\s+){{0,3}}?{ROLE_WORDS}(?:\s+{_NOT_STOP}[\w/&+.\-]+){{0,3}}?\s+{ROLE_NOUN})\b",
    re.I,
)
HIRING_TITLE_RE = re.compile(
    rf"(?:hiring|looking for|position|role|opening|vacancy|job title|designation|requirement)\s*(?:for|:|-|–|of)?\s*(?:an?\s+)?(?:\d+\s*x\s*)?({TITLE_RE.pattern})",
    re.I,
)
COMPANY_LINE_RE = re.compile(r"^\s*(?:company|organisation|organization|client|employer)\s*[:\-–]\s*(.{2,60})$", re.I | re.M)
COMPANY_HIRING_RE = re.compile(r"\b([A-Z][\w&.\-]*(?:[ \t]+[A-Z][\w&.\-]*){0,3})[ \t]+(?:is|are)[ \t]+(?:hiring|looking for)\b")
COMPANY_AT_RE = re.compile(r"\b(?:at|join)[ \t]+([A-Z][\w&.\-]*(?:[ \t]+[A-Z][\w&.\-]*){0,3})(?=[ \t,.!:;(]|$)", re.M)
COMPANY_DOT_RE = re.compile(r"^([A-Z][\w&.\- ]{1,50}?)\s+·\s+", re.M)
LOCATION_LINE_RE = re.compile(r"(?:^|\n)\s*(?:📍\s*)?(?:location|job location|work location|based in|place)\s*[:\-–]?\s*([^\n|•]{2,80})", re.I)
PIN_RE = re.compile(r"📍\s*([^\n|•]{2,60})")
EXP_PATTERNS = [
    (re.compile(r"(\d{1,2}(?:\.\d)?)\s*(?:\+|plus)\s*(?:years?|yrs?)", re.I), "plus"),
    (re.compile(r"(\d{1,2}(?:\.\d)?)\s*(?:-|–|—|to)\s*(\d{1,2}(?:\.\d)?)\s*(?:years?|yrs?|y\b)", re.I), "range"),
    (re.compile(r"(?:minimum|min\.?|at least|over)\s*(?:of\s*)?(\d{1,2})\s*(?:years?|yrs?)", re.I), "plus"),
    (re.compile(r"(?:experience|exp)\s*[:\-–]?\s*(\d{1,2})\s*(?:-|–|to)\s*(\d{1,2})", re.I), "range"),
    (re.compile(r"(?:experience|exp)\s*[:\-–]?\s*(\d{1,2})\s*\+", re.I), "plus"),
    (re.compile(r"(\d{1,2})\s*(?:years?|yrs?)\s+(?:of\s+)?(?:[\w\-]+\s+){0,3}experience", re.I), "exact"),
]
FRESHER_RE = re.compile(r"\b(?:fresher|freshers|entry[- ]level|graduate program|0\s*-\s*1\s*years?)\b", re.I)
REMOTE_RE = re.compile(r"\b(?:remote|work from home|wfh|anywhere|distributed team|fully remote)\b", re.I)
HYBRID_RE = re.compile(r"\bhybrid\b", re.I)
ONSITE_RE = re.compile(r"\b(?:on[- ]?site|in[- ]office|work from office|wfo)\b", re.I)
KNOWN_PLACES = [
    "Bengaluru", "Bangalore", "Pune", "Hyderabad", "Chennai", "Gurugram", "Gurgaon", "Noida", "Delhi", "New Delhi",
    "Mumbai", "Navi Mumbai", "Ahmedabad", "Jaipur", "Kolkata", "Indore", "Chandigarh", "Kochi", "Coimbatore",
    "Trivandrum", "Mohali", "Nagpur", "Bhubaneswar", "Vadodara", "Surat", "Lucknow", "Aurangabad",
    "India", "Dubai", "UAE", "Abu Dhabi", "Riyadh", "Saudi Arabia", "Doha", "Qatar", "Singapore", "Malaysia",
    "London", "United Kingdom", "UK", "Germany", "Berlin", "Netherlands", "Amsterdam", "Ireland", "Dublin",
    "Poland", "Canada", "Toronto", "USA", "United States", "Australia", "Sydney", "Europe", "EMEA", "APAC",
]
PLACE_RE = re.compile(r"\b(" + "|".join(re.escape(p) for p in KNOWN_PLACES) + r")\b")
LINKEDIN_ACTIVITY_RE = re.compile(r"(?:activity|ugcPost|share)[-:](\d{16,20})")


def linkedin_post_timestamp(url: str) -> str | None:
    """LinkedIn activity IDs embed the creation time: the first 41 bits are a ms epoch."""
    m = LINKEDIN_ACTIVITY_RE.search(url or "")
    if not m:
        return None
    try:
        ms = int(bin(int(m.group(1)))[2:43], 2)
    except ValueError:
        return None
    from datetime import datetime, timezone

    if not (1_300_000_000_000 < ms < 4_000_000_000_000):
        return None
    return iso(datetime.fromtimestamp(ms / 1000, tz=timezone.utc))


def linkedin_post_id(url: str) -> str | None:
    m = LINKEDIN_ACTIVITY_RE.search(url or "")
    return f"linkedin:{m.group(1)}" if m else None


GENERIC_HIRING_RE = re.compile(
    r"(?:hiring|looking for|position|role|opening|job title)\s*(?:for|:|-|–|of)?\s*(?:an?\s+)?"
    r"((?:[A-Z][\w/&+#.\-]*\s+){0,4}(?:Engineer|Developer|Architect|Administrator|Specialist|Consultant|Analyst|Manager|SRE|DevOps))\b")
SRE_RE = re.compile(r"\b((?:(?:senior|sr\.?|junior|jr\.?|lead|principal|staff)\s+)?(?:SRE|DevOps|DevSecOps))\b(?!\s+(?:team|culture|practices))", re.I)


def extract_title(text: str) -> str | None:
    head = text[:600]
    for rx in (HIRING_TITLE_RE, TITLE_RE, GENERIC_HIRING_RE, SRE_RE):
        m = rx.search(head)
        if m:
            return _clean_title(m.group(1))
    m = TITLE_RE.search(text)
    return _clean_title(m.group(1)) if m else None


def _clean_title(t: str) -> str:
    t = re.sub(r"\s+", " ", t).strip(" -–:|,.")
    t = re.sub(r"\bengineers\b", "Engineer", t, flags=re.I)
    words = t.split()
    keep_upper = {"sre", "aws", "gcp", "devops", "devsecops", "mlops", "ci/cd", "iac"}
    out = []
    for w in words:
        lw = w.lower()
        if lw in keep_upper:
            out.append({"devops": "DevOps", "devsecops": "DevSecOps", "mlops": "MLOps"}.get(lw, w.upper()))
        elif w.isupper() and len(w) <= 4:
            out.append(w)
        else:
            out.append(w[:1].upper() + w[1:])
    return " ".join(out)


def _company_from_pipes(text: str) -> str | None:
    for line in text.splitlines()[:3]:
        if " | " not in line:
            continue
        parts = [p.strip(" !🚀#") for p in line.split(" | ")]
        if len(parts) == 2:
            a, b = parts
            if TITLE_RE.search(a) and not TITLE_RE.search(b) and not PLACE_RE.fullmatch(b) and not b.startswith("#"):
                return re.sub(r"^(?:we'?re hiring!?\s*)", "", b, flags=re.I) or None
    return None


def extract_company(text: str) -> str | None:
    c = _company_from_pipes(text)
    if c:
        return c
    for rx in (COMPANY_LINE_RE, COMPANY_DOT_RE, COMPANY_HIRING_RE, COMPANY_AT_RE):
        m = rx.search(text)
        if m:
            c = m.group(1).strip(" .,:;-")
            if c.lower() not in {"we", "our", "the", "us", "linkedin", "hiring", "i", "my team", "our team"} and len(c) >= 2:
                return c
    return None


def extract_location(text: str) -> str | None:
    m = LOCATION_LINE_RE.search(text) or PIN_RE.search(text)
    if m:
        return m.group(1).strip(" .,;-")
    places = []
    for p in PLACE_RE.findall(text):
        if p not in places:
            places.append(p)
    if places:
        return ", ".join(places[:3])
    if REMOTE_RE.search(text):
        return "Remote"
    return None


def detect_work_mode(text: str, location: str | None, remote_flag: bool | None) -> str:
    blob = f"{location or ''}\n{text}"
    if HYBRID_RE.search(blob):
        return "hybrid"
    if remote_flag or REMOTE_RE.search(location or "") or (REMOTE_RE.search(text) and not ONSITE_RE.search(text)):
        return "remote"
    if ONSITE_RE.search(blob) or location:
        return "onsite"
    return "unknown"


def extract_experience(text: str) -> tuple[str | None, float | None, float | None]:
    best = None
    for rx, kind in EXP_PATTERNS:
        for m in rx.finditer(text):
            if kind == "range":
                lo, hi = float(m.group(1)), float(m.group(2))
                if lo > hi or hi > 30:
                    continue
                cand = (m.group(0), lo, hi)
            elif kind == "plus":
                lo = float(m.group(1))
                if lo > 25:
                    continue
                cand = (m.group(0), lo, None)
            else:
                lo = float(m.group(1))
                if lo > 25:
                    continue
                cand = (m.group(0), lo, lo + 2)
            best = best or cand
        if best:
            break
    if best:
        txt = best[0].strip()
        return txt, best[1], best[2]
    if FRESHER_RE.search(text):
        return "Fresher / entry level", 0.0, 1.0
    return None, None, None


def parse_posting(raw: RawPosting, extractor: SkillExtractor | None = None) -> Job:
    ex = extractor or default_extractor()
    text = raw.text or ""
    now = iso(utcnow())
    url = canonical_url(raw.url)
    title = raw.title or extract_title(text) or "Unknown role"
    company = raw.company or extract_company(text) or "Unknown company"
    location = raw.location or extract_location(text) or "Not specified"
    work_mode = detect_work_mode(text, raw.location, raw.remote)
    exp_text, exp_min, exp_max = extract_experience(text)
    skills = ex.extract(f"{title}\n{text}\n{' '.join(raw.tags)}")
    certs = ex.extract_certifications(text)

    posted_at = raw.posted_at
    posting_id = raw.posting_id
    linkedin_url = None
    if "linkedin.com" in (url or ""):
        linkedin_url = url
        posted_at = posted_at or linkedin_post_timestamp(url)
        posting_id = posting_id or linkedin_post_id(url)

    job_id = sha1(posting_id or url or normalize_text(title + company + text[:500]))[:16]
    return Job(
        id=job_id, source=raw.source, source_type=raw.source_type, title=title, company=company,
        location=location, work_mode=work_mode, experience_text=exp_text, exp_min=exp_min, exp_max=exp_max,
        skills=skills, certifications=certs, description=text, original_url=url,
        linkedin_url=linkedin_url, career_url=canonical_url(raw.career_url) if raw.career_url else None,
        apply_url=raw.apply_url, posting_id=posting_id, posted_at=posted_at, discovered_at=now,
        updated_at=now, last_seen_at=now, evidence_type=raw.evidence_type,
        sources_seen=[raw.source], urls_seen=[url] if url else [],
    )
