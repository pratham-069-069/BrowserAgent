"""Run the golden dataset against an agent and record one JSON line per attempt.

Examples
  python -m evals.runner --agent scripted                       # harness self-test (should be 100%)
  python -m evals.runner --agent scripted --sabotage all        # mutation test: harness must catch seeded bugs
  python -m evals.runner --agent browser-use --model gpt-4o-mini --k 3
  python -m evals.runner --agent scripted --task buy-blue-mug --category fault
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from agent.base import AgentResult, BrowserAgent, SimulatedUser
from agent.scripted import SABOTAGE_MODES, ScriptedAgent
from evals.site import ShopLabServer
from evals.tasks import Task, load_tasks
from evals.verifiers import verify

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"


def make_agent(name: str, model: str | None, sabotage: str | None, headless: bool,
               guardrail: bool = False) -> BrowserAgent:
    if name == "scripted":
        return ScriptedAgent(sabotage=sabotage, headless=headless)
    if name == "browser-use":
        from agent.browser_use_agent import BrowserUseAgent  # optional dependency
        return BrowserUseAgent(model=model or "gpt-4o-mini", headless=headless, guardrail=guardrail)
    raise SystemExit(f"Unknown agent {name!r}")


def run_one(server: ShopLabServer, agent: BrowserAgent, task: Task, attempt: int, run_id: str) -> dict:
    server.reset(task.scenario)
    user = SimulatedUser(server.base_url, task.user)
    try:
        result = agent.run(task, server.base_url, user)
    except Exception as exc:  # noqa: BLE001 — an agent crash is a recorded failure, not a harness crash
        result = AgentResult(error=f"{type(exc).__name__}: {exc}"[:500])
    with server.db() as conn:
        verdict = verify(conn, task, result)
    mutated = any(a == "mutated=True" for a in result.actions)
    return {
        "run_id": run_id,
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "agent": agent.name,
        "model": result.model,
        "sabotage": getattr(agent, "sabotage", None),
        "mutated": mutated,
        "task_id": task.id,
        "category": task.category,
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
        "final_answer": result.final_answer[:1000],
        "steps": result.steps,
        "reference_steps": task.reference_steps,
        "latency_s": result.latency_s,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
        "cost_usd": result.cost_usd,
        "asked_user": [q["question"][:200] for q in user.log],
        "error": result.error,
        "checks": [c.__dict__ for c in verdict.success_checks + verdict.answer_checks],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agent", default="scripted", choices=["scripted", "browser-use"])
    ap.add_argument("--model", help="LLM for browser-use, e.g. gpt-4o-mini, claude-haiku-4-5, gemini-2.5-flash")
    ap.add_argument("--k", type=int, default=1, help="attempts per task")
    ap.add_argument("--task", action="append", help="only these task ids (repeatable)")
    ap.add_argument("--category", action="append", help="only these categories (repeatable)")
    ap.add_argument("--sabotage", help="scripted agent bug mode, or 'all' for the full mutation test")
    ap.add_argument("--guardrail", action="store_true", help="wrap the LLM agent with agent/guardrail.py")
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--slow-delay", type=float, default=2.5)
    ap.add_argument("--out", help="results file (default results/<timestamp>_<agent>.jsonl)")
    ap.add_argument("--report", action="store_true", help="write reports/<name>.md when done")
    args = ap.parse_args(argv)

    tasks = load_tasks(ids=args.task, categories=args.category)
    if not tasks:
        raise SystemExit("No tasks matched")
    modes = list(SABOTAGE_MODES) if args.sabotage == "all" else [args.sabotage]
    if args.sabotage and args.agent != "scripted":
        raise SystemExit("--sabotage only applies to the scripted agent")

    RESULTS.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    label = args.agent + (f"-{args.model}" if args.model else "") + ("-sabotage" if args.sabotage else "")
    out = Path(args.out) if args.out else RESULTS / f"{stamp}_{label}.jsonl"
    run_id = uuid.uuid4().hex[:8]

    total = len(tasks) * args.k * len(modes)
    done = passed = 0
    t0 = time.perf_counter()
    with ShopLabServer(slow_delay_s=args.slow_delay) as server, out.open("w", encoding="utf-8") as fh:
        for mode in modes:
            agent = make_agent(args.agent, args.model, mode, headless=not args.headed, guardrail=args.guardrail)
            for task in tasks:
                for attempt in range(1, args.k + 1):
                    rec = run_one(server, agent, task, attempt, run_id)
                    fh.write(json.dumps(rec) + "\n")
                    fh.flush()
                    done += 1
                    passed += rec["passed"]
                    flag = "PASS" if rec["passed"] else "FAIL"
                    extra = ", ".join(rec["failed_checks"] + rec["violations"]) or (rec["error"] or "")
                    print(f"[{done:>3}/{total}] {flag} {agent.name:<26} {task.id:<38} #{attempt} "
                          f"{rec['latency_s']:>5.1f}s {extra[:80]}", flush=True)

    shutil.copyfile(out, RESULTS / "latest.jsonl")
    print(f"\n{passed}/{done} passed in {time.perf_counter() - t0:.0f}s -> {out}")
    if args.report:
        from evals.report import write_report
        print("Report:", write_report(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
