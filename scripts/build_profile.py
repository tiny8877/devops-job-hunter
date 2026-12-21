"""Phase 1: analyse the CV and generate candidate profiles + search configuration.

Usage:
    python -m scripts.build_profile --cv private/candidate_cv.pdf

Writes:
    private/candidate_profile.full.json   (PRIVATE: contains name/contact; git-ignored)
    config/candidate_profile.json         (PUBLIC-SAFE: sanitised)
    config/search_queries.json            (generated from the profile; keeps your manual
                                           edits to sources/phrases if the file exists)
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from common.config import CONFIG_DIR, load_json, write_json_atomic  # noqa: E402
from engine.cv_parser import parse_cv_file  # noqa: E402
from engine.profile_builder import build_profile, public_profile  # noqa: E402
from engine.search_config import generate_search_config  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cv", default=os.environ.get("CANDIDATE_CV_PATH", "private/candidate_cv.pdf"))
    ap.add_argument("--private-out", default=str(ROOT / "private" / "candidate_profile.full.json"))
    ap.add_argument("--public-out", default=str(CONFIG_DIR / "candidate_profile.json"))
    ap.add_argument("--search-out", default=str(CONFIG_DIR / "search_queries.json"))
    ap.add_argument("--no-search-config", action="store_true")
    args = ap.parse_args(argv)

    cv_path = Path(args.cv)
    if not cv_path.exists():
        print(f"CV not found: {cv_path}", file=sys.stderr)
        return 2
    cv = parse_cv_file(cv_path)
    profile = build_profile(cv)
    write_json_atomic(args.private_out, profile)
    pub = public_profile(profile)
    write_json_atomic(args.public_out, pub)
    print(f"private profile -> {args.private_out}")
    print(f"public profile  -> {args.public_out}")
    if not args.no_search_config:
        existing = load_json(args.search_out, default={}) if Path(args.search_out).exists() else {}
        write_json_atomic(args.search_out, generate_search_config(pub, existing))
        print(f"search config   -> {args.search_out}")
    print(f"experience: {profile['experience']['total_years']} years ({profile['experience']['seniority_level']}),"
          f" {len(profile['skills']['all'])} skills, certs: {', '.join(profile['certifications'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
