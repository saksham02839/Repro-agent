"""Sandbox abstraction (B4).

SandboxBackend: run(cmd, workdir, limits, env, network=False) -> RunResult;
kill_all(). Two implementations:

- docker: the production default, hardened (B7.6). Never mounts docker.sock
  into anything the model influences; the host process launches containers.
- local: a development fallback using rlimits, a scrubbed environment, a
  temp dir and process-group kills. Documented as NOT a security boundary.
"""

from __future__ import annotations

import abc
import os
from collections.abc import Mapping

from ..models import RunResult, SandboxLimits


class SandboxError(Exception):
    """Raised when a sandbox cannot start or the backend is misconfigured."""


class SandboxBackend(abc.ABC):
    """Interface for executing commands in a locked-down environment."""

    name: str = "base"

    @abc.abstractmethod
    def run(
        self,
        cmd: list[str],
        workdir: str | os.PathLike[str],
        limits: SandboxLimits,
        env: Mapping[str, str] | None = None,
        network: bool = False,
    ) -> RunResult:
        """Run one command and capture the result. Never raises on the
        command's own failure — that is reported via exit_code/timed_out."""

    @abc.abstractmethod
    def kill_all(self) -> None:
        """Kill every process/container this backend owns (supervisor use)."""

    # -- shared helpers ---------------------------------------------------

    @staticmethod
    def _clean_env(env: Mapping[str, str] | None) -> dict[str, str]:
        """Merge a scrubbed environment on top of a minimal safe base.

        Credential-looking variables are dropped by construction (safety by
        construction, not by prompt discipline); the base env is deliberately
        tiny.
        """
        from ..guard.redact import scrub_env

        base = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8",
                "LC_ALL": "C.UTF-8", "TMPDIR": "/tmp"}
        if env:
            base.update(scrub_env(dict(env)))
        return base

    @staticmethod
    def _truncate(text: str, max_bytes: int) -> str:
        if max_bytes <= 0 or len(text.encode("utf-8", "replace")) <= max_bytes:
            return text
        raw = text.encode("utf-8", "replace")[:max_bytes]
        return raw.decode("utf-8", "replace") + "\n[truncated]\n"
