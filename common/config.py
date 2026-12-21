"""Configuration loading (JSON files under ./config)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"


def load_json(path: str | Path, default: Any = None) -> Any:
    p = Path(path)
    if not p.exists():
        if default is not None:
            return default
        raise FileNotFoundError(p)
    with p.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def load_settings(path: str | Path | None = None) -> dict:
    return load_json(path or CONFIG_DIR / "settings.json")


def load_search_config(path: str | Path | None = None) -> dict:
    return load_json(path or CONFIG_DIR / "search_queries.json")


def load_taxonomy(path: str | Path | None = None) -> dict:
    return load_json(path or CONFIG_DIR / "skills_taxonomy.json")


def write_json_atomic(path: str | Path, data: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False, sort_keys=False, default=str)
        fh.write("\n")
    tmp.replace(p)
