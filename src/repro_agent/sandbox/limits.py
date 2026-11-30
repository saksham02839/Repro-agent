"""Limit helpers shared by the sandbox backends.

The local backend enforces limits by wrapping the child in `prlimit` (fork
safe — no Python code runs between fork and exec). Docker enforces its own
limits natively; the flags there mirror these values.
"""

from __future__ import annotations

import shutil

from ..models import SandboxLimits


def prlimit_prefix(limits: SandboxLimits) -> list[str]:
    """argv prefix that applies the caps via the `prlimit` utility.

    Returns an empty list when prlimit is unavailable; limits are then
    best-effort only (Docker remains the security boundary).

    Note: memory is capped as RSS, not virtual address space — sanitizer
    runtimes (ASan) reserve large virtual shadow-memory ranges that would
    be killed by an `--as` cap.
    """
    if not shutil.which("prlimit"):
        return []
    return [
        "prlimit",
        f"--cpu={int(limits.timeout_s)}",
        f"--rss={limits.memory_mb * 1024 * 1024}",
        f"--nproc={int(limits.max_pids)}",
        f"--fsize={256 * 1024 * 1024}",
        "--",
    ]


def format_limits(limits: SandboxLimits) -> str:
    return (
        f"timeout={limits.timeout_s}s mem={limits.memory_mb}MB "
        f"cpus={limits.cpus} pids={limits.max_pids}"
    )
