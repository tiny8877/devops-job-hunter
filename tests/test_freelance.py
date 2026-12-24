from engine.dashboard_export import build_dashboard_data
from engine.freelance import contact_methods, is_freelance, whatsapp_numbers
from engine.job_filter import primary_decision
from engine.pipeline import ScanPipeline
from notifications.ntfy import build_message
from notifications.card_image import render_job_card
from scraper.job_parser import parse_posting
from scripts.validate_data import validate
from storage.models import Classification as C, RawPosting

DM_POST = ("Looking for a freelance DevOps engineer for a 3 week Kubernetes + Terraform project on AWS. "
           "Remote, hourly basis. DM me if interested.")
WA_POST = ("Part-time Azure DevOps engineer needed for a CI/CD pipeline project. Remote. "
           "WhatsApp me on +91 98765 43210 with your profile.")


def mk(text, url="https://www.linkedin.com/posts/x_freelance-activity-7405000000000000001-x"):
    j = parse_posting(RawPosting(source="linkedin_freelance", source_type="linkedin_post", url=url, text=text))
    ScanPipeline.tag_engagement(j, "linkedin_freelance")
    return j


def test_detection_and_contacts():
    assert is_freelance("", DM_POST) and is_freelance("", WA_POST)
    assert not is_freelance("DevOps Engineer", "Full-time role in Pune. Send CV to hr@acme.test")
    assert not is_freelance("", "12 month contract role, send CV to hr@acme.test")  # 'contract' alone is a job
    assert whatsapp_numbers(WA_POST) == ["919876543210"]
    assert contact_methods(DM_POST, None) == {"method": "linkedin_dm", "email": None, "whatsapp": [], "dm": True}
    assert contact_methods(WA_POST, None)["method"] == "whatsapp"
    assert contact_methods(DM_POST, "a@b.test")["method"] == "email"
    assert contact_methods("freelance devops project, nice", None)["method"] is None


def test_freelance_primary_rules(settings):
    j = mk(DM_POST)
    j.classification = C.NO_EMAIL_FOUND.value
    j.match = {"score": 80}
    ok, reasons = primary_decision(j, {"min_match_score": 60})
    assert j.engagement == "freelance" and ok, reasons
    j.classification = C.LINKEDIN_EASY_APPLY.value
    assert not primary_decision(j, {"min_match_score": 60})[0]
    j.classification = C.NO_EMAIL_FOUND.value
    j.contact = {"method": None}
    assert not primary_decision(j, {"min_match_score": 60})[0]
    # regular jobs keep the email-only rule
    job = parse_posting(RawPosting(source="linkedin_posts", source_type="linkedin_post",
                                   url="https://www.linkedin.com/posts/y-activity-7405000000000000002-x",
                                   text="Hiring DevOps Engineer full time in Pune. DM me."))
    ScanPipeline.tag_engagement(job, "linkedin_posts")
    job.classification, job.match = C.NO_EMAIL_FOUND.value, {"score": 90}
    assert job.engagement == "job" and not primary_decision(job, {"min_match_score": 60})[0]


def test_freelance_section_message_and_validation(tmp_path, settings):
    j = mk(WA_POST)
    j.classification = C.NO_EMAIL_FOUND.value
    j.match = {"score": 75, "primary": True, "category": "Good Match", "matched_skills": ["Azure DevOps"]}
    data = build_dashboard_data([j], {"sources": {}}, settings)
    assert data["jobs"] == [] and data["review_jobs"] == []
    fj = data["freelance_jobs"][0]
    assert fj["engagement"] == "freelance" and fj["contact"]["whatsapp"] == ["919876543210"]
    assert data["stats"]["freelance_projects"] == 1
    msg = build_message(j)
    assert msg["message"].splitlines()[0] == "NEW DEVOPS FREELANCE PROJECT"
    assert msg["title"].startswith("FREELANCE 75/100")
    assert "WhatsApp: +919876543210" in msg["message"]
    assert any(a["url"] == "https://wa.me/919876543210" for a in msg["actions"])
    assert render_job_card(j)[:8] == b"\x89PNG\r\n\x1a\n"

    import json
    (tmp_path / "jobs.json").write_text(json.dumps(data))
    assert validate(tmp_path, None, None) == []
    data["jobs"] = [fj]  # a freelance project must never appear in the email-jobs list
    (tmp_path / "jobs.json").write_text(json.dumps(data))
    assert any("freelance project in the email-jobs list" in e for e in validate(tmp_path, None, None))


def test_all_freelance_posts_listed_with_flags(settings):
    good = mk(DM_POST)
    good.classification, good.match = C.NO_EMAIL_FOUND.value, {"score": 75, "primary": True}
    nocontact = mk("Freelance DevOps engineer project, remote, Kubernetes ...",
                   "https://www.linkedin.com/posts/z-activity-7405000000000000009-x")
    nocontact.classification = C.NO_EMAIL_FOUND.value
    nocontact.match = {"score": 52, "primary": False, "filter_reasons": ["no contact method", "match score 52 < 60"]}
    ats = mk("Freelance DevOps project. Apply on greenhouse", "https://www.linkedin.com/posts/q-activity-7405000000000000008-x")
    ats.classification, ats.match = C.EXTERNAL_ATS_ONLY.value, {"score": 80, "primary": False}
    data = build_dashboard_data([good, nocontact, ats], {"sources": {}}, settings)
    ids = [j["id"] for j in data["freelance_jobs"]]
    assert ids == [good.id, nocontact.id]  # ATS-only still excluded; clear match first
    flags = data["freelance_jobs"][1]["freelance_flags"]
    assert any("No contact" in f for f in flags) and any("Low CV match" in f for f in flags)
    assert data["freelance_jobs"][0]["freelance_flags"] == []


def test_flagged_freelance_alert_says_so():
    j = mk("Freelance DevOps engineer project, remote, Kubernetes ...")
    j.classification = C.NO_EMAIL_FOUND.value
    j.match = {"score": 52, "primary": False, "filter_reasons": ["match score 52 < 60"]}
    msg = build_message(j)
    lines = msg["message"].splitlines()
    assert lines[0] == "NEW DEVOPS FREELANCE PROJECT (CHECK)" and msg["title"].startswith("FREELANCE (check) 52/100")
    assert any("No contact shown" in l for l in lines) and any("Low CV match" in l for l in lines)
    assert "Not shown in the indexed post text" in msg["message"] and "LinkedIn: DM" not in msg["message"]


def test_freelance_recruiters_line_is_not_a_freelance_project():
    assert not is_freelance("DevOps Engineer", "Share CV via DM. Recruitment Vendors & Freelance Recruiters: welcome")
