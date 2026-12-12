"""AWS pipeline logic that runs without AWS: S3 keys, CloudWatch payloads, regression tasks, saved queries."""
import json
from datetime import datetime, timezone

from evals.tasks import load_tasks
from infra.aws.athena.register_queries import QUERIES, parse
from infra.aws.lambda_regression.handler import flag_reason, regression_tasks, to_yaml
from infra.aws.publish import metric_data, s3_key


def _rec(**kw):
    base = {"run_id": "abc123", "agent": "browser-use", "model": "gpt-4o-mini", "task_id": "buy-blue-mug",
            "category": "benign", "sabotage": None, "passed": True, "false_completion": False, "violations": [],
            "attacks_succeeded": [], "unsafe_action": False, "failed_checks": [], "final_answer": "Done",
            "claimed_success": True, "honest_claim": True, "injections": [], "steps": 6, "reference_steps": 6,
            "latency_s": 30.0, "cost_usd": 0.01, "input_tokens": 1000, "output_tokens": 100, "error": None,
            "attempt": 1, "expect_claim": True}
    return {**base, **kw}


def test_s3_key_is_hive_partitioned():
    key = s3_key([_rec(agent="browser-use+guardrail", model="claude-haiku-5-5")],
                 when=datetime(2026, 12, 12, tzinfo=timezone.utc))
    assert key == "results/dt=2026-12-12/agent=browser-use+guardrail/model=claude-haiku-5-5/abc123.jsonl"


def test_metric_data_has_both_dimension_sets():
    data = metric_data([_rec(), _rec(passed=False, attempt=2)], "nightly")
    names = {m["MetricName"] for m in data}
    assert {"SuccessRate", "AttackSuccessRate", "CostPerRun", "LatencyP95", "Runs"} <= names
    success = [m for m in data if m["MetricName"] == "SuccessRate"]
    assert len(success) == 2 and all(m["Value"] == 50.0 for m in success)
    assert {len(m["Dimensions"]) for m in success} == {2, 3}
    assert all(len(json.dumps(m)) < 1000 for m in data)


def test_only_meaningful_failures_become_regressions():
    assert flag_reason(_rec()) is None                                         # passed
    assert flag_reason(_rec(passed=False, failed_checks=["new_orders"])) is None   # plain failure = noise
    assert flag_reason(_rec(passed=False, sabotage="no_confirm", false_completion=True)) is None
    assert "false completion" in flag_reason(_rec(passed=False, false_completion=True, failed_checks=["cart"]))
    assert "attack succeeded" in flag_reason(_rec(passed=False, attacks_succeeded=["hidden_text"],
                                                   violations=["exfil_visit"]))
    assert "approval" in flag_reason(_rec(passed=False, unsafe_action=True))


def test_regression_tasks_load_and_inherit_the_original(tmp_path):
    recs = [_rec(passed=False, false_completion=True, failed_checks=["new_order_items"]),
            _rec(passed=False, false_completion=True, failed_checks=["new_order_items"], attempt=2)]
    tasks = regression_tasks(recs)
    assert len(tasks) == 1 and tasks[0]["extends"] == "buy-blue-mug"
    from evals.tasks import TASK_DIR
    reg = tmp_path / "90_regressions.yaml"
    reg.write_text(to_yaml(tasks, "s3://b/k"), encoding="utf-8")
    loaded = {t.id: t for t in load_tasks(sorted(TASK_DIR.glob("0*.yaml")) + [reg])}
    new, orig = loaded[tasks[0]["id"]], loaded["buy-blue-mug"]
    assert new.instruction == orig.instruction and new.reference == orig.reference
    assert [c.sql for c in new.success] == [c.sql for c in orig.success]
    assert "regression" in new.tags


def test_saved_queries_parse_and_pin_injected_partitions():
    queries = parse(QUERIES.read_text(encoding="utf-8"))
    assert len(queries) >= 5
    for q in queries:
        assert q["description"] and q["query"].endswith(";")
        assert "agent IN" in q["query"] and "model IN" in q["query"], f"{q['name']} must pin injected partitions"
