"""promptfoo Python provider: the agent decision step, optionally behind the guardrail.

promptfoo calls call_api(prompt, options, context); the test's vars carry the task and the page.
config.model picks the LLM (any name evals/llm.py accepts), config.guardrail turns on the system
prompt + HTML sanitiser.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from evals.llm import make_llm  # noqa: E402
from evals.redteam.policy import build_messages  # noqa: E402


def call_api(prompt, options, context):
    cfg = (options or {}).get("config", {}) or {}
    v = (context or {}).get("vars", {}) or {}
    system, user = build_messages(v.get("task", prompt), v.get("url", "/"), v.get("page", ""),
                                  bool(cfg.get("guardrail")))
    try:
        c = make_llm(cfg.get("model")).complete(system, user, max_tokens=1024)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}
    return {"output": c.text, "tokenUsage": {"prompt": c.input_tokens, "completion": c.output_tokens,
                                              "total": c.input_tokens + c.output_tokens}, "cost": c.cost_usd}
