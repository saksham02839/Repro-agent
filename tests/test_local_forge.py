"""Phase 2 tests: LocalForge + the demo history + CI runner integration."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from repro_agent.forge.local_forge import LocalForge

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def forge(tmp_path) -> LocalForge:
    f = LocalForge(tmp_path / "forge")
    f.setup()
    return f


def _sha(forge: LocalForge, rev: str) -> str:
    return subprocess.run(
        ["git", "-C", str(forge.bare), "rev-parse", rev],
        capture_output=True, text=True, check=True,
    ).stdout.strip()


def _culprit(forge: LocalForge) -> str:
    """The 'Speed up key parsing' commit on main (main HEAD is several
    commits after it — the bug is never fixed in the demo history)."""
    return subprocess.run(
        ["git", "-C", str(forge.bare), "log", "main", "--format=%H",
         "--grep=Speed up key parsing"],
        capture_output=True, text=True, check=True,
    ).stdout.split()[0]


def test_history_has_30ish_commits_and_culprit(forge):
    count = int(subprocess.run(
        ["git", "-C", str(forge.bare), "rev-list", "--count", "main"],
        capture_output=True, text=True, check=True,
    ).stdout.strip())
    assert 28 <= count <= 34
    subjects = subprocess.run(
        ["git", "-C", str(forge.bare), "log", "--format=%s", "main"],
        capture_output=True, text=True, check=True,
    ).stdout
    assert "Speed up key parsing" in subjects


def test_scenario_tags_exist(forge):
    for tag in ("scenario-a", "scenario-b", "scenario-c", "scenario-d"):
        assert subprocess.run(
            ["git", "-C", str(forge.bare), "rev-parse", "--verify", f"refs/tags/{tag}"],
            capture_output=True, text=True,
        ).returncode == 0


def test_culprit_run_fails_with_artifact(forge):
    culprit = _culprit(forge)
    forge._run_ci(culprit, "test fuzz-smoke", "none")
    run = forge.run_for_sha(culprit)
    assert run is not None and run.status == "fail"
    arts = forge.fetch_artifacts(run)
    assert "crash.bin" in arts
    assert Path(arts["crash.bin"]).stat().st_size > 0


def test_parent_of_culprit_passes(forge):
    culprit = _culprit(forge)
    parent = _sha(forge, culprit + "^")
    forge._run_ci(parent, "test fuzz-smoke", "none")
    assert forge.run_for_sha(parent).status == "pass"
    assert forge.last_green_sha(culprit) == parent


def test_unbuildable_commit_is_recorded(forge):
    wip = subprocess.run(
        ["git", "-C", str(forge.bare), "log", "--all", "--format=%H",
         "--grep=experimental faster parser"],
        capture_output=True, text=True, check=True,
    ).stdout.split()[0]
    forge._run_ci(wip, "test fuzz-smoke", "none")
    assert forge.run_for_sha(wip).status == "unbuildable"


def test_infra_simulation_records_infra_run(forge):
    sha = _sha(forge, "main")
    forge._run_ci(sha, "test fuzz-smoke", "infra")
    run = forge.run_for_sha(sha)
    assert run is not None and run.status == "infra_failed"
    failed = {r.run_id: r.status for r in forge.list_failed_runs()}
    assert run.run_id in failed and failed[run.run_id] == "infra_failed"


def test_flaky_simulation_records_flaky_run(forge):
    sha = _culprit(forge)
    forge._run_ci(sha, "test", "flaky")
    run = forge.run_for_sha(sha)
    assert run is not None and run.status == "flaky_failed"


def test_post_comment_writes_file(forge):
    from repro_agent.forge.base import ForgeRun

    run = ForgeRun(run_id="ci-x", sha="abc", status="fail", meta={})
    path = forge.post_comment(run, "Repro Agent report")
    assert Path(path).read_text(encoding="utf-8") == "Repro Agent report"


def test_scenario_d_branch_fails_tests_without_crash(forge):
    """Scenario D: plain test regression (uppercase values), no sanitizer crash."""
    sha = _sha(forge, "scenario-d")
    forge._run_ci(sha, "test", "none")
    run = forge.run_for_sha(sha)
    assert run is not None and run.status == "fail"
    # The failure must be a plain test diff, not a sanitizer crash.
    logs = forge.fetch_logs(run)
    assert "AddressSanitizer" not in logs
    assert "output diff" in logs or "FAIL" in logs
