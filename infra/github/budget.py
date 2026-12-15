"""Daily cap on model requests for the nightly workflow (free tiers count requests per UTC day).

  python -m infra.github.budget --store store --daily 20 --jobs 2

reads store/metrics.jsonl (every stored run records how many model requests it made, `LlmCalls`),
subtracts what today's runs already used from the daily cap, splits the rest evenly across the
evaluation jobs about to start, and prints `used=`, `remaining=` and `per_job=` lines in GitHub's
step-output format. A run that was cancelled before its results were stored is not counted.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from infra.github.store import read_metrics


def used_on(rows: list[dict], day: date) -> int:
    return sum(int(r.get("LlmCalls") or 0) for r in rows if r.get("dt") == day.isoformat())


def per_job(daily: int, used: int, jobs: int) -> int:
    return max(daily - used, 0) // max(jobs, 1)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--store", default="store")
    ap.add_argument("--daily", type=int, required=True, help="model requests allowed per UTC day")
    ap.add_argument("--jobs", type=int, default=1, help="evaluation jobs sharing what is left")
    args = ap.parse_args(argv)
    used = used_on(read_metrics(Path(args.store)), datetime.now(timezone.utc).date())
    print(f"used={used}")
    print(f"remaining={max(args.daily - used, 0)}")
    print(f"per_job={per_job(args.daily, used, args.jobs)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
