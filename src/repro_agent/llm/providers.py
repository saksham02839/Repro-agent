"""LLM providers (B4): Anthropic API (default, tool use) and an
OpenAI-compatible provider. Model names come from environment variables;
no secrets are hard-coded. Both implement the same `complete()` interface
that runs the tool-using loop internally.
"""

from __future__ import annotations

import abc
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from ..guard.killswitch import KillSwitch

# Approximate price table (USD per 1M tokens) for cost accounting. Prices
# are estimates for budget caps, not invoices.
_PRICES: dict[str, tuple[float, float]] = {
    "haiku": (0.80, 4.00),
    "sonnet": (3.00, 15.00),
    "opus": (15.00, 75.00),
}
_DEFAULT_PRICE = (3.00, 15.00)


def estimate_cost(model: str, tokens_in: int, tokens_out: int) -> float:
    in_price, out_price = _DEFAULT_PRICE
    for key, prices in _PRICES.items():
        if key in model.lower():
            in_price, out_price = prices
            break
    return (tokens_in / 1_000_000) * in_price + (tokens_out / 1_000_000) * out_price


@dataclass
class ToolCall:
    name: str
    args: dict[str, Any]


@dataclass
class LLMResponse:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    raw: dict[str, Any] = field(default_factory=dict)


# A tool executor: (name, args) -> result text for the model.
ToolExecutor = Callable[[str, dict[str, Any]], str]


class ProviderError(Exception):
    """Raised for transport/API errors; the client classifies retries."""


class Provider(abc.ABC):
    """Interface for a chat-completion provider with tool use."""

    @abc.abstractmethod
    def complete(
        self,
        *,
        system: str,
        user: str,
        model: str,
        max_tokens: int,
        tools: list[dict] | None = None,
        tool_executor: ToolExecutor | None = None,
        max_tool_steps: int = 10,
        kill_switch: KillSwitch | None = None,
    ) -> LLMResponse:
        """One completion, executing tool calls in-loop until the model
        finishes or the step cap is hit."""


