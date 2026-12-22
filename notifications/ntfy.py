"""ntfy push notifications (https://ntfy.sh or a self-hosted server).

Env vars: NTFY_TOPIC (required to send), NTFY_SERVER (default https://ntfy.sh), NTFY_TOKEN (optional).
Messages are published with ntfy's JSON API so UTF-8 titles/bodies are safe.
The candidate's CV is never attached or sent anywhere.
"""
from __future__ import annotations

import base64
import logging
import os

import requests

from common.logging_setup import log
from storage.models import Job

logger = logging.getLogger(__name__)


def _exp(job: Job) -> str:
    if job.exp_min is not None and job.exp_max is not None:
        return f"{job.exp_min:g}–{job.exp_max:g} Years"
    if job.exp_min is not None:
        return f"{job.exp_min:g}+ Years"
    return job.experience_text or "Not specified"


def _location(job: Job) -> str:
    loc = job.location or "Not specified"
    if job.work_mode == "remote" and "remote" not in loc.lower():
        return f"Remote ({loc})" if loc != "Not specified" else "Remote"
    if job.work_mode == "hybrid" and "hybrid" not in loc.lower():
        return f"{loc} (Hybrid)"
    return loc


def build_message(job: Job) -> dict:
    """Return the ntfy JSON payload (without topic) for a job, in the agreed text format."""
    match = job.match or {}
    why = ", ".join(match.get("matched_skills", [])[:8]) or match.get("explanation", "")
    original = job.linkedin_url or job.original_url
    if job.engagement == "freelance":
        return _freelance_message(job, match, why, original)
    lines = [
        "NEW DEVOPS JOB FOUND",
        f"Job Title: {job.title}",
        f"Company: {job.company}",
        f"Location: {_location(job)}",
        f"Experience: {_exp(job)}",
        f"Match Score: {match.get('score', 0)}/100",
        "Application Method: Email CV",
        f"Recruiter Email: {job.recruiter_email}",
        "Why it matches:",
        f"{why}.",
        "CV Submission Instructions:",
        f"{job.application_instructions or ''}",
        "Original Job Post:",
        f"{original}",
    ]
    if job.career_url and job.career_url != original:
        lines += ["Company Careers Page:", job.career_url]
    actions = [{"action": "view", "label": "Open job post", "url": original, "clear": False}]
    if job.recruiter_email:
        actions.append({"action": "view", "label": "Email recruiter", "url": f"mailto:{job.recruiter_email}"})
    return {
        "title": f"{match.get('category', 'Match')} {match.get('score', 0)}/100: {job.title} @ {job.company}"[:250],
        "message": "\n".join(lines)[:3900],
        "tags": ["briefcase", "email"],
        "priority": 5 if match.get("score", 0) >= 90 else 4,
        "click": original,
        "actions": actions,
    }


def _freelance_message(job: Job, match: dict, why: str, original: str) -> dict:
    c = job.contact or {}
    wa = (c.get("whatsapp") or [])[:2]
    email = c.get("email") or job.recruiter_email
    contact_lines = []
    if email:
        contact_lines.append(f"Email: {email}")
    for n in wa:
        contact_lines.append(f"WhatsApp: +{n}")
    if c.get("dm") or not contact_lines:
        contact_lines.append("LinkedIn: DM / comment on the post (as the post asks)")
    from engine.dashboard_export import freelance_flags
    flags = freelance_flags(job)
    if not c.get("method"):
        contact_lines = ["Not shown in the indexed post text: open the post to see how to reach the poster"]
    lines = [
        "NEW DEVOPS FREELANCE PROJECT" + (" (CHECK)" if flags else ""),
        *[f"Note: {f}" for f in flags],
        f"Project: {job.title}",
        f"Posted by: {job.company}",
        f"Location: {_location(job)}",
        f"Match Score: {match.get('score', 0)}/100",
        "Contact:",
        *contact_lines,
        "Why it matches:",
        f"{why}.",
        "What the post says:",
        (job.evidence or {}).get("excerpt") or (job.description or "")[:400],
        "Original Post:",
        f"{original}",
    ]
    actions = [{"action": "view", "label": "Open post", "url": original, "clear": False}]
    if email:
        actions.append({"action": "view", "label": "Email", "url": f"mailto:{email}"})
    if wa:
        actions.append({"action": "view", "label": "WhatsApp", "url": f"https://wa.me/{wa[0]}"})
    return {
        "title": f"FREELANCE{' (check)' if flags else ''} {match.get('score', 0)}/100: {job.title} @ {job.company}"[:250],
        "message": "\n".join(lines)[:3900],
        "tags": ["technologist", "moneybag"],
        "priority": 3 if flags else 4,
        "click": original,
        "actions": actions[:3],
    }


