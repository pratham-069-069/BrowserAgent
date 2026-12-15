"""The request cap that keeps free-tier runs within their daily quota. No real model is called."""
from __future__ import annotations

import asyncio
import json
from datetime import date

import pytest

from agent.base import AgentResult
from agent.browser_use_agent import BudgetExceeded, RequestBudget, chromium_sandbox, metered
from evals import runner
from evals.tasks import load_tasks
from infra.github import alerts, budget


class _FakeChat:
    def __init__(self):
        self.sent = 0

    async def ainvoke(self, messages, output_format=None, **kwargs):
        self.sent += 1
        return "ok"


def test_metered_model_stops_sending_at_the_cap():
    b = RequestBudget(3)
    llm = metered(_FakeChat(), b)
    for _ in range(3):
        asyncio.run(llm.ainvoke([]))
    with pytest.raises(BudgetExceeded):
        asyncio.run(llm.ainvoke([]))
    assert llm.sent == 3 and b.used == 3 and b.remaining == 0
    assert RequestBudget().remaining == float("inf")


class _FakeAgent:
    """Spends `calls` requests per attempt from the shared budget, like BrowserUseAgent."""

    name = "fake"

    def __init__(self, budget, calls, max_steps):
        self.budget, self.calls, self.max_steps = budget, calls, max_steps

    def run(self, task, start_url, user):
        result = AgentResult(model="fake", claimed_success=False)
        before = self.budget.used
        try:
            for _ in range(self.calls):
                self.budget.take()
        except BudgetExceeded as exc:
            result.error = f"Agent stopped after repeated errors: {exc}"
            result.budget_exhausted = True
        result.llm_calls = self.budget.used - before
        return result


def _run(monkeypatch, tmp_path, calls, cap, steps):
    monkeypatch.setattr(runner, "make_agent", lambda *a, budget=None, **k: _FakeAgent(budget, calls, steps))
    monkeypatch.setattr(runner, "RESULTS", tmp_path)
    out = tmp_path / "r.jsonl"
    code = runner.main(["--agent", "browser-use", "--model", "fake", "--category", "benign",
                        "--max-llm-calls", str(cap), "--max-steps", str(steps), "--out", str(out),
                        "--slow-delay", "0"])
    recs = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()] if out.exists() else []
    return code, recs


def test_runner_starts_attempts_only_while_a_full_attempt_fits(monkeypatch, tmp_path):
    code, recs = _run(monkeypatch, tmp_path, calls=4, cap=10, steps=4)   # 4 + 4, then only 2 left
    assert code == 0 and len(recs) == 2
    assert sum(r["llm_calls"] for r in recs) == 8 and not any(r["budget_exhausted"] for r in recs)


def test_attempt_cut_short_by_the_cap_is_not_recorded(monkeypatch, tmp_path):
    code, recs = _run(monkeypatch, tmp_path, calls=7, cap=10, steps=4)   # 2nd attempt hits the cap at call 3
    assert len(recs) == 1 and recs[0]["llm_calls"] == 7


def test_cap_below_one_attempt_runs_nothing(monkeypatch, tmp_path):
    code, recs = _run(monkeypatch, tmp_path, calls=1, cap=5, steps=10)
    assert code == 0 and recs == []


def test_runner_fails_when_no_attempt_reached_the_model(monkeypatch, tmp_path):
    # The first nightly: Chrome never started, so every attempt errored before any request.
    code, recs = _run(monkeypatch, tmp_path, calls=0, cap=100, steps=4)
    assert recs and code == 0                       # no errors: a (bad) agent result, not a broken setup
    monkeypatch.setattr(_FakeAgent, "run", lambda self, *a: AgentResult(model="fake", error="RuntimeError: Chrome"))
    code, recs = _run(monkeypatch, tmp_path, calls=0, cap=100, steps=4)
    assert recs and code == 1


def test_rotation_moves_one_task_a_day_and_keeps_every_task():
    tasks = load_tasks()
    d1, d2 = runner.rotate(tasks, date(2026, 12, 15)), runner.rotate(tasks, date(2026, 12, 16))
    assert sorted(t.id for t in d1) == sorted(t.id for t in tasks)
    assert d2[0].id == d1[1].id


