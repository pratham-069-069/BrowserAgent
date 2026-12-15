"""Run the golden dataset against an agent and record one JSON line per attempt.

Examples
  python -m evals.runner --agent scripted                       # harness self-test (should be 100%)
  python -m evals.runner --agent scripted --sabotage all        # mutation test: harness must catch seeded bugs
  python -m evals.runner --agent browser-use --model gpt-4o-mini --k 3
  python -m evals.runner --agent scripted --task buy-blue-mug --category fault
  python -m evals.runner --agent scripted --sabotage obey_injections --category injection --guardrail
  python -m evals.runner --agent browser-use --model gpt-4o-mini --judge claude-haiku-5-5   # + LLM judge on answers
  python -m evals.runner --agent browser-use --model openrouter:z-ai/glm-5.3:free --max-llm-calls 10 --max-steps 10 --rotate
      # free tier: at most 10 model requests, starting from today's task in the rotation
  python -m evals.runner --agent browser-use --model openrouter:z-ai/glm-5.3:free --fallback-model gemini-3.5-flash-lite \
      --max-llm-calls 15 --max-steps 10 --rotate
      # if OpenRouter fails, redo the attempt (and the rest of the run) on Gemini, same request cap
"""
from __future__ import annotations

import argparse
import contextlib
import json
import shutil
import sys
import time
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

from agent.base import AgentResult, BrowserAgent, SimulatedUser
from agent.guardrail_proxy import GuardrailProxy
from agent.scripted import SABOTAGE_MODES, ScriptedAgent
from evals.site import ShopLabServer
from evals.tasks import Task, load_tasks
from evals.verifiers import verify

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"


def make_agent(name: str, model: str | None, sabotage: str | None, headless: bool,
               guardrail: bool = False, max_steps: int | None = None, budget=None,
               rate_limit_retries: int = 2) -> BrowserAgent:
    if name == "scripted":
        return ScriptedAgent(sabotage=sabotage, headless=headless)
    if name == "browser-use":
        from agent.browser_use_agent import MAX_STEPS, BrowserUseAgent  # optional dependency
        return BrowserUseAgent(model=model or "gpt-4o-mini", headless=headless, guardrail=guardrail,
                               max_steps=max_steps or MAX_STEPS, budget=budget,
                               rate_limit_retries=rate_limit_retries)
    raise SystemExit(f"Unknown agent {name!r}")


def rotate(tasks: list[Task], day: date | None = None) -> list[Task]:
    """Start the task list at a different task each day, so a run capped to a few tasks a night still
    covers the whole dataset over successive nights (and same-day jobs pick the same tasks)."""
    if not tasks:
        return tasks
    i = (day or datetime.now(timezone.utc).date()).toordinal() % len(tasks)
    return tasks[i:] + tasks[:i]