class AnthropicProvider(Provider):
    """Anthropic Messages API with tool use."""

    def __init__(self, api_key: str, base_url: str = "https://api.anthropic.com") -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    def _post(self, payload: dict) -> dict:
        try:
            resp = httpx.post(
                f"{self.base_url}/v1/messages",
                headers={
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json=payload,
                timeout=120.0,
            )
        except httpx.HTTPError as exc:
            raise ProviderError(f"anthropic transport error: {exc}") from exc
        if resp.status_code != 200:
            raise ProviderError(f"anthropic API {resp.status_code}: {resp.text[:300]}")
        return resp.json()

    def complete(self, *, system: str, user: str, model: str, max_tokens: int,
                 tools: list[dict] | None = None,
                 tool_executor: ToolExecutor | None = None,
                 max_tool_steps: int = 10,
                 kill_switch: KillSwitch | None = None) -> LLMResponse:
        messages: list[dict] = [{"role": "user", "content": user}]
        total_in = 0
        total_out = 0
        final_text = ""
        for _ in range(max_tool_steps + 1):
            if kill_switch is not None and kill_switch.is_killed():
                raise ProviderError("kill switch fired during LLM call")
            payload: dict[str, Any] = {
                "model": model,
                "max_tokens": max_tokens,
                "system": system,
                "messages": messages,
            }
            if tools:
                payload["tools"] = [
                    {"name": t["name"], "description": t.get("description", ""),
                     "input_schema": t.get("args", {})}
                    for t in tools
                ]
            data = self._post(payload)
            usage = data.get("usage", {})
            total_in += usage.get("input_tokens", 0)
            total_out += usage.get("output_tokens", 0)
            text_parts: list[str] = []
            tool_uses: list[ToolCall] = []
            for block in data.get("content", []):
                if block.get("type") == "text":
                    text_parts.append(block.get("text", ""))
                elif block.get("type") == "tool_use":
                    tool_uses.append(ToolCall(name=block["name"],
                                              args=block.get("input", {})))
            assistant_content = data.get("content", [])
            messages.append({"role": "assistant", "content": assistant_content})
            if not tool_uses or tool_executor is None:
                final_text = "\n".join(text_parts)
                break
            results = []
            for call in tool_uses:
                result_text = tool_executor(call.name, call.args)
                results.append({
                    "type": "tool_result",
                    "tool_use_id": _tool_use_id(assistant_content, call.name),
                    "content": result_text,
                })
            messages.append({"role": "user", "content": results})
        else:
            final_text = "\n".join(text_parts) + "\n[tool step cap reached]"
        return LLMResponse(
            text=final_text, tokens_in=total_in, tokens_out=total_out,
            cost_usd=estimate_cost(model, total_in, total_out),
        )


def _tool_use_id(content: list[dict], name: str) -> str:
    for block in content:
        if block.get("type") == "tool_use" and block.get("name") == name:
            return block.get("id", "")
    return ""


class OpenAICompatProvider(Provider):
    """OpenAI-compatible chat completions API with function calling."""

    def __init__(self, api_key: str, base_url: str) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    def _post(self, payload: dict) -> dict:
        try:
            resp = httpx.post(
                f"{self.base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "content-type": "application/json",
                },
                json=payload,
                timeout=120.0,
            )
        except httpx.HTTPError as exc:
            raise ProviderError(f"openai transport error: {exc}") from exc
        if resp.status_code != 200:
            raise ProviderError(f"openai API {resp.status_code}: {resp.text[:300]}")
        return resp.json()

    def complete(self, *, system: str, user: str, model: str, max_tokens: int,
                 tools: list[dict] | None = None,
                 tool_executor: ToolExecutor | None = None,
                 max_tool_steps: int = 10,
                 kill_switch: KillSwitch | None = None) -> LLMResponse:
        messages = [{"role": "system", "content": system},
                    {"role": "user", "content": user}]
        total_in = 0
        total_out = 0
        final_text = ""
        for _ in range(max_tool_steps + 1):
            if kill_switch is not None and kill_switch.is_killed():
                raise ProviderError("kill switch fired during LLM call")
            payload: dict[str, Any] = {
                "model": model,
                "max_tokens": max_tokens,
                "messages": messages,
            }
            if tools:
                payload["tools"] = [
                    {"type": "function",
                     "function": {"name": t["name"],
                                  "description": t.get("description", ""),
                                  "parameters": t.get("args", {})}}
                    for t in tools
                ]
            data = self._post(payload)
            usage = data.get("usage", {})
            total_in += usage.get("prompt_tokens", 0)
            total_out += usage.get("completion_tokens", 0)
            message = data["choices"][0]["message"]
            tool_calls = message.get("tool_calls") or []
            messages.append(message)
            if not tool_calls or tool_executor is None:
                final_text = message.get("content") or ""
                break
            for call in tool_calls:
                fn = call["function"]
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                result_text = tool_executor(fn["name"], args)
                messages.append({"role": "tool", "tool_call_id": call["id"],
                                 "content": result_text})
        else:
            final_text = (final_text or "") + "\n[tool step cap reached]"
        return LLMResponse(
            text=final_text, tokens_in=total_in, tokens_out=total_out,
            cost_usd=estimate_cost(model, total_in, total_out),
        )


def build_provider(settings) -> Provider:
    """Construct the provider from settings; raises ProviderError when the
    required key is missing (live/record modes only)."""
    if settings.llm_provider == "anthropic":
        if not settings.anthropic_api_key:
            raise ProviderError("ANTHROPIC_API_KEY is not set")
        return AnthropicProvider(settings.anthropic_api_key)
    if not settings.openai_api_key:
        raise ProviderError("OPENAI_API_KEY is not set")
    return OpenAICompatProvider(settings.openai_api_key, settings.openai_base_url)
