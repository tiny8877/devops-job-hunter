"""Parse a CV (PDF / TXT / MD) into structured raw data.

The parser is layout-tolerant: it detects section headings, contact details, the
headline, job entries with date ranges, and certifications. Personal contact details
are extracted ONLY so they can be kept out of every public output (see
`profile_builder.public_profile`) and used by `scripts/validate_data.py` as a leak check.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}

SECTION_ALIASES = {
    "summary": ["professional summary", "summary", "profile", "about me", "career objective", "objective"],
    "skills": ["technical skills", "skills", "core competencies", "key skills", "technical expertise"],
    "experience": ["professional experience", "work experience", "experience", "employment history"],
    "certifications": ["certifications", "certification", "licenses & certifications", "certificates"],
    "education": ["education", "academic qualifications", "qualifications"],
    "projects": ["projects", "key projects"],
}

DATE_TOKEN = r"(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{4}|\d{1,2}/\d{4}|\d{4})"
DATE_RANGE_RE = re.compile(
    rf"(?P<start>{DATE_TOKEN})\s*(?:–|—|-|to)\s*(?P<end>{DATE_TOKEN}|present|current|now|till date)",
    re.IGNORECASE,
)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+?\d{1,3}[\s\-]?)?(?:\(?\d{2,5}\)?[\s\-]?)?\d{3,5}[\s\-]?\d{4,6}")
LINKEDIN_RE = re.compile(r"(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/in/[A-Za-z0-9\-_%]+/?", re.IGNORECASE)
TITLE_WORDS = re.compile(
    r"\b(engineer|developer|administrator|architect|consultant|specialist|lead|manager|analyst|sre|devops)\b",
    re.IGNORECASE)


@dataclass
class Position:
    title: str
    company: str | None
    location: str | None
    start: date | None
    end: date | None
    is_current: bool
    bullets: list[str] = field(default_factory=list)
    projects: list[dict] = field(default_factory=list)


@dataclass
class ParsedCV:
    raw_text: str
    name: str | None
    headline: str | None
    contact_line: str | None
    emails: list[str]
    phones: list[str]
    linkedin: list[str]
    location: str | None
    location_preferences: list[str]
    sections: dict[str, str]
    skills_lines: dict[str, str]
    positions: list[Position]
    certifications: list[str]
    summary: str


def read_cv_text(path: str | Path) -> str:
    p = Path(path)
    if p.suffix.lower() == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(p))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    return p.read_text(encoding="utf-8", errors="replace")


def parse_date_token(token: str, *, today: date | None = None) -> tuple[date | None, bool]:
    t = token.strip().lower()
    if t in {"present", "current", "now", "till date"}:
        return (today or date.today()), True
    m = re.match(r"([a-z]+)\.?\s+(\d{4})", t)
    if m and m.group(1)[:3] in MONTHS:
        return date(int(m.group(2)), MONTHS[m.group(1)[:3]], 1), False
    m = re.match(r"(\d{1,2})/(\d{4})", t)
    if m:
        return date(int(m.group(2)), max(1, min(12, int(m.group(1)))), 1), False
    m = re.match(r"(\d{4})", t)
    if m:
        return date(int(m.group(1)), 1, 1), False
    return None, False


def _heading_key(line: str) -> str | None:
    clean = re.sub(r"[^a-z& ]", "", line.strip().lower()).strip()
    if not clean or len(clean) > 40:
        return None
    for key, aliases in SECTION_ALIASES.items():
        if clean in aliases:
            return key
    return None


def split_sections(lines: list[str]) -> tuple[list[str], dict[str, list[str]]]:
    header: list[str] = []
    sections: dict[str, list[str]] = {}
    current = None
    for line in lines:
        key = _heading_key(line)
        if key and key not in sections:
            current = key
            sections[current] = []
            continue
        (sections[current] if current else header).append(line)
    return header, sections


def _join_wrapped(lines: list[str]) -> list[str]:
    """Join PDF-wrapped continuation lines onto bullets / "Category:" lines."""
    out: list[str] = []
    for raw in lines:
        line = raw.rstrip()
        if not line.strip():
            continue
        stripped = line.strip()
        starts_new = (
            stripped.startswith(("•", "-", "*", "▪", "●"))
            or re.match(r"^[A-Z][A-Za-z &/()\-]{2,40}:\s", stripped)
            or DATE_RANGE_RE.search(stripped)
            or not out
            or (DATE_RANGE_RE.search(out[-1]) and not out[-1].startswith("•"))
        )
        if starts_new:
            out.append(stripped)
        else:
            out[-1] = out[-1] + " " + stripped
    return out


def _parse_skills(lines: list[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in _join_wrapped(lines):
        m = re.match(r"^([A-Z][A-Za-z &/()\-]{2,40}):\s*(.+)$", line)
        if m:
            result[m.group(1).strip()] = m.group(2).strip()
    return result


def _split_title_dates(line: str) -> tuple[str, re.Match | None]:
    m = DATE_RANGE_RE.search(line)
    if not m:
        return line.strip(), None
    return (line[: m.start()] + line[m.end():]).strip(" |,–-\t"), m


def _parse_experience(lines: list[str], today: date | None) -> list[Position]:
    """Positions are lines with a date range followed by a company line (no date range)."""
    joined = _join_wrapped(lines)
    positions: list[Position] = []
    i = 0
    pending_project: dict | None = None
    while i < len(joined):
        line = joined[i]
        text, m = _split_title_dates(line)
        if m and not line.startswith(("•", "-", "*")):
            nxt = joined[i + 1] if i + 1 < len(joined) else ""
            nxt_text, nxt_m = _split_title_dates(nxt)
            start, _ = parse_date_token(m.group("start"), today=today)
            end, current = parse_date_token(m.group("end"), today=today)
            is_position = bool(TITLE_WORDS.search(text)) and nxt and not nxt_m and not nxt.startswith("•")
            if is_position:
                company, location = _split_company_location(nxt_text)
                positions.append(Position(text, company, location, start, end, current))
                pending_project = None
                i += 2
                continue
            if positions:  # a project inside the current position
                pending_project = {"name": text, "start": start.isoformat() if start else None,
                                   "end": end.isoformat() if end else None, "bullets": []}
                positions[-1].projects.append(pending_project)
        elif line.startswith(("•", "-", "*", "▪", "●")) and positions:
            bullet = line.lstrip("•-*▪● ").strip()
            positions[-1].bullets.append(bullet)
            if pending_project is not None:
                pending_project["bullets"].append(bullet)
        i += 1
    return positions


def _split_company_location(line: str) -> tuple[str | None, str | None]:
    parts = re.split(r"\s{2,}|\s\|\s|\t", line.strip())
    parts = [p.strip() for p in parts if p.strip()]
    if len(parts) >= 2:
        return parts[0], parts[-1]
    m = re.match(r"^(.*?)[,–-]\s*([A-Z][a-zA-Z ]+,\s*[A-Z][a-zA-Z ]+)$", line.strip())
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return (parts[0] if parts else None), None


def _parse_certifications(lines: list[str]) -> list[str]:
    return [l.lstrip("•-*▪● ").strip() for l in _join_wrapped(lines) if l.strip()]


BULLET_CHARS = "\x7f\uf0b7\uf0a7\u2022\u25aa\u25cf\u2023\u2043\u25e6"


def preprocess_lines(text: str) -> list[str]:
    """Normalise bullets and re-attach right-aligned PDF columns (dates, locations).

    pypdf emits right-aligned text (e.g. "Aug 2024 – Present") as a separate line that
    starts with a space; we join it onto the previous line with a column gap.
    """
    for ch in BULLET_CHARS:
        text = text.replace(ch, "•")
    out: list[str] = []
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        st = line.strip()
        is_right_column = bool(
            (DATE_RANGE_RE.fullmatch(st))
            or (len(st) <= 40 and re.fullmatch(r"[A-Z][\w .'\-]+,\s*[A-Z][\w .'\-]+", st))
        )
        if line.startswith(" ") and out and is_right_column:
            out[-1] = out[-1] + "    " + line.strip()
        else:
            out.append(line.strip() if not line.startswith(" ") else line.strip())
    # put each bullet on its own line even if PDF joined them
    split: list[str] = []
    for line in out:
        parts = [p.strip() for p in re.split(r"(?=•)", line) if p.strip()]
        split.extend(parts)
    return split


def parse_cv_text(text: str, *, today: date | None = None) -> ParsedCV:
    lines = preprocess_lines(text)
    header, sections = split_sections(lines)
    header = [h.strip() for h in header if h.strip()]

    name = header[0] if header else None
    if name and (EMAIL_RE.search(name) or len(name.split()) > 5):
        name = None
    if name and name.isupper():
        name = name.title()
    headline = None
    contact_line = None
    for h in header[1:]:
        if EMAIL_RE.search(h) or PHONE_RE.search(h) or "linkedin.com" in h.lower():
            contact_line = h
        elif headline is None:
            headline = h

    header_text = "\n".join(header)
    emails = sorted(set(EMAIL_RE.findall(header_text + "\n" + text)))
    phones = sorted({p.strip() for p in PHONE_RE.findall(contact_line or header_text) if len(re.sub(r"\D", "", p)) >= 10})
    linkedin = sorted(set(LINKEDIN_RE.findall(text)))

    location, prefs = None, []
    if contact_line:
        first = contact_line.split("|")[0].strip()
        if not EMAIL_RE.search(first) and not PHONE_RE.fullmatch(first.replace(" ", "")):
            m = re.match(r"^(.*?)\s*\((.*?)\)\s*$", first)
            if m:
                location = m.group(1).strip()
                prefs = [p.strip() for p in re.split(r"[/,]", m.group(2)) if p.strip()]
            else:
                location = first

    skills_lines = _parse_skills(sections.get("skills", []))
    positions = _parse_experience(sections.get("experience", []), today)
    certs = _parse_certifications(sections.get("certifications", []))
    summary = " ".join(l.strip() for l in sections.get("summary", []) if l.strip())

    return ParsedCV(
        raw_text=text, name=name, headline=headline, contact_line=contact_line,
        emails=emails, phones=phones, linkedin=linkedin, location=location,
        location_preferences=prefs, sections={k: "\n".join(v) for k, v in sections.items()},
        skills_lines=skills_lines, positions=positions, certifications=certs, summary=summary,
    )


def parse_cv_file(path: str | Path, *, today: date | None = None) -> ParsedCV:
    return parse_cv_text(read_cv_text(path), today=today)
