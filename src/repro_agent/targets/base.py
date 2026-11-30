"""Target adapters (B4).

TargetAdapter: build(ws) ; run_test(ws) ; extract_signature(result) ;
oracle(ws, repro) -> bool

Implementations: cpp (ASan/UBSan/TSan) and python_pytest. The adapter is the
translation layer between the generic pipeline and a concrete build system.
"""

from __future__ import annotations

import abc

from ..models import CrashSignature, RunResult
from ..sandbox.limits import SandboxLimits


class TargetAdapter(abc.ABC):
    """Interface for building and testing one kind of project."""

    name: str = "base"
    limits: SandboxLimits
    binary: str = "./target"

    @abc.abstractmethod
    def build_command(self, ws) -> list[str]:
        """The command that builds the project (sanitizers enabled)."""

    @abc.abstractmethod
    def test_command(self, ws) -> list[str]:
        """The command that runs the project's tests."""

    @abc.abstractmethod
    def build(self, ws) -> RunResult:
        """Build the project at a workspace; sanitizers enabled."""

    @abc.abstractmethod
    def run_test(self, ws) -> RunResult:
        """Run the project's test command."""

    @abc.abstractmethod
    def extract_signature(self, result: RunResult) -> CrashSignature | None:
        """Derive the crash signature from a run result (None if no crash)."""

    @abc.abstractmethod
    def oracle(self, ws, repro: str | None = None) -> bool:
        """True if the minimized reproducer still triggers the signature.

        With repro=None this means "does the failure still happen" (build +
        test path); with repro set it means "does this exact input crash".
        """

    @abc.abstractmethod
    def run_input(self, ws, input_text: str) -> RunResult:
        """Run the target against one input (the minimized reproducer)."""

    def failing_command(self, ws) -> list[str]:
        """The command that reproduces the original failure (build + test)."""
        return self.build_command(ws) + self.test_command(ws)
