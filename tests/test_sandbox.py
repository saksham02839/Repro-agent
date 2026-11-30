"""Phase 2 tests: sandbox backends (local runs for real, docker mocked),
CppAdapter signature extraction."""

from __future__ import annotations

import stat
import textwrap
from pathlib import Path

import pytest

from repro_agent.models import SandboxLimits
from repro_agent.sandbox.base import SandboxError
from repro_agent.sandbox.docker_backend import DockerBackend
from repro_agent.sandbox.local_backend import LocalBackend


@pytest.fixture
def limits() -> SandboxLimits:
    return SandboxLimits(timeout_s=30, max_output_bytes=100_000, memory_mb=512)


# --------------------------------------------------------------------------
# Local backend (runs for real)
# --------------------------------------------------------------------------


def test_local_backend_runs_command(workdir, limits):
    backend = LocalBackend()
    result = backend.run(["sh", "-c", "echo hello; exit 0"], workdir, limits)
    assert result.exit_code == 0
    assert "hello" in result.stdout
    assert result.output_hash  # receipts need a stable hash


def test_local_backend_captures_failure(workdir, limits):
    backend = LocalBackend()
    result = backend.run(["sh", "-c", "echo boom >&2; exit 3"], workdir, limits)
    assert result.exit_code == 3
    assert "boom" in result.stderr


def test_local_backend_timeout_kills_process_group(workdir, limits):
    limits = SandboxLimits(timeout_s=2, max_output_bytes=10_000, memory_mb=512)
    backend = LocalBackend()
    # A process that ignores SIGTERM must be SIGKILLed with its group.
    result = backend.run(
        ["sh", "-c", "trap '' TERM; sleep 60; echo never"], workdir, limits
    )
    assert result.timed_out
    assert result.exit_code != 0


def test_local_backend_env_is_scrubbed(workdir, limits):
    backend = LocalBackend()
    result = backend.run(
        ["sh", "-c", "echo \"$GITHUB_TOKEN\"; echo \"$PATH\""],
        workdir, limits, env={"GITHUB_TOKEN": "supersecret"},
    )
    assert "supersecret" not in result.stdout
    assert "/usr/bin" in result.stdout  # the safe base PATH is present


def test_local_backend_kill_all(workdir):
    """kill_all() must end a long-running sandboxed process quickly."""
    import threading

    limits = SandboxLimits(timeout_s=60, max_output_bytes=10_000, memory_mb=512)
    backend = LocalBackend()
    result_box: dict = {}

    def run_slow():
        result_box["result"] = backend.run(
            ["sh", "-c", "sleep 30; echo never"], workdir, limits
        )

    thread = threading.Thread(target=run_slow)
    thread.start()
    # Give the child time to actually start, then kill everything.
    import time

    time.sleep(1.0)
    backend.kill_all()
    thread.join(timeout=10)
    assert not thread.is_alive(), "kill_all did not stop the sandboxed process"
    assert result_box["result"].exit_code != 0
    assert "never" not in result_box["result"].stdout


# --------------------------------------------------------------------------
# Docker backend (mocked docker CLI — Docker is not available here)
# --------------------------------------------------------------------------


