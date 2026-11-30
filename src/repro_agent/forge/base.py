"""Forge abstraction (B4).

Forge: list_failed_runs() ; fetch_logs(run) ; fetch_artifacts(run) ;
post_comment(...) ; push_branch(agent/*) ; open_draft_pr(...)

Implementations: LocalForge (offline, file-backed — what judges run) and
GitHubForge (GitHub REST API).
"""

from __future__ import annotations

import abc
from dataclasses import dataclass
from typing import Any


@dataclass
class ForgeRun:
    """One CI run as seen by the agent."""

    run_id: str
    sha: str
    status: str  # pass | fail | unbuildable | flaky_failed | infra_failed
    meta: dict[str, Any]


class Forge(abc.ABC):
    """Interface for the CI system the agent watches."""

    @abc.abstractmethod
    def list_failed_runs(self) -> list[ForgeRun]:
        """Failed runs the agent should work on (newest first)."""

    @abc.abstractmethod
    def fetch_logs(self, run: ForgeRun) -> str:
        """Log text for a run (size-capped by the caller)."""

    @abc.abstractmethod
    def fetch_artifacts(self, run: ForgeRun) -> dict[str, str]:
        """Artifacts for a run: name -> local path (already downloaded)."""

    @abc.abstractmethod
    def post_comment(self, run: ForgeRun, body: str) -> str:
        """Post a comment on the run/PR. Returns the comment id/location."""

    @abc.abstractmethod
    def push_branch(self, branch: str, local_dir: str) -> str:
        """Push a local directory as branch `branch` (agent/* only)."""

    @abc.abstractmethod
    def open_draft_pr(self, branch: str, title: str, body: str) -> str:
        """Open a draft PR for the branch. Returns a reference string."""

    @abc.abstractmethod
    def last_green_sha(self, before_sha: str | None = None) -> str | None:
        """Last SHA with a passing run, optionally before a given SHA."""

    @abc.abstractmethod
    def repo_url(self) -> str:
        """Identifier of the watched repository."""
