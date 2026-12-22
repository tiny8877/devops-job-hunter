"""Prepare Gmail *drafts* (never sent) for confirmed email-application jobs.

The bot only places a draft in the user's Gmail Drafts folder over IMAP (app password).
It never sends mail: there is no SMTP code in this project. The user reviews and sends.
"""
from __future__ import annotations

import imaplib
import re
import time
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from storage.models import Job


def draft_eligible(job: Job) -> str | None:
    """Return the address to write to, or None. Only verified addresses copied from the post."""
    if not job.match.get("primary"):
        return None
    if job.engagement == "freelance":
        email = (job.contact or {}).get("email")
        return email if email and email.lower() in (job.description or "").lower() else None
    if job.classification == "EMAIL_APPLICATION_CONFIRMED" and job.recruiter_email:
        return job.recruiter_email
    return None


def compose(job: Job, to_addr: str, candidate: dict, sender: str, cv_pdf: bytes | None,
            cv_filename: str = "CV.pdf") -> EmailMessage:
    name = candidate.get("name") or ""
    years = candidate.get("years")
    skills = ", ".join(candidate.get("skills", [])[:6])
    ms = list((job.match or {}).get("matched_skills", [])[:6])
    for sk in candidate.get("skills", []):  # snippet posts show few skills: top up from the CV
        if len(ms) >= 6:
            break
        if sk not in ms:
            ms.append(sk)
    matched = ", ".join(ms) or skills
    company = re.sub(r"\s*\(from email domain\)", "", job.company or "").strip()
    if company == "Unknown company" or (company and "." in company and " " not in company):
        company = ""  # a bare domain reads badly in a greeting
    role = job.title or "DevOps Engineer"
    exp = f"{years:g} years of" if isinstance(years, (int, float)) and years else "hands-on"
    url = job.linkedin_url or job.original_url
    kind = "project" if job.engagement == "freelance" else "role"

    msg = EmailMessage()
    msg["From"] = formataddr((name, sender)) if name else sender
    msg["To"] = to_addr
    msg["Subject"] = f"Application for {role}" + (f" at {company}" if company else "") + (f" - {name}" if name else "")
    msg["Message-ID"] = make_msgid(domain=sender.split("@")[-1] if "@" in sender else None)
    lines = [
        f"Dear Hiring Team{' at ' + company if company else ''},",
        "",
        f"I came across your post for the {role} {kind} and would like to apply. I am a DevOps / Cloud "
        f"engineer with {exp} experience, working with {matched}.",
        "",
        "Please find my CV attached. I would be glad to discuss how I can contribute.",
        "",
        f"Job post: {url}" if url else "",
        "",
        "Regards,",
        name,
        candidate.get("phone") or "",
        sender,
    ]
    msg.set_content("\n".join(l for l in lines if l is not None).strip() + "\n")
    if cv_pdf:
        msg.add_attachment(cv_pdf, maintype="application", subtype="pdf", filename=cv_filename)
    return msg


class GmailDrafts:
    """Append messages to the Gmail Drafts folder. No sending capability by design."""

    def __init__(self, address: str, app_password: str, host: str = "imap.gmail.com", imap_factory=None):
        self.address, self.password, self.host = address, app_password, host
        self.factory = imap_factory or (lambda h: imaplib.IMAP4_SSL(h, 993, timeout=30))
        self.conn = None
        self.folder = '"[Gmail]/Drafts"'

    def __enter__(self):
        self.conn = self.factory(self.host)
        self.conn.login(self.address, self.password)
        typ, boxes = self.conn.list()
        for raw in boxes or []:
            line = raw.decode(errors="ignore") if isinstance(raw, bytes) else str(raw)
            if "\\Drafts" in line:  # localized Gmail folder names
                m = re.search(r'"([^"]+)"\s*$', line) or re.search(r"(\S+)\s*$", line)
                if m:
                    self.folder = f'"{m.group(1)}"'
                break
        return self

    def add(self, msg: EmailMessage) -> None:
        typ, data = self.conn.append(self.folder, "(\\Draft)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
        if typ != "OK":
            raise RuntimeError(f"IMAP APPEND failed: {typ} {data}")

    def __exit__(self, *exc):
        try:
            self.conn.logout()
        except Exception:  # noqa: BLE001
            pass