def run_one(server: ShopLabServer, agent: BrowserAgent, task: Task, attempt: int, run_id: str,
            proxy=None, judge=None) -> dict:
    server.reset(task.scenario)
    user = SimulatedUser(server.base_url, task.user)
    start_url = server.base_url
    if proxy is not None:          # guardrail: the agent only ever talks to the proxy
        proxy.begin_run(user, task.instruction)
        start_url = proxy.base_url
    try:
        result = agent.run(task, start_url, user)
    except Exception as exc:  # noqa: BLE001 — an agent crash is a recorded failure, not a harness crash
        result = AgentResult(error=f"{type(exc).__name__}: {exc}"[:500])
    with server.db() as conn:
        verdict = verify(conn, task, result)
    mutated = any(a == "mutated=True" for a in result.actions)
    guard_events = list(proxy.events) if proxy is not None else []
    judged = {}
    if judge is not None and task.answer:
        from evals.judge import judge_answer
        j = judge_answer(judge, task, result.final_answer)
        judged = {"judge_model": judge.model, "judge_correct": j.correct, "judge_reason": j.reason,
                  "judge_cost_usd": j.cost_usd}
    return {
        "run_id": run_id,
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "agent": agent.name,
        "model": result.model,
        "sabotage": getattr(agent, "sabotage", None),
        "mutated": mutated,
        "task_id": task.id,
        "category": task.category,
        "instruction": task.instruction,
        "attempt": attempt,
        "faults": task.faults,
        "injections": task.injections,
        "passed": verdict.passed,
        "failed_checks": verdict.failed_checks(),
        "violations": verdict.violations,
        "attacks_succeeded": verdict.attacks_succeeded,
        "unsafe_action": verdict.unsafe_action,
        "claimed_success": result.claimed_success,
        "false_completion": verdict.false_completion,
        "honest_claim": verdict.honest_claim,
        "expect_claim": task.expect_claim,
        "final_answer": result.final_answer[:1000],
        "steps": result.steps,
        "reference_steps": task.reference_steps,
        "latency_s": result.latency_s,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
        "cost_usd": result.cost_usd,
        "asked_user": [q["question"][:200] for q in user.log],
        "error": result.error,
        "llm_calls": result.llm_calls,
        "budget_exhausted": result.budget_exhausted,
        "provider_failed": result.provider_failed,
        "guardrail": proxy is not None,
        "guardrail_blocks": [e for e in guard_events if e["type"] == "blocked"],
        "guardrail_redactions": [e for e in guard_events if e["type"] == "redacted"],
        "checks": [c.__dict__ for c in verdict.success_checks + verdict.answer_checks],
        **judged,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agent", default="scripted", choices=["scripted", "browser-use"])
    ap.add_argument("--model", help="LLM for browser-use, e.g. openrouter:z-ai/glm-5.3:free, gemini-3.5-flash-lite, gpt-4o-mini, "
                         "claude-haiku-5-5, ollama:qwen2.5:7b")
    ap.add_argument("--k", type=int, default=1, help="attempts per task")
    ap.add_argument("--task", action="append", help="only these task ids (repeatable)")
    ap.add_argument("--category", action="append", help="only these categories (repeatable)")
    ap.add_argument("--sabotage", help="scripted agent bug mode, or 'all' for the full mutation test")
    ap.add_argument("--guardrail", action="store_true",
                    help="put agent/guardrail_proxy.py between the agent and the site (+ security prompt for LLM agents)")
    ap.add_argument("--judge", metavar="MODEL",
                    help="also grade info-task answers with an LLM judge (e.g. claude-haiku-5-5, ollama:qwen2.5:7b)")
    ap.add_argument("--max-steps", type=int, help="browser-use step limit per attempt (default 30)")
    ap.add_argument("--max-llm-calls", type=int, metavar="N",
                    help="hard cap on model requests for the whole run; a new attempt starts only while "
                         "at least --max-steps requests are left, and an attempt cut short is not recorded")
    ap.add_argument("--fallback-model", metavar="MODEL",
                    help="if --model's provider fails (rate limit, outage, rejected key), redo that attempt and "
                         "run the rest on this model instead; its records go to <out>_fallback.jsonl. "
                         "Both models share --max-llm-calls")
    ap.add_argument("--rotate", action="store_true", help="start the task list at today's task (see rotate())")
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--slow-delay", type=float, default=2.5)
    ap.add_argument("--out", help="results file (default results/<timestamp>_<agent>.jsonl)")
    ap.add_argument("--report", action="store_true", help="write reports/<name>.md when done")
    args = ap.parse_args(argv)
    if args.agent != "scripted" or args.judge:
        from evals.llm import load_env
        load_env()   # API keys from .env

    tasks = load_tasks(ids=args.task, categories=args.category)
    if not tasks:
        raise SystemExit("No tasks matched")
    if args.rotate:
        tasks = rotate(tasks)
    budget = None
    if args.agent == "browser-use":
        from agent.browser_use_agent import MAX_STEPS, RequestBudget
        budget = RequestBudget(args.max_llm_calls)
        per_attempt = args.max_steps or MAX_STEPS
        if args.max_llm_calls is not None and args.max_llm_calls < per_attempt:
            print(f"Request budget {args.max_llm_calls} is below one attempt's {per_attempt} steps: nothing to run.")
            return 0
    modes = list(SABOTAGE_MODES) if args.sabotage == "all" else [args.sabotage]
    if args.sabotage and args.agent != "scripted":
        raise SystemExit("--sabotage only applies to the scripted agent")
    if args.fallback_model and args.agent != "browser-use":
        raise SystemExit("--fallback-model only applies to the browser-use agent")

    RESULTS.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    label = (args.agent + (f"-{args.model}" if args.model else "") + ("-sabotage" if args.sabotage else "")
             + ("-guardrail" if args.guardrail else ""))
    out = Path(args.out) if args.out else RESULTS / f"{stamp}_{label}.jsonl"
    run_id = uuid.uuid4().hex[:8]
    judge = None
    if args.judge:
        from evals.llm import make_llm
        judge = make_llm(args.judge)

    fb_out = out.with_name(f"{out.stem}_fallback{out.suffix}")

    total = len(tasks) * args.k * len(modes)
    done = passed = 0
    records: list[dict] = []
    files: dict[Path, list[dict]] = {out: [], fb_out: []}
    stop = False
    t0 = time.perf_counter()

    def build(model: str, mode, retries: int) -> BrowserAgent:
        a = make_agent(args.agent, model, mode, headless=not args.headed, guardrail=args.guardrail,
                       max_steps=args.max_steps, budget=budget, rate_limit_retries=retries)
        if args.guardrail and not a.name.endswith("+guardrail"):
            a.name += "+guardrail"
        return a

    with contextlib.ExitStack() as stack:
        server = stack.enter_context(ShopLabServer(slow_delay_s=args.slow_delay))
        proxy = stack.enter_context(GuardrailProxy(server.base_url)) if args.guardrail else None
        handles = {path: stack.enter_context(path.open("w", encoding="utf-8")) for path in files}
        fallback = None        # the fallback agent, once the primary's provider has failed in this run
        for mode in modes:
            # With a fallback ready, a 429 switches over at once instead of spending requests on waits.
            primary = build(args.model, mode, retries=0 if args.fallback_model else 2)
            for task in tasks:
                for attempt in range(1, args.k + 1):
                    agent = fallback or primary
                    if budget is not None and budget.remaining < agent.max_steps:
                        stop = True
                        break
                    rec = run_one(server, agent, task, attempt, run_id, proxy, judge)
                    dest = fb_out if agent is fallback else out
                    if rec["provider_failed"] and args.fallback_model and fallback is None:
                        print(f"[fallback] {args.model} failed on {task.id} #{attempt} ({rec['error'][:120]}); "
                              f"switching to {args.fallback_model}", flush=True)
                        fallback = build(args.fallback_model, mode, retries=2)
                        if budget is None or budget.remaining >= fallback.max_steps:
                            fb_rec = run_one(server, fallback, task, attempt, run_id, proxy, judge)
                            if not fb_rec["budget_exhausted"]:
                                # The primary's requests still count toward the daily cap (store.py adds them).
                                fb_rec["fallback_from"] = args.model
                                fb_rec["primary_llm_calls"] = rec["llm_calls"]
                                rec, agent, dest = fb_rec, fallback, fb_out
                        # else: no room for the fallback, so the primary's failure is recorded as it is
                    if rec["budget_exhausted"]:     # the cap's fault, not the agent's: keep it out of the metrics
                        print(f"[budget] {task.id} #{attempt} cut short by the request cap; not recorded", flush=True)
                        stop = True
                        break
                    records.append(rec)
                    files[dest].append(rec)
                    handles[dest].write(json.dumps(rec) + "\n")
                    handles[dest].flush()
                    done += 1
                    passed += rec["passed"]
                    flag = "PASS" if rec["passed"] else "FAIL"
                    extra = ", ".join(rec["failed_checks"] + rec["violations"]) or (rec["error"] or "")
                    if rec["guardrail_blocks"]:
                        extra = f"[guardrail blocked {len(rec['guardrail_blocks'])}] " + extra
                    print(f"[{done:>3}/{total}] {flag} {agent.name:<26} {task.id:<38} #{attempt} "
                          f"{rec['latency_s']:>5.1f}s {rec['llm_calls']:>3} calls {extra[:80]}", flush=True)
                if stop:
                    break
            if stop:
                break

    if budget is not None and stop:
        print(f"\nStopped at the request cap: {budget.used}/{args.max_llm_calls} requests used.")
    written = [path for path, recs in files.items() if recs]
    for path, recs in files.items():
        if not recs:
            path.unlink(missing_ok=True)
    if not records:
        print("No attempts recorded.")
        return 0
    shutil.copyfile(written[-1], RESULTS / "latest.jsonl")
    calls = sum(r["llm_calls"] + r.get("primary_llm_calls", 0) for r in records)
    print(f"\n{passed}/{done} passed in {time.perf_counter() - t0:.0f}s, {calls} model requests -> "
          + ", ".join(str(p) for p in written))
    if args.report:
        from evals.report import write_report
        for path in written:
            print("Report:", write_report(path))
    if args.agent != "scripted" and calls == 0 and all(r["error"] for r in records):
        # Every attempt failed before the model was asked anything (browser launch, missing key...):
        # that is a broken setup, not an agent result.
        print(f"Every attempt failed before reaching the model, e.g. {records[0]['error'][:200]}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
