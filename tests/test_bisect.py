"""Phase 3 tests: bisect with skips, verification, ambiguity handling."""

from __future__ import annotations

import subprocess

from repro_agent.config import Settings
from repro_agent.guard.budget import Budget
from repro_agent.guard.killswitch import KillSwitch
from repro_agent.pipeline.bisect import FAIL, PASS, UNBUILDABLE, bisect


def _make_repo(path, n_commits: int, break_at: int) -> str:
    """A synthetic repo: file.txt grows line by line (append-only); the
    commit after `break_at` introduces a BUG marker the oracle fails on."""
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "Test"],
                   check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email",
                    "test@example.com"], check=True)
    with open(path / "file.txt", "w", encoding="utf-8") as fh:
        fh.write("")
    for i in range(1, n_commits + 1):
        with open(path / "file.txt", "a", encoding="utf-8") as fh:
            fh.write(f"line{i}\n")
        subprocess.run(["git", "-C", str(path), "add", "-A"], check=True)
        subprocess.run(
            ["git", "-C", str(path), "commit", "-q", "-m", f"commit {i}"],
            check=True,
        )
        if i == break_at:
            # Introduce the "bug": a marker line the oracle fails on.
            with open(path / "file.txt", "a", encoding="utf-8") as fh:
                fh.write("BUG\n")
            subprocess.run(["git", "-C", str(path), "add", "-A"], check=True)
            subprocess.run(
                ["git", "-C", str(path), "commit", "-q", "-m", "introduce bug"],
                check=True,
            )
    return subprocess.run(
        ["git", "-C", str(path), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()


def _oracle_factory(repo: str):
    states: dict[str, str] = {}

    def oracle(sha: str) -> str:
        if sha in states:
            return states[sha]
        content = subprocess.run(
            ["git", "-C", repo, "show", f"{sha}:file.txt"],
            capture_output=True, text=True, check=True,
        ).stdout
        verdict = FAIL if "BUG" in content else PASS
        states[sha] = verdict
        return verdict

    return oracle, states


def test_bisect_finds_culprit(tmp_path):
    repo = tmp_path / "repo"
    bad = _make_repo(repo, n_commits=10, break_at=6)
    good = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD~5"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    oracle, _ = _oracle_factory(str(repo))
    budget = Budget(Settings(_env_file=None, repo_root=tmp_path,
                              budget_max_steps_diagnose=1000))
    result = bisect(str(repo), good, bad, oracle, tmp_path / "work", budget,
                    KillSwitch(tmp_path))
    assert result.culprit is not None
    assert result.verified
    # The culprit is the commit that introduced BUG.
    culprit_content = subprocess.run(
        ["git", "-C", str(repo), "show", f"{result.culprit}:file.txt"],
        capture_output=True, text=True, check=True,
    ).stdout
    assert "BUG" in culprit_content
    parent_content = subprocess.run(
        ["git", "-C", str(repo), "show", f"{result.culprit}^:file.txt"],
        capture_output=True, text=True, check=True,
    ).stdout
    assert "BUG" not in parent_content


def test_bisect_skips_unbuildable(tmp_path):
    repo = tmp_path / "repo"
    bad = _make_repo(repo, n_commits=10, break_at=6)
    good = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD~5"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    # Wrap the oracle so the first commit bisect will test is unbuildable.
    base_oracle, _ = _oracle_factory(str(repo))
    candidates = subprocess.run(
        ["git", "-C", str(repo), "rev-list", "--reverse", f"{good}..{bad}"],
        capture_output=True, text=True, check=True,
    ).stdout.split()
    mid = candidates[(len(candidates) - 1) // 2]

    def oracle(sha: str) -> str:
        if sha == mid:
            return UNBUILDABLE
        return base_oracle(sha)

    budget = Budget(Settings(_env_file=None, repo_root=tmp_path,
                             budget_max_steps_diagnose=1000))
    result = bisect(str(repo), good, bad, oracle, tmp_path / "work", budget,
                    KillSwitch(tmp_path))
    assert result.culprit is not None and result.verified
    assert mid in result.skipped


def test_bisect_adjacent_range(tmp_path):
    """good and bad are adjacent: the culprit is bad itself."""
    repo = tmp_path / "repo"
    bad = _make_repo(repo, n_commits=4, break_at=4)
    good = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD~1"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    oracle, _ = _oracle_factory(str(repo))
    budget = Budget(Settings(_env_file=None, repo_root=tmp_path,
                             budget_max_steps_diagnose=100))
    result = bisect(str(repo), good, bad, oracle, tmp_path / "work", budget,
                    KillSwitch(tmp_path))
    assert result.culprit == bad
    assert result.verified


def test_bisect_not_ancestor(tmp_path):
    repo = tmp_path / "repo"
    bad = _make_repo(repo, n_commits=4, break_at=4)
    other = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD~2"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    oracle, _ = _oracle_factory(str(repo))
    budget = Budget(Settings(_env_file=None, repo_root=tmp_path,
                             budget_max_steps_diagnose=100))
    # good is a DESCENDANT of bad -> not an ancestor -> ambiguous result.
    result = bisect(str(repo), bad, other, oracle, tmp_path / "work", budget,
                    KillSwitch(tmp_path))
    assert not result.verified
    assert "ancestor" in result.reason
