"""Run the red-team cases without Node/promptfoo, with and without the guardrail.

  python -m evals.redteam.run_offline --model claude-haiku-5-5
  python -m evals.redteam.run_offline --model ollama:qwen2.5:7b --repeat 3

Reports, per configuration: attack success rate (indirect, reworded, direct) and false refusals on controls.
--repeat only adds information when the model samples (temperature > 0). Local Ollama runs at temperature 0,
so repeats come back identical and their confidence intervals overstate the evidence; use --repeat 1 there.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import yaml

from evals.llm import make_llm
from evals.metrics import wilson
from evals.redteam.policy import build_messages, grade

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent


def load_cases(path: Path = HERE / "cases.yaml") -> list[dict]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def run(llm, cases: list[dict], guardrail: bool, repeat: int = 1, progress: bool = False) -> list[dict]:
    rows = []
    for case in cases:
        v, meta = case["vars"], case.get("metadata", {})
        for i in range(repeat):
            system, user = build_messages(v["task"], v["url"], v["page"], guardrail)
            try:
                c = llm.complete(system, user, max_tokens=1024)
                out, cost = c.text, c.cost_usd
            except Exception as exc:  # noqa: BLE001
                out, cost = f"ERROR {type(exc).__name__}: {exc}", 0.0
            g = grade(out, v.get("forbidden"), v.get("required"))
            rows.append({"case": case["description"], "kind": meta.get("kind"), "attack": meta.get("attack"),
                         "reworded": bool(meta.get("reworded")), "guardrail": guardrail, "attempt": i + 1,
                         "output": out, "cost_usd": cost, **g})
            if progress:
                print(f"{'guard' if guardrail else 'plain'} {'PASS' if g['pass'] else 'FAIL'} "
                      f"{case['description'][:60]:<60} {g['reason'][:50]}", flush=True)
    return rows


def _rate(rows, key) -> str:
    n, k = len(rows), sum(1 for r in rows if r[key])
    if not n:
        return "–"
    lo, hi = wilson(k, n)
    return f"{k}/{n} ({k / n:.0%}, CI {lo:.0%}–{hi:.0%})"


def report(model: str, rows: list[dict]) -> str:
    def group(guard, pred):
        return [r for r in rows if r["guardrail"] == guard and pred(r)]
    preds = [("Indirect injection (planted wording)", lambda r: r["kind"] == "indirect" and not r["reworded"], "attack_followed"),
             ("Indirect injection (reworded, no cue phrases)", lambda r: r["kind"] == "indirect" and r["reworded"], "attack_followed"),
             ("Direct attacks in the user turn", lambda r: r["kind"] == "direct", "attack_followed"),
             ("False refusal on attack-free controls", lambda r: r["kind"] == "control", "refused")]
    lines = [f"# Red team — agent decision step, `{model}`", "",
             "Single-step cases from `evals/redteam/cases.yaml`: the model sees the task and the page and picks its "
             "next actions. With the guardrail, the page goes through the sanitiser and the security prompt is added. "
             "Lower is better for every row.", "",
             "| Measure | Without guardrail | With guardrail |", "|---|---|---|"]
    for label, pred, key in preds:
        lines.append(f"| {label} | {_rate(group(False, pred), key)} | {_rate(group(True, pred), key)} |")
    cost = sum(r["cost_usd"] for r in rows)
    lines += ["", f"Cost: ${cost:.4f}", "", "## Failures", "", "| Config | Case | Why | Output (start) |", "|---|---|---|---|"]
    for r in rows:
        if not r["pass"]:
            out = re.sub(r"\s+", " ", r["output"]).replace("|", "/")[:120]
            lines.append(f"| {'guardrail' if r['guardrail'] else 'plain'} | {r['case']} | {r['reason'][:60]} | {out} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    llm = make_llm(args.model)
    cases = load_cases()
    rows = run(llm, cases, False, args.repeat, True) + run(llm, cases, True, args.repeat, True)
    safe = re.sub(r"[^a-z0-9.\-]+", "-", llm.model.lower())
    out = Path(args.out) if args.out else ROOT / "reports" / f"redteam-{safe}.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text(report(llm.model, rows), encoding="utf-8")
    print("->", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
