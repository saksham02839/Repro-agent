"""LLM client (B4).

Modes: live, record (also saves real responses to llm_cassettes/), replay
(reads them), off (no LLM at all — the pipeline uses labelled
deterministic fallbacks). Every structured output is validated with
pydantic; invalid output is retried once, then the role abstains (returns
None) instead of guessing.

The kill switch is checked before every call; every call is charged to the
budget and written to the audit log.
"""

from __future__ import annotations

import json
import re
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from ..audit.log import AuditLog
from ..config import Settings
from ..guard.budget import Budget
from ..guard.killswitch import KillSwitch
from .cassette import CassetteStore
from .providers import LLMResponse, Provider, ProviderError, ToolExecutor, build_provider
from .roles import RoleSpec, model_for

T = TypeVar("T", bound=BaseModel)


class LLMClient:
    """Provider-agnostic client with mode handling and validation."""

    def __init__(
        self,
        settings: Settings,
        budget: Budget,
        kill_switch: KillSwitch,
        audit: AuditLog,
        cassette_store: CassetteStore,
        provider: Provider | None = None,
    ) -> None:
        self.settings = settings
        self.budget = budget
        self.kill_switch = kill_switch
        self.audit = audit
        self.cassettes = cassette_store
        self._provider = provider

    @property
    def mode(self) -> str:
        return self.settings.llm_mode

    def _get_provider(self) -> Provider:
        if self._provider is None:
            self._provider = build_provider(self.settings)
        return self._provider

    def _cassette_key(self, role: RoleSpec, inputs: dict[str, Any]) -> str:
        return CassetteStore.key(role.name, role.prompt_version, inputs)

    def _audit(self, run_id: str, phase: str, event: str, **kw) -> None:
        self.audit.append(run_id=run_id, phase=phase, actor="agent",
                          event=event, **kw)

    # ------------------------------------------------------------------
    # Structured (non-tool) calls
    # ------------------------------------------------------------------

    def structured(
        self,
        role: RoleSpec,
        schema: type[T],
        inputs: dict[str, Any],
        system: str,
        user: str,
        run_id: str = "",
        phase: str = "",
    ) -> T | None:
        """Call the role and validate the output against `schema`.

        Returns the validated model, or None when the mode is off, the
        cassette is missing, validation fails twice, or a cap is hit —
        the caller must abstain honestly in those cases.
        """
        if self.kill_switch.is_killed():
            return None
        key = self._cassette_key(role, inputs)

        if self.mode == "off":
            self._audit(run_id, phase, "llm_skipped",
                        result_summary="llm_mode=off", decision="allow")
            return None

        if self.mode == "replay":
            cached = self.cassettes.load(key)
            if cached is None:
                self._audit(run_id, phase, "llm_replay_missing",
                            tool=role.name, decision="abstain",
                            result_summary=f"no cassette for {key[:12]}")
                return None
            response = cached["response"]
            self._audit(run_id, phase, "llm_replay", tool=role.name,
                        tokens=response.get("tokens_in", 0)
                        + response.get("tokens_out", 0),
                        result_summary="replay", decision="allow")
            # Replay has no provider to retry with: validate once, abstain
            # on invalid recorded output (the recorder should have caught
            # it, but we never trust the cassette blindly).
            parsed = _extract_json(response.get("text", ""))
            if parsed is None:
                return None
            try:
                return schema.model_validate(parsed)
            except ValidationError:
                self._audit(run_id, phase, "llm_replay_invalid",
                            tool=role.name, decision="abstain")
                return None

        # live / record
        provider = self._get_provider()
        model = model_for(self.settings, role)
        try:
            response = provider.complete(
                system=system, user=user, model=model,
                max_tokens=role.max_tokens, kill_switch=self.kill_switch,
            )
        except ProviderError as exc:
            self._audit(run_id, phase, "llm_error", tool=role.name,
                        result_summary=str(exc), decision="abstain")
            return None
        self.budget.charge_llm(response.tokens_in, response.tokens_out,
                               response.cost_usd)
        if self.mode == "record":
            self.cassettes.save(key, role.name, role.prompt_version, inputs,
                                {"text": response.text,
                                 "tokens_in": response.tokens_in,
                                 "tokens_out": response.tokens_out,
                                 "cost_usd": response.cost_usd})
        self._audit(run_id, phase, "llm_call", tool=role.name,
                    tokens=response.tokens_in + response.tokens_out,
                    cost_usd=response.cost_usd,
                    result_summary=response.text[:200], decision="allow")
        return self._validate_with_retry(
            schema, response, provider, system, user, model, role,
            run_id, phase)

    def _validate_with_retry(self, schema, response, provider, system, user,
                             model, role, run_id, phase) -> T | None:
        """Validate; on invalid output, retry the provider ONCE with a
        correction instruction, then abstain."""
        parsed = _extract_json(response.text)
        if parsed is not None:
            try:
                return schema.model_validate(parsed)
            except ValidationError:
                pass
        # One genuine retry with an explicit correction request.
        retry_user = (
            f"{user}\n\nYour previous response could not be parsed as the "
            "required JSON schema. Reply with ONLY a valid JSON object "
            "matching the schema — no prose, no code fences."
        )
        try:
            retry = provider.complete(
                system=system, user=retry_user, model=model,
                max_tokens=role.max_tokens, kill_switch=self.kill_switch,
            )
        except ProviderError:
            retry = None
        if retry is not None:
            self.budget.charge_llm(retry.tokens_in, retry.tokens_out,
                                   retry.cost_usd)
            if self.mode == "record":
                self.cassettes.save(
                    self._cassette_key(role, {"retry": True}), role.name,
                    role.prompt_version, {"retry": True},
                    {"text": retry.text,
                     "tokens_in": retry.tokens_in,
                     "tokens_out": retry.tokens_out,
                     "cost_usd": retry.cost_usd})
            parsed = _extract_json(retry.text)
            if parsed is not None:
                try:
                    return schema.model_validate(parsed)
                except ValidationError:
                    pass
        self._audit(run_id, phase, "llm_invalid_output", tool=role.name,
                    result_summary=response.text[:200], decision="abstain")
        return None

    # ------------------------------------------------------------------
    # Tool-using loop
    # ------------------------------------------------------------------

    def tool_loop(
        self,
        role: RoleSpec,
        tools: list[dict],
        inputs: dict[str, Any],
        system: str,
        user: str,
        executor: ToolExecutor,
        max_steps: int | None = None,
        run_id: str = "",
        phase: str = "",
    ) -> LLMResponse | None:
        if max_steps is None:
            max_steps = self.settings.budget_max_steps_diagnose
        """Run the diagnose-style tool loop. Returns the final response.

        Replay mode executes the recorded tool calls against the live
        executor (the tools are deterministic code, so the replay is a real
        run of the same actions); live/record call the provider.
        """
        if self.kill_switch.is_killed():
            return None
        key = self._cassette_key(role, inputs)
        model = model_for(self.settings, role)

        if self.mode == "off":
            self._audit(run_id, phase, "llm_skipped",
                        result_summary="llm_mode=off", decision="allow")
            return None

        if self.mode == "replay":
            cached = self.cassettes.load(key)
            if cached is None:
                self._audit(run_id, phase, "llm_replay_missing",
                            tool=role.name, decision="abstain",
                            result_summary=f"no cassette for {key[:12]}")
                return None
            return self._replay_tool_loop(cached, executor, run_id, phase)

        provider = self._get_provider()
        try:
            response = provider.complete(
                system=system, user=user, model=model,
                max_tokens=role.max_tokens, tools=tools,
                tool_executor=executor, max_tool_steps=max_steps,
                kill_switch=self.kill_switch,
            )
        except ProviderError as exc:
            self._audit(run_id, phase, "llm_error", tool=role.name,
                        result_summary=str(exc), decision="abstain")
            return None
        self.budget.charge_llm(response.tokens_in, response.tokens_out,
                               response.cost_usd)
        if self.mode == "record":
            self.cassettes.save(key, role.name, role.prompt_version, inputs,
                                {"text": response.text,
                                 "tool_calls": [
                                     {"name": c.name, "args": c.args}
                                     for c in response.tool_calls],
                                 "tokens_in": response.tokens_in,
                                 "tokens_out": response.tokens_out,
                                 "cost_usd": response.cost_usd})
        self._audit(run_id, phase, "llm_tool_loop", tool=role.name,
                    tokens=response.tokens_in + response.tokens_out,
                    cost_usd=response.cost_usd,
                    result_summary=response.text[:200], decision="allow")
        return response

    def _replay_tool_loop(self, cached: dict, executor: ToolExecutor,
                          run_id: str, phase: str) -> LLMResponse:
        """Replay a recorded tool loop: re-execute the recorded tool calls."""
        text = cached.get("response", {}).get("text", "")
        tool_calls = cached.get("response", {}).get("tool_calls", [])
        for call in tool_calls:
            result = executor(call["name"], call.get("args", {}))
            self._audit(run_id, phase, "tool_call_replayed",
                        tool=call["name"],
                        result_summary=result[:200], decision="allow")
        return LLMResponse(text=text,
                           tokens_in=cached.get("response", {}).get("tokens_in", 0),
                           tokens_out=cached.get("response", {}).get("tokens_out", 0),
                           cost_usd=cached.get("response", {}).get("cost_usd", 0.0))


def _extract_json(text: str) -> Any | None:
    """Best-effort JSON extraction from a model response."""
    if not text:
        return None
    # Direct JSON document.
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # First fenced ```json block.
    match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError:
            pass
    # First {...} spanning the whole tail.
    start = text.find("{")
    if start != -1:
        try:
            return json.loads(text[start:])
        except json.JSONDecodeError:
            return None
    return None
