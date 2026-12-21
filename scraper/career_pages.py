"""Source B: company career pages.

Supported page types (configure in search_queries.json -> sources.career_pages.companies):
  greenhouse  {"company": "Acme", "type": "greenhouse", "board": "acme"}
  lever       {"company": "Acme", "type": "lever", "board": "acme"}
  ashby       {"company": "Acme", "type": "ashby", "board": "acme"}
  html        {"company": "Acme", "type": "html", "url": "https://acme.com/careers"}

ATS APIs here are the vendors' documented public job-board endpoints. HTML pages are only
fetched when robots.txt allows; jobs are read from schema.org JobPosting JSON-LD, and if a
page has none, its own text is treated as one posting (common for small companies that
write "send your CV to careers@...").
"""
from __future__ import annotations

import json
import logging
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from common.http_client import AccessDenied
from common.logging_setup import log
from common.utils import html_to_text, iso, parse_iso
from scraper.base import Source, is_relevant_title
from storage.models import EvidenceType, RawPosting

logger = logging.getLogger(__name__)
JOB_LINK_RE = re.compile(r"(job|career|opening|position|vacanc|requisition)", re.I)


def _jsonld_jobs(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or tag.get_text() or "{}")
        except (json.JSONDecodeError, TypeError):
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        for it in items:
            if isinstance(it, dict) and "JobPosting" in str(it.get("@type")):
                out.append(it)
    return out


def _jsonld_location(it: dict) -> str | None:
    loc = it.get("jobLocation")
    locs = loc if isinstance(loc, list) else [loc] if loc else []
    names = []
    for l in locs:
        addr = (l or {}).get("address", {}) if isinstance(l, dict) else {}
        if isinstance(addr, dict):
            names.append(", ".join(x for x in (addr.get("addressLocality"), addr.get("addressCountry")
                                                if isinstance(addr.get("addressCountry"), str) else None) if x))
    if it.get("jobLocationType") == "TELECOMMUTE":
        names.append("Remote")
    return "; ".join(n for n in names if n) or None


