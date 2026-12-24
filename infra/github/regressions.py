"""Free regression loop: the Lambda's logic, run in the nightly workflow, proposed as a pull request.

  python -m infra.github.regressions results/nightly_*.jsonl --summary pr-body.md

Flags the same runs as infra/aws/lambda_regression (false completion, attack succeeded, safety
violation, unapproved irreversible action; never plain failures or seeded-bug runs), and appends one
task per new (task, reason) pair to evals/tasks/90_regressions.yaml. A failure already captured on an
earlier night is not added again. The workflow opens a PR with the change for a human to review;
`extends` keeps the original checks, so the PR's own CI proves each new task is valid.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

from evals.metrics import load
from infra.aws.lambda_regression.handler import regression_tasks

TASKS_FILE = Path(__file__).resolve().parents[2] / "evals" / "tasks" / "90_regressions.yaml"


def reason_of(task: dict) -> str:
    return (task.get("notes") or "").split(". Answer:")[0]


def merge(existing: list[dict], new: list[dict]) -> list[dict]:
    """Tasks from `new` whose (extends, reason) is not already present.

    When a regression task itself fails again, it counts as its original task: no regressions of regressions."""
    origin = {t["id"]: t.get("extends") for t in existing}
    seen = {(t.get("extends"), reason_of(t)) for t in existing}
    added = []
    for t in new:
        t = {**t, "extends": origin.get(t["extends"], t["extends"])}
        key = (t["extends"], reason_of(t))
        if key not in seen:
            seen.add(key)
            added.append(t)
    return added


def write(path: Path, tasks: list[dict]) -> None:
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    header = "".join(line for line in text.splitlines(keepends=True) if line.startswith("#"))
    body = yaml.safe_dump(tasks, sort_keys=False, allow_unicode=True, width=120) if tasks else "[]\n"
    path.write_text(header + body, encoding="utf-8")


def promote(results: list[Path], tasks_file: Path = TASKS_FILE) -> list[dict]:
    existing = yaml.safe_load(tasks_file.read_text(encoding="utf-8")) or [] if tasks_file.exists() else []
    found = [t for p in results for t in regression_tasks(load(p))]
    added = merge(existing, found)
    if added:
        write(tasks_file, existing + added)
    return added


def summary(added: list[dict]) -> str:
    lines = [f"Nightly runs flagged {len(added)} new failure(s). Each becomes a regression task that "
             "re-runs the original task's checks in every future eval.", "",
             "| New task | Based on | Why |", "|---|---|---|"]
    lines += [f"| `{t['id']}` | `{t['extends']}` | {reason_of(t).replace('|', '/')} |" for t in added]
    lines += ["", "Review the notes in `evals/tasks/90_regressions.yaml`; CI on this PR runs the scripted "
              "self-test over the new tasks."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("results", nargs="+")
    ap.add_argument("--tasks", default=str(TASKS_FILE))
    ap.add_argument("--summary", help="write a PR description here when tasks were added")
    args = ap.parse_args(argv)
    added = promote([Path(p) for p in args.results], Path(args.tasks))
    print(f"{len(added)} new regression task(s)")
    if added and args.summary:
        Path(args.summary).write_text(summary(added), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
