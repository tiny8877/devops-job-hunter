"""Run one discovery scan.

    python -m scripts.run_scan                       # local run, data in ./data, site JSON in ./dashboard/data
    python -m scripts.run_scan --force               # ignore per-source min_interval_minutes
    python -m scripts.run_scan --sources remotive hn_whoishiring --no-notify

Exit code is 0 unless configuration is broken, so one flaky source never fails the workflow.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from common.config import load_search_config, load_settings  # noqa: E402
from common.logging_setup import setup_logging  # noqa: E402
from engine.pipeline import ScanPipeline, load_profile  # noqa: E402


def write_step_summary(summary: dict) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    lines = ["## Job hunter scan", "", f"Postings read: **{summary['postings']}**  ",
             f"New: **{summary['jobs']['new']}**, updated: {summary['jobs']['updated']}, "
             f"unchanged: {summary['jobs']['unchanged']}  ",
             f"Jobs in main results: **{summary['primary_jobs']}**  ",
             f"Notifications sent: {summary['notifications'].get('sent', 0)}, failed: {summary['notifications'].get('failed', 0)}",
             "", "| Source | Status | Postings | Note |", "|---|---|---|---|"]
    for name, r in summary["sources"].items():
        lines.append(f"| {name} | {r.get('status')} | {r.get('postings', '')} | {(r.get('error') or '')[:120]} |")
    lines += ["", "| Classification | Count (this run) |", "|---|---|"]
    for k, v in sorted(summary["jobs"]["classifications"].items()):
        lines.append(f"| {k} | {v} |")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir", default=os.environ.get("JOBHUNTER_DATA_DIR", str(ROOT / "data")))
    ap.add_argument("--site-data-dir", default=os.environ.get("JOBHUNTER_SITE_DATA_DIR", str(ROOT / "dashboard" / "data")))
    ap.add_argument("--cv", default=os.environ.get("CANDIDATE_CV_PATH"))
    ap.add_argument("--sources", nargs="*", help="only run these sources")
    ap.add_argument("--force", action="store_true", help="ignore min_interval_minutes")
    ap.add_argument("--no-notify", action="store_true")
    ap.add_argument("--all-queries", action="store_true", help="run every LinkedIn query this time (uses more search API quota)")
    args = ap.parse_args(argv)

    setup_logging()
    try:
        settings = load_settings()
        search_config = load_search_config()
        profile, _private = load_profile(args.cv)
        if args.all_queries:
            for src, key in (("linkedin_posts", "linkedin_queries"), ("linkedin_freelance", "linkedin_freelance_queries")):
                li = search_config.get("sources", {}).get(src, {})
                li["queries_per_run"] = len(search_config.get(key, []))
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"level": "CRITICAL", "msg": f"configuration error: {exc}"}))
        return 2

    pipeline = ScanPipeline(settings=settings, search_config=search_config, profile=profile,
                            data_dir=args.data_dir, site_data_dir=args.site_data_dir,
                            only_sources=args.sources, force=args.force, notify=not args.no_notify)
    summary = pipeline.run()
    write_step_summary(summary)
    print(json.dumps({"level": "INFO", "msg": "summary", "summary": summary}, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
