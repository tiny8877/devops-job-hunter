"""Send one test notification to the configured ntfy topic (no job data, nothing private).

    python -m scripts.send_test_notification --name Arjun --dashboard https://<user>.github.io/<repo>/
"""
from __future__ import annotations

import argparse
import os
import sys

import requests


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="there")
    ap.add_argument("--dashboard", default="")
    ap.add_argument("--resend-top-job", metavar="JOBS_DB",
                    help="also re-send the best current match (with its image card) from this jobs_db.json")
    args = ap.parse_args(argv)
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        print("::error::NTFY_TOPIC secret is not set")
        return 1
    server = (os.environ.get("NTFY_SERVER") or "https://ntfy.sh").rstrip("/")
    msg = (f"Hi {args.name}! 👋\n"
           "Your DevOps job alerts are switched on.\n"
           "You'll get a notification here whenever a new job that accepts a CV by email matches your profile.\n")
    if args.dashboard:
        msg += f"\nDashboard: {args.dashboard}"
    payload = {"topic": topic, "title": f"Hi {args.name}, job alerts are ON ✅", "message": msg,
               "tags": ["wave", "briefcase"], "priority": 3}
    if args.dashboard:
        payload["click"] = args.dashboard
        payload["actions"] = [{"action": "view", "label": "Open dashboard", "url": args.dashboard}]
    headers = {}
    if os.environ.get("NTFY_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['NTFY_TOKEN']}"
    r = requests.post(server + "/", json=payload, headers=headers, timeout=20)
    print(f"ntfy response: HTTP {r.status_code}")
    if r.status_code >= 300:
        return 1
    if args.resend_top_job:
        import json
        from pathlib import Path

        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from notifications.ntfy import NtfyNotifier
        from storage.models import Job

        jobs = [Job.from_dict(d) for d in json.loads(Path(args.resend_top_job).read_text())["jobs"].values()]
        jobs = [j for j in jobs if j.is_primary]
        if not jobs:
            print("no current matches to re-send")
            return 0
        top = max(jobs, key=lambda j: j.match.get("score", 0))
        settings = json.loads((Path(__file__).resolve().parent.parent / "config" / "settings.json").read_text())
        ok, err = NtfyNotifier(settings).send(top)
        print(f"re-sent top job {top.id} with image card: {'ok' if ok else err}")
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
