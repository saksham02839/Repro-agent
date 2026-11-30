"""ddmin — delta debugging (Zeller & Hildebrandt, IEEE TSE 2002).

Reduces a failing input to a minimal failing subset by alternately:

1. dropping one chunk at a time and testing the complement (a chunk that
   can be dropped without fixing the failure is removed), and
2. splitting all remaining chunks in half when no single drop reduces the
   set (increasing granularity).

Operates on lines first, then on bytes. Oracle results are cached and the
number of oracle calls is capped by the budget. The result is 1-minimal:
dropping any single remaining chunk makes the input pass.
"""

from __future__ import annotations

from collections.abc import Callable

from ..guard.budget import Budget, BudgetExceeded
from ..guard.killswitch import KillSwitch

# Oracle: takes a candidate input, returns True when it still fails.
Oracle = Callable[[str], bool]


class DdminOracle:
    """Wraps an oracle with caching, a call cap and kill-switch checks."""

    def __init__(self, oracle: Oracle, budget: Budget,
                 kill_switch: KillSwitch | None = None) -> None:
        self.oracle = oracle
        self.budget = budget
        self.kill_switch = kill_switch
        self.cache: dict[str, bool] = {}
        self.calls = 0

    def __call__(self, candidate: str) -> bool:
        if candidate in self.cache:
            return self.cache[candidate]
        if self.kill_switch is not None and self.kill_switch.is_killed():
            raise BudgetExceeded("kill_switch", 1, 0)
        self.calls += 1
        # The oracle-call cap keeps a runaway oracle from burning the
        # incident budget; charge per oracle call.
        self.budget.charge_oracle()
        result = self.oracle(candidate)
        self.cache[candidate] = result
        return result


def ddmin(
    content: str,
    oracle: DdminOracle,
    min_chunk_chars: int = 1,
    max_rounds: int = 10_000,
) -> str:
    """Reduce `content` to a minimal failing subset (single initial chunk)."""
    return ddmin_chunks([content], oracle, min_chunk_chars, max_rounds)


def ddmin_chunks(
    chunks: list[str],
    oracle: DdminOracle,
    min_chunk_chars: int = 1,
    max_rounds: int = 10_000,
) -> str:
    """Core ddmin over an explicit list of chunks.

    The algorithm keeps a list of chunks. In each round it first tries to
    drop one chunk (testing the complement); if no single drop keeps the
    failure, every chunk is split in half. Chunks never grow below
    `min_chunk_chars`, at which point the set is 1-minimal.
    """
    for _ in range(max_rounds):
        # Phase 1: try dropping one chunk at a time.
        reduced = False
        for i in range(len(chunks)):
            complement = "".join(chunks[:i] + chunks[i + 1:])
            if complement and oracle(complement):
                chunks = [complement]
                reduced = True
                break
        if reduced:
            continue
        # Phase 2: no single drop reduced the set — split everything in half.
        if all(len(chunk) <= min_chunk_chars for chunk in chunks):
            # 1-minimal: every chunk is essential, nothing smaller fails.
            return "".join(chunks)
        new_chunks: list[str] = []
        for chunk in chunks:
            mid = len(chunk) // 2
            if mid == 0:
                new_chunks.append(chunk)
            else:
                new_chunks.append(chunk[:mid])
                new_chunks.append(chunk[mid:])
        chunks = new_chunks
    # Round cap reached: return the smallest failing set found so far.
    return "".join(chunks)


def ddmin_lines(content: str, oracle: Oracle, budget: Budget,
                kill_switch: KillSwitch | None = None) -> str:
    """Line-granularity ddmin: chunks start as whole lines (with newlines)."""
    wrapped = DdminOracle(oracle, budget, kill_switch)
    lines = content.splitlines(keepends=True)
    if not lines:
        return content
    return ddmin_chunks(lines, wrapped, min_chunk_chars=1)


def ddmin_bytes(content: str, oracle: Oracle, budget: Budget,
                kill_switch: KillSwitch | None = None) -> str:
    """Byte-granularity ddmin: chunks are byte slices of the text."""
    wrapped = DdminOracle(oracle, budget, kill_switch)
    return ddmin(content, wrapped, min_chunk_chars=1)


def reduction_ratio(original: str, minimized: str) -> float:
    """Fraction of size removed: 1.0 = fully minimized, 0.0 = no change."""
    original_size = len(original.encode("utf-8", "replace"))
    minimized_size = len(minimized.encode("utf-8", "replace"))
    if original_size == 0:
        return 0.0
    return 1.0 - minimized_size / original_size


def is_one_minimal(content: str, oracle: Oracle) -> bool:
    """Check 1-minimality: dropping any single chunk makes it pass.

    Used by unit tests on small cases.
    """
    if not content:
        return not oracle(content)
    # Drop every possible single chunk at line and byte granularity.
    for i in range(len(content)):
        candidate = content[:i] + content[i + 1:]
        if candidate and oracle(candidate):
            return False
    return True