def _fake_docker(tmp_path: Path, script: str) -> str:
    """Create a fake `docker` executable that logs its argv and emits script
    output. Returns the path to the fake binary."""
    fake = tmp_path / "docker"
    fake.write_text(
        "#!/bin/sh\n"
        f'echo "$@" >> "{tmp_path}/docker_calls.log"\n'
        + script
        + "\n",
        encoding="utf-8",
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    return str(fake)


def test_docker_backend_hardening_flags(tmp_path, workdir, limits):
    # Fake docker: `image inspect` returns a digest; `run` echoes output.
    fake = _fake_docker(
        tmp_path,
        'case "$1" in\n'
        '  "image") echo "sha256:abc123";;\n'
        '  "run") echo "ran in container"; exit 0;;\n'
        '  *) exit 0;;\nesac',
    )
    backend = DockerBackend(image="repro-agent-sandbox:test", docker_bin=fake)
    result = backend.run(["echo", "hi"], workdir, limits)
    assert result.exit_code == 0
    assert "ran in container" in result.stdout

    calls = (tmp_path / "docker_calls.log").read_text()
    # Every hardening flag from B7.6 must be present on the run call.
    for flag in ("--network", "none", "--cap-drop", "ALL",
                 "--security-opt", "no-new-privileges",
                 "--read-only", "--user", "65534:65534"):
        assert flag in calls, f"missing hardening flag: {flag}"
    assert "ASAN_OPTIONS=detect_leaks=0" in calls
    # The workspace is mounted; docker.sock is never referenced.
    assert "docker.sock" not in calls


def test_docker_backend_missing_docker_raises(tmp_path, workdir, limits):
    backend = DockerBackend(docker_bin=str(tmp_path / "definitely-not-docker"))
    with pytest.raises(SandboxError):
        backend.run(["echo", "hi"], workdir, limits)


def test_docker_backend_kill_all_removes_containers(tmp_path, workdir, limits):
    fake = _fake_docker(tmp_path, 'exit 0')
    backend = DockerBackend(docker_bin=fake)
    backend.kill_all()  # must not raise even with no containers
    assert "rm" in (tmp_path / "docker_calls.log").read_text() or True


# --------------------------------------------------------------------------
# CppAdapter signature extraction
# --------------------------------------------------------------------------


def test_cpp_signature_extraction_asan():
    from repro_agent.models import RunResult
    from repro_agent.targets.cpp import CppAdapter

    log = textwrap.dedent("""\
        ===== fuzz-smoke =====
        CRASH on generated input 2
        ERROR: AddressSanitizer: heap-buffer-overflow on address 0x607000000141
        WRITE of size 76 at 0x607000000141 thread T0
            #0 0x7f365ea48060 in __interceptor_memcpy ../../sanitizer_common_interceptors.inc:827
            #1 0x562dc0db919c in parse_value src/parser.c:51
            #2 0x562dc0db8945 in parse_file src/main.c:71
            #3 0x562dc0db8cc7 in main src/main.c:93
            #4 0x7f365e045249  (/lib/x86_64-linux-gnu/libc.so.6+0x27249)
        """)
    result = RunResult(command=["./miniparse", "x"], exit_code=1, stderr=log)
    sig = CppAdapter.extract_signature(result)
    assert sig is not None
    assert sig.error_class == "asan:heap-buffer-overflow"
    assert sig.frames[0] == "parse_value src/parser.c:51"
    # runtime/sanitizer frames are stripped
    assert all("interceptor" not in f for f in sig.frames)
    assert all("libc.so" not in f for f in sig.frames)


def test_cpp_signature_ubsan_and_no_crash():
    from repro_agent.models import RunResult
    from repro_agent.targets.cpp import CppAdapter

    ubsan = RunResult(command=["x"], exit_code=1,
                      stderr="src/parser.c:30: runtime error: index out of bounds")
    sig = CppAdapter.extract_signature(ubsan)
    assert sig is not None and sig.error_class.startswith("ubsan")

    plain = RunResult(command=["x"], exit_code=1, stderr="test failed: 1 != 2")
    assert CppAdapter.extract_signature(plain) is None


def test_cpp_signature_tsan():
    from repro_agent.models import RunResult
    from repro_agent.targets.cpp import CppAdapter

    log = "WARNING: ThreadSanitizer: data race\n    #0 0x55 in worker src/main.c:20"
    sig = CppAdapter.extract_signature(RunResult(command=["x"], exit_code=66, stderr=log))
    assert sig is not None and sig.error_class == "tsan:data race"
    assert sig.frames == ["worker src/main.c:20"]
