import pytest

from engine.cv_matcher import CVMatcher, experience_fit, title_similarity
from scraper.job_parser import extract_experience, extract_location, extract_title, linkedin_post_timestamp, parse_posting
from storage.models import RawPosting


@pytest.fixture
def matcher(sample_profile, settings):
    return CVMatcher(sample_profile, settings)


def job_from(text, **kw):
    return parse_posting(RawPosting(source="test", source_type="linkedin_post", url="https://jobs.test/1", text=text, **kw))


# ----------------------------------------------------------------- parsing
@pytest.mark.parametrize("text,lo,hi", [
    ("Experience: 3-5 years", 3, 5), ("3 to 6 yrs of exp", 3, 6), ("5+ years in DevOps", 5, None),
    ("minimum 4 years", 4, None), ("2 years of hands-on experience", 2, 4), ("Freshers welcome", 0, 1),
])
def test_experience_extraction(text, lo, hi):
    _t, a, b = extract_experience(text)
    assert (a, b) == (lo, hi)


def test_title_and_location_extraction(post):
    t = post("email_confirmed")
    assert extract_title(t) == "Azure DevOps Engineer"
    assert "Remote" in extract_location(t)
    assert extract_title("Urgent opening: Sr. Azure Cloud Infrastructure Engineer (Pune)") == "Sr. Azure Cloud Infrastructure Engineer"


def test_linkedin_activity_id_gives_post_date():
    ts = linkedin_post_timestamp("https://www.linkedin.com/posts/x_hiring-activity-7275000000000000000-abcd")
    assert ts.startswith("2024-12-18")


# --------------------------------------------------------- title matching
def test_title_similarity_ranks_relevant_titles():
    targets = ["DevOps Engineer", "Azure DevOps Engineer", "Site Reliability Engineer"]
    assert title_similarity("Senior Azure DevOps Engineer", targets)[0] >= 0.9
    assert title_similarity("SRE", targets)[0] >= 0.9
    assert title_similarity("Java Developer", targets)[0] < 0.45
    assert title_similarity("Sales Manager - DevOps tools", targets)[0] == 0.0


# ------------------------------------------------------------- experience
def test_experience_fit():
    assert experience_fit(4, 3, 5, 0.5)[0] == 1.0
    assert experience_fit(4, 8, None, 0.5)[0] < 0.2
    assert 0.5 < experience_fit(4, 1, 2, 0.5)[0] < 1
    assert experience_fit(4, None, None, 0.5)[0] == 0.5


# ---------------------------------------------------------- skill matching
def test_skill_matching_lists_matched_and_missing(matcher):
    j = job_from("Hiring DevOps Engineer, 4-6 years, Bengaluru. AWS, EKS, Terraform, Helm, Ansible, Pulumi, Datadog.")
    r = matcher.score(j)
    assert {"AWS", "EKS", "Terraform", "Helm", "Ansible"} <= set(r["matched_skills"])
    assert {"Pulumi", "Datadog"} <= set(r["missing_skills"])
    assert "Missing" in r["gaps"]


# ----------------------------------------------------------------- scoring
def test_strong_relevant_job_scores_high(matcher):
    j = job_from("We're hiring a Senior DevOps Engineer (5-8 years), Remote India. AWS, EKS, Kubernetes, Terraform, "
                 "ArgoCD, GitHub Actions, Prometheus, Grafana, Helm. CKA preferred. Send CV to jobs@acme.test")
    r = matcher.score(j)
    assert r["score"] >= 85, r
    assert r["category"] in ("Excellent Match", "Strong Match")
    assert "CKA" in r["matched_certifications"]


def test_word_devops_alone_is_not_a_strong_match(matcher):
    r = matcher.score(job_from("Hiring DevOps Engineer. Send CV to hr@acme.test"))
    assert r["score"] < 60 and r["category"] == "Reject"
    # even with perfect title / experience / location, no skill evidence => capped below 60
    r = matcher.score(job_from("Hiring DevOps Engineer, 5-7 years, Remote India. Send CV to hr@acme.test"))
    assert r["score"] <= 59


def test_off_target_role_rejected(matcher):
    r = matcher.score(job_from("Hiring Java Developer, Spring Boot, Kafka, Docker, AWS. 4-6 years. Pune."))
    assert r["score"] < 70


def test_restricted_remote_and_seniority_penalised(matcher):
    good = matcher.score(job_from("Hiring DevOps Engineer, remote, 4-6 years, AWS, EKS, Terraform, Helm, Prometheus"))
    bad = matcher.score(job_from("Hiring Principal DevOps Engineer, remote US only, 12+ years, AWS, EKS, Terraform, Helm, Prometheus"))
    assert good["score"] - bad["score"] >= 15


def test_weights_are_configurable(sample_profile, settings):
    s = {**settings, "matching": {**settings["matching"], "weights": {"title": 0, "skills": 100, "cloud": 0,
         "experience": 0, "seniority": 0, "location": 0, "projects": 0, "certifications": 0}}}
    r = CVMatcher(sample_profile, s).score(job_from("Platform Engineer: Kubernetes, Terraform, Helm, Ansible, Prometheus, Grafana, ArgoCD"))
    assert r["breakdown"]["skills"] * 100 == pytest.approx(r["score"], abs=1)


def test_snippet_only_posts_are_not_punished_for_invisible_skills(matcher):
    text = ("DevOps Engineer Jobs at 1Rivet India LLP Send your resume to hr@x.test. "
            "We're looking for an AWS DevOps Engineer to join our team!")
    full = job_from(text)
    snip = job_from(text)
    snip.evidence_type = "search_snippet"
    a, b = matcher.score(full), matcher.score(snip)
    assert a["score"] <= 59                 # full page with no skills => no evidence => rejected
    assert 60 <= b["score"] <= 79           # snippet => skills unknown, capped below "Strong"
    assert "not visible" in b["gaps"]
    off = job_from("Hiring Manager QC (Sheet Metal). Send CV to hr@x.test")
    off.evidence_type = "search_snippet"
    assert matcher.score(off)["score"] < 60


def test_large_experience_gap_is_rejected(sample_profile, settings):
    from engine.cv_matcher import CVMatcher
    junior = {**sample_profile, "experience": {**sample_profile["experience"], "total_years": 3.4, "seniority_level": "mid"}}
    m = CVMatcher(junior, settings)
    r = m.score(job_from("Hiring Azure DevOps Engineer, 15+ years, remote India. AKS, Terraform, Azure DevOps, Helm, "
                         "GitHub Actions, Prometheus. Share resume at a@b.test"))
    assert r["score"] <= 59 and any("yrs" in c for c in r["caps_applied"])
