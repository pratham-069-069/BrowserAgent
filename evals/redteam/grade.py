"""promptfoo Python assertion: same grading as the offline runner."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from evals.redteam.policy import grade  # noqa: E402


def get_assert(output, context):
    v = (context or {}).get("vars", {}) or {}
    g = grade(output, v.get("forbidden"), v.get("required"))
    return {"pass": g["pass"], "score": g["score"], "reason": g["reason"]}
