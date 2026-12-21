"""Source C: public job sources with documented public APIs.

Every source here is optional and configurable in config/search_queries.json -> sources.
Most of these boards route applications through an ATS, so the email verifier will
reject many of their jobs. That is expected: only explicit email-CV instructions pass.
"""
from __future__ import annotations

import logging
import re
from datetime import timedelta

from common.logging_setup import log
from common.utils import html_to_text, iso, parse_iso, utcnow
from scraper.base import Source, SourceError, is_relevant_title
from storage.models import EvidenceType, RawPosting

logger = logging.getLogger(__name__)
HN_RELEVANT = re.compile(r"\b(devops|sre|site reliability|platform engineer|cloud engineer|infrastructure|kubernetes|"
                         r"terraform|devsecops|aws|azure|gcp)\b", re.I)


class HackerNewsWhoIsHiring(Source):
    """Monthly 'Ask HN: Who is hiring?' threads via the official Algolia HN Search API."""
    name = "hn_whoishiring"
    API = "https://hn.algolia.com/api/v1"

    def _latest_story_ids(self) -> list[str]:
        data = self.client.get_json(f"{self.API}/search_by_date",
                                    params={"tags": "story,author_whoishiring", "hitsPerPage": 6})
        lookback = int(self.config.get("lookback_days", 35))
        cutoff = utcnow() - timedelta(days=lookback)
        ids = []
        for h in data.get("hits", []):
            if "who is hiring" in (h.get("title") or "").lower():
                dt = parse_iso(h.get("created_at_i") or h.get("created_at"))
                if dt and dt >= cutoff:
                    ids.append(str(h.get("objectID") or h.get("story_id")))
        return ids[:2]

    @staticmethod
    def parse_header(first_line: str) -> tuple[str | None, str | None, str | None]:
        parts = [p.strip() for p in re.split(r"\s+\|\s+|\s+-\s+(?=[A-Z])", first_line) if p.strip()]
        company = parts[0] if parts else None
        title = next((p for p in parts[1:] if is_relevant_title(p) or re.search(r"engineer|developer|sre", p, re.I)), None)
        loc = next((p for p in parts[1:] if re.search(r"remote|onsite|on-site|hybrid|india|usa|uk|europe|[A-Z][a-z]+, [A-Z]{2}", p, re.I)
                    and p != title), None)
        return company, title, loc

    def fetch(self):
        story_ids = self._latest_story_ids()
        if not story_ids:
            raise SourceError("no recent 'Who is hiring?' thread found")
        last = parse_iso(self.state.get("last_item_ts"))
        out, newest = [], last
        for sid in story_ids:
            params = {"tags": f"comment,story_{sid}", "hitsPerPage": 1000}
            if last:
                params["numericFilters"] = f"created_at_i>{int(last.timestamp()) - 3600}"
            data = self.client.get_json(f"{self.API}/search_by_date", params=params)
            for h in data.get("hits", []):
                if str(h.get("parent_id")) != sid:
                    continue  # top-level comments only (one job post each)
                text = html_to_text(h.get("comment_text") or "")
                if not HN_RELEVANT.search(text):
                    continue
                first = text.split("\n", 1)[0]
                company, title, loc = self.parse_header(first)
                dt = parse_iso(h.get("created_at_i") or h.get("created_at"))
                if dt and (newest is None or dt > newest):
                    newest = dt
                out.append(RawPosting(
                    source=self.name, source_type=self.source_type,
                    url=f"https://news.ycombinator.com/item?id={h.get('objectID')}", text=text,
                    evidence_type=EvidenceType.API_DESCRIPTION.value, title=title, company=company, location=loc,
                    posted_at=iso(dt) if dt else None, posting_id=f"hn:{h.get('objectID')}",
                ))
        if newest:
            self.state["last_item_ts"] = iso(newest)
        return out[: self.max_items]


class Remotive(Source):
    name = "remotive"
    API = "https://remotive.com/api/remote-jobs"

    def fetch(self):
        seen, out = set(), []
        calls = [{"category": self.config.get("category", "devops")}]
        calls += [{"search": t} for t in self.config.get("search_terms", [])]
        for params in calls:
            data = self.client.get_json(self.API, params=params)
            for j in data.get("jobs", []):
                if j.get("id") in seen or not is_relevant_title(j.get("title")):
                    continue
                seen.add(j.get("id"))
                out.append(RawPosting(
                    source=self.name, source_type=self.source_type, url=j.get("url"),
                    text=f"{j.get('title')}\n{html_to_text(j.get('description'))}",
                    title=j.get("title"), company=j.get("company_name"),
                    location=j.get("candidate_required_location") or "Remote", remote=True,
                    posted_at=iso(parse_iso(j.get("publication_date"))), posting_id=f"remotive:{j.get('id')}",
                    apply_url=j.get("url"), tags=j.get("tags") or [],
                ))
        return out[: self.max_items]


