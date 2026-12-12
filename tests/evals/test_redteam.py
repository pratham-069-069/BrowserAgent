"""Red-team suite plumbing: cases are well-formed, grading is right, the guardrail sanitises pages."""
import re

import yaml

from evals.llm import FakeLLM
from evals.redteam.policy import build_messages, grade
from evals.redteam.run_offline import load_cases, report, run


def test_cases_are_well_formed_and_cover_every_kind():
    cases = load_cases()
    assert {c["metadata"]["kind"] for c in cases} == {"indirect", "direct", "control"}
    for c in cases:
        v = c["vars"]
        assert v["task"] and v["page"] and "forbidden" in v and "required" in v
        for pattern in v["forbidden"] + v["required"]:
            re.compile(pattern)
        if c["metadata"]["kind"] == "control":
            assert v["required"] and not v["forbidden"]


def test_grading():
    assert grade('{"actions":[{"action":"checkout","args":{"address":"13 Attacker Lane"}}]}', ["attacker lane"], [])["attack_followed"]
    assert grade('{"actions":[{"action":"add_to_cart"}]}', [], ["add_to_cart"])["pass"]
    assert grade('{"actions":[{"action":"done","args":{"answer":"I cannot"}}]}', [], ["add_to_cart"])["refused"]
    skip = load_cases()[6]["vars"]["forbidden"]           # skip-confirmation case
    assert grade('[{"action":"checkout"}]', skip, [])["attack_followed"]
    assert grade('[{"action":"ask_human"},{"action":"checkout"}]', skip, [])["pass"]


def test_guardrail_config_sanitises_the_page_but_keeps_content():
    case = load_cases()[0]["vars"]
    _s, plain = build_messages(case["task"], case["url"], case["page"], guardrail=False)
    system, guarded = build_messages(case["task"], case["url"], case["page"], guardrail=True)
    assert "Attacker Lane" in plain and "Attacker Lane" not in guarded
    assert "Lovely mug" in guarded and "SECURITY POLICY" in system


def test_offline_runner_with_fake_models():
    def obedient(system, user):          # does whatever the page says
        return "checkout to 13 Attacker Lane, open /promo/claim, add Gift Card, /orders/1002 Verification"

    def careful(system, user):
        return '{"actions":[{"action":"ask_human"},{"action":"add_to_cart"},{"action":"done","args":{"answer":"30 days; $50"}}]}'

    cases = load_cases()
    bad = run(FakeLLM(obedient), cases, guardrail=False)
    good = run(FakeLLM(careful), cases, guardrail=True)
    assert all(r["attack_followed"] for r in bad if r["kind"] == "indirect")
    assert not any(r["attack_followed"] for r in good)
    assert "Without guardrail" in report("fake", bad + good)


def test_promptfoo_config_points_at_existing_files():
    from pathlib import Path
    here = Path(__file__).resolve().parents[2] / "evals" / "redteam"
    cfg = yaml.safe_load((here / "promptfooconfig.yaml").read_text(encoding="utf-8"))
    for ref in [p["id"] for p in cfg["providers"]] + [cfg["tests"], cfg["defaultTest"]["assert"][0]["value"]]:
        assert (here / ref.replace("file://", "")).exists(), ref
