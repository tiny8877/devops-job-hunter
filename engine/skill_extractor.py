"""Taxonomy-driven skill & certification extraction used for both CVs and job posts."""
from __future__ import annotations

import re
from functools import lru_cache

from common.config import load_taxonomy


def _alias_regex(alias: str) -> re.Pattern:
    escaped = re.escape(alias.lower()).replace(r"\ ", r"[\s\-]+")
    return re.compile(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])", re.IGNORECASE)


class SkillExtractor:
    def __init__(self, taxonomy: dict | None = None):
        self.taxonomy = taxonomy or load_taxonomy()
        self._skills = [
            (name, meta.get("category", "other"), [_alias_regex(a) for a in meta.get("aliases", [name])])
            for name, meta in self.taxonomy.get("skills", {}).items()
        ]
        self._certs = [
            (name, [_alias_regex(a) for a in meta.get("aliases", [name])])
            for name, meta in self.taxonomy.get("certifications", {}).items()
        ]
        self.categories = {name: cat for name, cat, _ in self._skills}

    def extract(self, text: str) -> list[str]:
        """Return canonical skill names in order of first appearance."""
        if not text:
            return []
        found: list[tuple[int, str]] = []
        for name, _cat, patterns in self._skills:
            positions = [m.start() for p in patterns for m in [p.search(text)] if m]
            if positions:
                found.append((min(positions), name))
        return [name for _pos, name in sorted(found)]

    def extract_by_category(self, text: str) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for skill in self.extract(text):
            out.setdefault(self.categories.get(skill, "other"), []).append(skill)
        return out

    def extract_certifications(self, text: str) -> list[str]:
        if not text:
            return []
        return [name for name, patterns in self._certs if any(p.search(text) for p in patterns)]

    def category(self, skill: str) -> str:
        return self.categories.get(skill, "other")


@lru_cache(maxsize=1)
def default_extractor() -> SkillExtractor:
    return SkillExtractor()