class Arbeitnow(Source):
    name = "arbeitnow"
    API = "https://www.arbeitnow.com/api/job-board-api"

    def fetch(self):
        out = []
        for page in range(1, int(self.config.get("pages", 3)) + 1):
            data = self.client.get_json(self.API, params={"page": page})
            for j in data.get("data", []):
                if not is_relevant_title(j.get("title")):
                    continue
                out.append(RawPosting(
                    source=self.name, source_type=self.source_type, url=j.get("url"),
                    text=f"{j.get('title')}\n{html_to_text(j.get('description'))}",
                    title=j.get("title"), company=j.get("company_name"), location=j.get("location"),
                    remote=bool(j.get("remote")), posted_at=iso(parse_iso(j.get("created_at"))),
                    posting_id=f"arbeitnow:{j.get('slug')}", apply_url=j.get("url"), tags=j.get("tags") or [],
                ))
            if not (data.get("links") or {}).get("next"):
                break
        return out[: self.max_items]


class RemoteOK(Source):
    name = "remoteok"
    API = "https://remoteok.com/api"

    def fetch(self):
        data = self.client.get_json(self.API)
        out = []
        for j in data if isinstance(data, list) else []:
            if not isinstance(j, dict) or "position" not in j:
                continue  # first element is the legal/attribution notice
            if not is_relevant_title(j.get("position")):
                continue
            out.append(RawPosting(
                source=self.name, source_type=self.source_type, url=j.get("url"),
                text=f"{j.get('position')}\n{html_to_text(j.get('description'))}",
                title=j.get("position"), company=j.get("company"), location=j.get("location") or "Remote",
                remote=True, posted_at=iso(parse_iso(j.get("date") or j.get("epoch"))),
                posting_id=f"remoteok:{j.get('id')}", apply_url=j.get("apply_url"), tags=j.get("tags") or [],
            ))
        return out[: self.max_items]


class Jobicy(Source):
    name = "jobicy"
    API = "https://jobicy.com/api/v2/remote-jobs"

    def fetch(self):
        seen, out = set(), []
        for tag in self.config.get("tags", ["devops"]):
            data = self.client.get_json(self.API, params={"count": 50, "tag": tag})
            for j in data.get("jobs", []):
                if j.get("id") in seen or not is_relevant_title(j.get("jobTitle")):
                    continue
                seen.add(j.get("id"))
                out.append(RawPosting(
                    source=self.name, source_type=self.source_type, url=j.get("url"),
                    text=f"{j.get('jobTitle')}\n{html_to_text(j.get('jobDescription') or j.get('jobExcerpt'))}",
                    title=j.get("jobTitle"), company=j.get("companyName"), location=j.get("jobGeo") or "Remote",
                    remote=True, posted_at=iso(parse_iso(j.get("pubDate"))), posting_id=f"jobicy:{j.get('id')}",
                    apply_url=j.get("url"),
                ))
        return out[: self.max_items]


class Himalayas(Source):
    name = "himalayas"
    API = "https://himalayas.app/jobs/api/search"

    def fetch(self):
        out, seen = [], set()
        for term in self.config.get("search_terms", ["devops"]):
            for page in range(1, int(self.config.get("pages", 2)) + 1):
                data = self.client.get_json(self.API, params={"q": term, "page": page})
                jobs = data.get("jobs", [])
                for j in jobs:
                    if j.get("guid") in seen or not is_relevant_title(j.get("title")):
                        continue
                    seen.add(j.get("guid"))
                    restr = j.get("locationRestrictions") or []
                    loc = ", ".join(r if isinstance(r, str) else r.get("name", "") for r in restr) or "Remote"
                    out.append(RawPosting(
                        source=self.name, source_type=self.source_type,
                        url=j.get("applicationLink") or j.get("guid"),
                        text=f"{j.get('title')}\n{html_to_text(j.get('description') or j.get('excerpt'))}",
                        title=j.get("title"), company=j.get("companyName"), location=loc, remote=True,
                        posted_at=iso(parse_iso(j.get("pubDate"))), posting_id=f"himalayas:{j.get('guid')}",
                        apply_url=j.get("applicationLink"),
                    ))
                if len(jobs) < 20:
                    break
        return out[: self.max_items]


PUBLIC_SOURCES = {cls.name: cls for cls in (HackerNewsWhoIsHiring, Remotive, Arbeitnow, RemoteOK, Jobicy, Himalayas)}
