"""Local sandbox backend (development fallback).

Runs commands as the current user with rlimits (via `prlimit`, so no Python
code runs between fork and exec), a scrubbed environment, a process group
(so a timeout kills the whole tree) and best-effort network isolation via
`unshare -n` when it is available.

IMPORTANT: this backend is a development aid, NOT a security boundary. The
Docker backend is the production default (docs/SAFETY.md).
"""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import time
from collections.abc import Mapping
from pathlib import Path

from ..models import RunResult, SandboxLimits
from .base import SandboxBackend, SandboxError
from .limits import prlimit_prefix


class LocalBackend(SandboxBackend):
    name = "local"

    def __init__(self) -> None:
        # PIDs of processes we spawned, still running. For kill_all().
        self._children: set[int] = set()
        self._unshare_ok = self._probe_unshare()

    @staticmethod
    def _probe_unshare() -> bool:
        """`unshare -n` needs CAP_SYS_ADMIN; probe once and remember."""
        if not shutil.which("unshare"):
            return False
        probe = subprocess.run(
            ["unshare", "-n", "true"], capture_output=True
        )
        return probe.returncode == 0

    def _unshare_network(self) -> list[str]:
        """Network isolation via `unshare -n` when it actually works."""
        return ["unshare", "-n"] if self._unshare_ok else []

    def run(
        self,
        cmd: list[str],
        workdir: str | os.PathLike[str],
        limits: SandboxLimits,
        env: Mapping[str, str] | None = None,
        network: bool = False,
    ) -> RunResult:
        workdir = Path(workdir)
        if not workdir.is_dir():
            raise SandboxError(f"workdir {workdir} does not exist")
        clean_env = self._clean_env(env)
        start = time.monotonic()

        argv = prlimit_prefix(limits)
        if not network:
            argv += self._unshare_network()
        argv += cmd
        try:
            proc = subprocess.Popen(  # noqa: S603 - command comes from allowlisted pipeline code
                argv,
                cwd=str(workdir),
                env=clean_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,  # new process group for group kill
            )
        except OSError as exc:
            return RunResult(
                command=cmd, exit_code=127, stderr=f"failed to start: {exc}",
                duration_s=time.monotonic() - start,
            )
        self._children.add(proc.pid)

        timed_out = False
        try:
            out_b, err_b = proc.communicate(timeout=limits.timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
            self._kill_group(proc.pid)
            out_b, err_b = proc.communicate()
        finally:
            self._children.discard(proc.pid)

        duration = time.monotonic() - start
        return RunResult(
            command=cmd,
            exit_code=proc.returncode if proc.returncode is not None else -1,
            stdout=self._truncate(out_b.decode("utf-8", "replace"), limits.max_output_bytes),
            stderr=self._truncate(err_b.decode("utf-8", "replace"), limits.max_output_bytes),
            duration_s=round(duration, 3),
            timed_out=timed_out,
        )

    @staticmethod
    def _kill_group(pid: int) -> None:
        """Kill the whole process group (negative PID) — never the host."""
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except PermissionError:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)

    def kill_all(self) -> None:
        """Kill every process this backend still owns (supervisor on kill)."""
        for pid in list(self._children):
            self._kill_group(pid)
            self._children.discard(pid)
