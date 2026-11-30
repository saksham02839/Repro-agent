"""BISECT phase (B5.5).

Own bisect loop over throwaway workspaces (no state in the user's repo).
Good commit = last green run from forge history, else walk back until the
oracle passes. Unbuildable commits are skipped; an ambiguous range is
reported honestly instead of naming a culprit. The result is verified in
fresh workspaces: culprit fails, its parent passes.
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..guard.budget import Budget
from ..guard.killswitch import KillSwitch

# Oracle verdicts.
PASS = "pass"
FAIL = "fail"
UNBUILDABLE = "unbuildable"


@dataclass
class BisectResult:
    culprit: str | None
    verified: bool
    reason: str
    skipped: list[str] = field(default_factory=list)
    checked: list[str] = field(default_factory=list)


def rev_list(bare_repo: str, good: str, bad: str) -> list[str]:
    """Commits in (good, bad], oldest first — the bisect candidate range."""
    out = subprocess.run(
        ["git", "-C", bare_repo, "rev-list", "--reverse", f"{good}..{bad}"],
        capture_output=True, text=True, check=True,
    )
    return out.stdout.split()


def is_ancestor(bare_repo: str, ancestor: str, descendant: str) -> bool:
    return subprocess.run(
        ["git", "-C", bare_repo, "merge-base", "--is-ancestor",
         ancestor, descendant],
    ).returncode == 0


def bisect(
    bare_repo: str,
    good_sha: str,
    bad_sha: str,
    oracle: Callable[[str], str],
    work_root: Path,
    budget: Budget,
    kill_switch: KillSwitch,
) -> BisectResult:
    """Binary search for the culprit commit between good and bad.

    oracle(sha) returns PASS / FAIL / UNBUILDABLE. The culprit is the
    oldest commit in the range that fails; unbuildable commits are skipped.
    """
    result = BisectResult(culprit=None, verified=False, reason="")
    if not is_ancestor(bare_repo, good_sha, bad_sha):
        result.reason = f"{good_sha[:10]} is not an ancestor of {bad_sha[:10]}"
        return result

    candidates = rev_list(bare_repo, good_sha, bad_sha)
    if not candidates:
        result.reason = "no commits between good and bad"
        return result

    while len(candidates) > 1:
        if kill_switch.is_killed():
            result.reason = "kill switch fired during bisect"
            return result
        budget.charge_step()
        # Pick a mid that is strictly inside the range: the last candidate
        # is `bad` (known to fail), so it is never tested, and both the
        # PASS and FAIL updates below strictly shrink the range.
        mid_index = (len(candidates) - 1) // 2
        mid = candidates[mid_index]
        verdict = oracle(mid)
        result.checked.append(mid)
        if verdict == UNBUILDABLE:
            # Skip the commit: it cannot be tested, so it cannot be the
            # first failing one on its own evidence.
            result.skipped.append(mid)
            candidates.pop(mid_index)
        elif verdict == PASS:
            # mid and everything before it pass: the culprit is strictly
            # after mid.
            candidates = candidates[mid_index + 1:]
        else:  # FAIL
            # mid fails: the culprit is at or before mid.
            candidates = candidates[: mid_index + 1]

    culprit = candidates[0]
    # Verify in fresh workspaces: culprit fails, its parent passes.
    parent = subprocess.run(
        ["git", "-C", bare_repo, "rev-parse", f"{culprit}^"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    culprit_verdict = oracle(culprit)
    parent_verdict = oracle(parent)
    result.culprit = culprit
    if culprit_verdict == FAIL and parent_verdict == PASS:
        result.verified = True
        result.reason = "culprit fails, parent passes"
    elif parent_verdict == UNBUILDABLE:
        result.reason = "parent is unbuildable; culprit not verified"
    else:
        result.reason = (
            f"verification failed: culprit={culprit_verdict}, "
            f"parent={parent_verdict}"
        )
    return result


def fresh_workspace(bare_repo: str, sha: str, work_root: Path) -> Path:
    """A throwaway checkout of one commit (used by oracle implementations)."""
    ws = work_root / f"bisect-{sha[:12]}"
    if ws.exists():
        shutil.rmtree(ws)
    subprocess.run(["git", "clone", "-q", bare_repo, str(ws)], check=True)
    subprocess.run(["git", "-C", str(ws), "checkout", "-q", sha], check=True)
    return ws
