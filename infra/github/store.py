"""Free results store: a git branch instead of S3 + CloudWatch.

The nightly workflow checks out the `results-data` branch into a folder and runs

  python -m infra.github.store add results/nightly_*.jsonl --store store --suite nightly

which copies each results file to the same Hive-style layout the S3 publisher uses,

  store/runs/dt=2026-12-12/agent=browser-use/model=gemini-2.5-flash/<run_id>.jsonl

and appends one line of headline metrics per file to store/metrics.jsonl (the CloudWatch replacement:
alerts.py and dashboard.py read it). Adding the same run twice is a no-op, so re-runs are safe.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from evals.metrics import load
from infra.aws.publish import GRADED_ONLY, metric_data, s3_key

RUNS = "runs"
METRICS = "metrics.jsonl"


def run_day(records: list[dict]) -> datetime:
    """The day a run happened (from its first record), so backfilled files land on the right date."""
    ts = records[0].get("ts")
    try:
        return datetime.fromisoformat(ts) if ts else datetime.now(timezone.utc)
    except ValueError:
        return datetime.now(timezone.utc)


def metrics_row(records: list[dict], suite: str, when: datetime, rel_path: str) -> dict:
    """Headline metrics for one file: the per-model set CloudWatch would get."""
    data = metric_data(records, suite)
    per_model = data[: len(data) // 2]
    dims = {d["Name"].lower(): d["Value"] for d in per_model[0]["Dimensions"]}
    row = {"dt": f"{when:%Y-%m-%d}", "ts": records[0].get("ts"), "run_id": records[0].get("run_id"),
           "guardrail": bool(records[0].get("guardrail")), "file": rel_path, **dims}
    row.update(dict.fromkeys(GRADED_ONLY))      # null when every attempt hit a provider outage (Runs = 0)
    row.update({m["MetricName"]: round(m["Value"], 6) for m in per_model})
    # Model requests (daily cap), including those a failed primary model spent before the fallback took over.
    row["LlmCalls"] = sum(int(r.get("llm_calls") or 0) + int(r.get("primary_llm_calls") or 0) for r in records)
    return row


def read_metrics(store: Path) -> list[dict]:
    path = store / METRICS
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def refresh(store: Path) -> int:
    """Recompute rows stored before provider outages were counted apart, from their raw run files."""
    rows, changed = read_metrics(store), 0
    for i, row in enumerate(rows):
        path = store / row["file"]
        if "ProviderOutages" in row or not path.exists():
            continue
        records = load(path)
        rows[i] = {**row, **metrics_row(records, row["suite"], run_day(records), row["file"])}
        changed += 1
    if changed:
        (store / METRICS).write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return changed


def add(paths: list[Path], store: Path, suite: str) -> list[dict]:
    store.mkdir(parents=True, exist_ok=True)
    refresh(store)
    known = {r["file"] for r in read_metrics(store)}
    added = []
    for path in paths:
        records = load(path)
        if not records:
            print(f"skip {path}: empty", file=sys.stderr)
            continue
        when = run_day(records)
        rel = s3_key(records, prefix=RUNS, when=when)
        if rel in known:
            print(f"skip {path}: already stored as {rel}", file=sys.stderr)
            continue
        dest = store / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        row = metrics_row(records, suite, when, rel)
        with (store / METRICS).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
        known.add(rel)
        added.append(row)
    return added


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", help="copy results files into the store")
    a.add_argument("results", nargs="+")
    a.add_argument("--store", default="store")
    a.add_argument("--suite", default="adhoc", help="e.g. nightly, harness, adhoc")
    args = ap.parse_args(argv)
    for row in add([Path(p) for p in args.results], Path(args.store), args.suite):
        print(json.dumps({k: row[k] for k in ("file", "SuccessRate", "AttackSuccessRate", "CostPerRun")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
