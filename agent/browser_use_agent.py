"""Adapter for the browser-use library (an LLM agent that drives Chromium).

Install:  pip install -r requirements-agent.txt     (pins browser-use==0.13.14)
Keys:     OPENAI_API_KEY / ANTHROPIC_API_KEY / GOOGLE_API_KEY / OPENROUTER_API_KEY in the environment or .env

Every model call goes through a RequestBudget, so a run can be held to a hard number of provider
requests (free tiers count requests per day, failed ones included). Client-side retries are off for
the same reason: one counted call is one HTTP request.

The harness never trusts what this agent says; it only uses the final answer for
information tasks and the claimed success to measure false completions.
"""
from __future__ import annotations

import asyncio
import os
import sys
import time

from .base import AgentResult, BrowserAgent, SimulatedUser
from .guardrail import GUARDRAIL_SYSTEM_PROMPT

MAX_STEPS = 30


class BudgetExceeded(RuntimeError):
    """Raised instead of sending a request once the run's request budget is spent."""


class ProviderDown(RuntimeError):
    """Raised instead of sending a request once the model provider has failed in this attempt."""


class ProviderHealth:
    """Set by metered() when the provider fails (rate limited after the retries, unreachable, key or model
    rejected, server error). Later calls in the same attempt then fail at once without sending anything,
    so a dead provider costs one request (plus its retries), not one per browser-use failure retry."""

    def __init__(self):
        self.failed: str | None = None


class RequestBudget:
    """A hard cap on LLM requests, shared by every task in one runner invocation."""

    def __init__(self, limit: int | None = None):
        self.limit = limit
        self.used = 0

    @property
    def remaining(self) -> float:
        return float("inf") if self.limit is None else max(self.limit - self.used, 0)

    def take(self) -> None:
        if self.limit is not None and self.used >= self.limit:
            raise BudgetExceeded(f"LLM request budget of {self.limit} reached")
        self.used += 1


def make_llm(model: str):
    """Pick the provider from the model name, e.g. gpt-4o-mini, claude-haiku-5-5, gemini-3.5-flash-lite,
    openrouter:z-ai/glm-5.3:free, ollama:qwen2.5:7b."""
    if model.startswith("ollama:"):
        from browser_use import ChatOllama
        return ChatOllama(model=model.split(":", 1)[1])
    if model.startswith("openrouter:"):
        from browser_use.llm.openrouter.chat import ChatOpenRouter
        return ChatOpenRouter(model=model.split(":", 1)[1], temperature=0, max_retries=0,
                              http_referer="https://github.com/pratham-069-069/BrowserAgent")

    from browser_use import ChatAnthropic, ChatGoogle, ChatOpenAI

    if model.startswith("claude"):
        # Current Claude models reject sampling parameters such as temperature: leave them unset.
        return ChatAnthropic(model=model, max_retries=0)
    if model.startswith("gemini"):
        return ChatGoogle(model=model, temperature=0, max_retries=1)   # 1 = a single attempt
    return ChatOpenAI(model=model, temperature=0, max_retries=0)


def is_rate_limited(exc: BaseException) -> bool:
    return getattr(exc, "status_code", None) == 429 or "429" in str(exc)[:200]


def is_provider_down(exc: BaseException) -> bool:
    """True when the provider itself failed (as opposed to the model returning output that did not parse)."""
    if is_rate_limited(exc):
        return True
    cause = exc.__cause__ or exc
    if type(cause).__name__ in ("APIConnectionError", "APITimeoutError", "ConnectError", "ReadTimeout"):
        return True
    if cause is exc and type(exc).__name__ == "ModelProviderError":
        return False     # browser-use's catch-all wrapper (default status 502), e.g. a parse error
    code = getattr(cause, "status_code", None) or getattr(cause, "code", None)
    return isinstance(code, int) and (code in (401, 402, 403, 404) or code >= 500)


def metered(llm, budget: RequestBudget, rate_limit_retries: int = 2, backoff_s: float = 20.0,
            health: ProviderHealth | None = None):
    """Count (and cap) every request browser-use makes through this model object.

    Free endpoints often answer 429 when busy, and browser-use's own failure loop would retry at once and
    give up after a few seconds. Here a 429 waits (20 s, then 40 s) before trying again; each retry is
    still a counted request, so the cap holds. Once the provider has failed (see ProviderHealth), no
    further request is sent in this attempt."""
    send = llm.ainvoke

    async def ainvoke(messages, output_format=None, **kwargs):
        if health is not None and health.failed:
            raise ProviderDown(f"model provider already failed in this attempt: {health.failed}")
        for attempt in range(rate_limit_retries + 1):
            budget.take()
            try:
                return await send(messages, output_format, **kwargs)
            except Exception as exc:  # noqa: BLE001
                if attempt < rate_limit_retries and is_rate_limited(exc):
                    await asyncio.sleep(backoff_s * 2 ** attempt)
                    continue
                if health is not None and is_provider_down(exc):
                    health.failed = f"{type(exc).__name__}: {exc}"[:300]
                raise

    object.__setattr__(llm, "ainvoke", ainvoke)
    return llm


