from datetime import datetime, timezone

import pytest

from engine.email_extractor import extract_emails
from engine.email_verifier import EmailVerifier
from storage.models import Classification as C

NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)


@pytest.fixture
def verifier(settings):
    return EmailVerifier(settings)


def classify(verifier, text, evidence="full_page", url="https://www.linkedin.com/posts/x-activity-1", **kw):
    return verifier.verify(text=text, url=url, evidence_type=evidence, now=NOW, **kw)


# ------------------------------------------------------------------ extraction
def test_extracts_plain_and_mailto_and_obfuscated():
    text = "CV to hr@acme.test, or careers [at] nimbus [dot] co [dot] in; also jobs(at)foo.test"
    found = {e.address: e.obfuscated for e in extract_emails(text)}
    assert found == {"hr@acme.test": False, "careers@nimbus.co.in": True, "jobs@foo.test": True}


def test_ignores_images_placeholders_and_noreply(settings):
    v = settings["verification"]
    text = "logo@2x.png icon@3x.jpg you@yourcompany.com noreply@acme.test real.person@acme.test"
    found = [e.address for e in extract_emails(text, placeholder_domains=v["placeholder_email_domains"],
                                               ignored_local_parts=v["ignored_local_parts"])]
    assert found == ["real.person@acme.test"]


def test_plain_at_without_dot_word_is_not_an_email():
    assert extract_emails("Meet us at the office at 5pm") == []


# --------------------------------------------------------------- verification
def test_email_application_confirmed_with_evidence(verifier, post):
    r = classify(verifier, post("email_confirmed"))
    assert r.classification == C.EMAIL_APPLICATION_CONFIRMED.value
    assert r.recruiter_email == "talent@nimbuscloud.test"
    assert "share their updated CV" in r.evidence["excerpt"]
    assert r.evidence["source_url"].startswith("https://")


def test_instruction_on_previous_line(verifier):
    r = classify(verifier, "Hiring SRE, 3+ yrs.\nInterested folks please share your resume.\nhr@cloudpeak.test")
    assert r.classification == C.EMAIL_APPLICATION_CONFIRMED.value
    assert r.recruiter_email == "hr@cloudpeak.test"


def test_obfuscated_email_confirmed_and_flagged(verifier, post):
    r = classify(verifier, post("obfuscated"))
    assert r.classification == C.EMAIL_APPLICATION_CONFIRMED.value
    assert r.recruiter_email == "jobs@securestack.test"
    assert r.evidence["obfuscated"] is True


def test_easy_apply_rejected_even_with_email(verifier, post):
    assert classify(verifier, post("easy_apply")).classification == C.LINKEDIN_EASY_APPLY.value
    r = classify(verifier, "Hiring DevOps. Send CV to hr@acme.test", easy_apply_flag=True)
    assert r.classification == C.LINKEDIN_EASY_APPLY.value


def test_linkedin_direct_application_rejected(verifier, post):
    assert classify(verifier, post("linkedin_direct")).classification == C.LINKEDIN_DIRECT_APPLICATION.value
    r = classify(verifier, "DevOps Engineer role", url="https://www.linkedin.com/jobs/view/123")
    assert r.classification == C.LINKEDIN_DIRECT_APPLICATION.value


def test_external_ats_rejected(verifier, post):
    r = classify(verifier, post("ats_only"))
    assert r.classification == C.EXTERNAL_ATS_ONLY.value
    r = classify(verifier, "Cloud Engineer, 3 yrs", apply_url="https://jobs.lever.co/acme/123")
    assert r.classification == C.EXTERNAL_ATS_ONLY.value


def test_ats_plus_email_option_is_confirmed(verifier):
    r = classify(verifier, "Apply here: https://boards.greenhouse.io/acme/jobs/1 or email your CV to jobs@acme.test")
    assert r.classification == C.EMAIL_APPLICATION_CONFIRMED.value


def test_email_contact_is_not_application(verifier, post):
    r = classify(verifier, post("contact_not_application"))
    assert r.classification == C.EMAIL_CONTACT_FOUND_NOT_APPLICATION_CONFIRMED.value
    assert r.recruiter_email is None


def test_negative_instruction(verifier):
    r = classify(verifier, "Please do not send CVs to press@acme.test. We are hiring DevOps engineers soon.")
    assert r.classification != C.EMAIL_APPLICATION_CONFIRMED.value


def test_no_email(verifier, post):
    assert classify(verifier, post("no_email")).classification == C.NO_EMAIL_FOUND.value


def test_expired_and_deadline(verifier, post):
    assert classify(verifier, post("expired")).classification == C.EXPIRED_OR_CLOSED.value
    r = classify(verifier, "Send CV to hr@acme.test. Last date to apply: 10 Dec 2026")
    assert r.classification == C.EXPIRED_OR_CLOSED.value
    r = classify(verifier, "Send CV to hr@acme.test. Last date to apply: 10 Jan 2027")
    assert r.classification == C.EMAIL_APPLICATION_CONFIRMED.value


def test_stale_post_is_expired(verifier):
    r = classify(verifier, "Send CV to hr@acme.test", posted_at="2026-09-01T00:00:00+00:00")
    assert r.classification == C.EXPIRED_OR_CLOSED.value


def test_truncated_snippet_needs_manual_verification(verifier):
    r = classify(verifier, "Hiring DevOps … send your cv to hr@acme.co…", evidence="search_snippet")
    assert r.classification == C.NEEDS_MANUAL_VERIFICATION.value


def test_email_mentioned_without_address_needs_manual(verifier):
    r = classify(verifier, "Hiring Platform Engineer. Please send your CV via email.")
    assert r.classification == C.NEEDS_MANUAL_VERIFICATION.value


def test_snippet_evidence_can_be_disabled(settings):
    s = {**settings, "verification": {**settings["verification"], "accept_search_snippet_evidence": False}}
    r = EmailVerifier(s).verify(text="Send your resume to hr@acme.test", url="https://x.test",
                                evidence_type="search_snippet", now=NOW)
    assert r.classification == C.NEEDS_MANUAL_VERIFICATION.value


def test_never_manufactures_addresses(verifier):
    r = classify(verifier, "Acme Corp (acme.test) is hiring a DevOps Engineer. Send your CV to our HR team.")
    assert r.recruiter_email is None
    assert r.classification != C.EMAIL_APPLICATION_CONFIRMED.value


def test_glued_addresses_are_split_correctly():
    found = [e.address for e in extract_emails("share resumes to contact@navthrough.incontact@navthrough.in")]
    assert found == ["contact@navthrough.in"]
    assert [e.address for e in extract_emails("Send CV: hr@acme.comContact us anytime")] == ["hr@acme.com"]
