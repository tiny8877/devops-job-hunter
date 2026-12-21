import json
from pathlib import Path

import pytest

from engine import pipeline as pl
from engine.dashboard_export import build_dashboard_data
from scripts.validate_data import validate
from storage.models import Classification as C, RawPosting

FIX = Path(__file__).parent / "fixtures" / "posts"


class FixtureSource:
    """Returns realistic fixture posts (test-only; never used in production)."""
    name = "linkedin_posts"
    source_type = "linkedin_post"
    calls = 0

    def __init__(self, cfg, client, state, sc, settings, **kw):
        pass

    def fetch(self):
        FixtureSource.calls += 1
        out = []
        for i, name in enumerate(["email_confirmed", "easy_apply", "linkedin_direct", "ats_only",
                                  "contact_not_application", "expired", "obfuscated", "no_email"]):
            out.append(RawPosting(source="linkedin_posts", source_type="linkedin_post",
                                  url=f"https://www.linkedin.com/posts/r{i}_hiring-activity-74050000000000000{i:02d}-x",
                                  text=(FIX / f"{name}.txt").read_text(), evidence_type="full_page",
                                  posted_at="2026-12-19T09:00:00+00:00"))
        return out


class BrokenSource(FixtureSource):
    def fetch(self):
        raise RuntimeError("network down")


class FakeNotifier:
    configured = True

    def __init__(self):
        self.sent = []

    def send(self, job):
        self.sent.append(job.id)
        return True, None


@pytest.fixture
def run(tmp_path, monkeypatch, settings, sample_profile):
    monkeypatch.setattr(pl, "SOURCE_CLASSES", {"linkedin_posts": FixtureSource, "remotive": BrokenSource})
    notifier = FakeNotifier()
    sc = {"sources": {"linkedin_posts": {"enabled": True, "min_interval_minutes": 30},
                      "remotive": {"enabled": True}}, "min_match_score": 60}

    def _run(force=False):
        p = pl.ScanPipeline(settings=settings, search_config=sc, profile=sample_profile,
                            data_dir=str(tmp_path / "data"), site_data_dir=str(tmp_path / "site"),
                            notifier=notifier, env={}, force=force)
        return p.run(), json.loads((tmp_path / "site" / "jobs.json").read_text())
    return _run, notifier, tmp_path


def test_end_to_end_only_confirmed_jobs_listed_and_notified_once(run):
    _run, notifier, tmp = run
    summary, data = _run()
    cls = summary["jobs"]["classifications"]
    assert cls[C.EMAIL_APPLICATION_CONFIRMED.value] == 2
    assert cls[C.LINKEDIN_EASY_APPLY.value] == 1 and cls[C.LINKEDIN_DIRECT_APPLICATION.value] == 1
    assert cls[C.EXTERNAL_ATS_ONLY.value] == 1 and cls[C.EXPIRED_OR_CLOSED.value] == 1
    assert summary["sources"]["remotive"]["status"] == "error"  # failure isolated
    listed = data["jobs"]
    assert listed and all(j["classification"] == C.EMAIL_APPLICATION_CONFIRMED.value for j in listed)
    assert all(j["match_score"] >= 60 and j["evidence_excerpt"] for j in listed)
    assert len(notifier.sent) == len(listed)
    assert data["stats"]["total_discovered"] == 8
    assert data["last_successful_scan"]

    # second run: same posts rediscovered -> no new records, no repeat notifications
    summary2, data2 = _run(force=True)
    assert summary2["jobs"]["new"] == 0
    assert len(notifier.sent) == len(listed)
    assert len(data2["jobs"]) == len(listed)


def test_source_interval_respected(run):
    _run, _n, _tmp = run
    FixtureSource.calls = 0
    _run()
    summary, _ = _run()
    assert summary["sources"]["linkedin_posts"]["status"] == "not_due"
    assert FixtureSource.calls == 1


def test_dashboard_json_is_sanitised(run):
    _run, _n, tmp = run
    _summary, data = _run()
    job = data["jobs"][0]
    for forbidden in ("description", "all_emails", "fingerprints", "notification", "urls_seen"):
        assert forbidden not in job
    for key in ("title", "company", "location", "experience_text", "match_score", "match_category", "recruiter_email",
                "application_instructions", "matched_skills", "missing_skills", "linkedin_url", "career_url",
                "posted_at", "discovered_at", "verification_status"):
        assert key in job
    assert validate(tmp / "site", tmp / "data", None) == []


def test_validate_detects_private_leak_and_bad_listing(tmp_path, sample_cv_text):
    site = tmp_path / "site"
    site.mkdir()
    cv = tmp_path / "cv.txt"
    cv.write_text(sample_cv_text)
    bad = {"jobs": [{"id": "1", "original_url": "https://x.test", "classification": "LINKEDIN_EASY_APPLY",
                     "recruiter_email": "a@b.test", "evidence_excerpt": "send cv to a@b.test",
                     "title": "contact priya.sharma@mail.test"}]}
    (site / "jobs.json").write_text(json.dumps(bad))
    errors = validate(site, None, str(cv))
    assert any("classification" in e for e in errors)
    assert any("private detail" in e for e in errors)


def test_build_dashboard_stats_empty():
    data = build_dashboard_data([], {"sources": {}}, {"dashboard": {}, "matching": {}})
    assert data["stats"]["listed_jobs"] == 0 and data["jobs"] == []


def test_review_section_holds_only_role_relevant_near_misses(sample_profile, settings):
    from engine.cv_matcher import CVMatcher
    from scraper.job_parser import parse_posting

    m = CVMatcher(sample_profile, settings)

    def mk(text, cls, email=None, url="https://x.test/1"):
        j = parse_posting(RawPosting(source="hn_whoishiring", source_type="public_board", url=url, text=text))
        j.classification, j.recruiter_email = cls, email
        j.evidence = {"excerpt": text} if email else {}
        j.match = m.score(j)
        j.match["primary"] = False
        j.match["filter_reasons"] = ["match score below 60"]
        return j

    near = mk("Hiring DevOps Engineer, remote US only, AWS, Terraform, Kubernetes. Send CV to a@b.test",
              C.EMAIL_APPLICATION_CONFIRMED.value, "a@b.test", "https://x.test/1")
    off = mk("Hiring Java Developer, Spring. Send CV to c@d.test", C.EMAIL_APPLICATION_CONFIRMED.value, "c@d.test",
             "https://x.test/2")
    ats = mk("Hiring DevOps Engineer, AWS, Terraform. Apply on greenhouse", C.EXTERNAL_ATS_ONLY.value, None,
             "https://x.test/3")
    data = build_dashboard_data([near, off, ats], {"sources": {}}, settings)
    assert data["jobs"] == []
    assert [j["id"] for j in data["review_jobs"]] == [near.id]
    assert "below threshold" in data["review_jobs"][0]["review_reason"]
