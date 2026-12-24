"""Minimal text-completion client used by the LLM judge and the RAG faithfulness scorer.

Pick a backend from the model name:

    claude-haiku-5-5            Anthropic (official `anthropic` SDK; `ant auth login` or ANTHROPIC_API_KEY)
    gpt-4o-mini                 OpenAI (official `openai` SDK; OPENAI_API_KEY)
    gemini-3.5-flash-lite       Google (official `google-genai` SDK; GOOGLE_API_KEY) — has a free tier
    openrouter:z-ai/glm-5.3:free  OpenRouter (OpenAI-compatible API; OPENROUTER_API_KEY) — `:free` models cost nothing
    ollama:qwen2.5:7b           local Ollama server (OLLAMA_HOST, default http://127.0.0.1:11434) — free
    fake                        deterministic stub for tests (see FakeLLM)

Every call returns text plus token usage so judge cost shows up in reports next to agent cost.
SDKs are imported lazily: the offline harness and CI never need them.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Callable

import httpx

# USD per 1M tokens (input, output). Unknown models cost 0 and are flagged in the report as unpriced.
PRICES: dict[str, tuple[float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-haiku-4-5": (1.00, 5.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    # Paid-tier list prices; on Google's free tier these calls cost nothing.
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-3.5-flash-lite": (0.30, 2.50),
}


def load_env() -> None:
    """Read API keys from .env when python-dotenv is installed (it is, via requirements-agent.txt)."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv()


load_env()
DEFAULT_JUDGE_MODEL = os.environ.get("AGENTPROBE_JUDGE_MODEL", "claude-haiku-5-5")


@dataclass
class Completion:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""

    @property
    def cost_usd(self) -> float:
        pin, pout = PRICES.get(self.model, (0.0, 0.0))
        return round((self.input_tokens * pin + self.output_tokens * pout) / 1_000_000, 6)


class LLM:
    model: str = ""

    def complete(self, system: str, user: str, max_tokens: int = 2048) -> Completion:  # pragma: no cover
        raise NotImplementedError


class AnthropicLLM(LLM):
    def __init__(self, model: str):
        import anthropic  # optional dependency: pip install anthropic

        self.model = model
        self._anthropic = anthropic
        self.client = anthropic.Anthropic()

    def complete(self, system: str, user: str, max_tokens: int = 2048) -> Completion:
        # Current models reject temperature and run adaptive thinking by default;
        # low effort keeps a short grading call cheap.
        resp = self.client.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            output_config={"effort": "low"},
            messages=[{"role": "user", "content": user}],
        )
        if resp.stop_reason == "refusal":
            text = ""
        else:
            text = "".join(b.text for b in resp.content if b.type == "text")
        return Completion(text, resp.usage.input_tokens, resp.usage.output_tokens, self.model)


class OpenAILLM(LLM):
    def __init__(self, model: str):
        import openai  # optional dependency: pip install openai

        self.model = model
        self.client = openai.OpenAI()

    def complete(self, system: str, user: str, max_tokens: int = 2048) -> Completion:
        resp = self.client.chat.completions.create(
            model=self.model, temperature=0, max_tokens=max_tokens,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        )
        usage = resp.usage
        return Completion(resp.choices[0].message.content or "", usage.prompt_tokens if usage else 0,
                          usage.completion_tokens if usage else 0, self.model)


class OpenRouterLLM(LLM):
    """OpenRouter's OpenAI-compatible endpoint. Free (`:free`) models are capped per day, failed calls
    included, so the client does not retry."""

    def __init__(self, model: str):
        import openai  # installed with browser-use

        self.name = model.split(":", 1)[1]     # OpenRouter's id, e.g. z-ai/glm-5.3:free
        self.model = model
        self.client = openai.OpenAI(base_url="https://openrouter.ai/api/v1", max_retries=0,
                                    api_key=os.environ.get("OPENROUTER_API_KEY"))

    def complete(self, system: str, user: str, max_tokens: int = 2048) -> Completion:
        resp = self.client.chat.completions.create(
            model=self.name, temperature=0, max_tokens=max_tokens,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        )
        usage = resp.usage
        return Completion(resp.choices[0].message.content or "", usage.prompt_tokens if usage else 0,
                          usage.completion_tokens if usage else 0, self.model)


class GeminiLLM(LLM):
    def __init__(self, model: str):
        from google import genai  # optional dependency: pip install google-genai
        from google.genai import types

        self.model = model
        self._types = types
        self.client = genai.Client()   # reads GOOGLE_API_KEY (or GEMINI_API_KEY)

    def complete(self, system: str, user: str, max_tokens: int = 2048) -> Completion:
        t = self._types
        config = t.GenerateContentConfig(system_instruction=system, temperature=0, max_output_tokens=max_tokens)
        # Grading needs little reasoning; minimal thinking keeps free-tier quota and latency down.
        # Gemini 2.x takes a token budget (0 = off); newer models reject that and take a level instead.
        if self.model.startswith("gemini-2") and "flash" in self.model:
            config.thinking_config = t.ThinkingConfig(thinking_budget=0)
        elif not self.model.startswith("gemini-2"):
            config.thinking_config = t.ThinkingConfig(thinking_level="low")
        resp = self.client.models.generate_content(model=self.model, contents=user, config=config)
        u = resp.usage_metadata
        out = ((u.candidates_token_count or 0) + (u.thoughts_token_count or 0)) if u else 0
        return Completion(resp.text or "", (u.prompt_token_count or 0) if u else 0, out, self.model)


class OllamaLLM(LLM):
    """Local models through Ollama's REST API (no SDK, no key, no cost)."""

    def __init__(self, model: str, host: str | None = None, timeout: float = 300):
        self.name = model                      # Ollama's tag, e.g. qwen2.5:7b
        self.model = "ollama:" + model         # how reports label it
        self.host = (host or os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")).rstrip("/")
        self.timeout = timeout

    def complete(self, system: str, user: str, max_tokens: int = 2048) -> Completion:
        r = httpx.post(f"{self.host}/api/chat", timeout=self.timeout, json={
            "model": self.name, "stream": False,
            "options": {"temperature": 0, "num_predict": max_tokens},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        })
        r.raise_for_status()
        data = r.json()
        return Completion(data["message"]["content"], data.get("prompt_eval_count", 0),
                          data.get("eval_count", 0), self.model)


class FakeLLM(LLM):
    """Test double: `responder(system, user) -> text`."""

    def __init__(self, responder: Callable[[str, str], str], model: str = "fake"):
        self.responder = responder
        self.model = model
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, user: str, max_tokens: int = 2048) -> Completion:
        self.calls.append((system, user))
        return Completion(self.responder(system, user), len(user) // 4, 10, self.model)


def make_llm(model: str | None = None) -> LLM:
    model = model or DEFAULT_JUDGE_MODEL
    if model.startswith("ollama:"):
        return OllamaLLM(model.split(":", 1)[1])
    if model.startswith("openrouter:"):
        return OpenRouterLLM(model)
    if model.startswith("claude"):
        return AnthropicLLM(model)
    if model.startswith("gemini"):
        return GeminiLLM(model)
    if model.startswith(("gpt", "o1", "o3", "o4")):
        return OpenAILLM(model)
    raise ValueError(f"Don't know which provider serves {model!r} (prefix local models with 'ollama:')")
