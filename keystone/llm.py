"""Optional model layer.

Keystone's core is deterministic and runs with no model at all (provider 'none'), which is
what makes it private-deployable and reproducible. A model, when configured, is only used
to *propose* extra findings on text the rules could not classify with confidence. Every
proposal must cite a verbatim quote, and every number it reports must literally appear in
that quote, or it is thrown away (see `grounded_only`).

Configure with environment variables:
  KEYSTONE_LLM_PROVIDER = none | anthropic | openai | ollama   (default none)
  KEYSTONE_LLM_MODEL    = model name (e.g. a Claude Sonnet model, gpt-4o-mini, qwen2.5:14b-instruct)
  ANTHROPIC_API_KEY / OPENAI_API_KEY / OLLAMA_HOST (default http://localhost:11434)
  KEYSTONE_PRICE_IN_PER_MTOK / KEYSTONE_PRICE_OUT_PER_MTOK  (USD, for cost reporting)
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Callable, Optional

import httpx

from .schemas import ModelUse

SYSTEM_GUARD = (
    "You are a construction procurement analyst. Use ONLY the text provided. "
    "Every item you return must include a 'quote' copied verbatim from the provided text. "
    "Never invent vendors, products, model numbers, prices or values. If unsure, return fewer items. "
    "Reply with JSON only."
)


class LLM:
    def __init__(self, provider: str | None = None, model: str | None = None,
                 transport: Optional[Callable[[str, str], str]] = None):
        self.provider = (provider or os.getenv("KEYSTONE_LLM_PROVIDER", "none")).lower()
        self.model = model or os.getenv("KEYSTONE_LLM_MODEL", {
            "anthropic": "claude-sonnet-5-5", "openai": "gpt-4o-mini", "ollama": "qwen2.5:14b-instruct"}.get(self.provider, "none"))
        self._transport = transport  # for tests: fn(system, user) -> raw text
        self.usage = ModelUse(name=self.model, provider=self.provider)
        self.price_in = float(os.getenv("KEYSTONE_PRICE_IN_PER_MTOK", "0") or 0)
        self.price_out = float(os.getenv("KEYSTONE_PRICE_OUT_PER_MTOK", "0") or 0)

    @property
    def enabled(self) -> bool:
        return self._transport is not None or self.provider != "none"

    # ------------------------------------------------------------------ transport
    def _call(self, system: str, user: str) -> str:
        if self._transport is not None:
            out = self._transport(system, user)
            self._account(len(system + user) // 4, len(out) // 4)
            return out
        if self.provider == "anthropic":
            r = httpx.post("https://api.anthropic.com/v1/messages", timeout=120, headers={
                "x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01",
                "content-type": "application/json"}, json={
                "model": self.model, "max_tokens": 2000, "temperature": 0, "system": system,
                "messages": [{"role": "user", "content": user}]})
            r.raise_for_status()
            data = r.json()
            u = data.get("usage", {})
            self._account(u.get("input_tokens", 0), u.get("output_tokens", 0))
            return "".join(b.get("text", "") for b in data.get("content", []))
        if self.provider == "openai":
            base = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
            r = httpx.post(f"{base}/chat/completions", timeout=120, headers={
                "Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"}, json={
                "model": self.model, "temperature": 0, "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
            r.raise_for_status()
            data = r.json()
            u = data.get("usage", {})
            self._account(u.get("prompt_tokens", 0), u.get("completion_tokens", 0))
            return data["choices"][0]["message"]["content"]
        if self.provider == "ollama":
            host = os.getenv("OLLAMA_HOST", "http://localhost:11434")
            r = httpx.post(f"{host}/api/chat", timeout=300, json={
                "model": self.model, "stream": False, "format": "json", "options": {"temperature": 0},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
            r.raise_for_status()
            data = r.json()
            self._account(data.get("prompt_eval_count", 0), data.get("eval_count", 0))
            return data["message"]["content"]
        raise RuntimeError("LLM provider is 'none'")

    def _account(self, tin: int, tout: int) -> None:
        self.usage.calls += 1
        self.usage.input_tokens += int(tin)
        self.usage.output_tokens += int(tout)
        self.usage.est_cost_usd = round(
            self.usage.input_tokens / 1e6 * self.price_in + self.usage.output_tokens / 1e6 * self.price_out, 5)

    def json(self, user: str, system: str = SYSTEM_GUARD) -> Any:
        if not self.enabled:
            return None
        try:
            raw = self._call(system, user)
        except Exception as e:  # network/model failure must never break the deterministic result
            self.last_error = str(e)
            return None
        m = re.search(r"\{.*\}|\[.*\]", raw, re.S)
        if not m:
            return None
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            return None


def get_llm(llm: "LLM | None" = None) -> LLM:
    return llm if llm is not None else LLM()
