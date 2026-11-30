"""REPRODUCE phase (B5.3).

Fresh workspace at the failing SHA, built with sanitizers. Input sources,
in order: CI artifact (crash file), the failing test's own input, then a
time-boxed seeded fuzz session. The crash signature (error class + top
non-runtime frames, addresses stripped) must match in every later step.
N repetitions classify the failure as deterministic / flaky / not
reproducible.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..config import Settings
from ..guard.budget import Budget
from ..guard.killswitch import KillSwitch
from ..models import CrashSignature, RunResult
from ..sandbox.base import SandboxBackend
from ..targets.base import TargetAdapter
from .fuzz import fuzz_for_crash


@dataclass
class Reproduction:
    """Outcome of the reproduce phase."""

    deterministic: bool
    runs: int
    failing_runs: int
    signature: CrashSignature | None
    repro_text: str | None
    repro_path: str | None
    source: str  # artifact | test_input | fuzz | test_command | none
    details: str = ""
    mode: str = "crash"  # crash | test_failure
    minimized: str | None = None
    original_size: int = 0
    minimized_size: int = 0


def failed_jobs_from_meta(run_meta: dict) -> list[str]:
    """Job names from a forge run that did not pass."""
    jobs = run_meta.get("jobs", {})
    return [name for name, status in jobs.items()
            if status not in ("pass", "skipped")]


def _signature_from_run(adapter: TargetAdapter, result: RunResult,
                        logs: str) -> CrashSignature | None:
    """Signature for a failing run: sanitizer crash, else a test failure."""
    sig = adapter.extract_signature(result)
    if sig is not None:
        return sig
    if result.exit_code != 0:
        # Plain test failure: summarize the first failing line so the
        # signature is stable across runs.
        combined = (result.stdout or "") + "\n" + (result.stderr or "")
        first_lines = [ln.strip() for ln in combined.splitlines() if ln.strip()]
        summary = first_lines[0][:120] if first_lines else "failure"
        return CrashSignature(error_class="test_failure", frames=[summary])
    return None


class Reproducer:
    """Runs the failing command and finds a reproducible input."""

    def __init__(
        self,
        sandbox: SandboxBackend,
        adapter: TargetAdapter,
        settings: Settings,
        budget: Budget,
        kill_switch: KillSwitch,
    ) -> None:
        self.sandbox = sandbox
        self.adapter = adapter
        self.settings = settings
        self.budget = budget
        self.kill_switch = kill_switch

    # ------------------------------------------------------------------
    # Input discovery
    # ------------------------------------------------------------------

    def _try_inputs(self, ws, candidates: list[tuple[str, str]]) -> tuple[
        str | None, CrashSignature | None]:
        """Try candidate inputs; return the first that reproduces a signature."""
        for _label, text in candidates:
            if not text:
                continue
            result = self.adapter.run_input(ws, text)
            sig = self.adapter.extract_signature(result)
            if sig is not None and result.exit_code != 0:
                return text, sig
        return None, None

    def _test_input_candidates(self, ws) -> list[tuple[str, str]]:
        """The failing test's own inputs: every file under tests/inputs/."""
        out: list[tuple[str, str]] = []
        inputs_dir = Path(ws) / "tests" / "inputs"
        if inputs_dir.is_dir():
            for path in sorted(inputs_dir.glob("*")):
                if path.is_file():
                    out.append((f"test_input:{path.name}",
                                path.read_text(encoding="utf-8", errors="replace")))
        return out

    def _artifact_candidates(self, artifacts: dict[str, str]) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for name, path in sorted(artifacts.items()):
            try:
                text = Path(path).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            out.append((f"artifact:{name}", text))
        return out

    # ------------------------------------------------------------------
    # Main entry
    # ------------------------------------------------------------------

    def reproduce(
        self,
        ws,
        artifacts: dict[str, str],
        logs: str,
    ) -> Reproduction:
        """Reproduce the failure. Never raises for a non-reproducible case."""
        n = self.settings.repro_runs
        # 1. CI artifact (crash file) — the preferred input source.
        repro_text, signature = self._try_inputs(
            ws, self._artifact_candidates(artifacts))
        source = "artifact"
        # 2. The failing test's own input.
        if repro_text is None:
            repro_text, signature = self._try_inputs(
                ws, self._test_input_candidates(ws))
            source = "test_input"
        # 3. Test-command failure without a crash signature (scenario D).
        if repro_text is None:
            result = self.adapter.run_test(ws)
            sig = _signature_from_run(self.adapter, result, logs)
            if sig is not None:
                # The reproducer for a plain test failure is the failing
                # test's own input file content; minimization rewrites it.
                candidates = self._test_input_candidates(ws)
                repro_text = candidates[0][1] if candidates else ""
                signature = sig
                source = "test_command"
        # 4. Time-boxed seeded fuzz session.
        if repro_text is None or signature is None:
            fuzz = fuzz_for_crash(
                self.sandbox, self.adapter, ws,
                seed_corpus=["", "a", "x=1", "k=v\n", "\n"],
                budget=self.budget, kill_switch=self.kill_switch,
                seconds=float(self.settings.budget_fuzz_seconds),
                expected_signature=signature,
            )
            if fuzz.crash_input is not None and fuzz.signature is not None:
                repro_text, signature, source = (
                    fuzz.crash_input, fuzz.signature, "fuzz")
        if repro_text is None or signature is None:
            return Reproduction(
                deterministic=False, runs=0, failing_runs=0,
                signature=None, repro_text=None, repro_path=None,
                source="none",
                details="no input reproduced the failure after artifact, "
                        "test-input and fuzz sources",
            )

        # N repetitions: the signature must match every time.
        mode = "test_failure" if signature.error_class == "test_failure" else "crash"
        failing = 0
        for _ in range(n):
            if self.kill_switch.is_killed():
                return Reproduction(
                    deterministic=False, runs=0, failing_runs=0,
                    signature=signature, repro_text=repro_text, repro_path=None,
                    source=source, details="kill switch fired", mode=mode)
            if mode == "crash":
                result = self.adapter.run_input(ws, repro_text)
                sig = self.adapter.extract_signature(result)
            else:
                result = self.adapter.run_test(ws)
                sig = _signature_from_run(self.adapter, result, logs)
            if sig is not None and sig.matches(signature):
                failing += 1
        deterministic = failing == n

        # Persist the reproducer input for later phases and the capsule.
        repro_path = str(Path(ws) / "repro_input.txt")
        if mode == "crash":
            Path(repro_path).write_text(repro_text or "", encoding="utf-8")

        return Reproduction(
            deterministic=deterministic,
            runs=n,
            failing_runs=failing,
            signature=signature,
            repro_text=repro_text,
            repro_path=repro_path,
            source=source,
            details=f"{failing}/{n} runs matched the signature",
            mode=mode,
            original_size=len((repro_text or "").encode("utf-8", "replace")),
        )

    # ------------------------------------------------------------------
    # Minimization
    # ------------------------------------------------------------------

    def minimize(self, ws, repro: Reproduction,
                 failing_input_path: str | None = None) -> Reproduction:
        """ddmin the reproducer: lines first, then bytes."""
        from .ddmin import DdminOracle, ddmin_bytes, ddmin_lines, reduction_ratio

        if repro.repro_text is None:
            return repro
        original = repro.repro_text
        signature = repro.signature
        assert signature is not None

        if repro.mode == "crash":
            def oracle(text: str) -> bool:
                result = self.adapter.run_input(ws, text)
                sig = self.adapter.extract_signature(result)
                return sig is not None and sig.matches(signature)
        else:
            # Test-command mode: write the candidate into the failing test
            # input file and re-run the suite.
            def oracle(text: str) -> bool:
                target = Path(failing_input_path or Path(ws) / "tests" / "inputs" / "basic.ini")
                target.write_text(text, encoding="utf-8")
                result = self.adapter.run_test(ws)
                sig = _signature_from_run(self.adapter, result, "")
                return sig is not None and sig.matches(signature)

        wrapped = DdminOracle(oracle, self.budget, self.kill_switch)
        minimized = ddmin_lines(original, wrapped, self.budget, self.kill_switch)
        minimized = ddmin_bytes(minimized, wrapped, self.budget, self.kill_switch)

        minimized_path = str(Path(ws) / "minimized.txt")
        Path(minimized_path).write_text(minimized, encoding="utf-8")
        repro.minimized = minimized
        repro.minimized_size = len(minimized.encode("utf-8", "replace"))
        repro.repro_path = minimized_path
        repro.details += (
            f"; minimized {repro.original_size} -> {repro.minimized_size} bytes "
            f"({reduction_ratio(original, minimized) * 100:.1f}% smaller)"
        )
        return repro
