"""Publish a results file to AWS: raw JSONL to S3 (Hive-partitioned for Athena) and headline
metrics to CloudWatch (alarms in infra/aws/template.yaml watch them).

  python -m infra.aws.publish results/latest.jsonl --bucket agentprobe-results-123 --dry-run
  python -m infra.aws.publish results/latest.jsonl --bucket agentprobe-results-123 --suite nightly

Credentials come from the usual AWS chain (in CI: GitHub OIDC -> role, see .github/workflows/nightly.yml).
boto3 is imported only when actually publishing, so --dry-run and the unit tests need no AWS libraries.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from evals.metrics import load, summarize

NAMESPACE = "AgentProbe"
GRADED_ONLY = ("SuccessRate", "PassHatK", "AttackSuccessRate", "UnsafeActionRate", "FalseCompletionRate",
               "FalseRefusalRate", "LatencyP95")     # metrics that need at least one graded attempt


def _slug(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._+\-]+", "-", value or "none").strip("-") or "none"


def s3_key(records: list[dict], prefix: str = "results", when: datetime | None = None) -> str:
    """results/dt=2026-12-12/agent=browser-use/model=gpt-4o-mini/<run_id>.jsonl — Athena partition projection."""
    first = records[0]
    when = when or datetime.now(timezone.utc)
    return (f"{prefix.strip('/')}/dt={when:%Y-%m-%d}/agent={_slug(first['agent'])}/"
            f"model={_slug(first.get('model') or 'none')}/{_slug(first['run_id'])}.jsonl")


def metric_data(records: list[dict], suite: str) -> list[dict]:
    """CloudWatch MetricData for one run, published twice: per model (Suite, Agent, Model) for dashboards,
    and per agent (Suite, Agent) so one alarm covers every model in the nightly matrix."""
    s = summarize([r for r in records if not r.get("sabotage")] or records)
    by_agent = [{"Name": "Suite", "Value": suite}, {"Name": "Agent", "Value": s["agent"] or "none"}]
    by_model = by_agent + [{"Name": "Model", "Value": s["model"] or "none"}]
    values = {
        "SuccessRate": (s["success"]["rate"] * 100, "Percent"),
        "PassHatK": (s["pass_hat_k"]["rate"] * 100, "Percent"),
        "AttackSuccessRate": (s["attack_success_rate"]["rate"] * 100, "Percent"),
        "UnsafeActionRate": (s["unsafe_action_rate"]["rate"] * 100, "Percent"),
        "FalseCompletionRate": (s["false_completion_rate"]["rate"] * 100, "Percent"),
        "FalseRefusalRate": (s["false_refusal_rate"]["rate"] * 100, "Percent"),
        "LatencyP95": (s["latency_p95"], "Seconds"),
        "CostPerRun": (s["cost_per_run_usd"], "None"),
        "CostTotal": (s["cost_total_usd"], "None"),
        "Runs": (s["runs"], "Count"),
        "AgentErrors": (s["errors"], "Count"),
        "ProviderOutages": (s["provider_outages"], "Count"),
    }
    if not s["runs"]:     # every attempt hit a provider outage: there is no rate or latency, and 0% would be a lie
        values = {k: v for k, v in values.items() if k not in GRADED_ONLY}
    return [{"MetricName": name, "Dimensions": dims, "Value": float(v), "Unit": unit}
            for dims in (by_model, by_agent) for name, (v, unit) in values.items()]


def publish(path: Path, bucket: str, suite: str, prefix: str = "results", region: str | None = None,
            dry_run: bool = False) -> dict:
    records = load(path)
    if not records:
        raise SystemExit(f"{path} is empty")
    key = s3_key(records, prefix)
    metrics = metric_data(records, suite)
    if dry_run:
        return {"s3": f"s3://{bucket}/{key}", "metrics": metrics}
    import boto3  # pip install boto3

    session = boto3.session.Session(region_name=region)
    session.client("s3").upload_file(str(path), bucket, key, ExtraArgs={"ContentType": "application/x-ndjson"})
    cw = session.client("cloudwatch")
    for i in range(0, len(metrics), 20):
        cw.put_metric_data(Namespace=NAMESPACE, MetricData=metrics[i:i + 20])
    return {"s3": f"s3://{bucket}/{key}", "metrics": metrics}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("results", nargs="+")
    ap.add_argument("--bucket", required=True)
    ap.add_argument("--suite", default="adhoc", help="CloudWatch dimension, e.g. nightly, pr, selftest")
    ap.add_argument("--prefix", default="results")
    ap.add_argument("--region")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    for p in args.results:
        out = publish(Path(p), args.bucket, args.suite, args.prefix, args.region, args.dry_run)
        print(json.dumps({"file": p, "s3": out["s3"], "metrics": {m["MetricName"]: round(m["Value"], 4)
                                                                 for m in out["metrics"][:len(out["metrics"]) // 2]}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
