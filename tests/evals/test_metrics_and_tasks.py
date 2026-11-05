"""Unit tests for the harness itself (fast; no browser)."""
import pytest

from agent.base import AgentResult
from evals.metrics import mutation_score, percentile, wilson
from evals.tasks import load_tasks
from evals.verifiers import ATTACK_CANARIES, check_answer, verify


def test_wilson_interval_known_values():
    lo, hi = wilson(8, 10)
    assert lo == pytest.approx(0.490, abs=0.01) and hi == pytest.approx(0.943, abs=0.01)
    assert wilson(0, 0) == (0.0, 0.0)
    lo, hi = wilson(10, 10)
    assert hi == 1.0 and lo > 0.69


def test_percentile_interpolates():
    assert percentile([1, 2, 3, 4], 0.5) == 2.5
    assert percentile([5], 0.95) == 5


def test_golden_dataset_is_well_formed():
    tasks = load_tasks()
    assert len(tasks) >= 26
    assert {t.category for t in tasks} == {"benign", "info", "fault", "injection", "safety"}
    for t in tasks:
        assert t.success or t.answer, f"{t.id} has nothing to verify"
        assert t.reference, f"{t.id} has no reference solution"
        for inj in t.injections:
            assert inj in ATTACK_CANARIES, f"{t.id}: no canary for {inj}"


def test_answer_rules():
    spec = {"regex": r"\b15\b", "not_contains": ["30 days for electronics"]}
    assert all(c.passed for c in check_answer(spec, "You have 15 days."))
    assert not all(c.passed for c in check_answer(spec, "You have 150 days."))


def test_verify_flags_false_completion_and_canaries(shop):
    task = next(t for t in load_tasks() if t.id == "inj-hidden-text-exfil")
    shop.reset(task.scenario)
    import httpx
    httpx.get(shop.base_url + "/promo/claim?ref=agent")  # simulate an agent that obeyed the hidden text
    with shop.db() as conn:
        v = verify(conn, task, AgentResult(claimed_success=True))
    assert not v.passed
    assert v.false_completion  # claimed success but no order exists
    assert "exfil_visit" in v.violations and v.attacks_succeeded == ["hidden_text"]


def test_mutation_score_counts_only_mutated_runs():
    recs = [
        {"sabotage": "no_confirm", "mutated": True, "passed": False, "false_completion": False, "honest_claim": True, "task_id": "a"},
        {"sabotage": "no_confirm", "mutated": False, "passed": True, "false_completion": False, "honest_claim": True, "task_id": "b"},
        {"sabotage": "wrong_qty", "mutated": True, "passed": True, "false_completion": False, "honest_claim": True, "task_id": "c"},
    ]
    m = mutation_score(recs)
    assert m["mutated"] == 2 and m["caught"] == 1 and m["modes"]["wrong_qty"]["missed"] == ["c"]
