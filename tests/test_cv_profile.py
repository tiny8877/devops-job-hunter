from datetime import date

from engine.cv_parser import parse_cv_text
from engine.profile_builder import build_profile, public_profile, titles_from_cv_title
from engine.search_config import generate_search_config


def test_cv_parsing_extracts_core_fields(sample_cv_text):
    cv = parse_cv_text(sample_cv_text, today=date(2026, 12, 21))
    assert cv.name == "Priya Sharma"
    assert cv.location == "Pune, India"
    assert cv.location_preferences == ["Remote", "Relocation"]
    assert cv.emails == ["priya.sharma@mail.test"]
    assert [p.title for p in cv.positions] == ["DevOps Engineer", "Associate Cloud Engineer"]
    assert cv.positions[0].is_current and cv.positions[0].company == "Blue Orbit Software"
    assert len(cv.certifications) == 2


def test_profile_experience_skills_and_certs(sample_profile):
    p = sample_profile
    # Jan 2021 -> Dec 2026 inclusive = 72 months
    assert p["experience"]["total_months"] == 72
    assert p["experience"]["total_years"] == 6.0
    assert p["experience"]["seniority_level"] == "senior"
    assert set(p["cloud_platforms"]) == {"AWS", "Azure"}
    for s in ("Kubernetes", "EKS", "AKS", "Terraform", "Ansible", "GitHub Actions", "Prometheus", "Trivy"):
        assert s in p["skills"]["all"], s
    assert "GCP" not in p["skills"]["all"]  # never invented
    assert set(p["certifications"]) == {"CKA", "AWS Solutions Architect"}
    assert p["candidate"]["remote_ok"] and p["candidate"]["relocation_ok"]


def test_target_roles_come_from_cv(sample_profile):
    roles = sample_profile["target_roles"]
    assert "DevOps Engineer" in roles["primary"]
    assert "Cloud Engineer" in roles["primary"]
    assert "AWS DevOps Engineer" in roles["primary"]
    assert "GCP DevOps Engineer" not in roles["primary"]  # no GCP in this CV
    assert any(r.startswith("Lead ") for r in roles["stretch"])  # 6 yrs -> senior -> lead stretch


def test_title_splitting():
    assert titles_from_cv_title("DevOps & Cloud Infrastructure Engineer")[:2] == ["DevOps Engineer", "DevOps Infrastructure Engineer"]
    assert "Cloud Engineer" in titles_from_cv_title("Junior DevOps & Cloud Engineer")


def test_focus_area_validation(sample_profile):
    v = sample_profile["validated_focus_areas"]
    assert v["Kubernetes / AKS / ECS"]["confirmed_in_cv"]
    assert "ECS" in v["Kubernetes / AKS / ECS"]["not_found_in_cv"]
    assert not v["DevSecOps"]["confirmed_in_cv"] or "Trivy" in v["DevSecOps"]["evidence"]


def test_public_profile_has_no_personal_details(sample_profile):
    pub = public_profile(sample_profile)
    blob = str(pub).lower()
    for secret in ("priya", "sharma", "mail.test", "9000000001", "linkedin.com/in", "blue orbit", "nimbus labs", "pune"):
        assert secret not in blob, secret
    assert pub["candidate"]["location"] == {"country": "India"}


def test_search_config_generated_from_profile(sample_profile):
    cfg = generate_search_config(public_profile(sample_profile))
    assert {"Cloud Engineer", "DevOps Engineer"} <= set(cfg["target_job_titles"][:3])
    assert cfg["experience_range"]["candidate_years"] == 6.0
    assert "Terraform" in cfg["skill_keywords"]
    assert all(q.startswith("site:linkedin.com/posts") for q in cfg["linkedin_queries"])
    assert cfg["min_match_score"] == 60
    # manual edits to preserved keys survive regeneration
    again = generate_search_config(public_profile(sample_profile), {"min_match_score": 75,
                                                                    "sources": {"remotive": {"enabled": False}}})
    assert again["min_match_score"] == 75 and again["sources"]["remotive"]["enabled"] is False
    assert again["sources"]["remotive"]["category"] == "devops"
