import requests

from notifications.ntfy import NtfyNotifier, build_message
from scraper.job_parser import parse_posting
from storage.models import RawPosting


def confirmed_job(post):
    j = parse_posting(RawPosting(source="linkedin_posts", source_type="linkedin_post",
                                 url="https://www.linkedin.com/posts/jane_hiring-activity-7405000000000000000-x",
                                 text=post("email_confirmed")))
    j.recruiter_email = "talent@nimbuscloud.test"
    j.application_instructions = "Interested candidates can share their updated CV at talent@nimbuscloud.test"
    j.match = {"score": 92, "category": "Excellent Match", "matched_skills": ["Azure", "AKS", "Terraform", "Azure DevOps"]}
    return j


def test_message_format(post):
    msg = build_message(confirmed_job(post))["message"].splitlines()
    assert msg[0] == "NEW DEVOPS JOB FOUND"
    assert msg[1] == "Job Title: Azure DevOps Engineer"
    assert "Match Score: 92/100" in msg
    assert "Application Method: Email CV" in msg
    assert "Recruiter Email: talent@nimbuscloud.test" in msg
    assert msg[msg.index("Why it matches:") + 1] == "Azure, AKS, Terraform, Azure DevOps."
    assert msg[msg.index("Original Job Post:") + 1].startswith("https://www.linkedin.com/posts/")
    assert any(l.startswith("Experience: 3–5 Years") for l in msg)


class FakeSession:
    def __init__(self, status=200, exc=None):
        self.status, self.exc, self.calls = status, exc, []

    def put(self, url, data=None, headers=None, timeout=None):
        self.calls.append((url, data, headers))
        if self.exc:
            raise self.exc
        r = requests.Response()
        r.status_code = self.status
        return r

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append((url, json, headers))
        if self.exc:
            raise self.exc
        r = requests.Response()
        r.status_code = self.status
        return r


def text_only(settings):
    return {**settings, "notifications": {**settings["notifications"], "attach_card_image": False}}


def test_send_with_card_image(post, settings):
    import base64
    s = FakeSession()
    n = NtfyNotifier(settings, session=s, env={"NTFY_TOPIC": "my-topic", "NTFY_TOKEN": "tk"})
    ok, _ = n.send(confirmed_job(post))
    url, body, headers = s.calls[0]
    assert ok and url == "https://ntfy.sh/my-topic"
    assert body[:8] == b"\x89PNG\r\n\x1a\n" and len(body) > 10_000
    assert headers["Filename"].endswith(".png") and headers["Authorization"] == "Bearer tk"
    msg = base64.b64decode(headers["Message"][10:-2]).decode()
    assert msg.startswith("NEW DEVOPS JOB FOUND") and "Recruiter Email: talent@nimbuscloud.test" in msg
    assert headers["Message"].isascii() and headers["Title"].isascii()


def test_send_uses_topic_server_and_token(post, settings):
    settings = text_only(settings)
    s = FakeSession()
    n = NtfyNotifier(settings, session=s, env={"NTFY_TOPIC": "my-topic", "NTFY_SERVER": "https://ntfy.example.test/",
                                                "NTFY_TOKEN": "tk_secret"})
    ok, err = n.send(confirmed_job(post))
    assert ok and err is None
    url, payload, headers = s.calls[0]
    assert url == "https://ntfy.example.test/" and payload["topic"] == "my-topic"
    assert headers["Authorization"] == "Bearer tk_secret"
    assert payload["priority"] == 5 and payload["click"].startswith("https://")


def test_send_failure_is_reported_not_raised(post, settings):
    s = FakeSession(exc=requests.ConnectionError("boom"))
    ok, err = NtfyNotifier(text_only(settings), session=s, env={"NTFY_TOPIC": "t"}).send(confirmed_job(post))
    assert not ok and err == "ConnectionError" and len(s.calls) == 3


def test_not_configured_without_topic(post, settings):
    n = NtfyNotifier(settings, session=FakeSession(), env={})
    assert not n.configured
    assert n.send(confirmed_job(post))[0] is False
