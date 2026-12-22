"""Source A: public LinkedIn posts, discovered through a search API.

What this does
  * runs rotating queries like  site:linkedin.com/posts "Azure DevOps Engineer" ("send your cv" OR ...)
  * keeps only public post URLs (/posts/, /feed/update/), never search-result or job-apply URLs
  * uses the text the search engine indexed for that public post as evidence
  * would fetch the original post only if robots.txt allows it (LinkedIn's currently does not,
    so in practice the indexed text is used, and evidence is labelled `search_snippet`)

What this never does: log in, use cookies, solve CAPTCHAs, or scrape LinkedIn pages.
"""
from __future__ import annotations

import logging
import re

from common.http_client import AccessDenied
from common.logging_setup import log
from common.utils import canonical_url, html_to_text, parse_iso, iso
from scraper.base import Source, SourceError
from scraper.search_providers import get_providers
from storage.models import EvidenceType, RawPosting

logger = logging.getLogger(__name__)
POST_URL_RE = re.compile(r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/(?:posts/[^?#\s]+|feed/update/urn:li:(?:activity|share|ugcPost):\d+)", re.I)
JOB_URL_RE = re.compile(r"linkedin\.com/jobs/", re.I)
OG_DESC_RE = re.compile(r'<meta[^>]+(?:property|name)="(?:og:description|description)"[^>]+content="([^"]+)"', re.I)


class LinkedInPostsSource(Source):
    name = "linkedin_posts"
    source_type = "linkedin_post"

    def __init__(self, *a, env=None, **kw):
        super().__init__(*a, **kw)
        self.env = env

    queries_key = "linkedin_queries"

    def _queries_for_run(self) -> list[str]:
        queries = self.search_config.get(self.queries_key, [])
        if not queries:
            return []
        n = int(self.config.get("queries_per_run", 3))
        cursor = int(self.state.get("query_cursor", 0)) % len(queries)
        picked = [queries[(cursor + i) % len(queries)] for i in range(min(n, len(queries)))]
        self.state["query_cursor"] = (cursor + len(picked)) % len(queries)
        return picked

    def _try_fetch_original(self, url: str) -> str | None:
        if not self.config.get("fetch_original_when_allowed", True):
            return None
        try:
            if not self.client.allowed_by_robots(url):
                return None
            html = self.client.get_text(url)
        except (AccessDenied, Exception) as exc:  # noqa: BLE001 - any failure falls back to indexed text
            log(logger, logging.DEBUG, "original post not fetched", url=url, reason=str(exc))
            return None
        m = OG_DESC_RE.search(html)
        return html_to_text(m.group(1)) if m else None

    def fetch(self) -> list[RawPosting]:
        providers = get_providers(self.config.get("provider_order", ["serper", "brave", "serpapi"]), self.client, self.env)
        if not providers:
            raise SourceError("no search API key configured (set BRAVE_API_KEY, SERPER_API_KEY or SERPAPI_API_KEY)")
        out: dict[str, RawPosting] = {}
        robots_blocked = 0
        errors = []
        for q in self._queries_for_run():
            results, provider = [], None
            for provider in providers:  # fall back to the next provider when one returns nothing or fails
                try:
                    results = provider.search(q, count=int(self.config.get("results_per_query", 20)),
                                              freshness_days=int(self.config.get("freshness_days", 0)))
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{provider.name}: {type(exc).__name__}: {str(exc)[:120]}")
                    log(logger, logging.WARNING, "search provider failed", provider=provider.name, error=str(exc)[:200])
                    continue
                log(logger, logging.INFO, "linkedin search", provider=provider.name, query=q, results=len(results),
                    post_urls=sum(1 for r in results if POST_URL_RE.search(r.url or "")))
                if results:
                    break
            for r in results:
                if JOB_URL_RE.search(r.url) and not self.config.get("include_job_pages", False):
                    continue
                m = POST_URL_RE.search(r.url or "")
                if not m:
                    continue
                url = canonical_url(m.group(0))
                if url in out:
                    continue
                text = f"{r.title}\n{r.snippet}".strip()
                evidence = EvidenceType.SEARCH_SNIPPET.value
                original = self._try_fetch_original(url)
                if original and len(original) > len(r.snippet):
                    text, evidence = f"{r.title}\n{original}", EvidenceType.FULL_PAGE.value
                else:
                    robots_blocked += 1
                dt = parse_iso(r.date)
                out[url] = RawPosting(
                    source=self.name, source_type=self.source_type, url=url, text=text,
                    evidence_type=evidence, posted_at=iso(dt) if dt else None,
                    extra={"search_provider": provider.name, "query": q, "result_title": r.title},
                )
                if len(out) >= self.max_items:
                    break
        if errors and not out and len(errors) >= len(providers):
            raise SourceError("search providers failed: " + "; ".join(errors[:3]))
        self.state["last_note"] = (f"{robots_blocked} post(s) used search-indexed text because the original page "
                                   f"is not fetchable under LinkedIn's robots.txt") if robots_blocked else ""
        return list(out.values())


class LinkedInFreelanceSource(LinkedInPostsSource):
    """Same discovery path, with freelance / part-time / project queries."""
    name = "linkedin_freelance"
    queries_key = "linkedin_freelance_queries"
