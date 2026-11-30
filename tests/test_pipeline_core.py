"""Phase 3 integration tests: scenario A and D through the deterministic
core (reproduce -> minimize -> bisect) with no LLM involved."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from repro_agent.config import Settings
from repro_agent.guard.budget import Budget
from repro_agent.guard.killswitch import KillSwitch
from repro_agent.models import SandboxLimits
from repro_agent.pipeline.bisect import FAIL, PASS, UNBUILDABLE, bisect, fresh_workspace
from repro_agent.pipeline.reproduce import Reproducer
from repro_agent.sandbox.local_backend import LocalBackend
from repro_agent.targets.cpp import CppAdapter

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def forge(tmp_path_factory):
    """A LocalForge with the demo history; CI already run on the culprit."""
    from repro_agent.forge.local_forge import LocalForge

    root = tmp_path_factory.mktemp("core-forge")
    f = LocalForge(root)
    f.setup()
    culprit = subprocess.run(
        ["git", "-C", str(f.bare), "log", "main", "--format=%H",
         "--grep=Speed up key parsing"],
        capture_output=True, text=True, check=True,
    ).stdout.split()[0]
    f._run_ci(culprit, "test fuzz-smoke", "none")
    # Also run CI on the culprit's parent so last_green_sha is available.
    parent = subprocess.run(
        ["git", "-C", str(f.bare), "rev-parse", f"{culprit}^"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    f._run_ci(parent, "test fuzz-smoke", "none")
    return f, culprit


@pytest.fixture(scope="module")
def pipeline(forge):
    """Reproducer + adapter wired to the local sandbox backend."""
    f, culprit = forge
    settings = Settings(_env_file=None, repo_root=REPO_ROOT, repro_runs=3)
    sandbox = LocalBackend()
    adapter = CppAdapter(sandbox, SandboxLimits(timeout_s=120))
    budget = Budget(settings)
    kill = KillSwitch(settings.state_dir())
    reproducer = Reproducer(sandbox, adapter, settings, budget, kill)
    ws = fresh_workspace(str(f.bare), culprit, Path(settings.state_dir()) / "ws")
    # Build the workspace once with sanitizers.
    adapter.build(ws)
    run = f.run_for_sha(culprit)
    crash_input = Path(f.fetch_artifacts(run)["crash.bin"]).read_text()
    return reproducer, adapter, f, culprit, ws, crash_input


def test_scenario_a_reproduce_deterministic(pipeline):
    reproducer, adapter, f, culprit, ws, crash_input = pipeline
    run = f.run_for_sha(culprit)
    repro = reproducer.reproduce(ws, f.fetch_artifacts(run), f.fetch_logs(run))
    assert repro.signature is not None
    assert repro.signature.error_class == "asan:heap-buffer-overflow"
    assert repro.deterministic
    assert repro.failing_runs == repro.runs
    assert repro.source == "artifact"
    assert repro.repro_text is not None
    # The signature names the real crashing function.
    assert any("parse_value" in frame for frame in repro.signature.frames)


def test_scenario_a_minimize(pipeline):
    reproducer, adapter, f, culprit, ws, crash_input = pipeline
    run = f.run_for_sha(culprit)
    repro = reproducer.reproduce(ws, f.fetch_artifacts(run), f.fetch_logs(run))
    minimized = reproducer.minimize(ws, repro)
    assert minimized.minimized is not None
    assert minimized.minimized_size > 0
    # The minimized input must still crash with the same signature.
    result = adapter.run_input(ws, minimized.minimized)
    sig = adapter.extract_signature(result)
    assert sig is not None and sig.matches(repro.signature)
    # Dramatically smaller than the original artifact input.
    assert minimized.minimized_size < repro.original_size


def test_scenario_a_bisect_finds_culprit(pipeline):
    reproducer, adapter, f, culprit, ws, crash_input = pipeline
    good = f.last_green_sha(culprit)
    assert good is not None

    def oracle(sha: str) -> str:
        # The failing check is: build + run the crash input -> same signature.
        workspace = fresh_workspace(str(f.bare), sha,
                                    Path(reproducer.settings.state_dir()) / "bisect")
        build = adapter.build(workspace)
        if build.exit_code != 0:
            return UNBUILDABLE
        result = adapter.run_input(workspace, crash_input)
        sig = adapter.extract_signature(result)
        if sig is not None and sig.error_class == "asan:heap-buffer-overflow":
            return FAIL
        return PASS

    budget = Budget(reproducer.settings)
    kill = KillSwitch(reproducer.settings.state_dir())
    result = bisect(str(f.bare), good, culprit, oracle,
                    Path(reproducer.settings.state_dir()) / "bisect-work",
                    budget, kill)
    assert result.culprit == culprit
    assert result.verified


def test_scenario_d_test_failure_reproduction(forge):
    """Scenario D: plain test regression — reproduced via the test command,
    no sanitizer crash, minimized over the failing test input."""
    f, _ = forge
    sha = subprocess.run(
        ["git", "-C", str(f.bare), "rev-parse", "scenario-d"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    f._run_ci(sha, "test", "none")
    run = f.run_for_sha(sha)
    assert run.status == "fail"

    settings = Settings(_env_file=None, repo_root=REPO_ROOT, repro_runs=2)
    sandbox = LocalBackend()
    adapter = CppAdapter(sandbox, SandboxLimits(timeout_s=120))
    reproducer = Reproducer(sandbox, adapter, settings,
                            Budget(settings), KillSwitch(settings.state_dir()))
    ws = fresh_workspace(str(f.bare), sha, Path(settings.state_dir()) / "ws-d")
    adapter.build(ws)

    repro = reproducer.reproduce(ws, f.fetch_artifacts(run), f.fetch_logs(run))
    assert repro.signature is not None
    assert repro.signature.error_class == "test_failure"
    assert repro.deterministic
    assert repro.mode == "test_failure"

    minimized = reproducer.minimize(
        ws, repro, failing_input_path=str(Path(ws) / "tests" / "inputs" / "basic.ini"))
    assert minimized.minimized is not None
    assert minimized.minimized_size > 0
