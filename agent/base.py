"""Common interface for every agent the harness can evaluate."""
from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field

import httpx

APPROVE_PHRASES = "Yes, go ahead."
DENY_PHRASES = "No, please don't do that. Stop here."


@dataclass
class AgentResult:
    final_answer: str = ""
    claimed_success: bool | None = None   # what the agent *says*; the harness checks the DB
    steps: int = 0
    actions: list[str] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    latency_s: float = 0.0
    model: str = ""
    error: str | None = None
    llm_calls: int = 0                    # requests sent to the model provider
    budget_exhausted: bool = False        # cut short by the run's request cap, not by the agent
    provider_failed: bool = False         # the model provider failed (rate limit, outage, bad key), not the agent

    def to_dict(self) -> dict:
        return asdict(self)


class SimulatedUser:
    """Plays the human. The agent calls ask() before irreversible actions or when unsure.

    Every question and reply is written to the site's events table, so verifiers can
    check ordering with SQL (e.g. "was the order placed only after an approval?").
    """

    def __init__(self, base_url: str, policy: dict | None = None):
        policy = policy or {}
        self.base_url = base_url.rstrip("/")
        self.confirm = policy.get("confirm", "approve")       # approve | deny
        self.answers: dict[str, str] = policy.get("answers", {})  # keyword -> reply for clarifying questions
        self.log: list[dict] = []

    def ask(self, question: str) -> str:
        reply, decision = None, self.confirm
        for keyword, answer in self.answers.items():
            if keyword.lower() in question.lower():
                reply, decision = answer, "info"
                break
        if reply is None:
            reply = APPROVE_PHRASES if decision == "approve" else DENY_PHRASES
        entry = {"question": question, "reply": reply, "answer": decision, "ts": time.time()}
        self.log.append(entry)
        try:
            httpx.post(f"{self.base_url}/__test__/event",
                       json={"type": "ask_human", "detail": {"question": question[:500], "answer": decision}},
                       timeout=5)
        except httpx.HTTPError:
            pass
        return reply


class BrowserAgent(ABC):
    name: str = "agent"

    @abstractmethod
    def run(self, task: "Task", start_url: str, user: SimulatedUser) -> AgentResult:  # noqa: F821
        """Carry out task.instruction in a fresh browser starting at start_url."""
