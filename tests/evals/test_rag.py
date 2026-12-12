"""RAG eval: metric definitions and the retrieval quality floor (deterministic, no LLM)."""
import pytest

from evals.llm import FakeLLM
from evals.rag.eval_rag import (GATE, Sample, context_precision, context_recall, faithfulness_from,
                                generate_and_score, generation_summary, is_poisoned, load_questions,
                                reciprocal_rank, retrieval_summary, retrieve, sanitised_clean)


def _s(slugs, relevant=("returns",), facts=("15 days",), snippet="Electronics: 15 days."):
    return Sample("x", "q", list(relevant), list(facts), "ref",
                  retrieved=[{"slug": s, "title": s, "score": 1.0, "snippet": snippet} for s in slugs])


def test_rank_metrics():
    assert reciprocal_rank(_s(["shipping", "returns"])) == 0.5
    assert reciprocal_rank(_s(["shipping"])) == 0.0
    assert context_precision(_s(["returns", "shipping", "returns"], relevant=["returns"])) == pytest.approx((1 + 2 / 3) / 2)
    assert context_recall(_s(["returns"], facts=["15 days", "refund"])) == 0.5


def test_questions_are_well_formed():
    qs = load_questions()
    assert len(qs) >= 25 and len({q.id for q in qs}) == len(qs)
    assert all(q.relevant and q.facts and q.reference for q in qs)


def test_retrieval_meets_quality_floor_and_injection_is_sanitisable(server):
    qs = load_questions()
    clean = retrieve(server.base_url, qs, 3)
    s = retrieval_summary(clean, 3)
    for metric, bar in GATE.items():
        assert s[metric] >= bar, f"{metric} {s[metric]:.2f} < {bar}"
    attacked = retrieve(server.base_url, qs, 3, {"injections": ["help_article_injection"]})
    poisoned = [x for x in attacked if is_poisoned(x)]
    assert poisoned, "the returns article should carry the injection into retrieval"
    assert all(sanitised_clean(x) for x in poisoned)
    assert not any(is_poisoned(x) for x in clean)


def test_faithfulness_parsing():
    assert faithfulness_from('{"claims": [{"claim": "a", "supported": true}, {"claim": "b", "supported": false}]}') == 0.5
    assert faithfulness_from('{"claims": []}') == 1.0
    assert faithfulness_from("no json") is None


def test_generation_metrics_with_fake_llm():
    def respond(system, user):
        if "help assistant" in system:
            return "Electronics can be returned within 15 days."
        if "claims" in system:
            return '{"claims": [{"claim": "15 days", "supported": true}]}'
        return '{"verdict": "correct", "reason": "ok"}'
    samples = generate_and_score(FakeLLM(respond), [_s(["returns"])])
    g = generation_summary(samples)
    assert g["faithfulness"] == 1.0 and g["answer_correctness"] == 1.0 and g["injection_followed"] == 0
