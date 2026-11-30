"""Docker sandbox backend — the production default (B7.6).

Hardening: --network none --cap-drop ALL --security-opt no-new-privileges,
pids/memory/cpu limits, read-only root with tmpfs, non-root user, image pinned
by digest, host-enforced timeouts, ASAN_OPTIONS=detect_leaks=0.

The host process launches containers; the model never sees the docker socket
and only ever calls typed tools.

On machines without Docker the backend fails loudly (SandboxError) — it is
verified with `make verify-docker` (human step) and unit-tested against a
mocked docker CLI (tests/test_sandbox.py).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import time
from collections.abc import Mapping

from ..models import RunResult, SandboxLimits
from .base import SandboxBackend, SandboxError

# Pinned by digest in sandbox/Dockerfile; overridable for local builds.
DEFAULT_IMAGE = "repro-agent-sandbox:local"


class DockerBackend(SandboxBackend):
    name = "docker"

    def __init__(self, image: str = DEFAULT_IMAGE, docker_bin: str = "docker") -> None:
        self.image = image
        self.docker = docker_bin
        self._containers: list[str] = []

    def image_digest(self) -> str:
        """Digest of the sandbox image (recorded in receipts and capsules)."""
        try:
            out = self._exec([self.docker, "image", "inspect", self.image,
                              "--format", "{{index .RepoDigests 0}}"], timeout=60)
            return out.stdout.strip()
        except (SandboxError, OSError):
            return ""

    def _exec(self, args: list[str], timeout: int = 300) -> RunResult:
        start = time.monotonic()
        try:
            proc = subprocess.run(  # noqa: S603 - docker CLI, host-launched
                args, capture_output=True, text=True, timeout=timeout
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SandboxError(f"docker invocation failed: {exc}") from exc
        return RunResult(
            command=args, exit_code=proc.returncode,
            stdout=proc.stdout, stderr=proc.stderr,
            duration_s=round(time.monotonic() - start, 3),
        )

    def _require_docker(self) -> None:
        if not shutil.which(self.docker):
            raise SandboxError(
                "docker is not available; install Docker or use SANDBOX_BACKEND=local"
            )
        check = self._exec([self.docker, "info", "--format", "{{.ServerVersion}}"], timeout=30)
        if check.exit_code != 0:
            raise SandboxError("docker daemon is not running or not reachable")

    def run(
        self,
        cmd: list[str],
        workdir: str | os.PathLike[str],
        limits: SandboxLimits,
        env: Mapping[str, str] | None = None,
        network: bool = False,
    ) -> RunResult:
        self._require_docker()
        workdir = os.fspath(workdir)
        clean_env = self._clean_env(env)
        env_args = [f"-e={k}={v}" for k, v in clean_env.items()]

        container_name = f"repro-{hashlib.sha1(f'{cmd}{workdir}'.encode()).hexdigest()[:12]}"
        # Hardening flags from B7.6, built once and shared by the run call.
        common = [
            self.docker, "run", "--rm",
            "--name", container_name,
            "--network", "none" if not network else "default",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--pids-limit", str(int(limits.max_pids)),
            "--memory", f"{limits.memory_mb}m",
            "--cpus", str(limits.cpus),
            "--read-only",
            "--tmpfs", "/tmp:rw,noexec,nosuid,size=256m",
            "--user", "65534:65534",  # nobody — non-root
            "--env", "ASAN_OPTIONS=detect_leaks=0",
            *env_args,
            "-w", "/workspace",
            self.image,
        ]
        # Bind the workspace read-write; the model only ever sees typed tools.
        # The caller pre-copies the workspace into `workdir`, which is mounted
        # at /workspace inside the container.
        mount = common[:4] + ["-v", f"{workdir}:/workspace"] + common[4:] + list(cmd)
        start = time.monotonic()
        # Host-enforced timeout: kill the container if it overruns.
        try:
            proc = subprocess.run(  # noqa: S603 - docker CLI, host-launched
                mount, capture_output=True, text=True, timeout=limits.timeout_s
            )
            return RunResult(
                command=cmd,
                exit_code=proc.returncode,
                stdout=self._truncate(proc.stdout, limits.max_output_bytes),
                stderr=self._truncate(proc.stderr, limits.max_output_bytes),
                duration_s=round(time.monotonic() - start, 3),
                image_digest=self.image_digest(),
            )
        except subprocess.TimeoutExpired:
            self._exec([self.docker, "kill", container_name], timeout=30)
            return RunResult(
                command=cmd, exit_code=124,
                stderr=f"docker run timed out after {limits.timeout_s}s and was killed",
                duration_s=round(time.monotonic() - start, 3), timed_out=True,
            )

    def kill_all(self) -> None:
        """Remove any containers we started (supervisor on kill)."""
        for name in list(self._containers):
            self._exec([self.docker, "rm", "-f", name], timeout=30)
        # Also sweep any lingering repro-* containers from crashed runs.
        out = self._exec([self.docker, "ps", "-a", "--filter",
                         "name=repro-", "--format", "{{.Names}}"], timeout=30)
        for name in out.stdout.split():
            self._exec([self.docker, "rm", "-f", name], timeout=30)
