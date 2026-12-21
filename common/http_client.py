"""HTTP client with timeouts, retries, per-host politeness delay and robots.txt checks.

This client never tries to bypass authentication, CAPTCHAs or rate limits:
* robots.txt is honoured for every page fetch (API endpoints documented for public use
  can be whitelisted via `respect_robots=False` at call sites that use official APIs).
* HTTP 401/403/429/999 are treated as "access denied" and the source backs off.
"""
from __future__ import annotations

import logging
import time
import urllib.robotparser
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from common.logging_setup import log, redact

logger = logging.getLogger(__name__)


class AccessDenied(Exception):
    """Raised when a site refuses automated access (robots.txt, 401/403/429/999)."""


class HttpClient:
    def __init__(self, settings: dict | None = None, session: requests.Session | None = None):
        cfg = (settings or {}).get("http", {})
        self.timeout = cfg.get("timeout_seconds", 20)
        self.user_agent = cfg.get(
            "user_agent",
            "DevOpsJobHunterBot/1.0 (+https://github.com/; personal job-search bot; respects robots.txt)",
        )
        self.min_delay = cfg.get("per_host_delay_seconds", 1.5)
        self._last_hit: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        if session is None:
            session = requests.Session()
            retry = Retry(
                total=cfg.get("retries", 3),
                backoff_factor=cfg.get("backoff_factor", 1.5),
                status_forcelist=(500, 502, 503, 504),
                allowed_methods=("GET", "POST"),
                respect_retry_after_header=True,
                raise_on_status=False,
            )
            adapter = HTTPAdapter(max_retries=retry)
            session.mount("https://", adapter)
            session.mount("http://", adapter)
        self.session = session
        self.session.headers.setdefault("User-Agent", self.user_agent)

    # ---------------------------------------------------------------- robots
    def allowed_by_robots(self, url: str) -> bool:
        parts = urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
        if base not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                resp = self.session.get(base + "/robots.txt", timeout=self.timeout,
                                        headers={"User-Agent": self.user_agent})
                if resp.status_code >= 400 and resp.status_code not in (401, 403):
                    rp = None  # no robots.txt => allowed
                elif resp.status_code in (401, 403):
                    rp.parse(["User-agent: *", "Disallow: /"])
                else:
                    rp.parse(resp.text.splitlines())
            except requests.RequestException:
                rp = None
            self._robots[base] = rp
        rp = self._robots[base]
        return True if rp is None else rp.can_fetch(self.user_agent, url)

    # ------------------------------------------------------------- requests
    def _polite_wait(self, url: str) -> None:
        host = urlsplit(url).netloc
        last = self._last_hit.get(host)
        if last is not None:
            wait = self.min_delay - (time.monotonic() - last)
            if wait > 0:
                time.sleep(wait)
        self._last_hit[host] = time.monotonic()

    def request(self, method: str, url: str, *, respect_robots: bool = True, **kwargs) -> requests.Response:
        if respect_robots and not self.allowed_by_robots(url):
            raise AccessDenied(f"robots.txt disallows {url}")
        self._polite_wait(url)
        kwargs.setdefault("timeout", self.timeout)
        started = time.monotonic()
        resp = self.session.request(method, url, **kwargs)
        log(logger, logging.DEBUG, "http", method=method, url=redact(url), status=resp.status_code,
            ms=int((time.monotonic() - started) * 1000))
        if resp.status_code in (401, 403, 429, 999):
            raise AccessDenied(f"HTTP {resp.status_code} from {urlsplit(url).netloc}")
        if resp.status_code >= 400:
            body = redact((resp.text or "")[:200].replace("\n", " "))
            raise requests.HTTPError(f"HTTP {resp.status_code} from {urlsplit(url).netloc}: {body}", response=resp)
        return resp

    def get_json(self, url: str, *, respect_robots: bool = False, **kwargs):
        return self.request("GET", url, respect_robots=respect_robots, **kwargs).json()

    def get_text(self, url: str, *, respect_robots: bool = True, **kwargs) -> str:
        return self.request("GET", url, respect_robots=respect_robots, **kwargs).text
