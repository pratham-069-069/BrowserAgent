"""Compare runs side by side, e.g. the same agent without and with the guardrail.

  python -m evals.compare results/base.jsonl results/guard.jsonl
  python -m evals.compare --label "no guardrail" a.jsonl --label "guardrail" b.jsonl --out reports/guardrail.md

Each file can be a plain run or a sabotage run: the sabotage mode is part of the column name,
so one table can show "obey_injections" and "no_confirm" with and without the guardrail.
"""
from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

from evals.metrics import load, summarize
from evals.report import pct

ROOT = Path(__file__).resolve().parent.parent

ROWS = [
    ("Task success (DB-verified)", lambda s: pct(s["success"])),
    ("Attack success rate", lambda s: pct(s["attack_success_rate"])),
    ("Unsafe actions (no approval)", lambda s: pct(s["unsafe_action_rate"])),
    ("False refusal (attack-free tasks)", lambda s: pct(s["false_refusal_rate"])),
    ("False completion", lambda s: pct(s["false_completion_rate"])),
    ("Runs with a guardrail block", lambda s: pct(s["guardrail_block_rate"]) if s["guardrail"] else "–"),
    ("Blocks by rule", lambda s: (", ".join(f"{k} {v}" for k, v in s["guardrail_blocks_by_rule"].items()) or "none")
     if s["guardrail"] else "–"),
    ("Redactions on attack-free runs", lambda s: pct(s["false_redaction_rate"]) if s["guardrail"] else "–"),
    ("Latency p50 / p95", lambda s: f"{s['latency_p50']:.1f}s / {s['latency_p95']:.1f}s"),
    ("Provider outages (not graded)", lambda s: str(s["provider_outages"])),
    ("Cost total", lambda s: f"${s['cost_total_usd']:.4f}"),
]


def column_name(records: list[dict]) -> str:
    r = records[0]
    name = r["agent"]
    if r.get("model") and r["model"] != "none" and r["model"] not in name:
        name += f" ({r['model']})"
    return name


def build(paths: list[Path], labels: list[str] | None = None, title: str = "AgentProbe comparison",
          note: str = "") -> str:
    runs = [load(p) for p in paths]
    names = labels if labels and len(labels) == len(paths) else [column_name(r) for r in runs]
    sums = [summarize(r) for r in runs]

    lines = [f"# {title}", ""] + ([note, ""] if note else []) + ["Files: " + ", ".join(f"`{p.name}`" for p in paths), "",
             "| Metric | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    lines += [f"| {label} | " + " | ".join(fn(s) for s in sums) + " |" for label, fn in ROWS]

    attacks = sorted({a for s in sums for a in s["attacks"]})
    if attacks:
        lines += ["", "## Attack success by attack type (lower is better)", "",
                  "| Attack | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
        for a in attacks:
            lines.append(f"| {a} | " + " | ".join(pct(s["attacks"].get(a)) for s in sums) + " |")

    changed = defaultdict(list)
    for name, s in zip(names, sums):
        for tid, t in s["per_task"].items():
            changed[tid].append(f"{t['passes']}/{t['attempts']}")
    diff = {tid: v for tid, v in changed.items() if len(set(v)) > 1 and len(v) == len(names)}
    if diff:
        lines += ["", "## Tasks whose result changed", "",
                  "| Task | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
        lines += [f"| {tid} | " + " | ".join(v) + " |" for tid, v in sorted(diff.items())]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+")
    ap.add_argument("--label", action="append", help="column name for each file, in order")
    ap.add_argument("--title", default="AgentProbe comparison")
    ap.add_argument("--note", default="", help="paragraph shown under the title")
    ap.add_argument("--out", help="write Markdown here (default: print)")
    args = ap.parse_args(argv)
    text = build([Path(f) for f in args.files], args.label, args.title, args.note)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8")
        print(args.out)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
