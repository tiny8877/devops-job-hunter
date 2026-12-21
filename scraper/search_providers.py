"""Search API providers used to discover PUBLIC LinkedIn posts.

LinkedIn search requires login and its robots.txt disallows crawlers, so we never query
or crawl LinkedIn directly. Instead we use licensed web-search APIs that index public
posts. Provide at least one API key as a GitHub secret:
  BRAVE_API_KEY    https://api-dashboard.search.brave.com/
  SERPER_API_KEY   https://serper.dev/
  SERPAPI_API_KEY  https://serpapi.com/
(Google's Custom Search JSON API is not supported: Google is shutting it down on 1 Jan 2027.)
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

from common.http_client import HttpClient
from common.utils import html_to_text


@dataclass
class SearchResult:
    url: str
    title: str
    snippet: str
    date: str | None = None


class SearchProvider:
    name = "base"
    env_key = ""

    def __init__(self, client: HttpClient, env=None):
        self.client = client
        self.key = (env if env is not None else os.environ).get(self.env_key, "")

    @property
    def available(self) -> bool:
        return bool(self.key)

    def search(self, query: str, count: int = 20, freshness_days: int = 7) -> list[SearchResult]:
        raise NotImplementedError


class BraveSearch(SearchProvider):
    name = "brave"
    env_key = "BRAVE_API_KEY"
    endpoint = "https://api.search.brave.com/res/v1/web/search"

    def search(self, query, count=20, freshness_days=7):
        # Brave handles long OR lists poorly: keep only the first quoted phrase of an OR group
        query = re.sub(r"\(([^()]*?)\s+OR\s+[^()]*\)", lambda m: m.group(1), query)
        fresh = "pd" if freshness_days <= 1 else "pw" if freshness_days <= 7 else "pm" if freshness_days <= 31 else "py"
        data = self.client.get_json(
            self.endpoint,
            params={"q": query, "count": min(count, 20), "extra_snippets": "true", "result_filter": "web",
                    "safesearch": "off", **({"freshness": fresh} if freshness_days else {})},
            headers={"X-Subscription-Token": self.key, "Accept": "application/json"},
        )
        out = []
        for r in (data.get("web") or {}).get("results", []):
            snippet = " … ".join([html_to_text(r.get("description", ""))] +
                                 [html_to_text(x) for x in r.get("extra_snippets", []) or []])
            out.append(SearchResult(r.get("url", ""), html_to_text(r.get("title", "")), snippet,
                                    r.get("page_age") or r.get("age")))
        return out


class SerperSearch(SearchProvider):
    name = "serper"
    env_key = "SERPER_API_KEY"
    endpoint = "https://google.serper.dev/search"

    def search(self, query, count=20, freshness_days=7):
        # Serper free accounts reject the site: operator; use a plain keyword instead (URLs are filtered in code)
        # (also no quotes / OR groups: the free plan rejects operator-style queries)
        query = re.sub(r"\bsite:(?:www\.)?linkedin\.com\S*", "linkedin", query)
        query = re.sub(r"\s+OR\s+", " ", query)
        query = re.sub(r"[\"()]", "", query)
        query = re.sub(r"\s+", " ", query).strip()
        tbs = "qdr:d" if freshness_days <= 1 else "qdr:w" if freshness_days <= 7 else "qdr:m"
        resp = self.client.request("POST", self.endpoint, respect_robots=False,
                                   json={"q": query, "num": 10 if count <= 10 else 20,
                                         **({"tbs": tbs} if freshness_days else {})},
                                   headers={"X-API-KEY": self.key, "Content-Type": "application/json"})
        data = resp.json()
        return [SearchResult(r.get("link", ""), r.get("title", ""), r.get("snippet", ""), r.get("date"))
                for r in data.get("organic", [])]


class SerpApiSearch(SearchProvider):
    name = "serpapi"
    env_key = "SERPAPI_API_KEY"
    endpoint = "https://serpapi.com/search.json"

    def search(self, query, count=20, freshness_days=7):
        tbs = "qdr:d" if freshness_days <= 1 else "qdr:w" if freshness_days <= 7 else "qdr:m"
        params = {"engine": "google", "q": query, "num": min(count, 100), "api_key": self.key}
        if freshness_days:
            params["tbs"] = tbs
        data = self.client.get_json(self.endpoint, params=params)
        return [SearchResult(r.get("link", ""), r.get("title", ""), r.get("snippet", ""), r.get("date"))
                for r in data.get("organic_results", [])]


PROVIDERS = {"brave": BraveSearch, "serper": SerperSearch, "serpapi": SerpApiSearch}


def get_providers(order: list[str], client: HttpClient, env=None) -> list[SearchProvider]:
    out = []
    for name in order:
        cls = PROVIDERS.get(name)
        if cls:
            p = cls(client, env)
            if p.available:
                out.append(p)
    return out


def get_provider(order: list[str], client: HttpClient, env=None) -> SearchProvider | None:
    providers = get_providers(order, client, env)
    return providers[0] if providers else None
