"""Phase 3 unit tests: ddmin (incl. 1-minimality), mini fuzzer."""

from __future__ import annotations

import pytest

from repro_agent.config import Settings
from repro_agent.guard.budget import Budget
from repro_agent.guard.killswitch import KillSwitch
from repro_agent.pipeline.ddmin import (
    DdminOracle,
    ddmin,
    ddmin_bytes,
    ddmin_lines,
    is_one_minimal,
    reduction_ratio,
)


def test_ddmin_reduces_to_essential_lines():
    # The failure is caused only by the line "BAD".
    content = "a\nb\nBAD\nc\nd\ne\n"

    def oracle(text: str) -> bool:
        return "BAD" in text

    budget = Budget(Settings(_env_file=None, repo_root="/tmp",
                             budget_max_steps_diagnose=10_000))
    minimal = ddmin_lines(content, oracle, budget)
    assert "BAD" in minimal
    assert "a\n" not in minimal and "b\n" not in minimal
    assert is_one_minimal(minimal, oracle)


def test_ddmin_byte_level_minimality():
    content = "x" * 500 + "CRASH" + "y" * 500

    def oracle(text: str) -> bool:
        return "CRASH" in text

    budget = Budget(Settings(_env_file=None, repo_root="/tmp",
                             budget_max_steps_diagnose=100_000))
    minimal = ddmin_bytes(content, oracle, budget)
    assert "CRASH" in minimal
    assert len(minimal) <= 10  # the surrounding filler is gone
    assert is_one_minimal(minimal, oracle)


def test_ddmin_1_minimality_small_case():
    # A small case where every byte matters in a known way.
    content = "abcdef"

    def oracle(text: str) -> bool:
        return len(text) >= 5 and "ab" in text

    budget = Budget(Settings(_env_file=None, repo_root="/tmp",
                             budget_max_steps_diagnose=10_000))
    minimal = ddmin_bytes(content, oracle, budget)
    assert oracle(minimal)
    assert is_one_minimal(minimal, oracle)


def test_ddmin_oracle_cache_avoids_repeat_calls():
    calls = {"n": 0}

    def oracle(text: str) -> bool:
        calls["n"] += 1
        return "BAD" in text

    budget = Budget(Settings(_env_file=None, repo_root="/tmp",
                             budget_max_steps_diagnose=10_000))
    wrapped = DdminOracle(oracle, budget)
    minimal = ddmin("a\nBAD\nc\n", wrapped)
    # The minimized result was oracle-tested; re-asking it hits the cache.
    assert oracle(minimal) is True
    first = calls["n"]
    _ = wrapped(minimal)
    assert calls["n"] == first


def test_ddmin_respects_oracle_call_cap():
    from repro_agent.guard.budget import BudgetExceeded

    def oracle(text: str) -> bool:
        return True  # never reduces

    budget = Budget(Settings(_env_file=None, repo_root="/tmp",
                             budget_max_oracle_calls=5))
    wrapped = DdminOracle(oracle, budget)
    with pytest.raises(BudgetExceeded):
        ddmin("a" * 100, wrapped)


def test_reduction_ratio():
    assert reduction_ratio("x" * 100, "x" * 25) == pytest.approx(0.75)
    assert reduction_ratio("", "") == 0.0


# --------------------------------------------------------------------------
# Mini fuzzer
# --------------------------------------------------------------------------


class _FakeAdapter:
    """Adapter whose run_input 'crashes' (signature) iff input contains CRASH."""

    def __init__(self) -> None:
        self.limits = None

    def run_input(self, ws, text: str):
        from repro_agent.models import RunResult

        if "CRASH" in text:
            return RunResult(command=["fake"], exit_code=1,
                             stderr="ERROR: AddressSanitizer: heap-buffer-overflow\n"
                                    "    #1 0x55 in parse src/x.c:10")
        return RunResult(command=["fake"], exit_code=0)

    def extract_signature(self, result):
        from repro_agent.models import CrashSignature

        if "AddressSanitizer" in result.stderr:
            return CrashSignature(error_class="asan:heap-buffer-overflow",
                                  frames=["parse src/x.c:10"])
        return None


class _FakeSandbox:
    name = "fake"


def test_mini_fuzzer_finds_crash():
    from repro_agent.pipeline.fuzz import MiniFuzzer

    budget = Budget(Settings(_env_file=None, repo_root="/tmp",
                             budget_max_steps_diagnose=10_000))
    fuzzer = MiniFuzzer(_FakeSandbox(), _FakeAdapter(), ["seed data"], budget,
                        KillSwitch(Settings(_env_file=None, repo_root="/tmp").state_dir()))
    # Seed the corpus with something the mutator can build on.
    fuzzer.seed_corpus = ["prefix ", " suffix", "CRASH"]
    # Make mutations biased toward discovery: keep seeds around.
    result = fuzzer.fuzz(ws=None, seconds=5)
    assert result.crash_input is not None
    assert "CRASH" in result.crash_input
    assert result.signature is not None


def test_mini_fuzzer_is_deterministic():
    from repro_agent.pipeline.fuzz import MiniFuzzer

    def run(seed: int):
        budget = Budget(Settings(_env_file=None, repo_root="/tmp",
                                 budget_max_steps_diagnose=10_000))
        fuzzer = MiniFuzzer(_FakeSandbox(), _FakeAdapter(), ["abc"], budget,
                            KillSwitch(Settings(_env_file=None,
                                                 repo_root="/tmp").state_dir()),
                            seed=seed)
        fuzzer.seed_corpus = ["CRASH"]
        return fuzzer.fuzz(ws=None, seconds=2).inputs_tried

    assert run(123) == run(123)


def test_detect_backends_always_has_mini():
    from repro_agent.pipeline.fuzz import detect_backends

    assert "mini" in detect_backends()
