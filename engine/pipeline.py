"""One scan run: discover -> parse -> verify -> match -> dedupe -> store -> notify -> export."""
from __future__ import annotations

import logging
import os
import time
from datetime import timedelta
from pathlib import Path

from common.config import load_json, write_json_atomic, CONFIG_DIR
from common.http_client import HttpClient
from common.logging_setup import log
from common.utils import iso, parse_iso, utcnow
from engine.cv_matcher import CVMatcher
from engine.dashboard_export import build_dashboard_data
from engine.email_verifier import EmailVerifier
from engine.freelance import contact_methods, is_freelance
from engine.job_filter import FREELANCE_OK
from engine.job_filter import primary_decision
from notifications.ntfy import NtfyNotifier
from scraper.base import SourceError
from scraper.career_pages import CareerPagesSource
from scraper.job_parser import parse_posting
from scraper.linkedin import LinkedInFreelanceSource, LinkedInPostsSource
from scraper.public_sources import PUBLIC_SOURCES
from storage.database import JobDatabase
from storage.models import Classification, RawPosting

logger = logging.getLogger(__name__)

FREEMAIL = {"gmail.com", "yahoo.com", "yahoo.in", "outlook.com", "hotmail.com", "live.com", "rediffmail.com",
            "icloud.com", "protonmail.com", "proton.me", "zoho.com", "aol.com", "gmx.com", "yandex.com", "mail.com"}

SOURCE_CLASSES = {"linkedin_posts": LinkedInPostsSource, "linkedin_freelance": LinkedInFreelanceSource, "career_pages": CareerPagesSource, **PUBLIC_SOURCES}


def load_profile(cv_path: str | None) -> tuple[dict, list[str]]:
    """Return (profile, private_strings). Prefers a CV file (private), else the public profile."""
    if cv_path and Path(cv_path).exists():
        from engine.cv_parser import parse_cv_file
        from engine.profile_builder import build_profile

        profile = build_profile(parse_cv_file(cv_path))
        c = profile["candidate"]
        private = [c.get("name") or ""] + c.get("contact", {}).get("emails", []) + \
                  c.get("contact", {}).get("phones", []) + c.get("contact", {}).get("linkedin", [])
        log(logger, logging.INFO, "profile built from CV", skills=len(profile["skills"]["all"]),
            years=profile["experience"]["total_years"])
        return profile, [p for p in private if p]
    profile = load_json(CONFIG_DIR / "candidate_profile.json")
    log(logger, logging.INFO, "profile loaded from config/candidate_profile.json")
    return profile, []