class CareerPagesSource(Source):
    name = "career_pages"
    source_type = "career_page"

    def fetch(self):
        out: list[RawPosting] = []
        for entry in self.config.get("companies", []):
            kind = entry.get("type", "html")
            try:
                handler = getattr(self, f"_fetch_{kind}")
                items = handler(entry)
                out.extend(items)
                log(logger, logging.INFO, "career page scanned", company=entry.get("company"), type=kind, jobs=len(items))
            except AccessDenied as exc:
                log(logger, logging.WARNING, "career page access denied", company=entry.get("company"), reason=str(exc))
            except Exception as exc:  # noqa: BLE001 - one bad company must not stop the rest
                log(logger, logging.WARNING, "career page failed", company=entry.get("company"), error=repr(exc)[:200])
        return out[: self.max_items]

    def _fetch_greenhouse(self, e):
        board = e["board"]
        data = self.client.get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs", params={"content": "true"})
        out = []
        for j in data.get("jobs", []):
            if not is_relevant_title(j.get("title")):
                continue
            out.append(RawPosting(
                source=f"{self.name}:greenhouse", source_type=self.source_type, url=j.get("absolute_url"),
                text=f"{j.get('title')}\n{html_to_text(j.get('content'))}", title=j.get("title"),
                company=e.get("company"), location=(j.get("location") or {}).get("name"),
                posted_at=iso(parse_iso(j.get("updated_at"))), posting_id=f"greenhouse:{board}:{j.get('id')}",
                apply_url=j.get("absolute_url"), career_url=f"https://boards.greenhouse.io/{board}",
            ))
        return out

    def _fetch_lever(self, e):
        board = e["board"]
        data = self.client.get_json(f"https://api.lever.co/v0/postings/{board}", params={"mode": "json"})
        out = []
        for j in data if isinstance(data, list) else []:
            if not is_relevant_title(j.get("text")):
                continue
            lists = "\n".join(f"{l.get('text')}\n{html_to_text(l.get('content'))}" for l in j.get("lists", []))
            text = f"{j.get('text')}\n{j.get('descriptionPlain') or ''}\n{lists}\n{j.get('additionalPlain') or ''}"
            cats = j.get("categories") or {}
            out.append(RawPosting(
                source=f"{self.name}:lever", source_type=self.source_type, url=j.get("hostedUrl"), text=text,
                title=j.get("text"), company=e.get("company"), location=cats.get("location"),
                remote=(j.get("workplaceType") == "remote") or None,
                posted_at=iso(parse_iso(j.get("createdAt"))), posting_id=f"lever:{board}:{j.get('id')}",
                apply_url=j.get("applyUrl"), career_url=f"https://jobs.lever.co/{board}",
            ))
        return out

    def _fetch_ashby(self, e):
        board = e["board"]
        data = self.client.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{board}")
        out = []
        for j in data.get("jobs", []):
            if not is_relevant_title(j.get("title")):
                continue
            out.append(RawPosting(
                source=f"{self.name}:ashby", source_type=self.source_type, url=j.get("jobUrl"),
                text=f"{j.get('title')}\n{j.get('descriptionPlain') or html_to_text(j.get('descriptionHtml'))}",
                title=j.get("title"), company=e.get("company"), location=j.get("location"),
                remote=bool(j.get("isRemote")) or None, posted_at=iso(parse_iso(j.get("publishedAt"))),
                posting_id=f"ashby:{board}:{j.get('id')}", apply_url=j.get("applyUrl"),
                career_url=f"https://jobs.ashbyhq.com/{board}",
            ))
        return out

    def _fetch_html(self, e):
        url = e["url"]
        html = self.client.get_text(url)  # robots.txt enforced by the client
        jobs = self._from_jsonld(html, url, e)
        if jobs:
            return jobs
        # follow job-looking links on the same host (bounded)
        soup = BeautifulSoup(html, "html.parser")
        host = urlsplit(url).netloc
        links = []
        for a in soup.find_all("a", href=True):
            href = urljoin(url, a["href"])
            if urlsplit(href).netloc == host and href != url and (JOB_LINK_RE.search(href) or is_relevant_title(a.get_text()))\
                    and is_relevant_title(a.get_text() + " " + href):
                if href not in links:
                    links.append(href)
        out = []
        for link in links[: int(self.config.get("max_links_per_page", 15))]:
            try:
                page = self.client.get_text(link)
            except AccessDenied:
                continue
            found = self._from_jsonld(page, link, e)
            if found:
                out.extend(found)
            else:
                text = html_to_text(page)
                title = BeautifulSoup(page, "html.parser").title
                out.append(RawPosting(
                    source=f"{self.name}:html", source_type=self.source_type, url=link, text=text,
                    evidence_type=EvidenceType.FULL_PAGE.value, company=e.get("company"),
                    title=(title.get_text().strip()[:120] if title else None), career_url=url,
                ))
        if not out and is_relevant_title(html_to_text(html)[:3000]):
            out.append(RawPosting(source=f"{self.name}:html", source_type=self.source_type, url=url,
                                  text=html_to_text(html), evidence_type=EvidenceType.FULL_PAGE.value,
                                  company=e.get("company"), career_url=url))
        return out

    def _from_jsonld(self, html: str, page_url: str, e: dict) -> list[RawPosting]:
        out = []
        for it in _jsonld_jobs(html):
            title = it.get("title")
            if not is_relevant_title(title):
                continue
            org = it.get("hiringOrganization") or {}
            out.append(RawPosting(
                source=f"{self.name}:html", source_type=self.source_type, url=it.get("url") or page_url,
                text=f"{title}\n{html_to_text(it.get('description'))}", evidence_type=EvidenceType.FULL_PAGE.value,
                title=title, company=(org.get("name") if isinstance(org, dict) else None) or e.get("company"),
                location=_jsonld_location(it), remote=(it.get("jobLocationType") == "TELECOMMUTE") or None,
                posted_at=iso(parse_iso(it.get("datePosted"))),
                posting_id=str((it.get("identifier") or {}).get("value")) if isinstance(it.get("identifier"), dict) else None,
                career_url=e.get("url"),
                extra={"valid_through": it.get("validThrough")},
            ))
        return out