def _hdr(value: str) -> str:
    """RFC 2047-encode non-ASCII (or multi-line) header values; ntfy decodes them."""
    if value.isascii() and "\n" not in value:
        return value
    return "=?UTF-8?B?" + base64.b64encode(value.encode("utf-8")).decode("ascii") + "?="


def _actions_header(actions: list[dict]) -> str:
    return "; ".join(f"view, {a['label']}, {a['url']}" for a in actions)


class NtfyNotifier:
    def __init__(self, settings: dict | None = None, session: requests.Session | None = None, env=None):
        env = env if env is not None else os.environ
        cfg = (settings or {}).get("notifications", {})
        self.enabled = cfg.get("enabled", True)
        self.server = (env.get("NTFY_SERVER") or "https://ntfy.sh").rstrip("/")
        self.topic = env.get("NTFY_TOPIC") or ""
        self.token = env.get("NTFY_TOKEN") or ""
        self.timeout = (settings or {}).get("http", {}).get("timeout_seconds", 20)
        self.priority_default = cfg.get("priority_default", 4)
        self.priority_excellent = cfg.get("priority_excellent", 5)
        self.attach_image = cfg.get("attach_card_image", True)
        self.session = session or requests.Session()

    @property
    def configured(self) -> bool:
        return bool(self.enabled and self.topic)

    def send(self, job: Job) -> tuple[bool, str | None]:
        if not self.configured:
            return False, "ntfy not configured (NTFY_TOPIC missing or notifications disabled)"
        payload = build_message(job)
        payload["priority"] = self.priority_excellent if payload["priority"] == 5 else self.priority_default
        if self.attach_image:
            ok, err = self._send_with_image(job, payload)
            if ok:
                return True, None
            log(logger, logging.WARNING, "ntfy image attachment failed, sending text only", job_id=job.id, error=err)
        payload["topic"] = self.topic
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        last_err = None
        for attempt in range(1, 4):
            try:
                resp = self.session.post(self.server + "/", json=payload, headers=headers, timeout=self.timeout)
                if resp.status_code < 300:
                    log(logger, logging.INFO, "ntfy sent", job_id=job.id, attempt=attempt)
                    return True, None
                last_err = f"HTTP {resp.status_code}"
                if resp.status_code in (400, 401, 403, 413):
                    break  # not retryable
            except requests.RequestException as exc:
                last_err = type(exc).__name__
        log(logger, logging.ERROR, "ntfy failed", job_id=job.id, error=last_err)
        return False, last_err

    def _send_with_image(self, job: Job, payload: dict) -> tuple[bool, str | None]:
        try:
            from notifications.card_image import render_job_card

            png = render_job_card(job)
        except Exception as exc:  # noqa: BLE001 - image is optional
            return False, f"render failed: {type(exc).__name__}"
        headers = {
            "Filename": f"job-{job.id}.png",
            "Title": _hdr(payload["title"]),
            "Message": _hdr(payload["message"]),
            "Tags": ",".join(payload["tags"]),
            "Priority": str(payload["priority"]),
            "Click": payload["click"],
            "Actions": _hdr(_actions_header(payload["actions"])),
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        try:
            resp = self.session.put(f"{self.server}/{self.topic}", data=png, headers=headers, timeout=self.timeout)
        except requests.RequestException as exc:
            return False, type(exc).__name__
        if resp.status_code < 300:
            log(logger, logging.INFO, "ntfy sent", job_id=job.id, image=True)
            return True, None
        return False, f"HTTP {resp.status_code}"
