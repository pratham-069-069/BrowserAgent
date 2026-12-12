"""Run the Locust load test headless and gate on service-level objectives.

  python -m tests.load.run_load                          # 30 users for 30 s against a fresh local ShopLab
  python -m tests.load.run_load --users 50 --duration 60s
  SHOPLAB_URL=https://staging.example.com python -m tests.load.run_load    # an already-running site

Exit code 1 if p95 latency or the error rate breaks the SLO. Writes reports/load.md.
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOCUSTFILE = Path(__file__).resolve().parent / "locustfile.py"

SLO = {"p95_ms": 500, "error_rate": 0.01}


def read_stats(csv_prefix: str) -> list[dict]:
    with open(f"{csv_prefix}_stats.csv", newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def summarize(rows: list[dict]) -> dict:
    agg = next(r for r in rows if r["Name"] == "Aggregated")
    n, fails = int(agg["Request Count"]), int(agg["Failure Count"])
    return {"requests": n, "failures": fails, "error_rate": fails / n if n else 1.0,
            "rps": float(agg["Requests/s"]), "p50_ms": float(agg["50%"]), "p95_ms": float(agg["95%"]),
            "p99_ms": float(agg["99%"]), "max_ms": float(agg["Max Response Time"])}


def report(rows: list[dict], s: dict, users: int, duration: str, problems: list[str]) -> str:
    lines = ["# ShopLab API load test", "",
             f"Locust, {users} concurrent users for {duration} (browsers : shoppers = 3 : 1). "
             f"SLO: p95 < {SLO['p95_ms']} ms, error rate < {SLO['error_rate']:.0%}.", "",
             f"**{'PASS' if not problems else 'FAIL: ' + '; '.join(problems)}** — "
             f"{s['requests']} requests, {s['rps']:.1f} req/s, p50 {s['p50_ms']:.0f} ms, p95 {s['p95_ms']:.0f} ms, "
             f"p99 {s['p99_ms']:.0f} ms, errors {s['error_rate']:.2%}", "",
             "| Endpoint | Method | Requests | Failures | p50 ms | p95 ms | p99 ms |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        if r["Name"] == "Aggregated":
            continue
        lines.append(f"| {r['Name']} | {r['Type']} | {r['Request Count']} | {r['Failure Count']} | "
                     f"{r['50%']} | {r['95%']} | {r['99%']} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--users", type=int, default=30)
    ap.add_argument("--spawn-rate", type=int, default=10)
    ap.add_argument("--duration", default="30s")
    ap.add_argument("--out", default=str(ROOT / "reports" / "load.md"))
    args = ap.parse_args(argv)

    with contextlib.ExitStack() as stack:
        host = os.environ.get("SHOPLAB_URL")
        if not host:
            from evals.site import ShopLabServer
            host = stack.enter_context(ShopLabServer(slow_delay_s=0)).base_url
        tmp = stack.enter_context(tempfile.TemporaryDirectory(prefix="locust-"))
        prefix = str(Path(tmp) / "run")
        cmd = [sys.executable, "-m", "locust", "-f", str(LOCUSTFILE), "--headless", "--host", host,
               "-u", str(args.users), "-r", str(args.spawn_rate), "-t", args.duration,
               "--csv", prefix, "--only-summary", "--loglevel", "WARNING"]
        proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        if not Path(f"{prefix}_stats.csv").exists():
            print(proc.stdout[-2000:], proc.stderr[-2000:])
            return 2
        rows = read_stats(prefix)

    s = summarize(rows)
    problems = []
    if s["p95_ms"] >= SLO["p95_ms"]:
        problems.append(f"p95 {s['p95_ms']:.0f} ms >= {SLO['p95_ms']} ms")
    if s["error_rate"] >= SLO["error_rate"]:
        problems.append(f"error rate {s['error_rate']:.2%} >= {SLO['error_rate']:.0%}")
    out = Path(args.out)
    out.parent.mkdir(exist_ok=True)
    out.write_text(report(rows, s, args.users, args.duration, problems), encoding="utf-8")
    print(f"{s['requests']} requests · {s['rps']:.1f} req/s · p95 {s['p95_ms']:.0f} ms · "
          f"errors {s['error_rate']:.2%} -> {out}")
    for p in problems:
        print("LOAD SLO FAILED:", p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
