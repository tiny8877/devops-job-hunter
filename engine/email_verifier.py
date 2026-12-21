"""Email application verification & application-method classification.

The rule: an email address on its own is NOT enough. A job is only
EMAIL_APPLICATION_CONFIRMED when the source text explicitly says CVs/resumes/applications
can be sent to that address (same sentence, or the line right before/after it), and the
address is literally present in that text. The supporting sentence is kept as evidence.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from common.utils import parse_iso, truncate
from engine.email_extractor import FoundEmail, extract_emails
from storage.models import Classification, EvidenceType

# --- application intent -----------------------------------------------------------
_DOC = r"(?:cv|cvs|c\.v\.|resume|resumes|résumé|résumés|profile|profiles|application|applications|portfolio|bio-?data)"
APPLY_PATTERNS = [
    re.compile(rf"\b(?:send|share|email|e-mail|mail|forward|submit|drop|attach)\b[^.\n]{{0,60}}?\b{_DOC}\b", re.I),
    re.compile(rf"\b{_DOC}\b[^.\n]{{0,40}}?\b(?:to|at|on|via)\b\s*[:\-]?\s*$", re.I),
    re.compile(rf"\b{_DOC}\b\s*(?:to|at|on|via)\b", re.I),
    re.compile(r"\bapply\b[^.\n]{0,30}?\b(?:via|by|through|at|to|on|using)\b[^.\n]{0,15}?\be-?mail", re.I),
    re.compile(r"\bto apply\b[^.\n]{0,40}?\b(?:e-?mail|send|write to|mail)\b", re.I),
    re.compile(r"\binterested\b[^.\n]{0,40}?\b(?:candidates?|applicants?|folks|people|professionals|engineers)?\b[^.\n]{0,60}?\b(?:share|send|e-?mail|mail|drop|apply|reach out|forward)\b", re.I),
    re.compile(r"\b(?:e-?mail|mail|write to|reach)\s+(?:us|me|the recruiter|our team)\b[^.\n]{0,50}?\b(?:cv|resume|application|apply|profile)", re.I),
    re.compile(r"\bapplications?\s+(?:to|at)\b", re.I),
    re.compile(r"\b(?:applications?|cvs?|resumes?)\s+(?:should|can|may|must)\s+be\s+(?:sent|emailed|mailed|submitted|forwarded)\b", re.I),
]

# --- email present but NOT for applications ---------------------------------------
NEGATIVE_PATTERNS = [
    re.compile(r"\b(?:do not|don't|dont|please don't|no)\s+(?:send|email|mail)\b[^.\n]{0,30}\b(?:cv|resume|application)", re.I),
    re.compile(r"\bunsolicited\b", re.I),
    re.compile(r"\bfor\s+(?:any\s+)?(?:queries|questions|support|enquiries|inquiries|privacy|press|media|sales|partnerships?|accommodations?|feedback|complaints|grievances?)\b", re.I),
    re.compile(r"\b(?:report|reporting)\b[^.\n]{0,30}\b(?:fraud|abuse|scam)", re.I),
    re.compile(r"\b(?:accommodation|disability)\b", re.I),
]

# --- other application methods ----------------------------------------------------
EASY_APPLY_RE = re.compile(r"\beasy\s*apply\b", re.I)
LINKEDIN_DIRECT_PATTERNS = [
    re.compile(r"\bapply\s+(?:on|via|through|using|with)\s+linkedin\b", re.I),
    re.compile(r"\b(?:dm|direct message|message|inbox|ping)\s+me\b", re.I),
    re.compile(r"\bcomment\s+[\"'“]?(?:interested|yes|me)\b", re.I),
    re.compile(r"\b(?:click|use)\s+(?:the|on)?\s*(?:apply|link)\b", re.I),
    re.compile(r"\bapply\s+(?:here|below|now)\b[^.\n]{0,20}(?:lnkd\.in|linkedin\.com)", re.I),
    re.compile(r"\blnkd\.in/\S+", re.I),
]
ATS_DOMAINS = re.compile(
    r"(greenhouse\.io|boards\.greenhouse|lever\.co|myworkdayjobs\.com|workday\.com|ashbyhq\.com|smartrecruiters\.com|"
    r"icims\.com|taleo\.net|bamboohr\.com|jobvite\.com|workable\.com|recruitee\.com|breezy\.hr|successfactors|"
    r"jazzhr|applytojob\.com|teamtailor\.com|personio\.|zohorecruit|keka\.com|darwinbox|freshteam|naukri\.com|"
    r"instahyre\.com|wellfound\.com|indeed\.com|hirist|cutshort|forms\.gle|docs\.google\.com/forms|typeform\.com)",
    re.I,
)
ATS_PHRASES = re.compile(
    r"\b(?:apply\s+(?:online|on our (?:website|portal|careers? (?:page|site))|through our (?:portal|website|ats))|"
    r"register on (?:our|the) portal|fill (?:out|in)? the (?:form|application form)|apply using the link|"
    r"application form|apply at the link)\b",
    re.I,
)
EXPIRED_PATTERNS = [
    re.compile(r"\bno longer accepting applications\b", re.I),
    re.compile(r"\b(?:position|role|job|vacancy|opening)\s+(?:has been|is|was)\s+(?:filled|closed)\b", re.I),
    re.compile(r"\bapplications?\s+(?:are|is)?\s*(?:now\s+)?closed\b", re.I),
    re.compile(r"\bthis job (?:has )?expired\b", re.I),
    re.compile(r"\b(?:hiring|recruitment)\s+(?:is\s+)?(?:closed|over|complete[d]?)\b", re.I),
    re.compile(r"\b(?:job|posting) (?:is )?no longer available\b", re.I),
    re.compile(r"\bupdate:\s*(?:position|role)\s+filled\b", re.I),
]
DEADLINE_RE = re.compile(
    r"\b(?:last date(?: to apply)?|deadline|apply by|applications? close[sd]?(?: on)?|closing date)\s*(?:is|:|-|–)?\s*"
    r"(\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9},?\s+\d{4}|[A-Za-z]{3,9}\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}[/.\-]\d{1,2}[/.\-]\d{4})",
    re.I,
)
SEGMENT_SPLIT_RE = re.compile(r"\n+|(?<=[.!?])\s+(?=[A-Z0-9•\-*(\"“])|\s+[•|]\s+")
TRUNCATION_RE = re.compile(r"(?:\.\.\.|…)")


@dataclass
class VerificationResult:
    classification: str
    reasons: list[str] = field(default_factory=list)
    recruiter_email: str | None = None
    all_emails: list[str] = field(default_factory=list)
    instructions: str | None = None
    evidence: dict = field(default_factory=dict)


def segments(text: str) -> list[tuple[int, int, str]]:
    out, pos = [], 0
    for m in SEGMENT_SPLIT_RE.finditer(text):
        if m.start() > pos:
            out.append((pos, m.start(), text[pos:m.start()]))
        pos = m.end()
    if pos < len(text):
        out.append((pos, len(text), text[pos:]))
    return [s for s in out if s[2].strip()]


def _parse_deadline(raw: str) -> datetime | None:
    s = re.sub(r"(\d)(st|nd|rd|th)", r"\1", raw).replace(",", "").strip()
    for fmt in ("%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def detect_expired(text: str, *, posted_at: str | None, max_age_days: int | None,
                   now: datetime | None = None) -> str | None:
    now = now or datetime.now(timezone.utc)
    for p in EXPIRED_PATTERNS:
        m = p.search(text)
        if m:
            return f"closed marker: '{m.group(0)}'"
    for m in DEADLINE_RE.finditer(text):
        d = _parse_deadline(m.group(1))
        if d and d.date() < now.date():
            return f"application deadline passed: '{m.group(0)}'"
    if max_age_days and posted_at:
        dt = parse_iso(posted_at)
        if dt and (now - dt).days > max_age_days:
            return f"posting is {(now - dt).days} days old (limit {max_age_days})"
    return None


def _has(patterns, text: str):
    for p in patterns:
        m = p.search(text)
        if m:
            return m
    return None


class EmailVerifier:
    def __init__(self, settings: dict | None = None):
        v = (settings or {}).get("verification", {})
        self.accept_snippets = v.get("accept_search_snippet_evidence", True)
        self.snippet_same_sentence = v.get("snippet_evidence_requires_same_sentence", True)
        self.placeholder_domains = v.get("placeholder_email_domains", [])
        self.ignored_local_parts = v.get("ignored_local_parts", [])
        self.max_age_days = v.get("max_post_age_days", 45)
        self.evidence_chars = v.get("evidence_max_chars", 320)

    # ------------------------------------------------------------------ helpers
    def _email_context(self, text: str, email: FoundEmail, segs) -> tuple[int, str, str, str]:
        idx = next((i for i, (s, e, _t) in enumerate(segs) if s <= email.start < e), None)
        if idx is None:
            return -1, "", "", ""
        same = segs[idx][2]
        prev = segs[idx - 1][2] if idx > 0 else ""
        nxt = segs[idx + 1][2] if idx + 1 < len(segs) else ""
        return idx, same, prev, nxt

    def _is_truncated_near(self, text: str, email: FoundEmail) -> bool:
        tail = text[email.end:email.end + 3]
        return bool(TRUNCATION_RE.match(tail))

    # --------------------------------------------------------------------- main
    def verify(self, *, text: str, url: str, evidence_type: str, posted_at: str | None = None,
               apply_url: str | None = None, easy_apply_flag: bool = False,
               now: datetime | None = None) -> VerificationResult:
        text = text or ""
        reasons: list[str] = []
        emails = extract_emails(text, placeholder_domains=self.placeholder_domains,
                                ignored_local_parts=self.ignored_local_parts)
        all_emails = [e.address for e in emails]
        is_snippet = evidence_type == EvidenceType.SEARCH_SNIPPET.value
        url_l = (url or "").lower()
        apply_l = (apply_url or "").lower()

        # 1. expired / closed
        expired = detect_expired(text, posted_at=posted_at, max_age_days=self.max_age_days, now=now)
        if expired:
            return VerificationResult(Classification.EXPIRED_OR_CLOSED.value, [expired], None, all_emails)

        # 2. LinkedIn Easy Apply — strictly excluded even if an email also appears
        if easy_apply_flag or EASY_APPLY_RE.search(text):
            return VerificationResult(Classification.LINKEDIN_EASY_APPLY.value,
                                      ["LinkedIn Easy Apply marker found"], None, all_emails)

        # 3. explicit email application
        segs = segments(text)
        confirmed: list[tuple[FoundEmail, str, str]] = []
        ambiguous: list[str] = []
        for em in emails:
            idx, same, prev, nxt = self._email_context(text, em, segs)
            if idx < 0:
                continue
            if _has(NEGATIVE_PATTERNS, same):
                reasons.append(f"{em.address}: non-application context")
                continue
            if is_snippet and self._is_truncated_near(text, em):
                ambiguous.append(f"{em.address}: address may be truncated in search snippet")
                continue
            m_same = _has(APPLY_PATTERNS, same)
            if m_same:
                confirmed.append((em, same, m_same.group(0)))
                continue
            for neighbour in (prev, nxt):
                m_n = _has(APPLY_PATTERNS, neighbour) if neighbour else None
                if m_n and not _has(NEGATIVE_PATTERNS, neighbour):
                    if is_snippet and self.snippet_same_sentence and (
                            TRUNCATION_RE.search(neighbour) or TRUNCATION_RE.search(same)):
                        ambiguous.append(f"{em.address}: instruction split across truncated snippet")
                        break
                    sentence = (neighbour + " " + same) if neighbour is prev else (same + " " + neighbour)
                    confirmed.append((em, sentence, m_n.group(0)))
                    break

        if confirmed and is_snippet and not self.accept_snippets:
            return VerificationResult(Classification.NEEDS_MANUAL_VERIFICATION.value,
                                      ["email application found only in search snippet; snippet evidence disabled"],
                                      confirmed[0][0].address, all_emails)
        if confirmed:
            em, sentence, matched = confirmed[0]
            excerpt = truncate(re.sub(r"\s+", " ", sentence), self.evidence_chars)
            note = []
            if em.obfuscated:
                note.append("address was written in obfuscated form in the source and de-obfuscated verbatim")
            if is_snippet:
                note.append("verified from search-engine indexed text of the public post")
            return VerificationResult(
                Classification.EMAIL_APPLICATION_CONFIRMED.value,
                [f"explicit instruction '{matched.strip()}' next to {em.address}"] + note,
                em.address, all_emails, excerpt,
                {"excerpt": excerpt, "source_url": url, "evidence_type": evidence_type,
                 "matched_phrase": matched.strip(), "email": em.address, "obfuscated": em.obfuscated},
            )

        # 4. intent without a usable address, or ambiguous snippet
        if ambiguous:
            return VerificationResult(Classification.NEEDS_MANUAL_VERIFICATION.value, ambiguous, None, all_emails)
        apply_no_email = _has(APPLY_PATTERNS, text)
        if apply_no_email and not emails and re.search(r"\b(?:e-?mail|mail)\b", apply_no_email.group(0) + text, re.I) \
                and not _has(LINKEDIN_DIRECT_PATTERNS, text) and not ATS_DOMAINS.search(text + " " + apply_l):
            return VerificationResult(Classification.NEEDS_MANUAL_VERIFICATION.value,
                                      ["email application mentioned but no address present in the readable text"],
                                      None, all_emails)

        # 5. LinkedIn-only application
        if _has(LINKEDIN_DIRECT_PATTERNS, text) or "linkedin.com/jobs" in url_l or "linkedin.com/jobs" in apply_l:
            return VerificationResult(Classification.LINKEDIN_DIRECT_APPLICATION.value,
                                      ["application only via LinkedIn (apply button / DM / comment)"], None, all_emails)

        # 6. ATS only
        ats = ATS_DOMAINS.search(apply_l) or ATS_DOMAINS.search(url_l) or ATS_DOMAINS.search(text) or ATS_PHRASES.search(text)
        if ats or (apply_url and not apply_l.startswith("mailto:")):
            return VerificationResult(Classification.EXTERNAL_ATS_ONLY.value,
                                      [f"application through external system ({ats.group(0) if ats else apply_url})"],
                                      None, all_emails)

        # 7. email present but not for applications / nothing
        if emails:
            return VerificationResult(Classification.EMAIL_CONTACT_FOUND_NOT_APPLICATION_CONFIRMED.value,
                                      reasons or ["email found but the text never says to send a CV/resume there"],
                                      None, all_emails)
        return VerificationResult(Classification.NO_EMAIL_FOUND.value, ["no email address in the posting"], None, [])