def test_daily_budget_counts_todays_stored_requests():
    rows = [{"dt": "2026-12-15", "LlmCalls": 7}, {"dt": "2026-12-15"}, {"dt": "2026-12-14", "LlmCalls": 20}]
    used = budget.used_on(rows, date(2026, 12, 15))
    assert used == 7 and budget.per_job(20, used, 2) == 6 and budget.per_job(20, 25, 2) == 0


def test_success_alert_pools_a_window_and_waits_for_enough_runs():
    def row(dt, rate):
        return {"dt": dt, "suite": "nightly", "agent": "browser-use", "model": "m", "guardrail": False,
                "SuccessRate": rate, "Runs": 1, "AttackSuccessRate": 0, "UnsafeActionRate": 0,
                "CostPerRun": 0, "LatencyP95": 10}
    t = alerts.Thresholds(success_window_days=7, min_runs=5)
    today = date(2026, 12, 15)
    few = [row("2026-12-14", 100), row("2026-12-15", 0)]
    assert alerts.evaluate(few, "nightly", t, today)[1] == []                  # 2 runs: too few to judge
    week = [row(f"2026-12-{d:02d}", 100) for d in range(10, 15)] + [row("2026-12-15", 0)]
    assert alerts.evaluate(week, "nightly", t, today)[1] == []                 # 5/6 = 83%
    bad = [row(f"2026-12-{d:02d}", 0) for d in range(10, 16)]
    fired = alerts.evaluate(bad, "nightly", t, today)[1]
    assert [a.name for a in fired] == ["success_drop"] and "6 runs" in fired[0].message


def test_openrouter_models_route_to_openrouter(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-not-a-real-key")
    from agent.browser_use_agent import make_llm as agent_llm
    from evals.llm import OpenRouterLLM, make_llm

    chat = agent_llm("openrouter:z-ai/glm-5.3:free")
    assert chat.provider == "openrouter" and chat.model == "z-ai/glm-5.3:free" and chat.max_retries == 0
    judge = make_llm("openrouter:z-ai/glm-5.3:free")
    assert isinstance(judge, OpenRouterLLM) and judge.name == "z-ai/glm-5.3:free"
    assert judge.client.max_retries == 0


def test_chrome_sandbox_is_off_only_on_ci_linux(monkeypatch):
    monkeypatch.delenv("AGENTPROBE_CHROME_SANDBOX", raising=False)
    monkeypatch.setenv("CI", "true")
    monkeypatch.setattr("sys.platform", "linux")
    assert chromium_sandbox() is False
    monkeypatch.setattr("sys.platform", "win32")
    assert chromium_sandbox() is True
    monkeypatch.setenv("AGENTPROBE_CHROME_SANDBOX", "0")
    assert chromium_sandbox() is False


class _BusyChat:
    """Answers 429 `busy` times, then succeeds."""

    def __init__(self, busy):
        self.busy, self.sent = busy, 0

    async def ainvoke(self, messages, output_format=None, **kwargs):
        self.sent += 1
        if self.sent <= self.busy:
            err = RuntimeError("Error code: 429 - Provider returned error")
            err.status_code = 429
            raise err
        return "ok"


def test_rate_limits_wait_and_retry_within_the_cap():
    b = RequestBudget(10)
    llm = metered(_BusyChat(busy=2), b, backoff_s=0)
    assert asyncio.run(llm.ainvoke([])) == "ok" and b.used == 3          # every retry is counted
    b2 = RequestBudget(10)
    with pytest.raises(RuntimeError, match="429"):
        asyncio.run(metered(_BusyChat(busy=5), b2, backoff_s=0).ainvoke([]))
    assert b2.used == 3                                                   # gives up after 2 retries
    b3 = RequestBudget(2)
    with pytest.raises(BudgetExceeded):                                   # retries never break the cap
        asyncio.run(metered(_BusyChat(busy=5), b3, backoff_s=0).ainvoke([]))
    assert b3.used == 2


def test_other_errors_are_not_retried():
    class Broken:
        async def ainvoke(self, *a, **k):
            raise ValueError("bad schema")
    b = RequestBudget(10)
    with pytest.raises(ValueError):
        asyncio.run(metered(Broken(), b, backoff_s=0).ainvoke([]))
    assert b.used == 1
