from scraper.job_parser import parse_posting
from storage.database import JobDatabase
from storage.models import Classification as C, RawPosting

TEXT = ("We're hiring an Azure DevOps Engineer at CloudNova (Pune, 3-5 yrs). AKS, Terraform, Azure DevOps, Helm. "
        "Interested candidates can send their CV to jobs@cloudnova.test")


def make(url, text=TEXT, source="linkedin_posts", cls=C.EMAIL_APPLICATION_CONFIRMED.value, email="jobs@cloudnova.test", **kw):
    j = parse_posting(RawPosting(source=source, source_type="linkedin_post", url=url, text=text, **kw))
    j.classification = cls
    j.recruiter_email = email
    return j


def test_same_url_with_tracking_params_is_duplicate(tmp_path):
    db = JobDatabase(tmp_path)
    s1, _ = db.upsert(make("https://www.linkedin.com/posts/a_hiring-activity-7405000000000000000-x"))
    s2, _ = db.upsert(make("https://in.linkedin.com/posts/a_hiring-activity-7405000000000000000-x/?utm_source=share&trk=1"))
    assert (s1, s2) == ("new", "unchanged") and len(db.jobs) == 1


def test_posting_id_match(tmp_path):
    db = JobDatabase(tmp_path)
    db.upsert(make("https://remotive.com/a", posting_id="remotive:1", text="Job A text " * 20))
    s, _ = db.upsert(make("https://remotive.com/b", posting_id="remotive:1", text="Totally different text " * 20))
    assert s in ("updated", "unchanged") and len(db.jobs) == 1


def test_company_title_email_match_across_sources(tmp_path):
    db = JobDatabase(tmp_path)
    db.upsert(make("https://www.linkedin.com/posts/a-activity-7405000000000000001-x", company="CloudNova", title="Azure DevOps Engineer"))
    s, job = db.upsert(make("https://cloudnova.test/careers/azure-devops", source="career_pages:html",
                            company="CloudNova Pvt Ltd", title="Azure DevOps Engineer",
                            text="Different wording entirely, apply by email to jobs@cloudnova.test " * 3,
                            career_url="https://cloudnova.test/careers"))
    assert s == "updated" and len(db.jobs) == 1
    assert job.career_url == "https://cloudnova.test/careers"
    assert set(job.sources_seen) == {"linkedin_posts", "career_pages:html"}


def test_near_duplicate_description(tmp_path):
    db = JobDatabase(tmp_path)
    db.upsert(make("https://www.linkedin.com/posts/a-activity-7405000000000000002-x"))
    reposted = TEXT.replace("Interested", "Interested and immediate joiner")
    s, _ = db.upsert(make("https://www.linkedin.com/posts/b-activity-7405000000000000003-y", text=reposted))
    assert s != "new" and len(db.jobs) == 1


def test_different_jobs_are_not_merged(tmp_path):
    db = JobDatabase(tmp_path)
    db.upsert(make("https://www.linkedin.com/posts/a-activity-7405000000000000004-x"))
    other = "Hiring Platform Engineer at Zeta (Hyderabad). Kubernetes, Go. Send resume to hr@zeta.test"
    s, _ = db.upsert(make("https://www.linkedin.com/posts/c-activity-7405000000000000005-z", text=other, email="hr@zeta.test"))
    assert s == "new" and len(db.jobs) == 2


def test_rediscovery_updates_details_and_persists(tmp_path):
    db = JobDatabase(tmp_path)
    first = make("https://news.ycombinator.com/item?id=1", text="Send your CV to jobs@cloudnova.test", title=None)
    first.classification = C.NEEDS_MANUAL_VERIFICATION.value
    db.upsert(first)
    s, job = db.upsert(make("https://news.ycombinator.com/item?id=1"))
    assert s == "updated"
    assert job.classification == C.EMAIL_APPLICATION_CONFIRMED.value
    assert "AKS" in job.description
    db.save()
    again = JobDatabase(tmp_path)
    assert len(again.jobs) == 1 and again.get(job.id).classification == C.EMAIL_APPLICATION_CONFIRMED.value
