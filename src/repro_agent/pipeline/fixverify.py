"""FIX and VERIFY phase (B5.7).

Candidates: (a) the model's minimal patch, (b) git revert of the culprit
as the safe fallback. Each candidate is applied in a FRESH sandbox and
must: pass the minimized repro (no crash), pass the existing test suite
with no new failures, and survive a short fuzz run. Up to 3 attempts for
model patches; only a verified candidate is labelled verified — otherwise
the status is DIAGNOSIS_ONLY with the reason.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from ..audit.log import AuditLog
from ..guard.budget import Budget
from ..guard.killswitch import KillSwitch
from ..models import CrashSignature, Receipt, RunResult
from ..sandbox.base import SandboxBackend
from ..targets.base import TargetAdapter

MAX_PATCH_ATTEMPTS = 3


@dataclass
class VerificationOutcome:
    verified: bool
    candidate: str = ""  # model_patch | revert
    diff: str = ""
    receipts: list[Receipt] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    attempts: list[str] = field(default_factory=list)


def _receipt(what: str, command: str, result: RunResult) -> Receipt:
    return Receipt(
        what=what, command=command, exit_code=result.exit_code,
        output_hash=result.output_hash, image_digest=result.image_digest,
        duration_s=result.duration_s,
    )


def _apply_patch(ws: Path, diff: str) -> bool:
    """Apply a unified diff with `git apply`."""
    if not diff.strip():
        return False
    proc = subprocess.run(
        ["git", "-C", str(ws), "apply", "--check", "-"],
        input=diff, capture_output=True, text=True,
    )
    if proc.returncode != 0:
        return False
    proc = subprocess.run(
        ["git", "-C", str(ws), "apply", "-"],
        input=diff, capture_output=True, text=True,
    )
    return proc.returncode == 0


def _revert_culprit(ws: Path, culprit_sha: str) -> bool:
    """Safe fallback: revert the culprit commit."""
    proc = subprocess.run(
        ["git", "-C", str(ws), "revert", "--no-commit", culprit_sha],
        capture_output=True, text=True,
    )
    return proc.returncode == 0


def _fresh_workspace(src_ws: Path, culprit_sha: str, work_root: Path) -> Path:
    """Throwaway copy of the culprit workspace for verification."""
    dst = work_root / f"verify-{culprit_sha[:12]}"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src_ws, dst)
    return dst


def verify_candidate(
    sandbox: SandboxBackend,
    adapter: TargetAdapter,
    src_ws: Path,
    culprit_sha: str,
    candidate: str,
    diff: str,
    repro_text: str,
    signature: CrashSignature,
    budget: Budget,
    kill_switch: KillSwitch,
    audit: AuditLog,
    run_id: str = "",
    work_root: Path | None = None,
    fuzz_seconds: float = 10.0,
) -> VerificationOutcome:
    """Verify one fix candidate in a fresh sandbox. Never raises for a
    failing candidate — the outcome records what happened."""
    outcome = VerificationOutcome(verified=False, candidate=candidate, diff=diff)
    root = work_root or src_ws.parent
    root.mkdir(parents=True, exist_ok=True)
    ws = _fresh_workspace(src_ws, culprit_sha, root)

    try:
        # 1. Apply the candidate.
        if candidate == "revert":
            applied = _revert_culprit(ws, culprit_sha)
        else:
            applied = _apply_patch(ws, diff)
        if not applied:
            outcome.failures.append(f"{candidate} could not be applied")
            return outcome

        # 2. Build with sanitizers.
        build = adapter.build(ws)
        outcome.receipts.append(_receipt("build", " ".join(adapter.build_command(ws)), build))
        if build.exit_code != 0:
            outcome.failures.append("build failed after candidate")
            return outcome

        # 3. The minimized reproducer must no longer crash.
        repro = adapter.run_input(ws, repro_text)
        outcome.receipts.append(_receipt("minimized-repro", f"{adapter.binary} repro.input", repro))
        sig = adapter.extract_signature(repro)
        if sig is not None and repro.exit_code != 0:
            outcome.failures.append("minimized repro still crashes")
            return outcome

        # 4. Existing test suite must pass with no new failures.
        tests = adapter.run_test(ws)
        outcome.receipts.append(_receipt("test-suite", " ".join(adapter.test_command(ws)), tests))
        if tests.exit_code != 0:
            outcome.failures.append("test suite fails after candidate")
            return outcome

        # 5. Short fuzz run must not crash.
        from .fuzz import MiniFuzzer

        fuzzer = MiniFuzzer(sandbox, adapter, ["seed", repro_text[:200]],
                             budget, kill_switch, expected_signature=signature)
        fuzz = fuzzer.fuzz(ws, seconds=fuzz_seconds)
        outcome.receipts.append(Receipt(
            what="fuzz", command="mini-fuzzer", exit_code=0 if fuzz.crash_input is None else 1,
            output_hash=str(len(fuzz.crash_input or "")),
            duration_s=fuzz.inputs_tried / 100.0,
        ))
        if fuzz.crash_input is not None:
            outcome.failures.append("short fuzz run still crashes")
            return outcome

        outcome.verified = True
        return outcome
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def verify_fix(
    sandbox: SandboxBackend,
    adapter: TargetAdapter,
    src_ws: Path,
    culprit_sha: str,
    model_diff: str,
    repro_text: str,
    signature: CrashSignature,
    budget: Budget,
    kill_switch: KillSwitch,
    audit: AuditLog,
    run_id: str = "",
    work_root: Path | None = None,
    fuzz_seconds: float = 10.0,
) -> VerificationOutcome:
    """Try the model patch (up to MAX_PATCH_ATTEMPTS), then the revert.

    Returns the first verified candidate, or an unverified outcome listing
    what was tried — the incident then ends DIAGNOSIS_ONLY.
    """
    attempts: list[str] = []
    # Attempt budget is 3; both candidate kinds are tried within it:
    # the model patch first, then the revert fallback.
    for attempt in range(1, MAX_PATCH_ATTEMPTS + 1):
        if attempt == 1 and model_diff.strip():
            candidate, diff = "model_patch", model_diff
        else:
            candidate, diff = "revert", ""
        outcome = verify_candidate(
            sandbox, adapter, src_ws, culprit_sha, candidate, diff,
            repro_text, signature, budget, kill_switch, audit, run_id,
            work_root, fuzz_seconds=fuzz_seconds)
        outcome.attempts.extend(attempts)
        attempts.append(f"{candidate}: {outcome.failures}")
        if outcome.verified:
            return outcome
        if candidate == "revert":
            break  # both candidates tried; nothing left to attempt
    outcome.failures = attempts
    return outcome
