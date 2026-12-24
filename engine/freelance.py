"""Freelance / part-time / project detection and non-email contact methods.

Regular jobs still require a confirmed email application. Freelance projects may also be
contacted by LinkedIn DM or WhatsApp, because that is how most of them are posted.
Contacts are only taken from the post text itself; nothing is guessed.
"""
from __future__ import annotations

import re

FREELANCE_RE = re.compile(
    r"\b(freelanc\w*(?!\s+(?:recruit|vendor|translator|interpreter|consultants? welcome))|part[- ]time|project[- ]based|per[- ]project|hourly(?: rate| basis)?|per hour|/\s?hr\b|"
    r"gig\b|side project|short[- ]term (?:project|engagement|assignment)|one[- ]time (?:project|task)|"
    r"looking for an? (?:devops )?consultant for a project|weekend (?:support|work)|remote project)\b",
    re.I,
)
WHATSAPP_RE = re.compile(
    r"(?:whats\s?app|wa\.me/|whatsapp me|wp\b|w/a)\s*(?:me|on|at|no\.?|number|:|-|–)?\s*[:\-]?\s*"
    r"(\+?\d[\d\s\-()]{8,16}\d)|wa\.me/(\d{10,15})",
    re.I,
)
DM_RE = re.compile(
    r"\b(?:dm|direct message|message|inbox|ping|connect with)\s+me\b|\bcomment\s+[\"'“]?(?:interested|yes|me)\b|"
    r"\bsend (?:me )?a dm\b|\bdrop (?:me )?a (?:dm|message)\b|\breach out (?:to me )?(?:here|on linkedin)\b",
    re.I,
)


def is_freelance(title: str | None, text: str | None) -> bool:
    return bool(FREELANCE_RE.search(title or "") or FREELANCE_RE.search((text or "")[:3000]))


def whatsapp_numbers(text: str | None) -> list[str]:
    out = []
    for m in WHATSAPP_RE.finditer(text or ""):
        raw = m.group(1) or m.group(2)
        digits = re.sub(r"\D", "", raw)
        if 10 <= len(digits) <= 15 and digits not in out:
            out.append(digits)
    return out


def contact_methods(text: str | None, recruiter_email: str | None) -> dict:
    """Return {'method': 'email'|'whatsapp'|'linkedin_dm'|None, 'whatsapp': [...], 'dm': bool}."""
    wa = whatsapp_numbers(text)
    dm = bool(DM_RE.search(text or ""))
    method = "email" if recruiter_email else "whatsapp" if wa else "linkedin_dm" if dm else None
    return {"method": method, "email": recruiter_email, "whatsapp": wa, "dm": dm}
