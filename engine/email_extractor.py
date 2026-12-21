"""Extract email addresses that are LITERALLY present in a posting.

Supports common human obfuscations ("hr [at] acme [dot] com", "hr(at)acme.com").
De-obfuscation only rewrites what the poster wrote; we never build an address from a
company name or domain.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+\-])([A-Za-z0-9][A-Za-z0-9._%+\-]{0,63}@(?:[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,24})(?![A-Za-z0-9\-])"
)
_AT = r"\s*(?:\[\s*at\s*\]|\(\s*at\s*\)|\{\s*at\s*\}|<\s*at\s*>|\s+at\s+(?=[a-z0-9\-]+\s*(?:\[|\(|\{|<)?\s*dot))\s*"
_DOT = r"\s*(?:\[\s*dot\s*\]|\(\s*dot\s*\)|\{\s*dot\s*\}|<\s*dot\s*>|\s+dot\s+)\s*"
OBFUSCATED_RE = re.compile(
    rf"(?<![A-Za-z0-9._%+\-])([A-Za-z0-9][A-Za-z0-9._%+\-]{{0,63}}){_AT}((?:[A-Za-z0-9\-]+(?:{_DOT}|\.))+[A-Za-z]{{2,24}})(?![A-Za-z0-9])",
    re.IGNORECASE,
)
FILE_LIKE = re.compile(r"\.(png|jpe?g|gif|svg|webp|bmp|pdf|docx?|js|css)$", re.I)
TLD_BLACKLIST = {"png", "jpg", "jpeg", "gif", "svg", "webp", "js", "css"}


@dataclass(frozen=True)
class FoundEmail:
    address: str
    start: int
    end: int
    obfuscated: bool = False


def _clean(addr: str) -> str:
    return addr.strip().strip(".,;:()[]<>\"'").lower()


def extract_emails(text: str, *, placeholder_domains=None, ignored_local_parts=None) -> list[FoundEmail]:
    if not text:
        return []
    placeholder_domains = {d.lower() for d in (placeholder_domains or [])}
    ignored_local_parts = {l.lower() for l in (ignored_local_parts or [])}
    found: dict[str, FoundEmail] = {}

    def accept(addr: str) -> bool:
        if "@" not in addr or FILE_LIKE.search(addr):
            return False
        local, _, domain = addr.rpartition("@")
        if not local or not domain or domain.split(".")[-1] in TLD_BLACKLIST:
            return False
        if domain in placeholder_domains or local in ignored_local_parts:
            return False
        if re.fullmatch(r"\d+x", domain.split(".")[0]):  # logo@2x.png style
            return False
        if local.startswith(".") or ".." in addr:
            return False
        return True

    for m in EMAIL_RE.finditer(text):
        addr = _clean(m.group(1))
        if accept(addr) and addr not in found:
            found[addr] = FoundEmail(addr, m.start(1), m.end(1), False)

    for m in OBFUSCATED_RE.finditer(text):
        local = m.group(1)
        domain = re.sub(_DOT, ".", m.group(2), flags=re.IGNORECASE)
        addr = _clean(f"{local}@{domain}")
        if accept(addr) and addr not in found and EMAIL_RE.fullmatch(addr):
            found[addr] = FoundEmail(addr, m.start(), m.end(), True)
    return sorted(found.values(), key=lambda e: e.start)
