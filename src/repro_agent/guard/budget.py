"""Hard budgets per incident (B7.7).

The budget tracks step counts, LLM calls, tokens, cost, wall clock, log bytes
and fuzz time, and refuses further work once any cap is hit. Exceeding a cap
does not crash silently: the caller receives BudgetExceeded and the incident
transitions to an honest abstain/failure status.
"""

from __future__ import annotations

import time

from pydantic import BaseModel

from ..config import Settings


class BudgetExceeded(Exception):
    """Raised when a hard cap is hit. Carries the reason for the report."""

    def __init__(self, resource: str, used: float, cap: float) -> None:
        super().__init__(f"budget exceeded: {resource} {used} > cap {cap}")
        self.resource = resource
        self.used = used
        self.cap = cap


class Budget:
    """Mutable per-incident counters with hard caps."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.steps = 0
        self.oracle_calls = 0
        self.llm_calls = 0
        self.tokens_in = 0
        self.tokens_out = 0
        self.cost_usd = 0.0
        self.log_bytes = 0
        self.fuzz_seconds = 0.0
        self._started = time.monotonic()

    def wall_clock_s(self) -> float:
        return time.monotonic() - self._started

    def charge_llm(self, tokens_in: int, tokens_out: int, cost_usd: float) -> None:
        """Account for one LLM call; raises if a cap is breached.

        Caps are checked *before* the counters move: a call the budget
        refuses is not consumed.
        """
        projected_calls = self.llm_calls + 1
        projected_tokens = self.tokens_in + self.tokens_out + tokens_in + tokens_out
        projected_cost = self.cost_usd + cost_usd
        self._check("llm_calls", projected_calls, self.settings.budget_max_llm_calls)
        self._check("tokens", projected_tokens, self.settings.budget_max_tokens)
        self._check("cost_usd", projected_cost, self.settings.budget_max_cost_usd)
        self._check("wall_clock_s", self.wall_clock_s(), self.settings.budget_max_wall_clock_sec)
        self.llm_calls += 1
        self.tokens_in += tokens_in
        self.tokens_out += tokens_out
        self.cost_usd += cost_usd

    def charge_step(self) -> None:
        self._check("diagnose_steps", self.steps + 1, self.settings.budget_max_steps_diagnose)
        self.steps += 1

    def charge_oracle(self) -> None:
        """Count one ddmin/bisect oracle call against its own cap."""
        self.oracle_calls += 1
        self._check("oracle_calls", self.oracle_calls,
                    self.settings.budget_max_oracle_calls)

    def charge_log(self, n_bytes: int) -> None:
        self.log_bytes += n_bytes
        self._check("log_bytes", self.log_bytes, self.settings.budget_max_log_bytes)

    def charge_fuzz(self, seconds: float) -> None:
        self.fuzz_seconds += seconds
        self._check("fuzz_seconds", self.fuzz_seconds, self.settings.budget_fuzz_seconds)

    def _check(self, resource: str, used: float, cap: float) -> None:
        if used > cap:
            raise BudgetExceeded(resource, used, cap)

    def summary(self) -> dict[str, float]:
        """Serialisable snapshot for the trace and metrics."""
        return {
            "steps": self.steps,
            "oracle_calls": self.oracle_calls,
            "llm_calls": self.llm_calls,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "cost_usd": round(self.cost_usd, 6),
            "log_bytes": self.log_bytes,
            "fuzz_seconds": round(self.fuzz_seconds, 3),
            "wall_clock_s": round(self.wall_clock_s(), 3),
        }


class BudgetSnapshot(BaseModel):
    """Typed snapshot used in traces."""

    steps: int = 0
    oracle_calls: int = 0
    llm_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    log_bytes: int = 0
    fuzz_seconds: float = 0.0
    wall_clock_s: float = 0.0
