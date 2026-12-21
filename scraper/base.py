"""Base class + helpers shared by all discovery sources."""
from __future__ import annotations

import logging
import re

from common.http_client import HttpClient
from storage.models import RawPosting

logger = logging.getLogger(__name__)

RELEVANT_TITLE_RE = re.compile(
    r"\b(devops|dev ops|devsecops|sre|site reliability|cloud|platform|infrastructure|infra|kubernetes|k8s|"
    r"build (?:and|&) release|release engineer|systems engineer|linux|azure|aws|gcp|terraform|automation engineer|"
    r"reliability|ci/cd|mlops)\b",
    re.I,
)


def is_relevant_title(title: str | None) -> bool:
    return bool(title and RELEVANT_TITLE_RE.search(title))


class SourceError(Exception):
    pass


class Source:
    name = "base"
    source_type = "public_board"

    def __init__(self, config: dict, client: HttpClient, state: dict, search_config: dict, settings: dict):
        self.config = config or {}
        self.client = client
        self.state = state
        self.search_config = search_config
        self.settings = settings
        self.max_items = settings.get("run", {}).get("max_postings_per_source", 300)

    def fetch(self) -> list[RawPosting]:  # pragma: no cover - interface
        raise NotImplementedError
