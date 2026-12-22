import json

from engine.email_drafts import GmailDrafts, compose, draft_eligible
from scraper.job_parser import parse_posting
from scripts import create_drafts
from storage.database import JobDatabase
from storage.models import Classification as C, RawPosting

POST = "Hiring Azure DevOps Engineer, Pune. Share your CV at hr@acme.test. AKS, Terraform."


def job(url="https://www.linkedin.com/posts/a-activity-7405000000000000001-x", cls=C.EMAIL_APPLICATION_CONFIRMED.value,
        email="hr@acme.test", primary=True):
    j = parse_posting(RawPosting(source="linkedin_posts", source_type="linkedin_post", url=url, text=POST))
    j.classification, j.recruiter_email, j.company = cls, email, "Acme"
    j.match = {"score": 80, "primary": primary, "matched_skills": ["Azure DevOps", "AKS", "Terraform"]}
    return j


class FakeImap:
    def __init__(self, host):
        self.appended, self.logged = [], None

    def login(self, a, p):
        self.logged = (a, p)

    def list(self):
        return "OK", [b'(\\HasNoChildren \\Drafts) "/" "[Gmail]/Drafts"']

    def append(self, folder, flags, date, data):
        self.appended.append((folder, flags, data))
        return "OK", [b"done"]

    def logout(self):
        pass


def test_eligibility_rules():
    assert draft_eligible(job()) == "hr@acme.test"
    assert draft_eligible(job(primary=False)) is None
    assert draft_eligible(job(cls=C.NO_EMAIL_FOUND.value, email=None)) is None
    f = job()
    f.engagement, f.contact = "freelance", {"method": "linkedin_dm", "email": None}
    assert draft_eligible(f) is None  # DM-only freelance: no draft


def test_compose_and_append_as_draft_only():
    msg = compose(job(), "hr@acme.test", {"name": "Test Person", "years": 3.4, "phone": "+91 00000 00000"},
                  "me@example.test", b"%PDF-1.4 fake", "Test_Person_CV.pdf")
    assert msg["To"] == "hr@acme.test" and "Azure DevOps Engineer" in msg["Subject"] and "Acme" in msg["Subject"]
    body = msg.get_body(("plain",)).get_content()
    assert "3.4 years" in body and "Test Person" in body and "linkedin.com/posts" in body
    att = list(msg.iter_attachments())
    assert att[0].get_filename() == "Test_Person_CV.pdf"
    holder = {}

    def factory(h):
        holder["c"] = FakeImap(h)
        return holder["c"]

    with GmailDrafts("me@example.test", "pw", imap_factory=factory) as gm:
        gm.add(msg)
    folder, flags, _ = holder["c"].appended[0]
    assert folder == '"[Gmail]/Drafts"' and flags == "(\\Draft)"


def test_script_once_a_day_and_never_twice(tmp_path, monkeypatch):
    db = JobDatabase(str(tmp_path))
    db.upsert(job())
    db.upsert(job(url="https://www.linkedin.com/posts/b-activity-7405000000000000002-x", primary=False))
    db.save()
    cv = tmp_path / "cv.pdf"
    cv.write_bytes(b"%PDF-1.4 fake")
    fakes = []
    monkeypatch.setattr(create_drafts, "GmailDrafts",
                        lambda a, p: GmailDrafts(a, p, imap_factory=lambda h: fakes.append(FakeImap(h)) or fakes[-1]))
    monkeypatch.setattr(create_drafts, "candidate_from_cv", lambda p: {"name": "T", "years": 3})
    monkeypatch.setenv("GMAIL_ADDRESS", "me@example.test")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcd efgh ijkl mnop")
    monkeypatch.setenv("CANDIDATE_CV_PATH", str(cv))
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    assert create_drafts.main(["--data-dir", str(tmp_path)]) == 0
    assert len(fakes[0].appended) == 1 and fakes[0].logged == ("me@example.test", "abcdefghijklmnop")
    st = json.loads((tmp_path / "drafts.json").read_text())
    assert len(st["jobs"]) == 1 and st["last_count"] == 1
    assert create_drafts.main(["--data-dir", str(tmp_path)]) == 0          # same day: skipped
    assert create_drafts.main(["--data-dir", str(tmp_path), "--force", "--all"]) == 0  # already drafted: none
    assert sum(len(f.appended) for f in fakes) == 1
    assert "me@example" not in (tmp_path / "drafts.json").read_text()


def test_test_draft_goes_to_own_mailbox_and_is_not_recorded(tmp_path, monkeypatch):
    db = JobDatabase(str(tmp_path))
    db.upsert(job())
    db.save()
    cv = tmp_path / "cv.pdf"
    cv.write_bytes(b"%PDF-1.4 fake")
    fakes = []
    monkeypatch.setattr(create_drafts, "GmailDrafts",
                        lambda a, p: GmailDrafts(a, p, imap_factory=lambda h: fakes.append(FakeImap(h)) or fakes[-1]))
    monkeypatch.setattr(create_drafts, "candidate_from_cv", lambda p: {"name": "T", "years": 3})
    monkeypatch.setenv("GMAIL_ADDRESS", "me@example.test")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "pw")
    monkeypatch.setenv("CANDIDATE_CV_PATH", str(cv))
    assert create_drafts.main(["--data-dir", str(tmp_path), "--test"]) == 0
    raw = fakes[0].appended[0][2].decode()
    assert "To: me@example.test" in raw and "[TEST DRAFT]" in raw and "hr@acme.test" not in raw.split("\n\n")[0]
    assert not (tmp_path / "drafts.json").exists()
