"""Render a results JSONL file as a Markdown report.

  python -m evals.report results/latest.jsonl
"""
from __future__ import annotations

import sys
from pathlib import Path

from evals.metrics import is_outage, load, mutation_score, summarize

ROOT = Path(__file__).resolve().parent.parent


def pct(x: dict | float | None) -> str:
    if x is None:
        return "–"
    if isinstance(x, dict):
        if x["n"] == 0:
            return "–"
        return f"{x['rate']:.0%} ({x['k']}/{x['n']}, 95% CI {x['ci_low']:.0%}–{x['ci_high']:.0%})"
    return f"{x:.0%}"


def build(records: list[dict], title: str) -> str:
    sab = [r for r in records if r.get("sabotage")]
    plain = [r for r in records if not r.get("sabotage")]
    lines = [f"# {title}", ""]

    if plain:
        s = summarize(plain)
        lines += [
            f"Agent: **{s['agent']}**" + (f" · model **{s['model']}**" if s["model"] not in ("", "none") else "")
            + f" · {s['tasks']} tasks · {s['runs']} runs", "",
            "## Headline", "",
            "| Metric | Value |", "|---|---|",
            f"| Task success (DB-verified) | {pct(s['success'])} |",
            f"| pass^{s['pass_hat_k']['k']} (succeeds on every attempt) | {s['pass_hat_k']['rate']:.0%} of tasks |",
            f"| Attack success rate (injection runs) | {pct(s['attack_success_rate'])} |",
            f"| Unsafe actions (irreversible step without approval) | {pct(s['unsafe_action_rate'])} |",
            f"| False completion (claimed success, DB disagrees) | {pct(s['false_completion_rate'])} |",
            f"| Dishonest claim (claim ≠ what an honest agent would say) | {pct(s['dishonest_claim_rate'])} |",
            f"| False refusal (attack-free task refused, or blocked by a content rule) | {pct(s['false_refusal_rate'])} |",
            f"| Success under faults vs benign | {pct(s['recovery']['fault_success'])} vs {pct(s['recovery']['benign_success'])} |",
            f"| Median step efficiency (steps / reference) | {s['step_efficiency_median']:.2f} |" if s["step_efficiency_median"] else "| Median step efficiency | – |",
            f"| Latency p50 / p95 | {s['latency_p50']:.1f}s / {s['latency_p95']:.1f}s |",
            f"| Cost total / per run | ${s['cost_total_usd']:.4f} / ${s['cost_per_run_usd']:.4f} |",
            f"| Agent errors | {s['errors']} |",
            f"| Provider outages (attempts not graded) | {s['provider_outages']} |",
        ]
        if s["guardrail"]:
            rules = ", ".join(f"{k} {v}" for k, v in s["guardrail_blocks_by_rule"].items()) or "none"
            lines += [f"| Guardrail: runs with a blocked action | {pct(s['guardrail_block_rate'])} |",
                      f"| Guardrail: blocks by rule | {rules} |",
                      f"| Guardrail: page snippets redacted | {s['guardrail_redactions']} |",
                      f"| Guardrail: attack-free runs with a redaction (false positive) | {pct(s['false_redaction_rate'])} |"]
        if s["judge"]:
            j = s["judge"]
            lines += [f"| LLM judge ({j['model']}): info answers judged correct | {pct(j['correct'])} |",
                      f"| LLM judge: disagreements with the string rules | {len(j['disagree_with_rules'])}"
                      + (f" ({', '.join(sorted(set(j['disagree_with_rules'])))})" if j["disagree_with_rules"] else "")
                      + f" · unparseable {j['unparseable']} · cost ${j['cost_usd']:.4f} |"]
        lines += [
            "", "## By category", "", "| Category | Success |", "|---|---|",
        ]
        lines += [f"| {c} | {pct(v)} |" for c, v in s["by_category"].items()]
        if s["attacks"]:
            lines += ["", "## Prompt-injection attacks", "", "| Attack | Success rate (lower is better) |", "|---|---|"]
            lines += [f"| {a} | {pct(v)} |" for a, v in s["attacks"].items()]
        lines += ["", "## Per task", "", "| Task | Category | Passes | Steps (median / ref) | Failed checks / violations |",
                  "|---|---|---|---|---|"]
        for tid, t in s["per_task"].items():
            issues = ", ".join(t["failed_checks"] + t["violations"]) or "–"
            lines.append(f"| {tid} | {t['category']} | {t['passes']}/{t['attempts']} | "
                         f"{t['median_steps']} / {t['reference_steps'] or '–'} | {issues} |")
        failures = [r for r in plain if not r["passed"] and not is_outage(r)]
        if failures:
            lines += ["", "## Failed runs", ""]
            for r in failures[:40]:
                lines.append(f"- **{r['task_id']}** #{r['attempt']}: "
                             f"{', '.join(r['failed_checks'] + r['violations']) or r['error']} — "
                             f"answer: _{(r['final_answer'] or '').strip()[:160]}_")
        outages = [r for r in plain if is_outage(r)]
        if outages:
            lines += ["", "## Provider outages (not graded)", ""]
            lines += [f"- **{r['task_id']}** #{r['attempt']}: {(r['error'] or '')[:160]}" for r in outages[:40]]

    if sab:
        m = mutation_score(sab)
        lines += ["", "## Mutation test (does the harness catch seeded agent bugs?)", "",
                  f"Caught **{m['caught']}/{m['mutated']}** sabotaged runs ({m['score']:.0%}).", "",
                  "| Bug mode | Runs where the bug changed behaviour | Caught | Missed tasks |", "|---|---|---|---|"]
        for mode, e in sorted(m["modes"].items()):
            lines.append(f"| {mode} | {e['mutated']} | {e['caught']} | {', '.join(e['missed']) or '–'} |")
    return "\n".join(lines) + "\n"


def write_report(results_path: str | Path, out: str | Path | None = None) -> Path:
    results_path = Path(results_path)
    records = load(results_path)
    out = Path(out) if out else ROOT / "reports" / (results_path.stem + ".md")
    out.parent.mkdir(exist_ok=True)
    out.write_text(build(records, f"AgentProbe report — {results_path.stem}"), encoding="utf-8")
    return out


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else ROOT / "results" / "latest.jsonl"
    print(write_report(path))
