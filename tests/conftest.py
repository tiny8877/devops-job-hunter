import json
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def settings():
    return json.loads((ROOT / "config" / "settings.json").read_text())


@pytest.fixture(scope="session")
def sample_cv_text():
    return (FIX / "sample_cv.txt").read_text()


@pytest.fixture(scope="session")
def sample_profile(sample_cv_text):
    from engine.cv_parser import parse_cv_text
    from engine.profile_builder import build_profile

    return build_profile(parse_cv_text(sample_cv_text, today=date(2026, 12, 21)))


@pytest.fixture
def post():
    def _read(name):
        return (FIX / "posts" / f"{name}.txt").read_text()
    return _read


@pytest.fixture(scope="session")
def payloads():
    return json.loads((FIX / "api_payloads.json").read_text())


class FakeResponse:
    def __init__(self, data=None, status=200, text=None):
        self._data, self.status_code = data, status
        self.text = text if text is not None else json.dumps(data)

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeClient:
    """Stands in for HttpClient: routes URLs (by substring) to canned payloads."""
    def __init__(self, routes, robots_allow=False):
        self.routes, self.robots_allow, self.calls = routes, robots_allow, []

    def _match(self, url, params):
        self.calls.append((url, params))
        for key, val in self.routes.items():
            if key in url + "?" + json.dumps(params or {}, sort_keys=True):
                return val(url, params) if callable(val) else val
        raise RuntimeError(f"no route for {url}")

    def get_json(self, url, params=None, **kw):
        return self._match(url, params)

    def get_text(self, url, **kw):
        return self._match(url, None)

    def request(self, method, url, respect_robots=True, json=None, params=None, **kw):
        return FakeResponse(self._match(url, params or json))

    def allowed_by_robots(self, url):
        return self.robots_allow


@pytest.fixture
def fake_client():
    return FakeClient