class ScanPipeline:
    def __init__(self, *, settings: dict, search_config: dict, profile: dict, data_dir: str, site_data_dir: str,
                 client: HttpClient | None = None, notifier: NtfyNotifier | None = None, env=None,
                 only_sources: list[str] | None = None, force: bool = False, notify: bool = True):
        self.settings = settings
        self.search_config = search_config
        self.profile = profile
        self.db = JobDatabase(data_dir, settings.get("dedup", {}).get("description_similarity_threshold", 0.88))
        self.site_data_dir = Path(site_data_dir)
        self.client = client or HttpClient(settings)
        self.notifier = notifier or NtfyNotifier(settings, env=env)
        self.env = env if env is not None else os.environ
        self.verifier = EmailVerifier(settings)
        self.matcher = CVMatcher(profile, settings)
        self.only = set(only_sources or [])
        self.force = force
        self.notify = notify
        self.deadline = time.monotonic() + settings.get("run", {}).get("max_runtime_minutes", 20) * 60

    # --------------------------------------------------------------- sources
    def _due(self, name: str, cfg: dict, st: dict) -> bool:
        if self.force:
            return True
        last = parse_iso(st.get("last_run"))
        if not last:
            return True
        interval = timedelta(minutes=max(0, int(cfg.get("min_interval_minutes", 30)) - 3))  # tolerate early/late cron
        return utcnow() - last >= interval

    def discover(self) -> tuple[list[RawPosting], dict]:
        postings, report = [], {}
        for name, cfg in self.search_config.get("sources", {}).items():
            if self.only and name not in self.only:
                continue
            if not cfg.get("enabled", True):
                report[name] = {"status": "disabled"}
                continue
            cls = SOURCE_CLASSES.get(name)
            if not cls:
                report[name] = {"status": "unknown_source"}
                continue
            st = self.db.source_state(name)
            if not self._due(name, cfg, st):
                report[name] = {"status": "not_due", "last_run": st.get("last_run")}
                continue
            if time.monotonic() > self.deadline:
                report[name] = {"status": "skipped_time_budget"}
                continue
            kwargs = {"env": self.env} if issubclass(cls, LinkedInPostsSource) else {}
            src = cls(cfg, self.client, st, self.search_config, self.settings, **kwargs)
            started = time.monotonic()
            st["last_run"] = iso(utcnow())
            try:
                found = src.fetch()
                postings.extend(found)
                st.update(last_success=st["last_run"], last_status="ok", last_error=None, last_count=len(found))
                report[name] = {"status": "ok", "postings": len(found), "seconds": round(time.monotonic() - started, 1)}
                log(logger, logging.INFO, "source ok", source=name, postings=len(found))
            except SourceError as exc:
                st.update(last_status="unavailable", last_error=str(exc)[:300])
                report[name] = {"status": "unavailable", "error": str(exc)[:300]}
                log(logger, logging.WARNING, "source unavailable", source=name, error=str(exc))
            except Exception as exc:  # noqa: BLE001 - graceful degradation per source
                st.update(last_status="error", last_error=f"{type(exc).__name__}: {str(exc)[:250]}")
                report[name] = {"status": "error", "error": f"{type(exc).__name__}: {str(exc)[:250]}"}
                log(logger, logging.ERROR, "source failed", source=name, error=repr(exc)[:300])
        return postings, report

    # -------------------------------------------------------------- process
    def process(self, postings: list[RawPosting]) -> dict:
        counts = {"new": 0, "updated": 0, "unchanged": 0, "classifications": {}}
        for raw in postings:
            if not raw.url:
                continue
            job = parse_posting(raw)
            res = self.verifier.verify(text=raw.text, url=job.original_url, evidence_type=raw.evidence_type,
                                       posted_at=job.posted_at, apply_url=raw.apply_url,
                                       easy_apply_flag=bool(raw.extra.get("easy_apply")))
            vt = parse_iso((raw.extra or {}).get("valid_through"))
            if vt and vt < utcnow():
                res.classification = Classification.EXPIRED_OR_CLOSED.value
                res.reasons = [f"validThrough {iso(vt)} has passed"]
            job.classification = res.classification
            job.classification_reasons = res.reasons
            job.recruiter_email = res.recruiter_email
            job.all_emails = res.all_emails
            job.application_instructions = res.instructions
            job.evidence = res.evidence
            if job.company == "Unknown company" and res.recruiter_email:
                domain = res.recruiter_email.split("@")[1]
                if domain not in FREEMAIL:
                    job.company = f"{domain} (from email domain)"
            self.tag_engagement(job, raw.source)
            status, stored = self.db.upsert(job)
            counts[status] += 1
            counts["classifications"][res.classification] = counts["classifications"].get(res.classification, 0) + 1
        return counts

    def reverify(self, job):
        """Re-run verification on the stored text so improved rules also fix older records."""
        if job.classification == Classification.EXPIRED_OR_CLOSED.value:
            return
        # records merged from several postings may hold evidence from text that is no longer stored
        if job.recruiter_email and job.recruiter_email.lower() not in (job.description or "").lower():
            return
        res = self.verifier.verify(text=job.description, url=job.original_url, evidence_type=job.evidence_type,
                                   posted_at=job.posted_at, apply_url=job.apply_url)
        if res.classification != job.classification or res.recruiter_email != job.recruiter_email:
            job.classification = res.classification
            job.classification_reasons = res.reasons
            job.recruiter_email = res.recruiter_email
            job.all_emails = res.all_emails
            job.application_instructions = res.instructions
            job.evidence = res.evidence
            job.updated_at = iso(utcnow())

    @staticmethod
    def tag_engagement(job, source: str | None = None) -> None:
        if (source or job.source) == "linkedin_freelance" or is_freelance(job.title, job.description):
            job.engagement = "freelance"
        else:
            job.engagement = "job"
        # for freelance, any address printed in the post is a valid contact (still never guessed)
        email = job.recruiter_email or next((e for e in job.all_emails if e.lower() in (job.description or "").lower()), None)
        job.contact = contact_methods(job.description, email) if job.engagement == "freelance" else {}

    def rescore_all(self) -> int:
        primary = 0
        for jid in list(self.db.jobs):
            job = self.db.get(jid)
            self.reverify(job)
            self.tag_engagement(job, job.source if job.engagement != "freelance" else "linkedin_freelance")
            job.match = self.matcher.score(job)
            ok, reasons = primary_decision(job, self.search_config)
            job.match["primary"] = ok
            job.match["filter_reasons"] = reasons
            primary += ok
            self.db.put(job)
        return primary

    # ---------------------------------------------------------------- notify
    def send_notifications(self) -> dict:
        cfg = self.settings.get("notifications", {})
        out = {"sent": 0, "failed": 0, "skipped": 0, "configured": self.notifier.configured}
        if not self.notify:
            out["skipped_reason"] = "notifications disabled for this run"
            return out
        max_age = self.settings.get("verification", {}).get("max_post_age_days", 45)
        pending = []
        for jid, d in self.db.jobs.items():
            n = d.get("notification") or {}
            if n.get("sent_at") or n.get("attempts", 0) >= cfg.get("max_attempts", 3):
                continue
            freelance_listed = d.get("engagement") == "freelance" and d.get("classification") in FREELANCE_OK
            if not d.get("match", {}).get("primary") and not freelance_listed:
                continue
            disc = parse_iso(d.get("discovered_at"))
            if disc and utcnow() - disc > timedelta(days=max_age):
                continue
            pending.append(jid)
        pending.sort(key=lambda j: -self.db.jobs[j].get("match", {}).get("score", 0))
        if not self.notifier.configured:
            out["skipped"] = len(pending)
            out["skipped_reason"] = "NTFY_TOPIC not set"
            return out
        for jid in pending[: cfg.get("max_per_run", 15)]:
            job = self.db.get(jid)
            ok, err = self.notifier.send(job)
            n = job.notification or {}
            n["attempts"] = n.get("attempts", 0) + 1
            if ok:
                n["sent_at"] = iso(utcnow())
                n.pop("last_error", None)
                out["sent"] += 1
            else:
                n["last_error"] = err
                out["failed"] += 1
            job.notification = n
            self.db.put(job)
        out["deferred"] = max(0, len(pending) - cfg.get("max_per_run", 15))
        return out

    # ------------------------------------------------------------------- run
    def run(self) -> dict:
        started = utcnow()
        postings, report = self.discover()
        counts = self.process(postings)
        primary = self.rescore_all()
        notif = self.send_notifications()
        ok_sources = [n for n, r in report.items() if r.get("status") == "ok"]
        attempted = [n for n, r in report.items() if r.get("status") in ("ok", "error", "unavailable")]
        self.db.state["last_run"] = iso(started)
        if ok_sources or not attempted:
            self.db.state["last_successful_scan"] = iso(started)
        summary = {"started_at": iso(started), "finished_at": iso(utcnow()), "postings": len(postings),
                   "sources": report, "jobs": counts, "primary_jobs": primary, "notifications": notif}
        self.db.record_run(summary)
        self.db.save()
        data = build_dashboard_data(self.db.all_jobs(), self.db.state, self.settings)
        write_json_atomic(self.site_data_dir / "jobs.json", data)
        log(logger, logging.INFO, "scan finished", postings=len(postings), new=counts["new"],
            updated=counts["updated"], primary=primary, notified=notif.get("sent"))
        return summary
