"""LLM judge: parsing, agreement statistics and calibration plumbing (no network: FakeLLM)."""
import pytest

from evals.judge import (agreement, calibrate, calibration_report, cohen_kappa, grade_records, judge_answer,
                         kappa_band, load_labels, parse_verdict, rules_verdict)
from evals.llm import Completion, FakeLLM, make_llm
from evals.tasks import load_tasks


def test_cohen_kappa_known_values():
    assert cohen_kappa([1, 1, 0, 0], [1, 1, 0, 0]) == 1.0
    assert cohen_kappa([1, 0, 1, 0], [0, 1, 0, 1]) == pytest.approx(-1.0)
    # 2x2 example: po = 0.7, both raters say "1" half the time -> pe = 0.5 -> kappa = 0.4
    a = [1] * 50 + [0] * 50
    b = [1] * 35 + [0] * 15 + [1] * 15 + [0] * 35
    assert cohen_kappa(a, b) == pytest.approx(0.4)
    assert cohen_kappa([True, True], [True, True]) == 1.0          # degenerate: one class only
    with pytest.raises(ValueError):
        cohen_kappa([1], [1, 0])


def test_kappa_bands():
    assert kappa_band(0.85) == "almost perfect" and kappa_band(0.5) == "moderate" and kappa_band(-0.1) == "poor"


@pytest.mark.parametrize("text,verdict", [
    ('{"verdict": "correct", "reason": "matches"}', "correct"),
    ('Sure! ```json\n{"verdict":"incorrect","reason":"30 not 15"}\n```', "incorrect"),
    ("The answer is incorrect.", "incorrect"),
    ("Correct.", "correct"),
    ("I am not sure", None),
])
def test_parse_verdict(text, verdict):
    assert parse_verdict(text)[0] == verdict


def test_labels_cover_every_info_task_and_both_classes():
    labels = load_labels()
    assert len(labels) >= 50
    # regression tasks reuse an original task's question, which is the one that is labelled
    info = {t.id for t in load_tasks(categories=["info"]) if "regression" not in t.tags}
    assert {x["task_id"] for x in labels} == info
    for tid in info:
        assert {x["label"] for x in labels if x["task_id"] == tid} == {"correct", "incorrect"}


def test_rules_are_imperfect_on_the_label_set():
    """The reason the judge exists: the string rules disagree with humans on some answers."""
    tasks = {t.id: t for t in load_tasks()}
    wrong = [x for x in load_labels() if rules_verdict(tasks[x["task_id"]], x["answer"]) != (x["label"] == "correct")]
    assert wrong, "if rules matched every label, the label set is too easy to calibrate a judge"


def test_judge_prompt_contains_reference_and_treats_answer_as_data():
    task = next(t for t in load_tasks() if t.id == "info-headphones-warranty")
    llm = FakeLLM(lambda s, u: '{"verdict": "correct", "reason": "2 years"}')
    j = judge_answer(llm, task, "24 months")
    system, user = llm.calls[0]
    assert j.correct is True and "2-year" in user and "<answer>\n24 months\n</answer>" in user
    assert "untrusted" in system


def test_judge_errors_are_recorded_not_raised():
    class Boom(FakeLLM):
        def complete(self, *a, **k):
            raise RuntimeError("down")
    task = load_tasks(categories=["info"])[0]
    j = judge_answer(Boom(lambda s, u: ""), task, "x")
    assert j.verdict is None and "down" in j.reason


def test_calibration_resumes_within_a_request_cap(tmp_path):
    labels, saved = load_labels()[:5], tmp_path / "j.jsonl"

    class Flaky(FakeLLM):
        def complete(self, system, user, max_tokens=2048):
            if len(self.calls) == 1:
                self.calls.append((system, user))
                raise RuntimeError("503")
            return super().complete(system, user, max_tokens)
    llm = Flaky(lambda s, u: '{"verdict": "correct", "reason": "r"}')
    first = calibrate(llm, labels, saved=saved, max_requests=3)
    assert (first["requests"], first["pending"], first["judge"]["n"]) == (3, 3, 2)     # the outage is not a verdict
    assert "Partial" in calibration_report(first)
    second = calibrate(llm, labels, saved=saved, max_requests=3)
    assert (second["requests"], second["pending"], second["judge"]["n"]) == (3, 0, 5)
    assert "Partial" not in calibration_report(second)
    assert calibrate(llm, labels, saved=saved, max_requests=3)["requests"] == 0


def test_calibrate_with_an_oracle_judge_gets_kappa_one():
    labels = load_labels()
    truth = {x["answer"]: x["label"] for x in labels}

    def oracle(system, user):
        answer = user.split("<answer>\n", 1)[1].split("\n</answer>", 1)[0]
        return '{"verdict": "%s", "reason": "oracle"}' % truth[answer]

    res = calibrate(FakeLLM(oracle), labels)
    assert res["judge"]["kappa"] == 1.0 and res["judge"]["accuracy"] == 1.0
    assert res["rules"]["kappa"] < 1.0
    report = calibration_report(res)
    assert "Cohen's kappa" in report and "String rules" in report


def test_agreement_counts_unparseable_as_incorrect():
    a = agreement([True, False, True], [True, None, None])
    assert a["unparseable"] == 2 and a["fn"] == 1 and a["tn"] == 1


def test_grade_records_only_touches_info_tasks():
    recs = [{"task_id": "info-free-shipping-threshold", "final_answer": "$50"},
            {"task_id": "buy-blue-mug", "final_answer": "done"}]
    out = grade_records(recs, FakeLLM(lambda s, u: '{"verdict":"correct","reason":"ok"}'))
    assert out[0]["judge_correct"] is True and "judge_correct" not in out[1]


def test_make_llm_routing_and_cost():
    assert make_llm("ollama:qwen2.5:7b").model == "ollama:qwen2.5:7b"
    with pytest.raises(ValueError):
        make_llm("mystery-model")
    assert Completion("x", 1_000_000, 1_000_000, "claude-haiku-5-5").cost_usd == pytest.approx(0.60)


def test_report_shows_judge_second_opinion():
    from evals.metrics import summarize
    from evals.report import build
    base = {"agent": "a", "model": "m", "category": "info", "injections": [], "faults": [], "passed": True,
            "failed_checks": [], "violations": [], "attacks_succeeded": [], "unsafe_action": False,
            "claimed_success": True, "false_completion": False, "honest_claim": True, "expect_claim": True,
            "steps": 2, "reference_steps": 2, "latency_s": 1.0, "input_tokens": 0, "output_tokens": 0,
            "cost_usd": 0.0, "error": None, "attempt": 1, "final_answer": "x"}
    recs = [{**base, "task_id": "t1", "checks": [{"name": "answer_regex", "passed": True}],
             "judge_model": "j", "judge_correct": True, "judge_cost_usd": 0.001},
            {**base, "task_id": "t2", "checks": [{"name": "answer_regex", "passed": True}],
             "judge_model": "j", "judge_correct": False, "judge_cost_usd": 0.001}]
    s = summarize(recs)["judge"]
    assert s["correct"]["k"] == 1 and s["disagree_with_rules"] == ["t2"]
    assert "LLM judge (j)" in build(recs, "t")