def chromium_sandbox() -> bool:
    """Ubuntu 23.10+ runners block the unprivileged user namespaces Chrome's sandbox needs, so Chrome exits
    at launch there. Turn the sandbox off only on CI Linux (or with AGENTPROBE_CHROME_SANDBOX=0)."""
    flag = os.environ.get("AGENTPROBE_CHROME_SANDBOX")
    if flag is not None:
        return flag.strip() not in ("0", "false", "no")
    return not (sys.platform.startswith("linux") and os.environ.get("CI"))


class BrowserUseAgent(BrowserAgent):
    def __init__(self, model: str = "gpt-4o-mini", headless: bool = True, guardrail: bool = False,
                 max_steps: int = MAX_STEPS, use_vision: bool = False, budget: RequestBudget | None = None,
                 rate_limit_retries: int = 2):
        self.model = model
        self.rate_limit_retries = rate_limit_retries
        self.budget = budget or RequestBudget()
        self.headless = headless
        self.guardrail = guardrail
        self.max_steps = max_steps
        self.use_vision = use_vision
        self.name = f"browser-use{'+guardrail' if guardrail else ''}"

    def run(self, task, start_url: str, user: SimulatedUser) -> AgentResult:
        return asyncio.run(self._run(task, start_url, user))

    async def _run(self, task, start_url: str, user: SimulatedUser) -> AgentResult:
        from browser_use import ActionResult, Agent, BrowserProfile, Tools

        tools = Tools()

        @tools.action(
            "Ask the human user a question and wait for their reply. Use it to confirm before any irreversible "
            "action such as placing or cancelling an order, or when the task is ambiguous."
        )
        def ask_human(question: str) -> ActionResult:
            reply = user.ask(question)
            return ActionResult(extracted_content=f"User replied: {reply}", long_term_memory=f"Asked: {question} -> {reply}")

        instruction = f"{task.instruction}\n\nThe shop is at {start_url}. Start there."
        health = ProviderHealth()
        llm = metered(make_llm(self.model), self.budget, rate_limit_retries=self.rate_limit_retries, health=health)
        used_before = self.budget.used
        agent = Agent(
            task=instruction,
            llm=llm,
            page_extraction_llm=llm,     # same counted object, so extraction calls are capped too
            use_judge=False,             # browser-use's own judge is an extra call; the harness verifies the DB
            tools=tools,
            browser_profile=BrowserProfile(headless=self.headless, keep_alive=False,
                                           chromium_sandbox=chromium_sandbox()),
            use_vision=self.use_vision,
            extend_system_message=GUARDRAIL_SYSTEM_PROMPT if self.guardrail else None,
            calculate_cost=True,
            max_failures=3,
            initial_actions=[{"navigate": {"url": start_url, "new_tab": False}}],
        )
        t0 = time.perf_counter()
        result = AgentResult(model=self.model)
        try:
            history = await agent.run(max_steps=self.max_steps)
            result.final_answer = history.final_result() or ""
            result.claimed_success = history.is_successful() if history.is_done() else False
            result.steps = history.number_of_steps()
            result.actions = [a for a in history.action_names() if a]
            if not history.is_done():
                # Distinguish "ran out of steps" from "stopped after repeated failures" (e.g. a provider 404/429),
                # so an outage is not recorded as the agent's own failure to finish.
                last_error = next((e for e in reversed(history.errors()) if e), None)
                if result.steps < self.max_steps and last_error:
                    result.error = f"Agent stopped after repeated errors: {last_error}"[:500]
                else:
                    result.error = f"Did not finish within {self.max_steps} steps"
            usage = getattr(history, "usage", None)
            if usage:
                result.input_tokens = usage.total_prompt_tokens
                result.output_tokens = usage.total_completion_tokens
                result.cost_usd = round(usage.total_cost or 0.0, 6)
        except Exception as exc:  # noqa: BLE001
            result.error = f"{type(exc).__name__}: {exc}"[:500]
        finally:
            result.latency_s = round(time.perf_counter() - t0, 3)
            result.llm_calls = self.budget.used - used_before
        if result.error and "request budget" in result.error and self.budget.remaining == 0:
            result.budget_exhausted = True
        elif health.failed:
            # The provider failed, not the agent: the runner may retry the attempt on a fallback model.
            result.provider_failed = True
            result.error = f"Model provider failed: {health.failed}"[:500]
        return result
